"""扇出任务构造与执行：一次调用跑完「叶子问题 × facet × 引擎」。

为什么单独成模块而不是塞进 research.py：这里全是**确定性纯函数**——任务表怎么
排、哪些 (查询词, 引擎) 组合不该派、截断丢了几条、覆盖率矩阵长什么样。这些
判据要能被离线测试逐条钉住（不需要网络、不需要引擎），而 research.py 里那段
代码拿不到这种待遇：它一跑就要建注册表。

**"按引擎语言分配"到底判什么**：仓库里已有成文教训（`--source-query` 的帮助文本
原话）——"相关性打分按字面词覆盖算，跨语言必然判成噪声"，所以英文学术库配
中文查询词、国内平台配英文查询词，两边都是白花额度。但引擎对象里**没有**
语言字段可以读，所以这里不假装读它，而是判**查询词本身的语言**：
查询词含 CJK → 不派给纯英文学术库；查询词是 ASCII → 不派给纯中文平台。
用户显式 `--sources` 点名的引擎不受此限（点名就是他的决定），但会留一条提示。
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

# 每个叶子的默认查询额度系数：一叶子 × 一个 facet 数，等于"每个 facet 至少能打一遍"。
DEFAULT_QUERIES_PER_LEAF = 4
# 硬上限倍数。定 5 的理由：再往上就不是"一次跑完扇出"，是"把额度一次烧光"。
HARD_CAP_FACTOR = 5
MAX_CONCURRENCY = 8

CJK_RE = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]')

# 纯英文学术库：喂中文查询词基本只命中噪声（字面覆盖打分，跨语言必然判低）
EN_ACADEMIC = frozenset({
    'arxiv', 'arxiv-fulltext', 'openalex', 'crossref', 'semantic-scholar',
    's2-citation-graph', 'pubmed', 'europepmc', 'paper-search', 'unpaywall',
})

# 纯中文平台：喂英文查询词同理
ZH_PLATFORM = frozenset({
    'baidu-serp', 'baidu-html', 'baidu-xueshu', 'sogou-zhihu', 'sogou-weixin',
})


def query_language(query: str) -> str:
    """只判 zh / en 两类。混排（中英夹）算 zh——中文站能吃，英文库吃不动。"""
    return 'zh' if CJK_RE.search(query or '') else 'en'


def language_fit(engine: str, query: str) -> Tuple[bool, str]:
    """这个 (引擎, 查询词) 组合该不该派。返回 (能不能, 为什么)。"""
    lang = query_language(query)
    name = (engine or '').strip().lower()
    if lang == 'zh' and name in EN_ACADEMIC:
        return False, f'{engine} 是纯英文学术库，中文查询词按字面覆盖打分必然判成噪声'
    if lang == 'en' and name in ZH_PLATFORM:
        return False, f'{engine} 是纯中文平台，英文查询词同理'
    return True, ''


@dataclass
class Task:
    leaf_id: str
    leaf_question: str
    facet: str
    query: str
    engine: str
    cures: str = ''
    # v6.141 稀疏调度：这条任务在做什么（keyword/data/counter/exact_document/
    # freshness_check/evaluation），以及为什么排进表（保底／补缺口）。
    # 报告里能逐条解释"为什么打这一发"，才谈得上"确定性调度"。
    kind: str = 'keyword'
    why: str = ''

    def to_dict(self) -> Dict[str, Any]:
        return {'leaf_id': self.leaf_id, 'leaf_question': self.leaf_question,
                'facet': self.facet, 'query': self.query,
                'engine': self.engine, 'cures': self.cures,
                'kind': self.kind, 'why': self.why}


@dataclass
class TaskPlan:
    """任务表 + 构造过程中的账。丢了多少、为什么丢，都要能说清。"""

    tasks: List[Task] = field(default_factory=list)
    leaves: List[str] = field(default_factory=list)          # 叶子 id（L1…），与 Task.leaf_id 同源
    leaf_questions: Dict[str, str] = field(default_factory=dict)
    facets_per_leaf: Dict[str, int] = field(default_factory=dict)
    skipped_language: List[Dict[str, str]] = field(default_factory=list)
    cross_language_by_source: List[Dict[str, str]] = field(default_factory=list)
    truncated: int = 0
    budget: int = 0
    hard_cap: int = 0
    limit: int = 0        # 本次实际生效的额度
    available: int = 0    # 这张计划本来能跑多少条
    mode: str = 'cartesian'                  # cartesian（全笛卡尔积+轮转截断）/ sparse（规则调度）
    exhausted: List[Dict[str, str]] = field(default_factory=list)   # 试满上限仍无进展的 (叶子, facet)
    guarantee: List[Dict[str, str]] = field(default_factory=list)   # 保底分配记录

    def to_dict(self) -> Dict[str, Any]:
        return {'tasks': len(self.tasks), 'leaves': self.leaves,
                'facets_per_leaf': self.facets_per_leaf,
                'skipped_language': self.skipped_language[:20],
                'skipped_language_total': len(self.skipped_language),
                'cross_language_by_source': self.cross_language_by_source[:20],
                'truncated': self.truncated, 'budget': self.budget,
                'hard_cap': self.hard_cap, 'limit': self.limit,
                'available': self.available, 'mode': self.mode,
                'exhausted': self.exhausted[:20],
                'guarantee': self.guarantee[:20]}


def _leaf_facets(plan_obj: Any) -> List[Tuple[str, List[Dict[str, str]]]]:
    """从 ResearchPlan 取 (叶子问题, facets)。顺序即计划顺序——确定性排序的根。"""
    out: List[Tuple[str, List[Dict[str, str]]]] = []
    for q in getattr(plan_obj, 'get_all_questions', lambda: [])():
        facets = getattr(q, 'query_facets', None) or []
        if facets:
            out.append((q.question, [dict(f) for f in facets]))
    return out


def build_tasks(plan_obj: Any, engines: Sequence[str], max_queries: int = 0,
                explicit_engines: Optional[Iterable[str]] = None) -> TaskPlan:
    """按「叶子 × facet × 引擎」造任务表。

    排序固定为 计划顺序 → facet 顺序 → 传入的引擎顺序：三个来源都是有序输入，
    所以同样的计划与同样的引擎链永远得到同样的任务序列。这既是可复算的前提，
    也是并发执行后仍能按任务序号拼回结果的前提。
    """
    explicit = {e.strip() for e in (explicit_engines or []) if e and e.strip()}
    engines = [e for e in engines if e]
    leaves = _leaf_facets(plan_obj)
    out = TaskPlan(leaves=[f'L{i + 1}' for i in range(len(leaves))])
    raw: List[Task] = []
    for leaf_i, (question, facets) in enumerate(leaves):
        leaf_id = f'L{leaf_i + 1}'
        out.facets_per_leaf[leaf_id] = len(facets)
        out.leaf_questions[leaf_id] = question
        for f in facets:
            q = str(f.get('query') or '')
            if not q.strip():
                continue
            for eng in engines:
                ok, why = language_fit(eng, q)
                if ok:
                    raw.append(Task(leaf_id=leaf_id, leaf_question=question,
                                    facet=str(f.get('facet') or ''), query=q,
                                    engine=eng, cures=str(f.get('cures') or '')))
                    continue
                if eng in explicit:
                    # 点名了还派，但记一笔：用户的选择优先，代价他该知道
                    out.cross_language_by_source.append(
                        {'engine': eng, 'query': q, 'why': why})
                    raw.append(Task(leaf_id=leaf_id, leaf_question=question,
                                    facet=str(f.get('facet') or ''), query=q,
                                    engine=eng, cures=str(f.get('cures') or '')))
                else:
                    out.skipped_language.append({'engine': eng, 'query': q, 'why': why})

    # 额度：默认 叶子数 × 每叶子 4 条（一个 facet 至少能打一遍），硬上限 5 倍。
    # 用"叶子数 × 系数"而不是"实际 facet 总数"：后者会随计划里 facet 生成得多寡
    # 而变，同样的主题两次运行拿到的额度不同，就不是确定性调度了。
    n_leaves = max(1, len(leaves))
    base = n_leaves * DEFAULT_QUERIES_PER_LEAF
    out.budget = int(base)
    out.hard_cap = int(base * HARD_CAP_FACTOR)
    out.available = len(raw)
    limit = int(max_queries or 0)
    if limit < 0:
        limit = 0
    if limit:
        limit = min(limit, out.hard_cap)
    else:
        limit = out.budget
    out.limit = limit
    if len(raw) > limit:
        out.truncated = len(raw) - limit
        raw = _interleave(raw, limit)
    out.tasks = raw
    return out


def _interleave(tasks: Sequence[Task], limit: int) -> List[Task]:
    """按叶子轮流取，直到取满 limit。

    为什么不能直接切前 limit 条（第一版就是这么写的，真跑当场露馅）：任务表是
    叶子顺序优先的，额度 4 时四条全落在第一个叶子上，L2/L3 一条没打——
    覆盖率矩阵于是显示"L2/L3 零命中"，读起来像"这两个子问题没有资料"，
    实际是**根本没查**。额度不够时宁可每个叶子少打一遍，也不能有叶子一条没打。
    """
    by_leaf: Dict[str, List[Task]] = {}
    order: List[str] = []
    for t in tasks:
        if t.leaf_id not in by_leaf:
            by_leaf[t.leaf_id] = []
            order.append(t.leaf_id)
        by_leaf[t.leaf_id].append(t)
    picked: List[Task] = []
    round_i = 0
    while len(picked) < limit:
        progressed = False
        for leaf in order:
            if round_i < len(by_leaf[leaf]):
                picked.append(by_leaf[leaf][round_i])
                progressed = True
                if len(picked) >= limit:
                    break
        if not progressed:
            break
        round_i += 1
    return picked


@dataclass
class Record:
    task: Task
    hits: int = 0
    state: str = 'pending'   # done / empty / unavailable
    error: str = ''

    def to_dict(self) -> Dict[str, Any]:
        d = self.task.to_dict()
        d.update({'hits': self.hits, 'state': self.state, 'error': self.error})
        return d


def run_tasks(tasks: Sequence[Task], search_fn: Callable[[Task], Any],
              concurrency: int = 1,
              on_record: Optional[Callable[[Record], Optional[str]]] = None
              ) -> List[Record]:
    """执行任务表。返回顺序**恒等于任务表顺序**，与并发无关。

    search_fn 的契约沿用引擎层：返回列表＝取到（空列表＝查了没有）、返回 None＝
    没取到数据、抛异常＝失败。三种情况分开记，不许混成"没有资料"。

    on_record 返回非空字符串＝该收尾了（预算/时间/连续失败由调用方判），
    剩余任务标成 skipped 如实留在表里——静默不跑会让覆盖率看起来是 0 命中。
    """
    n = max(1, min(int(concurrency or 1), MAX_CONCURRENCY))
    records: List[Optional[Record]] = [None] * len(tasks)
    stop_flag: List[str] = []

    def _one(i: int) -> None:
        if stop_flag:
            records[i] = Record(task=tasks[i], state='skipped', error='stop:' + stop_flag[0])
            return
        t = tasks[i]
        try:
            got = search_fn(t)
        except Exception as e:                       # noqa: BLE001 —— 引擎异常一律记账
            rec = Record(task=t, state='unavailable', error=str(e)[:200])
        else:
            if got is None:
                rec = Record(task=t, hits=0, state='unavailable')
            else:
                rec = Record(task=t, hits=len(got),
                             state='done' if got else 'empty')
        records[i] = rec
        if on_record is not None:
            reason = on_record(rec)
            if reason and not stop_flag:
                stop_flag.append(reason)

    if n == 1 or len(tasks) <= 1:
        for i in range(len(tasks)):
            _one(i)
    else:
        with ThreadPoolExecutor(max_workers=n) as pool:
            list(pool.map(_one, range(len(tasks))))
    return [r or Record(task=t, state='skipped', error='stop:unknown')
            for r, t in zip(records, tasks)]


def coverage_matrix(records: Sequence[Record],
                    leaves: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """叶子 × facet 的命中数矩阵。

    **分母只算真跑过的任务**：把 unavailable 算进分母，会把"引擎没取到数据"
    算成"这个 facet 没有资料"，两者下一步动作完全不同（换引擎 vs 换查询词）。

    `leaves` 传进来时，一条任务都没打的叶子会留一个空 dict——摘要里显式写
    "未执行"。省掉它就会让读者把"没查"读成"查了没有"，这是本项目反复消灭的
    那类误读（v6.139 恒 0 换恒够、v6.140 转载算多源、本版队列空报成预算用尽）。
    """
    cells: Dict[str, Dict[str, Dict[str, int]]] = {}
    for leaf in (leaves or []):
        cells.setdefault(leaf, {})
    for r in records:
        leaf = cells.setdefault(r.task.leaf_id, {})
        cell = leaf.setdefault(r.task.facet, {'done': 0, 'empty': 0,
                                              'unavailable': 0, 'hits': 0})
        cell[r.state if r.state in ('done', 'empty', 'unavailable') else 'unavailable'] += 1
        cell['hits'] += int(r.hits)
    return cells


def summarize_matrix(cells: Dict[str, Dict[str, Dict[str, int]]],
                     questions: Optional[Dict[str, str]] = None) -> List[str]:
    """一行一叶子，给 stderr 摘要用。空格子与未执行的叶子都要显式写出来。"""
    questions = questions or {}
    lines = []
    for leaf in sorted(cells, key=lambda x: (len(x), x)):
        facets = cells[leaf]
        head = leaf
        q = questions.get(leaf)
        if q:
            head = f'{leaf}（{q[:18]}{"…" if len(q) > 18 else ""}）'
        if not facets:
            lines.append(f'  {head} 未执行（额度不足，一条都没打——不是"没有资料"）')
            continue
        parts = [f'{facet}={c["hits"]}命中'
                 + ('' if c['unavailable'] == 0 else f'/{c["unavailable"]}无数据')
                 for facet, c in facets.items()]
        total = sum(c['hits'] for c in facets.values())
        lines.append(f'  {head} 合计 {total}：' + '｜'.join(parts))
    return lines


def _norm_url(url: str) -> str:
    """URL 归一：协议、www、尾斜杠、query、fragment 都不该让同一条内容算两条。"""
    u = (url or '').strip().lower()
    u = re.sub(r'^https?://', '', u)
    u = re.sub(r'^www\.', '', u)
    u = u.split('#', 1)[0].split('?', 1)[0]
    return u.rstrip('/')


def _norm_title(title: str) -> str:
    t = (title or '').strip().lower()
    # 只去标点与空白，不去字：中文标题"稀疏 注意力 综述"与"稀疏注意力综述"是同一篇，
    # 而"GPT-4 评测"与"GPT-5 评测"必须分开——去字就会把后者并成一条。
    t = re.sub(r'[·•\.\,\;\:\!\?\-\|\_\(\)\[\]\{\}<>»«"\'“”‘’《》〈〉、，。；：！？…—～~`@#$%^&*+=/\\]', '', t)
    return re.sub(r'\s+', '', t)


def dedupe(items: Sequence[Any],
           get_url: Callable[[Any], str] = lambda r: getattr(r, 'url', '') or '',
           get_title: Callable[[Any], str] = lambda r: getattr(r, 'title', '') or ''
           ) -> Tuple[List[Any], List[Any]]:
    """URL 归一 + 标题归一两道指纹去重，先到先留。

    为什么两道都要：同一篇内容在聚合页与原站是两个 URL；而纯标题去重会把
    "同一站点不同期的同名栏目"压成一条。两道都是"命中任一即算重复"，
    宁可少留一条重复，也不让扇出把同一条证据数成多条（v6.140 的同一个病）。
    """
    seen_url, seen_title = set(), set()
    kept, dropped = [], []
    for it in items:
        u, t = _norm_url(get_url(it)), _norm_title(get_title(it))
        if u and u in seen_url:
            dropped.append(it)
            continue
        if t and t in seen_title:
            dropped.append(it)
            continue
        if u:
            seen_url.add(u)
        if t:
            seen_title.add(t)
        kept.append(it)
    return kept, dropped


def merge_leaf_ids(kept: Sequence[Any], dropped: Sequence[Any],
                   get_url: Callable[[Any], str] = lambda r: getattr(r, 'url', '') or '',
                   get_title: Callable[[Any], str] = lambda r: getattr(r, 'title', '') or ''
                   ) -> int:
    """去重丢掉的是"同一份证据的重复副本"，**不是**那份证据的叶子归属。

    为什么必须补这一步：真跑里 `bing-html` 对三个叶子的不同 facet 返回了同一批
    URL，去重后每条只剩第一个叶子的 `leaf_id`，另外两个叶子在结果侧一条证据都
    没有。到了 v6.142 的缺口判据（"该叶子在账本里有没有 claim"）就变成
    **A 未探索 2 项**——那叶子明明搜过、结果也回来了，只是被判成重复副本。
    缺口清单错一次，后面一整轮定向查询就全打在假缺口上。

    所以在丢弃副本时把它的 `leaf_id` 合并进保留项的 `leaf_ids`（自身那个排第一）。
    返回合并了几个叶子归属。**只合并归属，不合并条数**：去重的目的（同一条证据
    不数成多条）一点都不放松。
    """
    index: Dict[Tuple[str, str], Any] = {}
    for it in kept:
        u, t = _norm_url(get_url(it)), _norm_title(get_title(it))
        if u:
            index.setdefault(('u', u), it)
        if t:
            index.setdefault(('t', t), it)
    merged = 0
    for it in dropped:
        leaf = str(getattr(it, 'leaf_id', '') or '')
        if not leaf:
            continue
        u, t = _norm_url(get_url(it)), _norm_title(get_title(it))
        target = index.get(('u', u)) if u else None
        if target is None and t:
            target = index.get(('t', t))
        if target is None:
            continue
        ids = getattr(target, 'leaf_ids', None)
        if not isinstance(ids, list):
            own = str(getattr(target, 'leaf_id', '') or '')
            ids = [own] if own else []
            try:
                target.leaf_ids = ids
            except Exception:
                continue
        if leaf not in ids:
            ids.append(leaf)
            merged += 1
    return merged


# ============================================================
# 稀疏任务调度（v6.141 `--sparse-tasks`）
# ============================================================
#
# 笛卡尔积版（build_tasks）会先把「叶子 × facet × 引擎」铺满再按额度轮转截断。
# 它的问题不是慢，是**没有优先级**：额度够时把 fact 面重复打了五遍，counter 面
# 一次没打；额度不够时每个叶子各剩半口气。稀疏调度改成按规则分配，规则只有四条
# （对应方案书 §2 收紧①，砍掉了 P(t) 那种无法校准的评分公式）：

# 1) 首轮保底：每个叶子至少一条（critical/important 优先），不许有叶子一条没打；
# 2) 剩余额度按缺口优先级降序：critical > important > optional（同档按计划顺序）；
# 3) 补缺口时的 facet 次序：反例与一手源先于"再确认一遍基础面"；
# 4) 同一叶子同一 facet 最多换 max_attempts_per_facet 个引擎，之后标 exhausted
#    ——"换第三个引擎还是 0 条"这件事本身就该被记下来，而不是无限重试。

FACET_KIND = {
    'fact': 'keyword',
    'data': 'data',
    'counter': 'counter',
    'evaluation': 'evaluation',
    'fresh': 'freshness_check',
    'primary': 'exact_document',
}
# 保底选哪一面：先基础面（不知道"是什么"就无从下手），再量化，再反例。
GUARANTEE_FACET_ORDER = ('fact', 'data', 'counter', 'primary', 'fresh', 'evaluation')
# 补齐时先打能**改变结论**的面：反例、一手原文、量化，最后才是重复基础面。
FILL_FACET_ORDER = ('counter', 'primary', 'data', 'fresh', 'evaluation', 'fact')
PRIORITY_RANK = {'critical': 0, 'important': 1, 'optional': 2}
MAX_ATTEMPTS_PER_FACET = 3
# 证据需求里的 `required_source_role`（primary/official/academic）本版**不做引擎偏好**：
# 引擎侧没有角色标签，硬编一张"哪个引擎算一手源"的映射表就是编数据。要做得先在
# 引擎元数据里加 role 字段（那是另一版的事），这里只如实不假装。


def _leaf_items(plan_obj: Any) -> List[Dict[str, Any]]:
    """叶子 + facet + 证据需求优先级/角色。顺序即计划顺序（确定性排序的根）。"""
    items: List[Dict[str, Any]] = []
    for q in getattr(plan_obj, 'get_all_questions', lambda: [])():
        facets = [dict(f) for f in (getattr(q, 'query_facets', None) or [])]
        if not facets:
            continue
        reqs = list(getattr(q, 'evidence_requirements', None) or [])
        best = None
        for r in reqs:
            pr = getattr(r, 'priority', 'important')
            if best is None or PRIORITY_RANK.get(pr, 1) < PRIORITY_RANK.get(best, 1):
                best = pr
                role = getattr(r, 'required_source_role', 'any')
        items.append({
            'question': getattr(q, 'question', '') or '',
            'facets': facets,
            'priority': best or 'important',
            'role': (getattr(reqs[0], 'required_source_role', 'any') if reqs else 'any'),
        })
    return items


def _facet_query(item: Dict[str, Any], facet_name: str) -> str:
    for f in item['facets']:
        if str(f.get('facet') or '') == facet_name:
            return str(f.get('query') or '')
    return ''


def _facet_names(item: Dict[str, Any]) -> List[str]:
    return [str(f.get('facet') or '') for f in item['facets'] if (f.get('query') or '').strip()]


def _engine_order(engines: Sequence[str], role: str) -> List[str]:
    """引擎顺序＝调用方给的顺序。`role` 目前只被记录，不参与排序（见上方注释）。"""
    return list(engines)


def schedule_tasks(plan_obj: Any, engines: Sequence[str], max_queries: int = 0,
                   explicit_engines: Optional[Iterable[str]] = None,
                   max_attempts_per_facet: int = MAX_ATTEMPTS_PER_FACET) -> TaskPlan:
    """规则驱动的稀疏任务表：保底 → 按缺口优先级补 → 同 facet 尝试上限。

    返回的 `tasks` 顺序就是执行顺序（先保底、再补齐），额度已在调度里花完，
    所以 `truncated` 恒为 0——没进表的组合是**规则判掉的**，不是被一刀切掉的，
    两者的差别必须写进报告：前者能说清为什么，"少了 12 条"说不清。
    """
    explicit = {e.strip() for e in (explicit_engines or []) if e and e.strip()}
    engines = [e for e in engines if e]
    items = _leaf_items(plan_obj)
    out = TaskPlan(leaves=[f'L{i + 1}' for i in range(len(items))])
    if not items or not engines:
        out.budget = max(1, len(items)) * DEFAULT_QUERIES_PER_LEAF
        out.hard_cap = out.budget * HARD_CAP_FACTOR
        out.limit = 0
        return out

    for i, item in enumerate(items):
        out.facets_per_leaf[f'L{i + 1}'] = len(item['facets'])
        out.leaf_questions[f'L{i + 1}'] = item['question']

    base = max(1, len(items)) * DEFAULT_QUERIES_PER_LEAF
    out.budget = int(base)
    out.hard_cap = int(base * HARD_CAP_FACTOR)
    out.available = sum(len(_facet_names(it)) for it in items) * len(engines)
    limit = int(max_queries or 0)
    limit = min(limit, out.hard_cap) if limit > 0 else out.budget
    limit = max(0, limit)
    out.limit = limit

    # 叶子优先级顺序：优先级降序，同档按计划顺序（写死，两人读同一份计划得同一张表）
    order = sorted(range(len(items)),
                   key=lambda i: (PRIORITY_RANK.get(items[i]['priority'], 1), i))

    picked: set = set()
    attempts: Dict[Tuple[int, str], int] = {}
    exhausted: List[Dict[str, str]] = []
    guarantee: List[Dict[str, str]] = []
    tasks: List[Task] = []

    def _try_place(leaf_i: int, facet_name: str, why: str) -> bool:
        q = _facet_query(items[leaf_i], facet_name)
        if not q.strip():
            return False
        for eng in _engine_order(engines, items[leaf_i]['role']):
            key = (leaf_i, facet_name, eng)
            if key in picked:
                continue
            ok, reason = language_fit(eng, q)
            if not ok and eng not in explicit:
                out.skipped_language.append({'engine': eng, 'query': q, 'why': reason})
                continue
            if not ok and eng in explicit:
                out.cross_language_by_source.append({'engine': eng, 'query': q, 'why': reason})
            picked.add(key)
            attempts[(leaf_i, facet_name)] = attempts.get((leaf_i, facet_name), 0) + 1
            tasks.append(Task(leaf_id=f'L{leaf_i + 1}', leaf_question=items[leaf_i]['question'],
                              facet=facet_name, query=q, engine=eng,
                              cures=str(next((f.get('cures') or '' for f in items[leaf_i]['facets']
                                              if str(f.get('facet') or '') == facet_name), '')),
                              kind=FACET_KIND.get(facet_name, 'keyword'), why=why))
            return True
        return False

    # ① 保底：每个叶子一条，按优先级顺序
    for leaf_i in order:
        if len(tasks) >= limit:
            break
        names = [n for n in GUARANTEE_FACET_ORDER if n in _facet_names(items[leaf_i])]
        names += [n for n in _facet_names(items[leaf_i]) if n not in names]
        placed = False
        for facet_name in names:
            if _try_place(leaf_i, facet_name, f'保底（{items[leaf_i]["priority"]}）'):
                guarantee.append({'leaf_id': f'L{leaf_i + 1}', 'facet': facet_name,
                                  'priority': items[leaf_i]['priority']})
                placed = True
                break
        if not placed:
            exhausted.append({'leaf_id': f'L{leaf_i + 1}', 'facet': '*',
                              'reason': '这个叶子的所有 facet 都不满足语言匹配'})

    # ② 补齐：按优先级顺序轮流，每个叶子每轮最多加一条
    while len(tasks) < limit:
        progressed = False
        for leaf_i in order:
            if len(tasks) >= limit:
                break
            names = [n for n in FILL_FACET_ORDER if n in _facet_names(items[leaf_i])]
            names += [n for n in _facet_names(items[leaf_i]) if n not in names]
            placed = False
            for facet_name in names:
                if attempts.get((leaf_i, facet_name), 0) >= max_attempts_per_facet:
                    continue
                if _try_place(leaf_i, facet_name, '补缺口'):
                    placed = progressed = True
                    break
            if not placed:
                for facet_name in names:
                    if attempts.get((leaf_i, facet_name), 0) >= max_attempts_per_facet:
                        tag = {'leaf_id': f'L{leaf_i + 1}', 'facet': facet_name,
                               'reason': f'同 facet 已换 {max_attempts_per_facet} 个引擎仍无进展'}
                        if tag not in exhausted:
                            exhausted.append(tag)
        if not progressed:
            break

    out.tasks = tasks
    out.truncated = 0
    out.exhausted = exhausted
    out.guarantee = guarantee
    out.mode = 'sparse'
    return out


def facet_insensitivity(urls_by_leaf_engine: Dict[Tuple[str, str], Dict[str, Sequence[str]]],
                        min_facets: int = 2) -> List[Dict[str, Any]]:
    """哪个 (引擎, 叶子) 上**不同 facet 返回了完全同一批 URL**——那说明这个引擎对 facet 不敏感。

    为什么要专门检测：一次真跑里 bing-html 对 `稀疏注意力机制 原理 机制` 与
    `稀疏注意力机制 失败 缺陷 批评 反例` 返回的 10 条 URL **完全相同**（实测交集
    10/10）。此时"覆盖率矩阵每个 facet 都有命中"是真的，但**多打的那几发查询
    一条新信息也没换来**——额度白花，而矩阵看起来反而更漂亮。两种误读都成立：
    以为"多面覆盖做到了"、或者以为"去重丢了东西"。

    所以这里只做**报告**，不自动改派（改派属于 v6.142 的缺口回填）：
    先让"这个引擎上换 facet 等于重打同一发"这件事有据可查。

    `urls_by_leaf_engine`: {(leaf_id, engine): {facet: [url, ...]}}
    """
    out: List[Dict[str, Any]] = []
    for (leaf_id, engine), per_facet in sorted(urls_by_leaf_engine.items()):
        usable = {f: sorted({_norm_url(u) for u in (us or []) if _norm_url(u)})
                  for f, us in per_facet.items()}
        usable = {f: us for f, us in usable.items() if us}
        if len(usable) < min_facets:
            continue
        groups: Dict[Tuple[str, ...], List[str]] = {}
        for facet, urls in usable.items():
            groups.setdefault(tuple(urls), []).append(facet)
        for key, facets in groups.items():
            if len(facets) < min_facets:
                continue
            out.append({
                'leaf_id': leaf_id,
                'engine': engine,
                'facets': facets,
                'unique_urls': len(key),
                'why': (f'{engine} 对 {"/".join(facets)} 返回了完全相同的 {len(key)} 条结果'
                        f'——这个引擎对 facet 不敏感，换 facet 等于重打同一发查询'),
            })
    return out


# v6.142：drill 要跟扇出用**同一套**叶子口径（question/facets/priority/role），
# 否则缺口清单里的 L1 与任务表里的 L1 可能指两个不同的东西。
leaf_items = _leaf_items

