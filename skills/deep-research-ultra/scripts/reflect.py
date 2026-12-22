#!/usr/bin/env python3
"""
Deep Research Ultra v4.0 — Phase 2 反思循环（Reflect）

实现深度调研的反思循环（Drill-down）：
- 每轮搜索后评估覆盖率
- 识别覆盖空白（coverage_gaps）
- 生成新子问题（Drill-down）
- 最多 3 轮反思（避免无限循环）

工作流程：
    首轮搜索 → 评估覆盖率 → 识别空白 → 生成新子问题 → 再次搜索 → ... → 达到阈值或上限

修复 v3.2.0 的问题：
- v3 的"迭代搜索"只是关键词变体（中文→英文、加年份）
  → v4 真正的深度：基于已有结果生成更深问题，再搜索
- v3 没有覆盖率评估
  → v4 引入覆盖率评估指标
- v3 没有反思循环
  → v4 实现 Plan → Reflect → Re-search 循环

使用方式：
    reflector = Reflector(max_rounds=3)
    for round_num in range(reflector.max_rounds):
        # 执行搜索...
        reflection = reflector.reflect(plan, results, round_num)
        if not reflection.should_drill_down:
            break
        # 根据 reflection.new_subquestions 继续搜索
"""

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional, Any, Set, Tuple

# v6.139：需求满足状态的判据只在 plan.py 定义一处。
# 这里 import 失败（独立跑本脚本/测试）时退回 None，由 _fulfill 走计数兜底——
# 两份实现各写一遍，改了门槛只改一处，另一处就会拿旧口径质疑新结论。
try:
    from plan import fulfill_requirement as _plan_fulfill
except ImportError:      # pragma: no cover
    _plan_fulfill = None


def _fulfill(req: Any, retrieved: int, relevant: int, supported: Optional[int],
             derivative: int = 0, roots: Optional[int] = None,
             claims: Optional[Dict[str, int]] = None) -> str:
    """算一条证据需求的状态；plan 不可用时退回"看相关条数"。

    v6.158.5：`derivative` = 相关条次里来自派生根源（转载/解读/聚合）的回声条次；
    全是回声时不算满足（与 plan.fulfill_requirement 同一判据）。
    v6.158.9：`roots` = 叶子的独立证据根源数（root_count）—— `two_independent_roots`
    规则由它判（≥2 resolved / 1 partially / 0 unresolved / None unknown）。
    v6.158.11：`claims` = reflect 按叶子汇总的 claim 计数（账本 claim 带 leaf_id）；
    any_claim / verified_claim / verified_claim_with_number / primary_claim 由它判。
    """
    if _plan_fulfill is not None:
        return _plan_fulfill(req, retrieved, relevant, supported,
                             derivative=derivative, roots=roots, claims=claims)
    rule = getattr(req, 'fulfillment_rule', '')
    if rule == 'two_independent_roots':
        if roots is None:
            return 'unknown'
        return 'resolved' if roots >= 2 else ('partially' if roots == 1 else 'unresolved')
    if rule in ('any_claim', 'verified_claim', 'verified_claim_with_number',
                'primary_claim'):
        # 与 plan.fulfill_requirement 同一判据（plan 不可用时也不许换个口径）
        if claims is None:
            return 'unknown'
        total = int((claims or {}).get('total', 0) or 0)
        if rule == 'any_claim':
            return 'resolved' if total >= 1 else 'unresolved'
        key = {'verified_claim': 'verified',
               'verified_claim_with_number': 'verified_with_number',
               'primary_claim': 'primary'}[rule]
        n = int((claims or {}).get(key, 0) or 0)
        if n >= 1:
            return 'resolved'
        return 'partially' if total >= 1 else 'unresolved'
    need = int(getattr(req, 'min_evidence', 1) or 1)
    if relevant >= need and relevant - derivative >= 1:
        return 'resolved'
    return 'partially' if relevant > 0 else 'unresolved'


# v6.158.11：逐叶 claim 计数（reflect 按 leaf_id 从账本汇总；join 键是 SubQuestion.id）
_EMPTY_CLAIM_COUNTS = {'total': 0, 'verified': 0, 'verified_with_number': 0, 'primary': 0}


def _claim_counts_by_leaf(ledger: Any) -> Dict[str, Dict[str, int]]:
    """把账本 claim 按 `leaf_id` 汇总成计数。

    四条 claim 级需求判据都只吃这几个数（不把整本账塞进 plan）：
    - total                 该叶子下 claim 总数（any_claim 判它）
    - verified              status == 'verified'
    - verified_with_number  status == 'verified' 且文本含阿拉伯数字（\\d）
    - primary               evidence_tier == 'B'（verify-primary 反查过一手制品）
    没写 leaf_id 的 claim 不归任何叶子（老账本读回照旧，不影响既有判据）。
    """
    out: Dict[str, Dict[str, int]] = {}
    try:
        claims = ledger.claims()
    except Exception:
        return out
    for c in claims:
        if not isinstance(c, dict):
            continue
        leaf = str(c.get('leaf_id') or '').strip()
        if not leaf:
            continue
        d = out.setdefault(leaf, dict(_EMPTY_CLAIM_COUNTS))
        d['total'] += 1
        if str(c.get('status') or '') == 'verified':
            d['verified'] += 1
            if re.search(r'\d', str(c.get('text') or '')):
                d['verified_with_number'] += 1
        if str(c.get('evidence_tier') or '') == 'B':
            d['primary'] += 1
    return out


