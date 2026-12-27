# -*- coding: utf-8 -*-
"""`scan_corpus_secrets.py` 的四条边界。

为什么这条门存在：2026-12-13 一次 push 被 GitHub 拦下，原因是一个抓取来的网页
样本里嵌着第三方 Mapbox 公开令牌。拦在 push 那一刻的代价是**重写 16 个提交**。
这件事本该在提交前就被看见。

四条测试各守一个方向：
1. 当前仓库 0 命中（真跑，不是 mock）
2. 真形态能被抓到（否则这道门是装饰）
3. 占位符不被误伤（否则白名单会被人加到失效）
4. 不是 git 检出时**明说没检查**，不许报通过
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

S = Path(__file__).resolve().parents[1]
SCRIPT = S / "scan_corpus_secrets.py"
if str(S) not in sys.path:
    sys.path.insert(0, str(S))

import scan_corpus_secrets as SCS  # noqa: E402

REPO = Path(__file__).resolve().parents[4]


def test_repo_is_clean_now():
    # 这条测的是「跟踪文件里没有凭据形态」，真实前提是 **git 可调**（扫的是
    # `git ls-files` 的清单），不是 `.git` 目录在不在。v6.156.1 前的判据是后者，
    # 于是「有 .git、没 PATH 里的 git」时会红 —— 红的原因不是仓库有凭据，是测试
    # 问错了问题。本机正是这个状态：git 在 C:\\Program Files\\Git\\cmd\\，
    # 不在 PATH，用 DRUX_GIT 指过去就能真扫。
    import shutil as _sh
    # v6.158.22：先看「是不是 git 检出」再看 git 可不可调。
    # 打包后的包（解压目录）里没有 .git，但机器上 git 是可调的 —— 旧顺序
    # (只判 git 可调) 在包里照跑 scan → 脚本明说「不是 git 检出、这次没检查」
    # exit 2 → 本测试报「仓库里有够真的凭据形态」（断言假装在说仓库有凭据）。
    # 包里没有 .git 是环境事实，不是凭据问题 → 该 skip（理由含「需要 git 检出」）。
    if not (REPO / ".git").exists():
        pytest.skip("需要 git 检出（扫的是跟踪文件清单）；包里没有 .git")
    if _sh.which(SCS._git_exe()) is None:
        pytest.skip("有 .git 但 git 不可调（设 DRUX_GIT 指到 git 全路径可让本测试真跑）")
    r = subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT)],
                       cwd=str(REPO), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=600)
    assert r.returncode == 0, "仓库里有够真的凭据形态：\n" + (r.stdout or "")[-1500:]
    assert "0 处" in r.stdout


def test_it_catches_a_realistic_token():
    """把真形态的形状喂进去 —— 抓不到就说明这道门什么也没挡。"""
    fake = "x" + " " + "pk." + "aB3" * 30
    hits = SCS.scan_text(fake)
    assert len(hits) == 1, hits
    assert hits[0][0] == "Mapbox 令牌"

    aws = SCS.scan_text("key = AKIA" + "Q" * 16)
    assert aws and aws[0][0] == "AWS 访问键"


def test_placeholders_are_not_hits():
    """文档里的填充占位不该拦 —— 拦了就会有人把整条门加白名单加到失效。"""
    for text in ("tvly-" + "x" * 21,
                 "pk.REDACTED_TOKEN",
                 "TAVILY_API_KEY=sk-YOUR_KEY_HERE"):
        assert SCS.scan_text(text) == [], "误伤占位符：%r" % text


def test_private_key_header_is_always_a_hit():
    """私钥头不适用占位符白名单：真实事故里连头一起抄进文档很常见。

    这里的字面量刻意拆开拼接 —— 整段写进来，本文件自己就会被扫描门抓到
    （这条门对准的正是「文件里躺着一段私钥头」）。第一次写这条测试时就是这么
    被自己抓住的，改测试而不是给门开白名单。
    """
    header = "-----BEGIN " + "RSA PRIVATE KEY-----"
    hits = SCS.scan_text(header)
    assert hits and hits[0][0] == "私钥块"


def test_non_git_dir_says_not_checked():
    """拿不到跟踪文件清单时，必须说「没检查」，不能报通过。"""
    with tempfile.TemporaryDirectory() as d:
        r = subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT)],
                           cwd=d, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=120)
    assert r.returncode == 2, "非 git 目录应退 2（未检查），实际 %d" % r.returncode
    assert "没检查" in (r.stdout or ""), r.stdout


def test_git_missing_also_says_not_checked(monkeypatch):
    """git 不在 PATH 时必须走同一条降级分支，而不是抛 FileNotFoundError。

    v6.156.1 修：`subprocess.run(["git", ...])` 抛 OSError 时原本会直接崩，
    写好的 (None, None) 降级路径永远走不到。这条用 monkeypatch 模拟「机器上
    没有 git」——本机正是这个状态（git 在 C:\\Program Files\\Git\\cmd\\，
    不在 PATH），所以它同时也是真实环境的回归。
    """
    def boom(*a, **kw):
        raise FileNotFoundError(2, "系统找不到指定的文件。")

    monkeypatch.setattr(SCS.subprocess, "run", boom)
    root, files = SCS.tracked_files()
    assert root is None and files is None


def test_git_exe_respects_env(monkeypatch):
    """DRUX_GIT 能指定 git 全路径 —— 否则本机的凭据门永远只是「没检查」。"""
    monkeypatch.setenv("DRUX_GIT", r"C:\Program Files\Git\cmd\git.exe")
    assert SCS._git_exe() == r"C:\Program Files\Git\cmd\git.exe"
    monkeypatch.delenv("DRUX_GIT", raising=False)
    assert SCS._git_exe() == "git"
