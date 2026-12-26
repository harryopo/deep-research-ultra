# -*- coding: utf-8 -*-
"""v6.158.14：claim→source→quote→span 的 support 记录（外部评审第二阶段基础数据关系）。

## 为什么
外部评审：「引文被错误归到其他来源；一条 claim 具有多份不同的支持证据；同一文档支持
不同 claim；独立性判定缺少具体依据」——都需要一条可复算的 claim→source→quote→span 关联。
有了它，support 只能挂到「该 claim 已登记的来源」上（防跨来源借用），
span 落在冻结规范化文本的坐标系里（带 text_sha256），可重放。

## 字段
{"type":"support","id":"sp-…","claim_id","source_url","quote","raw_ref",
 "span":[start,end]|null,"text_sha256","quote_verified":bool,"created_at"}
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import ledger as LG               # noqa: E402
from ledger import ResearchLedger  # noqa: E402
import verify_quotes as VQ         # noqa: E402

URL = 'https://www.example-a.com/spec'
QUOTE = '纯电动乘用车补贴标准由每辆1.8万元调整为每辆1.2万元'
RAW_TEXT = ('工业和信息化部关于调整新能源汽车推广应用财政补贴政策的通知。'
            '一、纯电动乘用车补贴标准由每辆1.8万元调整为每辆1.2万元。'
            '二、插电式混合动力乘用车补贴标准由每辆1万元调整为每辆0.6万元。')


def _led(tmp_path, content=''):
    led = ResearchLedger(str(tmp_path / 'ledger')).init()
    c = led.add_claim('纯电动乘用车补贴标准下调为每辆 1.2 万元')
    led.add_source(c['id'], URL, title='补贴通知', content=content or None)
    return led, c['id']


def _raw(tmp_path, text=RAW_TEXT, name='a-1.txt'):
    raw = tmp_path / 'raw'
    raw.mkdir(exist_ok=True)
    p = raw / name
    p.write_text(text, encoding='utf-8')
    return p


# ---------------------------------------------------------------------------
# 一、add_support：span / 指纹 / quote_verified
# ---------------------------------------------------------------------------

def test_add_support_locates_span_and_sha(tmp_path):
    led, cid = _led(tmp_path)
    raw = _raw(tmp_path)
    sp = led.add_support(cid, URL, QUOTE, raw_file=str(raw), raw_ref='raw/a-1.txt')
    frozen = VQ.load_corpus(str(raw))[0][1]
    assert sp['quote_verified'] is True
    assert sp['span'] and frozen[sp['span'][0]:sp['span'][1]] == sp['quote'] == QUOTE
    assert sp['text_sha256'] == hashlib.sha256(frozen.encode('utf-8')).hexdigest()
    assert sp['raw_ref'] == 'raw/a-1.txt'


def test_add_support_whitespace_folded(tmp_path):
    """raw 的换行/多空格 与 quote 的单个空格 折叠后同一把尺（与 verify_quotes 同口径）。"""
    led, cid = _led(tmp_path)
    raw = _raw(tmp_path, text='前文\n\n纯电动乘用车补贴标准\n由每辆1.8万元\n调整为每辆1.2万元。后文')
    q = '纯电动乘用车补贴标准 由每辆1.8万元 调整为每辆1.2万元'
    sp = led.add_support(cid, URL, q, raw_file=str(raw))
    assert sp['quote_verified'] is True and sp['span']


def test_add_support_not_found_records_unverified(tmp_path):
    led, cid = _led(tmp_path)
    raw = _raw(tmp_path, text='这份文件没有那句补贴标准，只有流程说明。')
    sp = led.add_support(cid, URL, QUOTE, raw_file=str(raw))
    assert sp['quote_verified'] is False
    assert sp['span'] is None
    assert sp['text_sha256'], '找不到也留正文指纹（证明确实比过这份文本）'


def test_add_support_without_raw_file(tmp_path):
    led, cid = _led(tmp_path)
    sp = led.add_support(cid, URL, QUOTE)
    assert sp['quote_verified'] is False and sp['span'] is None
    assert sp['text_sha256'] == '' and sp['raw_ref'] == ''


def test_add_support_html_raw_is_stripped(tmp_path):
    """raw 是 HTML 壳：load_corpus 去标签后再定位（与对账同一套）。"""
    led, cid = _led(tmp_path)
    html = f'<html><body><div><p>{QUOTE}。</p></div></body></html>'
    raw = _raw(tmp_path, text=html, name='a-1.html')
    sp = led.add_support(cid, URL, QUOTE, raw_file=str(raw))
    assert sp['quote_verified'] is True


# ---------------------------------------------------------------------------
# 二、只能挂在该 claim 已登记的来源上（防引文跨来源借用）
# ---------------------------------------------------------------------------

def test_add_support_requires_registered_source(tmp_path):
    led, cid = _led(tmp_path)
    try:
        led.add_support(cid, 'https://other.example.org/x', QUOTE)
    except ValueError as e:
        assert '未登记来源' in str(e) or 'add-source' in str(e)
    else:
        raise AssertionError('未登记的来源也收下了 support')


def test_add_support_requires_existing_claim(tmp_path):
    led, cid = _led(tmp_path)
    try:
        led.add_support('c-nope', URL, QUOTE)
    except ValueError as e:
        assert '不在账本' in str(e)
    else:
        raise AssertionError('不存在的 claim 也收下了 support')


def test_add_support_requires_quote(tmp_path):
    led, cid = _led(tmp_path)
    try:
        led.add_support(cid, URL, '   ')
    except ValueError as e:
        assert 'quote' in str(e)
    else:
        raise AssertionError('空 quote 也收下了')


# ---------------------------------------------------------------------------
# 三、读回 / CLI
# ---------------------------------------------------------------------------

def test_supports_filters_by_claim(tmp_path):
    led, cid = _led(tmp_path)
    raw = _raw(tmp_path)
    led.add_support(cid, URL, QUOTE, raw_file=str(raw))
    c2 = led.add_claim('另一条结论')
    led.add_source(c2['id'], 'https://www.b-daily.com/x', title='另一篇')
    led.add_support(c2['id'], 'https://www.b-daily.com/x', '另一段引文')
    assert len(led.supports()) == 2
    assert [s['claim_id'] for s in led.supports(cid)] == [cid]
    rec = led.supports(cid)[0]
    assert rec['type'] == 'support' and rec['id'].startswith('sp-')


def test_add_support_cli(tmp_path, capsys):
    led_dir = tmp_path / 'ledger'
    ResearchLedger(str(led_dir)).init()
    rc = LG._main(['add-claim', '--ledger', str(led_dir), '--text', '补贴下调到 1.2 万元'])
    assert rc == 0
    led = ResearchLedger(str(led_dir))
    cid = led.claims()[0]['id']
    rc = LG._main(['add-source', '--ledger', str(led_dir), '--claim-id', cid,
                   '--url', URL, '--title', '补贴通知'])
    assert rc == 0
    raw = _raw(tmp_path)
    rc = LG._main(['add-support', '--ledger', str(led_dir), '--claim-id', cid,
                   '--url', URL, '--quote', QUOTE, '--raw-file', str(raw)])
    assert rc == 0
    out = capsys.readouterr().out.strip().splitlines()[-1]
    row = json.loads(out)
    assert row['type'] == 'support' and row['quote_verified'] is True
    assert ResearchLedger(str(led_dir)).supports(cid)[0]['span'] == row['span']


def test_add_support_cli_missing_args_returns_2(tmp_path):
    led_dir = tmp_path / 'ledger'
    ResearchLedger(str(led_dir)).init()
    rc = LG._main(['add-support', '--ledger', str(led_dir), '--claim-id', 'c1'])
    assert rc == 2