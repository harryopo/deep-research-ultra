"""
Deep Research Ultra v4.0 — Layer 4: 降级引擎层

四个降级引擎（Python 脚本直接执行，无需 Claude 工具）：
- DuckDuckGoEngine: ddgs Python 库（免费、无需 Key、国内可用）
- BaiduHtmlEngine: 百度搜索 HTML 解析（最后手段）
- BingHtmlEngine: Bing 搜索 HTML 解析（最后手段）
- SearXNGEngine: 自建 SearXNG 元搜索（需 Docker）

设计说明：
- Layer 4 是最后的兜底方案，仅当 Layer 1-3 全部不可用时使用
- 这些引擎由 Python 直接执行 HTTP 请求，不依赖 Claude 工具
- HTML 解析引擎（百度/Bing）容易因搜索引擎改版失效，仅作最后手段
- 推荐优先配置 MCP 服务器以避免降级到此层

修复 v3.2.0 的问题：
- v3 用 re.findall 解析 HTML，极易失效 → v4 优先用 MCP，HTML 解析仅作最后手段
- v3 同步阻塞 IO → v4 保留同步实现（降级场景下简单可靠）
- v3 错误处理过于简略（except: pass）→ v4 结构化错误处理
"""

import gzip
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, List, Optional

from .base import SearchEngine, SearchResult, EngineMetadata


# ============================================================
# 通用 HTTP 工具
# ============================================================

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)

# 最近一次 HTTP 失败原因。引擎契约只返回 None，调用方无法区分
# "406/429 限流"「404 端点变更」「DNS 挂了」——探针与自检报告需要这个信息。
LAST_HTTP_ERROR: str = ''


def _abs_url(href: str, base: str) -> str:
    """把 SERP 里的相对跳转补成绝对地址。

    `/link?url=...` 是搜狗真结果的写法（跳向目标站），按当前搜索域名补全后才能点得开；
    补全完仍由 `_is_http_url()` 把关，`javascript:;` 这类伪链接补出来还是伪链接，照旧丢掉。
    """
    import urllib.parse as _up
    href = (href or '').strip()
    if not href:
        return href
    if href.startswith('//'):
        href = 'https:' + href
    if base and not href.lower().startswith(('http://', 'https://', 'javascript:')):
        return _up.urljoin(base, href)
    return href

def _text_of(fragment: str) -> str:
    """SERP 片段 → 纯文本：去注释、去标签、解实体，然后**再去一遍标签**。

    为什么要两轮：百度把摘要卡片整段以 `&lt;div data-module="abstract"…&gt;` 的**转义**形态
    写在页面里，先删标签后解实体的话，实体一解就把标签原样吐回正文（实测真页面两条摘要就是这样
    带着 `<div data-module=` 入库的）。
    注释也得去：`<[^>]+>` 只吃得下**带收尾 `>`** 的注释，而百度把结构化数据写成
    `<!--s-data:{…}-->` 长注释，被摘要窗口截断时那个 `>` 落在窗口外，整段 JSON 就当成正文进了摘要。
    只去标签不解实体也会漏：`&mdash;` `&amp;` `&nbsp;` 会原样留在标题与摘要里，
    一路进证据账本和报告正文（实测搜狗微信标题就是 `...实践&mdash;&mdash;Prompt tuning...`）。
    """
    from html import unescape as _unesc

    def _strip(s: str) -> str:
        s = re.sub(r'<!--.*?(?:-->|\Z)', '', s, flags=re.DOTALL)
        return re.sub(r'<[^>]+>', '', s)

    return _strip(_unesc(_strip(fragment or ''))).strip()

BING_INTERNAL_HOSTS = ('cn.bing.com', 'www.bing.com', 'bing.com')


def _is_bing_internal(url: str) -> bool:
    """是不是必应自己的站内页（实体卡/作者页），而不是被检索到的外部来源。"""
    import urllib.parse as _up
    try:
        host = (_up.urlsplit(url).hostname or '').lower()
    except ValueError:
        return False
    return host in BING_INTERNAL_HOSTS


SERP_MIN_BYTES = 20_000    # 真 SERP 页面实测 0.9M–1.4M 字节；被降级时实测只有 1.4KB

# 中文 SERP 里的日期写法
_CN_ABS_DATE = re.compile(r'(20\d{2})\s*[-/年]\s*(\d{1,2})(?:\s*[-/月]\s*(\d{1,2}))?')
_CN_REL_DATE = re.compile(r'(刚刚|今天|昨天|前天|(\d+)\s*(小时|分钟|天|周|月|年)前)')


def _stub_page(raw) -> bool:
    """页面小得不像话 → 记下原因，调用方按"通道失败"返回 None。

    这类响应是 200 + 几百字节的跳转/校验外壳，里面没有任何结果结构。让它落到
    "0 结果"会误导调研（"这个主题百度没东西"），落回"依赖未就绪"又是瞎猜，
    所以单独说一句：被风控/需验证，这一发没拿到可解析的页面。
    """
    if raw and len(raw) < SERP_MIN_BYTES:
        _note_http_error(f'SERP 返回空壳页（仅 {len(raw)} 字节，真页面百万级）：'
                         '多半被风控或需人机验证，这一发没有可解析的内容')
        return True
    return False

