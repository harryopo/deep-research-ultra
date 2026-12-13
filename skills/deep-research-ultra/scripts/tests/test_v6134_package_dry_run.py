# -*- coding: utf-8 -*-
"""`package_release.py --dry-run` 必须「不写盘」且「真的核对到内容」这两件事同时成立。

## 为什么单独钉它

v6.134.0 之前，`--dry-run` 分支只跳过**写入**，却没跳过下面 `zipfile.ZipFile(out)`
的读取 —— 于是它在一台干净仓库上直接 `FileNotFoundError` 崩掉。更糟的是
`test_v699_package_release.py` 只测了 `--help` 与几个纯函数，**没测 dry-run**，
所以这个崩掉的分支一路绿着进了仓库。

这条测试守的不是「dry-run 能跑」，而是那个更隐蔽的形状：
**拿一个没被创建的文件去核对**。所以第 3 条用源码形态钉住
「archive 只做一次、两条路径共用同一份字节」。
"""
from __future__ import annotations

import io
import re
import subprocess
import sys
import tokenize
from pathlib import Path

import pytest

S = Path(__file__).resolve().parents[1]
if str(S) not in sys.path:
    sys.path.insert(0, str(S))

import package_release as PR  # noqa: E402

PROBE = "v0.0.0-dryrun-probe"


def _require_git():
    """这个话题本身依赖 git：`--dry-run` 也要跑 `git archive HEAD`。

    包里（`git archive` 产物）没有 `.git`，这两条必然失败 —— 那不是缺陷，
    是环境不成立。用项目已有的守卫措辞，别新增理由（否则 skip 对账会判
    「无法解释的 skip」）。
    """
    if not (PR.REPO / ".git").exists():
        pytest.skip("需要 git 检出（dry-run 靠 git archive HEAD 造包）；包里没有 .git")


def test_dry_run_exits_clean_and_writes_no_zip():
    """不崩、不落盘 —— 崩掉的分支会在这里以非零退出码或 Traceback 暴露。"""
    _require_git()
    probe = PR.DIST / ("deep-research-ultra-%s.candidate.zip" % PROBE)
    assert not probe.exists(), "探针包名撞上了真实产物，换个版本号"

    r = subprocess.run(
        [sys.executable, "-X", "utf8", str(Path(PR.__file__)), "--version", PROBE,
         "--dry-run"],
        cwd=str(PR.REPO), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=600)
    out = (r.stdout or "") + (r.stderr or "")

    assert "Traceback" not in out, "dry-run 又崩了：\n" + out[-1500:]
    assert r.returncode == 0, "dry-run 非零退出：\n" + out[-1500:]
    assert not probe.exists(), "dry-run 落盘了：%s" % probe.name


def test_dry_run_reaches_the_content_checks():
    """「不崩」还不够 —— 它必须真的走到结构与内容核对那一屏。"""
    _require_git()
    r = subprocess.run(
        [sys.executable, "-X", "utf8", str(Path(PR.__file__)), "--version", PROBE,
         "--dry-run"],
        cwd=str(PR.REPO), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=600)
    out = r.stdout or ""

    assert "【结构】" in out, "没走到结构核对：\n" + out[-1500:]
    assert re.search(r"关键文件 \d+/\d+", out), "没核对关键文件清单"
    assert "关键修复在包里" in out, "没核对关键修复的内容"
    assert "结构核对通过" in out or "不可用" in out, "核对没有结论"


def _code_only(src: str) -> str:
    """把注释切掉，只留真正会被执行的源码（保留原有空格与缩进）。

    不这么做的话，注释里写一句「以前这里是 zipfile.ZipFile(out)」就会把
    计数断言骗过去 —— 而注释恰恰是最容易被复制粘贴的地方。
    用 tokenize 找注释列而不是 `line.split("#")`：字符串里的 `#` 不是注释，
    拆错一次就会把 URL 或色值切开。
    """
    cut = {tok.start[0]: tok.start[1]
           for tok in tokenize.generate_tokens(io.StringIO(src).readline)
           if tok.type == tokenize.COMMENT}
    lines = src.splitlines()
    return "\n".join(lines[i - 1][:cut[i]].rstrip() if i in cut else lines[i - 1]
                     for i in range(1, len(lines) + 1))


def test_archive_is_built_once_and_shared_by_both_paths():
    """源码形态：archive 只跑一次、dry-run 与真打包共用同一份字节。

    这条钉的是原始 bug 的形状 —— 只要再出现「dry-run 跳过写入、
    却仍用 out 路径去 open」，两个断言之一必然红。
    """
    code = _code_only(Path(PR.__file__).read_text(encoding="utf-8"))

    assert "io.BytesIO(data)" in code, "结构核对没从内存字节读，dry-run 会再去 open 文件"
    assert code.count("zipfile.ZipFile(out)") == 1, (
        "用 out 打开 zip 的地方不止「包内验证」一处 —— 说明结构核对又回头读文件了")
    assert code.count('"git", "archive"') == 1, "git archive 出现了多次，两条路径没共用字节"
