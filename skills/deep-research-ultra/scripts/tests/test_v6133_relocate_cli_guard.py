# -*- coding: utf-8 -*-
"""v6.133.0：relocate_anchors.py 的参数必须被校验，不能"看不懂就当没看见"。

背景：这脚本会**一次重写** verify_boundary_pins.py 的 CLAIMED / EQUIVALENT /
PIN_ANCHORS 三张行号表。v6.127 入库时用手工扫 argv（`'--dry-run' in argv`）实现，
后果是 `--help` 被静默忽略、然后**直接按写入模式执行**；拼错的参数同样被忽略。
（本次梳理真的踩到：`relocate_anchors.py --help` 输出的是 `edits: 0, miss: 0`。）

一个改写行号的维护脚本，"看不懂的参数当没看见"是最不该有的行为。这里钉三件事：
①`--help` 可用；②未知参数以退出码 2 拒绝；③`--dry-run` 真的不落盘。
"""
from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
SCRIPT = SCRIPTS / "relocate_anchors.py"
PINS = SCRIPTS / "tests" / "verify_boundary_pins.py"


def _run(*args):
    return subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT), *args],
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", cwd=str(SCRIPTS), timeout=120)


def test_help_works_and_does_not_execute():
    """--help 必须打印用法并以 0 退出；不能顺手把表改一遍。"""
    before = PINS.read_bytes()
    r = _run("--help")
    assert r.returncode == 0, f"--help 退出码 {r.returncode}：{r.stderr[-300:]}"
    assert "--dry-run" in r.stdout and "usage:" in r.stdout
    assert PINS.read_bytes() == before, "--help 不该动任何文件"


def test_unknown_argument_is_refused():
    """拼错的参数必须以 2 拒绝——此前会被忽略并以写入模式执行。"""
    before = PINS.read_bytes()
    r = _run("--drry-run")
    assert r.returncode == 2, f"未知参数应退出 2，实得 {r.returncode}"
    assert PINS.read_bytes() == before, "被拒的参数不该改动文件"


def test_dry_run_does_not_write():
    """--dry-run 只打印：文件字节必须完全不变。"""
    before = hashlib.sha256(PINS.read_bytes()).hexdigest()
    r = _run("--dry-run")
    assert r.returncode == 0, r.stderr[-300:]
    assert "edits:" in r.stdout
    assert hashlib.sha256(PINS.read_bytes()).hexdigest() == before
