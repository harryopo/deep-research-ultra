"""
Deep Research Ultra v5.2 — Layer 2: 国内内容源引擎层

解决"国内深度研究适配"问题的核心引擎。

设计理念（来自国内智能体平台与调研专家团调研报告）：
- 国内内容源（知乎/微信/CSDN/掘金/B站）大多无公开 API
- 通过搜狗作为代理搜索知乎/微信公众号内容
- 百度学术作为国内学术搜索补充
- 百度 SERP 作为国内搜索兜底
- 配合 Crawl4AI 浏览器自动化突破"无 API 私域源"

4 个引擎：
1. BaiduSerpEngine: 百度搜索 SERP（HTML 解析，含知乎/CSDN/掘金等国内站点）
2. SogouWeixinEngine: 搜狗微信搜索（微信公众号文章）
3. SogouZhihuEngine: 搜狗知乎搜索（知乎问答）
4. BaiduXueshuEngine: 百度学术（国内学术论文）

HTTP 请求统一走 fallback.py 的 _http_get（含 curl_cffi TLS 指纹伪装）
HTML 解析使用正则提取（国内站点 HTML 结构变化频繁，仅提取关键信息）
"""

import re
import time
import urllib.parse
from typing import Dict, List, Optional

from .base import SearchEngine, SearchResult, EngineMetadata
from . import fallback as _fb
from .fallback import (_http_get, _decode_html, DEFAULT_USER_AGENT,
                      _is_http_url, _stub_page, _abs_url,
                      _text_of, _cn_date_of, BaiduHtmlEngine)


def _sogou_expand_links(results: List[SearchResult], search_url: str,
                        proxy: Optional[str] = None,
                        max_expand: int = 10) -> List[SearchResult]:
    """把搜狗 `/link?url=` 转链当场展开为真实文章 URL（2026-10-31 基准实跑抓到的缺陷）。

    转链页是 JS 拼接跳转（真实 URL 拆成 `url += '片段'` 行），且**需要搜索时种下的
    会话 cookie**（SNUID/SUID）——裸 curl 只会拿到 fankui 反爬反馈页。等取证时再去
    打开转链，token 已过期＝"搜狗跳转链接已失效"，中文正文永远取不到。

    所以在 search() 内部、用同一个 curl_cffi Session（同 cookie）逐条展开。单条失败
    保留原转链 URL（不因展开失败丢结果）；无 curl_cffi 时整体跳过（引擎仍可用）。

    v6.161.0：转链展开也纳入 L1 出口白名单——这两次 session.get 直接走 curl_cffi，
    原先不经过 `fallback._http_get` 的 egress 校验（审计 B 唯一建议补的旁路）。
    种 cookie 的搜索页、待展开的转链、解析出的真实 URL 三处都先校验；被拒时不发
    请求、不改写 r.url，并在内容里留明确拒绝原因，原转链仍保留给后续取证判断。
    """
    if not results:
        return results
    link_results = [r for r in results if '/link?url=' in (r.url or '')]
    if not link_results:
        return results

    def _note(r: SearchResult, reason: str) -> None:
        if reason and reason not in (r.content or ''):
            r.content = ((r.content + '\n') if r.content else '') + f'[转链未展开——{reason}]'

    seed_url = search_url.split('?')[0]
    seed_denied = _fb.egress_denied_reason(seed_url)
    if seed_denied:
        for r in link_results[:max_expand]:
            _note(r, seed_denied)
        return results
    try:
        from curl_cffi import requests as _cffi
    except ImportError:
        return results   # 无 TLS 指纹库：保留转链原样，行为同旧版
    session = _cffi.Session(impersonate="chrome124")
    try:
        session.get(seed_url, timeout=8, proxy=proxy)   # 种 cookie（SNUID/SUID）
        expanded = 0
        for r in link_results[:max_expand]:
            req_denied = _fb.egress_denied_reason(r.url)
            if req_denied:
                _note(r, req_denied)
                continue
            try:
                resp = session.get(r.url, timeout=8, proxy=proxy,
                                   allow_redirects=False)
                if resp.status_code != 200:
                    continue
                html = resp.text
                pieces = re.findall(r"url\s*\+=\s*'([^']*)'", html)
                real = ''.join(pieces).strip()
                if real.startswith('http') and _is_http_url(real):
                    denied = _fb.egress_denied_reason(real)
                    if denied:
                        _note(r, denied)
                        continue
                    r.url = real
                    expanded += 1
                    continue
                m = re.search(r'window\.location\.replace\("([^"]+)"\)', html)
                if m and _is_http_url(m.group(1)):
                    denied = _fb.egress_denied_reason(m.group(1))
                    if denied:
                        _note(r, denied)
                        continue
                    r.url = m.group(1)
                    expanded += 1
            except Exception:
                continue   # 展开失败保留转链原样
    finally:
        try:
            session.close()
        except Exception:
            pass
    if expanded:
        for r in results:
            if '/link?url=' in (r.url or ''):
                r.content = (r.content + '\n' if r.content else '') + '[转链未展开——token 失效，取证请走标题搜索]'
                break   # 只提示一次
    return results