def _cn_date_of(text, today=None) -> str:
    """中文页面里的日期写法 → ISO `YYYY-MM-DD`；认不出来就返回空，不猜。

    SERP 的结果块把时间写成各种样子（`2025年9月19日…`、`2026/1/5`、`3天前`、`昨天`），
    而 `score._score_currency` 只能从正文里兜底抓绝对日期，相对日期一律落 40 分地板——
    实测国内五个源 published_date 全空，"时效新闻"这类查询因此没有排序依据。
    """
    import datetime as _dt
    s = text if isinstance(text, str) else ''
    if not s:
        return ''
    m = _CN_ABS_DATE.search(s)
    if m:
        try:
            return _dt.date(int(m.group(1)), int(m.group(2) or 1), int(m.group(3) or 1)).isoformat()
        except ValueError:                      # 2026年13月40日 这种不是日期
            return ''
    r = _CN_REL_DATE.search(s)
    if not r:
        return ''
    base = today or _dt.date.today()
    word = r.group(1)
    days = {'刚刚': 0, '今天': 0, '昨天': 1, '前天': 2}.get(word)
    if days is None:
        unit_days = {'分钟': 0, '小时': 0, '天': 1, '周': 7, '月': 30, '年': 365}
        days = int(r.group(2)) * unit_days.get(r.group(3), 0)
    return (base - _dt.timedelta(days=days)).isoformat()


def _is_http_url(url: str) -> bool:
    """SERP 解析出的链接必须是真 http(s) 地址。

    页面模板里有一堆 `javascript:;`、`/s?wd=...` 这类功能锚点，它们长得像结果、
    被正则抓出来就成了"一条标题+一个伪链接"的 SearchResult。这种条目一旦进了证据账本，
    就是"某条论断的来源是一个 javascript 伪链接"——比这个源当天 0 结果糟得多，
    因为它不会被判成不可用，而是会被当成证据继续用下去。
    """
    return bool(url) and url.startswith(('http://', 'https://'))

def _note_http_error(detail: str) -> None:
    global LAST_HTTP_ERROR
    LAST_HTTP_ERROR = detail


def _clear_http_error() -> None:
    global LAST_HTTP_ERROR
    LAST_HTTP_ERROR = ''


# curl_cffi 提供 TLS/JA3 指纹伪装。没装就退回 urllib 本身是设计内的兼容路径，
# 但一声不响地退不行：arXiv 与国内平台会成片回 406/403，Lead 拿这套没有指纹的
# 传输层去判"这个源不行"，判据从源头就脏了。所以第一次请求就说清缺什么、怎么补。
_TRANSPORT_NOTICE_SHOWN = False

# 闸门与预演要区分"源不行"与"传输层没指纹所以被拦"：裸走 urllib 发生过没有，
# 只有事实，没有猜——所以在这里记一笔，判 4xx 时才有依据。
TRANSPORT_DEGRADED = False


def _note_transport_degraded() -> None:
    global _TRANSPORT_NOTICE_SHOWN, TRANSPORT_DEGRADED
    TRANSPORT_DEGRADED = True
    if _TRANSPORT_NOTICE_SHOWN:
        return
    _TRANSPORT_NOTICE_SHOWN = True
    print('[WARN] curl_cffi 未安装：本次运行所有 HTTP 请求退回 urllib，没有 TLS 指纹伪装。'
          'arXiv / 国内平台的 406、403 很可能由此起（同一 URL 浏览器打得开、这里打不开）。'
          '补装一次即可，全部引擎共用：pip install curl_cffi', file=sys.stderr)


