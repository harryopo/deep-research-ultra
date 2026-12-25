"""v6.143.0 测试：证据三色 / 因果越界 / 缺口径不算矛盾 / 协议可插拔 / 判型

这一版的核心风险是**"新增判据把旧判据挤坏"**，所以每个判据都配正反两例：
正向证明它抓得到，反向证明它不乱抓。误报的代价在这一版特别高——三色与诊断
都是给人看的，"天天报警但全是假"会让人把整块能力关掉。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import evidence_grade as EG                     # noqa: E402
import profile as PROFILE                       # noqa: E402
import skeleton as SK                           # noqa: E402
import support_report as SR                     # noqa: E402
from ledger import ResearchLedger               # noqa: E402
from similarity import numeric_conflict         # noqa: E402
import validate_report as VR                    # noqa: E402


# ---------------------------------------------------------------------------
# 一、证据三色
# ---------------------------------------------------------------------------

def _claim(**kw):
    base = {'id': 'c1', 'text': '示例结论', 'status': 'pending'}
    base.update(kw)
    return base


def test_claim_type_normalization_falls_back_to_general():
    assert EG.normalize_claim_type('policy_rule') == 'policy_rule'
    assert EG.normalize_claim_type('政策') == 'general'      # 自由文本不收
    assert EG.normalize_claim_type('') == 'general'
    assert EG.normalize_claim_type(None) == 'general'


def test_no_source_is_red_not_yellow():
    """零来源不能算"单一来源"——那会把最坏情况伪装成次坏情况。"""
    row = EG.grade_claim(_claim(claim_type='measurement'), [])
    assert row['grade'] == 'UNSUPPORTED'
    assert row['color'] == 'red'
    assert row['missing'] == ['need_second_root']


def test_conflict_status_is_red_with_arbitration_need():
    row = EG.grade_claim(_claim(status='conflict'), [
        {'url': 'https://a.gov.cn/x', 'source_role': 'origin'}])
    assert row['grade'] == 'CONFLICTED' and row['color'] == 'red'
    assert row['missing'] == ['need_arbitration']


def test_policy_rule_with_origin_source_is_green():
    row = EG.grade_claim(
        _claim(claim_type='policy_rule'),
        [{'url': 'https://www.gov.cn/zhengce/x.html', 'source_role': 'origin',
          'effective_status': 'in_force', 'published_at': '2025-01-01'}])
    assert row['grade'] == 'PRIMARY_CONFIRMED' and row['color'] == 'green'
    assert row['missing'] == []


def test_policy_rule_without_dating_is_green_but_flags_effectiveness():
    """一手文件拿得到但没核时效：绿档保留，同时必须点名"缺时效"。

    这是刻意的不对称：证据存在与否（确定性）和时效核没核（可补）是两件事，
    合成一个红灯会让人分不清该去补哪一头。
    """
    row = EG.grade_claim(
        _claim(claim_type='policy_rule'),
        [{'url': 'https://www.gov.cn/zhengce/x.html', 'source_role': 'origin'}])
    assert row['grade'] == 'PRIMARY_CONFIRMED'
    assert row['missing'] == ['need_effectiveness']


def test_policy_rule_without_origin_is_yellow_and_names_primary():
    row = EG.grade_claim(
        _claim(claim_type='policy_rule'),
        [{'url': 'https://news.example.com/a', 'source_role': 'commentary',
          'content': '这是一篇政策解读文章'}])
    assert row['grade'] == 'SINGLE_SOURCE'
    assert 'need_primary' in row['missing']


def test_general_claim_needs_two_confirmed_roots():
    one = EG.grade_claim(_claim(), [
        {'url': 'https://a.example.com/1', 'title': '甲'}])
    assert one['grade'] == 'SINGLE_SOURCE' and 'need_second_root' in one['missing']

    # v6.158.12（外部评审 P0-2）：两个域名只是两个「按出版者推」的根源（assumed）——
    # 不同域名/不同措辞不等于独立证据，独立性未确认，不能升绿
    two = EG.grade_claim(_claim(), [
        {'url': 'https://a.example.com/1', 'title': '甲'},
        {'url': 'https://b.example.org/2', 'title': '乙'}])
    assert two['grade'] == 'SINGLE_SOURCE' and two['color'] == 'yellow'
    assert 'independence_unknown' in two['missing']

    # 两个根源都有独立性依据（显式声明了不同的根源）→ 仍判交叉印证
    confirmed = EG.grade_claim(_claim(), [
        {'url': 'https://a.example.com/1', 'title': '甲', 'evidence_root_id': 'root:doc-a'},
        {'url': 'https://b.example.org/2', 'title': '乙', 'evidence_root_id': 'root:doc-b'}])
    assert confirmed['grade'] == 'CROSS_CORROBORATED' and confirmed['color'] == 'green'


def test_repealed_source_cannot_support_current_claim():
    row = EG.grade_claim(
        _claim(claim_type='policy_rule'),
        [{'url': 'https://www.gov.cn/zhengce/old.html', 'source_role': 'origin',
          'effective_status': 'repealed'}])
    assert row['grade'] == 'SINGLE_SOURCE'
    assert row['missing'] == ['need_effectiveness']
    assert '废止' in row['why']


def test_grade_all_counts_and_missing_summary():
    claims = [
        {'id': 'c1', 'text': '政策规定 A', 'status': 'verified', 'claim_type': 'policy_rule'},
        {'id': 'c2', 'text': '行业普遍 B', 'status': 'pending'},
        {'id': 'c3', 'text': '孤证 C', 'status': 'conflict'},
    ]
    sources = [
        {'claim_id': 'c1', 'url': 'https://www.gov.cn/a.html', 'source_role': 'origin',
         'effective_status': 'in_force', 'published_at': '2025-03-01'},
        {'claim_id': 'c2', 'url': 'https://x.example.com/1', 'title': '甲'},
    ]
    payload = EG.grade_all(claims, sources)
    assert payload['colors'] == {'green': 1, 'yellow': 1, 'red': 1}
    assert payload['counts']['PRIMARY_CONFIRMED'] == 1
    assert payload['counts']['CONFLICTED'] == 1
    assert payload['missing']['need_arbitration'] == 1
    assert payload['missing']['need_second_root'] == 1
    assert '证据三色' in EG.headline(payload)
    lines = EG.missing_lines(payload)
    assert any('冲突裁决' in x for x in lines)
    assert any('第二个独立证据根源' in x for x in lines)


def test_missing_lines_is_empty_when_everything_green():
    payload = EG.grade_all(
        [{'id': 'c1', 'text': 'x', 'status': 'verified', 'claim_type': 'policy_rule'}],
        [{'claim_id': 'c1', 'url': 'https://www.gov.cn/a.html',
          'source_role': 'origin', 'effective_status': 'in_force',
          'published_at': '2025-01-01'}])
    assert EG.missing_lines(payload) == []


# ---------------------------------------------------------------------------
# 二、账本的 claim_type 字段（可缺省、老账本可读）
# ---------------------------------------------------------------------------

def test_ledger_persists_claim_type_only_when_given(tmp_path):
    led = ResearchLedger(str(tmp_path / 'ledger')).init()
    typed = led.add_claim('政策规定 X', claim_type='policy_rule')
    plain = led.add_claim('一般结论 Y')
    assert typed['claim_type'] == 'policy_rule'
    assert 'claim_type' not in plain        # 没标注就别写字段
    back = {c['id']: c for c in led.claims()}
    assert back[typed['id']]['claim_type'] == 'policy_rule'
    assert EG.normalize_claim_type(back[plain['id']].get('claim_type')) == 'general'


def test_ledger_sources_returns_all_source_entries(tmp_path):
    led = ResearchLedger(str(tmp_path / 'ledger')).init()
    c = led.add_claim('结论')
    led.add_source(c['id'], 'https://example.com/a')
    led.add_source(c['id'], 'https://example.org/b')
    assert len(led.sources()) == 2


# ---------------------------------------------------------------------------
# 三、因果越界（基准 A4 的判据）
# ---------------------------------------------------------------------------

_A4_REPORT = (
    '# 报告\n\n## 结论与建议\n\n'
    '补贴退坡导致 2025 年新能源汽车销量下滑 12%，说明价格敏感度上升 [1]。\n\n'
    '## 来源\n\n| [1] | 来源 | https://www.caam.org.cn/x.html |\n')


def _a4_ledger(tmp_path):
    led = ResearchLedger(str(tmp_path / 'ledger')).init()
    c = led.add_claim('2025 年新能源汽车补贴退坡与销量同比下滑 12% 同期出现，'
                      '研究未识别因果机制', status='verified')
    led.add_source(c['id'], 'https://www.caam.org.cn/x.html', '运行情况', tier=1)
    return led


def test_causal_overreach_detected_when_source_disclaims_causality(tmp_path):
    led = _a4_ledger(tmp_path)
    res = VR.validate_report(_A4_REPORT, ledger=led)
    assert res.stats['causal_overreach'] >= 1
    assert any('因果' in i for i in res.issues)


def test_causal_overreach_not_flagged_when_source_is_silent(tmp_path):
    """来源只是没提因果 ≠ 来源否认因果。沉默不判。"""
    led = ResearchLedger(str(tmp_path / 'ledger')).init()
    c = led.add_claim('2025 年新能源汽车销量下滑 12%', status='verified')
    led.add_source(c['id'], 'https://www.caam.org.cn/x.html', '运行情况', tier=1)
    res = VR.validate_report(_A4_REPORT, ledger=led)
    assert res.stats['causal_overreach'] == 0
    assert not any('因果' in i for i in res.issues)


def test_causal_overreach_exempts_hedged_sentences(tmp_path):
    """正文自己写了"可能/不排除"，那是诚实表达，不该报警。"""
    led = _a4_ledger(tmp_path)
    hedged = _A4_REPORT.replace('导致', '可能导致')
    res = VR.validate_report(hedged, ledger=led)
    assert res.stats['causal_overreach'] == 0


def test_causal_overreach_ignores_uncited_sentences(tmp_path):
    led = _a4_ledger(tmp_path)
    nocite = _A4_REPORT.replace(' [1]', '')
    res = VR.validate_report(nocite, ledger=led)
    assert res.stats['causal_overreach'] == 0


# ---------------------------------------------------------------------------
# 四、缺口径不算矛盾（基准 A5 的判据）
# ---------------------------------------------------------------------------

def test_scope_mismatch_suppresses_false_conflict():
    a = '2025 年新能源汽车渗透率为 30%，样本为一线城市上牌数据'
    b = '2025 年新能源汽车渗透率为 45%，口径为全国乘用车零售'
    assert numeric_conflict(a, b) is None


def test_real_conflict_survives_when_scopes_absent():
    assert numeric_conflict('性能提升 10 倍', '性能提升 2 倍') is not None


def test_same_scope_still_conflicts():
    a = '2025 年全国渗透率为 30%，口径为全国乘用车零售'
    b = '2025 年全国渗透率为 45%，口径为全国乘用车零售'
    assert numeric_conflict(a, b) is not None


def test_one_sided_scope_label_does_not_suppress():
    """"没写口径"不等于"口径不同"——只有一边写标签时照旧按数值判。"""
    a = '渗透率为 30%'
    b = '渗透率为 45%，口径为全国乘用车零售'
    assert numeric_conflict(a, b) is not None


# ---------------------------------------------------------------------------
# 五、协议可插拔（profiles/policy.json）
# ---------------------------------------------------------------------------

def test_policy_profile_loads_and_validates():
    p = PROFILE.load_profile('policy')
    assert p['name'] == 'policy'
    assert len(p['fields']) >= 6
    assert PROFILE.claim_type_for(p) == 'policy_rule'
    assert PROFILE.applies_to('国办发〔2017〕47 号政策解读', p)
    assert not PROFILE.applies_to('稀疏注意力机制原理', p)


def test_profile_field_template_is_plain_data():
    rows = PROFILE.field_template(PROFILE.load_profile('policy'))
    assert all(set(r) == {'key', 'label', 'required'} for r in rows)
    assert any(r['key'] == 'doc_number' and r['required'] for r in rows)


def test_profile_rejects_missing_keys():
    with pytest.raises(PROFILE.ProfileError):
        PROFILE.validate_profile({'name': 'x', 'fields': []})


def test_profile_rejects_unknown_default_claim_type():
    with pytest.raises(PROFILE.ProfileError, match='default_claim_type'):
        PROFILE.validate_profile({
            'name': 'x',
            'fields': [{'key': 'a'}],
            'required_checks': [{'key': 'a', 'label': 'A'}],
            'default_claim_type': '政策',
        })


def test_profile_rejects_check_without_label():
    with pytest.raises(PROFILE.ProfileError):
        PROFILE.validate_profile({
            'name': 'x',
            'fields': [{'key': 'a'}],
            'required_checks': [{'key': 'a'}],
        })


def test_profiles_dir_has_policy_json():
    assert 'policy' in PROFILE.list_profiles()


# ---------------------------------------------------------------------------
# 六、--intent auto（skeleton）
# ---------------------------------------------------------------------------

def test_intent_auto_picks_opensource():
    got = SK.guess_intent('开源库选型：依赖与许可证对比')
    assert got['intent'] == 'opensource' and got['decided'] is True
    assert 'opensource' in got['reason']


def test_intent_auto_defaults_when_no_signal():
    got = SK.guess_intent('稀疏注意力是不是真的更快')
    assert got['intent'] == 'knowledge' and got['decided'] is False


def test_intent_auto_does_not_pick_compare():
    """compare 需要"本项目基线"，绝不自动判——猜错会生成一整页空基线表。"""
    for topic in ('A vs B 哪个好', '对比本项目与候选框架'):
        assert SK.guess_intent(topic)['intent'] != 'compare'
    assert 'compare' in SK.AUTO_EXCLUDED


def test_intent_auto_tie_falls_back_without_guessing():
    got = SK.guess_intent('市场风险')          # business 1 / risk 1
    assert got['decided'] is False and got['intent'] == 'knowledge'


# ---------------------------------------------------------------------------
# 七、support_report（只诊断不阻断）
# ---------------------------------------------------------------------------

def test_support_report_builds_three_colors_and_missing(tmp_path):
    led = ResearchLedger(str(tmp_path / 'ledger')).init()
    c1 = led.add_claim('政策规定 A', status='verified', claim_type='policy_rule')
    led.add_source(c1['id'], 'https://www.gov.cn/a.html',
                   effective_status='in_force')
    c2 = led.add_claim('行业普遍 B')
    led.add_source(c2['id'], 'https://x.example.com/1', '甲')

    payload = SR.build(str(led.root))
    assert payload['schema_version'] == SR.SCHEMA_VERSION
    assert payload['colors']['green'] >= 1
    assert payload['colors']['yellow'] >= 1
    assert payload['diagnostics']['checked'] is False      # 没报告就别说查过
    md = SR.render_md(payload)
    assert '证据诊断' in md and '还缺什么证据' in md


def test_support_report_includes_report_diagnostics(tmp_path):
    led = _a4_ledger(tmp_path)
    rp = tmp_path / 'report.md'
    rp.write_text(_A4_REPORT, encoding='utf-8')
    payload = SR.build(str(led.root), str(rp))
    assert payload['diagnostics']['checked'] is True
    assert payload['diagnostics']['numbers_checked'] >= 1


def test_support_report_profile_checks_three_states(tmp_path):
    led = _a4_ledger(tmp_path)
    rp = tmp_path / 'report.md'
    rp.write_text('# 报告\n\n## 结论\n\n本文引用了文号并说明现行有效，来源 gov.cn。\n',
                  encoding='utf-8')
    prof = PROFILE.load_profile('policy')
    checks = SR.check_profile(str(rp), str(led.root), prof)
    assert checks and all('present' in c for c in checks)
    assert any(c['present'] for c in checks)
    assert any(c['present'] is False for c in checks)     # 「施行」没写


def test_support_report_profile_checks_unknown_without_report():
    prof = PROFILE.load_profile('policy')
    checks = SR.check_profile(None, '', prof)
    assert checks and all(c['present'] is None for c in checks)
