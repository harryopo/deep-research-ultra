# -*- coding: utf-8 -*-
"""v6.158.15：verify_quotes 吃 support 记录——用 raw_ref 把引文绑到具体的 raw 文件。

v6.158.12 的绑定只能靠 source 的 content_sha256 / content_head / title 去 raw 语料里认亲；
source 没带 content 时绑不上 → fail-closed 的 source_unbound。v6.158.14 的 support 记录
（claim→source→quote→span 的 raw_ref）是登记时写死的归档名——直接拿来绑。
"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import verify_quotes as VQ         # noqa: E402
from ledger import ResearchLedger  # noqa: E402

URL = 'https://www.example-a.com/spec'
QUOTE = '纯电动乘用车补贴标准由每辆1.8万元调整为每辆1.2万元'


def _setup(tmp_path, with_support=True, raw_has_quote=True, support_ref='a-1.txt'):
    raw = tmp_path / 'raw'
    raw.mkdir()
    page = f'公告正文。{QUOTE}。其余说明若干。' if raw_has_quote else '毫无引文的正文内容。'
    (raw / 'a-1.txt').write_text(page, encoding='utf-8')
    led = ResearchLedger(str(tmp_path / 'ledger')).init()
    c = led.add_claim(f'据公告，标准为『{QUOTE}』。')
    led.add_source(c['id'], URL, title='公告')      # 没有 content → 靠 content 绑不上
    if with_support:
        led.add_support(c['id'], URL, QUOTE, raw_file=str(raw / 'a-1.txt'),
                        raw_ref=support_ref)
    return led, raw, c['id']


def test_support_raw_ref_binds_claim_quotes(tmp_path):
    led, raw, _cid = _setup(tmp_path)
    res = VQ.check_quotes(str(led.root), str(raw))
    assert res['misses'] == [], res['misses']
    assert res['checked'] == 1


def test_without_support_is_unbound_miss(tmp_path):
    """反向对照：没有 support、source 也没 content → 绑不上 → source_unbound。"""
    led, raw, _cid = _setup(tmp_path, with_support=False)
    res = VQ.check_quotes(str(led.root), str(raw))
    assert len(res['misses']) == 1
    assert res['misses'][0].get('bound') == 'source_unbound'


def test_support_raw_ref_but_quote_missing_still_miss(tmp_path):
    led, raw, _cid = _setup(tmp_path, raw_has_quote=False)
    res = VQ.check_quotes(str(led.root), str(raw))
    assert len(res['misses']) == 1


def test_support_for_other_file_does_not_cover(tmp_path):
    """support 指到 b-1.txt，引文只在 a-1.txt → 不算命中（不认未关联材料）。"""
    led, raw, cid = _setup(tmp_path, with_support=False)
    (raw / 'b-1.txt').write_text('另一份文件的正文，没有任何相关引文。', encoding='utf-8')
    led.add_support(cid, URL, QUOTE, raw_file=str(raw / 'b-1.txt'), raw_ref='b-1.txt')
    res = VQ.check_quotes(str(led.root), str(raw))
    assert len(res['misses']) == 1
    assert res['misses'][0].get('bound') == 'not_in_declared_source'
    assert res['misses'][0].get('seen_elsewhere') is True


def test_bind_sources_to_corpus_includes_support_ref(tmp_path):
    led, raw, cid = _setup(tmp_path)
    corpus = VQ.load_corpus(str(raw))
    bound = VQ.bind_sources_to_corpus(str(led.root), corpus)
    assert cid in bound and any(str(p).endswith('a-1.txt') for p in bound[cid])


def test_ledger_supports_by_claim_reads_support_records(tmp_path):
    led, _raw, cid = _setup(tmp_path)
    got = VQ._ledger_supports_by_claim(str(led.root))
    assert list(got) == [cid]
    assert got[cid][0]['type'] == 'support' and got[cid][0]['raw_ref'] == 'a-1.txt'


def test_support_raw_ref_basename_only(tmp_path):
    """raw_ref 带目录（raw/a-1.txt）时按 basename 对到 corpus 文件。"""
    led, raw, _cid = _setup(tmp_path, support_ref='raw/a-1.txt')
    res = VQ.check_quotes(str(led.root), str(raw))
    assert res['misses'] == []