# ============================================================
# 1. 百度搜索 SERP 引擎
# ============================================================

class BaiduSerpEngine(SearchEngine):
    """
    百度搜索 SERP 引擎（国内搜索主力）

    能力：search, cn_source
    数据量：百度索引的全网中文内容
    API Key：无需
    国内可用：[OK]（国内主力搜索）
    功能：通用搜索 + 知乎/CSDN/掘金等国内站点内容

    与 fallback.py 的 BaiduHtmlEngine 区别：
    - BaiduHtmlEngine 是 Layer 4 降级引擎（最后手段）
    - BaiduSerpEngine 是 Layer 2 主动引擎（国内内容源主力）
    - BaiduSerpEngine 增强了中文内容提取和站点识别
    """

    SEARCH_URL = "https://www.baidu.com/s"

    # 国内技术站点域名识别
    CN_TECH_SITES = {
        'zhihu.com': '知乎',
        'csdn.net': 'CSDN',
        'juejin.cn': '掘金',
        'segmentfault.com': 'SegmentFault',
        'cnblogs.com': '博客园',
        'jianshu.com': '简书',
        'oschina.net': '开源中国',
        'gitee.com': 'Gitee',
        'bilibili.com': 'B站',
        'weixin.qq.com': '微信公众号',
    }

    @property
    def metadata(self) -> EngineMetadata:
        return EngineMetadata(
            name="baidu-serp",
            layer=2,
            description="百度搜索 SERP（国内搜索主力，含知乎/CSDN/掘金等）",
            requires_config=False,
            config_keys=[],
            is_async_supported=False,
            is_china_friendly=True,
            priority=80,
            capabilities=["search", "cn_source"],
        )

    def is_available(self) -> bool:
        """百度在国内始终可用"""
        return True

    def search(self, query: str, max_results: int = 10, **kwargs) -> Optional[List[SearchResult]]:
        """
        百度搜索

        Args:
            query: 搜索关键词
            max_results: 最大结果数
            **kwargs:
                site: 站点限定（如 'zhihu.com'）
                page: 页码（默认 1）
                proxy: 代理
        """
        site = kwargs.get('site', '')
        page = kwargs.get('page', 1)
        proxy = kwargs.get('proxy')

        params_dict = {
            'wd': query,
            'rn': str(min(max_results * 2, 50)),  # 多取一些用于过滤
            'pn': str((page - 1) * max_results),
            'ie': 'utf-8',
        }
        if site:
            params_dict['wd'] = f"{query} site:{site}"

        params = urllib.parse.urlencode(params_dict)
        url = f"{self.SEARCH_URL}?{params}"

        raw = _http_get(url, timeout=15, proxy=proxy, impersonate="chrome124")
        if not raw or _stub_page(raw):
            return None

        html = _decode_html(raw)
        results = self._parse_baidu_results(html, max_results)

        return results   # 取数成功但一条没解析出来＝0 结果，不是通道故障；None 会让断路器把引擎记成不可用

    def _parse_baidu_results(self, html: str, max_results: int) -> List[SearchResult]:
        """解析百度搜索结果页 HTML——与 BaiduHtmlEngine 共用同一条锚点解析。

        这里原本是自己一套：摘要用 `content-right_` / `c-abstract`（v6.25 实测整页 0 命中，
        所以 5/5 条 content 为空），还把标题列表与摘要列表按位置配对（`snippets[i]`），
        一条没摘要就让后面全部串位——第 N+1 条的摘要挂到第 N 条标题上。
        """
        results: List[SearchResult] = []
        for href, title_html, window in BaiduHtmlEngine.iter_cards(html):
            if len(results) >= max_results:
                break
            url = _abs_url(href.strip(), self.SEARCH_URL)
            title = _text_of(title_html)
            if not title or not _is_http_url(url):   # 伪链接不是结果
                continue

            snippet = BaiduHtmlEngine._snippet_of(window, title)
            # 识别国内技术站点
            site_name = ''
            for domain, name in self.CN_TECH_SITES.items():
                if domain in url or domain in snippet:
                    site_name = name
                    break

            content_parts = [snippet] if snippet else []
            if site_name:
                content_parts.append(f"[来源] {site_name}")

            results.append(SearchResult(
                title=title,
                url=url,
                content='\n'.join(content_parts),
                source='baidu-serp',
                score=0.0,
                published_date=_cn_date_of(window),
                engine='baidu-serp',
                raw={
                    'site_name': site_name,
                    'result_index': len(results) + 1,
                    'is_cn_tech': bool(site_name),
                },
            ))

        return results