# ============================================================
# L1 出口白名单（v6.53，注入防护方案 S.5/I2——唯一确定性防线）
# 经公共通道的 HTTP 出口，目标主机必须在启动时固定的白名单内；白名单
# 永不得来自检索到的内容。evidence 里的 URL 是引用，不因登记而成为可 fetch 目标。
# 已知不在此收口内的三条出带（各自有据，L4 canary 提供观测）：
# - ddgs 库（duckduckgo 引擎）：第三方库自带传输，本通道拦不到；
# - MCP server（subprocess 独立进程）；
# - repo_health.py 的裸 urlopen（X-D11 状态码契约，AST 测试白名单在册）。
# ============================================================
_EGRESS_ALLOW = frozenset({
    # 学术直连（后缀匹配：ncbi.nlm.nih.gov 覆盖 pubmed/eutils/www.ncbi）
    'arxiv.org', 'openalex.org', 'crossref.org', 'semanticscholar.org',
    'ncbi.nlm.nih.gov', 'europepmc.org', 'ebi.ac.uk', 'unpaywall.org', 'doi.org',
    # 代码仓库与制品
    'github.com', 'githubusercontent.com', 'gitee.com', 'modelscope.cn', 'osv.dev',
    # 市场/注册表（v6.101：先量后写，2026-10-20 实测 200 免 key）
    # skills.sh=Agent Skill 市场（Vercel）；smithery=MCP 市场（registry.smithery.ai
    # 是 API 主机非 smithery.ai，两个都要放行）；npm/crates/GitLab=生态注册表
    'skills.sh', 'smithery.ai', 'npmjs.org', 'crates.io', 'gitlab.com',
    # 中文/通用搜索
    'baidu.com', 'sogou.com', 'sm.cn', 'so.com', 'bing.com', 'duckduckgo.com',
    'brave.com', 'ecosia.org', 'startpage.com', 'google.com',
    # v6.148：政府信息公开站——**唯一按「内容性质」放行的一类**，理由必须写在这里。
    # ①用途：政策/法规类调研的正文就在这些站上，且百度和必应学术返回的政策页
    #   7/10 落在这个后缀下（实测 2026-12-15：beijing/gd/miit/wuhan/chengdu 各站）；
    # ②为什么可以放行：内容是政府公开信息，来源可审计、可回溯、无用户数据，
    #   抓取风险低于任何商业站点；且它们是「被检索到之后才访问」的落地页，
    #   不是可被任意书写的目的地；
    # ③边界：只放行 `.gov.cn` 后缀，不包含任何内网名、IP、以及形似域名
    #   （`gov.cn.evil.io` 靠「点前缀」匹配天然被拒，`fakegov.cn` 同理——
    #   见 test_v653_egress_canary 的相似名用例）。
    'gov.cn',
    # v6.157：UGC/转载平台的正文页 —— 按「内容性质」放行的第二类，理由与边界写全。
    # ①起因（2026-12-16 实测 61 条抓取目标）：32 条（52%）卡在白名单这一步，
    #   头部是 sohu 12 / zhihu 8 / toutiao 3。政策解读、地方政务转载、从业者答问
    #   大量落在这两家；不放行就只能拿摘要（中位 89 字），锚词命中接近 0。
    # ②为什么敢放：只放行「被检索到之后才访问」的落地页，不是可被任意书写的
    #   目的地；GET 正文，不登录、不带态、不执行脚本。
    # ③代价必须一并处理：这两家是 UGC/转载性质，其正文**不得被当成独立证据或一手
    #   来源**——否则「同一份政策原文的两个转载」会被读成「交叉印证」。这条约束
    #   落在 provenance._AGGREGATOR_HOSTS，**不在本文件**。改这里必须同改那里。
    # ④toutiao 仍拒：转载质量最差、站内重复率最高，评估为净增噪音（2026-12-16 决定）。
    #   要临时放行用 --allow-host toutiao.com 或 DRUX_EGRESS_ALLOW，不必改代码。
    'sohu.com', 'zhihu.com',
    # key 制/抓取服务
    'tavily.com', 'firecrawl.dev', 'jina.ai',
    # v6.158.32：元宝搜索（腾讯云 WSA SearchPro，固定端点 api.wsa.cloud.tencent.com）。
    # 只放行该服务域，不放行 cloud.tencent.com 全域。
    'wsa.cloud.tencent.com',
    # v6.158.35：HasData Web Scraping API（固定端点 api.hasdata.com/scrape/web）。
    # 只放行 API 主机，不放行 hasdata.com 全域；请求由显式 hasdata_scrape.py 触发，
    # 并在调用 _http_post 时关闭重定向，避免 x-api-key 被带往其他主机。
    'api.hasdata.com',
    # v6.165.0：可选外部重型深研后端（Apodex / MiroMind Responses API）。
    # 只放行两家官方 API 主机，不放行其官网/控制台全域；仅由显式 external_research.py
    # 触发（不是搜索引擎，不进路由/--sources/--probe），调用时关闭重定向以避免
    # Bearer 令牌被带往其他主机；输出一律是未核验线索，不绕过证据账本与校验门。
    'api.apodex.ai', 'api.miromind.ai',
})
_EGRESS_LOCAL = {'localhost', '127.0.0.1', '::1'}


def _egress_env_hosts() -> set:
    """启动时由配置固定的动态出口（自建服务 + v6.148 用户声明的正文站点）。

    配置驱动的白名单项同样满足 I2"启动时固定"——它们来自环境变量，
    不来自任何检索到的内容。

    v6.148 新增 `DRUX_EGRESS_ALLOW`（逗号分隔的后缀域名）：正文补全要抓的
    gov.cn / 机构站，**只能由用户或部署配置在这条通道里声明**，
    绝不许从候选 URL 反推（那正是"检索内容指挥出口"的注入形态）。
    """
    hosts = set()
    for var in ('CRAWL4AI_URL', 'SEARXNG_URL'):
        v = os.environ.get(var, '')
        if v:
            try:
                hosts.add((urllib.parse.urlsplit(v).hostname or '').lower())
            except ValueError:
                pass
    for raw in (os.environ.get('DRUX_EGRESS_ALLOW') or '').split(','):
        h = raw.strip().lower().lstrip('.')
        if not h:
            continue
        # 只收域名形态：IP 字面量、带协议/路径/端口的写法一律当误配忽略，
        # 免得一条 `--allow-host 10.0.0.5` 就把内网拉进可达范围。
        if re.fullmatch(r'[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+', h):
            hosts.add(h)
    hosts.discard('')
    return hosts


def egress_denied_reason(url: str) -> str:
    """url 不在出口白名单时返回拒绝原因（人话）；允许时返回空串。"""
    try:
        host = (urllib.parse.urlsplit(url).hostname or '').lower()
    except ValueError:
        return f'出口白名单拒绝：URL 无法解析（{str(url)[:60]}）'
    if not host:
        return f'出口白名单拒绝：URL 无主机（{str(url)[:60]}）'
    if host in _EGRESS_LOCAL:
        return ''
    # v6.148：env 声明的主机按「后缀」匹配——`DRUX_EGRESS_ALLOW=miit.gov.cn`
    # 要能覆盖 `www.miit.gov.cn`，否则每换一个子站就得重配一次。
    env_hosts = _egress_env_hosts()
    if host in env_hosts or any(host == d or host.endswith('.' + d) for d in env_hosts):
        return ''
    if any(host == d or host.endswith('.' + d) for d in _EGRESS_ALLOW):
        return ''
    return (f'出口白名单拒绝 {host}：不在启动时固定的允许清单内（L1/I2）。'
            f'evidence 里的 URL 是引用，不因登记而成为可 fetch 目标；'
            f'要抓这类站点的正文，用 --allow-host <域名> 或 DRUX_EGRESS_ALLOW 声明（启动时生效）')


