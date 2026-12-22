# -*- coding: utf-8 -*-
"""v6.158.11：四条 claim 级需求判据可判了（any_claim / verified_claim /
verified_claim_with_number / primary_claim）。

FULFILLMENT_RULES 里这四条一直列着，但 fulfill_requirement 一律返回 unknown——
卡点是「账本 claim 没有 leaf_id」。这一版把链打通：

- ledger.add_claim(leaf_id=) / `add-claim --leaf-id` / merge 透传（顺带 claim_type，
  merge 之前也把 claim_type 丢了）
- reflect._claim_counts_by_leaf：账本按 leaf_id 汇总成
  {'total','verified','verified_with_number','primary'}
- plan.fulfill_requirement(..., claims=…)：四条判据可判；claims=None（没给账本）仍 unknown
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from plan import (EvidenceRequirement, ResearchPlan, SubQuestion,  # noqa: E402
                  fulfill_requirement)
import reflect as RF                                              # noqa: E402
from reflect import Reflector                                     # noqa: E402
import ledger as LG                                               # noqa: E402
from ledger import ResearchLedger                                 # noqa: E402

Q = '专精特新 中小企业 — 认定条件'


def _req(rule):
    return EvidenceRequirement(requirement_id='ER-L1-1', leaf_id='L1',
                               fulfillment_rule=rule, priority='critical')


def _plan(rule='any_claim'):
    p = ResearchPlan(topic='专精特新 中小企业', dimensions=[],
                     issue_tree=[SubQuestion(id='L1', question=Q, keywords=['认定条件'])])
    p.issue_tree[0].evidence_requirements = [_req(rule)]
    return p


def _led(tmp_path):
    return ResearchLedger(str(tmp_path / 'ledger')).init()


# ---------------------------------------------------------------------------
# 一、账本侧：leaf_id 落盘 / CLI / merge 透传
# ---------------------------------------------------------------------------

def test_add_claim_stores_leaf_id_only_when_given(tmp_path):
    led = _led(tmp_path)
    a = led.add_claim('认定条件写明研发费用占比不低于 3%', leaf_id='L1')
    b = led.add_claim('没标归属的 claim')
    assert a.get('leaf_id') == 'L1'
    assert 'leaf_id' not in b, '没给 leaf_id 就不该写字段（与 claim_type 同规）'


def test_add_claim_cli_accepts_leaf_id_and_claim_type(tmp_path):
    led_dir = tmp_path / 'ledger'
    ResearchLedger(str(led_dir)).init()
    rc = LG._main(['add-claim', '--ledger', str(led_dir),
                   '--text', '认定条件写明研发费用占比不低于 3%',
                   '--leaf-id', 'L1', '--claim-type', 'policy_rule'])
    assert rc == 0
    back = ResearchLedger(str(led_dir)).claims()[0]
    assert back.get('leaf_id') == 'L1'
    assert back.get('claim_type') == 'policy_rule'


def test_merge_passes_leaf_id_and_claim_type(tmp_path):
    """分片里的 leaf_id / claim_type 要一路带进账本（之前 merge 两个都丢）。"""
    led = _led(tmp_path)
    shard = tmp_path / 'shards'
    shard.mkdir()
    (shard / 's.json').write_text(json.dumps({
        'claims': [{'id': 'c1', 'text': '认定条件：研发费用占比不低于 3%', 'topic': 't',
                    'leaf_id': 'L1', 'claim_type': 'policy_rule'}],
    }, ensure_ascii=False), encoding='utf-8')
    led.merge(str(shard))
    c = led.claims()[0]
    assert c.get('leaf_id') == 'L1'
    assert c.get('claim_type') == 'policy_rule'


# ---------------------------------------------------------------------------
# 二、规则本身（与 v6.158.9 的 two_independent_roots 同一张状态表）
# ---------------------------------------------------------------------------

def test_any_claim_rule():
    req = _req('any_claim')
    assert fulfill_requirement(req, claims=None) == 'unknown'
    assert fulfill_requirement(req, claims={'total': 0}) == 'unresolved'
    assert fulfill_requirement(req, claims={'total': 2}) == 'resolved'


def test_verified_claim_rule_states():
    req = _req('verified_claim')
    assert fulfill_requirement(req, claims=None) == 'unknown'
    assert fulfill_requirement(req, claims={'total': 0}) == 'unresolved'
    assert fulfill_requirement(req, claims={'total': 2, 'verified': 0}) == 'partially'
    assert fulfill_requirement(req, claims={'total': 2, 'verified': 1}) == 'resolved'


def test_verified_claim_with_number_rule():
    req = _req('verified_claim_with_number')
    assert fulfill_requirement(
        req, claims={'total': 2, 'verified': 2, 'verified_with_number': 0}) == 'partially'
    assert fulfill_requirement(
        req, claims={'total': 2, 'verified': 2, 'verified_with_number': 1}) == 'resolved'


def test_primary_claim_rule():
    req = _req('primary_claim')
    assert fulfill_requirement(req, claims={'total': 1}) == 'partially'
    assert fulfill_requirement(req, claims={'total': 1, 'primary': 1}) == 'resolved'


def test_requirement_statuses_accepts_claims():
    leaf = SubQuestion(id='L1', question='认定条件')
    leaf.evidence_requirements = [_req('verified_claim')]
    assert leaf.requirement_statuses()['ER-L1-1'] == 'unknown'
    assert leaf.requirement_statuses({'total': 1, 'verified': 1})['ER-L1-1'] == 'resolved'


# ---------------------------------------------------------------------------
# 三、reflect 侧：账本进 _identify_gaps，claim 级规则不再恒 unknown
# ---------------------------------------------------------------------------

def test_identify_gaps_uses_ledger_claims(tmp_path):
    led = _led(tmp_path)
    c = led.add_claim('认定条件写明研发费用占比不低于 3%', leaf_id='L1')
    plan = _plan('verified_claim')
    gaps = Reflector(max_rounds=1)._identify_gaps(plan, [], None, ledger=led)
    assert [g for g in gaps if g.dimension == Q], 'pending claim 不算 verified → 要报缺口'
    led.set_status([c['id']], 'verified')
    gaps = Reflector(max_rounds=1)._identify_gaps(plan, [], None, ledger=led)
    assert not [g for g in gaps if g.dimension == Q], 'verified claim 已存在 → 不该再报缺口'


def test_identify_gaps_without_ledger_stays_unknown():
    """不传账本 → claims=None → unknown → 仍报缺口（不冒充满足）。"""
    plan = _plan('any_claim')
    gaps = Reflector(max_rounds=1)._identify_gaps(plan, [], None)
    assert [g for g in gaps if g.dimension == Q]


def test_claim_without_leaf_id_does_not_close_gap(tmp_path):
    led = _led(tmp_path)
    led.add_claim('没标 leaf_id 的 verified claim', status='verified')
    plan = _plan('verified_claim')
    gaps = Reflector(max_rounds=1)._identify_gaps(plan, [], None, ledger=led)
    assert [g for g in gaps if g.dimension == Q], '没标 leaf_id 的 claim 不归任何叶子'


def test_claim_counts_by_leaf():
    class _L:
        def claims(self):
            return [
                {'leaf_id': 'L1', 'status': 'verified', 'text': '补贴每辆 1.2 万元'},
                {'leaf_id': 'L1', 'status': 'pending', 'text': '尚未核实'},
                {'leaf_id': 'L2', 'status': 'verified', 'text': '无数字结论',
                 'evidence_tier': 'B'},
                {'status': 'verified', 'text': '没 leaf_id'},
            ]

    d = RF._claim_counts_by_leaf(_L())
    assert d['L1'] == {'total': 2, 'verified': 1, 'verified_with_number': 1,
                       'primary': 0}
    assert d['L2'] == {'total': 1, 'verified': 1, 'verified_with_number': 0,
                       'primary': 1}
    assert 'L3' not in d


def test_fulfill_fallback_without_plan(monkeypatch):
    """plan 不可用时的兜底分支也要认 claim 级规则（同一判据两处一致）。"""
    monkeypatch.setattr(RF, '_plan_fulfill', None)
    req = _req('verified_claim')
    assert RF._fulfill(req, 0, 0, None, 0, None, None) == 'unknown'
    assert RF._fulfill(req, 0, 0, None, 0, None, {'total': 1, 'verified': 0}) == 'partially'
    assert RF._fulfill(req, 0, 0, None, 0, None, {'total': 1, 'verified': 1}) == 'resolved'
    assert RF._fulfill(req, 0, 0, None, 0, None, {'total': 0}) == 'unresolved'