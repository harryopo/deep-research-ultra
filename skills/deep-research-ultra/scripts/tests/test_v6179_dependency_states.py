# -*- coding: utf-8 -*-
"""v6.158.18：四态证据关系 + has_independent_pair（外部评审 §4.2 / §7.2）。

外部评审：「没有发现同源证据，不能自动升级为已经确认独立」→ 四态：
SHARED_ORIGIN / LIKELY_DEPENDENT / INDEPENDENT_SUPPORTED / UNKNOWN；
以及 §7.2 的最小实现——判断是否存在一对「独立性有依据」的支持材料。
"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import evidence_grade as EG  # noqa: E402
import provenance as PV       # noqa: E402

U1 = 'https://www.a-news.com/n/2026/1.html'
U2 = 'https://www.b-daily.com/n/2026/2.html'
BODY = ('本市对首次通过认定的专精特新中小企业给予一次性奖励，奖励标准以正式文件为准，'
        '企业需在每年申报期内提交材料并经审验公示后方可领取。') * 3


def _declared():
    return [{'url': U1, 'title': 'A 报道', 'evidence_root_id': 'doc:a'},
            {'url': U2, 'title': 'B 报道', 'evidence_root_id': 'doc:b'}]


def _bare():
    return [{'url': U1, 'title': 'A 报道'}, {'url': U2, 'title': 'B 报道'}]


def _sup(url):
    return {'type': 'support', 'claim_id': 'c1', 'source_url': url,
            'quote': '补贴标准', 'quote_verified': True}


def test_dependency_states_known():
    assert PV.DEPENDENCY_STATES == ('SHARED_ORIGIN', 'LIKELY_DEPENDENT',
                                    'INDEPENDENT_SUPPORTED', 'UNKNOWN')


def test_declared_distinct_roots_independent_supported():
    a, b = _declared()
    assert PV.dependency_relation(a, b) == 'INDEPENDENT_SUPPORTED'


def test_bare_domains_unknown_not_independent():
    a, b = _bare()
    assert PV.dependency_relation(a, b) == 'UNKNOWN'


def test_same_body_shared_origin():
    a = {'url': U1, 'title': 'A 报道', 'content': BODY}
    b = {'url': U2, 'title': 'B 报道', 'content': BODY}
    assert PV.dependency_relation(a, b) == 'SHARED_ORIGIN'


def test_commentary_is_likely_dependent():
    a = {'url': U1, 'title': '一文读懂新能源汽车补贴新政'}
    b = {'url': U2, 'title': 'B 报道', 'evidence_root_id': 'doc:b'}
    assert PV.dependency_relation(a, b) == 'LIKELY_DEPENDENT'


def test_same_publisher_shared_origin():
    a = {'url': U1, 'title': 'A 报道'}
    b = {'url': 'https://www.a-news.com/n/2026/99.html', 'title': 'A 另一篇'}
    assert PV.dependency_relation(a, b) == 'SHARED_ORIGIN'


def test_has_independent_pair_declared():
    got = EG.has_independent_pair({'id': 'c1', 'text': 'x'}, _declared())
    assert got['found'] is True and got['relation'] == 'INDEPENDENT_SUPPORTED'
    assert got['pair'] == [U1, U2]


def test_has_independent_pair_bare_is_false():
    got = EG.has_independent_pair({'id': 'c1', 'text': 'x'}, _bare())
    assert got['found'] is False and got['pair'] is None


def test_has_independent_pair_respects_support_anchors():
    claim = {'id': 'c1', 'text': 'x'}
    one = EG.has_independent_pair(claim, _declared(), supports=[_sup(U1)])
    assert one['found'] is False
    both = EG.has_independent_pair(claim, _declared(), supports=[_sup(U1), _sup(U2)])
    assert both['found'] is True


def test_has_independent_pair_shared_body_is_false():
    srcs = [{'url': U1, 'title': 'A 报道', 'content': BODY},
            {'url': U2, 'title': 'B 报道', 'content': BODY}]
    got = EG.has_independent_pair({'id': 'c1', 'text': 'x'}, srcs)
    assert got['found'] is False