# v6.152.0：并列连词——复合维度名（「支持力度与奖补标准」）是两个概念拼的，
# 要求整串出现在正文里等于要求正文同时讲两件事，那不是"覆盖"的判据。
_CONJ = ('与', '及', '和', '或', '、', '/')


def _sub_terms(term: str) -> List[str]:
    """把复合名按并列连词拆成子概念，保序去重，去掉 <2 字碎片。"""
    parts = [str(term or '')]
    for c in _CONJ:
        nxt: List[str] = []
        for seg in parts:
            nxt.extend(seg.split(c))
        parts = nxt
    out: List[str] = []
    for x in parts:
        x = x.strip()
        if len(x) >= 2 and x not in out:
            out.append(x)
    return out or [str(term or '').strip()]


def _has_cjk(s: str) -> bool:
    return any('\u4e00' <= ch <= '\u9fff' for ch in s)


def _term_hit(text: str, term: str) -> bool:
    """这段文字里提到 term 了吗（中文连写也能判）。

    `_split_terms` 只按分隔符切，中文连写时返回整串、永不命中——旧覆盖率
    与维度缺口两个假数都出在这里。这里只做"包含判定"，不参与归属竞争。
    """
    text = str(text or '').lower()
    term = str(term or '').strip().lower()
    if not text or not term:
        return False
    if term in text:
        return True
    for sub in _sub_terms(term):
        if len(sub) < 2:
            continue
        if sub in text:
            return True
        # ≥5 字才走 2-gram。4 字词切出来只有 3 个 gram，其中两个可以靠
        # 共享主题词凑到（「认定条件」→ 认定+条件 = 2/3），等于给主题词开后门。
        if _has_cjk(sub) and len(sub) >= 5:
            grams = [sub[i:i + 2] for i in range(len(sub) - 1)]
            got = sum(1 for g in grams if g in text)
            if got >= max(1, int(len(grams) * 0.65)):
                return True
    return False


def _leaf_nodes(nodes: List[Any]) -> List[Any]:
    """展平到叶子。有子节点的中间节点不承载证据，对它判缺口会重复计一遍。"""
    out: List[Any] = []
    for n in nodes or []:
        kids = getattr(n, 'children', None) or []
        if kids:
            out.extend(_leaf_nodes(kids))
        else:
            out.append(n)
    return out


# ============================================================
# 数据结构
# ============================================================

@dataclass
class CoverageGap:
    """覆盖空白（未充分调研的领域）"""
    dimension: str                  # 维度名称
    reason: str                     # 空白原因
    suggested_question: str         # 建议的新子问题
    priority: str = 'medium'        # high/medium/low
    related_keywords: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict:
        return {
            'dimension': self.dimension,
            'reason': self.reason,
            'suggested_question': self.suggested_question,
            'priority': self.priority,
            'related_keywords': self.related_keywords,
        }


@dataclass
class Reflection:
    """单轮反思结果"""
    round_num: int                                      # 当前轮次
    coverage_score: float                               # 覆盖率（0-1）
    verified_claims_count: int                          # 已验证结论数
    single_source_count: int                            # 单源结论数
    contradictions_count: int                           # 矛盾点数
    coverage_gaps: List[CoverageGap] = field(default_factory=list)  # 覆盖空白
    new_subquestions: List[str] = field(default_factory=list)       # 新子问题
    should_drill_down: bool = False                     # 是否需要继续深入
    drill_down_reason: str = ''                         # 继续深入的原因
    stop_reason: str = ''                               # 停止的原因
    suggestions: List[str] = field(default_factory=list)            # 改进建议
    created_at: str = ''                                # 创建时间
    # v6.0 新增：证据充分性 / 边际新增 claim / 未答问题 / 低质源告警
    evidence_sufficient: bool = True                   # 是否全部子主题证据充分
    insufficient_topics: List[str] = field(default_factory=list)   # 证据不足的子主题
    new_claim_marginal: float = 1.0                    # 本轮新增 claim / 上轮（<0.15 收敛信号）
    unanswered: List[str] = field(default_factory=list)             # 未答问题清单
    low_quality_sources: List[str] = field(default_factory=list)    # 低质源(Tier4)告警

    def __post_init__(self):
        if not self.created_at:
            self.created_at = datetime.now().isoformat()

    def to_dict(self) -> Dict:
        return {
            'round_num': self.round_num,
            'coverage_score': round(self.coverage_score, 2),
            'verified_claims_count': self.verified_claims_count,
            'single_source_count': self.single_source_count,
            'contradictions_count': self.contradictions_count,
            'coverage_gaps': [g.to_dict() for g in self.coverage_gaps],
            'new_subquestions': self.new_subquestions,
            'should_drill_down': self.should_drill_down,
            'drill_down_reason': self.drill_down_reason,
            'stop_reason': self.stop_reason,
            'suggestions': self.suggestions,
            'evidence_sufficient': self.evidence_sufficient,
            'insufficient_topics': self.insufficient_topics,
            'new_claim_marginal': round(self.new_claim_marginal, 3),
            'unanswered': self.unanswered,
            'low_quality_sources': self.low_quality_sources[:5],
            'created_at': self.created_at,
        }


@dataclass
class ReflectionHistory:
    """反思历史（记录所有轮次）"""
    reflections: List[Reflection] = field(default_factory=list)
    total_rounds: int = 0
    final_coverage: float = 0.0
    final_decision: str = ''  # completed/max_rounds_reached/sufficient

    def add(self, reflection: Reflection) -> None:
        self.reflections.append(reflection)
        self.total_rounds = len(self.reflections)
        self.final_coverage = reflection.coverage_score

    def to_dict(self) -> Dict:
        return {
            'total_rounds': self.total_rounds,
            'final_coverage': round(self.final_coverage, 2),
            'final_decision': self.final_decision,
            'reflections': [r.to_dict() for r in self.reflections],
        }


