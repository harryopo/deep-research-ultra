# -*- coding: utf-8 -*-
"""v6.158.16：evidence_grade 进 support 感知模式——「分别支持该事实」要逐字锚定。

外部评审 7.1：「CROSS_CORROBORATED | 至少存在两份分别支持该事实、且独立性具有积极依据的证据」。
之前 v6.158.12 只修了后半句（独立性），前半句「分别支持」没判据。v6.158.14 落了
support（claim→source→quote→span）记录，这一版把它接进分级：

- `grade_claim(claim, srcs, supports=None)`：`supports is None` → 与旧行为一字不差；
  给了（哪怕空表）→ support 感知模式：CROSS_CORROBORATED 还要求 ≥2 个 confirmed 根源的
  来源各自带一条 quote_verified=True 的 support；不够 → 黄档 + `support_unverified`。
- `grade_all(claims, sources, supports=None)` 按 claim_id 归组传下去；
  support_report / evidence_grade CLI 都把 `led.supports()` 传进来。
"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import evidence_grade as EG        # noqa: E402
import support_report as SR        # noqa: E402
from ledger import ResearchLedger  # noqa: E402

U1 = 'https://www.a-news.com/n/2026/1.html'
U2 = 'https://www.b-daily.com/n/2026/2.html'
QUOTE = '纯电动乘用车补贴标准由每辆1.8万元调整为每辆1.2万元'


def _claim(cid='c1'):
    return {'id': cid, 'text': '某市对专精特新企业给予一次性奖励', 'status': 'pending'}


def _srcs():
    return [
        {'claim_id': 'c1', 'url': U1, 'title': 'A 报道', 'evidence_root_id': 'doc:a'},
        {'claim_id': 'c1', 'url': U2, 'title': 'B 报道', 'evidence_root_id': 'doc:b'},
    ]


def _sup(url, verified=True):
    return {'type': 'support', 'claim_id': 'c1', 'source_url': url,
            'quote': QUOTE, 'quote_verified': verified}


def test_support_mode_requires_anchored_sources():
    row = EG.grade_claim(_claim(), _srcs(), supports=[])
    assert row['grade'] == 'SINGLE_SOURCE' and row['color'] == 'yellow'
    assert 'support_unverified' in row['missing']
    assert '逐字支持' in EG.MISSING_ZH['support_unverified']


def test_support_none_keeps_legacy_behavior():
    row = EG.grade_claim(_claim(), _srcs(), supports=None)
    assert row['grade'] == 'CROSS_CORROBORATED' and row['color'] == 'green'
    assert 'support_unverified' not in row['missing']


def test_one_anchored_source_still_yellow():
    row = EG.grade_claim(_claim(), _srcs(), supports=[_sup(U1)])
    assert row['grade'] == 'SINGLE_SOURCE' and 'support_unverified' in row['missing']


def test_two_anchored_sources_green():
    row = EG.grade_claim(_claim(), _srcs(), supports=[_sup(U1), _sup(U2)])
    assert row['grade'] == 'CROSS_CORROBORATED' and row['color'] == 'green'
    assert row['missing'] == []


def test_unverified_support_not_counted():
    row = EG.grade_claim(_claim(), _srcs(), supports=[_sup(U1), _sup(U2, verified=False)])
    assert row['grade'] == 'SINGLE_SOURCE' and 'support_unverified' in row['missing']


def test_support_for_other_url_ignored():
    row = EG.grade_claim(
        _claim(), _srcs(),
        supports=[_sup(U1), _sup('https://zzz.example.org/x')])
    assert row['grade'] == 'SINGLE_SOURCE'


def test_grade_all_maps_supports_by_claim():
    claims = [_claim('c1'), {**_claim('c2'), 'text': '另一条结论'}]
    sources = _srcs() + [
        {'claim_id': 'c2', 'url': U2, 'title': 'B 报道'}]
    # 不给 supports → 旧行为（c1 仍绿）
    legacy = EG.grade_all(claims, sources)
    assert legacy['claims'][0]['grade'] == 'CROSS_CORROBORATED'
    # 给 supports（空表 → support 模式，c1 掉黄）
    empty = EG.grade_all(claims, sources, supports=[])
    assert empty['claims'][0]['grade'] == 'SINGLE_SOURCE'
    assert empty['missing'].get('support_unverified') == 1
    # 给两条锚定 → c1 回到绿
    ok = EG.grade_all(claims, sources, supports=[_sup(U1), _sup(U2)])
    assert ok['claims'][0]['grade'] == 'CROSS_CORROBORATED'
    assert 'support_unverified' not in ok['missing']


def test_support_report_uses_supports(tmp_path):
    """support_report 把 led.supports() 传进分级：加 support 前黄、加后绿。"""
    raw = tmp_path / 'raw'
    raw.mkdir()
    (raw / 'a-1.txt').write_text(f'公告正文。{QUOTE}。其余说明。', encoding='utf-8')
    led = ResearchLedger(str(tmp_path / 'ledger')).init()
    c = led.add_claim(f'据公告，补贴标准为『{QUOTE}』。')
    led.add_source(c['id'], U1, title='A 报道', evidence_root_id='doc:a')
    led.add_source(c['id'], U2, title='B 报道', evidence_root_id='doc:b')

    before = SR.build(str(led.root))
    assert before['claims'][0]['grade'] == 'SINGLE_SOURCE'
    assert 'support_unverified' in before['claims'][0]['missing']

    led.add_support(c['id'], U1, QUOTE, raw_file=str(raw / 'a-1.txt'), raw_ref='a-1.txt')
    led.add_support(c['id'], U2, QUOTE, raw_file=str(raw / 'a-1.txt'), raw_ref='a-1.txt')
    after = SR.build(str(led.root))
    assert after['claims'][0]['grade'] == 'CROSS_CORROBORATED'
    assert after['colors']['green'] >= 1