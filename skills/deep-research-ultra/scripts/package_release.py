# -*- coding: utf-8 -*-
"""打一个可测试的安装包，并**在包内**验证它。

## 为什么要把它从临时脚本搬进仓库

这个脚本的每一版都住在 TEMP 里，于是每一版都自带一个**假绿灯**：
skip 对账那一步用 `startswith("SKIP ")` 去匹配 `pytest -rs` 印的
`SKIPPED [1] …`，一个都匹配不上，于是「抓到 0 条」被判成「没有异常 skip」，
而同一屏的 `run_all_tests.py` 明明写着 `6 skipped`。

**过滤器返回空集合时必须判失败，不能判通过。** 这条已经写在下面的
`reconcile_skips()` 里，也有一版一版的教训在旁边。

## 四条规矩都是项目自己的，不是这里发明的

1. **`git archive HEAD`，不用 `git ls-files`。**
   `git ls-files` + `z.write(root/f)` 读的是**工作区**内容 ——
   HANDOFF v7.1.0 记着「打包第一版用 `git ls-files` 会把未提交改动混进包」。
   工作区干净时两者等价，但**等价是巧合不是保证**。
2. **顶层只有 `deep-research-ultra/`**（v7.1.0 补的；6.60.0 那版漏了这层）。
3. **解压后在包内真跑一遍**（v7.2.0 起的验收）。包外绿、包内缺文件/路径不对
   是最常见的发布事故 —— 过程门依赖仓库根路径，包里就是包根。
4. **打包时发现的差异要如实报，不当门。** 曾经把「包内 SKILL.md 版本必须等于
   内核号」当门，结果是我自己的假设把好包判成不可用 ——
   `SKILL.md` 的 `version:` 才是单源，CHANGELOG 的版本比它细。

## 用法

    python package_release.py --version v7.7.0
    python package_release.py --version v7.7.0 --dry-run   # 只核对，不打包

任何一步红就 exit 1，不报「可用」。
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE
SKILL = SCRIPTS.parent
REPO = SKILL.parents[1]
DIST = REPO / "dist"
PREFIX = "deep-research-ultra/"

# 包内必须存在的文件。含每个版本新增的关键文件 ——
# 「文件在不在」与「内容对不对」是两回事，下面还会查内容。
MUST_HAVE = [
    "README.md",
    "run_all_tests.py",
    "server.py",
    "mcp.json",
    "skills/deep-research-ultra/SKILL.md",
    "skills/deep-research-ultra/scripts/install.py",
    "skills/deep-research-ultra/scripts/preflight.py",
    "skills/deep-research-ultra/scripts/report.py",
    "skills/deep-research-ultra/scripts/package_release.py",
    "skills/deep-research-ultra/scripts/evals/run_evals.py",
    "skills/deep-research-ultra/evals/evals.json",
]

# 关键修复的**内容**必须在包里 ——「文件在」不等于「修的那行在」。
# 提到模块级，好让测试能逐项核对它指向的文件真的存在
#（第一版它是 build() 里的局部变量，测试够不着，只能干看着它查错文件）。
#
# 每项都指明查哪个文件。第一版三项全查 preflight.py，
# 而 PARTIAL_NOTES 根本不在 preflight.py 而在 evals/run_evals.py ——
# 于是它报「包内少了 v6.98 的修复」，而包里明明有。
# **一个报错的检查比没有检查更坏**：它会让你去修一个没坏的东西。
NEED_MARKS = [
    ("skills/deep-research-ultra/scripts/preflight.py",
     ".git 判据（v6.97）", 'in_checkout = (REPO / ".git").exists()'),
    ("skills/deep-research-ultra/scripts/preflight.py",
     "_last_line 兜底（v6.97）", "def _last_line("),
    ("skills/deep-research-ultra/scripts/evals/run_evals.py",
     "评测子集 PARTIAL_NOTES（v6.98）", "PARTIAL_NOTES = {"),
]

# 允许的 skip 理由白名单。出现第四种 = 包里缺东西，不是环境问题。
ALLOWED_SKIP = (
    "本机无 bash",       # setup-mcp.sh 要 bash
    "需要 git 检出",     # 变异探针靠 git archive 造副本
    "还没跑过",          # 读 .research/ 里的结果文件，不进包
)


def _git(*args, cwd=None):
    r = subprocess.run(["git", *args], cwd=str(cwd or REPO),
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def reconcile_skips(stdout: str, claimed: int) -> tuple[list[str], list[str]]:
    """把 `pytest -rs` 的输出拆成 (逐条理由, 问题)。

    [WARN][WARN] 这一段被写错过三次，每次都造出一个假绿灯：
      * 按 `"SKIP "`（带空格）匹配，而 pytest 印的是 `SKIPPED [1] …` → 抓到 0 条
      * 抓到 0 条时**继续判通过** —— 「没抓到」被当成了「没有问题」
      * 只看自己抓到几条，不与 `run_all_tests.py` 报的数对账

    修法是三条硬规则：
      1. 匹配 `SKIPPED`（不带尾空格），并剥掉 `[n] path:line: ` 前缀
      2. **空集合直接判有问题** —— 它与 claimed 不一致就是矛盾
      3. 逐条抓到的条数必须等于 claimed（两处独立来源），否则有问题
      4. `[n]` 是聚合计数，要按 n 展开 —— 按行数计会少数（见下方 v6.136.0 注）
    """
    problems: list[str] = []
    reasons: list[str] = []
    for line in stdout.splitlines():
        s = line.strip()
        if not s.startswith("SKIPPED"):
            continue
        rest = s[len("SKIPPED"):].strip()
        # `-rs` 会把「同文件、同行、同理由」的多次跳过聚合成 `SKIPPED [2] …` 一行。
        # 按行数计就会少数：v6.136.0 的包里 9 条跳过只数出 8 条，被判「不可用」。
        m_n = re.match(r"\[(\d+)\]", rest)
        n = int(m_n.group(1)) if m_n else 1
        body = re.sub(r"^\[\d+\]\s*", "", rest)
        parts = body.split(": ", 1)
        reasons.extend([parts[1].strip() if len(parts) > 1 else ""] * n)

    summary = [line for line in stdout.splitlines() if "passed" in line and "skipped" in line]
    m = re.search(r"(\d+) skipped", summary[-1]) if summary else None
    from_summary = int(m.group(1)) if m else -1
    if from_summary == -1 and claimed == 0:
        from_summary = 0        # 内核 0 条 skip：pytest 摘要行里不会出现 "skipped"

    print("      汇总行报 skipped=%s ｜ 逐条抓到 %d 条 ｜ run_all_tests 报 %d"
          % (from_summary, len(reasons), claimed))
    if not reasons and not (from_summary == 0 and claimed == 0):
        problems.append(
            "抓到 0 条 skip，但汇总说 %d 条、run_all_tests 说 %d 条 —— "
            "过滤器又没匹配上（pytest 印的是 SKIPPED，不是 'SKIP '）"
            % (from_summary, claimed))
    if from_summary != claimed:
        problems.append("两处来源不一致：pytest 汇总 %s vs run_all_tests %d"
                        % (from_summary, claimed))
    if len(reasons) != from_summary:
        problems.append("逐条抓到 %d 条 ≠ 汇总的 %s 条"
                        % (len(reasons), from_summary))
    unknown = [r for r in reasons if not any(a in r for a in ALLOWED_SKIP)]
    for r in unknown:
        problems.append("无法解释的 skip：%s" % r[:70])
    if reasons and not unknown:
        print("      每条都对得上三个环境守卫之一 → 是环境守卫，不是缺文件")
    return reasons, problems


def kernel_skips_from_lines(lines) -> int:
    """从 run_all_tests.py 的输出行里取「内核」那一行的 skipped 数（v6.158.22）。

    skip 对账那一步的 pytest -rs 只跑**内核测试目录**（scripts/tests），所以
    claimed 必须拿内核的 skipped 数，不能拿「全仓合计」（内核 + 壳）：
    实测包里壳 2 条 skipped（mcp 版本守卫）→ 内核 8 vs 合计 10 被 reconcile
    判「两处来源不一致」，包内其实全绿（8 条 skip 逐条对得上环境守卫）。
    内核 0 skip → 0（摘要行里没有 "skipped"）；找不到内核行 → -1（走不一致报红）。
    """
    for line in lines:
        if '内核' in line:
            m = re.search(r'(\d+) skipped', line)
            return int(m.group(1)) if m else 0
    return -1


def build(version: str, dry_run: bool = False) -> int:
    problems: list[str] = []
    notes: list[str] = []

    print("=" * 78)
    print("打 deep-research-ultra-%s.candidate.zip" % version)
    print("=" * 78)
    rc, head, _ = _git("rev-parse", "HEAD")
    if rc != 0:
        print("  [NOTE] 这里不是 git 检出，打不了包（git archive 需要 HEAD）")
        return 1
    _, dirty, _ = _git("status", "--porcelain")
    tracked_dirty = [line for line in dirty.splitlines()
                     if line.strip() and not line.startswith("??")]
    print("  HEAD       %s" % head[:12])
    print("  已跟踪改动 %s" % ("无 —— 包内容等于提交内容"
                            if not tracked_dirty else tracked_dirty))
    if tracked_dirty:
        notes.append("**工作区有未提交的已跟踪改动**，而 `git archive HEAD` "
                     "不会把它们打进包 —— 包里是 HEAD 的内容。")

    out = DIST / ("deep-research-ultra-%s.candidate.zip" % version)
    # archive 只做一次、两条路径共用：--dry-run 也要**真的核对到内容**，
    # 否则它只能核对到「没有包」这件事。v6.134.0 之前这里 dry-run 跳过写入、
    # 却仍在下面 zipfile.ZipFile(out) → 干净仓库上直接 FileNotFoundError。
    r = subprocess.run(
        ["git", "archive", "--format=zip", "--prefix=" + PREFIX, "HEAD"],
        cwd=str(REPO), capture_output=True)
    if r.returncode != 0:
        print("  git archive 失败：%s" % r.stderr.decode("utf-8", "replace"))
        return 1
    data = r.stdout
    if dry_run:
        print("\n  --dry-run：不写 dist/，只核对下面这些（约 %.0f KB）"
              % (len(data) / 1024))
    else:
        DIST.mkdir(exist_ok=True)
        if out.exists():
            out.unlink()
        out.write_bytes(data)
        print("  已写 %s  %.0f KB" % (out.name, out.stat().st_size / 1024))

    # ---------------------------------------------------------------- 结构
    print("\n【结构】")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        inside = [n[len(PREFIX):] for n in names if n.startswith(PREFIX)]
        blobs = {n: z.read(n) for n in names if n.startswith(PREFIX)}
    tops = sorted({n.split("/")[0] for n in names})
    junk = [n for n in names if "/__pycache__/" in n or n.endswith(".pyc")
            or "/.research/" in n or "/dist/" in n]
    print("  条目 %d ｜ 顶层 %s ｜ 垃圾条目 %d" % (len(names), tops, len(junk)))
    if tops != [PREFIX.rstrip("/")]:
        problems.append("顶层不止一个/不对：%s" % tops)
    if junk:
        problems.append("垃圾条目 %d 个：%s" % (len(junk), junk[:3]))

    miss = [m for m in MUST_HAVE if m not in inside]
    print("  关键文件 %d/%d%s" % (len(MUST_HAVE) - len(miss), len(MUST_HAVE),
                               "" if not miss else "  缺：%s" % miss))
    if miss:
        problems.append("缺 %d 个关键文件：%s" % (len(miss), miss))

    # 关键修复的**内容**必须在包里 —— 「文件在」不等于「修的那行在」。
    # 每项查哪个文件见模块级 NEED_MARKS。
    missing_marks = []
    for rel, what, needle in NEED_MARKS:
        blob = blobs.get(PREFIX + rel)
        if blob is None:
            missing_marks.append("%s（文件不在包里）" % what)
            continue
        if needle not in blob.decode("utf-8", "replace"):
            missing_marks.append("%s（%s 里没有 %r）"
                                 % (what, rel.split("/")[-1], needle))
    problems.extend("包内缺关键修复：%s" % m for m in missing_marks)
    print("  关键修复在包里：%s"
          % ("%d/%d 全部在 [OK]" % (len(NEED_MARKS), len(NEED_MARKS))
             if not missing_marks else "缺：%s" % missing_marks))

    md = blobs[PREFIX + "skills/deep-research-ultra/SKILL.md"].decode("utf-8", "replace")
    tv = [line.strip() for line in md.splitlines()[:12] if line.strip().startswith("version:")]
    sk_ver = tv[0].split(":", 1)[1].strip() if tv else "?"
    print("\n【版本】包内 SKILL.md 声明 %s（它是 README/index.html 的单源）" % sk_ver)

    rn = DIST / "release-notes.md"
    if rn.exists():
        m = re.search(r"内核 ([\d.]+) / 插件壳 ([\d.]+)", rn.read_text(encoding="utf-8"))
        pj = next((n for n in blobs if n.endswith(".qoder-plugin/plugin.json")), None)
        shell_v = json.loads(blobs[pj].decode("utf-8"))["version"] if pj else "?"
        if not m or m.group(1) != sk_ver or m.group(2) != shell_v:
            problems.append("release-notes.md 与包里对不上：notes=%s 包=%s/%s"
                            % (m.groups() if m else None, sk_ver, shell_v))
        else:
            print("  release-notes 与包一致：内核 %s / 插件壳 %s [OK]" % (sk_ver, shell_v))

    if dry_run:
        for n in notes:
            print("\n[WARN] %s" % n)
        if problems:
            print("\n[NOTE] 不可用：")
            for p in problems:
                print("  - %s" % p)
            return 1
        print("\n结构核对通过（--dry-run 未打包）")
        return 0

    # ---------------------------------------------------------------- 包内实跑
    print("\n" + "=" * 78)
    print("【包内验证】解压后跑 —— 包外绿不代表包能用")
    print("=" * 78)
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    pkg = Path(tempfile.mkdtemp(prefix="pkgtest_"))
    results: list[tuple[str, bool]] = []
    claimed_skips = -1
    try:
        with zipfile.ZipFile(out) as z:
            z.extractall(str(pkg))
        inner = pkg / "deep-research-ultra"

        def step(label, args, cwd, timeout=2400):
            r = subprocess.run(args, cwd=str(cwd), capture_output=True, text=True,
                               encoding="utf-8", errors="replace",
                               timeout=timeout, env=env)
            lines = [line.strip() for line in (r.stdout or "").splitlines() if line.strip()]
            print("  %-28s exit=%d" % (label, r.returncode))
            for line in lines[-3:]:
                print("      " + line[:94])
            if r.returncode != 0 and r.stderr:
                for line in r.stderr.strip().splitlines()[-2:]:
                    print("      ! " + line.strip()[:94])
            return r.returncode == 0, lines

        ok, lines = step("run_all_tests.py",
                         [sys.executable, "-X", "utf8", "run_all_tests.py"], inner)
        results.append(("run_all_tests.py", ok))
        claimed_skips = kernel_skips_from_lines(lines)

        results.append(("preflight.py", step(
            "preflight.py",
            [sys.executable, "-X", "utf8",
             "skills/deep-research-ultra/scripts/preflight.py"], inner, 900)[0]))
        results.append(("evals/run_evals.py", step(
            "evals/run_evals.py",
            [sys.executable, "-X", "utf8",
             "skills/deep-research-ultra/scripts/evals/run_evals.py"], inner, 900)[0]))

        for name in ("boundaries.py", "holdout.py", "relevance.py"):
            r = subprocess.run(
                [sys.executable, "-X", "utf8",
                 "skills/deep-research-ultra/scripts/analysis/" + name, "--check"],
                cwd=str(inner), capture_output=True, text=True, encoding="utf-8",
                errors="replace", env=env, timeout=300)
            first = ((r.stdout or "").strip().splitlines() or [""])[0]
            print("  %-28s exit=%d" % (name + " --check", r.returncode))
            print("      " + first[:94])
            results.append((name, r.returncode == 0))

        # skip 对账：拿 pytest 的**逐条理由**与两处汇总数字对账
        print("\n  【skip 对账】")
        r = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "pytest", "-q", "--no-header",
             "-p", "no:cacheprovider", "skills/deep-research-ultra/scripts/tests", "-rs"],
            cwd=str(inner), capture_output=True, text=True, encoding="utf-8",
            errors="replace", env=env, timeout=2400)
        _reasons, probs = reconcile_skips(r.stdout or "", claimed_skips)
        problems.extend(probs)

        # ---------------------------------------------------------------
        # 安装布局验证 —— v6.100.0 加的，因为一个真事故
        # ---------------------------------------------------------------
        # 只验包内是不够的，而且这个「不够」很隐蔽：
        #   包布局   <pkg>/deep-research-ultra/skills/deep-research-ultra
        #            → preflight 里 REPO = <pkg>/deep-research-ultra = **包根**，CHANGELOG 在
        #   安装布局 <skills池>/deep-research-ultra
        #            → REPO = <skills池>，那里**没有 CHANGELOG、没有 .git**
        # 两者 REPO 指向完全不同的东西。v6.100.0 我新写的 check_metadata
        # 只在包布局验过 → 装到宿主后**每次交付都红**，而包内全绿。
        # 「包内绿」不等于「装上去能用」。
        #
        # 所以这里把 skill 目录单独拷进一个空的「技能池」，再在**那个布局**里跑一遍。
        print("\n  【安装布局验证】把 skill 拷进一个空技能池再跑 —— 包内绿 ≠ 装上能用")
        pool = pkg / "skills_pool"
        pool.mkdir(parents=True, exist_ok=True)
        installed = pool / "deep-research-ultra"
        shutil.copytree(inner / "skills" / "deep-research-ultra", installed)
        # 刻意**不放** CHANGELOG / .git —— 那正是 install.py 拷出来的东西的样子
        for script, label in (("scripts/preflight.py", "preflight.py"),
                              ("scripts/evals/run_evals.py", "evals/run_evals.py")):
            rr = subprocess.run([sys.executable, "-X", "utf8", str(installed / script)],
                                cwd=str(installed), capture_output=True, text=True,
                                encoding="utf-8", errors="replace",
                                env=env, timeout=900)
            last = [line.strip() for line in (rr.stdout or "").splitlines()
                    if line.strip()][-1:]
            print("      %-22s exit=%d  %s" % (label, rr.returncode,
                                              (last[0] if last else "")[:60]))
            results.append(("安装布局 " + label, rr.returncode == 0))
            if rr.returncode != 0:
                tail = [line.strip() for line in (rr.stdout or "").splitlines()
                        if "FAIL" in line]
                for line in tail[:3]:
                    print("        ! " + line[:92])
    finally:
        shutil.rmtree(pkg, ignore_errors=True)

    bad = [n for n, ok in results if not ok]
    if bad:
        problems.append("包内没过：%s" % bad)

    # ---------------------------------------------------------------- 摘要
    print("\n" + "=" * 78)
    print("包      %s" % out)
    print("内容    git HEAD %s" % head[:12])
    print("大小    %d 字节（%.0f KB）" % (out.stat().st_size, out.stat().st_size / 1024))
    print("SHA256  %s" % hashlib.sha256(out.read_bytes()).hexdigest().upper())
    print("=" * 78)
    for n in notes:
        print("\n[WARN] %s" % n)
    if problems:
        print("\n[NOTE] 不可用：")
        for p in problems:
            print("  - %s" % p)
        return 1
    print("\n与仓库 HEAD 一致，包内全绿 —— 这个包可以拿去测。")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        description="打一个可测试的安装包并在包内验证它（只用 HEAD 的内容）")
    p.add_argument("--version", required=True,
                   help="包版本，如 v7.7.0（产物名会带 .candidate 后缀）")
    p.add_argument("--dry-run", action="store_true",
                   help="只做结构与内容核对，不写文件、不在包内跑")
    return build(p.parse_args(argv).version, p.parse_args(argv).dry_run)


if __name__ == "__main__":
    raise SystemExit(main())