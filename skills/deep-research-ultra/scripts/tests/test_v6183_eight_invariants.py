# -*- coding: utf-8 -*-
"""v6.158.22：外部评审 §12「八条不变量」汇总回归集（一条不变量一个测试）。

评审原话：「这八条应当优先进入现有回归测试体系。」
各条此前散在 v6.158.12–21 的分项测试里；本文件把它们收在一处，
以后改判定器时先看这八条有没有被碰红。
"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import evidence_grade as EG       # noqa: E402
import provenance as PV           # noqa: E402
import validate_report as VR      # noqa: E402
import verify_quotes as VQ        # noqa: E402
from ledger import ResearchLedger  # noqa: E402

U1 = 'https://www.a-news.com/n/2026/1.html'
U2 = 'https://www.b-daily.com/n/2026/2.html'
BODY = ('本市对首次通过认定的专精特新中小企业给予一次性奖励，奖励标准以正式文件为准，'
        '企业需在每年申报期内提交材料并经审验公示后方可领取。') * 3
BODY2 = ('本报讯 记者从省财政厅获悉，今年一季度全省一般公共预算收入同比增长，'
         '其中税收收入占比提高，重点领域支出保障有力。') * 3


def test_inv1_inferred_root_does_not_become_declared_on_roundtrip(tmp_path):
    """① 推断不能因为写入账本就变成声明。"""
    led = ResearchLedger(str(tmp_path / 'ledger')).init()
    c = led.add_claim('某市对专精特新企业给予一次性奖励')
    led.add_source(c['id'], U1, title='A 报道')
    led.add_source(c['id'], U2, title='B 报道')
    srcs = led.sources()
    assert [s.get('root_basis') for s in srcs] == ['publisher_only', 'publisher_only']
    st = PV.independent_roots(srcs)
    assert st['confirmed_roots'] == 0, '推断的根源回读后不能变 confirmed（declared_root）'


def test_inv2_unknown_is_not_independence():
    """② 未知不能因为没有发现转载就变成独立。"""
    a = {'url': U1, 'title': 'A 报道'}
    b = {'url': U2, 'title': 'B 报道'}
    assert PV.dependency_relation(a, b) == 'UNKNOWN'
    row = EG.grade_claim({'id': 'c1', 'text': '补贴标准', 'status': 'verified'}, [a, b])
    assert row['grade'] == 'SINGLE_SOURCE' and row['color'] == 'yellow'
    assert 'independence_unknown' in row['missing']


def test_inv3_different_domains_are_not_confirmed_roots():
    """③ 不同域名不能自动成为「有依据的」不同事实根源。"""
    st = PV.independent_roots([{'url': U1, 'title': 'A 报道'},
                               {'url': U2, 'title': 'B 报道'}])
    assert st['roots'] == 2 and st['confirmed_roots'] == 0 and st['assumed_roots'] == 2


def test_inv4_different_wording_is_not_independent():
    """④ 不同措辞不能自动成为独立证据。"""
    a = {'url': U1, 'title': 'A 报道', 'content': BODY}
    b = {'url': U2, 'title': 'B 报道', 'content': BODY2}
    assert PV.dependency_relation(a, b) == 'UNKNOWN'
    row = EG.grade_claim({'id': 'c1', 'text': '补贴标准', 'status': 'pending'}, [a, b])
    assert row['color'] == 'yellow'


def test_inv5_quote_cannot_cross_unrelated_source(tmp_path):
    """⑤ 同一引文不能跨未关联来源完成核验。"""
    quote = '每个项目最高补助五百万元整并另行说明用途'
    led_dir, raw = tmp_path / 'ledger', tmp_path / 'raw'
    raw.mkdir()
    led = ResearchLedger(str(led_dir)).init()
    c = led.add_claim(f'据公告，本年度补贴标准为『{quote}』。')
    led.add_source(c['id'], U1, title='公告')
    (raw / 'b-unrelated.txt').write_text(f'另一篇无关页面里有这句：{quote}', encoding='utf-8')
    res = VQ.check_quotes(str(led_dir), str(raw))
    assert len(res['misses']) == 1
    assert res['misses'][0].get('bound') == 'source_unbound'


def test_inv6_complementary_supports_not_cross():
    """⑥ 互补证据不能冒充交叉印证。"""
    claim = {'id': 'c1', 'text': '符合申报条件的企业可以获得最高 500 万元补助，申报截止日期为 6 月 30 日'}
    srcs = [{'claim_id': 'c1', 'url': U1, 'title': 'A 报道', 'evidence_root_id': 'doc:a'},
            {'claim_id': 'c1', 'url': U2, 'title': 'B 报道', 'evidence_root_id': 'doc:b'}]
    sups = [{'type': 'support', 'claim_id': 'c1', 'source_url': U1,
             'quote': '符合申报条件的企业可以获得最高 500 万元补助', 'quote_verified': True},
            {'type': 'support', 'claim_id': 'c1', 'source_url': U2,
             'quote': '申报截止日期为 6 月 30 日', 'quote_verified': True}]
    row = EG.grade_claim(claim, srcs, supports=sups)
    assert row['grade'] == 'SINGLE_SOURCE' and 'complementary_only' in row['missing']


def test_inv7_syndication_does_not_raise_independent_count():
    """⑦ 同一原始材料的多次传播不能提高其独立证据数量。"""
    a = {'url': 'https://www.sohu.com/a/1010944493_121106991', 'title': '专精特新认定标准',
         'content': BODY, 'declared_origin': '濮阳工信'}
    b = {'url': 'https://www.sohu.com/a/2020_duplicate', 'title': '专精特新认定标准（转）',
         'content': BODY2, 'declared_origin': '濮阳工信'}
    assert PV.dependency_relation(a, b) == 'SHARED_ORIGIN'
    assert PV.independent_roots([a, b])['roots'] == 1
    row = EG.grade_claim({'id': 'c1', 'text': '认定标准', 'status': 'pending'}, [a, b])
    assert row['color'] == 'yellow'


def test_inv8_one_verdict_across_grade_and_validate():
    """⑧ 同一判定在账本、分级、报告顶栏和发布校验中必须保持一致。"""
    srcs = [{'url': U1, 'title': 'A 报道'}, {'url': U2, 'title': 'B 报道'}]
    st = EG._roots_stats(srcs)
    vd = PV.independence_verdict(srcs)
    for k in ('roots', 'confirmed_roots', 'assumed_roots', 'derivative_roots'):
        assert st[k] == vd[k], k
    assert VR._confirmed_independent_count(srcs) == vd['confirmed_roots']