# ============================================================
# 反思器
# ============================================================

def _pick(result: Any, name: str, default: Any = '') -> Any:
    """从 SearchResult 或 dict 里取字段，两种形状都认。

    v6.156.0。`attribution` 从 v6.139 起就有这个兼容（`_get`），reflect 一直缺，
    于是它只认得对象：dict 输入时 `hasattr` 为假，两个 ratio 都返回 None
    （"不可判"），`_evaluate_coverage` 就把权重归一化成只看 leaf_evidence
    ——"正文一条没到手"也能读出接近满分。CLI 与离线诊断都传 dict，所以这不是边角。
    """
    if isinstance(result, dict):
        v = result.get(name, default)
    else:
        v = getattr(result, name, default)
    return default if v is None else v


class Reflector:
    """
    反思器

    在每轮搜索后评估覆盖率，决定是否继续深入（Drill-down）。

    覆盖率评估维度：
    1. 维度覆盖：调研计划中的每个维度是否都有结果
    2. 子问题覆盖：每个子问题是否都有证据
    3. 来源多样性：是否使用了多种数据源
    4. 验证充分性：已验证结论占比
    5. 矛盾解决：矛盾点是否得到解释
    """

    # 覆盖率阈值（达到则停止）
    COVERAGE_THRESHOLD = 0.75

    # v6.152.0：覆盖率只由"覆盖"构成。
    # 旧实现四分量里三条是别的轴（条数、引擎数、证据质量），剩一条在中文下恒为 0。
    # 这里只留两件真的关于"覆盖"的事，谁不可判就跳过并把权重归一。
    COVERAGE_WEIGHTS = {'leaf_evidence': 0.75, 'body': 0.25}
    # 最大反思轮次
    DEFAULT_MAX_ROUNDS = 3
    # 最小结果数（少于则继续）。
    #
    # v6.149.1：3 → 1，与 plan.DEFAULT_MIN_EVIDENCE 同口径。这道只对**没有 ER 的老计划**
    # 生效（有 ER 就走 fulfill_requirement）。1 的含义是"一条相关的都没有才继续"；
    # "覆盖面够不够"由上面的 COVERAGE_THRESHOLD 与问题树覆盖判，不由条数判。
    MIN_RESULTS_PER_QUESTION = 1

    def __init__(
        self,
        max_rounds: int = DEFAULT_MAX_ROUNDS,
        coverage_threshold: float = COVERAGE_THRESHOLD,
    ):
        self.max_rounds = max_rounds
        self.coverage_threshold = coverage_threshold
        self.history = ReflectionHistory()

    # ------------------------------------------------------------
    # 主反思入口
    # ------------------------------------------------------------

    def reflect(
        self,
        plan: Any,                       # ResearchPlan
        results: List[Any],              # 搜索结果
        round_num: int,                  # 当前轮次（从 0 开始）
        verification_result: Optional[Any] = None,  # VerificationResult
        ledger: Optional[Any] = None,    # v6.0 证据账本（启用证据充分性/低质源统计）
        previous_claim_count: Optional[int] = None,  # v6.0 上轮 claim 总数（边际收益）
    ) -> Reflection:
        """
        执行一轮反思

        Args:
            plan: 调研计划（ResearchPlan 对象）
            results: 本轮搜索结果
            round_num: 当前轮次
            verification_result: 交叉验证结果
            ledger: v6.0 证据账本（ResearchLedger）；传入时启用证据充分性/低质源告警
            previous_claim_count: v6.0 上轮 claim 总数；传入时计算边际新增率

        Returns:
            Reflection 对象
        """
        # 1. 评估覆盖率
        coverage_score = self._evaluate_coverage(plan, results)

        # 2. 提取验证统计
        verified_count = 0
        single_count = 0
        contradiction_count = 0
        if verification_result:
            verified_count = len(verification_result.verified_claims)
            single_count = len(verification_result.single_source_claims)
            contradiction_count = len(verification_result.contradictions)

        # 3. 识别覆盖空白
        gaps = self._identify_gaps(plan, results, verification_result, ledger=ledger)

        # 4. 生成新子问题（Drill-down）
        new_subquestions = self._generate_drill_down_questions(gaps, results)

        # v6.0: 证据充分性 / 未答问题 / 低质源 / 边际新增 claim（账本存在时）
        evidence_sufficient = True
        insufficient_topics: List[str] = []
        unanswered: List[str] = []
        low_quality_sources: List[str] = []
        current_claim_count = None
        if ledger is not None:
            stats = ledger.status()
            evidence_sufficient = all(s.get('sufficient', True) for s in stats.values())
            insufficient_topics = [t for t, s in stats.items() if not s.get('sufficient', True)]
            if plan and getattr(plan, 'issue_tree', None):
                unanswered = [q.question for q in plan.get_leaf_questions()
                              if stats.get(q.question, {}).get('verified', 0) < 1]
            else:
                unanswered = [t for t, s in stats.items() if s.get('verified', 0) < 1]
            for e in ledger.export_json().get('sources', []):
                if e.get('tier') == 4:
                    low_quality_sources.append(e.get('url', ''))
            current_claim_count = len(ledger.claims())

        if previous_claim_count is not None:
            base = max(previous_claim_count, 1)
            if current_claim_count is None:
                new_claim_marginal = 0.0
            else:
                new_claim_marginal = max(0, current_claim_count - previous_claim_count) / base
        else:
            new_claim_marginal = 1.0

        # 5. 决定是否继续（停止优先级：高优先级空白 > 证据不足 > 边际收益递减 > 覆盖率达标）
        should_drill_down, stop_reason, drill_reason = self._should_continue(
            round_num, coverage_score, gaps, len(results),
            insufficient_topics=insufficient_topics,
            new_claim_marginal=new_claim_marginal,
        )

        # 6. 生成改进建议
        suggestions = self._generate_suggestions(
            coverage_score, gaps, verified_count, single_count, contradiction_count,
            results=results,
        )

        reflection = Reflection(
            round_num=round_num,
            coverage_score=coverage_score,
            verified_claims_count=verified_count,
            single_source_count=single_count,
            contradictions_count=contradiction_count,
            coverage_gaps=gaps,
            new_subquestions=new_subquestions,
            should_drill_down=should_drill_down,
            drill_down_reason=drill_reason,
            stop_reason=stop_reason,
            suggestions=suggestions,
            evidence_sufficient=evidence_sufficient,
            insufficient_topics=insufficient_topics,
            new_claim_marginal=new_claim_marginal,
            unanswered=unanswered,
            low_quality_sources=low_quality_sources,
        )

        self.history.add(reflection)
        return reflection

    # ------------------------------------------------------------
    # 覆盖率评估
    # ------------------------------------------------------------

    # ------------------------------------------------------------
    # v6.152.0 覆盖率的两件零件
    # ------------------------------------------------------------

    @staticmethod
    def _blob(result: Any) -> str:
        """一条结果可匹配的文字面：标题 + 摘要 + 抓回的正文，小写。

        v6.155.0：补 `body_text`，与 `attribution._result_text` 同口径。
        原来只拼 title + content，而 v6.148 起正文进 `body_text`、`content` 仍是
        引擎摘要（89~104 字）——于是"覆盖率"判据看不见正文，和归属判据读的不是
        同一份文本：一条 4800 字的政府文件正文里明明写着三个维度的词，覆盖率却说
        一个子问题都没被覆盖。
        """
        if hasattr(result, 'content'):
            t = getattr(result, 'title', '') or ''
            c = getattr(result, 'content', '') or ''
            b = getattr(result, 'body_text', '') or ''
        elif isinstance(result, dict):
            t = result.get('title', '') or ''
            c = result.get('content', '') or ''
            b = result.get('body_text', '') or ''
        else:
            t, c, b = '', '', ''
        return (str(t) + ' ' + str(c) + ' ' + str(b)).lower()

    def _leaf_evidence_ratio(self, plan: Any, results: List[Any]) -> Optional[float]:
        """计划里的子问题，有多少个拿到了属于它自己的证据。None 表示不可判。

        两级判据，和 `attribution.py` 同口径：
          ① 结果带 `leaf_id`（扇出时精确命中）→ 直接按 id 判
          ② 没有 id（未扇出）→ 退到叶子的**区分性**锚词（`leaf_anchors`），
             共享主题词不算——否则每个叶子都命中每个结果，比例恒 1.0 变假满分
        """
        leaves: List[Any] = []
        if plan is not None and getattr(plan, 'issue_tree', None):
            try:
                leaves = list(plan.get_leaf_questions() or [])
            except Exception:
                leaves = []
        if not leaves:
            leaves = list(getattr(plan, 'questions', []) or []) if plan is not None else []
        if not leaves:
            return None

        # ① 精确：leaf_id
        got_ids = set()
        for r in results:
            lid = _pick(r, 'leaf_id', '')
            if lid:
                got_ids.add(str(lid))
        if got_ids:
            hit = 0
            for i, q in enumerate(leaves):
                cands = {str(_pick(q, 'leaf_id', '') or ''),
                         str(getattr(q, 'id', '') or ''),
                         'L%d' % (i + 1)}
                cands.discard('')
                if cands & got_ids:
                    hit += 1
            return hit / len(leaves)

        # ② 回退：区分性锚词
        try:
            from attribution import leaf_anchors
        except Exception:
            return None
        topic = str(getattr(plan, 'topic', '') or '')
        blobs = [self._blob(r) for r in results]
        hit = 0
        for q in leaves:
            try:
                anchors = leaf_anchors(q, topic)
            except Exception:
                anchors = []
            anchors = [a for a in anchors if len(a) >= 2]
            if anchors and any(_term_hit(b, a) for a in anchors for b in blobs):
                hit += 1
        return hit / len(leaves)

    def _dimension_ratio(self, plan: Any, results: List[Any]) -> Optional[float]:
        """计划里的维度，有多少个在结果里被提到。None 表示不可判。

        只在**没有叶子**时用（老调用方 / 只传 dimensions 的计划）。判据走 `_term_hit`：
        旧的 `dim.lower().split()` 对中文返回整串、恒不命中，那是 v6.152 修掉的病，
        不能在这里复活。
        """
        dims = list(getattr(plan, 'dimensions', []) or []) if plan is not None else []
        if not dims:
            return None
        blobs = [self._blob(r) for r in results]
        if not blobs:
            return 0.0
        hit = 0
        for dim in dims:
            terms = _sub_terms(str(dim))
            if any(_term_hit(b, t) for t in terms for b in blobs):
                hit += 1
        return hit / len(dims)

    def _body_ratio(self, results: List[Any]) -> Optional[float]:
        """尝试抓过正文的条目里，真的读到正文的比例。None 表示没抓过（不可判）。

        只算 `body_status` 非空的：那些是**试过**抓的。没试过的不是"抓不到"，
        混进分母会把"没尝试"读成"失败"。
        `PARTIAL_TEXT` 不算到手——它是空壳（导航/水印/登录墙），
        `body_fetch` 里就已判定不进判定器，这里不能又算一次满分。
        """
        tried = 0
        ok = 0
        for r in results:
            st = str(_pick(r, 'body_status', '') or '')
            if not st:
                continue
            tried += 1
            if st == 'BODY_EXTRACTED':
                ok += 1
        if not tried:
            return None
        return ok / tried

    def _evaluate_coverage(self, plan: Any, results: List[Any]) -> float:
        """覆盖率（0-1）：只回答"覆盖到了没有"。

        v6.152.0 重写。旧四分量见本版 CHANGELOG：三条管的是别的轴（条数/引擎数/
        证据质量），一条在中文下恒为 0，合起来让中文调研的覆盖率永远卡在 0.2 上下、
        永远够不到 0.75 阈值，于是"覆盖足够"这道停止条件从不生效。
        """
        w_leaf = self.COVERAGE_WEIGHTS['leaf_evidence']
        parts: List[Tuple[float, float]] = []
        leaf = self._leaf_evidence_ratio(plan, results)
        if leaf is not None:
            parts.append((leaf, w_leaf))
        else:
            # 没有叶子树 → 退回维度覆盖（同一个权重位置）。
            # **不许**因为判不了就给 0：那和"真的没覆盖"在数字上分不开，
            # 而 dr-013 正是靠这一点暴露了它（覆盖率报 0.000，结果其实覆盖了两个维度之一）。
            dim_ratio = self._dimension_ratio(plan, results)
            if dim_ratio is not None:
                parts.append((dim_ratio, w_leaf))
        body = self._body_ratio(results)
        if body is not None:
            parts.append((body, self.COVERAGE_WEIGHTS['body']))
        if not parts:
            # 连维度都没有（plan=None 且没抓正文）：确实无法评估。
            # 这个 0.0 是"没得判"，调用方要看 stop_reason 而不是这个数字。
            return 0.0
        wsum = sum(w for _, w in parts)
        return sum(s * w for s, w in parts) / wsum

    def _evaluate_coverage_legacy(self, plan: Any, results: List[Any]) -> float:
        """旧四分量（保留供对照，不再被调用）。"""
        scores = []
        dimensions = getattr(plan, 'dimensions', []) if plan else []
        if dimensions:
            covered = 0
            for dim in dimensions:
                dim_keywords = dim.lower().split()
                for result in results:
                    content = ''
                    if hasattr(result, 'content'):
                        content = (result.content or '').lower()
                    elif isinstance(result, dict):
                        content = (result.get('content', '') or '').lower()
                    if any(kw in content for kw in dim_keywords):
                        covered += 1
                        break
            dim_score = covered / len(dimensions)
            scores.append(dim_score * 0.4)

        # 2. 来源多样性
        sources = set()
        for result in results:
            source = ''
            if hasattr(result, 'source'):
                source = result.source
            elif isinstance(result, dict):
                source = result.get('source', '')
            if source:
                sources.add(source)
        diversity_score = min(1.0, len(sources) / 4)  # 4 种以上数据源为满分
        scores.append(diversity_score * 0.2)

        # 3. 结果数量
        count_score = min(1.0, len(results) / 20)  # 20 条以上为满分
        scores.append(count_score * 0.2)

        # 4. 验证充分性（简化评估）
        if results:
            # 有 CRAAP 评分且 grade=high 的占比
            high_count = 0
            for result in results:
                craap = None
                if hasattr(result, 'craap_score'):
                    craap = result.craap_score
                elif isinstance(result, dict):
                    craap = result.get('craap_score', {})
                if craap and craap.get('grade') == 'high':
                    high_count += 1
            quality_score = high_count / len(results) if results else 0
            scores.append(quality_score * 0.2)

        return sum(scores) if scores else 0.0

    # ------------------------------------------------------------
    # 覆盖空白识别
    # ------------------------------------------------------------

    def _identify_gaps(
        self,
        plan: Any,
        results: List[Any],
        verification_result: Optional[Any],
        ledger: Optional[Any] = None,
    ) -> List[CoverageGap]:
        """识别覆盖空白

        v6.158.11：`ledger` 给了才做 claim 级判据（按 leaf_id 汇总 claim 计数）。
        没给 → claims=None → claim 级规则照旧返回 unknown（不把「没查」当成「没有」）。
        """
        gaps = []
        claim_counts: Optional[Dict[str, Dict[str, int]]] = (
            _claim_counts_by_leaf(ledger) if ledger is not None else None)

        # 1. 维度覆盖空白
        #
        # v6.152.0：有计划树时整节跳过。维度是叶子的来源（一个维度生成一个叶子问题），
        # 第 2 节已经按 ER 状态精确判过每个叶子；再按维度名单独判一遍，等于**用错判据
        # 把同一个空子问题报第二次**（`dim.lower().split()` 对中文返回整串，永不命中，
        # 于是每个维度每轮都报一条 high 假缺口）。没有叶子时才用切片词兜底。
        dimensions = getattr(plan, 'dimensions', []) if plan else []
        if _leaf_nodes(getattr(plan, 'issue_tree', []) or []):
            dimensions = []
        for dim in dimensions:
            # 判据交给 _term_hit（它自己会拆子概念 + 中文 2-gram 兜底）。
            # 旧代码在这里用 `dim.lower().split()`：中文返回整串、永不命中，
            # 于是每个维度每轮一条 high 假缺口。
            dim_keywords = _sub_terms(str(dim))
            covered = False
            for result in results:
                blob = self._blob(result)
                if any(_term_hit(blob, kw) for kw in dim_keywords):
                    covered = True
                    break
            if not covered:
                gaps.append(CoverageGap(
                    dimension=dim,
                    reason=f'维度 "{dim}" 未被任何结果覆盖',
                    suggested_question=f'关于 {dim} 的具体信息和数据',
                    priority='high',
                    related_keywords=dim_keywords,
                ))

        # 2. 子问题覆盖空白（v6.139：判据从「捞到几条」换成「相关几条 + 需求状态」）
        #
        # 改之前的实际行为：`findings_count` 全仓没有赋值语句（B1），恒 0，
        # 于是每个叶子每轮都报"证据不足 0 条"——`--reflect-rounds N` 只是在
        # 同一个假缺口上重算 N 次。单纯把计数补上也只解决一半：把"捞到 20 条"
        # 当成"够回答了"，只会把「恒 0」换成「恒够」。
        # 所以这里读的是 v6.139 的三档计数（attribution.py 写入），
        # 优先按证据需求（ER）的满足状态判，老计划没有 ER 才退回计数。
        issue_tree = getattr(plan, 'issue_tree', []) if plan else []
        for q in _leaf_nodes(issue_tree):
            reqs = list(getattr(q, 'evidence_requirements', []) or [])
            retrieved = int(getattr(q, 'retrieved_count', 0) or 0)
            relevant = int(getattr(q, 'relevant_count',
                                  getattr(q, 'findings_count', 0)) or 0)
            supported = getattr(q, 'supported_claim_count', None)
            # v6.158.5：相关条次里有多少是派生根源（转载/解读/聚合）的回声。
            # 全是回声 → 需求不算满足（同源复述不是独立证据，不能关闭缺口）。
            derivative = int(getattr(q, 'derivative_relevant_count', 0) or 0)
            # v6.158.9：独立证据根源数（root_count）—— two_independent_roots 规则要用
            roots = getattr(q, 'root_count', None)
            # v6.158.11：该叶子按账本汇总的 claim 计数（没传账本时 None → unknown）
            claims = None
            if claim_counts is not None:
                claims = claim_counts.get(str(getattr(q, 'id', '') or ''),
                                          _EMPTY_CLAIM_COUNTS)
            echo_only = relevant > 0 and derivative >= relevant
            if reqs:
                open_reqs = []
                for r in reqs:
                    st = _fulfill(r, retrieved, relevant, supported, derivative, roots,
                                  claims)
                    if st != 'resolved':
                        open_reqs.append((r, st))
                if open_reqs:
                    prio = ('high' if any(getattr(r, 'priority', '') == 'critical'
                                          for r, _ in open_reqs) else 'medium')
                    detail = '；'.join(
                        f'{getattr(r, "requirement_id", "ER")}:{st}' for r, st in open_reqs[:3])
                    notes = getattr(q, 'reflection_notes', None)
                    if isinstance(notes, list):
                        notes.append(f'需求未关闭（{detail}）')
                    echo = (f'；相关 {relevant} 条**全是派生根源的回声**'
                            f'（转载/解读/聚合）——同源复述不算独立证据') if echo_only else ''
                    gaps.append(CoverageGap(
                        dimension=q.question,
                        reason=(f'子问题 "{q.question}" 的证据需求未满足（{detail}）；'
                                f'捞到 {retrieved} 条、其中相关 {relevant} 条{echo}'),
                        suggested_question=f'深入调研：{q.question}',
                        priority=prio,
                        related_keywords=getattr(q, 'keywords', []),
                    ))
            elif relevant < self.MIN_RESULTS_PER_QUESTION or echo_only:
                gaps.append(CoverageGap(
                    dimension=q.question,
                    reason=(f'子问题 "{q.question}" 的相关证据不足'
                            f'（相关 {relevant} 条 / 捞到 {retrieved} 条）'
                            + ('；全是派生根源的回声（转载/解读/聚合）'
                               if echo_only else '')),
                    suggested_question=f'深入调研：{q.question}',
                    priority='medium',
                    related_keywords=getattr(q, 'keywords', []),
                ))

        # 3. 单源结论（需要交叉验证）
        if verification_result:
            for claim in verification_result.single_source_claims:
                gaps.append(CoverageGap(
                    dimension=claim.statement[:50],
                    reason=f'结论 "{claim.statement[:50]}..." 仅有单一来源，需交叉验证',
                    suggested_question=f'寻找更多来源支持或反驳：{claim.statement[:50]}',
                    priority='medium',
                ))

        # 4. 矛盾未解决
        if verification_result:
            for con in verification_result.contradictions:
                gaps.append(CoverageGap(
                    dimension='矛盾解决',
                    reason=f'存在矛盾："{con.claim_a[:30]}..." vs "{con.claim_b[:30]}..."',
                    suggested_question=f'分析矛盾原因：{con.claim_a[:30]} vs {con.claim_b[:30]}',
                    priority='high',
                ))

        # 5. 数据源类型空白 —— v6.153.0：**不再产出缺口**
        #
        # 这里原先把「未使用学术数据源」「未使用社区数据源」当覆盖缺口报，
        # 而 `_generate_drill_down_questions` 会把每条缺口变成 drill 子问题：
        #   ① 自相矛盾：本次用的就是 bing-academic，它不在 academic_sources 里，
        #      于是系统抱怨"未使用学术数据源"；
        #   ② drill 打空：v6.149.1 实测补掉 4 项、新入账 26 条，相关结果还是
        #      原来那 10 条、4 个空叶子照旧 —— 补的就是这些教条缺口。
        # 它们不是"这个子问题没证据"，是"还能换个通道"，属于建议，不是缺口。

        return gaps

    # 通道类型：既用于建议措辞，也用于判"显式指定的通道算不算学术"
    ACADEMIC_SOURCES = {'arxiv', 'paper-search', 'sciverse', 'openalex', 'crossref',
                        'semantic-scholar', 's2', 'pubmed', 'dblp', 'bing-academic'}
    COMMUNITY_SOURCES = {'agent-reach', 'last30days'}

    @staticmethod
    def _sources_used(results: List[Any]) -> Set[str]:
        out: Set[str] = set()
        for result in results:
            source = ''
            if hasattr(result, 'source'):
                source = result.source
            elif isinstance(result, dict):
                source = result.get('source', '')
            if source:
                out.add(str(source))
        return out

    # ------------------------------------------------------------
    # Drill-down 问题生成
    # ------------------------------------------------------------

    def _generate_drill_down_questions(
        self,
        gaps: List[CoverageGap],
        results: List[Any],
    ) -> List[str]:
        """
        根据覆盖空白生成新的子问题

        实际的问题生成由 Claude LLM 完成（基于已有结果和空白）。
        本方法提供基于规则的初始建议。
        """
        questions = []
        for gap in gaps:
            if gap.priority == 'high':
                questions.append(gap.suggested_question)

        # 基于已有结果生成更深入的问题
        # 例如：如果发现了"FastAPI 性能好"，可以深入问"在什么场景下性能好"
        if len(results) > 5:
            questions.append('基于已有发现，深入分析原因和机制')

        return questions

    # ------------------------------------------------------------
    # 决策：是否继续
    # ------------------------------------------------------------

    def _should_continue(
        self,
        round_num: int,
        coverage_score: float,
        gaps: List[CoverageGap],
        results_count: int,
        history: Optional[Any] = None,
        insufficient_topics: Optional[List[str]] = None,
        new_claim_marginal: Optional[float] = None,
    ) -> tuple:
        """
        决定是否继续深入（v5.1 多信号停止判断 + v6.0 证据充分性优先级）

        停止信号（满足任一即停止）：
        1. 硬上限：达到最大反思轮次
        2. 覆盖率达标：coverage_score >= threshold
        3. 边际收益递减：连续两轮覆盖率提升 < 5%（对齐 Kimi 信息增量判断）
        4. 无高优先级空白且覆盖率 >= 0.6
        5. 无覆盖空白

        继续信号：
        - 存在证据不足子主题（v6.0 新增，优先于覆盖率达标：Salesforce EDR 不提前停止）
        - 结果太少（< 5 条）
        - 存在高优先级覆盖空白
        - 覆盖率低于阈值

        Args:
            round_num: 当前反思轮次（0 起算）
            coverage_score: 当前覆盖率 0-1
            gaps: 覆盖空白列表
            results_count: 当前结果总数
            history: 反思历史（v5.1 新增，用于边际收益判断）
            insufficient_topics: v6.0 证据不足的子主题列表
            new_claim_marginal: v6.0 本轮新增 claim/上轮比值（<0.15 且覆盖≥0.6 → 收敛）

        Returns:
            (should_drill_down: bool, stop_reason: str, drill_down_reason: str)
        """
        # 1. 硬上限（v6.3 修复 off-by-one：round_num 从 1 起算，
        #     旧条件 max_rounds-1 导致 --reflect-rounds 3 实际只跑 2 轮）
        if round_num >= self.max_rounds:
            return False, f'已达到最大反思轮次（{self.max_rounds} 轮）', ''

        # 2. 高优先级空白处理（提前检查，保持"空白优先"）
        high_gaps = [g for g in gaps if g.priority == 'high']

        # v6.0：证据充分性检查（优先于覆盖率达标；EDR 不提前停止）
        if insufficient_topics:
            return True, '', (f'{len(insufficient_topics)} 个子主题证据不足'
                              f'（独立来源 <2）：{"; ".join(insufficient_topics[:3])}')

        # 3. 覆盖率达标（保留）
        if coverage_score >= self.coverage_threshold:
            return False, f'覆盖率已达标（{coverage_score:.0%}）', ''

        # 4. 边际收益递减判断（v5.1 保留 + v6.0 新增 claim 边际率不等价补充）
        if history and hasattr(history, 'reflections') and len(history.reflections) >= 2:
            prev_cov = history.reflections[-2].coverage_score
            curr_cov = history.reflections[-1].coverage_score
            delta = curr_cov - prev_cov
            if delta < 0.05 and coverage_score >= 0.6:
                return False, f'覆盖率边际收益递减（+{delta:.0%}），视为收敛', ''
        # v6.0：新增 claim 边际率 < 0.15 且覆盖率达标 → 收敛（Kimi 式信息增量停止）
        if new_claim_marginal is not None and new_claim_marginal < 0.15 and coverage_score >= 0.6:
            return False, (f'新增 claim 边际收益低（本轮 {new_claim_marginal:.0%}）'
                           f'且覆盖率 {coverage_score:.0%}，视为收敛'), ''

        # 5. 无高优先级空白且覆盖率 >= 0.6 → 停止（v5.1 新增）
        if not high_gaps and coverage_score >= 0.6:
            return False, '无高优先级空白且覆盖率达标', ''

        # 6. 结果太少（保留）
        if results_count < 5:
            return True, '', f'结果数量不足（{results_count} 条），需要继续搜索'

        # 7. 有高优先级空白（保留）
        if high_gaps:
            return True, '', f'存在 {len(high_gaps)} 个高优先级覆盖空白'

        # 8. 无明确空白（保留）
        if not gaps:
            return False, '无覆盖空白', ''

        # 9. 默认继续
        return True, '', f'覆盖率 {coverage_score:.0%} 低于阈值 {self.coverage_threshold:.0%}'

    # ------------------------------------------------------------
    # 改进建议
    # ------------------------------------------------------------

    def _generate_suggestions(
        self,
        coverage_score: float,
        gaps: List[CoverageGap],
        verified_count: int,
        single_count: int,
        contradiction_count: int,
        results: Optional[List[Any]] = None,   # v6.153.0：判通道建议用
    ) -> List[str]:
        """生成改进建议"""
        suggestions = []

        if coverage_score < 0.5:
            suggestions.append('覆盖率较低，建议扩大搜索范围或调整关键词')

        if single_count > verified_count:
            suggestions.append(f'单源结论较多（{single_count} 条），需要寻找更多独立来源进行交叉验证')

        if contradiction_count > 0:
            suggestions.append(f'存在 {contradiction_count} 个矛盾点，需要分析原因并给出平衡的结论')

        # 按优先级排序空白
        high_gaps = [g for g in gaps if g.priority == 'high']
        medium_gaps = [g for g in gaps if g.priority == 'medium']
        if high_gaps:
            suggestions.append(f'优先补充：{", ".join(g.dimension for g in high_gaps[:3])}')
        if medium_gaps:
            suggestions.append(f'建议补充：{", ".join(g.dimension for g in medium_gaps[:3])}')

        # v6.153.0：通道类建议挪到这里（原来当缺口报，会变成 drill 子问题去打空）
        used = self._sources_used(results) if results is not None else set()
        if used and not (used & self.ACADEMIC_SOURCES):
            suggestions.append('未使用学术通道（arxiv/openalex/bing-academic 等）；'
                               '政策法规类可不必，技术类建议补一次')
        if used and not (used & self.COMMUNITY_SOURCES):
            suggestions.append('未使用社区通道（reddit/HN 等）；需要真实使用体验时再补')

        return suggestions

    # ------------------------------------------------------------
    # LLM 反思提示
    # ------------------------------------------------------------

    @staticmethod
    def get_llm_reflect_prompt(
        plan: Any,
        results: List[Any],
        gaps: List[CoverageGap],
        round_num: int,
    ) -> str:
        """生成 LLM 反思的提示词"""
        # 提取计划信息
        topic = getattr(plan, 'topic', '') if plan else ''
        dimensions = getattr(plan, 'dimensions', []) if plan else []

        # 结果摘要
        results_summary = []
        for r in results[:10]:  # 只取前 10 条
            title = r.title if hasattr(r, 'title') else r.get('title', '')
            source = r.source if hasattr(r, 'source') else r.get('source', '')
            results_summary.append(f"- [{source}] {title}")
        results_text = '\n'.join(results_summary)

        # 空白摘要
        gaps_text = '\n'.join(f"- [{g.priority}] {g.dimension}: {g.reason}" for g in gaps)

        return f"""请基于以下信息进行深度调研反思：

调研主题: {topic}
调研维度: {', '.join(dimensions)}
当前轮次: 第 {round_num + 1} 轮

已收集结果（前 10 条）:
{results_text}

覆盖空白:
{gaps_text}

请分析：
1. 已有结果是否充分回答了调研问题？
2. 哪些维度需要更深入的调查？
3. 应该生成哪些新的子问题来 Drill-down？
4. 是否需要使用不同的数据源或搜索策略？

请以 JSON 格式返回：
{{
  "coverage_assessment": "覆盖率评估说明",
  "new_subquestions": ["新子问题1", "新子问题2"],
  "should_drill_down": true/false,
  "reason": "继续或停止的原因",
  "suggestions": ["改进建议1", "改进建议2"]
}}
"""


