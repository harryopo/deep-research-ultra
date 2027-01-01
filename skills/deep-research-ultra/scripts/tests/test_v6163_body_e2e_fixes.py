# -*- coding: utf-8 -*-
"""v6.163.0：正文级 e2e 发现的两类链路问题回归。

1. 政策页面头部 `信息来源： 信息提供日期：2026-09-16` 的空字段被旧正则跨空白
   误吞成 declared_origin，导致 `.gov.cn` 一手页面被判 syndicated、origin 角色丢失。
2. claim→source→quote→span 的正文级 support：quote 在 raw 原文命中才 quote_verified，
   policy_rule + origin 来源按 PRIMARY_CONFIRMED 通过发布门，不落入 weak 放宽。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def test_declared_origin_rejects_swallowed_page_metadata_fields():
    import provenance

    text = ('深圳市中小企业服务局 信息来源： 信息提供日期：2026-09-16 16:41:07 '
            '各区（新区、特别合作区）中小企业主管部门，有关企业：')
    assert provenance.declared_origin(text) == ''
    assert provenance.classify_role(
        'https://zxqyj.sz.gov.cn/zwgk/zfxxgkml/tzgg/content/post_12984007.html',
        '通知', text) == 'origin'


def test_declared_origin_still_accepts_real_declarations():
    import provenance

    assert provenance.declared_origin('来源：工业和信息化部 正文内容') == '工业和信息化部'
    assert provenance.declared_origin('本文转载自广东省工业和信息化厅。') == '广东省工业和信息化厅'


def test_body_fetch_skeleton_header_not_misread_as_declared_origin():
    import body_fetch

    full = '首页 > 通知公告 信息来源： 信息提供日期：2026-09-16 16:41:07 正文'
    assert body_fetch.declared_origin_of_page(full, '正文') == ''


def test_add_support_raw_quote_span_and_policy_primary_clears_gate(tmp_path):
    import evidence_grade
    import validate_report
    from ledger import ResearchLedger

    raw = tmp_path / 'notice.txt'
    quote = '二、申报时间 2026年9月20日—10月20日。'
    raw.write_text('通知正文。' + quote + '三、申报方式。', encoding='utf-8')

    led = ResearchLedger(str(tmp_path / 'ledger')).init()
    url = 'https://example.gov.cn/notice.html'
    c = led.add_claim(
        '2026年申报时间为2026年9月20日至10月20日。',
        topic='政策演练', status='pending', claim_type='policy_rule')
    led.add_source(c['id'], url, title='申报通知', tier=1,
                   content=raw.read_text(encoding='utf-8'),
                   published_at='2026-09-16')
    sp = led.add_support(c['id'], url, quote, raw_file=str(raw), raw_ref='notice.txt')
    assert sp['quote_verified'] is True
    assert sp['span'] and sp['span'][1] - sp['span'][0] == len(quote)
    assert sp['text_sha256']

    led.set_status([c['id']], 'verified', note='正文级 e2e')
    claims, sources, supports = led.claims(), led.sources(), led.supports()
    graded = evidence_grade.grade_claim(claims[0], sources, supports=supports)
    assert graded['grade'] == 'PRIMARY_CONFIRMED'
    assert graded['missing'] == []
    assert validate_report._weak_verified_ids(
        claims, sources, supports=supports) == []


def test_add_support_records_unverified_when_quote_absent_from_raw(tmp_path):
    from ledger import ResearchLedger

    raw = tmp_path / 'notice.txt'
    raw.write_text('通知正文：申报时间为九月。', encoding='utf-8')
    led = ResearchLedger(str(tmp_path / 'ledger')).init()
    url = 'https://example.gov.cn/notice.html'
    c = led.add_claim('申报时间待核。', topic='政策演练')
    led.add_source(c['id'], url, title='申报通知', tier=1)
    sp = led.add_support(c['id'], url, '原文里不存在的引文片段', raw_file=str(raw))
    assert sp['quote_verified'] is False
    assert sp['span'] is None


def test_ci_manifest_and_ruff_config_include_v6163_extensions():
    import re

    repo = Path(__file__).resolve().parents[4]
    fast = (repo / 'ci' / 'fast_checks.py').read_text(encoding='utf-8')
    assert '"test_v6163_body_e2e_fixes.py"' in fast
    names = re.findall(r'"(test_[A-Za-z0-9_]+\.py)"', fast)
    for name in names:
        assert (repo / 'skills' / 'deep-research-ultra' / 'scripts'
                / 'tests' / name).exists(), name
    ruff_cfg = (repo / 'ruff.toml').read_text(encoding='utf-8')
    for rule in ('E731', 'E741', 'E402'):
        assert f'"{rule}"' in ruff_cfg
