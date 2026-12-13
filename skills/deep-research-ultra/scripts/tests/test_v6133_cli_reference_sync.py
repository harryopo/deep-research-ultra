# -*- coding: utf-8 -*-
"""v6.133.0：cli-reference.md 的参数总表必须与 `research.py --help` 一致。

背景：v6.111 把查阅型内容迁进 references/ 之后，二十多版每版加参数，文档只跟了一半 ——
实测 42 个 add_argument（加自动的 -h 共 43 个选项）里有 34 个在文档里一次都没出现，
`--facet`、`--export-commands` 这些**真写在派单命令里**的也在其中。

所以这张表改成生成 + 对账：谁改了 help 却没重生成，这里就红。
这不是洁癖——"文档说支持 X，其实早改名了"这种错，靠人读一遍发现不了。
"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
SKILL = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))

import gen_cli_reference as gen


def test_doc_table_is_in_sync_with_help():
    """生成块与 --help 逐字一致（不一致时 gen 会打印该补哪些行）。"""
    assert gen.main(["--check"]) == 0, (
        "cli-reference.md 的参数总表过期了：python scripts/gen_cli_reference.py 重生成")


def test_the_options_that_were_missing_are_actually_documented():
    """把当初漏掉的那几个真·用户面参数钉住，防止再被删回去。

    只钉"它们出现过"这一层：说明文案仍以 --help 为准（上面那条比对着）。
    """
    doc = (SKILL / "references" / "cli-reference.md").read_text(encoding="utf-8")
    for opt in ("--facet", "--export-commands", "--cache-ttl", "--plan-only",
                "--source-query", "--theme-query", "--env-profile"):
        assert f"`{opt}" in doc, f"参数总表里缺 {opt}"


def test_positional_argument_is_listed():
    """位置参数 query 也要在表里——生成器第一版只顾着抓 `-` 开头的行，把它漏了。"""
    doc = (SKILL / "references" / "cli-reference.md").read_text(encoding="utf-8")
    assert "| `query` |" in doc


def test_generator_is_idempotent():
    """连跑两次生成块不变（防止生成结果里带时间戳之类的不稳定内容）。"""
    first = gen.render()
    second = gen.render()
    assert first == second
