# -*- coding: utf-8 -*-
"""v6.158.13：validate 的独立来源判定与 evidence_grade 同一把尺（外部评审八条不变量第 8 条）。

## 为什么
v6.158.12 把 evidence_grade 的 CROSS_CORROBORATED 收紧为「confirmed 根源 ≥2」（assumed
的 publisher_only 不算），但 `validate_report._weak_verified_ids` 还在用
`effective_independent_count`（文档级 roots，含 assumed）——于是两套口径：
三色分级说「黄：独立性未确认」，发布校验照样放行 verified。

## 改法
- `provenance.independence_verdict(sources, need=2)`：统一的裁决结构
  （roots / confirmed_roots / sufficient）。
- `evidence_grade._roots_stats` 走它；`validate_report._confirmed_independent_count` 走它，
  `_weak_verified_ids` 改判 confirmed 根源（原 `_effective_independent_count` 保留作兼容口径）。

## 顺带改的夹具（按新语义）
- test_v6138 的 clean 夹具、test_v76 的「两源互证」夹具：两个裸域名不再是独立依据，
  改成给了真正的独立依据（显式 evidence_root_id / 出处声明）；bench `_build_ledger` 透传这两个字段。
"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import evidence_grade as EG       # noqa: E402
import provenance as PV            # noqa: E402
import validate_report as VR       # noqa: E402
from ledger import ResearchLedger  # noqa: E402

U1 = 'https://www.a-news.com/n/2026/1.html'
U2 = 'https://www.b-daily.com/n/2026/2.html'


def _verdict_two_domains():
    return PV.independence_verdict([
        {'url': U1, 'title': 'A 报道'},
        {'url': U2, 'title': 'B 报道'},
    ])


def _verdict_declared():
    return PV.independence_verdict([
        {'url': U1, 'title': 'A 报道', 'evidence_root_id': 'doc:a'},
        {'url': U2, 'title': 'B 报道', 'evidence_root_id': 'doc:b'},
    ])


def test_independence_verdict_two_domains_not_sufficient():
    v = _verdict_two_domains()
    assert v['roots'] == 2 and v['confirmed_roots'] == 0
    assert v['sufficient'] is False and v['need'] == 2
    assert '独立性' in v['why'] or '依据' in v['why']


def test_independence_verdict_confirmed_roots_sufficient():
    v = _verdict_declared()
    assert v['roots'] == 2 and v['confirmed_roots'] == 2
    assert v['sufficient'] is True


def test_independence_verdict_need_is_configurable():
    v = PV.independence_verdict([
        {'url': U1, 'title': 'A 报道', 'evidence_root_id': 'doc:a'}], need=1)
    assert v['sufficient'] is True
    v2 = PV.independence_verdict([
        {'url': U1, 'title': 'A 报道', 'evidence_root_id': 'doc:a'}], need=2)
    assert v2['sufficient'] is False


def _ledger(tmp_path, declared=False, content=''):
    led = ResearchLedger(str(tmp_path / 'ledger')).init()
    c = led.add_claim('某结论需要两源互证', status='verified')
    kw = {'title': 'A 报道'}
    if declared:
        kw['evidence_root_id'] = 'doc:a'
    led.add_source(c['id'], U1, **kw)
    kw2 = {'title': 'B 报道'}
    if declared:
        kw2['evidence_root_id'] = 'doc:b'
    if content:
        kw['content'] = kw2['content'] = content
    led.add_source(c['id'], U2, **kw2)
    return led, c


def test_weak_verified_ids_requires_confirmed_roots(tmp_path):
    """两个裸域名（assumed）不再够「verified 的独立来源」——与分级同口径。"""
    led, c = _ledger(tmp_path)
    assert VR._weak_verified_ids(led.claims(), led.sources()) == [c['id']]


def test_weak_verified_ids_clears_with_declared_roots(tmp_path):
    led, c = _ledger(tmp_path, declared=True)
    assert VR._weak_verified_ids(led.claims(), led.sources()) == []


def test_grade_and_gate_agree_on_two_domains(tmp_path):
    """同一份来源：evidence_grade 判黄（independence_unknown）⇔ 校验门判 weak。"""
    led, c = _ledger(tmp_path)
    row = EG.grade_claim(led.claims()[0], led.sources())
    assert row['grade'] == 'SINGLE_SOURCE' and 'independence_unknown' in row['missing']
    assert VR._weak_verified_ids(led.claims(), led.sources()) == [c['id']]


def test_grade_and_gate_agree_on_declared_roots(tmp_path):
    led, c = _ledger(tmp_path, declared=True)
    row = EG.grade_claim(led.claims()[0], led.sources())
    assert row['grade'] == 'CROSS_CORROBORATED' and row['color'] == 'green'
    assert VR._weak_verified_ids(led.claims(), led.sources()) == []


def test_confirmed_count_matches_verdict():
    srcs = [{'url': U1, 'title': 'A'}, {'url': U2, 'title': 'B'}]
    assert VR._confirmed_independent_count(srcs) == \
        PV.independence_verdict(srcs)['confirmed_roots'] == 0
    srcs2 = [{'url': U1, 'title': 'A', 'evidence_root_id': 'doc:a'},
             {'url': U2, 'title': 'B', 'evidence_root_id': 'doc:b'}]
    assert VR._confirmed_independent_count(srcs2) == \
        PV.independence_verdict(srcs2)['confirmed_roots'] == 2


def test_old_effective_count_kept_for_backcompat():
    """`_effective_independent_count` 保留（老口径核验用），与新口径在裸域名上确实不同。"""
    srcs = [{'url': U1, 'title': 'A'}, {'url': U2, 'title': 'B'}]
    assert VR._effective_independent_count(srcs) == 2        # 文档级 roots（含 assumed）
    assert VR._confirmed_independent_count(srcs) == 0         # confirmed