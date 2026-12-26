# -*- coding: utf-8 -*-
"""v6.158.17：互补证据不冒充交叉印证——多条 support 锚的是不是同一条原子事实。

外部评审 Q5：「符合申报条件的企业可以获得最高 500 万元补助，申报截止日期为 6 月 30 日」——
来源 A 证明补贴金额、来源 B 证明截止日期，两者挂在同一个 claim 下，系统却把它们
判成「交叉验证」。它们其实是在互补。
本版：claim 能切成 ≥2 条原子片段时，看各来源的 verified support 锚的是不是同一条子句——
全都对不上 → 黄档 + `complementary_only`。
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
CLAIM = '符合申报条件的企业可以获得最高 500 万元补助，申报截止日期为 6 月 30 日'
Q_AMT = '符合申报条件的企业可以获得最高 500 万元补助'
Q_DUE = '申报截止日期为 6 月 30 日'


def _claim(text=CLAIM):
    return {'id': 'c1', 'text': text, 'status': 'pending'}


def _srcs():
    return [
        {'claim_id': 'c1', 'url': U1, 'title': 'A 报道', 'evidence_root_id': 'doc:a'},
        {'claim_id': 'c1', 'url': U2, 'title': 'B 报道', 'evidence_root_id': 'doc:b'},
    ]


def _sup(url, quote):
    return {'type': 'support', 'claim_id': 'c1', 'source_url': url,
            'quote': quote, 'quote_verified': True}


def test_complementary_supports_not_cross():
    row = EG.grade_claim(_claim(), _srcs(),
                         supports=[_sup(U1, Q_AMT), _sup(U2, Q_DUE)])
    assert row['grade'] == 'SINGLE_SOURCE' and row['color'] == 'yellow'
    assert 'complementary_only' in row['missing']


def test_same_clause_supports_still_cross():
    row = EG.grade_claim(_claim(), _srcs(),
                         supports=[_sup(U1, Q_AMT), _sup(U2, Q_AMT)])
    assert row['grade'] == 'CROSS_CORROBORATED' and row['color'] == 'green'


def test_single_clause_claim_unaffected():
    row = EG.grade_claim(_claim('某市对专精特新企业给予一次性奖励'), _srcs(),
                         supports=[_sup(U1, '某市对专精特新企业给予一次性奖励'),
                                   _sup(U2, '某市对专精特新企业给予一次性奖励')])
    assert row['grade'] == 'CROSS_CORROBORATED'


def test_unknown_mapping_does_not_block():
    """一条归属不清（None）不算互补证据——不否定，也不硬判。"""
    row = EG.grade_claim(_claim(), _srcs(),
                         supports=[_sup(U1, Q_AMT), _sup(U2, '完全无关的一段话')])
    assert row['grade'] == 'CROSS_CORROBORATED'


def test_no_supports_legacy_unchanged():
    row = EG.grade_claim(_claim(), _srcs(), supports=None)
    assert row['grade'] == 'CROSS_CORROBORATED'


def test_clause_split():
    parts = EG._claim_clauses(CLAIM)
    assert len(parts) == 2 and parts[0] == Q_AMT and parts[1] == Q_DUE
    # 引号标记去掉再切
    assert EG._claim_clauses('『引号里的话』，另一条足够长的子句') == \
        ['引号里的话', '另一条足够长的子句']
    assert EG._claim_clauses('') == []


def test_support_clause_index():
    clauses = EG._claim_clauses(CLAIM)
    assert EG._support_clause_index(Q_AMT, clauses) == 0
    assert EG._support_clause_index(Q_DUE, clauses) == 1
    assert EG._support_clause_index('完全无关的一段话', clauses) is None


def test_complementary_missing_zh():
    assert '互补' in EG.MISSING_ZH['complementary_only']


def test_grade_all_complementary_row():
    payload = EG.grade_all(
        [_claim()], _srcs(), supports=[_sup(U1, Q_AMT), _sup(U2, Q_DUE)])
    row = payload['claims'][0]
    assert row['grade'] == 'SINGLE_SOURCE' and 'complementary_only' in row['missing']
    assert payload['missing'].get('complementary_only') == 1