# ============================================================
# 2. 搜狗微信搜索引擎
# ============================================================

class SogouWeixinEngine(SearchEngine):
    """
    搜狗微信搜索引擎（微信公众号文章搜索）

    能力：search, cn_source, weixin
    数据量：微信公众号文章索引
    API Key：无需
    国内可用：[OK]
    功能：搜索微信公众号文章（搜狗是微信公众号唯一官方搜索代理）

    注意：搜狗微信搜索可能需要验证码，遇到验证码时降级到百度搜索 site:weixin.qq.com
    """

    SEARCH_URL = "https://weixin.sogou.com/weixin"

    @property
    def metadata(self) -> EngineMetadata:
        return EngineMetadata(
            name="sogou-weixin",
            layer=2,
            description="搜狗微信搜索（微信公众号文章）",
            requires_config=False,
            config_keys=[],
            is_async_supported=False,
            is_china_friendly=True,
            priority=85,
            capabilities=["search", "cn_source", "weixin"],
        )

    def is_available(self) -> bool:
        """搜狗在国内可用"""
        return True

    def search(self, query: str, max_results: int = 10, **kwargs) -> Optional[List[SearchResult]]:
        """
        搜狗微信搜索

        Args:
            query: 搜索关键词
            max_results: 最大结果数
            **kwargs:
                proxy: 代理
        """
        proxy = kwargs.get('proxy')
        params = urllib.parse.urlencode({
            'type': '2',  # 搜索文章（type=2）
            'query': query,
            'ie': 'utf-8',
        })
        url = f"{self.SEARCH_URL}?{params}"

        raw = _http_get(url, timeout=15, proxy=proxy, impersonate="chrome124")
        if not raw or _stub_page(raw):
            return None

        html = _decode_html(raw)

        # 检查是否被验证码拦截
        if '验证码' in html or 'antispider' in html.lower():
            # 降级到百度搜索 site:weixin.qq.com
            return self._fallback_baidu(query, max_results, proxy)

        results = self._parse_weixin_results(html, max_results)
        return _sogou_expand_links(results, self.SEARCH_URL, proxy)

    def _parse_weixin_results(self, html: str, max_results: int) -> List[SearchResult]:
        """解析搜狗微信搜索结果"""
        results: List[SearchResult] = []

        # 搜狗微信文章结果模式
        # <div class="txt-box"> <h3><a href="...">标题</a></h3> <p class="txt-info">摘要</p>
        # 标题必须从 <h3> 里取：txt-box 开头还有封面图的 <a class="img">，
        # 拿"块内第一个 <a>"会取到那个无文字的图片锚，整条结果被当空标题丢掉
        item_pattern = re.compile(
            r'<div[^>]*class="[^"]*txt-box[^"]*"[^>]*>(.*?)</div>',
            re.DOTALL,
        )
        title_pattern = re.compile(
            r'<h3[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.DOTALL)
        snippet_pattern = re.compile(r'<p[^>]*class="[^"]*txt-info[^"]*"[^>]*>(.*?)</p>', re.DOTALL)
        account_pattern = re.compile(r'<a[^>]*class="account"[^>]*>(.*?)</a>', re.DOTALL)

        for block in item_pattern.findall(html):
            if len(results) >= max_results:
                break

            title_match = title_pattern.search(block)
            if not title_match:
                continue

            url = _abs_url(title_match.group(1), self.SEARCH_URL)
            title = _text_of(title_match.group(2))
            if not title or not _is_http_url(url):   # 伪链接不是结果
                continue

            snippet = ''
            snippet_match = snippet_pattern.search(block)
            if snippet_match:
                snippet = _text_of(snippet_match.group(1))

            account = ''
            account_match = account_pattern.search(block)
            if account_match:
                account = _text_of(account_match.group(1))

            content_parts = []
            if snippet:
                content_parts.append(snippet)
            if account:
                content_parts.append(f"[公众号] {account}")

            results.append(SearchResult(
                title=title,
                url=url,
                content='\n'.join(content_parts),
                source='sogou-weixin',
                score=0.0,
                published_date=_cn_date_of(block),
                engine='sogou-weixin',
                raw={
                    'account': account,
                    'content_type': 'weixin_article',
                },
            ))

        return results

    def _fallback_baidu(self, query: str, max_results: int, proxy: Optional[str]) -> Optional[List[SearchResult]]:
        """降级到百度搜索 site:weixin.qq.com"""
        baidu = BaiduSerpEngine()
        return baidu.search(query, max_results, site='weixin.qq.com', proxy=proxy)


# ============================================================
# 3. 搜狗知乎搜索引擎
# ============================================================

class SogouZhihuEngine(SearchEngine):
    """
    搜狗知乎搜索引擎（知乎问答搜索）

    能力：search, cn_source, zhihu
    数据量：知乎问答内容索引
    API Key：无需
    国内可用：[OK]
    功能：搜索知乎问答（搜狗是知乎搜索代理）

    注意：**搜狗这条路 2026-12-13 起已经不通了** —— `zhihu.sogou.com` 无 DNS 记录，
    搜狗主站对本客户端回验证码页。现在实际取数走百度 `site:zhihu.com`（与遇验证码
    同一条出口），回退结果由百度引擎标 `source=baidu-serp`，不冒充搜狗。
    引擎名与 SEARCH_URL 保留：名字是外部契约（文档/评测/基准都在用），
    端点留在代码里是留痕 —— 哪天搜狗恢复，把那条 if 去掉即可。
    """

    SEARCH_URL = "https://zhihu.sogou.com/zhihu"   # 2026-12-13 实测已无 DNS，保留只为留痕

    @property
    def metadata(self) -> EngineMetadata:
        return EngineMetadata(
            name="sogou-zhihu",
            layer=2,
            description="知乎问答（搜狗主端点已下线 → 百度 site:zhihu.com 回退）",
            requires_config=False,
            config_keys=[],
            is_async_supported=False,
            is_china_friendly=True,
            priority=82,
            capabilities=["search", "cn_source", "zhihu"],
        )

    def is_available(self) -> bool:
        return True

    def search(self, query: str, max_results: int = 10, **kwargs) -> Optional[List[SearchResult]]:
        """
        搜狗知乎搜索

        Args:
            query: 搜索关键词
            max_results: 最大结果数
            **kwargs:
                proxy: 代理
        """
        proxy = kwargs.get('proxy')
        params = urllib.parse.urlencode({
            'query': query,
            'ie': 'utf-8',
        })
        url = f"{self.SEARCH_URL}?{params}"

        raw = _http_get(url, timeout=15, proxy=proxy, impersonate="chrome124")
        if not raw or _stub_page(raw):
            # 2026-12-13 实测：`zhihu.sogou.com` 已无 DNS 记录（getaddrinfo 失败），
            # 搜狗主站 `www.sogou.com/web` 对本客户端直接回验证码页（4.7KB，antispider）——
            # **搜狗这条通道整体不在了**，这不是"这个查询没结果"。
            # 所以走与验证码同一条出口：百度 `site:zhihu.com`。回退结果由百度引擎
            # 自己标 source/engine=baidu-serp，来源如实，不冒充搜狗。
            got = self._fallback_baidu(query, max_results, proxy)
            if not got:
                # 回退也空（实测百度会隔一阵子回 3KB 风控壳）：两条通道都要说出来，
                # 否则操作者只看到"百度空壳页"，会以为搜狗这条路还是通的。
                prev = (_fb.LAST_HTTP_ERROR or '')
                _fb._note_http_error(
                    (prev + '；' if prev else '')
                    + '主端点 zhihu.sogou.com 已无 DNS（2026-12-13 实测），'
                      '这一发已改走百度 site:zhihu.com 回退，回退也没拿到可解析页面')
            return got

        html = _decode_html(raw)

        if '验证码' in html or 'antispider' in html.lower():
            return self._fallback_baidu(query, max_results, proxy)

        results = self._parse_zhihu_results(html, max_results)
        return _sogou_expand_links(results, self.SEARCH_URL, proxy)

    def _parse_zhihu_results(self, html: str, max_results: int) -> List[SearchResult]:
        """解析搜狗知乎搜索结果"""
        results: List[SearchResult] = []

        # 知乎搜索结果模式：条目是 <div class="vrwrap">，切到下一个 vrwrap 或列表结束注释。
        # 旧写法拿"class 含 results 的 div + 非贪婪到第一个 </div>"，切出来是容器空壳
        # （容器开头就嵌套了好几个 </div>），标题模式永远搜不到 —— 实测整页 0 条
        item_pattern = re.compile(
            r'<div class="vrwrap">(.*?)(?=<div class="vrwrap">|<!--\s*ResultListViewEnd|$)',
            re.DOTALL,
        )
        title_pattern = re.compile(r'<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.DOTALL)
        # 摘要候选：实测真摘要只挂在 `star-wiki`（百科条目）与 `space-txt`（普通条目）上。
        # 旧实现取"块里第一个 <p>"，抓到的是灰色统计行（274个回答 - 97.2万次浏览），
        # 而 space-txt 形态是 <div>，压根取不到 —— 实测 5 条里 3 条空、1 条只有统计行
        snippet_pattern = re.compile(
            r'<(p|div)\b[^>]*class="([^"]*(?:star-wiki|space-txt)[^"]*)"[^>]*>(.*?)</\1>',
            re.DOTALL)

        for block in item_pattern.findall(html):
            if len(results) >= max_results:
                break

            title_match = title_pattern.search(block)
            if not title_match:
                continue

            url = _abs_url(title_match.group(1), self.SEARCH_URL)
            title = _text_of(title_match.group(2))
            if not title or not _is_http_url(url):   # 伪链接不是结果
                continue

            snippet = self._pick_snippet(block, snippet_pattern)

            results.append(SearchResult(
                title=title,
                url=url,
                content=snippet,
                source='sogou-zhihu',
                score=0.0,
                published_date=_cn_date_of(block),
                engine='sogou-zhihu',
                raw={
                    'content_type': 'zhihu_qa',
                },
            ))

        return results

    # 灰色统计行（`274个回答 - 2145人关注 - 97.2万次浏览`）与真摘要同款 class 前缀，
    # 只靠 text-lightgray 分开；点赞数套在 zan-box 里，会把正文顶成一行数字
    SNIPPET_SKIP_CLASS = 'text-lightgray'
    ZAN_BOX = re.compile(r'<span[^>]*class="[^"]*zan-box[^"]*"[^>]*>.*?</span>', re.DOTALL)
    STATS_TEXT = re.compile(r'\d+个回答|\d+次浏览')

    @classmethod
    def _pick_snippet(cls, block: str, snippet_pattern) -> str:
        """条目块里挑一段真摘要：跳过统计行，取最长的候选。"""
        best = ''
        for _tag, cls_attr, inner in snippet_pattern.findall(block):
            if cls.SNIPPET_SKIP_CLASS in cls_attr:
                continue
            text = ' '.join(_text_of(cls.ZAN_BOX.sub('', inner)).split())
            if (len(text) >= 12 and not cls.STATS_TEXT.search(text)
                    and len(text) > len(best)):
                best = text[:300]
        return best

    def _fallback_baidu(self, query: str, max_results: int, proxy: Optional[str]) -> Optional[List[SearchResult]]:
        """降级到百度搜索 site:zhihu.com"""
        baidu = BaiduSerpEngine()
        return baidu.search(query, max_results, site='zhihu.com', proxy=proxy)


# ============================================================
# 4. 百度学术搜索引擎
# ============================================================

class BaiduXueshuEngine(SearchEngine):
    """
    百度学术搜索引擎（国内学术搜索）

    能力：search, academic, cn_academic
    数据量：百度学术索引的中英文学术论文
    API Key：无需
    国内可用：[OK]
    功能：搜索学术论文（补充 OpenAlex/S2 等国际学术源的中文论文覆盖）

    注意：百度学术无公开 API，通过 HTML 解析获取结果。
    知网/万方/维普无公开 API，百度学术是可用的国内学术搜索替代方案。
    """

    SEARCH_URL = "https://xueshu.baidu.com/s"

    @property
    def metadata(self) -> EngineMetadata:
        return EngineMetadata(
            name="baidu-xueshu",
            layer=2,
            description="百度学术（国内学术论文搜索）",
            requires_config=False,
            config_keys=[],
            is_async_supported=False,
            is_china_friendly=True,
            priority=78,
            capabilities=["search", "academic", "cn_academic"],
        )

    def is_available(self) -> bool:
        return True

    def search(self, query: str, max_results: int = 10, **kwargs) -> Optional[List[SearchResult]]:
        """
        百度学术搜索

        Args:
            query: 搜索关键词
            max_results: 最大结果数
            **kwargs:
                proxy: 代理
        """
        proxy = kwargs.get('proxy')
        params = urllib.parse.urlencode({
            'wd': query,
            'ie': 'utf-8',
        })
        url = f"{self.SEARCH_URL}?{params}"

        raw = _http_get(url, timeout=15, proxy=proxy, impersonate="chrome124")
        if not raw or _stub_page(raw):
            return None

        html = _decode_html(raw)
        results = self._parse_xueshu_results(html, max_results)
        return results   # 取数成功但一条没解析出来＝0 结果，不是通道故障；None 会让断路器把引擎记成不可用

    def _parse_xueshu_results(self, html: str, max_results: int) -> List[SearchResult]:
        """解析百度学术搜索结果"""
        results: List[SearchResult] = []

        # 百度学术结果模式：<div class="result">...<h3><a href="...">标题</a></h3>...<div class="c_abstract">摘要</div>
        item_pattern = re.compile(
            r'<div[^>]*class="[^"]*result[^"]*"[^>]*>(.*?)</div>\s*(?=<div[^>]*class="result|$)',
            re.DOTALL,
        )
        title_pattern = re.compile(r'<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.DOTALL)
        snippet_pattern = re.compile(r'<div[^>]*class="[^"]*c_abstract[^"]*"[^>]*>(.*?)</div>', re.DOTALL)
        author_pattern = re.compile(r'<span[^>]*class="[^"]*author[^"]*"[^>]*>(.*?)</span>', re.DOTALL)
        year_pattern = re.compile(r'<span[^>]*class="[^"]*year[^"]*"[^>]*>(.*?)</span>', re.DOTALL)

        for block in item_pattern.findall(html):
            if len(results) >= max_results:
                break

            title_match = title_pattern.search(block)
            if not title_match:
                continue

            url = _abs_url(title_match.group(1), self.SEARCH_URL)
            title = _text_of(title_match.group(2))
            if not title or not _is_http_url(url):   # 伪链接不是结果
                continue

            snippet = ''
            snippet_match = snippet_pattern.search(block)
            if snippet_match:
                snippet = _text_of(snippet_match.group(1))

            author = ''
            author_match = author_pattern.search(block)
            if author_match:
                author = _text_of(author_match.group(1))

            year = ''
            year_match = year_pattern.search(block)
            if year_match:
                year = _text_of(year_match.group(1))

            content_parts = []
            if snippet:
                content_parts.append(snippet)
            if author:
                content_parts.append(f"[作者] {author}")
            if year:
                content_parts.append(f"[年份] {year}")

            results.append(SearchResult(
                title=title,
                url=url,
                content='\n'.join(content_parts),
                source='baidu-xueshu',
                score=0.0,
                published_date=year,
                author=author,
                engine='baidu-xueshu',
                raw={
                    'content_type': 'academic_paper',
                    'year': year,
                },
            ))

        return results
