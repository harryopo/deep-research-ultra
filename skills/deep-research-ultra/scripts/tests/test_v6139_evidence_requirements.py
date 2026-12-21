# -*- coding: utf-8 -*-
"""v6.139：证据需求（ER）+ 三档计数 + 真实缺口。

## 这一版修的是什么

B1：`SubQuestion.findings_count` 声明为 0、全仓无赋值语句，而
`reflect._identify_gaps` 拿它判"证据是否不足"（阈值 3）——**每个叶子恒报
"证据不足 0 条"**，`--reflect-rounds N` 只是在同一个假缺口上重算 N 次。

补上赋值只解决一半：把"捞到 20 条"当成"够回答了"，等于把「恒 0」换成「恒够」。
所以三条纪律分别由下面这些断言钉住：

1. 捞到 ≠ 相关（`retrieved_count` / `relevant_count` 分开）
2. 判不出来 ≠ 不相关（`capped` 单列，不去关闭缺口）
3. 判不了的判据写 `unknown`，不冒充 `resolved`
"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

from attribution import attribute, apply_counts, leaf_anchors
from plan import (EvidenceRequirement, ResearchPlan, SubQuestion,
                  fulfill_requirement)
from reflect import Reflector

LEAF_Q = '储能电芯 — 产能与出货量'


def _plan() -> ResearchPlan:
    leaf = SubQuestion(id='L1', question=LEAF_Q, keywords=['产能', '出货量'])
    return ResearchPlan(topic='储能电芯', dimensions=['产能', '出货量'],
                        issue_tree=[leaf])


def _res(title: str, content: str = '', relevance: float = 80.0,
         capped: bool = False, query: str = '') -> dict:
    return {
        'title': title,
        'content': content,
        'query': query,
        'craap_score': {'relevance': relevance, 'relevance_capped': capped},
    }


def _off_topic(n: int) -> list:
    """n 条"词面命中但跑题"的结果：标题里有锚词，相关性很低。

    这才是真实的失败形态：搜索引擎按关键词把"产能过剩的钢铁行业"这种页面
    也捞回来了，词面命中所以归属得上，但它答的不是储能电芯的问题。
    改 fixture 时别把锚词拿掉——那样就退化成"完全无关"，
    量到的是归属为空，而不是"捞到了但不够"。
    """
    return [_res(f'产能过剩行业观察 {i}', '产能 出货量 无关内容', relevance=5.0)
            for i in range(n)]


def _on_topic(n: int) -> list:
    return [_res(f'储能电芯产能与出货量年报 {i}', '产能 出货量 数据',
                 relevance=85.0) for i in range(n)]


# ---------------------------------------------------------------------------
# 一、捞到 ≠ 相关
# ---------------------------------------------------------------------------

def test_off_topic_results_alone_do_not_close_the_gap():
    """20 条跑题结果**不许**关闭缺口——这是本版的核心断言。

    改之前：这条会 pass（因为 findings_count 恒 0，缺口永远在，但原因是错的——
    它对**任何**输入都报缺口，等于没有信号）。改之后：retrieved 有 20 条、
    relevant 是 0，缺口仍在，理由是"一条相关的都没有"而不是"恒 0"。
    """
    plan = _plan()
    results = _off_topic(20)
    att = attribute(plan, results, min_relevance=50)
    counts = att.per_leaf['L1']
    assert counts.retrieved_count >= 20, '词面归属应当宽松：先承认"捞到了"'
    assert counts.relevant_count == 0, f'跑题的一条都不该算相关，实得 {counts.relevant_count}'
    assert apply_counts(plan, att) == ['L1'], '一条相关的都没有，必须是缺口'


def test_single_relevant_source_closes_the_gap():
    """**1 条**相关就够关闭缺口（v6.149.1 改的口径）。

    这是把轴分开的那一刀：归属层只回答"有没有证据"，1 条就是有。
    "只有 1 个根源够不够硬"是 evidence_grade 的事（它会标 single_source），
    不是这里的条数闸门能替代的——同一份文件被三个站转载也是 3 条、1 个根源。
    实测依据见 docs/dev/2026-12-15-判据错位实测-字段槽与关闭约束.md（D19 一条即够）。
    """
    plan = _plan()
    att = attribute(plan, _off_topic(20) + _on_topic(1), min_relevance=50)
    assert att.per_leaf['L1'].relevant_count == 1
    assert apply_counts(plan, att) == [], '1 条相关就是有证据，不许再报缺口'


def test_more_relevant_results_still_close_the_gap():
    """3 条相关结果 → 缺口依然关闭（多条不改变"有"，只改变"厚"）。"""
    plan = _plan()
    att = attribute(plan, _off_topic(10) + _on_topic(3), min_relevance=50)
    assert att.per_leaf['L1'].relevant_count == 3
    assert apply_counts(plan, att) == []


def test_findings_count_gets_a_real_value():
    """B1 回归：findings_count 必须被真正赋值，且口径是"相关条数"。"""
    plan = _plan()
    leaf = plan.issue_tree[0]
    assert leaf.findings_count == 0, '初始应为 0'
    att = attribute(plan, _off_topic(5) + _on_topic(2), min_relevance=50)
    apply_counts(plan, att)
    assert leaf.findings_count == 2, f'应等于 relevant_count，实得 {leaf.findings_count}'
    assert leaf.findings_count != leaf.retrieved_count, \
        '口径必须与 retrieved 分开，否则跑题结果能关闭缺口'


# ---------------------------------------------------------------------------
# 二、判不出来 ≠ 不相关
# ---------------------------------------------------------------------------

def test_capped_relevance_is_unjudgeable_not_relevant():
    """相关性判定失效（capped）时既不算相关也不算不相关，单列。

    这是 v6.63「不可判定时不装懂」在归属层的延伸：中文查询 × 英文语料时
    relevance 恒 0 且 capped=True，若把它当"不相关"，跨语言调研会被判成
    全部跑题而用户完全看不出原因。
    """
    plan = _plan()
    capped = [_res('储能电芯 产能 capacity shipment', '产能 出货量 capacity',
                   relevance=0.0, capped=True) for _ in range(5)]
    att = attribute(plan, capped, min_relevance=50)
    c = att.per_leaf['L1']
    assert c.unjudgeable_count == 5
    assert c.relevant_count == 0
    assert apply_counts(plan, att) == ['L1'], '判不了不能当满足'


# ---------------------------------------------------------------------------
# 三、不硬塞
# ---------------------------------------------------------------------------

def test_unattributed_results_are_not_forced_into_a_leaf():
    """一个锚词都没命中的结果不归属任何叶子，计入 unattributed。"""
    plan = _plan()
    results = [_res('今天天气不错', '适合出行', relevance=80.0) for _ in range(4)]
    att = attribute(plan, results, min_relevance=50)
    assert att.unattributed == 4
    assert att.per_leaf['L1'].retrieved_count == 0
    assert att.per_leaf['L1'].relevant_count == 0, '不归属的结果不许当成该叶子的证据'


def test_topic_word_alone_does_not_count_as_anchor():
    """主题词对所有叶子都命中，不能当锚词（否则命中数变常数、没有区分力）。"""
    anchors = leaf_anchors(SubQuestion(id='L1', question='储能电芯 — 产能'), '储能电芯')
    assert '储能电芯' not in anchors, f'主题词应被剔除，实得 {anchors}'
    assert any('产能' in a for a in anchors)


def test_query_signal_attributes_without_anchor_hit():
    """结果自报的 query 命中叶子查询集 → 强信号归属，不依赖标题词面。"""
    plan = _plan()
    r = _res('Annual Report 2026', 'capacity and shipment data', relevance=90.0,
             query=LEAF_Q)
    att = attribute(plan, [r], min_relevance=50)
    assert att.per_leaf['L1'].retrieved_count == 1
    assert att.per_leaf['L1'].relevant_count == 1


# ---------------------------------------------------------------------------
# 四、判据写 unknown，不冒充 resolved
# ---------------------------------------------------------------------------

def test_claim_level_rule_is_unknown_not_resolved():
    """要账本 claim 才能判的需求：本版一律 unknown。

    账本 claim 目前没有 leaf_id，任何"已满足"都是猜。写 resolved 的后果是
    覆盖率凭空变高，而报告里一条支撑证据都没有。
    """
    req = EvidenceRequirement(requirement_id='ER-x', leaf_id='L1',
                              fulfillment_rule='verified_claim')
    assert fulfill_requirement(req, retrieved=99, relevant=99, supported=None) == 'unknown'
    assert fulfill_requirement(req, retrieved=99, relevant=99, supported=0) == 'unknown'


def test_default_requirement_is_computable_now():
    """默认需求用可判的判据（相关证据够数），不是永远 unknown。"""
    plan = _plan()
    leaf = plan.issue_tree[0]
    assert len(leaf.evidence_requirements) == 1
    req = leaf.evidence_requirements[0]
    assert req.priority == 'critical' and req.fulfillment_rule == 'has_relevant_evidence'
    assert fulfill_requirement(req, retrieved=5, relevant=3) == 'resolved'
    assert fulfill_requirement(req, retrieved=5, relevant=1) == 'resolved', \
        'v6.149.1：1 条相关就是有证据，不再压成 partially'
    assert fulfill_requirement(req, retrieved=5, relevant=0) == 'unresolved'


def test_min_evidence_is_still_a_knob_not_a_hardcode():
    """默认值改了，但**能力没砍**：显式要 3 条时照样按 3 条判。

    这条是给"以后想收紧"留的路——把闸门从 3 挪到 1 是换默认，不是删功能。
    真正的区别在理由：默认值 1 是因为"条数不度量够不够"，而不是因为"多源不重要"。
    """
    strict = EvidenceRequirement(requirement_id='ER-y', leaf_id='L1',
                                 fulfillment_rule='has_relevant_evidence',
                                 min_evidence=3)
    assert fulfill_requirement(strict, retrieved=9, relevant=1) == 'partially'
    assert fulfill_requirement(strict, retrieved=9, relevant=3) == 'resolved'


# ---------------------------------------------------------------------------
# 五、reflect 侧接线
# ---------------------------------------------------------------------------

def test_reflect_gap_reason_separates_retrieved_and_relevant():
    """缺口理由必须把"捞到几条"和"相关几条"分开写。

    只写一个数的话，读的人分不清是"搜不到"还是"搜到了全是跑题的"，
    而这两种情况的下一步动作完全不同（换引擎 vs 换查询词）。

    取样说明（v6.149.1）：默认口径下"1 条相关"已经满足需求，不再报缺口，
    所以要测"理由怎么写"必须制造真缺口——这里显式把该叶子的需求收紧到 3 条。
    这也顺带证明门槛还是个旋钮（见 test_min_evidence_is_still_a_knob_not_a_hardcode）。
    """
    plan = _plan()
    plan.issue_tree[0].evidence_requirements[0].min_evidence = 3
    results = _off_topic(12) + _on_topic(1)
    att = attribute(plan, results, min_relevance=50)
    apply_counts(plan, att)
    gaps = Reflector(max_rounds=1)._identify_gaps(plan, results, None)
    leaf_gaps = [g for g in gaps if g.dimension == LEAF_Q]
    assert leaf_gaps, '缺口应当被识别出来'
    reason = leaf_gaps[0].reason
    assert '相关' in reason and ('捞到' in reason or '需求' in reason), reason


def test_reflect_does_not_report_gap_when_one_relevant_result_exists():
    """默认口径：1 条相关就够，reflect 不许再为同一件事报缺口（v6.149.1）。

    这是"别再为同一件事凑条数"的直接断言。原来 1 条相关只会判 partially，
    reflect 照样报缺口 → 补救轮白跑，正是用户说的"要多次调研才知道"。
    深度不靠这道闸门守：叶子覆盖、轮次上限、相关性线都还在。
    """
    plan = _plan()
    results = _off_topic(12) + _on_topic(1)
    apply_counts(plan, attribute(plan, results, min_relevance=50))
    gaps = Reflector(max_rounds=1)._identify_gaps(plan, results, None)
    assert not [g for g in gaps if g.dimension == LEAF_Q], '1 条相关就该收工'


def test_reflect_marks_open_requirement_gap_as_high_priority():
    """critical 需求未关闭时优先级是 high（不是一律 medium）。"""
    plan = _plan()
    results = _off_topic(6)
    apply_counts(plan, attribute(plan, results, min_relevance=50))
    gaps = Reflector(max_rounds=1)._identify_gaps(plan, results, None)
    leaf_gaps = [g for g in gaps if g.dimension == LEAF_Q]
    assert leaf_gaps and leaf_gaps[0].priority == 'high', leaf_gaps[:1]


def test_legacy_plan_without_requirements_falls_back_to_count():
    """老计划（鸭子类型里没有 evidence_requirements）退回计数判据，不崩。"""

    class LegacyLeaf:
        id = 'L0'
        question = '老问题'
        keywords = []
        findings_count = 0
        children = []

    class LegacyPlan:
        dimensions = []
        issue_tree = [LegacyLeaf()]

    gaps = Reflector(max_rounds=1)._identify_gaps(LegacyPlan(), [], None)
    assert [g for g in gaps if g.dimension == '老问题']


# ---------------------------------------------------------------------------
# 六、序列化往返
# ---------------------------------------------------------------------------

def test_plan_roundtrip_restores_requirement_objects():
    """to_dict → from_dict 后需求必须还原成对象。

    还原成 dict 的话 `requirement_statuses()` 会在 dict 上取 `.fulfillment_rule`
    直接 AttributeError —— 而空需求的老计划读回完全看不出来。
    """
    plan = _plan()
    plan.issue_tree[0].evidence_requirements.append(
        EvidenceRequirement(requirement_id='ER-L1-2', leaf_id='L1',
                            fulfillment_rule='two_independent_roots'))
    back = ResearchPlan.from_dict(plan.to_dict())
    leaf = back.issue_tree[0]
    assert all(isinstance(r, EvidenceRequirement) for r in leaf.evidence_requirements)
    assert len(leaf.evidence_requirements) == 2, '手写的需求不能被默认需求覆盖'
    statuses = leaf.requirement_statuses()
    assert statuses['ER-L1-2'] == 'unknown'
