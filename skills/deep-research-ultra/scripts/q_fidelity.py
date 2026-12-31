# -*- coding: utf-8 -*-
"""检索保真：这一发查询，引擎到底搜了什么（v6.145）。

## 为什么要有这个模块

2026-12-15 在本机实测到一个**看不出来**的失效：同一个出口、同一时刻，
`cn.bing.com/search` 收到 `技术转移 政策`，回来的是 10 条「技术」的词条页
（baike/技术、runoob、技术导航…）。而页面 `<title>` 与搜索框都回显整条查询，
响应里没有任何「已改写查询」的提示——从外面看完全是一次成功检索：
有 10 条结果、页面 113KB、HTTP 200。

后果不是「结果少」，是**整条调研的地基是别人的主题**：这些结果与查询词几乎零重叠，
判定器把 10 条全判 `relevance_capped`（unrated），工具于是把病因说成
「查询词太窄，换个说法」——把**通道削词**误诊成**用户词写得不好**。
用户照着这个建议换三次说法，三次都还打在同一个只搜首项的通道上。

所以这里做一件事：**把"引擎这一发只搜了首项"当场认出来**，并说清这不是没资料。

## 判据（确定性、可复算）

对一次（引擎 × 查询）的结果集：

1. 取查询的**内容词**（去操作符、去停用词、去纯年份）；
2. 每个内容词算 support = 命中它的结果条数。「命中」放宽到
   **词本身 / 词的前缀（长度 ≥2 且 ≥ 词长一半）**——因为真实失效长这样：
   词 `技术转移` 在结果里以 `技术` 出现，字面包含判 0，前缀判命中；
3. 内容词 <2 个 → `untestable`（一个词没什么可削的）；
   结果 <3 条 → `untestable`（样本太少，不判）；
   首词 support=0 → `untestable`（结果与查询整体无关，判不了是被削还是走偏）；
4. 首词有命中、而**其余所有内容词 support 全 0** → `degenerate`（只搜了首项）；
5. 部分内容词 0 → `partial`（列出缺哪些）；全都有命中 → `ok`。

「判不了」一律进 `untestable` 而不是 `ok`：**不知道 ≠ 通过**。

## 与既有口径的关系

- 不取代 `_report_language_mismatch`：那条管的是「中文查询 × 外文语料」，
  这里管的是「查询被通道削词」。两者可以同时成立，但结论不同
  —— 前者换语言/换源，后者换通道。
- 不做任何网络请求、不改结果、不参与打分；只产出一份可写进产出 JSON 的判断。
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Sequence

SCHEMA_VERSION = 1

VERDICTS = ('ok', 'partial', 'degenerate', 'untestable')

VERDICT_ZH = {
    'ok': '整条查询都用上了',
    'partial': '只用到一部分词',
    'degenerate': '只搜了首项',
    'untestable': '判不了',
}

# 判据门槛（写死，便于复算；改动要连测试一起改）
MIN_TERMS = 2          # 少于两个内容词就不判"被削"
MIN_RESULTS = 3        # 少于三条结果不判

# 非内容词：连接词、量词、以及"看起来像主题其实不区分"的通用限定词
_STOP_TERMS = frozenset({
    '的', '和', '与', '及', '或', '在', '对', '是', '了', '有', '无', '中', '内',
    '等', '个', '些', '这', '那', '其', '之', '为', '以', '并', '而', '就', '都',
    '最新', '现状', '主要', '主流', '国内', '全球', '相关', '情况', '问题', '研究',
    'and', 'or', 'not', 'the', 'of', 'in', 'on', 'for', 'to', 'with', 'a', 'an',
})

# 站内/排除/加词这类检索算符：算符不是内容
_OPERATOR_PREFIX = ('site:', 'inurl:', 'intitle:', 'inbody:', 'filetype:', 'link:')

# 查询词之间的分隔：空白 + 中英文标点（含顿号、逗号、分号、斜杠、竖线）
_SEP = ' \t\r\n\u3000、，,；;／/|｜·'


def content_terms(query: str) -> List[str]:
    """查询 → 内容词表（保持原顺序，去重）。

    去操作符、去引号、去停用词、去纯年份（`2024` 这类在结果页里到处都是，
    留着会让"只搜首项"被年份的偶然命中掩盖）；保留 `LFP` / `DOI` 这类短英文词。
    """
    q = (query or '').strip()
    if not q:
        return []
    # 引号只是"整条精确"的标记，词还是那些词
    for ch in ('"', '“', '”', "'", '‘', '’'):
        q = q.replace(ch, ' ')
    raw: List[str] = []
    for tok in _split(q):
        tok = tok.strip()
        if not tok:
            continue
        low = tok.lower()
        if low.startswith(_OPERATOR_PREFIX):
            continue
        if low.startswith('-') or low.startswith('+'):
            tok = tok[1:].strip()
            low = tok.lower()
            if not tok:
                continue
        if low in _STOP_TERMS:
            continue
        if _is_year(tok):
            continue
        if len(tok) < 2:
            continue
        raw.append(tok)
    seen = set()
    out: List[str] = []
    for t in raw:
        key = t.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(t)
    return out


def _split(q: str) -> List[str]:
    """按分隔符切词（不用 re.split 是为了同时处理全角空格与中文标点）"""
    out: List[str] = []
    buf: List[str] = []
    for ch in q:
        if ch in _SEP:
            if buf:
                out.append(''.join(buf))
                buf = []
            continue
        buf.append(ch)
    if buf:
        out.append(''.join(buf))
    return out


def _is_year(tok: str) -> bool:
    return len(tok) == 4 and tok.isdigit() and tok[:2] in ('19', '20')


def _text_of_result(r: Any) -> str:
    """结果 → 用于判命中的文本（标题 + 摘要，小写）。

    摘要必须算进来：不少条目主题写在正文里、标题只有栏目名；
    但**只有标题全空**时才不看摘要是不行的——反过来只看标题会漏掉一半命中。
    """
    if isinstance(r, dict):
        title = r.get('title') or ''
        body = r.get('content') or r.get('snippet') or ''
    else:
        title = getattr(r, 'title', '') or ''
        body = getattr(r, 'content', '') or ''
    return f'{title}\n{body}'.lower()


def _prefixes(term: str) -> List[str]:
    """词的前缀（长度 ≥2 且 ≥ 词长一半），长到短。

    中文没有空格分词，`技术转移` 被削成 `技术` 时字面包含判不中，
    但 `技术` 是它的前缀——这一档是给这种真实失效留的。
    """
    n = len(term)
    if n < 4:
        return []
    lowest = max(2, (n + 1) // 2)
    out = []
    for k in range(n - 1, lowest - 1, -1):
        out.append(term[:k])
    return out


def _hits(term: str, texts: Sequence[str]) -> int:
    """命中条数：完整词优先，命中不到再按前缀档放宽"""
    t = term.lower()
    n = sum(1 for x in texts if t in x)
    if n:
        return n
    for pre in _prefixes(t):
        n = sum(1 for x in texts if pre in x)
        if n:
            return n
    return 0


def assess(query: str, results: Iterable[Any]) -> Dict[str, Any]:
    """判一次（查询 × 结果集）有没有被削成首项。

    返回 dict：`verdict` / `terms` / `support` / `missing` / `leading` / `reason` / `note`。
    `verdict` 只取 `VERDICTS` 之一；`reason` 用人话写清判据与实测数字。
    """
    items = list(results or [])
    texts = [_text_of_result(r) for r in items]
    terms = content_terms(query)
    out: Dict[str, Any] = {
        'schema_version': SCHEMA_VERSION,
        'query': query,
        'n_results': len(items),
        'terms': terms,
        'support': {},
        'missing': [],
        'leading': terms[0] if terms else '',
        'verdict': 'untestable',
        'reason': '',
        'note': '',
    }

    if len(terms) < MIN_TERMS:
        out['reason'] = (f'查询只有 {len(terms)} 个内容词 —— 没有"被削成首项"这回事，'
                         f'不判（不是通过）')
        out['note'] = VERDICT_ZH['untestable']
        return out
    if len(items) < MIN_RESULTS:
        out['reason'] = f'只有 {len(items)} 条结果（<{MIN_RESULTS}），样本太少不判'
        out['note'] = VERDICT_ZH['untestable']
        return out

    support = {t: _hits(t, texts) for t in terms}
    out['support'] = support
    leading = terms[0]
    others = terms[1:]
    out['missing'] = [t for t in others if support[t] == 0]

    if support[leading] == 0:
        out['reason'] = (f'首词「{leading}」在 {len(items)} 条结果里一条都没命中 —— '
                         f'结果与这条查询整体无关，判不出是被削词还是走偏')
        out['note'] = VERDICT_ZH['untestable']
        return out

    if len(out['missing']) == len(others):
        out['verdict'] = 'degenerate'
        out['reason'] = (f'首词「{leading}」命中 {support[leading]}/{len(items)} 条，'
                         f'其余 {len(others)} 个内容词（{"、".join(others)}）全 0 —— '
                         f'这个通道把多词查询削成了第一个词')
        out['note'] = VERDICT_ZH['degenerate']
        return out

    if out['missing']:
        out['verdict'] = 'partial'
        out['reason'] = (f'命中 {len(terms) - len(out["missing"])}/{len(terms)} 个内容词，'
                         f'缺：{"、".join(out["missing"])}')
        out['note'] = VERDICT_ZH['partial']
        return out

    out['verdict'] = 'ok'
    out['reason'] = f'{len(terms)} 个内容词全部有命中'
    out['note'] = VERDICT_ZH['ok']
    return out


def _engine_of(r: Any) -> str:
    if isinstance(r, dict):
        return (r.get('engine') or r.get('source') or '') or ''
    return (getattr(r, 'engine', '') or getattr(r, 'source', '') or '')


def _query_of(r: Any) -> str:
    if isinstance(r, dict):
        return (r.get('query') or '') or ''
    return (getattr(r, 'query', '') or '') or ''


def assess_run(results: Iterable[Any]) -> Dict[str, Any]:
    """把一次运行的结果按（引擎 × 实际发出的查询）分组再逐组判定。

    为什么要分组而不是拿原始问题整体判：`SearchResult.query` 记的是**真正发出去的那条查询**
    （引擎改写查询时必须记，否则命中不可解释）。扩出来的变体、按语言换过的查询
    各自有各自的保真度，混在一起判会把"某一条变体被削"平均掉。

    没有 `query` 字段的结果（老缓存/别的源）不参与判定，并在 `skipped` 里报数字。
    """
    groups: Dict[tuple, List[Any]] = {}
    skipped = 0
    for r in results or []:
        q = _query_of(r)
        if not q.strip():
            skipped += 1
            continue
        groups.setdefault((_engine_of(r), q), []).append(r)

    items: List[Dict[str, Any]] = []
    for (engine, q), rs in groups.items():
        a = assess(q, rs)
        a['engine'] = engine
        items.append(a)

    by_verdict: Dict[str, int] = {v: 0 for v in VERDICTS}
    for a in items:
        by_verdict[a['verdict']] = by_verdict.get(a['verdict'], 0) + 1

    worst = 'ok'
    for v in ('degenerate', 'partial', 'untestable', 'ok'):
        if by_verdict.get(v):
            worst = v
            break
    if not items:
        worst = 'untestable'

    return {
        'schema_version': SCHEMA_VERSION,
        'n_groups': len(items),
        'n_skipped_no_query': skipped,
        'by_verdict': by_verdict,
        'worst': worst,
        'degenerate_engines': sorted({a['engine'] for a in items
                                      if a['verdict'] == 'degenerate' and a['engine']}),
        'items': items,
    }


def one_line(payload: Dict[str, Any]) -> str:
    """给 stderr 的一句话（无问题返回空串：不刷屏）。"""
    if not payload:
        return ''
    deg = [a for a in payload.get('items') or [] if a.get('verdict') == 'degenerate']
    if not deg:
        return ''
    engines = '、'.join(sorted({a.get('engine') or '?' for a in deg}))
    first = deg[0]
    example = first.get('query') or ''
    missing = '、'.join(first.get('missing') or [])
    return (f'[CHECK] 检索保真：{len(deg)} 组（引擎×查询）被削成了首项 —— '
            f'{engines} 收到「{example}」，'
            f'其余内容词（{missing}）在结果里 0 命中。'
            f'这不是「没资料」，是这个通道只搜了第一个词；'
            f'换 --sources bing-academic（本机实测唯一尊重整条查询的免 key 通道）或补别的源重打这一发。')


def render_md(payload: Dict[str, Any]) -> str:
    """Markdown 片段（给报告/交接看）"""
    if not payload:
        return ''
    lines = ['## 检索保真（这一发查询有没有被通道削词）', '']
    lines.append(f'- 分组：{payload.get("n_groups", 0)} 组（引擎 × 实际发出的查询）；'
                 f'最差判定：{VERDICT_ZH.get(payload.get("worst", ""), "")}')
    bv = payload.get('by_verdict') or {}
    dist = '；'.join(f'{VERDICT_ZH.get(k, k)} {v} 组' for k, v in bv.items() if v)
    lines.append('- 分布：' + (dist or '无'))
    lines.append('')
    lines.append('| 引擎 | 查询 | 判定 | 首词命中 | 缺的内容词 |')
    lines.append('| --- | --- | --- | --- | --- |')
    for a in (payload.get('items') or [])[:20]:
        lead = a.get('leading') or ''
        lines.append('| {} | {} | {} | {}/{} | {} |'.format(
            a.get('engine') or '-', (a.get('query') or '')[:40],
            VERDICT_ZH.get(a.get('verdict', ''), ''),
            (a.get('support') or {}).get(lead, 0), a.get('n_results', 0),
            '、'.join(a.get('missing') or []) or '-'))
    return '\n'.join(lines) + '\n'