# ============================================================
# 便捷函数
# ============================================================

def reflect_on_results(
    plan: Any,
    results: List[Any],
    round_num: int = 0,
    verification_result: Optional[Any] = None,
    max_rounds: int = 3,
) -> Reflection:
    """便捷函数：对结果进行反思"""
    reflector = Reflector(max_rounds=max_rounds)
    return reflector.reflect(plan, results, round_num, verification_result)


# ============================================================
# CLI 入口
# ============================================================

def _main():
    """命令行入口"""
    import json

    # 简单测试
    class MockPlan:
        topic = "FastAPI vs Django"
        dimensions = ['性能', '生态', '学习曲线']
        issue_tree = []

    mock_results = [
        type('R', (), {
            'title': 'FastAPI 性能测试',
            'source': 'tavily',
            'content': 'FastAPI 性能比 Flask 快 3 倍',
            'craap_score': {'grade': 'high', 'total': 85},
        })(),
        type('R', (), {
            'title': 'Django 生态成熟',
            'source': 'websearch',
            'content': 'Django 有丰富的第三方包',
            'craap_score': {'grade': 'medium', 'total': 60},
        })(),
    ]

    reflector = Reflector(max_rounds=3)
    reflection = reflector.reflect(MockPlan(), mock_results, 0)
    print(json.dumps(reflection.to_dict(), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    _main()
