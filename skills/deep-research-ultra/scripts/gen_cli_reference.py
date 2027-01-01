# -*- coding: utf-8 -*-
"""把 research.py 的 argparse 选项渲染成 references/cli-reference.md 里的参数总表。

## 为什么要生成而不是手写（v6.133.0 的起因）

v6.111 把"查阅型内容"从 SKILL.md 迁进 references/ 时，cli-reference.md 只有 74 行、
写的是常用组合。之后 20 多版每版加参数，文档只跟了一半：实测 `research.py` 有 42 个
选项，其中 34 个在文档里一次都没出现（`--facet`、`--export-commands`、
`--cache-ttl` 这些真在派单命令里用的也在其中）。

手写清单必然再次腐烂 —— 判断依据不是"这次我会记得"，而是**没有任何机械判据**
拦着它腐烂。所以这里跟 `sync_test_counts.py` 同一个办法：由代码生成，由测试对账。

## 用法

    python gen_cli_reference.py            # 重写文档里的生成块
    python gen_cli_reference.py --check    # 只核对，不一致则退出码 1（给测试用）

生成块在文档里由 `<!-- CLI-OPTIONS:BEGIN -->` / `<!-- CLI-OPTIONS:END -->` 包住，
块外的散文仍手写。解析 `--help` 文本而不是 import `research.py` 的 parser：
后者把 argparse 建在 `main()` 里，为了生成一张表去重构主入口不划算，
而 argparse 的输出格式是稳定的（2 空格缩进 + 24 列帮助起始 + 续行同列）。
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
SKILL = SCRIPTS.parent
DOC = SKILL / "references" / "cli-reference.md"
BEGIN = "<!-- CLI-OPTIONS:BEGIN -->"
END = "<!-- CLI-OPTIONS:END -->"

# argparse 的续行缩进：帮助文本从第 24 列起（max_help_position 默认 24）。
# 用"≥ 20 空格"而不是精确 24，是为了容忍不同 Python 版本对最长选项的排版差异。
_CONT_INDENT = 20


def help_text() -> str:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["COLUMNS"] = "100"          # 少换几行，解析更稳（不影响内容）
    r = subprocess.run([sys.executable, "-X", "utf8", str(SCRIPTS / "research.py"), "--help"],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", cwd=str(SCRIPTS), env=env, timeout=120)
    if r.returncode != 0:
        raise SystemExit(f"research.py --help 失败（退出码 {r.returncode}）：{r.stderr[-500:]}")
    return r.stdout


def parse_options(text: str):
    """返回 [(section, 选项串, 说明)]，按 --help 里的出现顺序。"""
    out = []
    section = ""
    cur = None                       # [section, opts, help_lines]
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        stripped = line.strip()
        indent = len(line) - len(line.lstrip())

        # 章节头（列 0、以冒号结尾）：positional arguments: / options:
        if indent == 0 and stripped.endswith(":"):
            if cur:
                out.append(cur)
                cur = None
            section = stripped[:-1]
            continue

        # 新条目：选项行（缩进 ≤4 且以 - 开头），或位置参数行（缩进 ≤4 的裸词）
        is_entry = (indent <= 4) and (
            stripped.startswith("-") or
            (section == "positional arguments" and not stripped.startswith("-"))
        )
        if is_entry:
            if cur:
                out.append(cur)
            m = re.match(r"^(\S.*?)\s{2,}(\S.*)$", stripped)
            if m and not stripped.startswith("{"):
                opts, rest = m.group(1), m.group(2)
            else:
                opts, rest = stripped, ""
            cur = [section, opts, [rest] if rest else []]
            continue

        # 帮助文本的续行（argparse 把续行排在第 24 列）
        if cur is not None and indent >= _CONT_INDENT:
            cur[2].append(stripped)
            continue

        # 其余（usage 续行、epilog、示例）不属于任何条目
        if cur:
            out.append(cur)
            cur = None
    if cur:
        out.append(cur)
    return [(s, o, " ".join(h).strip()) for s, o, h in out]


def render() -> str:
    rows = parse_options(help_text())
    pos = [r for r in rows if r[0] == "positional arguments"]
    opt = [r for r in rows if r[0] != "positional arguments"]

    lines = [BEGIN]
    lines.append("<!-- 本块由 scripts/gen_cli_reference.py 生成，勿手改；"
                 "改了会被 tests/test_v6133_cli_reference_sync.py 判红 -->")
    lines.append("")
    lines.append("### 参数总表（共 %d 项，由 `research.py --help` 生成）" % len(rows))
    lines.append("")
    if pos:
        lines.append("**位置参数**")
        lines.append("")
        lines.append("| 参数 | 说明 |")
        lines.append("| --- | --- |")
        for _, o, h in pos:
            lines.append("| `%s` | %s |" % (o, h or "—"))
        lines.append("")
    lines.append("**选项**")
    lines.append("")
    lines.append("| 选项（含取值） | 说明 |")
    lines.append("| --- | --- |")
    for _, o, h in opt:
        lines.append("| `%s` | %s |" % (o, (h or "—").replace("|", "\\|")))
    lines.append("")
    lines.append(END)
    return "\n".join(lines)


def splice(doc: str, block: str) -> str:
    if BEGIN not in doc or END not in doc:
        raise SystemExit(f"文档里找不到生成块标记 {BEGIN} / {END}：{DOC}")
    head = doc.split(BEGIN)[0]
    tail = doc.split(END, 1)[1]
    return head + block + tail


def main(argv=None):
    ap = argparse.ArgumentParser(description="生成 / 核对 cli-reference.md 的参数总表")
    ap.add_argument("--check", action="store_true", help="只核对，不一致退出 1")
    a = ap.parse_args(argv)
    doc = DOC.read_text(encoding="utf-8")
    want = splice(doc, render())
    if a.check:
        if doc.strip() != want.strip():
            bad = [line for line in want.splitlines() if line not in doc.splitlines()]
            print("cli-reference.md 的参数总表已过期（%d 行不在文档里）。" % len(bad))
            print("重生成：python scripts/gen_cli_reference.py")
            for line in bad[:6]:
                print("  + " + line[:120])
            return 1
        print("cli-reference.md 参数总表与 --help 一致 [OK]")
        return 0
    if doc.strip() == want.strip():
        print("无需改动：参数总表已是最新。")
        return 0
    DOC.write_text(want, encoding="utf-8", newline="\n")
    print("已重写 %s 的参数总表。" % DOC)
    return 0


if __name__ == "__main__":
    sys.exit(main())
