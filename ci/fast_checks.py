#!/usr/bin/env python3
"""离线快检：ruff 最低致命规则 + 未使用导入/变量等扩展规则 + 若干不触网的回归文件（v6.162.0）。

供本地与 `.github/workflows/ci-quick.yml` 共用，不替代全量 `run_all_tests.py`。
- ruff：优先 PATH 里的 ruff，其次 `python -m ruff`，再用 `uv tool run --from ruff==0.17.8`；
  都没有则明确报 [ERROR] 并返回 2。规则集以仓库根 `ruff.toml` 为准。
- pytest：只跑显式列出的离线回归文件，`-m "not slow"`，不访问网络、不消耗额度。
"""
from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPTS_TESTS = REPO / "skills" / "deep-research-ultra" / "scripts" / "tests"
QUICK_TESTS = [
    "test_v6160_plan_audit_fixes.py",
    "test_v6159_selfeval_fixes.py",
    "test_v6231_handshake_budget.py",
    "test_v653_egress_canary.py",
    "test_v6244_sogou_relative_and_vrwrap.py",
    "test_v6161_iteration_fixes.py",
    "test_v6162_iteration_fixes.py",
    "test_v6163_body_e2e_fixes.py",
    "test_v6164_portability_and_install.py",
    "test_v6165_external_research.py",
    "test_v6166_report_audit.py",
    "test_v6167_claim_support_edges.py",
    "test_v6167_report_audit_edges.py",
    "test_v6168_claim_support_numeric_links.py",
    "test_v6168_report_links_alias.py",
    "test_v6169_collab_context.py",
    "test_v6170_collab_hardening.py",
]


def _ruff_cmd() -> list[str] | None:
    exe = shutil.which("ruff")
    if exe:
        return [exe]
    if importlib.util.find_spec("ruff") is not None:
        return [sys.executable, "-m", "ruff"]
    uv = shutil.which("uv")
    if uv:
        return [uv, "tool", "run", "--from", "ruff==0.17.8", "ruff"]
    return None


def main() -> int:
    ruff = _ruff_cmd()
    if not ruff:
        print("[ERROR] 未找到 ruff：请先安装 `pip install ruff` 或 `uv tool install ruff`")
        return 2
    print("[INFO] ruff check .")
    rc = subprocess.call(ruff + ["check", ".", "--output-format", "concise"], cwd=REPO)
    if rc != 0:
        print(f"[ERROR] ruff 未通过（rc={rc}）")
        return rc

    files = [str(SCRIPTS_TESTS / name) for name in QUICK_TESTS
             if (SCRIPTS_TESTS / name).exists()]
    missing = [name for name in QUICK_TESTS if not (SCRIPTS_TESTS / name).exists()]
    if missing:
        print(f"[WARN] 快检清单缺文件（可能被重命名）：{missing}")
    print(f"[INFO] 离线 pytest：{len(files)} 个文件（-m 'not slow'）")
    return subprocess.call(
        [sys.executable, "-m", "pytest", "-q", "--tb=short", "-m", "not slow", *files],
        cwd=REPO)


if __name__ == "__main__":
    raise SystemExit(main())
