# -*- coding: utf-8 -*-
"""v6.130：--demote 与主对账同口径认三种引号形态（『』/「」/“”）。

R5 基准实证：子 Agent 引号形态随机（「」/“”混用），--demote 的段落定位只认
『』——12 段 MISS 被迫 Lead 手动走 set-status --text。修复后三形态一律可降级，
命中段不误伤。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

from verify_quotes import _demote_in

HIT = 'this quote exists in raw verbatim and is long enough to count.'
MISS = 'this fragment never existed in any raw archive at all.'


def _make_env(tmp_path, open_c, close_c):
    """微型账本 + 假 raw：命中段与 MISS 段都用指定引号形态。"""
    led = tmp_path / 'ledger'
    led.mkdir()
    text = (f'事实甲{open_c}{HIT}{close_c}'
            f'事实乙{open_c}{MISS}{close_c}')
    entry = json.dumps({'type': 'claim', 'id': 'c-t1', 'text': text,
                        'topic': 'T', 'status': 'pending'}, ensure_ascii=False)
    (led / 'ledger.jsonl').write_text(entry + '\n', encoding='utf-8')
    raw = tmp_path / 'raw'
    raw.mkdir()
    (raw / 'a.txt').write_text('archive page: ' + HIT, encoding='utf-8')
    return led, raw


def test_demote_in_handles_all_three_forms(tmp_path):
    """三形态 MISS 段统一降级，命中段原样——统一游标不吞文本。"""
    miss_folds = {MISS}
    for open_c, close_c in (('『', '』'), ('「', '」'), ('\u201c', '\u201d')):
        text = f'事实甲{open_c}{HIT}{close_c}事实乙{open_c}{MISS}{close_c}'
        out, n = _demote_in(text, miss_folds, '存档通道错配，待补档')
        assert n == 1, f'{open_c}: 应降级 1 段，实得 {n}'
        assert f'〔{MISS}——存档通道错配，待补档〕' in out
        assert f'{open_c}{HIT}{close_c}' in out, '命中段被误伤'
        assert f'{open_c}{MISS}{close_c}' not in out
        assert '事实甲' in out and '事实乙' in out, '游标吞文本'


@pytest.mark.parametrize('open_c,close_c', [('「', '」'), ('\u201c', '\u201d')])
def test_demote_end_to_end_non_coren_forms(tmp_path, open_c, close_c):
    """端到端：--demote 后「」/“”形态 MISS 降级、复核 MISS 归零（R5 实证场景）。"""
    led, raw = _make_env(tmp_path, open_c, close_c)
    r = subprocess.run(
        [sys.executable, str(SCRIPTS / 'verify_quotes.py'),
         '--ledger', str(led), '--raw', str(raw), '--demote'],
        capture_output=True, text=True, encoding='utf-8')
    assert r.returncode == 0, (r.stdout or '') + (r.stderr or '')
    assert '复核' in r.stderr and '剩余 MISS 0 处' in r.stderr, r.stderr
    e = json.loads((led / 'ledger.jsonl').read_text(encoding='utf-8').splitlines()[0])
    assert f'〔{MISS}——存档通道错配，待补档〕' in e['text']
    assert f'{open_c}{MISS}{close_c}' not in e['text']
