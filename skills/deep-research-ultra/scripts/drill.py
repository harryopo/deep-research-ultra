"""v6.142：缺口回填（drill）——按账本真值找缺口，再定向补查询。

为什么要有这一版
----------------
v6.141 之前，"缺口"这件事在两个地方各说各话：`reflect` 用 `coverage_score`
判要不要 drill-down，`attribution` 用相关证据条数判哪个叶子不够。前者不指名
到具体 claim，后者不看证据质量。于是"要不要再搜一轮"永远是一个**感觉**，
而不是一份**清单**：谁缺、缺什么类型、补哪一发查询能补上，全靠 Lead 临场想。

本模块把这件事做成机械的：
- 三类缺口，判据全部取**账本真值**（claims + 每条 claim 的独立注册域），
  不取 `findings_count`（它在 v6.139 之前恒为 0，那个坑刚填过）；
  - **A 未探索**：这个叶子在账本里一条 claim 都没落到（检索打了，但没有一条
    能点回原文的命中入账——可能是被相关性过滤掉了，也可能是命中不可溯源）
  - **B 证据不足**：claim 只挂了一个注册域（`n_indep < 2`），单源不足以下结论
  - **C 矛盾未决**：claim 状态是 conflict，对立面已经出现但没人裁决
- 每类每项最多 2 条定向查询，facet 强制：A→primary（要一手文档），
  B→counter（单源最怕的就是"另一面没人找过"），C→primary（判冲突要回原文）。
- 停止条件四项，按优先级固定：缺口皆空 → 轮次到顶 → 边际新增 claim 归零 →
  没有新查询可打（去重表拦住）。

**为什么 facet 后缀是写死的词而不是复用 plan 的生成器**：B/C 的查询主体是
claim 文本，不是叶子问题，plan 的生成器按叶子问题设计、对任意 claim 文本没有
定义；硬套会把"该 claim 的反例"生成成"该叶子问题的 data 面"。写死后缀是
下策，但它是**确定的、可测的、能解释的**——报告里能说清"这一发为什么长这样"。

**这一版不做什么**（写在代码里防止后来人加戏）：
- 不自动改派 facet 不敏感的引擎（`fanout.facet_insensitivity` 只报告）：
  引擎层面的"换 facet 等于重打同一发"要靠换引擎解决，不靠改查询词。
- 不自动裁决 conflict（谁对谁错需要读原文，那是 Lead 的活）。
- 不因为 drill 有结果就把 claim 升 verified（验证只能由 verify-primary 通道给）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

SCHEMA_VERSION = 1

# 缺口类型：名字里带字母是为了报告能一行指代，A/B/C 与方案书 §W3 同源
GAP_UNEXPLORED = 'A_unexplored'
GAP_THIN = 'B_thin'
GAP_CONFLICT = 'C_conflict'
GAP_KINDS = (GAP_UNEXPLORED, GAP_THIN, GAP_CONFLICT)
GAP_LABELS = {
    GAP_UNEXPLORED: 'A 未探索（账本里这个叶子一条 claim 都没有）',
    GAP_THIN: 'B 证据不足（claim 只有 1 个独立注册域）',
    GAP_CONFLICT: 'C 矛盾未决（claim 状态 conflict）',
}

DEFAULT_PER_CLASS = 2   # 每类缺口每轮最多几条定向查询（不是每项——见 plan_round）

# 每类缺口强制打的 facet：理由见模块头
FACET_FOR_GAP = {
    GAP_UNEXPLORED: 'primary',
    GAP_THIN: 'counter',
    GAP_CONFLICT: 'primary',
}

# 定向查询的后缀词（写死，见模块头"为什么 facet 后缀是写死的词"）
FACET_SUFFIX = {
    'counter': '反例 批评 局限',
    'primary': '官方 原始 文档',
    'data': '数据 统计',
    'fact': '原理 机制',
    'fresh': '最新 进展',
    'evaluation': '评测 对比',
}

MIN_NEW_CLAIMS = 1        # 边际新增 claim 阈值：低于它就算"补不动了"
CLAIM_QUERY_CHARS = 30    # claim 文本截进查询词的长度（再长就被引擎当长句截断）

STOP_REASONS = (
    'gaps_closed',        # 三类缺口皆空——补到没有了
    'rounds_exhausted',   # 轮次到顶，缺口还开着（如实记，不许说成"调研完成"）
    'marginal_zero',      # 又打了一轮，账本没多出 claim（查了，但补不进去）
    'no_new_queries',     # 该打的都打过了（去重表拦住），没有新查询
    'environment_unavailable',  # 这一轮一条都没查成（引擎拿不到数据），不是"没资料"
    'no_ledger',          # 没启用账本——没有缺口判据，不许假装补过
    'budget_stop',        # 运行状态判停（额度/中断）
)

STOP_LABELS = {
    'gaps_closed': '缺口已补到没有',
    'rounds_exhausted': '轮次用完，缺口仍开着',
    'marginal_zero': '边际新增归零（查了，但补不进去）',
    'no_new_queries': '没有可打的新查询（都打过了）',
    'environment_unavailable': '这一轮没查成（引擎没取到数据），不是「没资料」',
    'no_ledger': '未启用证据账本，缺缺口判据',
    'budget_stop': '运行状态判停（额度/中断）',
}


@dataclass
class Gap:
    """一条缺口：哪类、落在谁身上、该打一发什么查询。"""

    kind: str
    subject: str                  # 叶子 id（A）或 claim id（B/C）
    why: str                      # 人话解释：这条缺口是怎么判出来的
    text: str = ''                # 查询主体：A 是叶子问题，B/C 是 claim 原文
    query: str = ''               # 定向查询词（detect 阶段为空，plan 阶段填）
    leaf_id: str = ''             # A 类是叶子里自己的 id；B/C 为空
    claim_id: str = ''
    facet: str = ''
    domains: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {'kind': self.kind, 'label': GAP_LABELS.get(self.kind, self.kind),
                'subject': self.subject, 'why': self.why, 'query': self.query,
                'leaf_id': self.leaf_id, 'claim_id': self.claim_id,
                'facet': self.facet, 'domains': list(self.domains)}


def _norm_url(url: str) -> str:
    """与 fanout 同口径的 URL 归一（scheme/host 小写、去尾斜杠、去常见跟踪参数）。"""
    u = str(url or '').strip()
    if not u:
        return ''
    u = u.split('#', 1)[0]
    if '?' in u:
        base, qs = u.split('?', 1)
        keep = [p for p in qs.split('&')
                if p and not p.lower().startswith(('utm_', 'spm=', 'from=', 'ref='))]
        u = base + ('?' + '&'.join(keep) if keep else '')
    if '://' in u:
        scheme, rest = u.split('://', 1)
        host, _, path = rest.partition('/')
        u = scheme.lower() + '://' + host.lower() + ('/' + path if path else '')
    return u.rstrip('/')


def _get(obj: Any, name: str, default: str = '') -> str:
    if isinstance(obj, dict):
        v = obj.get(name, default)
    else:
        v = getattr(obj, name, default)
    return '' if v is None else str(v)


def url_leaf_map(results: Iterable[Any]) -> Dict[str, List[str]]:
    """归一 URL → 叶子 id 列表。同一 URL 被多个叶子命中时**全留下**（顺序即任务
    表顺序，确定）。

    为什么是列表而不是单个 id：真跑里一个引擎对三个叶子的不同 facet 返回同一批
    URL，去重后每条只剩一个叶子。若这里只记一个叶子，另外两个叶子就会被判成
    "A 未探索"——而它们其实搜过。归属要合（`fanout.merge_leaf_ids`），条数不能合。
    """
    out: Dict[str, List[str]] = {}
    for r in results or []:
        key = _norm_url(_get(r, 'url'))
        if not key:
            continue
        leaves = out.setdefault(key, [])
        for leaf in ([_get(r, 'leaf_id')] + list(getattr(r, 'leaf_ids', None) or [])):
            leaf = str(leaf or '')
            if leaf and leaf not in leaves:
                leaves.append(leaf)
    return out


def _claim_leaves(claim: Dict[str, Any], url_leaves: Dict[str, List[str]]) -> List[str]:
    leaves: List[str] = []
    for u in (claim.get('urls') or []):
        for leaf in (url_leaves.get(_norm_url(u)) or []):
            if leaf not in leaves:
                leaves.append(leaf)
    return leaves


def detect_gaps(leaves: Sequence[Dict[str, str]],
                claims: Sequence[Dict[str, Any]],
                results: Iterable[Any] = (),
                include_auto: bool = False) -> List[Gap]:
    """按账本真值判三类缺口。

    `leaves`: [{'leaf_id': 'L1', 'question': '...'}]（顺序即计划顺序）
    `claims`: [{'id','text','status','domains':[...],'urls':[...],'auto':bool}]
        - `domains` 是该 claim 的**独立注册域**（同域不同入口算一个，口径取
          `ledger._registered_domain`，不许在这里另立一套）
        - `urls` 用于判断该 claim 落在哪个叶子（跟结果上的 leaf_id 对齐）
        - `auto` 表示这是 `--auto-claim` 把搜索结果标题自动写成的一条 claim
    `results`: 本次检索结果（带 url/leaf_id），只用来建 URL→叶子 的映射

    **B/C 两类默认跳过 auto claim**（`include_auto=False`）：真跑踩过——
    auto claim 是"一条命中一条 claim"，每条永远只挂一个来源，于是 B 类缺口
    会随每次检索无限增殖（实测 drill 一轮后 B 从 10 涨到 20，越补越多）。
    这类 claim 本来就不是"本调研的论断"（`SKILL.md` 明写"标题是别人页面的
    标题，不是本调研的论断"），拿它判"缺第二源"只会逼着工具无限自我繁殖。
    A 类不受影响：它问的是"这个叶子有没有证据落地"，auto claim 也能算落地。

    顺序固定：A（按叶子顺序）→ B（按 claim 出现顺序）→ C（同）。同一份输入
    两次运行必须给出同一份清单，否则"补了哪些"没法复算。
    """
    url_leaves = url_leaf_map(results)
    covered: set = set()
    gaps: List[Gap] = []
    for c in claims or []:
        covered.update(_claim_leaves(c, url_leaves))

    for leaf in leaves or []:
        lid = str(leaf.get('leaf_id') or '')
        if not lid:
            continue
        if lid not in covered:
            q = str(leaf.get('question') or '')
            gaps.append(Gap(kind=GAP_UNEXPLORED, subject=lid, leaf_id=lid, text=q,
                            why=(f'叶子 {lid}「{q[:24]}」在账本里没有任何 claim 落地'
                                 f'——检索可能打了，但没有一条命中入账'),
                            facet=FACET_FOR_GAP[GAP_UNEXPLORED]))

    for c in claims or []:
        cid = str(c.get('id') or '')
        if not cid:
            continue
        if c.get('auto') and not include_auto:
            continue
        doms = [str(d) for d in (c.get('domains') or []) if d]
        text = str(c.get('text') or '')
        if len(doms) < 2 and doms:
            gaps.append(Gap(kind=GAP_THIN, subject=cid, claim_id=cid, domains=doms,
                            text=text,
                            why=(f'claim {cid}「{text[:24]}」只挂在 {"/".join(doms)} 一个注册域上'
                                 f'——单源不足以支撑结论'),
                            facet=FACET_FOR_GAP[GAP_THIN]))
        if str(c.get('status') or '') == 'conflict':
            gaps.append(Gap(kind=GAP_CONFLICT, subject=cid, claim_id=cid, domains=doms,
                            text=text,
                            why=(f'claim {cid}「{text[:24]}」状态是 conflict'
                                 f'——对立面已出现，还没人回原文裁决'),
                            facet=FACET_FOR_GAP[GAP_CONFLICT]))
    return gaps


def _claim_query(text: str, facet: str) -> str:
    """定向查询词：主体取 claim 文本（B/C）或叶子问题（A），后缀按 facet 补。"""
    body = ' '.join(str(text or '').split())
    body = body.replace('"', '').replace('『', '').replace('』', '')
    if len(body) > CLAIM_QUERY_CHARS:
        body = body[:CLAIM_QUERY_CHARS].rstrip('，,。.；;：:、 ')
    if not body:
        # 主体为空就**不发**：只剩后缀词的查询（"反例 批评 局限"）打出去只会
        # 拿回一批与主题无关的热词页，还占额度、还进覆盖率矩阵，看着像补过了。
        return ''
    suffix = FACET_SUFFIX.get(facet, '')
    return (body + ' ' + suffix).strip() if suffix else body


@dataclass
class DrillStep:
    """一发定向查询的完整交代：补哪条缺口、打什么、由谁打。"""

    gap: Dict[str, Any]
    query: str
    facet: str
    engine: str
    round: int = 0
    leaf_id: str = ''

    def to_dict(self) -> Dict[str, Any]:
        return {'gap': self.gap.get('kind', ''), 'subject': self.gap.get('subject', ''),
                'query': self.query, 'facet': self.facet, 'engine': self.engine,
                'round': self.round, 'leaf_id': self.leaf_id,
                'why': self.gap.get('why', '')}


def plan_round(gaps: Sequence[Gap], engines: Sequence[str], round_no: int,
               already: Iterable[Tuple[str, str]] = (),
               per_class: int = DEFAULT_PER_CLASS,
               leaf_questions: Optional[Dict[str, str]] = None) -> List[DrillStep]:
    """把缺口清单变成这一轮要打的查询——**每类缺口每轮最多 `per_class` 条**。

    为什么按"类"限而不是按"项"限（落真数据后改的口径）：一次真跑里账本给出
    12 项缺口（A 2 项、B 10 项），按项限就是一轮 12 发——那等于把扇出整套重跑
    一遍，还顺手把"哪一条最值得补"的排序权交给了账本条目顺序。按类限则每轮
    最多 3 类 × 2 条 = 6 发：补不完的留给下一轮（每轮结束缺口表重算，补过的
    不再出现），额度花在"最该补的那种缺口"上，每轮也有可解释的上限。

    `already`: 已打过的 (engine, query) 对——同一发不重复打（去重表唯一的职责；
    不按 URL 去重，URL 去重是结果层的事）。类内取前 `per_class` 项（顺序即
    detect_gaps 的顺序，确定）。引擎按列表轮转，同一轮的两发尽量分给不同引擎。
    """
    eng_list = [e for e in engines if e]
    if not eng_list:
        return []
    done = {(str(e), str(q)) for e, q in (already or [])}
    questions = dict(leaf_questions or {})

    picked: Dict[str, int] = {}
    steps: List[DrillStep] = []
    for gi, gap in enumerate(gaps or []):
        if picked.get(gap.kind, 0) >= per_class:
            continue
        body = gap.text or questions.get(gap.leaf_id, '')
        query = gap.query or _claim_query(body, gap.facet)
        if not query:
            continue  # 主体是空的：打出去只会拿回噪声，不占额度
        for k in range(len(eng_list) * 2):
            eng = eng_list[(gi + k + round_no) % len(eng_list)]
            if (eng, query) in done:
                continue
            done.add((eng, query))
            steps.append(DrillStep(gap=gap.to_dict(), query=query, facet=gap.facet,
                                   engine=eng, round=round_no, leaf_id=gap.leaf_id))
            picked[gap.kind] = picked.get(gap.kind, 0) + 1
            break
    return steps


def round_decision(rounds_done: int, max_rounds: int,
                   gaps_after: int, new_claims: int,
                   steps_attempted: int,
                   states: Optional[Dict[str, int]] = None,
                   min_new_claims: int = MIN_NEW_CLAIMS) -> Tuple[bool, str]:
    """这一轮之后停不停、为什么停。优先级写死（与 run_state 同一原则：
    同一份状态两个人必须读出同一个原因）。返回 (stop, reason)。

    **"没查成"与"补不动"必须分开**（真跑踩到的坑）：第一次真跑时 4 发定向查询
    全部被引擎判 unavailable（拿不到数据），账本自然一条没多，于是报
    `marginal_zero`（"再打也补不进去"）——而真相是这一轮**什么都没查成**。
    前者是环境问题、换个引擎/过一会儿还能补；后者是主题问题、该收尾写保守结论。
    合并成一个原因就是把"环境坏了"说成"没资料"。
    """
    st = states or {}
    tried = int(st.get('done', 0)) + int(st.get('empty', 0))
    unavailable = int(st.get('unavailable', 0))
    if gaps_after <= 0:
        return True, 'gaps_closed'
    if rounds_done >= max_rounds:
        return True, 'rounds_exhausted'
    if steps_attempted <= 0:
        return True, 'no_new_queries'
    if unavailable and not tried:
        return True, 'environment_unavailable'
    if new_claims < min_new_claims:
        return True, 'marginal_zero'
    return False, ''


def empty_payload(reason: str = 'no_ledger', max_rounds: int = 0) -> Dict[str, Any]:
    """没跑成时的 gaps.json：如实写"为什么没补"，不留空文件让人误读成"没有缺口"。"""
    return {'schema_version': SCHEMA_VERSION, 'enabled': False,
            'max_rounds': int(max_rounds or 0), 'rounds': 0,
            'stopped': reason, 'stopped_what': STOP_LABELS.get(reason, reason),
            'gaps_before': {}, 'gaps_after': {}, 'filled': [], 'still_open': [],
            'steps': []}


def payload(rounds: Sequence[Dict[str, Any]], gaps_before: Sequence[Gap],
            gaps_after: Sequence[Gap], stopped: str,
            max_rounds: int,
            auto_claims_only: bool = False) -> Dict[str, Any]:
    """gaps.json 的稳定结构：补了什么、补到没有、还缺什么。"""
    def _count(gaps: Sequence[Gap]) -> Dict[str, int]:
        out = {k: 0 for k in GAP_KINDS}
        for g in gaps:
            out[g.kind] = out.get(g.kind, 0) + 1
        return out

    before, after = _count(gaps_before), _count(gaps_after)
    before_keys = {(g.kind, g.subject) for g in gaps_before}
    after_keys = {(g.kind, g.subject) for g in gaps_after}
    return {
        'schema_version': SCHEMA_VERSION,
        'enabled': True,
        # 账本里只有 auto claim（搜索结果标题）时，B/C 判据不适用——这份账要说清，
        # 否则"缺口 A/B/C 0/0/0 = 补到没有"会被读成"证据已经充分了"
        'auto_claims_only': bool(auto_claims_only),
        'max_rounds': int(max_rounds or 0),
        'rounds': len(rounds),
        'stopped': stopped,
        'stopped_what': STOP_LABELS.get(stopped, stopped),
        'gaps_before': before,
        'gaps_after': after,
        'regressed': regressions(before, after),
        'filled': [{'kind': k, 'subject': s} for k, s in sorted(before_keys - after_keys)],
        'still_open': [g.to_dict() for g in gaps_after],
        'steps': [s for r in rounds for s in (r.get('steps') or [])],
        # 每轮一行账：打了多少、查成没有（done/empty/unavailable）、补进多少、
        # 补完还剩几项。缺了它，"补不动"到底是被环境卡住还是主题真窄，读不出来
        'round_log': [{'round': r.get('round'), 'new_units': r.get('new_units', 0),
                       'gaps_after': r.get('gaps_after'), 'states': r.get('states') or {},
                       'regressed': r.get('regressed') or [],
                       'stop': r.get('stop', '')} for r in rounds],
    }


def regressions(before: Dict[str, int], after: Dict[str, int]) -> List[str]:
    """哪几类缺口**越补越多**。补完反而变多，说明判据把"补充动作本身"也算成了缺口
    （真跑踩过：drill 一轮后 B 从 10 涨到 20），必须报出来而不是当成功。"""
    return [k for k in GAP_KINDS if int(after.get(k, 0)) > int(before.get(k, 0))]


def summary_line(res: Dict[str, Any]) -> str:
    """一行复算：给 stderr 与 run_state 摘要共用。"""
    if not res.get('enabled'):
        return f'[NOTE] 缺口回填未启用（{res.get("stopped_what") or res.get("stopped") or "未开"}）'
    before, after = res.get('gaps_before') or {}, res.get('gaps_after') or {}
    fmt = lambda d: '/'.join(str(d.get(k, 0)) for k in GAP_KINDS)  # noqa: E731
    return (f'[NOTE] 缺口回填 {res["rounds"]}/{res["max_rounds"]} 轮：'
            f'缺口 A/B/C {fmt(before)} → {fmt(after)}，补掉 {len(res.get("filled") or [])} 项，'
            f'停因 {res["stopped"]}（{res.get("stopped_what") or ""}）')
