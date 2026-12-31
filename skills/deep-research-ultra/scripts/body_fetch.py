#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v6.148 候选正文补全：给判定器喂正文，并给每条候选记一个「内容完整性状态」。

**为什么单独成模块，而不是再造一个抓取器**

取正文的能力仓库里一直有：`ledger._fetch_body()` 组合了 `_http_get` / `_decode_html` /
`_text_of` 三层（带 timeout=45、max_retries=2）。但它只服务 `content_identity()`
（跨主机判同一份内容），**候选池从来没有补过正文**。2026-12-15 的政策事故实测：
20 条候选的 `content` 平均只有 **85 字符**（标题 + 一句摘要），
而其中 7 条用普通 HTTP 就能抓到 2537–4689 字；同一份 `CraapScorer` 拿正文重算，
过 50 分线的从 1 条变 7 条。

所以这一版不新写抓取器，只做两件事：
① 把已有能力接到**打分之前**（`research.py` 第 4 步 CRAAP 评分前）；
② 给每条候选落一个六态状态，让「没取到正文」这件事本身可见、可计数、可追责。

**六态**（照 GPT 外部评审给的分类，`BODY_EXTRACTED` 只代表**页面正文**读到了，
不代表 PDF/Word 附件读过——附件单独计数，不冒充正文）

**边界照实说**
- 只抓原始 HTML，**不做 JS 渲染**；服务端渲染的政策页能抓，JS 壳会落 `PARTIAL_TEXT`/`FETCH_FAILED`。
- **不解析 robots.txt**：一次调研最多抓 24 条、3 并发、带正常 UA 与 Accept-Language，
  属于少量人工等价访问；不伪装、不撞站内搜索接口。这个取舍写在这里，免得以后被当成"没想到"。
- 抓到的文本可能混着导航与页脚。文献一致的结论是：**给检索用时，丢掉四分之一正文比带着页脚更糟**
  （trafilatura 的 precision/recall 取舍即此）。所以只判「像不像壳」，不做激进裁剪。
- 覆盖对象是 `body_text`，**不是** `content`——`content` 仍是引擎给的摘要，
  下游报告/markdown/HTML 的输出形态一个字都不变。判定器读 `body_text or content`。