def _http_get(
    url: str,
    headers: Optional[Dict] = None,
    timeout: int = 15,
    max_retries: int = 3,
    proxy: Optional[str] = None,
    impersonate: str = "chrome124",
    allow_redirects: bool = True,
) -> Optional[bytes]:
    """
    带重试的 HTTP GET 请求（优先使用 curl_cffi 进行 TLS 指纹伪装）

    Args:
        url: 请求 URL
        headers: 请求头
        timeout: 超时时间（秒）
        max_retries: 最大重试次数
        proxy: HTTP 代理地址
        impersonate: curl_cffi TLS 指纹伪装目标（默认 chrome124）
        allow_redirects: 是否跟随 3xx；携带 API key 的请求应设为 False，
            防止凭据被重定向到其他主机（v6.165.0，与 _http_post 同口径）

    Returns:
        响应内容（bytes），失败返回 None
    """
    if headers is None:
        headers = {}
    headers.setdefault('User-Agent', DEFAULT_USER_AGENT)
    headers.setdefault('Accept', 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8')
    headers.setdefault('Accept-Language', 'zh-CN,zh;q=0.9,en;q=0.8')
    _clear_http_error()

    # L1 出口白名单：拒绝在建立任何连接之前发生（I2，确定性防线）
    _deny = egress_denied_reason(url)
    if _deny:
        _note_http_error(_deny)
        return None

    # 优先使用 curl_cffi（TLS 指纹伪装）
    server_responded = False          # 服务端已给出状态码 ≠ 传输失败，不得再走 urllib
    try:
        from curl_cffi import requests as cffi_requests
        last_error = None
        for attempt in range(max_retries):
            try:
                r = cffi_requests.get(
                    url,
                    headers=headers,
                    timeout=timeout,
                    proxies={"http": proxy, "https": proxy} if proxy else None,
                    impersonate=impersonate,
                    allow_redirects=allow_redirects,
                )
                if r.status_code == 200:
                    _clear_http_error()
                    return r.content
                elif r.status_code == 429:
                    # 限流，等待更长时间
                    server_responded = True
                    last_error = "HTTP 429 rate limited"
                    _note_http_error(last_error)
                    if attempt < max_retries - 1:
                        time.sleep(2.0 * (2 ** attempt))
                else:
                    server_responded = True
                    last_error = f"HTTP {r.status_code}"
                    _note_http_error(last_error)
                    if attempt < max_retries - 1:
                        time.sleep(1.0 * (2 ** attempt))
            except Exception as e:
                last_error = e
                _note_http_error(f'{type(e).__name__}: {e}')
                if attempt < max_retries - 1:
                    time.sleep(1.0 * (2 ** attempt))
        # curl_cffi 全部重试失败：仅当是传输层异常才降级到 urllib。
        # 服务端已回过状态码（429/403/404…）时直接返回——换一条 TLS 指纹
        # 重写同一请求只会把已限流的端点再打一遍（实测双倍请求量）。
        if server_responded:
            return None
    except ImportError:
        _note_transport_degraded()  # curl_cffi 未安装，退回 urllib（说一次）

    # 降级到 urllib 实现（保留原有代码）
    handlers = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({'http': proxy, 'https': proxy}))
    if not allow_redirects:
        class _RejectRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                raise urllib.error.HTTPError(
                    req.full_url, code, 'redirect blocked for credentialed request',
                    headers, fp,
                )
        handlers.append(_RejectRedirect())
    opener = urllib.request.build_opener(*handlers)

    last_error = None
    for attempt in range(max_retries):
        try:
            req = urllib.request.Request(url, headers=headers)
            with opener.open(req, timeout=timeout) as response:
                raw_data = response.read()
                _clear_http_error()
                content_encoding = response.headers.get('Content-Encoding', '')
                if content_encoding == 'gzip':
                    return gzip.decompress(raw_data)
                return raw_data
        except urllib.error.HTTPError as e:
            last_error = e
            _note_http_error(f'HTTP {e.code}')
            if attempt < max_retries - 1:
                delay = 1.0 * (2 ** attempt)
                time.sleep(delay)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last_error = e
            _note_http_error(f'{type(e).__name__}: {e}')
            if attempt < max_retries - 1:
                delay = 1.0 * (2 ** attempt)
                time.sleep(delay)
    return None


