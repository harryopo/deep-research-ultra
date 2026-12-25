# -*- coding: utf-8 -*-
"""v6.158.12：外部专家评审（2026-12-25）三个 P0 的回归测试。

评审基于 v6.158.2（e910b11，GitHub 上）。在 v6.158.11 上逐条复现的结果：
- P0-1 推断出来的根源落盘后被当显式声明（同文落盘 → 2 个根源）→ 已在 v6.158.3 修
- P0-2 只有不同出版者（assumed 根源）也能直接升绿 CROSS_CORROBORATED → 本版修
- P0-3 引文对账只验「语料里某份文件有」，不绑到该 claim 声明的来源 → 本版修

本文件的 1–7 即专家给的 7 项离线复现（全部应为 PASS），其余是分项单元。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import evidence_grade as EG       # noqa: E402
import provenance as PV            # noqa: E402
import verify_quotes as VQ         # noqa: E402
from ledger import ResearchLedger  # noqa: E402

BODY = ('本市对首次通过认定的专精特新中小企业给予一次性奖励，奖励标准以正式文件为准，'
        '企业需在每年申报期内提交材料并经审验公示后方可领取。') * 3
U1 = 'https://www.a-news.com/n/2026/1.html'
U2 = 'https://www.b-daily.com/n/2026/2.html'
QUOTE = '每个项目最高补助五百万元整并另行说明用途'


def _write_same_body(led):
    c = led.add_claim('某市对专精特新企业给予一次性奖励')
    led.add_source(c['id'], U1, title='A 报道', content=BODY)
    led.add_source(c['id'], U2, title='B 报道', content=BODY)
    srcs = [s for s in led.sources() if s.get('claim_id') == c['id']]
    return c, srcs


# ---------------------------------------------------------------------------
# 专家 7 项复现
# ---------------------------------------------------------------------------

def test_1_same_body_direct_single_root():
    st = PV.independent_roots([
        {'url': U1, 'title': 'A 报道', 'content': BODY},
        {'url': U2, 'title': 'B 报道', 'content': BODY},
    ])
    assert st['roots'] == 1


def test_2_same_body_survives_ledger_roundtrip(tmp_path):
    """P0-1（v6.158.3 已修）：同文落盘、回读，仍是一个根源。"""
    led = ResearchLedger(str(tmp_path / 'ledger')).init()
    _c, srcs = _write_same_body(led)
    st = PV.independent_roots(srcs)
    assert st['roots'] == 1
    assert [s.get('root_basis') for s in st['annotated']] == ['body_cluster', 'body_cluster']


def test_3_verified_same_body_not_cross_corroborated(tmp_path):
    led = ResearchLedger(str(tmp_path / 'ledger')).init()
    c, srcs = _write_same_body(led)
    led.set_status([c['id']], 'verified')
    row = EG.grade_all(led.claims(), srcs)['claims'][0]
    assert row['roots'] == 1
    assert row['grade'] == 'SINGLE_SOURCE' and row['color'] == 'yellow'


def test_4_publisher_only_roots_do_not_cross_corroborate():
    """P0-2（本版修）：两个不同域名、没有独立性依据 → 不能升绿。"""
    srcs = [{'url': U1, 'title': 'A 报道'}, {'url': U2, 'title': 'B 报道'}]
    claim = {'id': 'c-x', 'text': '某市对专精特新企业给予一次性奖励', 'status': 'verified'}
    row = EG.grade_claim(claim, srcs)
    assert row['grade'] == 'SINGLE_SOURCE' and row['color'] == 'yellow'
    assert 'independence_unknown' in row['missing']


def test_5_policy_rule_two_domains_not_green_and_names_primary():
    srcs = [{'url': U1, 'title': 'A 报道'}, {'url': U2, 'title': 'B 报道'}]
    claim = {'id': 'c-x', 'text': '某市对专精特新企业给予一次性奖励', 'status': 'verified',
             'claim_type': 'policy_rule'}
    row = EG.grade_claim(claim, srcs)
    assert row['grade'] == 'SINGLE_SOURCE' and row['color'] == 'yellow'
    assert 'need_primary' in row['missing'] and 'independence_unknown' in row['missing']


def _mk_ledger(d, claim_text, urls):
    led = ResearchLedger(d).init()
    c = led.add_claim(claim_text)
    for u in urls:
        led.add_source(c['id'], u, title='公告')
    return c


def test_6_missing_quote_detected(tmp_path):
    led_dir, raw = tmp_path / 'ledger', tmp_path / 'raw'
    raw.mkdir()
    _mk_ledger(led_dir, f'据公告，本年度补贴标准为『{QUOTE}』。', [U1])
    (raw / 'a.txt').write_text('这份公告里没有那句话，只有别的文字。', encoding='utf-8')
    res = VQ.check_quotes(str(led_dir), str(raw))
    assert len(res['misses']) == 1


def test_7_unrelated_archive_cannot_vouch(tmp_path):
    """P0-3（本版修）：未关联的另一个页面里有这句话，不能替声明来源把引文补上。"""
    led_dir, raw = tmp_path / 'ledger', tmp_path / 'raw'
    raw.mkdir()
    _mk_ledger(led_dir, f'据公告，本年度补贴标准为『{QUOTE}』。', [U1])
    (raw / 'b-unrelated.txt').write_text(
        f'另一篇完全无关的页面，里面有这句：{QUOTE}，但它不是 A。', encoding='utf-8')
    res = VQ.check_quotes(str(led_dir), str(raw))
    assert len(res['misses']) == 1
    assert res['misses'][0].get('bound') == 'source_unbound'
    assert res['misses'][0].get('seen_elsewhere') is True


# ---------------------------------------------------------------------------
# P0-2 分项：确认无力的没被一刀切，有依据的仍能绿
# ---------------------------------------------------------------------------

def test_confirmed_roots_still_cross_corroborate():
    srcs = [{'url': U1, 'title': 'A 报道', 'evidence_root_id': 'root:doc-a'},
            {'url': U2, 'title': 'B 报道', 'evidence_root_id': 'root:doc-b'}]
    row = EG.grade_claim({'id': 'c1', 'text': '行业普遍如此', 'status': 'pending'}, srcs)
    assert row['grade'] == 'CROSS_CORROBORATED' and row['color'] == 'green'


def test_grade_all_counts_independence_unknown(tmp_path):
    led = ResearchLedger(str(tmp_path / 'ledger')).init()
    c = led.add_claim('某市对专精特新企业给予一次性奖励')
    led.add_source(c['id'], U1, title='A 报道')
    led.add_source(c['id'], U2, title='B 报道')
    payload = EG.grade_all(led.claims(), led.sources())
    assert payload['missing'].get('independence_unknown') == 1
    assert any('独立性未确认' in x for x in EG.missing_lines(payload))


# ---------------------------------------------------------------------------
# P0-3 分项：绑定成功/绑错文件/没挂来源的旧口径
# ---------------------------------------------------------------------------

def _ledger_with_source(tmp_path, content=''):
    led = ResearchLedger(str(tmp_path / 'ledger')).init()
    c = led.add_claim(f'据公告，本年度补贴标准为『{QUOTE}』。')
    led.add_source(c['id'], U1, title='公告', content=content or None)
    return led, c


def test_quote_bound_to_declared_source_passes(tmp_path):
    """source 带正文，raw 里那份文件能凭正文指纹绑上 → 引文命中 → 无 MISS。"""
    raw = tmp_path / 'raw'
    raw.mkdir()
    page = f'公告全文。{QUOTE}。其他内容若干，保证正文够长。' * 3
    (raw / 'a.txt').write_text(page, encoding='utf-8')
    led, _c = _ledger_with_source(tmp_path, content=page)
    res = VQ.check_quotes(str(led.root), str(raw))
    assert res['misses'] == [] and res['checked'] == 1


def test_quote_in_other_file_is_miss_when_source_bound(tmp_path):
    """绑定到了 a.txt，但引文只出现在另一个文件 b.txt → 仍算 MISS（不认未关联材料）。"""
    raw = tmp_path / 'raw'
    raw.mkdir()
    page_a = '这是公告 A 的正文，里面没有那句补贴标准，只有一些流程性描述。' * 3
    (raw / 'a.txt').write_text(page_a, encoding='utf-8')
    (raw / 'b.txt').write_text(f'另一篇报道里有这句：{QUOTE}。', encoding='utf-8')
    led, _c = _ledger_with_source(tmp_path, content=page_a)
    res = VQ.check_quotes(str(led.root), str(raw))
    assert len(res['misses']) == 1
    assert res['misses'][0].get('bound') == 'not_in_declared_source'
    assert res['misses'][0].get('seen_elsewhere') is True


def test_claim_without_ledger_sources_keeps_old_whole_corpus_rule(tmp_path):
    """账本里没挂 source 的 claim：旧口径（全语料任一命中）不变——老账本不被误伤。"""
    raw = tmp_path / 'raw'
    raw.mkdir()
    (raw / 'any.txt').write_text(f'随便一份材料：{QUOTE}。', encoding='utf-8')
    led = ResearchLedger(str(tmp_path / 'ledger')).init()
    led.add_claim(f'据公告，本年度补贴标准为『{QUOTE}』。')
    res = VQ.check_quotes(str(led.root), str(raw))
    assert res['misses'] == []


def test_bind_sources_to_corpus_shapes():
    corpus = [('raw/a.txt', 'alpha beta gamma delta epsilon zeta eta theta iota kappa')]
    led_dir = None
    # 无账本 → 空表（谁都不管，走旧口径）
    assert VQ.bind_sources_to_corpus(led_dir, corpus) == {}