"""
from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
import urllib.parse
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------- 六态
METADATA_ONLY = 'METADATA_ONLY'      # 只有标题/作者/DOI 这类元数据，没有可读文本
SNIPPET_ONLY = 'SNIPPET_ONLY'        # 只有搜索引擎给的一句话摘要
ABSTRACT_ONLY = 'ABSTRACT_ONLY'      # 有摘要（学术库），但没有正文
PARTIAL_TEXT = 'PARTIAL_TEXT'        # 抓到了，但像壳（跳转页/风控页/板块导航）
BODY_EXTRACTED = 'BODY_EXTRACTED'    # 页面正文拿到了，且过空壳判据
FETCH_FAILED = 'FETCH_FAILED'        # 尝试抓了，没拿到

ALL_STATUSES: Tuple[str, ...] = (
    METADATA_ONLY, SNIPPET_ONLY, ABSTRACT_ONLY,
    PARTIAL_TEXT, BODY_EXTRACTED, FETCH_FAILED,
)

# ---------------------------------------------------------------- 判据常量
# 正文下限：readability 的 charThreshold 默认 500 字符，低于它直接判"没有正文"；
# 中文一个字就是一个字符，400 字已相当于 2–3 段实质内容，所以取 400 而不是 500。
MIN_BODY_CHARS = 400
# 摘要下限：学术库摘要通常 120 字以上；低于它的"摘要"其实是搜索片段。
MIN_ABSTRACT_CHARS = 120
# 壳判据：命中导航词的句子占比超过这个数，就算板块导航而不是正文。
# 取 0.5（宽松）——政策页页头页脚本来就带「首页/当前位置/版权所有」，
# 收紧会把真正文误杀成空壳，与「宁可带页脚也不丢正文」的取舍相反。
NAV_RATIO_LIMIT = 0.5
# 连续抓失败几次就熔断：一次调研里成片超时可能意味着整站不可达或本机出口有问题，
# 硬撑到预算耗尽只是把等待时间拉长，不会多抓到东西。
MAX_CONSEC_FAIL = 3

DEFAULT_LIMIT = 24
DEFAULT_BUDGET_SEC = 90.0
DEFAULT_WORKERS = 3
DEFAULT_TIMEOUT = 10

_ACADEMIC_HINTS = ('openalex', 'crossref', 'semantic', 's2', 'arxiv',
                   'pubmed', 'dblp', 'scholar')
_ATTACHMENT_SUFFIX = ('.pdf', '.doc', '.docx', '.xls', '.xlsx',
                      '.ppt', '.pptx', '.zip', '.rar', '.7z')
# 导航词只收**强特征**。'注册'/'登录'/'导航' 一律不要：政策正文里
# 「省内注册的独立法人」「登录系统申报」都是正常话，收进来会把正文判成壳。
# 英文按词边界匹，否则 'Sign' 会命中 'Signal'。
_NAV_CN = (
    '首页', '当前位置', '网站地图', '版权所有', '无障碍', '主办单位', '技术支持',
    '扫一扫', '返回顶部', '打印本页', '打印此页', '关闭窗口', '上一篇', '下一篇',
    '相关链接', '分享到', '联系我们', '查看更多',
)
_NAV_EN_RE = re.compile(
    r'\b(?:Home|Login|Sign\s?in|Cookie|Copyright|Privacy|Sitemap|'
    r'Accessibility|Subscribe)\b', re.I)
_SENT_SPLIT = re.compile(r'[。；！？\n]+|\.\s')
_WS = re.compile(r'\s+')
_WS_ANY = re.compile(r'\s')

# 页面内的脚本/样式/模板：**必须先整段删掉，再谈去标签**。
# 实跑（2026-12-15，6 条北京市政府政策页）拿到的"正文"中位 17114 字，
# 点开看头尾全是 `var _yfx_nodeid = "..."`、`$("#closets,.fangqi").click(...)` 和
# 一整段 CSS 选择器——`_text_of` 只删 `<[^>]+>`，`<script>` **里面的代码**原样留在正文里。
# 后果不只是字数虚高：JS 里内联着 `_yfx_title = "关于做好2026年本市中试平台项目…"`，
# 标题词被重复计入命中，相关性分数因此虚高——"抓到了"和"抓到正文"是两回事。
_BOILER_TAG = re.compile(
    r'<(script|style|noscript|template)\b[^>]*>.*?</\1\s*>', re.I | re.S)
_BOILER_UNCLOSED = re.compile(r'<(script|style|noscript|template)\b[^>]*>.*\Z', re.I | re.S)
_HTML_COMMENT = re.compile(r'<!--.*?-->', re.S)
# 代码残留的兜底观感指标（只用于诊断与壳判据，不参与打分）
_CODE_HINT = re.compile(
    r'\bvar\s+\w+\s*=|\bfunction\s*\(|\bdocument\.|\bwindow\.|\$\(|'
    r'=>|===|!==|\}\s*\)\s*;|\.(?:click|css|animate|hide|fadeOut)\(')

WebText = Tuple[str, str]     # (text, error)  error 非空即失败


# ---------------------------------------------------------------- 小工具
def _get(obj: Any, key: str, default: Any = '') -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _set(obj: Any, key: str, val: Any) -> None:
    if isinstance(obj, dict):
        obj[key] = val
    else:
        try:
            setattr(obj, key, val)
        except Exception:
            pass


def squash(s: Any) -> str:
    """压掉所有空白（含全角空格），保留大小写——正文要留原文。"""
    return _WS.sub(' ', str(s or '').replace('\u3000', ' ')).strip()


def chars_of(s: Any) -> int:
    """正文字数：不计空白。中文数字混排时这个数才和 readability 的 charThreshold 可比。"""
    return len(_WS_ANY.sub('', str(s or '')))


def strip_boilerplate(html: Any) -> str:
    """删掉整段脚本/样式/注释——**在去标签之前**做，顺序反了代码就留在正文里。"""
    s = _HTML_COMMENT.sub(' ', str(html or ''))
    s = _BOILER_TAG.sub(' ', s)
    return _BOILER_UNCLOSED.sub(' ', s)      # 页面被截断时 script 没有收尾


# 门户/新闻站的频道名。它们成串出现时是**导航带**，不是内容。
# 与 `_NAV_CN` 分开：那组是「首页/网站地图」这类功能词，这组是频道名——
# 频道名单独出现是正常词（「科技」「健康」几乎每篇政策都有），不能按词删。
_PORTAL_CHANNELS = (
    '新闻', '体育', '汽车', '房产', '旅游', '教育', '时尚', '科技', '财经', '娱乐',
    '军事', '文化', '历史', '公益', '母婴', '健康', '美食', '星座', '游戏', '数码',
    '视频', '图片', '直播', '专题', '热点', '政务', '本地', '国际', '社会', '国内',
)

# 判据只有一条：**以空白分隔、连续 ≥4 个频道名**。
#   「新闻 体育 汽车 房产 旅游 教育 时尚 科技 财经 娱乐」  → 剥（空格分隔）
#   「教育、科技、文化、卫生等社会事业」                    → 不动（顿号分隔，是正文枚举）
#   「科技创新是第一生产力」                                → 不动（单个，后面不接频道名）
#   「教育 科技 文化」                                      → 不动（只有 3 个，够不到阈值）
# 阈值取 4 是刻意的：门户频道条极少只列 3 个，而正文里连着出现 4 个空格分隔的
# 频道名几乎不可能。宁可漏剥一条导航带，也不误删一段正文。
_NAV_RUN = re.compile(
    r'(?:' + '|'.join(_PORTAL_CHANNELS) + r')'
    r'(?:\s+(?:' + '|'.join(_PORTAL_CHANNELS) + r')){3,}'
)


def nav_runs(text: Any) -> List[str]:
    """文本里被判为导航带的片段（诊断用，也让测试能直接看到剥了什么）。"""
    return _NAV_RUN.findall(str(text or ''))


def strip_nav_runs(text: Any) -> str:
    """剥掉门户频道导航带，其余原样。

    这是**清洗**而不是**判定**：剥完仍要过 `looks_like_shell`，
    剥不出东西（比如整页就是导航）它照样是壳，不会被这条函数洗白。
    """
    s = str(text or '')
    if not s:
        return s
    return _NAV_RUN.sub(' ', s)


# ---------------------------------------------------------------- 正文容器定位（v6.158.4）
# v6.157.1 在「频道条剥掉后露出下一层模板骨架」处停手：正则只能删见过的形态，
# 模板骨架有任意多层。真正的判据是**结构**——正文装在一个 DOM 容器里，容器外面
# 是导航 / 日期 / 频道标签 / 相关阅读。这里用标准库 `html.parser` 建轻量 DOM，
# 给块级元素打分选容器，再沿「拿到 ≥75% 文本的单个子块」下沉到最内层。
# 定位不到（或太短）就回 ''，调用方退回原来的全文去标签 —— **宁可不裁，也不误删**
# （v6.148 写下的取舍：给检索用时丢正文比带页脚更糟）。
_VOID_TAGS = frozenset({
    'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link',
    'meta', 'param', 'source', 'track', 'wbr'})
_BLOCK_TAGS = frozenset({
    'div', 'article', 'section', 'main', 'td', 'body', 'blockquote', 'li',
    'dd', 'center', 'table'})
# class/id 的正负词：负词只降权（不排除）——「content-sidebar」这类混写的名字
# 里也有 content，一刀切会把正文容器一起扔掉；最终仍由「文本量」说话。
_POS_CLASS = re.compile(
    r'(article|content|post|entry|main|text|detail|body|正文|内容)', re.I)
_NEG_CLASS = re.compile(
    r'(nav|menu|footer|header|sidebar|breadcrumb|crumb|comment|related|recommend|'
    r'share|login|signin|subscri|banner|advert|ads?\b|copyright|pagination|'
    r'pager|toolbar|tags?|category|channel)', re.I)
# 容器里的正文不足这个数就当没找到（与 MIN_BODY_CHARS 同值：低于它本来就是「壳」）。
_CONTAINER_MIN = MIN_BODY_CHARS
# 下沉门槛：子块得分 ≥ 全部子块得分之和的 75%，**且** 子块字数 ≥ 父块的 50%。
# 两条缺一不可：只看得分占比，会在「父块正文多在直接文本里、唯一子块是 40 字的
# 小尾巴」时被骗进去（实测：辽宁某页一路沉到 37 字的附件表，整页退回全文）；
# 只看字数占比，又会被字数很大的负词块（评论区）拖住沉不下去。
_DESCEND_RATIO = 0.75
_DESCEND_CHAR_RATIO = 0.5


class _DomNode:
    __slots__ = ('tag', 'attrs', 'children', 'parent')

    def __init__(self, tag, attrs=None, parent=None):
        self.tag = tag
        self.attrs = dict(attrs or ())
        self.children: list = []
        self.parent = parent


class _DomBuilder(HTMLParser):
    """极简 DOM：只关心「谁套着谁」，属性原样留着供打分。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _DomNode('#root')
        self.cur = self.root

    def handle_starttag(self, tag, attrs):
        node = _DomNode(tag, attrs, self.cur)
        self.cur.children.append(node)
        if tag not in _VOID_TAGS:
            self.cur = node

    def handle_startendtag(self, tag, attrs):
        self.cur.children.append(_DomNode(tag, attrs, self.cur))

    def handle_endtag(self, tag):
        # 容错：乱序/未闭合的标签一路往上找，找不到就当没这回事（不抛）
        n = self.cur
        while n is not None and n.tag != tag:
            n = n.parent
        if n is not None and n.parent is not None:
            self.cur = n.parent

    def handle_data(self, data):
        if data:
            self.cur.children.append(data)


