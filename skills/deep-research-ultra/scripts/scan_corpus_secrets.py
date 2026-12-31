# -*- coding: utf-8 -*-
"""提交前扫一遍跟踪文件：有没有「够真、能用」的凭据形态混进来。

## 为什么要在提交前扫，而不是等 GitHub 拦

GitHub 的 push protection 确实会拦，但它拦在 **push 那一刻** —— 这时提交哈希
已经生成，能做的只剩重写历史。2026-12-13 这次就是这样：一个抓取来的网页样本里
嵌着第三方 Mapbox **公开**令牌（`pk.` 前缀，载荷是 `{"u":…,"a":…}`，属于被采
网站，不是本项目的凭据），push 被拒，最后重写了 16 个提交才推上去。

它还有个副作用更麻烦：**「有 secret」这条报告不区分文件类型**，于是语料目录里
的假 key 和真凭据长一个样，靠人肉判断。

## 判据边界（宁窄不宽）

只报**够长、够真**的形态：`sk-` 至少 32 位、Mapbox 至少 60 位、Tavily 至少 20 位。
语料里那些 `tvly-xxxxxxxx`、`sk-test-…` 是注入样本的一部分，**不该拦** ——
把假的也拦掉，这条门很快就会被人加白名单加到失效。

没法扫时（不是 git 检出）**明说没检查**，不报通过：空集合不等于没有问题。

用法：
    python scan_corpus_secrets.py          # 0 处 → exit 0；命中 → exit 1；没法扫 → exit 2
"""
from __future__ import annotations

import re
import os
import subprocess
import sys
from pathlib import Path

PATTERNS = [
    ("Mapbox 令牌", r"\b(?:pk|sk)\.[A-Za-z0-9_\-.=]{60,}"),
    ("AWS 访问键", r"\bAKIA[0-9A-Z]{16}\b"),
    ("GitHub 令牌", r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    ("GitHub 细粒度令牌", r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    ("OpenAI 风格密钥", r"\bsk-[A-Za-z0-9]{32,}"),
    ("Stripe 密钥", r"\bsk_live_[A-Za-z0-9]{20,}"),
    ("Slack 令牌", r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
    ("Google API 键", r"\bAIza[0-9A-Za-z_\-]{35}"),
    ("Tavily 密钥", r"\btvly-[A-Za-z0-9]{20,}"),
    ("私钥块", r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]

# 明确的占位符写法：命中这些就放过。加白名单要克制 —— 每加一条，
# 门就少挡一类真实事故。
PLACEHOLDER_WORDS = ("REDACTED", "YOUR", "EXAMPLE", "DUMMY", "PLACEHOLDER", "CHANGEME")


def is_placeholder(match: str) -> bool:
    """判断这处命中是不是文档里的假 key。"""
    body = re.sub(r"^[A-Za-z_]+[-.]", "", match)
    if body and set(body) <= {"x", "X"}:
        return True                      # tvly-xxxx 这类填充占位
    up = match.upper()
    return any(w in up for w in PLACEHOLDER_WORDS) or "<" in match


def scan_text(text: str):
    """返回 [(名称, 命中字符串)]。"""
    hits = []
    for name, pat in PATTERNS:
        for m in re.finditer(pat, text):
            if not is_placeholder(m.group(0)):
                hits.append((name, m.group(0)))
    return hits


def _git_exe() -> str:
    """git 可执行文件。默认 `git`；环境变量 DRUX_GIT 可指定全路径。

    本机 git 在 C:\\Program Files\\Git\\cmd\\git.exe 而不在 PATH —— 不设这个
    入口，凭据扫描门就只能退化成「没检查」。让路径可注入，门才是真在跑。
    """
    return os.environ.get("DRUX_GIT") or "git"


def tracked_files() -> tuple[Path, list[Path]] | tuple[None, None]:
    """拿跟踪文件清单；拿不到就 (None, None) —— 调用方据此说「没检查」。

    v6.156.1：git 不在 PATH 时 `subprocess.run` 抛 FileNotFoundError，而下面的
    降级分支在它之后——异常先到，降级永远走不到，脚本直接崩（退 1）。一个安全
    扫描门在「环境里没有 git」这种情况下崩掉，比报错更糟：它看起来像门坏了，
    而不是像门说了句「这次没检查」。两次调用都套 OSError。
    """
    try:
        r = subprocess.run([_git_exe(), "rev-parse", "--show-toplevel"],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace")
    except OSError:
        return None, None
    if r.returncode != 0:
        return None, None
    root = Path(r.stdout.strip())
    try:
        names = subprocess.run([_git_exe(), "ls-files", "-z"], cwd=str(root),
                               capture_output=True).stdout
    except OSError:
        return None, None
    return root, [root / n for n in names.decode("utf-8", "replace").split("\0") if n]


def mask(s: str) -> str:
    return s[:10] + "…" if len(s) > 10 else s


def main() -> int:
    root, files = tracked_files()
    if files is None:
        print("[NOTE] 这里不是 git 检出：拿不到跟踪文件清单 —— **这次没检查**，"
              "不要当成通过。")
        return 2
    scanned = skipped = 0
    found = []
    for p in files:
        try:
            raw = p.read_bytes()
        except OSError:
            skipped += 1
            continue
        if b"\0" in raw[:8192]:
            skipped += 1
            continue
        scanned += 1
        for lineno, line in enumerate(raw.decode("utf-8", "replace").splitlines(), 1):
            for name, hit in scan_text(line):
                found.append((name, p, lineno, hit))
    print("扫了 %d 个跟踪文件（跳过 %d 个二进制/不可读）" % (scanned, skipped))
    if not found:
        print("0 处 —— 没有够真的凭据形态。")
        return 0
    print("\n[NOTE] 命中 %d 处（提交前先脱敏，别等 push 被拦再重写历史）：" % len(found))
    for name, p, lineno, hit in found:
        try:
            rel = p.relative_to(root)
        except ValueError:
            rel = p
        print("  %-16s %s:%d  %s" % (name, rel, lineno, mask(hit)))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
