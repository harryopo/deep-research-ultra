"""v6.158.34：产品代码与 SKILL 文档禁用 emoji（工程规范门）。

用户明确要求：代码、CLI/日志/报告输出、注释、测试断言、代码块一律不要 emoji；
统一用纯文本状态标签（[OK] / [WARN] / [FAIL] / [ERROR] / [INFO] 等）。
本测试用 Unicode 码点范围（源码里不写字面 emoji）扫描产品范围，违规时只报
`path:line U+XXXX`，保证失败信息本身也不含 emoji。

范围说明：
- 扫描 scripts/（含 tests/ 与 fixtures）、SKILL.md、references/、evals/、
  仓库根 README/index/server.py/hooks/tests/CHANGELOG/.ai/HANDOFF。
- 不扫描 docs/dev/ 与 benchmarks/：那是已归档的调研报告与基准原始数据，保留证据原貌。
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
SKILL_ROOT = SCRIPTS.parent
REPO_ROOT = SKILL_ROOT.parents[1]

EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF\u2300-\u23FF\u2B00-\u2BFF\u2139\uFE0F\u200D]"
)


def _candidate_files():
    out = []
    for pat in ("*.py", "*.ps1", "*.sh", "*.json"):
        for p in SCRIPTS.rglob(pat):
            parts = set(p.parts)
            if any(part.startswith(".") for part in parts):
                continue
            if "__pycache__" in parts or "benchmarks" in parts:
                continue
            out.append(p)
    for p in (SKILL_ROOT / "SKILL.md",):
        if p.exists():
            out.append(p)
    refs = SKILL_ROOT / "references"
    if refs.is_dir():
        out.extend(refs.glob("*.md"))
    evals = SKILL_ROOT / "evals"
    if evals.is_dir():
        out.extend(evals.glob("*.json"))
    for name in ("README.md", "index.html", "server.py", "mcp.json",
                 "CHANGELOG.md", ".ai/HANDOFF.md"):
        p = REPO_ROOT / name
        if p.exists():
            out.append(p)
    for sub in ("hooks", "tests"):
        d = REPO_ROOT / sub
        if d.is_dir():
            for pat in ("*.py", "*.sh", "*.ps1"):
                out.extend(d.rglob(pat))
    return sorted(set(out))


def test_information_symbol_is_covered():
    """U+2139 信息符号曾漏出码点范围，回归钉住它必须被门禁识别。"""
    assert EMOJI_RE.search('\u2139'), 'U+2139 应被 EMOJI_RE 拦截'


def test_product_files_have_no_emoji():
    bad = []
    for p in _candidate_files():
        try:
            lines = p.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            continue
        for lineno, line in enumerate(lines, 1):
            for m in EMOJI_RE.finditer(line):
                rel = p.relative_to(REPO_ROOT) if str(p).startswith(str(REPO_ROOT)) else p
                bad.append(f"{rel}:{lineno} U+{ord(m.group(0)):04X}")
    assert not bad, (
        "产品代码/文档里出现 emoji（请改用 [OK]/[WARN]/[FAIL]/[ERROR]/[INFO] 纯文本标签）：\n"
        + "\n".join(bad[:30])
    )


def test_cli_list_output_has_no_emoji():
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "research.py"), "--list"],
        cwd=str(SCRIPTS),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    text = (proc.stdout or "") + (proc.stderr or "")
    hits = EMOJI_RE.findall(text)
    assert not hits, f"--list 输出仍有 emoji：{sorted(set('U+%04X' % ord(c) for c in hits))}"