def _node_text(node: Any) -> Tuple[str, int]:
    """子树文本（原样拼接，不 squash）+ 其中落在 <a> 里的字数（链接密度用）。"""
    parts: List[str] = []
    link_chars = 0
    stack: List[Tuple[Any, bool]] = [(node, False)]
    while stack:
        n, in_a = stack.pop()
        if isinstance(n, str):
            parts.append(n)
            if in_a:
                link_chars += len(_WS_ANY.sub('', n))
            continue
        inside = in_a or n.tag == 'a'
        for c in reversed(n.children):
            stack.append((c, inside))
    return ''.join(parts), link_chars


def _container_score(node: Any):
    """块级元素的得分 = 文本量 × (1−链接密度) × 标签/词面权重。0 分不可选。"""
    if node.tag in ('script', 'style', 'noscript', 'template', 'head'):
        return None
    text, link_chars = _node_text(node)
    chars = len(_WS_ANY.sub('', text))
    if chars == 0:
        return None
    density = min(1.0, link_chars / chars)
    score = chars * (1.0 - density)
    if node.tag in ('article', 'main'):
        score *= 1.4
    label = ' '.join(str(v) for k, v in node.attrs.items()
                     if str(k).lower() in ('class', 'id'))
    if label and _NEG_CLASS.search(label):
        score *= 0.15
    if label and _POS_CLASS.search(label):
        score *= 1.3
    return score, chars, density


def main_container(html: Any) -> str:
    """正文容器的文本（未 squash）；定位不到返回 ''。

    规则：
      1. 给所有块级元素打分：`文本量 × (1−链接密度)`，article/main 加分，
         class/id 命中 nav/footer/comment 这类负词降权、命中 content/article 这类正词加分。
      2. 取最高分者；再往下沉：某个子块拿到当前容器**全部子块得分之和的 ≥75%、
         且字数 ≥ 当前容器 50%** 就换它，直到没有这样的单子块为止（把包着正文的外壳逐层剥掉）。
      3. 容器文本不足 `_CONTAINER_MIN`（400）字 → 当没找到，回 ''。
    """
    if not html:
        return ''
    b = _DomBuilder()
    try:
        b.feed(str(html))
        b.close()
    except Exception:
        return ''
    scored = []
    stack = [b.root]
    while stack:
        n = stack.pop()
        if isinstance(n, str):
            continue
        if n.tag in _BLOCK_TAGS:
            sc = _container_score(n)
            if sc:
                scored.append((n, sc[0], sc[1], sc[2]))
        stack.extend(c for c in n.children if not isinstance(c, str))
    if not scored:
        return ''
    node, score, chars, dens = max(scored, key=lambda t: t[1])
    while True:
        kids = []
        for c in node.children:
            if isinstance(c, str) or c.tag not in _BLOCK_TAGS:
                continue
            sc = _container_score(c)
            if sc:
                kids.append((c, sc[0], sc[1], sc[2]))
        if not kids:
            break
        # 下沉看**得分占比**：子块得分 ≥ 全部子块得分之和的 75% 才继续往里走。
        # （不能拿「字数占父块的 75%」判——负词块字数再大也不该把它一起框进来；
        #   也不能拿「子块分 ≥ 父块分 75%」判——article/main 的 1.4 倍加分
        #   挂在父块分上，子块永远够不到，反而沉不下去。）
        k = max(kids, key=lambda t: t[1])
        total = sum(t[1] for t in kids)
        if not total or k[1] < _DESCEND_RATIO * total:
            break
        if k[2] < _DESCEND_CHAR_RATIO * chars:
            break
        node, score, chars, dens = k
    text, _ = _node_text(node)
    if len(_WS_ANY.sub('', text)) < _CONTAINER_MIN:
        return ''
    return text


def code_hits(text: Any) -> int:
    """残留代码片段数。剥离之后仍偏高，说明这一页的正文没定位到，只是没删干净。"""
    return len(_CODE_HINT.findall(str(text or '')))


