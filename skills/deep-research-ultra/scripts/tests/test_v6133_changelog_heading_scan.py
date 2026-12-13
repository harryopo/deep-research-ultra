# -*- coding: utf-8 -*-
"""v6.133.0：CHANGELOG 版本标题被扫描静默跳过的盲区。

v6.125–v6.132 八版把标题写成两段式（`## v6.132（…）`、`## v6.125–v6.128（…）`），
而 `_sections_with_measured` 的正则 `_VER` 要求三段式 `vX.Y.Z`，于是八段一条也没被
扫到 ——「扫不到」与「没写实测」返回值完全相同，provenance 门一直显示通过，
而那八段写进去的数字从未被登记核对。

这里钉四件事：①两段式标题必须被 `_sections_skipped_by_scanner` 点名；
②三段式不被误报；③仓库里真实的 CHANGELOG 没有盲区（这道是防复发的守卫）；
④v6.84.0 门槛以下的历史标题不追（与正向检查同一边界，避免为了过门去改历史）。
"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
REPO = SCRIPTS.parents[2]          # scripts -> deep-research-ultra -> skills -> 仓库根
sys.path.insert(0, str(SCRIPTS))

from preflight import _sections_skipped_by_scanner


def test_two_part_heading_is_reported_not_skipped():
    """两段式标题必须被点名——这正是当初没人发现的原因。"""
    fake = (
        "# CHANGELOG\n\n"
        "## v6.132（2026-11-18）— 查询词机械精炼层\n\n实测 20/20 条超长。\n\n"
        "## v6.125–v6.128（2026-11-15）— 四连\n\n实测 1545 项。\n"
    )
    got = _sections_skipped_by_scanner(fake)
    assert got == ["v6.132", "v6.125"], (
        "两段式/区间式标题必须出现在跳过清单里，否则扫描盲区不可见：%r" % got)


def test_three_part_headings_are_not_reported():
    """三段式标题归正向检查管，这里不该重复报。"""
    fake = (
        "## v6.132.0（2026-11-18）— 精炼层\n\n实测 20/20。\n\n"
        "## v6.128.0（2026-11-15）— 四连\n"
    )
    assert _sections_skipped_by_scanner(fake) == []


def test_real_changelog_has_no_scan_blind_spot():
    """守卫：仓库里的 CHANGELOG 不能出现扫描看不见的版本段。

    这条会在有人再次把标题写成 `## v6.134` 时立刻变红——而不是等三个月后
    有人偶然发现"有八段从来没登记过"。
    """
    text = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
    got = _sections_skipped_by_scanner(text)
    assert got == [], (
        "这些版本段的标题不是三段式，provenance 扫描看不见它们：%r" % got)


def test_below_baseline_history_is_not_pursued():
    """门槛以下的历史标题不追：与正向检查同一边界，不为过门去改旧账。"""
    fake = "## v6.5（2026-04-01）— 早期两段式写法\n\n实测 3 项。\n"
    assert _sections_skipped_by_scanner(fake) == []