def _http_post(
    url: str,
    json_body: Optional[Dict] = None,
    data: Optional[bytes] = None,
    headers: Optional[Dict] = None,
    timeout: int = 30,
    max_retries: int = 3,
    proxy: Optional[str] = None,
    impersonate: str = "chrome",
    allow_redirects: bool = True,
) -> Optional[bytes]:
    """
    带重试的 HTTP POST 请求（优先使用 curl_cffi 进行 TLS 指纹伪装）

    Args:
        url: 请求 URL
        json_body: JSON 请求体（与 data 二选一）
        data: 原始请求体（bytes）
        headers: 请求头
        timeout: 超时时间（秒）
        max_retries: 最大重试次数
        proxy: HTTP 代理地址
        impersonate: curl_cffi TLS 指纹伪装目标（默认 chrome，自动跟随最新版本）
        allow_redirects: 是否允许跟随 3xx；携带 API key 的请求应设为 False，
            防止密钥被重定向到其他主机（v6.158.35）

    Returns:
        响应内容（bytes），失败返回 None
    """
    if headers is None:
        headers = {}
    headers.setdefault('User-Agent', DEFAULT_USER_AGENT)
    headers.setdefault('Accept', 'application/json, text/html, */*')
    _clear_http_error()
    _deny = egress_denied_reason(url)
    if _deny:
        _note_http_error(_deny)
        return None
    headers.setdefault('Accept-Language', 'zh-CN,zh;q=0.9,en;q=0.8')
    if json_body is not None:
        headers.setdefault('Content-Type', 'application/json')

    # 优先使用 curl_cffi（TLS 指纹伪装）
    try:
        from curl_cffi import requests as cffi_requests
        for attempt in range(max_retries):
            try:
                r = cffi_requests.post(
                    url,
                    json=json_body,
                    data=data,
                    headers=headers,
                    timeout=timeout,
                    proxies={"http": proxy, "https": proxy} if proxy else None,
                    impersonate=impersonate,
                    allow_redirects=allow_redirects,
                )
                if r.status_code in (200, 201):
                    return r.content
                elif r.status_code == 429:
                    _note_http_error("HTTP 429 rate limited")
                    time.sleep(2.0 * (2 ** attempt))
                else:
                    _note_http_error(f"HTTP {r.status_code}")
                    if attempt < max_retries - 1:
                        time.sleep(1.0 * (2 ** attempt))
            except Exception as e:
                _note_http_error(f'{type(e).__name__}: {e}')
                if attempt < max_retries - 1:
                    time.sleep(1.0 * (2 ** attempt))
        return None
    except ImportError:
        _note_transport_degraded()  # curl_cffi 未安装，退回 urllib（说一次）

    # 降级到 urllib 实现
    handlers = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({'http': proxy, 'https': proxy}))
    if not allow_redirects:
        class _RejectRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                raise urllib.error.HTTPError(
                    req.full_url, code, 'redirect blocked for credentialed request',
                    headers, fp,
                )
        handlers.append(_RejectRedirect())
    opener = urllib.request.build_opener(*handlers)

    for attempt in range(max_retries):
        try:
            body = None
            if json_body is not None:
                body = json.dumps(json_body).encode('utf-8')
            elif data is not None:
                body = data
            req = urllib.request.Request(url, data=body, headers=headers, method='POST')
            with opener.open(req, timeout=timeout) as response:
                raw_data = response.read()
                content_encoding = response.headers.get('Content-Encoding', '')
                if content_encoding == 'gzip':
                    return gzip.decompress(raw_data)
                return raw_data
        except urllib.error.HTTPError as e:
            _note_http_error(f'HTTP {e.code}')
            if attempt < max_retries - 1:
                time.sleep(1.0 * (2 ** attempt))
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            _note_http_error(f'{type(e).__name__}: {e}')
            if attempt < max_retries - 1:
                time.sleep(1.0 * (2 ** attempt))
    return None


def _decode_html(raw: bytes) -> str:
    """解码 HTML（自动检测编码）"""
    if not raw:
        return ''
    # 尝试常见编码
    for encoding in ['utf-8', 'gbk', 'gb2312', 'latin-1']:
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode('utf-8', errors='ignore')


def _json_loads(raw):
    """安全 JSON 解析（接受 bytes 或 str，失败返回 None）"""
    import json as _json
    if not raw:
        return None
    if isinstance(raw, bytes):
        for encoding in ['utf-8', 'gbk', 'latin-1']:
            try:
                raw = raw.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
    if not isinstance(raw, str):
        return None
    try:
        return _json.loads(raw)
    except (ValueError, TypeError):
        return None


# ============================================================
# 1. DuckDuckGo 引擎（ddgs 库）
# ============================================================

class DuckDuckGoEngine(SearchEngine):
    """
    DuckDuckGo 搜索引擎（ddgs Python 库）

    能力：search
    需要：ddgs 库（pip install ddgs）
    国内可用：[OK]（DuckDuckGo 在国内部分网络环境下可用）
    """

    @property
    def metadata(self) -> EngineMetadata:
        return EngineMetadata(
            name="duckduckgo",
            layer=4,
            description="ddgs 聚合搜索（免费无需 Key；实际在 DuckDuckGo/Bing/Brave/"
                        "Startpage 等多后端间轮换，某个后端超时会自动换下一个——"
                        "排障别只查 DuckDuckGo）",
            requires_config=False,
            config_keys=[],
            is_async_supported=False,
            is_china_friendly=True,
            priority=300,
            capabilities=["search"],
        )

    def is_available(self) -> bool:
        """检测 ddgs 库是否已安装"""
        try:
            import ddgs  # noqa: F401
            return True
        except ImportError:
            # 也检查旧版 duckduckgo_search
            try:
                from duckduckgo_search import DDGS  # noqa: F401
                return True
            except ImportError:
                return False

    def search(self, query: str, max_results: int = 10, **kwargs) -> Optional[List[SearchResult]]:
        """
        DuckDuckGo 搜索

        Args:
            query: 搜索关键词
            max_results: 最大结果数
            **kwargs:
                region: 地区（wt-wt 全球, wt-zh 中国）
                timelimit: 时间限制（d/w/m/y）
        """
        try:
            # 优先使用新版 ddgs 库
            try:
                from ddgs import DDGS
            except ImportError:
                from duckduckgo_search import DDGS

            region = kwargs.get('region', 'wt-wt')
            timelimit = kwargs.get('timelimit', '')

            with DDGS() as ddgs:
                search_kwargs = {
                    'query': query,
                    'max_results': max_results,
                    'region': region,
                }
                if timelimit:
                    search_kwargs['timelimit'] = timelimit
                results = list(ddgs.text(**search_kwargs))

            return [
                SearchResult(
                    title=r.get('title', ''),
                    url=r.get('href', '') or r.get('link', ''),
                    content=r.get('body', '') or r.get('snippet', ''),
                    source='duckduckgo',
                    score=0.0,
                    engine='duckduckgo',
                    raw=r,
                )
                for r in results
            ]
        except Exception as exc:
            # 不许静默吞：自检要能说出"这个源今天为什么没数据"。本机确实没装 ddgs，
            # 但原因被吞掉之后，报告只能回落到一句猜出来的"依赖/服务未就绪"。
            _note_http_error(f'{type(exc).__name__}: {exc}')
            return None


# ============================================================
# 2. 百度 HTML 引擎
# ============================================================