def nav_ratio(text: Any) -> float:
    """命中导航词的句子占比（0–1）。句子太短的不参与，避免把「首页」单独算一句。"""
    sents = [s for s in _SENT_SPLIT.split(str(text or '')) if chars_of(s) >= 8]
    if not sents:
        return 0.0
    hit = sum(1 for s in sents
              if any(w in s for w in _NAV_CN) or _NAV_EN_RE.search(s))
    return round(hit / len(sents), 3)


def looks_like_shell(text: Any, title: str = '') -> bool:
    """抓到的东西像不像「壳」：太短，或大半是导航。

    刻意不用「与标题重合度」判：政策页标题本就常与正文首句重复，用它会误杀。
    """
    if chars_of(text) < MIN_BODY_CHARS:
        return True
    return nav_ratio(text) > NAV_RATIO_LIMIT


def is_web_url(url: Any) -> bool:
    return bool(url) and str(url).startswith(('http://', 'https://'))


def attachment_suffix(url: Any) -> str:
    """附件链接（PDF/Office/压缩包）——不抓正文，也不许冒充 BODY_EXTRACTED。"""
    path = str(url or '').split('?')[0].split('#')[0].lower()
    for suf in _ATTACHMENT_SUFFIX:
        if path.endswith(suf):
            return suf
    return ''


def _engine_tag(result: Any) -> str:
    return str(_get(result, 'engine', '') or _get(result, 'source', '')).lower()


def is_egress_denial(err: Any) -> bool:
    """这条失败是「出口白名单不许」而不是「站点不给」。

    两者对下一步动作的含义完全相反：前者要用户声明域名（--allow-host），
    后者只能等站点恢复或换源。混成一个"抓取失败"计数，就会把
    「策略没放开」读成「网络不行」，事故复盘时正是这么被绕进去的。
    """
    s = str(err or '')
    return ('出口白名单' in s) or ('白名单拒绝' in s)


def egress_precheck(url: str) -> str:
    """抓之前就问一句"这个站在白名单里吗"。会被拒时返回原因，允许时返回空串。

    v6.156.0。白名单是**启动时固定**的（L1/I2），`fallback.egress_denied_reason()`
    是纯函数——所以"会被拒"这件事在发请求之前就已知。

    不改安全边界，只是不再把抓取额度花在必然失败的请求上。实测（v6.155 真跑 61 条）：
    24 个名额里 12 个花在 sohu/zhihu/toutiao 这些必拒站上，真正尝试到能抓的站只有 9 条。
    """
    try:
        from engines import fallback as _fb
    except Exception:
        try:
            import fallback as _fb          # type: ignore
        except Exception:
            return ''                       # 判不了就当允许：宁可多试一次，不可静默漏抓
    try:
        return str(_fb.egress_denied_reason(url) or '')
    except Exception:
        return ''


def is_academic_engine(result: Any) -> bool:
    tag = _engine_tag(result)
    return any(k in tag for k in _ACADEMIC_HINTS)


# ---------------------------------------------------------------- 判定
def classify(result: Any) -> str:
    """按「现在手上到底有什么」判六态。纯函数，不发请求。

    顺序有讲究：先认已有的显式状态与抓取错误，再按正文/摘要长度分，
    最后才退回「只有元数据」——否则一条抓失败的学术结果会被判成 ABSTRACT_ONLY，
    「没取到」就又被藏起来了。
    """
    explicit = str(_get(result, 'body_status', '') or '')
    if explicit in ALL_STATUSES:
        return explicit
    if str(_get(result, 'fetch_error', '') or ''):
        return FETCH_FAILED

    body = squash(_get(result, 'body_text', ''))
    if chars_of(body) >= MIN_BODY_CHARS:
        return BODY_EXTRACTED
    if body:
        return PARTIAL_TEXT

    content = squash(_get(result, 'content', ''))
    n = chars_of(content)
    if is_academic_engine(result):
        if n >= MIN_ABSTRACT_CHARS:
            return ABSTRACT_ONLY
        return SNIPPET_ONLY if n else METADATA_ONLY
    if n >= MIN_ABSTRACT_CHARS:
        return ABSTRACT_ONLY
    if n:
        return SNIPPET_ONLY
    return METADATA_ONLY


