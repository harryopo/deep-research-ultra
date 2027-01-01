#!/usr/bin/env python3
"""provenance.py — 证据的来源身份：出版者 / 证据根源 / 来源角色 / 独立性  [v6.140.0]

## 为什么要有这个

`similarity.effective_independent_count` 只做两级去重：**归一化标题指纹** + URL。
它对"逐字转载、标题不改"有效，对"转载方改写标题"就失效了（A1 的实测：四个站转载
同一份政策原文，标题各不相同，被算成 4 个独立来源，于是 `verified` 要求的
"≥2 独立来源"退化成形式上的交叉验证）。

真正该数的是**证据根源**：这几条来源背后是不是同一份原始文件。业界做法有三类信号，
本模块按可离线、可复现的优先级收：

1. **页面自报的派生关系**（最强）：`rel=canonical` / Schema.org `isBasedOn`
   （"A resource from which this work is derived"，取代了旧的 `isBasedOnUrl`）/
   正文里的转载声明（"转载自"、"来源："、"本文来自"）。
   出处：https://schema.org/isBasedOn ；Marfeel 的转载识别文档明确 `isBasedOn`
   优先于 canonical 决定归属。
2. **正文近重复**（最实用）：w-shingling + Jaccard。这是 MITRE CEDAR、ACM
   "News Provenance"（ICLR/CHI 系）与 TakeLab 都走的路——**转载改标题不改正文**，
   所以比标题指纹稳。本仓 `similarity.text_similarity` 就是字符 3-gram Jaccard，
   直接复用，不另造口径。
3. **出版者**（最弱，但总比没有强）：注册域（eTLD+1）。它是"谁发的"，不是
   "谁做的"——同一出版者的两个栏目算一个出版者，但**不同出版者不等于独立根源**。

## 设计立场（本仓一贯的三条）

- **不装懂**：只有标题和 URL、没有正文也没有出处声明时，**判不出**是否同源。
  这种情况写 `independence_status='unknown'` 并计入 `assumed_roots`，
  **不假装它是独立来源，也不假装它是转载**。两个方向的假装都会造成实际损失：
  前者让"四份转载"冒充交叉验证，后者把"四家各自独立报道"合并成一条，
  会让真结论被判定为单源。
- **不改别人的口径**：出版者归一走 `ledger._registered_domain`，近重复走
  `similarity.text_similarity`，阈值与 `is_same_content` 默认值一致（0.86）。
- **只做确定性判断**：不猜"这篇像不像转载"，只认声明、只算相似度、只取注册域。

## 用法

    python provenance.py --sources sources.json          # 只看分组
    python provenance.py --sources sources.json --json   # 机器可读
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import re
import sys
from typing import Any, Dict, List, Optional, Sequence
from urllib.parse import urlparse

try:
    from ledger import _registered_domain
except ImportError:                      # 独立运行时的最小兜底（不做 PSL 查询）
    def _registered_domain(url: str) -> str:      # type: ignore[misc]
        host = (urlparse(str(url)).hostname or '').lower()
        if not host:
            return ''
        parts = host.split('.')
        return '.'.join(parts[-2:]) if len(parts) >= 2 else host

try:
    from similarity import text_similarity
except ImportError:
    def text_similarity(a: str, b: str) -> float:  # type: ignore[misc]
        return 1.0 if (a or '') == (b or '') and a else 0.0

try:
    from similarity import char_ngrams as _char_ngrams
except ImportError:
    _char_ngrams = None      # 没有 similarity：cluster_roots 退回逐对比（旧路径）

# ---------------------------------------------------------------------------
# 枚举：宁可多一个 unknown，也不要少一个 unknown
# ---------------------------------------------------------------------------

# origin      —— 一手发布者（发文机关、原始文件所在站点）
# syndicated  —— 明确声明自己转载/依据别处的副本
# commentary  —— 对同一原文的解读、评论、盘点（不是独立观察）
# aggregator  —— 聚合/导航站（本身不产生证据）
# unknown     —— 没有足够信息判定
SOURCE_ROLES = ('origin', 'syndicated', 'commentary', 'aggregator', 'unknown')

# independent —— 该组只有它一条，且正文在手（近重复比对跑过了）
# same_root   —— 与组内其他来源同源
# unknown     —— 没有正文也没有出处声明，判不了（**不是"独立"**）
INDEPENDENCE_STATUSES = ('independent', 'same_root', 'unknown')

# 整篇近重复阈值：与 similarity.is_same_content 的默认值保持一致
ROOT_SIMILARITY = 0.86
# 逐字重合块占较短文本的比例阈值。
# 为什么要多这一条：转载的典型形态是"加一段自己的导语 + 照抄原文"，整篇
# 3-gram Jaccard 会被那段导语稀释（实测一段 40 字导语就能把 0.96 压到 0.80，
# 跌破 0.86 阈值），于是"加导语的转载"判定失败——而加导语恰恰是转载最常见的做法。
# 0.6 的取法：独立报道即便大量引用原文，也很少出现**连续六成以上**的逐字重合；
# 而"六成逐字相同"在人工判读里已经是照抄。
ROOT_VERBATIM = 0.6
# 太短的正文不足以判近重复（导航条/摘要尾巴），宁可不判
MIN_BODY_CHARS = 80
_VERBATIM_MAX = 4000          # SequenceMatcher 的最坏情况保护

# ---------------------------------------------------------------------------
# 信号一：页面自报的派生关系
# ---------------------------------------------------------------------------

# 转载声明。只收**明确的**句式——"据……报道"这类在正常新闻里满地都是，
# 收进来会把每一篇原创报道都判成转载。
_DERIVATION_DECL = [
    re.compile(r'(?:本文|本篇|稿件)?\s*转(?:载|自)\s*自?\s*[:：]?\s*(?P<who>[^\s，。；|]{2,30})'),
    re.compile(r'(?:文章|内容|稿件)?\s*来源\s*[:：]\s*(?P<who>[^\s，。；|]{2,30})'),
    re.compile(r'本(?:文|稿)\s*(?:原|首)发\s*于\s*(?P<who>[^\s，。；|]{2,30})'),
    re.compile(r'原文(?:链接|地址|出处)\s*[:：]\s*(?P<who>\S{4,200})'),
    re.compile(r'[Rr]eprinted\s+from\s+(?P<who>[^\s，。;|]{2,60})'),
    re.compile(r'[Oo]riginally\s+published\s+(?:by|in)\s+(?P<who>[^\s，。;|]{2,60})'),
    re.compile(r'[Tt]his\s+(?:article|story)\s+was\s+originally\s+published\s+on\s+'
               r'(?P<who>[^\s，。;|]{2,60})'),
]

# 解读/评论/盘点：对同一原文的加工，不是独立观察。这类标题很常见（"一文读懂…"），
# 它们可以作为理解材料，但**不能当作交叉验证的第二条来源**。
_COMMENTARY_DECL = [
    re.compile(r'一文(?:读懂|看懂|读透|搞懂|了解)'),
    re.compile(r'(?:深度)?(?:解读|解析|拆解|盘点|梳理|速览|观察|评论|时评|社论)'),
    # 只收"专家解读/分析"这类**文体**，不收"专家称/表示/认为"——
    # 后者是报道动词，原创新闻稿最常见的写法（"专家称短期影响有限"本来就是记者写的），
    # 把它当派生会误杀真正独立的采访稿，方向比漏判更糟：漏判只是少一道护栏，
    # 误杀会让本来够数的独立来源被压到 1 个、报告被无谓拦下。
    re.compile(r'专家(?:解读|分析|点评|视点)'),
    re.compile(r'(?:全文|政策)解读'),
]

# 派生型来源：聚合导航站、转载平台、问答社区 —— 本身不产生独立证据。
#
# v6.157：sohu / zhihu 出口放行后**必须同时列在这里**，否则转载页的 role 会落到
# `unknown`，而 `unknown` 不在 DERIVATIVE_ROLES（只有 commentary/aggregator）里，
# 于是「同一份政策原文被两个站转载」会被读成「两个独立根源交叉印证」——假绿。
# 出口放行解决「抓不抓得到」，这里解决「算不算证据」，两件事成对改。
#
# 匹配方式是子串（`h in url`），所以 `fakesohu.com` 也会落进派生 —— 这是保守方向：
# 把非派生判成派生只会少算证据，不会多算。出口侧用的是严格后缀匹配，两者不冲突。
_AGGREGATOR_HOSTS = (
    'news.google.', 'news.baidu.', 'toutiao.com', 'weibo.com',
    'zhihu.com', 'sohu.com',
    'reddit.com', 'news.ycombinator.com', 'flipboard.com', 'smartnews',
    'buzzingfeed', 'feedly.com', 'alltop.com',
)

# 一手发布的站点形态：政府/机关发文页、政策库、公报、法规库
_ORIGIN_HOST_SUFFIX = ('.gov.cn', 'gov.cn', '.gov', '.gov.uk', '.europa.eu', '.int')
_ORIGIN_PATH_HINTS = (
    '/zhengce/', '/zhengceku/', '/gongbao/', '/xxgk/', '/zfxxgk', '/fl/',
    '/gongkai/', '/content_', '/art/', '/law', '/statute', '/legislation',
)


def publisher_of(url: str) -> str:
    """出版者 = 注册域。它回答"谁发的"，不回答"谁做的"。"""
    return _registered_domain(str(url or ''))


# 托管/仓储型站点：域名是"库"，不是"出版者"。
# 同一个 arxiv.org 上的两篇论文来自不同作者、不同研究组，把它们并成一个根源是
# 错的；同一家报社的两篇文章（同域名）才该并。这两种情况必须分开处理。
_HOSTING_PLATFORMS = (
    'arxiv.org', 'openreview.net', 'ssrn.com', 'researchgate.net',
    'semanticscholar.org', 'biorxiv.org', 'medrxiv.org', 'zenodo.org',
    'figshare.com', 'osf.io', 'github.com', 'gitee.com', 'doi.org',
    'ncbi.nlm.nih.gov', 'papers.nips.cc', 'aclanthology.org', 'ieeexplore.ieee.org',
    'dl.acm.org', 'springer.com', 'sciencedirect.com', 'nature.com', 'mdpi.com',
)


def is_hosting_platform(url: str) -> bool:
    host = (urlparse(str(url or '')).hostname or '').lower()
    if not host:
        return False
    return any(host == p or host.endswith('.' + p) for p in _HOSTING_PLATFORMS)


def _hosted_work_id(url: str) -> str:
    """托管站上的"这一件作品"的 id。

    关键区别：arxiv 的 `/abs/x` 与 `/pdf/x` 是**同一篇论文的两个通道**，
    它们必须并成一个根源（否则"同一个制品被两条通道反查"会被算成两份证据）；
    而 `/abs/x` 与 `/abs/y` 是两篇论文，必须分开（否则"都在 arxiv.org"会把
    不同研究组的独立工作并成一条）。
    """
    u = str(url or '')
    host = (urlparse(u).hostname or '').lower()
    path = (urlparse(u).path or '')
    if host == 'arxiv.org' or host.endswith('.arxiv.org'):
        m = re.search(r'(\d{4}\.\d{4,5})', path)
        if m:
            return 'arxiv:' + m.group(1)
    if host in ('doi.org', 'dx.doi.org'):
        return 'doi:' + path.strip('/').lower()
    if host in ('github.com', 'gitee.com', 'gitlab.com'):
        parts = [p for p in path.split('/') if p]
        if len(parts) >= 2:
            return f'{host}/' + '/'.join(parts[:2]).lower()
    if host == 'openreview.net':
        m = re.search(r'[?&]id=([\w-]+)', u)
        if m:
            return 'openreview:' + m.group(1)
    return u.split('#')[0].split('?')[0].rstrip('/').lower()


def root_key_of(url: str) -> str:
    """来源的**根源键**：同键即视为同一份证据。

    默认用出版者（注册域）；托管/仓储型站点改用"这一件作品的 id"——
    域名是"库"不是"出版者"，同一家库里的两篇论文不能并成一条证据。
    """
    u = str(url or '')
    if is_hosting_platform(u):
        return _hosted_work_id(u)
    return publisher_of(u)


def _origin_who_plausible(who: str) -> bool:
    """声明的出处是否像「发布者」，而不是被正则误吞的页面元数据字段。

    实测政策页面头部常见 `信息来源： 信息提供日期：2026-09-16`：`来源：` 后面的值
    为空，旧正则跨空白把下一个字段「信息提供日期：2026-09-16」当成出处，整页被
    判成 syndicated，origin 角色丢失。看到日期/浏览等字段标签就拒收，宁可不补。
    """
    w = str(who or '').strip().strip('，。；;、')
    if not w or w in ('无', '不详', '未知', '-', '—'):
        return False
    if re.match(
            r'^(?:信息提供日期|信息发布日期|发布日期|发布时间|成文日期|更新日期|'
            r'日期|时间|来源|作者|编辑|责任编辑|浏览次数|访问量|点击量)'
            r'(?:\s*[:：]|$)', w):
        return False
    if re.search(r'(?:日期|时间)\s*[:：]\s*\d{4}', w):
        return False
    return True


def declared_origin(text: str) -> str:
    """正文/标题里自报的派生出处。没有声明就返回 ''（不猜）。"""
    blob = str(text or '')
    if not blob:
        return ''
    for pat in _DERIVATION_DECL:
        m = pat.search(blob)
        if m:
            who = (m.group('who') or '').strip()
            if _origin_who_plausible(who):
                return who
    return ''


def looks_commentary(title: str) -> bool:
    t = str(title or '')
    return any(p.search(t) for p in _COMMENTARY_DECL)


def looks_aggregator(url: str) -> bool:
    u = str(url or '').lower()
    return any(h in u for h in _AGGREGATOR_HOSTS)


def looks_origin_host(url: str) -> bool:
    """一手发布者的站点形态。注意：这是"可能是原文"，不是"一定是"。"""
    u = str(url or '')
    host = (urlparse(u).hostname or '').lower()
    if not host:
        return False
    if any(host == s.lstrip('.') or host.endswith(s) for s in _ORIGIN_HOST_SUFFIX):
        return True
    path = (urlparse(u).path or '').lower()
    return any(h in path for h in _ORIGIN_PATH_HINTS)


def classify_role(url: str, title: str = '', text: str = '',
                  declared: str = '') -> str:
    """来源角色。判断顺序即优先级：声明 > 聚合 > 解读 > 一手形态 > 未知。

    v6.158.6：`declared` 是调用方从页面骨架（正文容器之外）拿到的出处声明——
    v6.158.4 的正文容器会把页头「来源：X」一起削掉，单看 text 看不见它
    （同批对照：syndicated 9 → 2）。传进来就按「有声明」判 syndicated。
    """
    if declared or declared_origin(text) or declared_origin(title):
        return 'syndicated'
    if looks_aggregator(url):
        return 'aggregator'
    if looks_commentary(title):
        return 'commentary'
    if looks_origin_host(url):
        return 'origin'
    return 'unknown'


# ---------------------------------------------------------------------------
# 信号二：正文近重复 → 证据根源分组
# ---------------------------------------------------------------------------

def body_of(src: Dict[str, Any]) -> str:
    """取一条来源可用的正文文本。`content_head` 是写入账本时留下的指纹正文。

    v6.158.0：`body_text`（v6.148 起抓回的页面正文）排到最前。
    在此之前这里只读 `content` 等键——那是引擎给的 80~100 字摘要，
    于是「正文近重复」比的一直是摘要，抓回来的正文从没进过近重复比对。
    实测同一批 61 条：只比摘要 roots=24 / confirmed=2，一条自报转载都没认出；
    比正文 roots=26 / confirmed=6，还多认出 5 条自报转载（declared_origin）。
    """
    for key in ('body_text', 'content', 'body', 'content_head', 'snippet', 'summary'):
        val = src.get(key)
        if isinstance(val, str) and len(val.strip()) >= MIN_BODY_CHARS:
            return val.strip()
    return ''


def _root_id(urls: Sequence[str]) -> str:
    """根源 id 必须**与传入顺序无关**：同一组来源在任何子集里都应算出同一个 id，
    否则账本分开写、分开读时会得到两个根源（比不合并更糟）。"""
    joined = '|'.join(sorted(str(u) for u in urls))
    return 'root:' + hashlib.sha1(joined.encode('utf-8')).hexdigest()[:10]


def _norm(text: str) -> str:
    try:
        from similarity import normalize_text
        return normalize_text(text)
    except Exception:
        return re.sub(r'\s+', '', str(text or '').lower())


def _verbatim_ratio_norm(na: str, nb: str) -> float:
    """`verbatim_ratio` 的已归一化版本（cluster_roots 预计算后复用，省掉逐对重复归一）。"""
    na, nb = na[:_VERBATIM_MAX], nb[:_VERBATIM_MAX]
    if not na or not nb:
        return 0.0
    sm = difflib.SequenceMatcher(None, na, nb, autojunk=False)
    m = sm.find_longest_match(0, len(na), 0, len(nb))
    return m.size / min(len(na), len(nb))


def verbatim_ratio(a: str, b: str) -> float:
    """最长逐字重合块 / 较短文本长度。回答"这篇有多少是逐字照抄那篇"。

    用 stdlib `difflib`，不引第三方库；对"加导语的转载"比整篇 Jaccard 稳。
    """
    return _verbatim_ratio_norm(_norm(a), _norm(b))


# 长正文两两比 difflib 的最长公共块是 O(m·n)：24 条唯一全文实测 3.77s
# （24 选 2 = 276 对）。先用**朴素 3-gram 的包含度**筛一道再决定要不要进 difflib：
# verbatim >= 0.6 意味着较长文本里有一块至少占较短文本六成的连续子串，
# 其 3-gram 至少有 ~六成落在对方集合里。实测 56 对 verbatim>=0.6 的 pair，
# 包含度最低 0.891 —— 闸放 0.4，留足余量。
#
# 注意这里用朴素字符 3-gram，不是 similarity.char_ngrams：后者把连续字母数字
# 串当成一个 token（'W:...'），纯英文文本只会产出 1 个 token、包含度非 0 即 1，
# 拿它当闸会把「英文原文 + 后接一段」这种本该靠 verbatim 命中的 pair 误筛掉。
_VERBATIM_GUARD = 0.4


def _plain_trigrams(t: str) -> set:
    if len(t) < 3:
        return {t} if t else set()
    return {t[i:i + 3] for i in range(len(t) - 2)}


def _same_root_prepared(na: str, nb: str, ta: set, tb: set, ca: set, cb: set,
                        threshold: float) -> bool:
    """same_root_text 的预计算版：na/nb 已 `_norm`；ca/cb 是 similarity.char_ngrams；
    ta/tb 是朴素 3-gram（只用于包含度闸）。判据与 same_root_text 逐条等价。"""
    if not na or not nb:
        return False
    if ca and cb:
        inter = len(ca & cb)
        union = len(ca) + len(cb) - inter
        if union and inter / union >= threshold:
            return True
    if ta and tb:
        inter2 = len(ta & tb)
        if inter2 / min(len(ta), len(tb)) < _VERBATIM_GUARD:
            return False
    return _verbatim_ratio_norm(na, nb) >= ROOT_VERBATIM


def same_root_text(a: str, b: str,
                   threshold: float = ROOT_SIMILARITY,
                   verbatim: float = ROOT_VERBATIM) -> bool:
    """两段正文是否同出一源。整篇相似 **或** 存在大段逐字重合都算。"""
    if not a or not b:
        return False
    if verbatim_ratio(a, b) >= verbatim:
        return True
    return text_similarity(a, b) >= threshold


def cluster_roots(sources: Sequence[Dict[str, Any]],
                  threshold: float = ROOT_SIMILARITY) -> List[List[int]]:
    """按正文近重复把来源分组（并查集），返回下标分组。

    只对**有正文**的来源做近重复比对；没有正文的来源各自成组——
    这是"不知道"的忠实表达，不是"判定它们独立"。
    """
    bodies = [body_of(s) for s in sources]
    n = len(sources)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[max(ri, rj)] = min(ri, rj)

    # v6.158.0：同一份正文的 norm / 两套 n-gram 只算一次（原来逐对重算）。
    # 判据本身没动：仍是「整篇 Jaccard >= threshold 或 verbatim >= ROOT_VERBATIM」，
    # 只是把 difflib 那一步放到了包含度闸之后。
    norms = [_norm(b) if b else '' for b in bodies]
    if _char_ngrams is not None:
        cgrams = [_char_ngrams(b) if b else set() for b in bodies]
        trigrams = [_plain_trigrams(nm) if nm else set() for nm in norms]
    else:
        cgrams = trigrams = None

    for i in range(n):
        if not bodies[i]:
            continue
        for j in range(i + 1, n):
            if not bodies[j]:
                continue
            if cgrams is not None:
                hit = _same_root_prepared(
                    norms[i], norms[j], trigrams[i], trigrams[j],
                    cgrams[i], cgrams[j], threshold)
            else:
                hit = same_root_text(bodies[i], bodies[j], threshold)
            if hit:
                union(i, j)

    groups: Dict[int, List[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return [groups[k] for k in sorted(groups)]


def annotate(sources: Sequence[Dict[str, Any]],
             threshold: float = ROOT_SIMILARITY) -> List[Dict[str, Any]]:
    """给每条来源补上 publisher_id / evidence_root_id / source_role /
    independence_status 四个字段（不修改入参，返回新列表）。

    根源的确定顺序（与业界信号强度一致）：
    1. 调用方已写明 `evidence_root_id`（最权威，来自抓取阶段解析的
       canonical / isBasedOn）→ 直接用；
    2. 正文近重复分组（同组的用同一个 root id）；
    3. 正文里自报转载出处 → root 用出处归一；
    4. 都不成立 → root = 出版者（**assumed**，不是 confirmed）。
    """
    out: List[Dict[str, Any]] = []
    groups = cluster_roots(sources, threshold)
    member_of: Dict[int, List[int]] = {i: g for g in groups for i in g}

    for idx, src in enumerate(sources):
        item = dict(src)
        url = str(item.get('url', '') or '')
        title = str(item.get('title', '') or '')
        body = body_of(item)
        pub = item.get('publisher_id') or publisher_of(url)
        # v6.158.6：抓正文时从页面骨架里取到的出处声明（容器削掉页头「来源：X」的补丁）。
        # 正文里自己有的优先，没有才用元数据——与「先看正文再看别处」同序。
        meta_decl = str(item.get('declared_origin') or '').strip()
        role = item.get('source_role') or classify_role(url, title, body,
                                                        declared=meta_decl)
        origin_decl = declared_origin(body) or meta_decl or ''

        explicit_root = str(item.get('evidence_root_id') or '').strip()
        # v6.158.3：写账时「按出版者推」的根源是**推断**，不是谁声明的 —— 回读时不能当 declared_root。
        # 账本 source 记录存的是 add_source 单条 annotate 的原样输出（evidence_root_id 常年就等于
        # publisher_id）；旧读法把它当「调用方声明的 canonical/isBasedOn」，于是
        # independent_roots(ledger.sources()) 报 confirmed_roots=全部、assumed_roots=0 ——
        # 「独立性未核」被算成了「已确认」（实测 2 个只按出版者的来源：confirmed 2 / assumed 0）。
        # 判别：root_basis 写明 publisher_only；或老记录没有 root_basis、而 evidence_root_id
        # 恰好就是出版者键。只有真正的声明（canonical / isBasedOn）与正文推出的根源才配 declared。
        _basis_in = str(item.get('root_basis') or '').strip()
        if explicit_root and (_basis_in == 'publisher_only'
                              or (not _basis_in
                                  and explicit_root == str(item.get('publisher_id') or ''))):
            explicit_root = ''
        group = member_of.get(idx, [idx])
        group_urls = [str(sources[i].get('url', '') or '') for i in group]

        if explicit_root:
            root, basis = explicit_root, 'declared_root'
        elif body and len(group) > 1:
            root, basis = _root_id(group_urls), 'body_cluster'
        elif origin_decl:
            # v6.158.19：出处归一——root 只按「出处名」算（不再拼 group_urls）。
            # 旧写法 `_root_id([origin_decl] + group_urls)` 把 url 也揉进去了：两条
            # 转载自同一出处的稿子（不同 url）算出两个 root ——「root 用出处归一」
            # 成了各自为政，两篇转载被算成 2 个 confirmed 根源（假绿）。
            root, basis = _root_id([origin_decl]), 'attributed_origin'
        else:
            root, basis = root_key_of(url) or _root_id([url]), 'publisher_only'
            if is_hosting_platform(url):
                basis = 'per_url_host'

        if len(group) > 1 or (explicit_root and root != (pub or url)):
            status = 'same_root'
        elif basis in ('body_cluster', 'declared_root', 'attributed_origin'):
            status = 'independent'
        else:
            status = 'unknown'

        item['publisher_id'] = pub
        item['evidence_root_id'] = root
        item['source_role'] = role
        item['independence_status'] = status
        item['root_basis'] = basis
        if origin_decl:
            item['declared_origin'] = origin_decl
        out.append(item)
    return out


# 「派生型」角色：解读、评论、聚合。它们**不是独立证据**——
# 一篇"一文读懂某政策"和原文说的是同一件事，把它算成第二份独立证据，
# 等于把"我读过同一份文件两次"当成交叉验证（实测：现在 10 篇解读能被算成
# 10 个独立来源）。转发（syndicated）不在此列：它已被并入同一个根源组，
# 用来证明"这份文件确实存在并流传"，但不是独立观察。
DERIVATIVE_ROLES = ('commentary', 'aggregator')


def independent_roots(sources: Sequence[Dict[str, Any]],
                      threshold: float = ROOT_SIMILARITY) -> Dict[str, Any]:
    """独立根源统计。

    - `roots`             —— 判出来的**独立证据根源**数（替代"注册域数"的计数；
      全部由解读/聚合构成的根源不计入，见 `derivative_roots`）
    - `confirmed_roots`   —— 有正文近重复或出处声明支撑的根源数
      （这一组本身有依据，不是只按出版者猜的；**不等于**已确认这一组与别的组
      互相独立——那要 claim 级证据，v6.158.12 起 evidence_grade 不再拿 assumed
      根源当独立证据）
    - `assumed_roots`     —— 只靠"不同出版者"推出来的根源数（独立性**未核**）
    - `derivative_roots`  —— 只由解读/聚合构成的组数（存在，但不是独立证据）
    - `role_counts`       —— 角色分布，供报告披露"其中几篇是解读/转载"
    """
    ann = annotate(sources, threshold)
    groups: Dict[str, List[str]] = {}
    basis_of: Dict[str, str] = {}
    roles_of: Dict[str, List[str]] = {}
    roles: Dict[str, int] = {}
    for s in ann:
        root = str(s.get('evidence_root_id', ''))
        groups.setdefault(root, []).append(str(s.get('url', '')))
        basis_of.setdefault(root, str(s.get('root_basis', '')))
        role = str(s.get('source_role', 'unknown'))
        roles_of.setdefault(root, []).append(role)
        roles[role] = roles.get(role, 0) + 1
    derivative = [r for r in groups
                  if all(x in DERIVATIVE_ROLES for x in roles_of.get(r, []))]
    counted = [r for r in groups if r not in derivative]
    confirmed = sum(1 for r in counted if basis_of[r] != 'publisher_only')
    return {
        'sources': len(ann),
        'publishers': len({s.get('publisher_id') for s in ann if s.get('publisher_id')}),
        'roots': len(counted),
        'confirmed_roots': confirmed,
        'assumed_roots': len(counted) - confirmed,
        'derivative_roots': len(derivative),
        'role_counts': dict(sorted(roles.items())),
        'root_groups': {r: groups[r] for r in sorted(counted)},
        'annotated': ann,
    }


# 外部评审「四态证据关系」（v6.158.18）
DEPENDENCY_STATES = ('SHARED_ORIGIN', 'LIKELY_DEPENDENT',
                     'INDEPENDENT_SUPPORTED', 'UNKNOWN')


def dependency_relation(a: Dict[str, Any], b: Dict[str, Any],
                        threshold: float = ROOT_SIMILARITY) -> str:
    """两条来源之间的依赖关系——四态之一（v6.158.18，外部评审 §4.2）。

    - `SHARED_ORIGIN`         annotate 后同一 evidence_root_id（声明根源 / 正文聚类 /
                              自报出处 把两条并进同一个根源组）
    - `LIKELY_DEPENDENT`      不同根源，但任一方是派生角色（commentary / aggregator）——
                              解读、聚合站是对同一原文的加工，不是独立观察
    - `INDEPENDENT_SUPPORTED` 不同根源，且两边的 root_basis 都不是 publisher_only
                              （有依据的根源，不是只按出版者推的）
    - `UNKNOWN`               其余（只有「不同出版者 / 不同措辞」这类弱信号）

    关键纪律：「没有发现同源」不等于「已确认独立」——弱信号落 UNKNOWN，不落独立。
    """
    ann = annotate([a, b], threshold)
    ra = str(ann[0].get('evidence_root_id') or '')
    rb = str(ann[1].get('evidence_root_id') or '')
    if ra and ra == rb:
        return 'SHARED_ORIGIN'
    roles = {str(ann[0].get('source_role') or ''),
             str(ann[1].get('source_role') or '')}
    if roles & set(DERIVATIVE_ROLES):
        return 'LIKELY_DEPENDENT'
    ba = str(ann[0].get('root_basis') or '')
    bb = str(ann[1].get('root_basis') or '')
    if ba and bb and ba != 'publisher_only' and bb != 'publisher_only':
        return 'INDEPENDENT_SUPPORTED'
    return 'UNKNOWN'


def independence_verdict(sources: Sequence[Dict[str, Any]],
                         need: int = 2,
                         threshold: float = ROOT_SIMILARITY) -> Dict[str, Any]:
    """一组来源的「独立性够不够」——统一的裁决（v6.158.13）。

    evidence_grade（三色分级）与 validate_report（verified 的独立来源够不够）
    **共用这一把尺**：一处说「黄：独立性未确认」、另一处照样放行 verified 的
    两套口径不允许存在（外部评审八条不变量第 8 条）。

    判据：`confirmed_roots >= need` 才算够——只按出版者推出来的（assumed，
    publisher_only）不是独立证据：「不同域名/不同措辞不等于独立证据」。
    """
    st = independent_roots(sources, threshold)
    roots = int(st.get('roots') or 0)
    confirmed = int(st.get('confirmed_roots') or 0)
    return {
        'roots': roots,
        'confirmed_roots': confirmed,
        'assumed_roots': int(st.get('assumed_roots') or 0),
        'derivative_roots': int(st.get('derivative_roots') or 0),
        'need': int(need),
        'sufficient': confirmed >= int(need),
        'why': (f'{confirmed}/{roots} 个根源有独立性依据（需 {need} 个）'
                if confirmed < int(need) else f'{confirmed} 个根源有独立性依据'),
    }


def effective_independent_count(sources: Sequence[Dict[str, Any]],
                                threshold: float = ROOT_SIMILARITY) -> int:
    """有效独立来源数 = 根源数。

    与 `similarity.effective_independent_count`（标题指纹去重）的关系：
    标题指纹是**根源判定的一个弱信号**，所以在没有任何正文、也没有出处声明时，
    这里退回标题指纹去重——保持既有行为不变（老账本没有正文，不能因为本版
    就突然全部判定"独立性未核"而降级历史报告）。
    """
    if not sources:
        return 0
    has_body = any(body_of(s) for s in sources)
    has_decl = any(str(s.get('evidence_root_id') or '').strip() for s in sources) or \
        any(declared_origin(body_of(s)) for s in sources)
    if not has_body and not has_decl:
        try:
            from similarity import effective_independent_count as _title_count
            return _title_count(list(sources))
        except Exception:
            pass
    return int(independent_roots(sources, threshold)['roots'])


# ---------------------------------------------------------------------------
# 一个把发现说人话的摘要（给报告与回执用）
# ---------------------------------------------------------------------------

def describe(stats: Dict[str, Any]) -> str:
    roles = stats.get('role_counts') or {}
    bits = [f"{stats['sources']} 条来源 → {stats['roots']} 个证据根源"]
    if stats.get('assumed_roots'):
        bits.append(f"其中 {stats['assumed_roots']} 个只按出版者推定、独立性未核")
    if stats.get('derivative_roots'):
        bits.append(f"{stats['derivative_roots']} 个根源整组都是解读/聚合，不计入独立证据")
    if roles.get('syndicated'):
        bits.append(f"{roles['syndicated']} 条自报转载")
    if roles.get('commentary'):
        bits.append(f"{roles['commentary']} 条为解读/评论（不构成独立验证）")
    return '；'.join(bits)


def _main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description='来源身份：出版者 / 证据根源 / 角色 / 独立性（离线、只看给定字段）')
    ap.add_argument('--sources', required=True, help='来源 JSON：列表或 {"sources": [...]}')
    ap.add_argument('--threshold', type=float, default=ROOT_SIMILARITY,
                    help=f'正文近重复阈值（默认 {ROOT_SIMILARITY}）')
    ap.add_argument('--json', action='store_true', help='输出机器可读 JSON')
    args = ap.parse_args(argv)

    raw = json.loads(open(args.sources, encoding='utf-8').read())
    srcs = raw.get('sources', []) if isinstance(raw, dict) else raw
    stats = independent_roots(srcs, args.threshold)
    if args.json:
        print(json.dumps(stats, ensure_ascii=False, indent=2))
        return 0
    print(describe(stats))
    for root, urls in stats['root_groups'].items():
        for u in urls:
            print(f'  {root}  {u}')
    return 0


if __name__ == '__main__':
    sys.exit(_main())