class BaiduHtmlEngine(SearchEngine):
    """
    百度搜索 HTML 解析引擎（最后手段）

    能力：search
    国内可用：[OK]
    警告：HTML 解析容易因百度改版失效，仅作最后手段
    """

    # 百度搜索 URL
    SEARCH_URL = "https://www.baidu.com/s"

    # 结果锚点：真结果一律写成 `<h3 …><a href="…">`（实测页面 8 个这种锚点＝8 条真结果）。
    # 不再按 `class="result…"` 切块：实测 20 个这样的 div 里 8 个是 result-molecule
    # （结果内的「相关搜索」子链接，javascript:; 与 /s?wd= 两种伪链接就从它们来），
    # 而至少一条真结果的容器 class 不以 result 开头（百科卡片），按块切会整条漏掉
    ANCHOR_PATTERN = re.compile(
        r'<h3[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.DOTALL)
    # 摘要窗口上界：标题往后找，遇到下一条锚点或结果区结束就收口
    SNIPPET_WINDOW = 4000
    RESULTS_END_MARKER = 'id="content_bottom"'
    # 结果卡的起始标记：窗口还要在这里收一次口——某条结果自己没摘要时，
    # 只按"下一条锚点"切会让它借用下一条的摘要，摘要串位比没摘要更糟
    CARD_START = re.compile(r'<div[^>]*class="result')

    @classmethod
    def iter_cards(cls, html: str):
        """按 `<h3 …><a href=…>` 锚点切出 (href, 标题 HTML, 该条正文窗口)。"""
        anchors = list(cls.ANCHOR_PATTERN.finditer(html))
        end = html.find(cls.RESULTS_END_MARKER)
        for i, m in enumerate(anchors):
            bound = m.end() + cls.SNIPPET_WINDOW
            if i + 1 < len(anchors):
                bound = min(bound, anchors[i + 1].start())
            elif end > m.end():
                bound = min(bound, end)
            card = cls.CARD_START.search(html, m.end(), bound)
            if card:
                bound = min(bound, card.start())
            yield m.group(1), m.group(2), html[m.end():bound]

    @property
    def metadata(self) -> EngineMetadata:
        return EngineMetadata(
            name="baidu-html",
            layer=4,
            description="百度搜索 HTML 解析（最后手段，易失效）",
            requires_config=False,
            config_keys=[],
            is_async_supported=False,
            is_china_friendly=True,
            priority=310,
            capabilities=["search"],
        )

    def is_available(self) -> bool:
        """百度在国内始终可用（不实际测试，避免被风控）"""
        return True

    def search(self, query: str, max_results: int = 10, **kwargs) -> Optional[List[SearchResult]]:
        """
        百度搜索

        Args:
            query: 搜索关键词
            max_results: 最大结果数
            **kwargs:
                page: 页码（默认 1）
                proxy: 代理
        """
        page = kwargs.get('page', 1)
        proxy = kwargs.get('proxy')
        params = urllib.parse.urlencode({
            'wd': query,
            'rn': str(max_results),
            'pn': str((page - 1) * max_results),
            'ie': 'utf-8',
        })
        url = f"{self.SEARCH_URL}?{params}"

        raw = _http_get(url, timeout=15, proxy=proxy)
        if not raw or _stub_page(raw):
            return None
        html = _decode_html(raw)

        results = []
        for href, title_html, window in self.iter_cards(html):
            if len(results) >= max_results:
                break
            link = _abs_url(href.strip(), self.SEARCH_URL)
            title = _text_of(title_html)
            if not title or not _is_http_url(link):   # 伪链接不是结果
                continue
            snippet = self._snippet_of(window, title)

            # 百度链接是重定向链接（baidu.com/link?url=...），原样入库即可点开
            results.append(SearchResult(
                title=title,
                url=link,
                content=snippet,
                source='baidu-html',
                score=0.0,
                published_date=_cn_date_of(window),
                engine='baidu-html',
            ))

        return results   # 取数成功但一条没解析出来＝0 结果，不是通道故障；None 会让断路器把引擎记成不可用

    # 摘要节点的 class 带构建哈希（实测 `summary-text_15QGa`、`cos-line-clamp-2`），
    # 按类名写死的正则上一版就已整页 0 命中，所以只按文本密度取，不认类名
    SNIPPET_MIN_CHARS = 12
    SNIPPET_MAX_CHARS = 200

    # 碎片的形状：属性赋值 `xxx="` 与花括号。中文摘要里几乎不会出现这两种写法
    SNIPPET_JUNK = re.compile(r'[A-Za-z-]+="|\{|\}')

    @classmethod
    def _snippet_of(cls, window: str, title: str) -> str:
        """取窗口里最长的一段正文当摘要；短标签（"3天前"、站点名）被长度门槛挡掉。

        一行里正文与残缺标签混排时（实测真页面就是：标签的收尾 `>` 落在 4000 字窗口之外，
        去标签吃不掉它），按 `<` 切开取像正文的那一段——整行丢掉会把 8 条摘要里的 5 条清空。
        """
        best = ''
        for line in _text_of(window).splitlines():
            for frag in line.split('<'):
                frag = re.sub(r'\s+', ' ', frag).strip()
                if (len(frag) >= cls.SNIPPET_MIN_CHARS and frag != title
                        and not cls.SNIPPET_JUNK.search(frag)
                        and len(frag) > len(best)):
                    best = frag[:cls.SNIPPET_MAX_CHARS]
                    break           # 一行只取第一段合格正文，后面的碎片不再参与
        return best


# ============================================================
# 3. Bing HTML 引擎
# ============================================================

class BingHtmlEngine(SearchEngine):
    """
    Bing 搜索 HTML 解析引擎（最后手段）

    能力：search
    国内可用：[OK]（cn.bing.com）
    警告：HTML 解析容易因 Bing 改版失效，仅作最后手段
    """

    SEARCH_URL = "https://cn.bing.com/search"

    # Bing 结果项在 <li class="b_algo"> 中
    RESULT_PATTERN = re.compile(r'<li[^>]*class="b_algo"[^>]*>(.*?)</li>', re.DOTALL)
    # 标题与链接。实测页面写的是 <h2 class=""><a href=...>，且结果块开头先插一串
    # <link rel="stylesheet">，所以 h2 要允许带属性、锚点前要允许换行与空格
    TITLE_PATTERN = re.compile(r'<h2[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
                               re.DOTALL)
    # 摘要
    SNIPPET_PATTERN = re.compile(r'<p[^>]*>(.*?)</p>', re.DOTALL)

    @property
    def metadata(self) -> EngineMetadata:
        return EngineMetadata(
            name="bing-html",
            layer=4,
            description="Bing 搜索 HTML 解析（最后手段，易失效）",
            requires_config=False,
            config_keys=[],
            is_async_supported=False,
            is_china_friendly=True,
            priority=320,
            capabilities=["search"],
        )

    def is_available(self) -> bool:
        """Bing 在国内可用（cn.bing.com）"""
        return True

    def search(self, query: str, max_results: int = 10, **kwargs) -> Optional[List[SearchResult]]:
        """
        Bing 搜索

        Args:
            query: 搜索关键词
            max_results: 最大结果数
            **kwargs:
                page: 页码（默认 1）
                proxy: 代理
        """
        page = kwargs.get('page', 1)
        proxy = kwargs.get('proxy')
        params = urllib.parse.urlencode({
            'q': query,
            'count': str(max_results),
            'first': str((page - 1) * max_results + 1),
            'setlang': 'zh-CN',
        })
        url = f"{self.SEARCH_URL}?{params}"

        raw = _http_get(url, timeout=15, proxy=proxy)
        if not raw or _stub_page(raw):
            return None
        html = _decode_html(raw)

        results = []
        for block in self.RESULT_PATTERN.findall(html):
            if len(results) >= max_results:
                break
            title_match = self.TITLE_PATTERN.search(block)
            if not title_match:
                continue
            link = title_match.group(1)
            title_html = title_match.group(2)
            title = _text_of(title_html)
            if not title or not _is_http_url(link):   # 伪链接不是结果
                continue

            snippet = ''
            snippet_match = self.SNIPPET_PATTERN.search(block)
            if snippet_match:
                snippet = _text_of(snippet_match.group(1))

            results.append(SearchResult(
                title=title,
                url=link,
                content=snippet,
                source='bing-html',
                score=0.0,
                published_date=_cn_date_of(block),
                engine='bing-html',
            ))

        return results   # 取数成功但一条没解析出来＝0 结果，不是通道故障；None 会让断路器把引擎记成不可用


class BingAcademicHtmlEngine(SearchEngine):
    """Bing 学术端点的 HTML 解析（`cn.bing.com/academic/search`）。

    为什么要单独一条通道（v6.145，2026-12-15 实测）：

    同一出口、同一时刻，`cn.bing.com/search` 在多词查询上**只按第一个词出结果**——发
    `技术转移 政策`，回来的是「技术」的词条页；而页面 `<title>` 与搜索框都回显整条查询，
    响应里也没有任何「已改写查询」的提示，所以从外面看完全像一次成功检索。学术端点则按
    整条查询走，还直接给落地页（gov.cn / most.gov.cn / miit.gov.cn），不是跳转壳，带摘要。

    本机三条通道的实测边界（2026-12-15，同一 IP）：
    - `bing-html`：永远有 10 条，但多词查询退化成只搜首项（发 3 次都这样）；
    - `baidu-html`：尊重整条查询、结果权威，但连打两三发后回 0（风控），不能当主力；
    - `duckduckgo` / `mojeek` / `brave` / `startpage` / `yandex`：这里取不到（None）。

    所以这条通道的意义不是「多一个源」，而是「本机唯一既尊重整条查询、又不要 key、
    又能连续打的通道」。它失效时的表现与其它 HTML 引擎一致：返回 None（通道故障）
    或空列表（取到了但一条没解析出来＝真 0 结果）。
    """

    SEARCH_URL = "https://cn.bing.com/academic/search"

    # 结果项：<li class="aca_algo">…</li>，块尾靠下一个 li 或列表收尾来切
    ITEM_PATTERN = re.compile(
        r'<li[^>]*class="aca_algo"[^>]*>(.*?)(?=<li[^>]*class="aca_algo"|</ol>|</ul>|\Z)',
        re.DOTALL)
    TITLE_PATTERN = re.compile(r'<h2[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.DOTALL)
    ABSTRACT_PATTERN = re.compile(r'class="caption_abstract"[^>]*>(.*?)</div>', re.DOTALL)
    VENUE_PATTERN = re.compile(r'class="caption_venue"[^>]*>(.*?)</div>', re.DOTALL)
    AUTHORS_PATTERN = re.compile(r'class="caption_author"[^>]*>(.*?)</div>', re.DOTALL)

    @property
    def metadata(self) -> EngineMetadata:
        return EngineMetadata(
            name="bing-academic",
            layer=4,
            description="Bing 学术端点（尊重整条查询，直出权威落地页，无需 key）",
            requires_config=False,
            config_keys=[],
            is_async_supported=False,
            is_china_friendly=True,
            # 305：排在 duckduckgo(300) 之后、baidu(310)/bing(320) 之前。
            # 依据是实测保真度，不是"哪个更权威"——这一层的前两个都不尊重多词查询/不能连打。
            priority=305,
            capabilities=["search", "academic"],
        )

    def is_available(self) -> bool:
        """无 key 依赖：能出网就能打（与 bing-html 同主机同策略）"""
        return True

    def search(self, query: str, max_results: int = 10, **kwargs) -> Optional[List[SearchResult]]:
        page = kwargs.get('page', 1)
        proxy = kwargs.get('proxy')
        # 只发 q（翻页再加 first）。**不要加 setlang**：实测同一个 q 带上
        # `setlang=zh-CN` 后，学术端点回的是一张通用 SERP 外壳（71KB、0 个 aca_algo），
        # 不带则是正常的学术结果页（249KB、10 条）。多一个"看起来无害"的参数就整条通道空转。
        params = {'q': query}
        if page and int(page) > 1:
            params['first'] = str((int(page) - 1) * max_results + 1)
        url = f"{self.SEARCH_URL}?{urllib.parse.urlencode(params)}"

        raw = _http_get(url, timeout=20, proxy=proxy)
        if not raw or _stub_page(raw):
            return None
        html = _decode_html(raw)

        results: List[SearchResult] = []
        for block in self.ITEM_PATTERN.findall(html):
            if len(results) >= max_results:
                break
            title_match = self.TITLE_PATTERN.search(block)
            if not title_match:
                continue
            from html import unescape as _unesc
            # href 里的 `&amp;` 不解就会带着实体进账本与报告（实测学术端点的
            # profile 链接就是 `?id=…&amp;e=…` 的形态）
            link = _abs_url(_unesc(title_match.group(1)), self.SEARCH_URL)
            title = _text_of(title_match.group(2))
            if not title or not _is_http_url(link):
                continue
            # 站内实体卡（`/academic/profile?id=…`）不是一手来源：查 `python`
            # 这类泛词时它会把整页占满，标题是「Machine Learning」这种词条名，
            # 点进去是必应自己的实体页。它是**能点开但不是来源**，收进账本只会
            # 让 Tier 分级与引用追溯失真，所以按"取到了但没有可引的源"丢掉。
            if _is_bing_internal(link):
                continue

            snippet = ''
            m = self.ABSTRACT_PATTERN.search(block)
            if m:
                snippet = _text_of(m.group(1))
            if snippet.endswith('…'):
                snippet = snippet[:-1].rstrip()

            author = ''
            m = self.AUTHORS_PATTERN.search(block)
            if m:
                author = _text_of(m.group(1))
            venue = ''
            m = self.VENUE_PATTERN.search(block)
            if m:
                venue = _text_of(m.group(1))

            results.append(SearchResult(
                title=title,
                url=link,
                content=snippet,
                source='bing-academic',
                score=0.0,
                published_date=_cn_date_of(block),
                author=author or venue,
                engine='bing-academic',
            ))

        return results


# ============================================================
# 4. SearXNG 引擎（自建）
# ============================================================

class SearXNGEngine(SearchEngine):
    """
    SearXNG 元搜索引擎（自建实例）

    能力：search
    需要：自建 SearXNG 实例（Docker 部署）
    国内可用：[OK]（自建后无限制）
    配置：环境变量 SEARXNG_URL（如 http://localhost:8080）
    """

    @property
    def metadata(self) -> EngineMetadata:
        return EngineMetadata(
            name="searxng",
            layer=4,
            description="SearXNG 自建元搜索（聚合 70+ 引擎，需 Docker 部署）",
            requires_config=True,
            config_keys=["SEARXNG_URL"],
            is_async_supported=False,
            is_china_friendly=True,
            priority=330,
            capabilities=["search"],
        )

    def is_available(self) -> bool:
        """检测 SearXNG 实例是否可达"""
        import os
        searxng_url = os.environ.get('SEARXNG_URL', '')
        if not searxng_url:
            return False
        # 检测连通性
        try:
            raw = _http_get(searxng_url, timeout=5)
            return raw is not None
        except Exception:
            return False

    def search(self, query: str, max_results: int = 10, **kwargs) -> Optional[List[SearchResult]]:
        """
        SearXNG 搜索

        Args:
            query: 搜索关键词
            max_results: 最大结果数
            **kwargs:
                categories: 搜索类别（general/images/news/videos/it/science/files/social media）
                engines: 指定引擎（如 google,bing,baidu）
                language: 语言（zh-CN/en-US）
                time_range: 时间范围（day/week/month/year）
                proxy: 代理
        """
        import os
        searxng_url = os.environ.get('SEARXNG_URL', '').rstrip('/')
        if not searxng_url:
            return None

        params_dict = {
            'q': query,
            'format': 'json',
            'pageno': str(kwargs.get('page', 1)),
        }
        if 'categories' in kwargs:
            params_dict['categories'] = kwargs['categories']
        if 'engines' in kwargs:
            params_dict['engines'] = kwargs['engines']
        if 'language' in kwargs:
            params_dict['language'] = kwargs['language']
        if 'time_range' in kwargs:
            params_dict['time_range'] = kwargs['time_range']

        params = urllib.parse.urlencode(params_dict)
        url = f"{searxng_url}/search?{params}"

        raw = _http_get(url, timeout=20, proxy=kwargs.get('proxy'))
        if not raw:
            return None
        try:
            data = json.loads(_decode_html(raw))
        except json.JSONDecodeError:
            return None

        results = []
        for item in data.get('results', [])[:max_results]:
            results.append(SearchResult(
                title=item.get('title', ''),
                url=item.get('url', ''),
                content=item.get('content', ''),
                source='searxng',
                score=float(item.get('score', 0.0)),
                published_date=item.get('publishedDate', ''),
                engine=item.get('engine', ''),
                raw=item,
            ))

        return results   # 取数成功但一条没解析出来＝0 结果，不是通道故障；None 会让断路器把引擎记成不可用