# ---------------------------------------------------------------- 二进制防线
# 为什么不能只靠 URL 后缀：`attachment_suffix()` 看的是**路径后缀**。政府站两种写法，
# 只有一种能拦住——`cmsres/95/…/3adad.pdf`（有后缀，拦住）、`?id=123&download=1`（没后缀，漏）。
# 2026-12-15 实测：qingdao.gov.cn 的 .pdf 直链若绕过后缀判断交给 fetch_text，
# 返回 **78316 字、以 `%PDF-1.7` 开头、err 为空**——PDF 字节被当成"正文"，
# 而它下游直接连着相关性打分。所以判据必须在**字节层**再看一眼，不能只信 URL。
_BINARY_MAGIC = (
    (b'%PDF-', 'pdf'),
    (b'PK\x03\x04', 'zip_ooxml'),
    (b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1', 'ole_office'),
    (b'{\\rtf', 'rtf'),
    (b'\x1f\x8b', 'gzip'),
)
_BINARY_PROBE = 1024      # 只看前 1KB：魔数都在头部，读多了没意义还费内存


def sniff_binary(raw: Any) -> str:
    """看响应字节像不像二进制文件。回 kind（`pdf` / `zip_ooxml` / `nul_bytes` …）；空串表示"像文本"。

    只有两条判据，都刻意保守：
      1. 头部（去掉 BOM 与空白后）命中已知魔数；
      2. 前 1KB 里出现 NUL —— HTML 不会有 NUL，PDF/ZIP/OLE 一定有。
    **宁可漏判继续当 HTML 试，也不可误判**：把一个正常网页判成二进制，等于静默丢掉一条证据，
    那比"把 PDF 当正文"更难被发现。
    """
    if isinstance(raw, str):
        head = raw[:_BINARY_PROBE].encode('utf-8', 'ignore')
    elif isinstance(raw, (bytes, bytearray, memoryview)):
        head = bytes(raw[:_BINARY_PROBE])
    else:
        return ''
    if not head:
        return ''
    body = head.lstrip(b'\xef\xbb\xbf \t\r\n')
    for magic, kind in _BINARY_MAGIC:
        if body[:len(magic)] == magic:
            return kind
    if b'\x00' in head:
        return 'nul_bytes'
    return ''


# ---------------------------------------------------------------- 抓一条
def fetch_text(url: str, timeout: int = DEFAULT_TIMEOUT,
               max_retries: int = 1) -> WebText:
    """取一页正文。失败不抛异常，回 (空串, 原因)。

    传输层复用 `engines.fallback._http_get`：出口白名单、TLS 指纹、重试与
    失败原因记录都在那一层（`test_v6151_transport` 要求全库不许裸发 HTTP 请求）。

    v6.149 起它只是 `fetch_document` 的薄包装：**PDF 也算正文**了。
    想知道这段正文来自网页还是 PDF，用 `fetch_document`。
    """
    text, err, _info = fetch_document(url, timeout=timeout, max_retries=max_retries)
    return text, err


def fetch_document(url: str, timeout: int = DEFAULT_TIMEOUT,
                   max_retries: int = 1) -> Tuple[str, str, Dict[str, Any]]:
    """取一个 URL 的可读正文，回 `(text, err, info)`。

    v6.149：遇到 PDF 交给 `pdf_text` 抽文本层，不再一律当"附件未读"跳过。
    政策原文相当一部分就在 PDF 里——实测 `qingdao.gov.cn` 那份《专精特新中小企业认定标准》
    PDF 有 3431 个汉字，含"研发费用不低于100万元、占营业收入不低于3%"这类核心条款；
    把它当附件跳过，等于丢掉手上信息量最大的那份证据。

    `info['source']` 取 `'web'` / `'pdf'` / `''`；PDF 还带 `backend/pages/chars/kind`。
    """
    empty: Dict[str, Any] = {'source': '', 'backend': '', 'pages': 0,
                             'chars': 0, 'kind': ''}
    try:
        from engines import fallback as _fb
    except Exception as e:                     # 独立运行脚本时的相对导入兜底
        try:
            import fallback as _fb             # type: ignore
        except Exception:
            return '', f'import_failed:{type(e).__name__}', empty
    try:
        raw = _fb._http_get(url, timeout=timeout, max_retries=max_retries)
    except Exception as e:
        return '', f'request_error:{type(e).__name__}', empty
    if not raw:
        why = str(getattr(_fb, 'LAST_HTTP_ERROR', '') or '').strip()
        return '', (why[:120] if why else 'empty_response'), empty
    kind = sniff_binary(raw)
    if kind == 'pdf':
        # 延迟导入：`pdf_text` 不依赖本模块（它自带 _squash），这里只需要晚一步拿引用
        try:
            from pdf_text import extract as _pdf_extract
        except Exception:
            try:
                import pdf_text as _pdf_mod    # type: ignore
                _pdf_extract = _pdf_mod.extract
            except Exception as e:
                return '', f'attachment_unread:pdf:no_module:{type(e).__name__}', dict(empty, source='pdf')
        text, info = _pdf_extract(raw)
        info = dict(empty, **{k: v for k, v in (info or {}).items()}, source='pdf')
        if text:
            return text, '', info
        if info.get('kind') == 'scanned':
            # 「读了但里面没字」与「没读」必须分开：扫描件要 OCR，这是缺口不是故障
            return '', f"attachment_scanned:pdf:{info.get('pages') or '?'}页", info
        return '', f"attachment_unread:pdf:{info.get('err') or 'no_backend'}", info
    if kind:
        # 其余二进制（OOXML / OLE / gzip / 含 NUL）仍不读，但要说出来
        return '', f'not_html:{kind}', dict(empty, kind=kind)
    try:
        html = _fb._decode_html(raw)
    except Exception as e:
        return '', f'decode_error:{type(e).__name__}', dict(empty, source='web')
    try:
        # 顺序不能反：先剥 script/style，再去标签。反了的话 `<script>` 里的
        # JS 会被当成正文（实跑 6 条政策页，未剥离时中位 17114 字，绝大多数是 jQuery）。
        stripped = strip_boilerplate(html)
        full_text = squash(_fb._text_of(stripped))
        text = full_text
        # v6.158.4：先在 DOM 上找正文容器（readability 式，纯标准库）。
        # 找到就用容器的文本 —— 标题模板 / 频道条 / 日期栏这些「容器外」的骨架
        # 自然不在里面；找不到（或容器不足 400 字）就退回上面那行全文去标签，
        # 行为与改前逐字一致。**宁可不裁，也不误删**。
        _main = main_container(stripped)
        if _main:
            text = _main
        # v6.157.1：剥门户频道导航带（「新闻 体育 汽车 …」）。
        # 放在取文本之后：这时已经拿到纯文本，频道名之间只剩空白，
        # 判据「空白分隔」才成立（HTML 阶段它们之间隔着 <a> 标签）。
        text = squash(strip_nav_runs(text))
    except Exception as e:
        return '', f'extract_error:{type(e).__name__}', dict(empty, source='web')
    if not text:
        return '', 'no_text_after_extract', dict(empty, source='web')
    info = dict(empty, source='web', chars=len(text), kind='html')
    # v6.158.6：容器把页头「来源：X」削掉了 → 从切容器前的全文里取一次，当元数据交回
    if _main:
        _decl = declared_origin_of_page(full_text, text)
        if _decl:
            info['declared_origin'] = _decl
    return text, '', info


def declared_origin_of_page(full_text: str, kept_text: str) -> str:
    """页面骨架里自报的转载出处（v6.158.6）。

    v6.158.4 的正文容器只留正文块 —— 页头那行「来源：X」跟着骨架一起没了，
    同批 34 条对照：syndicated 探出 9 → 2（provenance 看不见自报出处的 sohu 稿
    被归成 aggregator）。在切容器**之前**的全文上取一次出处声明，作为元数据
    （SearchResult.declared_origin）交给 provenance；正文里已经有的就不必补。

    只认 `provenance.declared_origin` 的判据（明确的「来源：/转载自」句式），
    不另造一套；provenance 不可用时回 ''（宁可不补，也不猜）。
    """
    if not full_text:
        return ''
    try:
        from provenance import declared_origin
    except Exception:
        return ''
    if declared_origin(kept_text):
        return ''
    return declared_origin(full_text) or ''


def _fetch_priority(r: Any) -> Tuple[int, int, float]:
    """抓取名额的优先级：一手原文先抓，聚合 / 解读站后抓（v6.158.8）。

    同批 61 条（预算 40）：11 条失败里 8 条是 zhihu 403；没排进额度的 9 条里
    gov.cn 等一手站占多数 —— 名额花在了最没希望/最没价值的那批上。
    只用已有判据（provenance 的 looks_origin_host / looks_aggregator /
    looks_commentary，不另造名单）：0=一手站，2=聚合或解读，1=其余；
    同桶按 CRAAP tier（1 最好）再按 relevance 高者优先。排序稳定（同键保原序）。
    """
    url = str(_get(r, 'url', '') or '')
    title = str(_get(r, 'title', '') or '')
    try:
        from provenance import looks_aggregator, looks_commentary, looks_origin_host
        if looks_origin_host(url):
            bucket = 0
        elif looks_aggregator(url) or looks_commentary(title):
            bucket = 2
        else:
            bucket = 1
    except Exception:
        bucket = 1
    tier, rel = 9, 0.0
    craap = _get(r, 'craap_score', None)
    if isinstance(craap, dict):
        try:
            tier = int(craap.get('tier') if craap.get('tier') is not None else 9)
        except (TypeError, ValueError):
            tier = 9
        try:
            rel = float(craap.get('relevance') or 0.0)
        except (TypeError, ValueError):
            rel = 0.0
    return (bucket, tier, -rel)


# ---------------------------------------------------------------- 批量补全
def enrich(results: Sequence[Any], *,
           fetcher: Optional[Callable[[str], WebText]] = None,
           limit: int = DEFAULT_LIMIT,
           budget_sec: float = DEFAULT_BUDGET_SEC,
           workers: int = DEFAULT_WORKERS,
           timeout: int = DEFAULT_TIMEOUT,
           enabled: bool = True,
           skip_academic: bool = False,
           clock: Optional[Callable[[], float]] = None) -> Dict[str, Any]:
    """就地补全一批候选的正文，并把六态写回每条结果。

    返回统计字典（调用方据此在 stderr 报一行，不许静默）。
    刻意做成「批内并发、批间检查预算与熔断」：并发下没法精确控预算，
    分批就能在每批之间问一句「还该继续吗」。

    `skip_academic=True`（auto 模式）：学术库结果不抓正文。它们给的是摘要 + DOI，
    该由书目 API 负责；抓期刊落地页多半拿到订阅墙或 PDF 壳，白花预算还拖慢整轮。
    """
    clock = clock or time.time
    # 统一成 3 元组：`info` 里带着"这段正文来自网页还是 PDF"，写回结果后别处要读。
    # 自定义 fetcher 的对外契约仍是 2 元组（既有调用方与测试都这么用），这里补一个空 info。
    if fetcher is not None:
        def fetch(u: str) -> Tuple[str, str, Dict[str, Any]]:
            text, err = fetcher(u)
            return text, err, {}
    else:
        def fetch(u: str) -> Tuple[str, str, Dict[str, Any]]:
            return fetch_document(u, timeout=timeout, max_retries=1)
    stats: Dict[str, Any] = {
        'enabled': bool(enabled), 'targets': 0, 'attempted': 0, 'ok': 0,
        'failed': 0, 'shell': 0, 'attachment_skipped': 0, 'academic_skipped': 0,
        'pdf_ok': 0, 'scanned': 0,
        'egress_denied': 0, 'stopped': '', 'elapsed': 0.0, 'median_chars': 0,
        # v6.156.0：两个必须说出来的"没抓"——
        # `egress_predicted` 是抓之前就知道会被拒（不占名额），
        # `unattempted_limit` 是合格候选但没排进 limit。
        # 两者的上游后果一样（这条只有摘要），但下一步动作完全不同：
        # 前者要 --allow-host，后者要提 --fetch-limit。混成"只有摘要"就等于都没说。
        'egress_predicted': 0, 'unattempted_limit': 0, 'candidates': 0,
        'errors': {}, 'by_status': {},
    }
    if not enabled:
        for r in results:
            if not str(_get(r, 'body_status', '') or ''):
                _set(r, 'body_status', classify(r))
        stats['by_status'] = tally(results)
        return stats

    # v6.156.0：先把候选**全部**扫一遍再截断。
    # 早先的写法在 limit 处直接 break，于是 `candidates` 只数到 break 点——
    # 自测时 limit=12 报"候选 27、没尝试 0 条"，而真实合格候选 46 条。
    # "没尝试 0 条"看着完美，实际有 34 条从未被考虑：这正是这一版要修的那类假数。
    eligible: List[Any] = []
    seen = set()
    hosts: Dict[str, int] = {}
    for r in results:
        url = str(_get(r, 'url', '') or '')
        if not is_web_url(url):
            continue
        suf = attachment_suffix(url)
        # v6.149：`.pdf` 不再在这里被跳过——它进抓取队列，由 fetch_document → pdf_text 抽文本层。
        # 其余附件（doc/xls/ppt/zip…）仍然只标记不读。
        if suf and suf.lower() != '.pdf':
            stats['attachment_skipped'] += 1
            if isinstance(r, dict):
                r.setdefault('raw', {})['unread_attachment'] = suf
            else:
                raw = getattr(r, 'raw', None)
                if isinstance(raw, dict):
                    raw['unread_attachment'] = suf
            continue
        key = url.split('#')[0]
        if key in seen:
            continue
        if skip_academic and is_academic_engine(r):
            stats['academic_skipped'] += 1
            continue
        seen.add(key)
        # v6.156.0：已知会被白名单拒的，抓之前就摘出去。
        # 不占 limit 名额、不花预算、不计熔断——它本来就不是网络故障。
        # 仍写 `raw['egress_denied']` 留痕：这条结果为什么只有摘要，事后要能查。
        denied = egress_precheck(url)
        if denied:
            stats['egress_predicted'] += 1
            try:
                _h = (urllib.parse.urlsplit(url).hostname or '').lower()
            except ValueError:
                _h = ''
            if _h:
                hosts[_h] = hosts.get(_h, 0) + 1
            box = r if isinstance(r, dict) else getattr(r, 'raw', None)
            if isinstance(box, dict):
                if isinstance(r, dict):
                    r.setdefault('raw', {})['egress_denied'] = denied
                else:
                    r.raw['egress_denied'] = denied
            continue
        eligible.append(r)

    stats['candidates'] = len(eligible) + stats['egress_predicted']
    # v6.158.8：名额有限时先抓一手原文，再抓聚合/解读（_fetch_priority，稳定排序）
    eligible.sort(key=_fetch_priority)
    targets = eligible[:max(0, int(limit))]
    stats['targets'] = len(targets)
    stats['unattempted_limit'] = max(0, len(eligible) - len(targets))
    # 具体是哪些站被挡在外面——只说"要 --allow-host"不够，用户要知道填什么。
    stats['egress_hosts'] = dict(sorted(hosts.items(), key=lambda kv: -kv[1])[:5])

    cache: Dict[str, Any] = {}
    chars: List[int] = []
    residues: List[int] = []
    t0 = clock()
    consec = 0
    i = 0
    while i < len(targets):
        if clock() - t0 > budget_sec:
            stats['stopped'] = 'budget'
            break
        if consec >= MAX_CONSEC_FAIL:
            stats['stopped'] = 'breaker'
            break
        batch = targets[i:i + max(1, int(workers))]
        i += len(batch)

        todo = [r for r in batch if str(_get(r, 'url', '')).split('#')[0] not in cache]
        if todo:
            urls = [str(_get(r, 'url', '')).split('#')[0] for r in todo]
            with ThreadPoolExecutor(max_workers=max(1, len(todo))) as pool:
                for u, out in zip(urls, pool.map(fetch, urls)):
                    cache[u] = out

        for r in batch:
            text, err, info = cache[str(_get(r, 'url', '')).split('#')[0]]
            stats['attempted'] += 1
            if err:
                if str(err).startswith('attachment_scanned:'):
                    # 读了，但里面没有字层：图片 PDF。这是**缺口**（要 OCR），不是站点故障，
                    # 所以单独计数、也不设 body_status——不能让"扫描件"混进"抓不到"里被忽略。
                    stats['scanned'] += 1
                    if isinstance(r, dict):
                        r.setdefault('raw', {})['needs_ocr'] = 'pdf'
                    elif isinstance(getattr(r, 'raw', None), dict):
                        r.raw['needs_ocr'] = 'pdf'
                    continue
                if str(err).startswith('attachment_unread:'):
                    stats['attachment_skipped'] += 1
                    if isinstance(r, dict):
                        r.setdefault('raw', {})['unread_attachment'] = 'pdf'
                    elif isinstance(getattr(r, 'raw', None), dict):
                        r.raw['unread_attachment'] = 'pdf'
                    continue
                if str(err).startswith('not_html:'):
                    # 与 `attachment_suffix` 命中的附件同一语义：**不读，但要说出来**。
                    # 不设 body_status（留给末尾 classify 判 SNIPPET_ONLY），不计熔断。
                    kind = str(err).split(':', 1)[1]
                    stats['attachment_skipped'] += 1
                    if isinstance(r, dict):
                        r.setdefault('raw', {})['unread_attachment'] = kind
                    elif isinstance(getattr(r, 'raw', None), dict):
                        r.raw['unread_attachment'] = kind
                    continue
                _set(r, 'fetch_error', err)
                _set(r, 'body_status', FETCH_FAILED)
                head = err.split(':')[0][:40]
                stats['errors'][head] = stats['errors'].get(head, 0) + 1
                if is_egress_denial(err):
                    # 白名单拒是**策略决定**，不是网络故障：不重试、也不计熔断，
                    # 但要单独计数说出来——否则用户会以为是站点挂了。
                    stats['egress_denied'] += 1
                else:
                    consec += 1
                    stats['failed'] += 1
                continue
            consec = 0
            # PDF 不套网页那套「400 字空壳」判据。三个理由：
            #   1. 那 400 字是用来识别**导航壳**的（正文没进来、只剩菜单侧栏），PDF 没有导航；
            #   2. 短 PDF 是真实存在的——两页批复、一张告知书抽出来 200 字很正常，判成空壳就是丢证据；
            #   3. PDF「读了但没字」已经在 fetch_document 里判成 attachment_scanned（要 OCR），
            #      不靠这里兜。
            # 实测：一份 31 字的真 PDF 原来会被判 PARTIAL_TEXT 而不进判定。
            if str((info or {}).get('source') or '') != 'pdf' \
                    and looks_like_shell(text, str(_get(r, 'title', '') or '')):
                stats['shell'] += 1
                _set(r, 'body_status', PARTIAL_TEXT)
                _set(r, 'body_chars', chars_of(text))
                continue
            stats['ok'] += 1
            if str((info or {}).get('source') or '') == 'pdf':
                stats['pdf_ok'] += 1
                box = r if isinstance(r, dict) else getattr(r, 'raw', None)
                if isinstance(box, dict):
                    box['from_attachment'] = 'pdf'
                    box['attachment_backend'] = (info or {}).get('backend', '')
                if isinstance(r, dict):
                    r.setdefault('raw', {})['from_attachment'] = 'pdf'
            _set(r, 'body_text', text)
            _set(r, 'body_chars', chars_of(text))
            _set(r, 'body_status', BODY_EXTRACTED)
            # v6.158.6：容器外取到的出处声明（元数据，不塞回正文）
            _decl = str((info or {}).get('declared_origin') or '')
            if _decl:
                _set(r, 'declared_origin', _decl)
            chars.append(chars_of(text))
            # 「剥没剥干净」要能被看见：代码残留量为 0 才敢说这是正文。
            residues.append(code_hits(text))
            if isinstance(r, dict):
                r.setdefault('raw', {})['code_hits'] = code_hits(text)
            elif isinstance(getattr(r, 'raw', None), dict):
                r.raw['code_hits'] = code_hits(text)

    if stats['stopped']:
        for r in targets:
            if not str(_get(r, 'body_status', '') or ''):
                _set(r, 'body_status', classify(r))

    for r in results:
        if not str(_get(r, 'body_status', '') or ''):
            _set(r, 'body_status', classify(r))

    stats['elapsed'] = round(clock() - t0, 1)
    if chars:
        chars.sort()
        stats['median_chars'] = int(chars[len(chars) // 2])
    if residues:
        residues.sort()
        stats['code_residue_median'] = residues[len(residues) // 2]
    stats['by_status'] = tally(results)
    return stats


def tally(results: Sequence[Any]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for r in results:
        st = str(_get(r, 'body_status', '') or classify(r))
        out[st] = out.get(st, 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def summary_line(stats: Dict[str, Any]) -> str:
    """一行给人看的话。抓到了几条、几条是壳、为什么没抓到，都要说。"""
    if not stats.get('enabled'):
        return '[FILE] 正文补全：已关闭（--fetch-bodies off），判定只用引擎摘要'
    if not stats.get('targets'):
        if stats.get('egress_predicted'):
            _h = stats.get('egress_hosts') or {}
            _w = ','.join(list(_h)[:3])
            _tail = (f"（{'、'.join(f'{k}×{v}' for k, v in _h.items())}；"
                     f"要抓就加 --allow-host {_w}）") if _w else "（要抓就 --allow-host <域名>）"
            return (f"[FILE] 正文补全：{stats['egress_predicted']} 条候选全在出口白名单之外，"
                    f"一条都没抓{_tail}")
        return '[FILE] 正文补全：没有可抓的网页候选'
    # 口径要说准：PDF 抽成的也算"正文到手"，但必须点出来，
    # 否则"抓成 4/10"会被读成"网页抓成 4 条"（实测 4 条里有 3 条来自 PDF）。
    if stats.get('pdf_ok'):
        parts = [f"[FILE] 正文补全：正文到手 {stats['ok']}/{stats['targets']}"
                 f"（其中 {stats['pdf_ok']} 条来自附件 PDF）"]
    else:
        parts = [f"[FILE] 正文补全：抓成 {stats['ok']}/{stats['targets']}"]
    if stats.get('median_chars'):
        parts.append(f"中位 {stats['median_chars']} 字")
    if stats.get('code_residue_median'):
        parts.append(f"代码残留中位 {stats['code_residue_median']} 处"
                     f"（>0 说明这一站正文没定位干净，读证据时留意）")
    if stats.get('shell'):
        parts.append(f"{stats['shell']} 条像空壳（判 PARTIAL_TEXT，不进判定）")
    if stats.get('failed'):
        why = '、'.join(f'{k}×{v}' for k, v in
                       sorted(stats.get('errors', {}).items(), key=lambda kv: -kv[1])[:3])
        parts.append(f"{stats['failed']} 条没抓到（{why or '未记录原因'}）")
    if stats.get('egress_denied'):
        parts.append(f"{stats['egress_denied']} 条被出口白名单拒绝"
                     f"（注入防线，不是站点故障；要抓就 --allow-host <域名>）")
    if stats.get('egress_predicted'):
        _hosts = stats.get('egress_hosts') or {}
        _want = ','.join(list(_hosts)[:3])
        parts.append(f"{stats['egress_predicted']} 条在抓之前就判明白名单外、没去试"
                     + (f"（主要 {'、'.join(f'{k}×{v}' for k, v in _hosts.items())}；"
                        f"要抓就加 --allow-host {_want}）" if _want else
                        "（不占名额；要抓就 --allow-host <域名>）"))
    if stats.get('unattempted_limit'):
        parts.append(f"{stats['unattempted_limit']} 条合格候选没排进抓取额度"
                     f"（要抓更多就提 --fetch-limit）")
    if stats.get('scanned'):
        parts.append(f"{stats['scanned']} 条 PDF 没有文本层（扫描件，要 OCR 才能读）")
    if stats.get('attachment_skipped'):
        parts.append(f"{stats['attachment_skipped']} 条附件未读")
    if stats.get('academic_skipped'):
        parts.append(f"{stats['academic_skipped']} 条学术库结果按摘要判")
    if stats.get('stopped') == 'budget':
        parts.append(f"预算 {int(stats['elapsed'])}s 用完即停，剩余按原摘要判")
    elif stats.get('stopped') == 'breaker':
        parts.append(f"连续 {MAX_CONSEC_FAIL} 次失败已熔断（多半整站不可达或本机出口有问题）")
    dist = stats.get('by_status') or {}
    if dist:
        parts.append('六态 ' + ' / '.join(f'{k} {v}' for k, v in dist.items()))
    return '；'.join(parts)


if __name__ == '__main__':      # 手工试一条：python body_fetch.py <url>
    import sys
    for u in sys.argv[1:]:
        t, e, info = fetch_document(u)
        print(f'{u}\n  {chars_of(t)} 字  nav_ratio={nav_ratio(t)}  '
              f'shell={looks_like_shell(t)}  err={e or "-"}  info={info}\n  {t[:200]}')
