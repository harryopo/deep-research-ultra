# -*- coding: utf-8 -*-
"""v6.125：B9 写侧规范化——merge 后自动对 raw/*.txt 去标签写回。

子 Agent 引文来自渲染文本，raw 存 curl HTML 壳——跨形态比对假 MISS
（R1-R3 三轮实证，R3 降级 50 段 / R4 降级 28 段）。v6.117 修读侧，
v6.125 补写侧：存档与引文形态天然一致，原始存 .bak 不丢。
"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

from ledger import ResearchLedger, _normalize_raw_after_merge

HTML_PAGE = (
    '<!DOCTYPE html><html><head><title>测试页</title>'
    '<style>body{color:red}</style></head><body>'
    '<div><p>Agent 时代 Linux 运维的第一原则是可观测性优先。</p>'
    '<script>alert("skip me")</script>'
    '<p>声明式管理已经取代了手工操作。</p></div></body></html>'
)


def _make_ledger(tmp_path):
    sess = tmp_path / 'session'
    raw = sess / 'raw'
    raw.mkdir(parents=True)
    return ResearchLedger(sess), raw


def test_html_raw_normalized_and_backup_kept(tmp_path):
    """HTML 壳 raw：去标签写回 + .html.bak 保留原始 + script/style 内容丢弃。"""
    ledger, raw = _make_ledger(tmp_path)
    (raw / 'page.txt').write_text(HTML_PAGE, encoding='utf-8')
    _normalize_raw_after_merge(ledger)
    out = (raw / 'page.txt').read_text(encoding='utf-8')
    assert '<div>' not in out and '<p>' not in out, '块级标签应全部去除'
    assert '可观测性优先' in out and '声明式管理' in out, '正文文本保留'
    assert 'skip me' not in out, 'script 内容丢弃'
    bak = raw / 'page.html.bak'
    assert bak.exists(), '原始存 .bak'
    assert '<html>' in bak.read_text(encoding='utf-8'), 'bak 是原始 HTML'


def test_plain_raw_untouched(tmp_path):
    """已是渲染文本的 raw 不动（不产生 .bak）。"""
    ledger, raw = _make_ledger(tmp_path)
    (raw / 'plain.txt').write_text('纯文本调研存档，无任何标签。', encoding='utf-8')
    _normalize_raw_after_merge(ledger)
    assert (raw / 'plain.txt').read_text(encoding='utf-8') == '纯文本调研存档，无任何标签。'
    assert not list(raw.glob('*.bak')), '纯文本不应产生备份'


def test_idempotent_no_double_backup(tmp_path):
    """二次调用幂等：已规范化文件不再检测为 HTML（新写回的是纯文本）。"""
    ledger, raw = _make_ledger(tmp_path)
    (raw / 'page.txt').write_text(HTML_PAGE, encoding='utf-8')
    _normalize_raw_after_merge(ledger)
    n_bak_1 = len(list(raw.glob('*.bak')))
    _normalize_raw_after_merge(ledger)
    assert len(list(raw.glob('*.bak'))) == n_bak_1, '备份不应翻倍'
    out = (raw / 'page.txt').read_text(encoding='utf-8')
    assert '<html>' not in out, '写回文本仍是规范化形态'
