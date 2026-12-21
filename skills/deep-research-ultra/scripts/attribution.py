#!/usr/bin/env python3
"""attribution — 结果归属与三档计数（v6.139.0）

## 为什么要有这个

B1 的病灶：`SubQuestion.findings_count` 在 `plan.py:204` 声明为 0，而 `scripts/`
下**没有任何赋值语句**，只有 `reflect.py:381-385` 在读。缺口判据
`findings_count < MIN_RESULTS_PER_QUESTION(3)` 于是让每个叶子问题永远"证据不足 0 条"
——缺口信号出厂即失真，`--reflect-rounds N` 每轮都算同一个假缺口。

但把 `findings_count` 赋上值只解决一半。另一半更隐蔽：**"捞到 20 条"不等于
"够回答了"**。不相关的结果照样能把缺口关掉，那只是把「恒 0」换成了「恒够」。
GPT 评审里那句话是这一版的立论：查询归属是检索过程事实，证据支持是语义判断，
两者必须分开。

## 本模块量什么（三档，不混）

| 字段 | 含义 | 判据性质 |
|---|---|---|
| `retrieved_count` | 归属到该叶子的结果条数 | 词面命中（宽），检索过程事实 |
| `relevant_count` | 其中相关性达标的条数 | CRAAP relevance 过阈值（严） |
| `supported_claim_count` | 其中能被账本 claim 支撑的条数 | **本版恒 None（未知）** |
| `root_count`（v6.158.0） | 相关结果覆盖的独立证据根源数 | provenance 同尺；派生根源不计 |
| `derivative_relevant_count`（v6.158.5） | 相关条次里来自派生根源的「回声」条次 | 全是回声 → 不关闭缺口 |

第三档故意不给数：账本 claim 目前没有 `leaf_id`，任何赋值都是猜。按本仓既有纪律
（v6.63「不可判定时不装懂」、v6.62「没查过 ≠ 查过了没问题」），未知就写未知，
让缺口判据只用前两档，等账本 schema 带归属后再补。

## 归属规则（确定性、可解释、复用仓内口径）

1. 强信号：结果的 `query`/`lead_query` 命中该叶子的查询集合（叶子问题原串、
   `search_queries`、`query_facets[].query`）→ 直接归属。
2. 词面：用叶子关键词 + 问题按分隔符切出的片段当锚词，任一锚词出现在结果的
   `title`/`content`/`snippet` 里 → 归属。
3. 都命不中 → **不归属**（计入 `unattributed`），不硬塞给任何叶子。
   硬塞的后果是覆盖矩阵看起来更满，而每条都答非所问。

「相关」与「归属」分开：归属宽（词面），相关严（分数）。这正是 A1/A2 两个
基准案例要打的假设——转载与跑题的都被"捞到"了，但它们不该关闭缺口。

## 用法

    python attribution.py --plan plan.json --results results.json [--min-relevance 50]
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

# 与 research.py --min-relevance 的默认值同源（不改那个旋钮，这里只是同口径）
DEFAULT_MIN_RELEVANCE = 50.0
# 一个叶子最少要几条**相关**结果才算"有证据"。
#
# v6.149.1 从 3 改成 1。改的理由不是"3 太严"，是**这根轴根本不该管多源**：
#
#   这根轴只回答一个问题 —— 有没有证据。1 条相关结果就是"有"。
#   "够不够硬"是另一根轴，归 evidence_grade.py 管：它要求 cross_corroborated 时
#   必须有 ≥2 个独立根源，而 single_source **照样算证据**，只是被标出来让读者知道。
#   把 3 塞进归属层，等于用"条数"偷偷代替"独立根源数"——条数不等于根源数：
#   同一份文件被三个地区政府站转载，是 3 条、1 个根源（v6.149 读通 PDF 后实测到的
#   T23/T25/T27 正是这种）。
#
# 实测依据（docs/dev/2026-12-15-判据错位实测-字段槽与关闭约束.md）：事故里 D19
# **一条**结果就把四个需求全答成 direct（山东政策原文写清了金额/条件/时限/机关），
# 按 3 条判它"缺口"→ 补救轮白跑两轮，还可能补进噪音。
#
# 所以：1 条相关即关闭缺口；答得好不好，由证据分级和字段槽说，不由条数说。
DEFAULT_MIN_RELEVANT = 1

# v6.155.0：次归属（多归属）的准入门槛。
#
# 起因：一篇《专精特新认定办法》本来就同时讲认定条件、奖补标准、申报流程、有效期、
# 发文机关。强制它只算一个叶子的证据，另外四个叶子就"缺证据"——这是假缺口的源头。
#
# 但也不能"命中即归属"：叶子的锚词有多有少，泛词叶子凭一个短词就能蹭满。
# 所以门槛跟着主归属走：**次归属至少要拿到主归属命中数的这个比例**（向上取整，至少 1）。
#   主命中 1 个 → 门槛 1（有一处具体词面就算，长正文里的多处共现正是要抓的）
#   主命中 4 个 → 门槛 2
#   主命中 6 个 → 门槛 3
# 实测依据（v6.155.0，v6.154 那次真跑的 5 条有正文的结果重抓）：
#   青岛市政府那份 4850 字文件同时命中「认定条件/申报材料/有效期」三个叶子，
#   而只看摘要时命中 0 个。正文进来 + 多归属，这条才第一次成为三个子问题的证据。
SECONDARY_RATIO = 0.5

_SPLIT = ('—', '–', '-', '|', '/', '：', ':', ' ', '\t')


@dataclass
class LeafCounts:
    """一个叶子的三档计数。"""
    leaf_id: str
    question: str = ''
    retrieved_count: int = 0
    relevant_count: int = 0
    unjudgeable_count: int = 0
    # 本版恒 None：账本 claim 没有 leaf_id，给它一个数字就是编
    supported_claim_count: Optional[int] = None
    matched_anchors: List[str] = field(default_factory=list)
    # v6.158.0：相关结果覆盖的**独立证据根源**数（与 provenance.independent_roots 同口径：
    # 全组都是派生角色——转载/解读/聚合——的根源不计）。None = 判不了（结果没有 URL
    # 或 provenance 不可用），**不是 0**。
    root_count: Optional[int] = None
    # v6.158.5：相关条次中来自**派生根源**（转载/解读/聚合）的条次 —— 「回声」。
    # 与 relevant_count 同轴（条次，多归属会重复计）；全部来自派生根源时
    # `derivative_relevant_count >= relevant_count > 0`：缺口判据不认它（见 apply_counts）。
    derivative_relevant_count: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            'leaf_id': self.leaf_id,
            'question': self.question,
            'retrieved_count': self.retrieved_count,
            'relevant_count': self.relevant_count,
            'unjudgeable_count': self.unjudgeable_count,
            'supported_claim_count': self.supported_claim_count,
            'matched_anchors': self.matched_anchors,
            'root_count': self.root_count,
            'derivative_relevant_count': self.derivative_relevant_count,
        }


@dataclass
class Attribution:
    """一次归属的完整结果。"""
    per_leaf: Dict[str, LeafCounts] = field(default_factory=dict)
    unattributed: int = 0
    # v6.151.0：与主题有关、但分不出属于哪个子问题的条数。
    # 单列而不是并进 unattributed：一个是"无关"，一个是"没能力分派"，
    # 下一步动作完全不同（丢掉 vs 开 fanout 让结果带 query）。
    topic_only: int = 0
    total_results: int = 0
    min_relevance: float = DEFAULT_MIN_RELEVANCE
    # v6.155.0：被 ≥2 个子问题共用的结果条数。
    # 单列的理由和 topic_only 一样——它是个**过程事实**，必须能看见：
    # 否则读者看到"某叶子 1 条证据"，不知道那 1 条同时还是另两个叶子的证据。
    multi_attributed: int = 0
    # 去重后的相关结果条数。`per_leaf[*].relevant_count` 求和是**条次**（多归属会重复计），
    # 两者混用就是拿一个数字糊两个轴 —— v6.152 覆盖率栽的正是这个坑。
    unique_relevant: int = 0
    # v6.158.0：这些相关结果背后有几个**独立证据根源**（同 provenance.independent_roots
    # 的口径：派生角色占满的根源不计）。None = 判不了（没有 URL），不是 0。
    unique_roots: Optional[int] = None
    # v6.158.5：**去重后的**相关结果里，来自派生根源（转载/解读/聚合）的条数。
    # 与 unique_relevant 同轴（条数，不重复计）；同源复述不增加独立根源，只抬高这两个数。
    derivative_relevant_count: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            'total_results': self.total_results,
            'unattributed': self.unattributed,
            'topic_only': self.topic_only,
            'multi_attributed': self.multi_attributed,
            'unique_relevant': self.unique_relevant,
            'unique_roots': self.unique_roots,
            'derivative_relevant_count': self.derivative_relevant_count,
            'min_relevance': self.min_relevance,
            'leaves': [c.to_dict() for c in self.per_leaf.values()],
        }

    def summary_line(self) -> str:
        n_rel = sum(c.relevant_count for c in self.per_leaf.values())
        n_attr = sum(c.retrieved_count for c in self.per_leaf.values())
        n_hit = sum(1 for c in self.per_leaf.values() if c.retrieved_count)
        # v6.151.0：措辞改准。原来写"落进 N 个叶子"，而 N 是**叶子总数**，
        # 一条都没归上时它会读成"10 条落进 5 个叶子"，恰好把最该说清的
        # "一条都没归上"遮掉。
        inner = f'{n_rel} 条次相关 / {self.unique_relevant} 条不同结果'
        if self.unique_roots is not None:
            # v6.158.0：条次与独立根源分开报。11 条同题复述可以是 61 条不同结果
            # 只对应 26 个独立根源——只报条次会把它读成「证据很多」。
            inner += f' / 独立根源 {self.unique_roots} 个'
            if self.derivative_relevant_count:
                # v6.158.5：把「回声」明说出来。同源复述（转载/解读/聚合）只抬高
                # 条次、不增加独立根源——不标出来，读者还是会把 61 条读成 61 份证据。
                inner += (f'（其中 {self.derivative_relevant_count} 条相关结果来自派生根源：'
                          f'转载/解读/聚合，不是独立证据）')
        line = (f'{self.total_results} 条结果：{n_attr} 条次归到 {n_hit}/{len(self.per_leaf)} '
                f'个子问题（{inner}）')
        if self.multi_attributed:
            # 必须说出来：一篇文件同时答三个子问题时，三个叶子各自的计数都 +1，
            # 不说清会被读成"这里有 3 条独立证据"。
            line += f'；{self.multi_attributed} 条被多个子问题共用'
        line += f'；{self.unattributed} 条与主题无关'
        if self.topic_only:
            # 必须说出来。否则用户看到"覆盖率 0"会以为是搜不到，
            # 而真相是"搜到了，只是没按子问题去搜"。
            line += (f'；另有 {self.topic_only} 条**与主题有关但分不出属于哪个子问题**'
                     f'——检索只发了主题查询，结果里没有子问题的词面。'
                     f'要精确分派得让每条结果带着子问题的查询回来：standard 及以上默认已开扇出（若加了 --no-fanout 请去掉），quick 档加 --auto-facets')
        return line


# ---------------------------------------------------------------------------
# 取字段：兼容 SearchResult 对象与 dict 两种形状
# ---------------------------------------------------------------------------

def _get(obj: Any, name: str, default: Any = '') -> Any:
    if isinstance(obj, dict):
        v = obj.get(name, default)
    else:
        v = getattr(obj, name, default)
    return default if v is None else v


def _result_text(result: Any) -> str:
    """结果的可匹配文本：标题 + 摘要 + 抓回的正文，全小写。

    v6.155.0：补 `body_text`。v6.148 起页面正文进 `body_text`（`content` 仍是引擎
    摘要，报告展示形态不变），`score._score_relevance` 当场改成 `body_text or content`，
    但这里漏了——于是同一个结果对象，相关性评分看得见正文，归属看不见。

    实测后果（v6.154 那次真跑 65 条）：5 条抓到正文（1701~4842 字）的结果，
    锚词命中**全是 0**，因为摘要只有 89~104 字、不含维度词。正文白抓。

    正文可能上万字，这里只做 str join，子串判定由调用方做；不清洗、不截断——
    截断会让"讲了但排在后面"的维度词掉出去，那正是要修的错。
    """
    parts = [_get(result, 'title'), _get(result, 'content'),
             _get(result, 'snippet'), _get(result, 'body_text')]
    return ' '.join(str(p) for p in parts if p).lower()


def _relevance_of(result: Any) -> tuple:
    """取 (relevance, capped)。没有评过分 → (None, False)。

    `capped=True` 是 v6.63 的"判定器失效"标记：这时候的 0.0 不是"不相关"，
    是"判不出来"。两者混在一起会让我们把语言不匹配的英文结果当成噪声删掉。
    """
    craap = _get(result, 'craap_score', None)
    if not isinstance(craap, dict):
        return None, False
    rel = craap.get('relevance')
    capped = bool(craap.get('relevance_capped'))
    if rel is None:
        return None, capped
    try:
        return float(rel), capped
    except (TypeError, ValueError):
        return None, capped


# ---------------------------------------------------------------------------
# 锚词
# ---------------------------------------------------------------------------

def _split_terms(text: str) -> List[str]:
    """按 _SPLIT 把一段文字切成词，保序去重，丢掉长度 <2 的碎片。

    中文整句几乎永远不整体命中（`reflect._evaluate_coverage` 的维度命中就吃过
    这个亏，见 B3），所以锚词必须是切开的片段。但**不引入分词器或向量**——
    那要新依赖，且与"不另造口径"冲突。
    """
    s = str(text or '')
    for sep in _SPLIT[1:]:
        s = s.replace(sep, _SPLIT[0])
    out: List[str] = []
    for part in s.split(_SPLIT[0]):
        part = part.strip().lower()
        if len(part) >= 2 and part not in out:
            out.append(part)
    return out


def topic_anchors(topic: str) -> List[str]:
    """主题自己的词面（**含切开的片段**），用来判"这条结果和主题有关吗"。

    v6.151.0：以前只有整串 topic 会被剔除，所以「专精特新 中小企业 奖励 标准
    认定 条件」切出来的六个词在每个叶子里都留着——每个结果对每个叶子都命中，
    第一个叶子通吃。判"和主题有关"是这六个词该干的活，但那是**另一件事**，
    不能让它参与叶子之间的竞争。
    """
    return _split_terms(topic)


def leaf_anchors(node: Any, topic: str = '') -> List[str]:
    """叶子的**区分性**锚词：关键词 + 问题切片，去掉与主题重合的部分。

    只留 specific（区分性）词，共享的主题词由 `topic_anchors()` 单独管：
      - 主题词 → 判「这条结果和主题有关吗」（三态里的 topic_only）
      - 区分词 → 判「它属于哪个子问题」（三态里的归到叶子）

    以前两者混在一起，命中数被主题词拉成常数，`len(hits) > len(matched)`
    严格大于就成了"先到先得"，全部结果落进第一个叶子（v6.150.0 实测：
    10 条全落「现状与主要玩家」，另 4 个叶子零证据）。
    """
    raw: List[str] = []
    for kw in _get(node, 'keywords', []) or []:
        if kw:
            raw.append(str(kw))
    raw.extend(_split_terms(_get(node, 'question', '') or ''))

    shared = set(topic_anchors(topic))
    t = str(topic or '').strip().lower()
    out: List[str] = []
    for a in raw:
        a = a.strip().lower()
        if len(a) < 2 or a in shared or (t and a == t):
            continue
        if a not in out:
            out.append(a)
    return out


def _leaf_queries(node: Any) -> set:
    """叶子的查询集合（强归属信号）。"""
    qs = {str(_get(node, 'question', '') or '').strip()}
    for q in _get(node, 'search_queries', []) or []:
        qs.add(str(q).strip())
    for f in _get(node, 'query_facets', []) or []:
        if isinstance(f, dict):
            qs.add(str(f.get('query', '')).strip())
    qs.discard('')
    return qs


def _walk(nodes: List[Any]) -> List[Any]:
    """展平问题树（只取叶子：有子节点的中间节点不承载证据）。"""
    out = []
    for n in nodes:
        children = _get(n, 'children', []) or []
        if children:
            out.extend(_walk(children))
        else:
            out.append(n)
    return out


# ---------------------------------------------------------------------------
# 归属
# ---------------------------------------------------------------------------

def _annotate_results(results: List[Any]) -> Optional[List[dict]]:
    """用 provenance 给每条结果补 来源角色 / 证据根源（不改入参）。

    v6.158.0：之前 attribution 完全不知道 provenance——同一份内容被 11 个站转载
    就算 11 条「不同结果」。这里把两者接上：条次照旧数条，另给一列独立根源。
    失败（模块不可用 / 数据畸形）返回 None → 调用方把 root_count 留成 None。
    """
    try:
        from provenance import annotate
    except Exception:
        return None
    sources = []
    for r in results:
        sources.append({
            'url': str(_get(r, 'url', '') or ''),
            'title': str(_get(r, 'title', '') or ''),
            'content': str(_get(r, 'content', '') or ''),
            'body_text': str(_get(r, 'body_text', '') or ''),
            # v6.158.6：抓取时从页面骨架拿到的出处声明（容器把页头「来源：X」削掉了）
            'declared_origin': str(_get(r, 'declared_origin', '') or ''),
        })
    try:
        return annotate(sources)
    except Exception:
        return None


def attribute(plan: Any, results: List[Any],
              min_relevance: float = DEFAULT_MIN_RELEVANCE,
              include_secondary: bool = True,
              secondary_ratio: float = SECONDARY_RATIO) -> Attribution:
    """把结果按叶子归属，并算三档计数。

    v6.155.0：从「单归属」改成「主归属 + 次归属」。

    单归属错在哪：一篇《专精特新认定办法》同时写认定条件、奖补标准、申报流程、
    有效期、发文机关，是**一条证据答多个子问题**的常态。强制它只算一个叶子，
    另外四个叶子就判"缺证据"——假缺口，然后 drill 拿着这些假缺口去补，
    补回来的还是同一批文件（v6.149.1 实测：--drill 2 补掉 4 项、入账 26 条，
    相关结果还是原来那 10 条，空叶子照旧）。

    主归属仍是单值（query 强信号优先，否则锚词命中最多者，平手取叶子序第一个——
    与 v6.139 的 `len(hits) > len(matched)` 行为逐字一致）。
    次归属只在**有具体词面证据**时加，门槛见 `SECONDARY_RATIO`。
    """
    topic = str(_get(plan, 'topic', '') or '')
    leaves = _walk(list(_get(plan, 'issue_tree', []) or []))
    att = Attribution(total_results=len(results), min_relevance=min_relevance)
    shared_anchors = topic_anchors(topic)
    anchors_by_leaf = {}
    for leaf in leaves:
        lid = str(_get(leaf, 'id', '') or '')
        att.per_leaf[lid] = LeafCounts(
            leaf_id=lid, question=str(_get(leaf, 'question', '') or ''))
        anchors_by_leaf[lid] = leaf_anchors(leaf, topic)

    # v6.158.0：给结果补 provenance 身份，算「独立根源」这一列。
    # 只有真的有 URL 才判（没有 URL 的结果给不了根源身份，留 None 而不是编 0）。
    annotated = None
    deriv_roots: set = set()
    if any(str(_get(r, 'url', '') or '').strip() for r in results):
        annotated = _annotate_results(results)
    if annotated is not None:
        try:
            from provenance import DERIVATIVE_ROLES
        except Exception:
            annotated = None
    if annotated is not None:
        roles_by_root: Dict[str, set] = {}
        for a in annotated:
            root = str(a.get('evidence_root_id') or '')
            roles_by_root.setdefault(root, set()).add(
                str(a.get('source_role') or 'unknown'))
        deriv_roles = set(DERIVATIVE_ROLES)
        deriv_roots = {root for root, roles in roles_by_root.items()
                       if roles and roles <= deriv_roles}
        for c in att.per_leaf.values():
            c.root_count = 0
    leaf_roots: Dict[str, set] = {}
    relevant_roots: set = set()

    for idx, r in enumerate(results):
        text = _result_text(r)
        rq = str(_get(r, 'query', '') or '').strip()

        # ② 词面：每个叶子的区分性锚词**各自**命中多少（互不排斥）。
        # 这一步以前被合并进下面的 if，只留最大者；现在先全算出来，
        # 因为"命中几个叶子"本身就是证据强弱的一部分。
        hits_by_leaf: Dict[str, List[str]] = {}
        for lid, anchors in anchors_by_leaf.items():
            h = [a for a in anchors if a in text]
            if h:
                hits_by_leaf[lid] = h

        # ① 强信号：结果自带的 query 就是某叶子发出去的
        primary = ''
        if rq:
            for leaf in leaves:
                lid = str(_get(leaf, 'id', '') or '')
                if rq in _leaf_queries(leaf):
                    primary = lid
                    break
        if not primary:
            best = 0
            for lid, h in hits_by_leaf.items():   # 插入序 = 叶子序，平手取先出现的
                if len(h) > best:
                    best, primary = len(h), lid

        targets: Dict[str, List[str]] = {}
        if primary:
            own = hits_by_leaf.get(primary, [])
            targets[primary] = own
            if include_secondary:
                # 次归属必须有**具体词面证据**，且要够得上主归属的量级。
                # 不设门槛就是"命中即归属"：泛词叶子（一个短锚词）会蹭满每一条。
                need = max(1, int(len(own) * secondary_ratio + 0.999))
                for lid, h in hits_by_leaf.items():
                    if lid != primary and len(h) >= need:
                        targets[lid] = h

        if not targets:
            # v6.151.0 第三态：连叶子都对不上，但主题词命中 → 与主题有关，
            # 只是这个系统现在分不出属于哪个子问题。既不许硬塞进某个叶子
            # （那是编），也不许当成"无关"丢掉（那是撒谎）。
            if any(a in text for a in shared_anchors):
                att.topic_only += 1
            else:
                att.unattributed += 1
            continue

        if len(targets) >= 2:
            att.multi_attributed += 1
        rel, capped = _relevance_of(r)
        judged = not capped and rel is not None
        is_rel = judged and rel >= min_relevance
        root_here = ''
        if annotated is not None and str(_get(r, 'url', '') or '').strip():
            root_here = str(annotated[idx].get('evidence_root_id') or '')
        if is_rel:
            # 去重计数：这条结果只算**一个**不同的相关结果，
            # 哪怕它同时是三个叶子的证据（条次 ≠ 条数，v6.152 的坑）。
            att.unique_relevant += 1
            if root_here:
                relevant_roots.add(root_here)
                if root_here in deriv_roots:
                    # v6.158.5：同源复述（转载/解读/聚合）——抬高条次，不增加独立根源
                    att.derivative_relevant_count += 1
        for lid, matched in targets.items():
            counts = att.per_leaf[lid]
            counts.retrieved_count += 1
            for m in matched:
                if m not in counts.matched_anchors:
                    counts.matched_anchors.append(m)
            if not judged:
                # 判不出来 ≠ 不相关，也 ≠ 相关。单列，不让它去关闭缺口
                counts.unjudgeable_count += 1
            elif is_rel:
                counts.relevant_count += 1
                if root_here:
                    leaf_roots.setdefault(lid, set()).add(root_here)
                    if root_here in deriv_roots:
                        counts.derivative_relevant_count += 1
    if annotated is not None:
        att.unique_roots = len(relevant_roots - deriv_roots)
        for lid, roots in leaf_roots.items():
            att.per_leaf[lid].root_count = len(roots - deriv_roots)
    return att


def apply_counts(plan: Any, att: Attribution,
                 min_relevant: int = DEFAULT_MIN_RELEVANT) -> List[str]:
    """把计数写回计划节点，并返回**真实存在缺口**的叶子 id 列表。

    这里就是 B1 的修复点：`findings_count` 第一次被真正赋值。
    赋值口径选 `relevant_count` 而不是 `retrieved_count`，因为它的唯一读方
    （`reflect._identify_gaps`）拿它判"够不够"——用 retrieved 会让 20 条跑题结果
    关掉缺口，那只是把「恒 0」换成「恒够」。

    v6.149.1：缺口的判据是"**一条相关都没有**"（`min_relevant=1`），不是"少于三条"。
    条数闸门挪不走的东西（根源是否独立、字段是否齐）交给 evidence_grade 与字段层，
    它们才看得见内容。

    v6.158.5：另一类缺口——**相关条次全是派生根源的回声**（转载/解读/聚合）。
    同源复述只抬高 relevant_count、不增加独立根源，不能拿它关闭缺口；判据是
    `derivative_relevant_count >= relevant_count > 0`（条次全是回声）。只有
    拿得到根源身份（有 URL、provenance 可用）时才判；`root_count is None`
    （没 URL，判不了）照旧按 relevant_count 判——**判不了 ≠ 没有**。
    """
    gaps: List[str] = []
    for leaf in _walk(list(_get(plan, 'issue_tree', []) or [])):
        lid = str(_get(leaf, 'id', '') or '')
        c = att.per_leaf.get(lid)
        if c is None:
            continue
        try:
            leaf.retrieved_count = c.retrieved_count
            leaf.relevant_count = c.relevant_count
            leaf.unjudgeable_count = c.unjudgeable_count
            leaf.supported_claim_count = c.supported_claim_count
            # v6.158.0：独立根源数也写回计划节点（与 relevant_count 并排，
            # 条次是检索事实，这个才是「证据有几个独立来源」）。
            leaf.root_count = c.root_count
            # v6.158.5：回声条次也写回（reflect 判需求状态时要看它）
            leaf.derivative_relevant_count = c.derivative_relevant_count
            leaf.findings_count = c.relevant_count
        except AttributeError:      # dict 形状的计划：只读，不改
            continue
        if c.relevant_count < min_relevant:
            gaps.append(lid)
        elif c.derivative_relevant_count >= c.relevant_count > 0:
            gaps.append(lid)
    return gaps


# ---------------------------------------------------------------------------
# CLI（给排障用：一次归属到底把什么落到哪儿，肉眼可查）
# ---------------------------------------------------------------------------

def _load_json(path: str) -> Any:
    return json.loads(Path(path).read_text(encoding='utf-8'))


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description='结果归属与三档计数（检索过程事实，不做语义支持判断）')
    ap.add_argument('--plan', required=True, help='计划 JSON（含 issue_tree）')
    ap.add_argument('--results', required=True, help='结果 JSON 数组')
    ap.add_argument('--min-relevance', type=float, default=DEFAULT_MIN_RELEVANCE,
                    help=f'相关性达标线（默认 {DEFAULT_MIN_RELEVANCE:g}，与 research.py 同源）')
    ap.add_argument('--apply', action='store_true',
                    help='把计数写回计划节点并列出仍有缺口的叶子')
    ap.add_argument('--json', default='', help='把结果写到这个路径')
    args = ap.parse_args(argv)

    from plan import ResearchPlan  # 延迟导入：只读路径不该依赖计划器

    plan_data = _load_json(args.plan)
    plan = (ResearchPlan.from_dict(plan_data)
            if hasattr(ResearchPlan, 'from_dict') else plan_data)
    results = _load_json(args.results)
    att = attribute(plan, results, args.min_relevance)

    print(att.summary_line())
    for c in att.per_leaf.values():
        rc = '未知' if c.root_count is None else c.root_count
        print(f'  {c.leaf_id}  {c.question[:40]}  '
              f'捞到 {c.retrieved_count} / 相关 {c.relevant_count} / '
              f'独立根源 {rc} / '
              f'判不了 {c.unjudgeable_count} / 支撑未知')
    if args.apply:
        gaps = apply_counts(plan, att)
        print(f'仍有缺口的叶子：{gaps or "无"}')
    if args.json:
        Path(args.json).write_text(
            json.dumps(att.to_dict(), ensure_ascii=False, indent=2), encoding='utf-8')
        print(f'结果已写入 {args.json}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
