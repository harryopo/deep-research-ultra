# -*- coding: utf-8 -*-
"""v6.158.21：四态证据关系接进 grade_claim 判定路径（外部评审 §7.1/§7.2）。

之前 `has_independent_pair` 只是暴露的接口（v6.158.18），判定路径里没人调它：
confirmed 根源 ≥2 就直接给 CROSS_CORROBORATED 绿。现在 CROSS 多加一道门——
必须存在一对达到 `INDEPENDENT_SUPPORTED` 的来源（同源 / 派生依赖 / UNKNOWN 都不算），
过不了 → 黄 + 新 missing 枚举 `no_independent_pair`。
"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import evidence_grade as EG  # noqa: E402

U1 = 'https://www.a-news.com/n/2026/1.html'
U2 = 'https://www.b-daily.com/n/2026/2.html'
U3 = 'https://www.c-post.com/n/2026/3.html'
BODY = ('本市对首次通过认定的专精特新中小企业给予一次性奖励，奖励标准以正式文件为准，'
        '企业需在每年申报期内提交材料并经审验公示后方可领取。') * 3


def _declared_pair():
    return [{'url': U1, 'title': 'A 报道', 'evidence_root_id': 'doc:a'},
            {'url': U2, 'title': 'B 报道', 'evidence_root_id': 'doc:b'}]


def _cluster_plus_declared():
    """A、B 正文近重复（并成 1 个 confirmed 根源）+ C 声明了另一个根源。

    组级统计：roots=2 / confirmed=2 —— v6.158.20 之前直接判绿。
    逐对四态：A、C 单独成对时 A 没有可信的根源依据（publisher_only）→ UNKNOWN，
    找不到任何一对 INDEPENDENT_SUPPORTED → 现在应降黄。
    """
    return [{'url': U1, 'title': 'A 报道', 'content': BODY},
            {'url': U2, 'title': 'B 报道', 'content': BODY},
            {'url': U3, 'title': 'C 报道', 'evidence_root_id': 'doc:c'}]


def test_missing_enum_registered():
    assert 'no_independent_pair' in EG.MISSING
    assert 'no_independent_pair' in EG.MISSING_ZH


def test_declared_pair_still_cross():
    """两个各自声明了不同根源的来源 → 仍判绿（守门不能变成门本身）。"""
    r = EG.grade_claim({'id': 'c1', 'text': '补贴标准'}, _declared_pair())
    assert r['grade'] == 'CROSS_CORROBORATED', r
    assert r['missing'] == []


def test_cluster_plus_declared_downgraded_by_pair_gate():
    srcs = _cluster_plus_declared()
    st = EG._roots_stats(srcs)
    assert st['roots'] == 2 and st['confirmed_roots'] == 2, st  # 组级统计确实够绿
    assert EG.has_independent_pair({'id': 'c1', 'text': 'x'}, srcs)['found'] is False
    r = EG.grade_claim({'id': 'c1', 'text': '补贴标准'}, srcs)
    assert r['grade'] == 'SINGLE_SOURCE', r
    assert r['color'] == 'yellow'
    assert 'no_independent_pair' in r['missing'], r['missing']


def test_support_mode_pair_gate_passes_with_anchored_declared_sources():
    """support 感知模式：两个 declared 根源各带逐字 support → 仍能拿绿。"""
    claim = {'id': 'c1', 'text': '补贴标准为二十万元'}
    sups = [{'type': 'support', 'claim_id': 'c1', 'source_url': U1,
             'quote': '补贴标准为二十万元', 'quote_verified': True},
            {'type': 'support', 'claim_id': 'c1', 'source_url': U2,
             'quote': '补贴标准为二十万元', 'quote_verified': True}]
    r = EG.grade_claim(claim, _declared_pair(), supports=sups)
    assert r['grade'] == 'CROSS_CORROBORATED', r


def test_grade_all_reports_new_missing():
    claims = [{'id': 'c1', 'text': '补贴标准', 'status': 'verified'}]
    srcs = [dict(s, claim_id='c1') for s in _cluster_plus_declared()]
    out = EG.grade_all(claims, srcs)
    assert out['missing'].get('no_independent_pair') == 1, out['missing']
    assert out['counts']['CROSS_CORROBORATED'] == 0