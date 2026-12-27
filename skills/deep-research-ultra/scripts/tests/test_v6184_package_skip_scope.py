# -*- coding: utf-8 -*-
"""v6.158.22：打包 skip 对账的口径修复 —— 拿「内核 skipped」对「内核 pytest -rs」。

打 v7.18.0 候选包时包内 run_all_tests 全绿（内核 0 failed），但 skip 对账仍判
「两处来源不一致：pytest 汇总 8 vs run_all_tests 10」——
reconcile 那一步的 `pytest -rs` 只跑内核测试目录（scripts/tests），
而 claimed 却取「全仓合计」（内核 8 + 壳 2 条 mcp 版本守卫）= 10。
口径不同才判的假红。本文件钉住：claimed 只认内核那一行；内核 0 skip 也要过得去。
"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import package_release as PR  # noqa: E402

RUN_ALL_LINES = [
    '!! 内核 scripts/: 2162 passed, 1 failed, 8 skipped',
    'OK 插件壳 tests/: 48 passed, 0 failed, 2 skipped',
    '—— 全仓合计：2210 passed, 1 failed, 10 skipped ——',
]


def test_claimed_uses_kernel_line_not_total():
    assert PR.kernel_skips_from_lines(RUN_ALL_LINES) == 8, \
        'claimed 取成合计 10 就会跟内核 pytest -rs 的 8 判「两处来源不一致」'


def test_kernel_zero_skips_parses_as_zero():
    lines = ['OK 内核 scripts/: 2217 passed, 0 failed',
             'OK 插件壳 tests/: 48 passed, 0 failed, 2 skipped',
             '—— 全仓合计：2265 passed, 0 failed, 2 skipped ——']
    assert PR.kernel_skips_from_lines(lines) == 0


def test_missing_kernel_line_is_minus_one():
    assert PR.kernel_skips_from_lines(['—— 全仓合计：0 passed, 0 failed ——']) == -1


def test_reconcile_accepts_zero_skips():
    """内核 0 条 skip 时 pytest 摘要行不会写 "skipped" → 不该判成「两处来源不一致」。"""
    out = '2169 passed in 812.40s\n'
    reasons, problems = PR.reconcile_skips(out, claimed=0)
    assert reasons == [] and problems == [], problems


def test_reconcile_zero_claimed_but_skips_found_is_problem():
    out = '2169 passed, 1 skipped in 812.40s\n'
    _r, problems = PR.reconcile_skips(out, claimed=0)
    assert any('来源不一致' in p for p in problems), problems