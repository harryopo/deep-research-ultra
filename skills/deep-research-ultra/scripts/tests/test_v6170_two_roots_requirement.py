# -*- coding: utf-8 -*-
"""v6.158.9：`two_independent_roots` 需求规则可判了（用叶子的 root_count）。

这条规则在 FULFILLMENT_RULES 里一直列着，但 fulfill_requirement 只认
has_relevant_evidence / any_retrieved，其余一律 `unknown` —— 在 reflect 眼里
`unknown` 永远 != resolved，于是带着这条规则的计划**永远报缺口**（死循环）。
v6.158.0 起叶子上有 `root_count`（与 provenance 同尺：派生根源不计），够判了：
≥2 resolved / 1 partially / 0 unresolved / None unknown（没 URL 判不了，不冒充）。
"""
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

from plan import EvidenceRequirement, ResearchPlan, SubQuestion, fulfill_requirement  # noqa: E402
import reflect as RF                                                                  # noqa: E402
from reflect import Reflector                                                         # noqa: E402

Q = '专精特新 中小企业 — 认定条件'
REQ = EvidenceRequirement(requirement_id='ER-L1-2', leaf_id='L1',
                          fulfillment_rule='two_independent_roots')


def _plan():
    p = ResearchPlan(topic='专精特新 中小企业', dimensions=[],
                     issue_tree=[SubQuestion(id='L1', question=Q, keywords=['认定条件'])])
    p.issue_tree[0].evidence_requirements = [REQ]
    return p


# ---------------------------------------------------------------------------
# 一、规则本身
# ---------------------------------------------------------------------------

def test_two_roots_rule_states_by_root_count():
    assert fulfill_requirement(REQ, roots=None) == 'unknown', '判不了（没 URL）不许写成 unresolved'
    assert fulfill_requirement(REQ, roots=0) == 'unresolved'
    assert fulfill_requirement(REQ, roots=1) == 'partially'
    assert fulfill_requirement(REQ, roots=2) == 'resolved'
    assert fulfill_requirement(REQ, roots=5) == 'resolved'


def test_two_roots_rule_ignores_relevant_count():
    """相关条次再多也不算数：这条规则问的就是「几个独立根源」。"""
    assert fulfill_requirement(REQ, relevant=99, derivative=0, roots=1) == 'partially'
    assert fulfill_requirement(REQ, relevant=0, roots=2) == 'resolved'


def test_requirement_statuses_uses_leaf_root_count():
    leaf = SubQuestion(id='L1', question='认定条件')
    leaf.evidence_requirements = [REQ]
    leaf.root_count = 1
    assert leaf.requirement_statuses()['ER-L1-2'] == 'partially'
    leaf.root_count = 2
    assert leaf.requirement_statuses()['ER-L1-2'] == 'resolved'
    leaf.root_count = None
    assert leaf.requirement_statuses()['ER-L1-2'] == 'unknown'


def test_default_requirement_unchanged():
    """默认需求还是 has_relevant_evidence（1 条相关即满足），不受新规则影响。"""
    leaf = SubQuestion(id='L1', question='认定条件')
    assert leaf.evidence_requirements[0].fulfillment_rule == 'has_relevant_evidence'
    leaf.relevant_count = 1
    assert leaf.requirement_statuses()[leaf.evidence_requirements[0].requirement_id] == 'resolved'


# ---------------------------------------------------------------------------
# 二、reflect 侧：这条规则不再「永远报缺口」
# ---------------------------------------------------------------------------

def test_reflect_reports_gap_when_only_one_root():
    plan = _plan()
    leaf = plan.issue_tree[0]
    leaf.relevant_count = 3
    leaf.root_count = 1
    gaps = Reflector(max_rounds=1)._identify_gaps(plan, [], None)
    assert [g for g in gaps if g.dimension == Q], '只有 1 个独立根源 → 需求未满足，要报缺口'


def test_reflect_no_gap_when_two_roots():
    plan = _plan()
    leaf = plan.issue_tree[0]
    leaf.relevant_count = 3
    leaf.root_count = 2
    gaps = Reflector(max_rounds=1)._identify_gaps(plan, [], None)
    assert not [g for g in gaps if g.dimension == Q], '≥2 个独立根源 → 需求满足，不该再报缺口'


def test_reflect_unknown_root_count_still_reports_gap():
    """root_count=None（没 URL 判不了）→ unknown → 仍报缺口（不冒充满足）。"""
    plan = _plan()
    leaf = plan.issue_tree[0]
    leaf.relevant_count = 3
    leaf.root_count = None
    gaps = Reflector(max_rounds=1)._identify_gaps(plan, [], None)
    assert [g for g in gaps if g.dimension == Q]


def test_fulfill_fallback_without_plan(monkeypatch):
    """plan 不可用时的兜底分支也要认 two_independent_roots（同一判据两处一致）。"""
    monkeypatch.setattr(RF, '_plan_fulfill', None)
    assert RF._fulfill(REQ, 0, 0, None, 0, None) == 'unknown'
    assert RF._fulfill(REQ, 0, 0, None, 0, 1) == 'partially'
    assert RF._fulfill(REQ, 0, 0, None, 0, 2) == 'resolved'