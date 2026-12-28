# -*- coding: utf-8 -*-
"""v6.158.23：政策六槽「字段层」（policy profile 扩展，外部评审 §9.2）。

六槽 = profiles/policy.json 的六个字段（doc_number / issuer / published_at /
effective_at / effectiveness / region）。声明在 claim['slots']，逐槽锚定在
support['slot']（quote_verified=True 的才算）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import policy_slots as PS        # noqa: E402
import profile as PF             # noqa: E402
import support_report as SR      # noqa: E402
from ledger import ResearchLedger  # noqa: E402

U1 = 'https://www.gov.cn/zhengce/zhengceku/2026-01/01/content_0001.htm'
Q_ISS = '国务院办公厅关于印发《通知》的通知'
Q_EFF = '本通知自2026年1月1日起施行'

FULL = {
    'doc_number': '国办发〔2025〕47号',
    'issuer': '国务院办公厅',
    'published_at': '2025-12-20',
    'effective_at': '2026-01-01',
    'effectiveness': '现行有效',
}


def _led(tmp_path):
    return ResearchLedger(str(tmp_path / 'ledger')).init()


def _raw(tmp_path):
    p = tmp_path / 'raw'
    p.mkdir(exist_ok=True)
    f = p / 'notice.txt'
    f.write_text(f'文件：{Q_ISS}\n第二条 {Q_EFF}\n', encoding='utf-8')
    return f


def test_profile_has_six_slots_five_required():
    prof = PF.load_profile('policy')
    keys = PF.slot_keys(prof)
    assert keys == ['doc_number', 'issuer', 'published_at', 'effective_at',
                    'effectiveness', 'region']
    assert PF.required_slot_keys(prof) == ['doc_number', 'issuer', 'published_at',
                                           'effective_at', 'effectiveness']


def test_add_claim_slots_and_add_support_slot_roundtrip(tmp_path):
    led = _led(tmp_path)
    c = led.add_claim('某政策规定', slots=dict(FULL, region=''))
    assert c.get('slots') == FULL, '空值槽不该落（没填 ≠ 填了空串）'
    raw = _raw(tmp_path)
    led.add_source(c['id'], U1, title='通知原文', tier=1)
    sp = led.add_support(c['id'], U1, Q_ISS, raw_file=str(raw), slot='issuer')
    assert sp.get('slot') == 'issuer'
    assert sp.get('quote_verified') is True
    back = led.supports()[0]
    assert back.get('slot') == 'issuer'


def test_slot_report_all_supported(tmp_path):
    prof = PF.load_profile('policy')
    led = _led(tmp_path)
    c = led.add_claim('某政策规定', slots=dict(FULL))
    raw = _raw(tmp_path)
    led.add_source(c['id'], U1, title='通知原文', tier=1)
    for key, q in (('issuer', Q_ISS), ('effective_at', Q_EFF)):
        led.add_support(c['id'], U1, q, raw_file=str(raw), slot=key)
    rep = PS.slot_report(led.claims(), led.supports(), prof)
    row = rep['claims'][0]
    st = {k: v['status'] for k, v in row['slots'].items()}
    assert st['issuer'] == 'supported' and st['effective_at'] == 'supported'
    assert st['doc_number'] == 'unverified'      # 值填了、没有 support 锚定
    assert st['region'] == 'absent'               # 非必填没填 → 不算缺口
    assert set(row['gaps']) == {'doc_number', 'published_at', 'effectiveness'}
    assert row['ok'] is False


def test_missing_required_slot_is_gap(tmp_path):
    prof = PF.load_profile('policy')
    led = _led(tmp_path)
    c = led.add_claim('某政策规定', slots={'doc_number': '国办发〔2025〕47号'})
    led.add_source(c['id'], U1, title='通知原文', tier=1)
    rep = PS.slot_report(led.claims(), led.supports(), prof)
    row = rep['claims'][0]
    assert row['slots']['issuer']['status'] == 'missing'
    assert 'issuer' in row['gaps'] and 'region' not in row['gaps']
    assert rep['summary']['gaps']['issuer'] == 1


def test_unverified_support_not_counted(tmp_path):
    """quote_verified=False 的 support 不算「支撑」。"""
    prof = PF.load_profile('policy')
    led = _led(tmp_path)
    c = led.add_claim('某政策规定', slots=dict(FULL))
    led.add_source(c['id'], U1, title='通知原文', tier=1)
    led.add_support(c['id'], U1, '这句话不在原文里', slot='issuer')   # 无 raw_file → False
    rep = PS.slot_report(led.claims(), led.supports(), prof)
    assert rep['claims'][0]['slots']['issuer']['status'] == 'unverified'
    assert rep['claims'][0]['slots']['issuer']['sources'] == []


def test_unfilled_claim_skipped(tmp_path):
    prof = PF.load_profile('policy')
    led = _led(tmp_path)
    led.add_claim('一条普通 claim（没填槽）')
    led.add_source(led.claims()[0]['id'], U1, title='文')
    rep = PS.slot_report(led.claims(), led.supports(), prof)
    assert rep['claims'] == [] and rep['summary']['claims'] == 0


def test_cli_slots_json_and_slot_flag(tmp_path, capsys):
    import ledger as LG
    led_dir = tmp_path / 'ledger'
    led = ResearchLedger(str(led_dir)).init()
    rc = LG._main(['add-claim', '--ledger', str(led_dir), '--text', '政策规定',
                   '--id', 'c1', '--slots-json', json.dumps(FULL, ensure_ascii=False)])
    assert rc == 0
    assert ResearchLedger(str(led_dir)).claims()[0]['slots'] == FULL
    rc = LG._main(['add-source', '--ledger', str(led_dir), '--claim-id', 'c1',
                   '--url', U1, '--title', '原文'])
    assert rc == 0
    rc = LG._main(['add-support', '--ledger', str(led_dir), '--claim-id', 'c1',
                   '--url', U1, '--quote', Q_EFF, '--slot', 'effective_at'])
    assert rc == 0
    assert ResearchLedger(str(led_dir)).supports()[0]['slot'] == 'effective_at'
    # 非法 JSON / 非对象 → 退 2
    rc = LG._main(['add-claim', '--ledger', str(led_dir), '--text', 'x', '--slots-json', '{bad'])
    assert rc == 2
    rc = LG._main(['add-claim', '--ledger', str(led_dir), '--text', 'x', '--slots-json', '["a"]'])
    assert rc == 2
    # policy_slots CLI：--json 输出可解析（先清掉前面 ledger CLI 的打印）
    capsys.readouterr()
    rc = PS.main(['--ledger', str(led_dir), '--json'])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload['profile'] == 'policy' and payload['summary']['claims'] == 1


def test_support_report_includes_slot_layer(tmp_path):
    prof = PF.load_profile('policy')
    led_dir = tmp_path / 'ledger'
    led = ResearchLedger(str(led_dir)).init()
    c = led.add_claim('政策规定', slots=dict(FULL))
    led.add_source(c['id'], U1, title='原文')
    payload = SR.build(str(led_dir), None, prof)
    assert 'slot_layer' in payload
    assert payload['slot_layer']['summary']['claims'] == 1