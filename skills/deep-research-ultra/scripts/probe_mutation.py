"""变异测试：把代码改坏，测试会不会红。

## 问的问题

这个仓库把「1200 项测试」当质量信号对外宣传。但计数高 ≠ 验证力高——
2606.19544 的「高可复现性配低效度」说的就是这个：数字漂亮，缺陷照样漏。

量过「有没有恒真/空测试」，结论是基本没有（1 条，且靠 fixture 隐式失败）。
可那只回答了「有没有水」，没回答「水是不是真在护住东西」。

## 三次「造完就信」被抓，这里是前三次

| 出处 | 造的东西 | 怎么被抓的 |
|---|---|---|
| v6.83 | 标注规则 | 把「我举的例子」当全集，8 条标错 |
| v6.86 | `prov` 扫描 | 正则永远返回空，而「空」恰好等于「没发现问题」 |
| v6.86 | 空测试扫描器 | 只认裸 assert，漏掉全部 unittest 风格（误报 10/10） |

v6.87 加了第四条，也是最贵的一条 —— 见下。

## v6.87：在仓库副本上跑，真目录结构上不可能被碰

前一版直接改真源码，靠 `finally` 还原。**实测被硬杀（进程被杀）时还原没跑**，
`verify_quotes.py` 被留在 `floor=1` 的变异状态 —— 正是我在注释里自己写的
「改坏工作区而不自知，比没测更糟」，当场发生了。

`finally` 挡得住异常，**挡不住 SIGKILL**。所以不靠纪律靠结构：
1. 用 `git archive HEAD` 把仓库导到临时目录，**只在副本上改**
2. 副本用 Python 的 zipfile 解，不走 shell（二进制过 PowerShell 管道会被毁）
3. 副本自洽性先验证：未变异的副本必须跑出与真目录一样的结果，
   否则「副本里失败」就不能算「变异被抓到」

## 装上没装上，必须验证

等长改动（`floor=2`→`floor=1`、`45.0`→`90.0`）撞上陈旧 `.pyc` 时，
Python 按 `(mtime, size)` 判定字节码是否失效，两者都没变 → 读到没变的代码，
**却不报错**。所以：子进程带 `PYTHONDONTWRITEBYTECODE=1`、每次跑前清缓存，
外加装上后直接在子进程里断言变异串存在，没生效就中止整个测量。

「以为装上了」是这类工具最常见的失败模式：不报错、给出一个正常的数字、
而那个数字描述的是没被改过的代码。

## 收窄测试范围，以及它的风险

全量约 170 秒；按 import **传递闭包**收窄后约 1 秒。
但收窄可能藏住跨路径的失败 —— v6.81 那个 bug 就是「缓存命中会提前 return」。

所以：收窄跑**绿**的变异，再跑一遍全量确认。慢的只有疑似漏网那些，
而那恰恰是唯一有价值的输出。

## 先验证明敏器

清单里前几条变异故意挑明显该被抓的 —— 先证明尺子准，再拿它量别的。

## 存活 ≠ 缺口

存活有两种原因：等价变异（改了但行为不变）与真盲区。
把等价变异报成缺口，会让人补一堆没用的测试；补完发现行为没变，
下一次就不信这个工具了。**误报比漏报贵** —— 这个项目一贯的取舍。

## 用法

    python scripts/probe_mutation.py --check     # 秒级：锚点体检
    python scripts/probe_mutation.py --report    # 实跑全部变异，约 20 分钟
"""
from __future__ import annotations

import argparse
import ast
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from collections import deque
from pathlib import Path

S = Path(__file__).resolve().parent   # 本脚本直接放在 scripts/ 下，别再退一层
REPO = S.parents[2]
ENV = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")

# 收窄跑实测 10~50 秒；**副本基线全量实测 260 秒**。
# 两者必须分开给预算 —— 拿 300s 跑基线，一次 CPU 竞争就超时。
NARROW_TIMEOUT = 300
BASELINE_TIMEOUT = 1200


class Mut:
    __slots__ = ("file", "find", "rep", "why", "expect")

    def __init__(self, file, find, rep, why, expect="any"):
        self.file, self.find, self.rep = file, find, rep
        self.why, self.expect = why, expect


MUTATIONS = [
    # ---- 校准组：明显该被抓到 ----
    Mut("score.py", "if a in cls._SHORT_ANCHORS:", "if False:",
        "短锚词不再走词边界 —— 'rag' 会命中 'Storage'（v6.83 记录的恒真）",
        "caught"),
    Mut("score.py", "if not relevance_reliable:", "if relevance_reliable:",
        "相关性封顶判据取反 —— 该封顶的不封、不该封的封", "caught"),
    Mut("score.py", "            relevance_capped = True",
        "            relevance_capped = False",
        "relevance_capped 标记不再置位 —— v6.81 靠它区分「没听懂」与「不相关」",
        "caught"),
    Mut("score.py",
        "'grade': 'unrated' if relevance_capped else self._get_grade(total),",
        "'grade': self._get_grade(total),",
        "封顶条目照样给 high/medium 评级 —— v6.62 明令不许", "caught"),
    # ---- 边界组 ----
    Mut("score.py",
        "        t = (title or '').lower()\n        if not t:\n            return []",
        "        t = (title or '').lower()",
        "空标题不再早退 —— **等价变异**：空串对每个非空锚词都判不中，结果照样是 []",
        "equivalent"),
    Mut("score.py",
        "    _SHORT_ANCHORS = frozenset(('rag', 'llm', 'k8s', 'sre', 'ann'))",
        "    _SHORT_ANCHORS = frozenset(('rag', 'llm'))",
        "k8s/sre/ann 不再走词边界 —— 但它们也已不在 ANCHOR_HINTS 里"),
    Mut("score.py", "    UNRATED_TOTAL_CAP = 45.0", "    UNRATED_TOTAL_CAP = 90.0",
        "封顶值 45 → 90，等于把封顶放宽一倍（等长改动）"),
    Mut("score.py",
        "        total = max(0.0, min(100.0, total + adj * 100)) if adj else total",
        "        total = (total + adj * 100) if adj else total",
        "Tier 加权后不再夹到 0~100 —— 实测会让 total 变成 101.0"),
    Mut("verify_quotes.py", "def quoted_spans(text, floor=2):",
        "def quoted_spans(text, floor=1):",
        "引号跨度下限 2 → 1 —— 实测 `「字」` 会从 0 个片段变成 1 个（等长改动）"),
]


# ---------------------------------------------------------------------------
# 仓库副本
# ---------------------------------------------------------------------------

def _copy_by_walk(dest: Path):
    """没有 git 时的退路：直接按目录树拷，忽略那几类。

    **为什么必须有这条退路**：探针自己的测试会在**副本里**再调一次
    `make_copy`（`test_probe_verifies_the_mutation_actually_took_effect` 之类），
    而副本不是 git 仓库。没有退路时副本基线就红 —— 而基线红会让
    「每个变异都被抓到」，检测率虚报到 100%。第一版实跑就死在这里。
    """
    skip = {".git", "__pycache__", ".research", ".pytest_cache",
            "node_modules", ".mutmutation_running", ".mutation_running"}
    shutil.copytree(REPO, dest, ignore=shutil.ignore_patterns(*skip),
                    dirs_exist_ok=True)
    return dest


def make_copy(dest: Path) -> Path:
    """把**工作区**导到 dest，返回副本里的 scripts 目录。

    优先走 git（快，且天然只含受控文件）：`archive HEAD` 拿基线，
    再把 `git diff HEAD` 打上去，最后搬未跟踪且未忽略的文件。

    只用 `git archive HEAD` 会漏掉未提交的改动，而那正是最需要被量的东西：
    我补缺的两个测试还没提交时，探针仍报那两个变异 SURVIVED，
    而那**不代表工作区真的没修**，只代表还没提交。

    git 不可用时退到 `_copy_by_walk` —— 见那里的理由。

    用 Python 的 zipfile 解，不用 shell —— 二进制过 PowerShell 管道会被毁
    （`git archive --format=tar | tar -x` 实测 "Damaged tar archive"）。
    """
    def git(*a, binary=False, soft=False):
        r = subprocess.run(["git", *a], cwd=str(REPO), capture_output=True,
                           env=ENV)
        if r.returncode != 0:
            if soft:
                return None
            raise RuntimeError(f"git {' '.join(a)} 失败："
                               f"{r.stderr.decode('utf-8', 'replace')}")
        return r.stdout if binary else r.stdout.decode("utf-8")

    dest.mkdir(parents=True, exist_ok=True)
    if git("rev-parse", "--git-dir", soft=True) is None:
        print("  （此处不是 git 仓库，退到目录树拷贝）")
        _copy_by_walk(dest)
    else:
        with zipfile.ZipFile(io.BytesIO(git("archive", "--format=zip", "HEAD",
                                            binary=True))) as z:
            z.extractall(str(dest))

        diff = git("diff", "HEAD")
        if diff.strip():
            r = subprocess.run(["git", "apply", "--directory=.",
                                "--unsafe-paths", "-"], cwd=str(dest),
                               input=diff.encode("utf-8"), capture_output=True,
                               env=ENV)
            if r.returncode != 0:
                raise RuntimeError(
                    f"把工作区改动打到副本上失败："
                    f"{r.stderr.decode('utf-8', 'replace')}\n"
                    f"  这一步不能省：只用 HEAD 会漏掉未提交的修复，"
                    f"把「还没提交」误报成「没修」。")

        untracked = [p for p in (git("ls-files", "--others",
                                     "--exclude-standard") or "").splitlines()
                     if p.strip()]
        for rel in untracked:
            srcf = REPO / rel
            if not srcf.is_file():
                continue
            out = dest / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(srcf, out)

    scr = dest / "skills" / "deep-research-ultra" / "scripts"
    if not (scr / "score.py").exists():
        raise RuntimeError(f"副本结构不对，缺 {scr / 'score.py'}")
    return scr


def clear_pycache(scr: Path):
    for d in scr.rglob("__pycache__"):
        shutil.rmtree(d, ignore_errors=True)


def run_suite(scr: Path, paths, timeout=NARROW_TIMEOUT):
    """返回 "red" / "green" / "hang"。

    **"hang" 必须单列。** 实测：把 `verify_quotes.py:113` 的 `while i != -1`
    改成 `while i == -1`，套件不是断言失败，而是**永远不结束**。

    这种情况算不算"抓到"？算 —— 真实 CI 里挂死同样会让流水线红。但它和
    断言失败是**两回事**：断言失败说明「测试在验证这个行为」，
    挂死只说明「这个改动让程序停不下来」。混在一起算，报告就会把
    「没有测试断言它会终止」这件事藏起来。

    **默认超时必须按调用点给，300s 只适用于收窄跑。**
    实测收窄跑 10~50 秒，而**副本基线全量要 260 秒** —— 拿 300s 去跑基线，
    一次 CPU 竞争就超时，基线误判失败，整轮白跑。
    这是我自己降超时降出来的 bug：把"别为一个挂死烧 40 分钟"修成了
    "基线随时可能自己被判挂死"。
    """
    args = [sys.executable, "-m", "pytest", "-q", "--no-header", "-x",
            "-p", "no:cacheprovider"] + [str(p) for p in paths]
    clear_pycache(scr)
    try:
        r = subprocess.run(args, cwd=str(scr), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout,
                           env=ENV)
    except subprocess.TimeoutExpired:
        return "hang"
    return "red" if r.returncode != 0 else "green"


# ---------------------------------------------------------------------------

def _imports(path):
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except SyntaxError:
        return set()
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            out.update(a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.module and not n.level:
            out.add(n.module.split(".")[0])
    return out


def _rev_graph(scr: Path):
    mods = {f.stem: f for f in sorted(scr.glob("*.py"))}
    rev = {}
    for f in sorted(scr.rglob("*.py")):
        if "tests" in f.parts:
            continue
        for dep in _imports(f):
            if dep in mods and dep != f.stem:
                rev.setdefault(dep, set()).add(f.stem)
    return rev


def tests_touching(scr: Path, target):
    """会直接或间接用到 target 的测试文件（传递闭包）。

    只看直接 import 会复现 v6.81 那个错误 —— 那个 bug 藏在"看起来无关"的路径上。
    """
    rev = _rev_graph(scr)
    reach, q = {target}, deque([target])
    while q:
        for nxt in rev.get(q.popleft(), ()):
            if nxt not in reach:
                reach.add(nxt)
                q.append(nxt)
    return [f for f in sorted((scr / "tests").rglob("test_*.py"))
            if _imports(f) & reach]


def assert_mutation_took(scr: Path, mut):
    """**不信任「装上了」** —— 变异没生效时必须中止整个测量。

    等长改动撞上陈旧 `.pyc` 时，Python 按 `(mtime, size)` 判定字节码是否失效，
    两者都没变 → 读到没变的代码却不报错。宁可中止也不能给出一个
    看起来正常的错误结论。
    """
    clear_pycache(scr)
    p = scr / mut.file
    code = (f"print('MUT-PRESENT' if {mut.rep!r} in "
            f"open({str(p)!r},encoding='utf-8').read() else 'MUT-ABSENT')")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", env=ENV)
    if "MUT-PRESENT" not in (r.stdout or ""):
        raise RuntimeError(
            f"变异没真正装上（读到 {(r.stdout or '无输出').strip()}）。\n"
            f"  这几乎总是等长改动撞上陈旧 .pyc 造成的。\n"
            f"  在这个前提修好之前，本次结果一律不作数。")


def anchors_ok(scr: Path = None) -> int:
    """秒级体检：变异锚点是否仍与当前代码吻合。

    记录在案的检测率只对锚点仍吻合时成立。有人改了 `score.py` 那几行，
    锚点就没了，那个百分比就不再描述当前代码 —— 所以这一步必须能随手跑。
    """
    dead = [f"{m.file}: {m.find[:50]!r}" for m in MUTATIONS
            if m.find not in (S / m.file).read_text(encoding="utf-8")]
    if dead:
        print(f"[FAIL] {len(dead)}/{len(MUTATIONS)} 个变异锚点已失效：")
        for d in dead:
            print(f"    {d}")
        print("\n  记录在案的检测率不再描述当前代码 —— 要么重跑 --report，")
        print("  要么把已失效的变异从清单里删掉并说明为什么。")
        return 1
    same = [m for m in MUTATIONS
            if m.find != m.rep and len(m.find) == len(m.rep)]
    print(f"[OK] {len(MUTATIONS)} 个变异锚点全部有效，记录的检测率仍适用")
    print(f"  （{len(same)} 个等长改动，已由 PYTHONDONTWRITEBYTECODE + "
          f"装上后验证 双重防着）")
    return 0


def report():
    if anchors_ok() != 0:
        return 1

    tmp = Path(tempfile.mkdtemp(prefix="drux_mut_"))
    print()
    print(f"副本：{tmp}")
    print("（量的是**工作区**，不是 HEAD —— 未提交的改动与未跟踪的新文件都搬过去了）")
    print("（只在副本上改写源码 —— 真目录结构上不可能被碰，进程被杀也不留残局）")
    print()
    try:
        scr = make_copy(tmp)

        # 第 0 步：副本自洽性。跑不通的话，后面的「失败」就不能算变异造成的。
        print("步骤 0：验证副本自洽（未变异）")
        # 基线是**全量**，实测 260 秒 —— 不能用收窄跑的 300s 默认预算，
        # 否则一次 CPU 竞争就超时，基线自己被判"挂死"，整轮白跑。
        base = run_suite(scr, [scr / "tests"], timeout=BASELINE_TIMEOUT)
        print(f"  基线：{base}"
              + ("  —— 副本跑不通，先修副本" if base != "green" else " [OK]"))
        if base != "green":
            print("  副本自检没过，后续结果一律不作数。")
            return 1
        print()

        results = []
        for i, m in enumerate(MUTATIONS, 1):
            p = scr / m.file
            src = p.read_text(encoding="utf-8")
            if m.find not in src:
                print(f"[{i:>2}/{len(MUTATIONS)}] {m.file}  锚点在副本里失效，跳过")
                continue
            # 副本里随时可以还原，坏了也只是坏副本
            p.write_text(src.replace(m.find, m.rep, 1), encoding="utf-8")
            t0 = time.time()
            try:
                assert_mutation_took(scr, m)
                narrowed = tests_touching(scr, p.stem)
                if run_suite(scr, narrowed):
                    verdict = "caught"
                elif run_suite(scr, [scr / "tests"]):
                    verdict = "caught"
                else:
                    verdict = "SURVIVED"
            finally:
                p.write_text(src, encoding="utf-8")
                clear_pycache(scr)
            dt = time.time() - t0
            print(f"[{i:>2}/{len(MUTATIONS)}] {verdict:<9} {m.file}  {dt:>5.1f}s"
                  f"（收窄 {len(narrowed)} 个测试文件）")
            print(f"        {m.why}")
            results.append({"file": m.file, "why": m.why, "verdict": verdict,
                            "expect": m.expect, "seconds": round(dt, 1)})

        equiv = [r for r in results if r["expect"] == "equivalent"]
        caught = [r for r in results if r["verdict"] == "caught"]
        surv = [r for r in results if r["verdict"] == "SURVIVED"]
        real = [r for r in results if r["expect"] != "equivalent"]
        print()
        print("=" * 78)
        print(f"变异 {len(results)} · 真变异 {len(real)} · 抓到 {len(caught)}"
              f" · 漏网 {len(surv)} · 等价变异 {len(equiv)}")
        if real:
            print(f"**检测率 {len(caught) / len(real) * 100:.1f}%**（已剔除等价变异）")
        calib = [r for r in results if r["expect"] == "caught"]
        ok = sum(1 for r in calib if r["verdict"] == "caught")
        print()
        print(f"校准组 {ok}/{len(calib)} 抓到。"
              + ("尺子是准的，下面的数字有意义。" if ok == len(calib)
                 else "[NOTE] 尺子不准，下面的数字不作数。"))
        if surv:
            print()
            print("存活者（要逐条分清是等价变异还是真缺口）：")
            for r in surv:
                tag = "等价" if r["expect"] == "equivalent" else "[NOTE]待查"
                print(f"  [{tag}] {r['file']}  {r['why']}")
        out = S / ".research" / "mutation.json"
        out.write_text(json.dumps(results, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        print()
        print(f"落盘 → {out.name}")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _recheck_correction(n_caught, n_res, fl, sampled, n_surv):
    """复核把 `fl/sampled` 个存活翻成「全量抓到」之后，检测率该是多少。

    返回 (全量口径的估计抓到数, 是不是精确值)。

    ## 方向为什么是**上调**

    「假存活」= 收窄说 SURVIVED、**全量说抓到** —— 收窄**漏掉**了跨路径的失败。
    报出来的检测率用的是**收窄**结果，所以它**偏低**。

    v6.94 第一版在这里写的是「检测率偏高，按比例**下调**」，与它统计的那个量
    方向相反。照做的人会把一个被低估的数字再往下调。
    """
    if not fl or not sampled:
        return n_caught, True
    est = n_caught + fl * n_surv / sampled
    return est, sampled >= n_surv


def systematic(cap: int = 8, validate: int = 4, files=("score.py",
                                                      "verify_quotes.py",
                                                      "research.py",
                                                      "ledger.py")):
    """**机械生成**的变异，不手工挑 —— 为的是去掉选择偏差。

    手工挑的那 9 个（见 MUTATIONS）专挑「已文档化的真实缺陷」，
    而一个缺陷被文档化往往**正因为它已经被测试抓到过**。
    所以那个 75% 系统性偏高。这一轮用同一把尺子量无偏的那批。

    同一个探针、同一套收窄逻辑，只是变异来源不同 —— 两者的差就是选择偏差。
    """
    import mutate_gen

    if anchors_ok() != 0:
        return 1

    tmp = Path(tempfile.mkdtemp(prefix="drux_mut_sys_"))
    print()
    print(f"副本：{tmp}")
    print("（量的是**工作区**；只在副本上改写源码）")
    # 被测模块：硬门（与 boundary_run 同一套，分级理由见 _module_fingerprint）
    real_modules = _module_fingerprint(S, files)
    real_fingerprint = _fingerprint(S)   # 全树：跑完只用于打印变化
    print()
    try:
        scr = make_copy(tmp)
        print("步骤 0：验证副本自洽（未变异）")
        base = run_suite(scr, [scr / "tests"], timeout=BASELINE_TIMEOUT)
        if base != "green":
            print(f"  副本自检没过（{base}），后续结果一律不作数。")
            return 1
        print("  基线 green [OK]")
        print()

        mutants, dropped = [], 0
        for f in files:
            p = scr / f
            if not p.exists():
                continue
            ms, d = mutate_gen.generate(p, cap=cap)
            mutants.extend(ms)
            dropped += d
            by = {}
            for m in ms:
                by[m.kind] = by.get(m.kind, 0) + 1
            print(f"  {f:<20} 取 {len(ms):>2} 个  {by}（丢弃语法错 {d}）")
        print(f"  合计 {len(mutants)} 个变异，丢弃 {dropped} 个"
              f"（应用后无法编译 —— 留着会让套件 ImportError，"
              f"那样每个文件都「被抓到」，检测率虚报到 100%）")
        print()

        results = []
        for i, m in enumerate(mutants, 1):
            p = m.path
            data = p.read_bytes()
            t0 = time.time()
            try:
                # 变异对象必须来自副本路径 —— Mutant.path 跟着走，
                # 这一行决定写到哪儿。v6.89 就是写成了 S / f。
                assert _is_under(p, tmp), (
                    f'变异目标 {p} 不在副本目录 {tmp} 下 —— '
                    f'第一版 boundary_run 就是这么把变异写进真实工作区的')
                p.write_bytes(m.apply(data))
                narrowed = tests_touching(scr, p.stem)
                st = run_suite(scr, narrowed)
                verdict = {"red": "caught", "hang": "caught(挂死)",
                           "green": "SURVIVED"}[st]
            finally:
                p.write_bytes(data)
                clear_pycache(scr)
            dt = time.time() - t0
            print(f"[{i:>2}/{len(mutants)}] {verdict:<9} {m.label()[:66]}  {dt:>5.1f}s",
                  flush=True)
            results.append({"file": m.path.name, "kind": m.kind, "line": m.line,
                            "detail": m.detail, "verdict": verdict,
                            "start": m.start, "end": m.end, "repl": m.repl,
                            "seconds": round(dt, 1)})

        # 跑完核对：分级（与 boundary_run 同一套，见 _module_fingerprint）
        now_modules = _module_fingerprint(S, files)
        broken = [k for k in real_modules if real_modules[k] != now_modules.get(k)]
        if broken:
            raise RuntimeError(
                f'被测模块被改动了：{broken}。\n'
                f'  这就是「改坏工作区而不自知」——比没测更糟。\n'
                f'  变异必须只在副本上跑；Mutant.path 要来自 scr / f。')

        now_all = _fingerprint(S)
        touched = ([k for k in real_fingerprint if real_fingerprint[k] != now_all.get(k)]
                   + [k for k in now_all if k not in real_fingerprint])
        if touched:
            print()
            print(f'[INFO] 跑的过程中真实树有 {len(touched)} 处变化（不影响本次测量）：'
                  f'{touched[:6]}')

        # --- 收窄是否可信：对存活者抽样跑全量 ---
        # 收窄按 import 传递闭包选测试，可能藏住跨路径的失败。只跑收窄的话，
        # "SURVIVED" 有可能是假的 —— 所以抽样用全量复核。
        #
        # **为什么不给每个存活者都跑全量**：实测存活者占七成，而全量一趟 200s，
        # 单这一项就是 70 分钟。而"收窄到底藏不藏得住"是个**比例**问题，
        # 抽样估就行 —— 每个都跑既贵又没带来新信息。
        # 第一版就是每个都跑全量，结果 32 个变异跑到第 11 个就超时了。
        surv = [r for r in results if r["verdict"] == "SURVIVED"]
        print()
        print(f"存活 {len(surv)} 个，其中抽样 {min(validate, len(surv))} 个跑全量复核"
              f"（收窄可能藏住跨路径的失败 —— 只跑收窄的话 SURVIVED 有可能是假的）")
        recheck = []
        for r in surv[:validate]:
            # **按精确偏移重放**，不重新生成再按 (line, kind) 匹配：
            # 同一行可能有两个同类变异（`a or b or c` 有两个 `or`），
            # 那样匹配会取到**另一个**，复核结果说的就不是这个存活变异了。
            # 复核的全部意义就是验证收窄可信，它自己配错对象就毫无意义。
            p = scr / r["file"]
            data = p.read_bytes()
            repl = r["repl"].encode("utf-8")
            mutated = data[:r["start"]] + repl + data[r["end"]:]
            try:
                p.write_bytes(mutated)
                st2 = run_suite(scr, [scr / "tests"], timeout=BASELINE_TIMEOUT)
                full = {"red": "caught", "hang": "caught(挂死)",
                        "green": "SURVIVED"}[st2]
            finally:
                p.write_bytes(data)
                clear_pycache(scr)
            r["full_recheck"] = full
            recheck.append(full)
            print(f"  {r['file']}:{r['line']} [{r['kind']}] 收窄说存活 → 全量说 {full}")
        if recheck:
            fl = sum(1 for x in recheck if str(x).startswith("caught"))
            print(f"  收窄造成的假存活：{fl}/{len(recheck)}")

        caught = [r for r in results if r["verdict"] == "caught"]
        hangs = [r for r in results if r["verdict"] == "caught(挂死)"]
        bykind = {}
        for r in results:
            k = r["kind"]
            bykind.setdefault(k, [0, 0])
            bykind[k][1] += 1
            if str(r["verdict"]).startswith("caught"):
                bykind[k][0] += 1
        n_caught = len(caught) + len(hangs)
        n_res = len(results)
        rate = n_caught / max(n_res, 1) * 100
        print()
        print("=" * 78)
        print(f"机械生成变异 {n_res} 个 · 抓到 {n_caught} "
              f"（其中 {len(hangs)} 个是靠**挂死**而非断言抓到的）"
              f" · 漏网 {n_res - n_caught}")
        print(f"**检测率 {rate:.1f}%**"
              f"；只算断言抓到的 {len(caught) / max(n_res, 1) * 100:.1f}%")

        # [WARN] 复核结果必须**同向**修正，不是反向 —— v6.94 修的就是这个方向错误。
        #
        # 「假存活」的定义是：收窄说 SURVIVED、而**全量说抓到**。
        # 也就是说收窄**漏掉**了跨路径的失败。而上面那个检测率用的是**收窄**结果，
        # 所以它**偏低**，真实值**偏高** —— 修正方向是**上调**。
        #
        # 第一版这里写的是「收窄会藏住失败，检测率**偏高**，按比例**下调**」，
        # 与它自己统计的那个量方向相反。后果不是数字难看了，而是**照着做的人
        # 会把一个被低估的检测率再往下调** —— 数字朝「显得更差」的方向偏，
        # 照样是错。这一条和「只报好看的那个数」是同一个问题的两面。
        if recheck:
            fl = sum(1 for x in recheck if str(x).startswith("caught"))
            if fl:
                sampled = min(validate, len(surv))
                est, exact = _recheck_correction(n_caught, n_res, fl, sampled, len(surv))
                print()
                print(f"[WARN] 收窄**漏掉**了 {fl}/{sampled} 个跨路径失败，"
                      f"所以上面 {rate:.1f}% 是**偏低**的"
                      f"（{'存活者全跑了，修正值是准的' if exact else '抽样估的，比例外推'}）："
                      f"全量口径 ≈ {est / max(n_res, 1) * 100:.1f}%。")
                print("  [WARN] 但「全量抓到」不等于「有行为断言钉住」："
                      "只要被改的那一行在 `PIN_ANCHORS` 里，"
                      "`test_v692_pin_anchors.py` 就会报红 —— 那是**行号漂移守卫**，"
                      "抓的是「这行被改了」，不是「行为变了」。"
                      "判它是不是真缺口，要看有没有行为断言真的为它变红。")
        if hangs:
            print()
            print("靠挂死抓到的（单列：断言失败说明「测试在验证这个行为」，")
            print("挂死只说明「这个改动让程序停不下来」——两回事）：")
            for r in hangs:
                print(f"  · {r['file']}:{r['line']} [{r['kind']}] {r['detail']}")
        print()
        print("按算子分（这才是「哪些形状的错抓得住」）：")
        for k in sorted(bykind):
            c, n = bykind[k]
            print(f"  {k:<10} {c:>2}/{n:<3} {c / n * 100:>5.1f}%")
        print()
        print("对照：手工挑的 9 个变异是 75.0%（专挑已文档化的真实缺陷，")
        print("      而一个缺陷被文档化往往正因为它已被抓到过 —— 选择偏差偏高）")
        out = S / ".research" / "mutation_systematic.json"
        out.write_text(json.dumps({"cap": cap, "seed": 20261013,
                                   "dropped": dropped, "results": results},
                                  ensure_ascii=False, indent=1), encoding="utf-8")
        print()
        print(f"落盘 → {out.name}")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _fingerprint(root: Path, exts=(".py",)):
    """目录下关键文件的 sha256 指纹 —— 用来证明「一个字节都没动」。"""
    import hashlib

    out = {}
    for f in sorted(root.rglob("*")):
        if f.is_file() and f.suffix in exts and "__pycache__" not in f.parts:
            out[f.relative_to(root).as_posix()] = hashlib.sha256(
                f.read_bytes()).hexdigest()
    return out


def _module_fingerprint(root: Path, modules) -> dict:
    """**只**指纹被测模块 —— 精确的威胁模型。

    ## 为什么不用全树指纹

    v6.89 的教训是「变异写进了真实工作区」，所以我第一版比全树。
    结果 v6.93 那次实跑：我在它跑到一半时新建了
    `tests/boundary_status.py`，探针在结束核对时发现工作区变了，
    **拒绝出结果、退出 1** —— 87 个变异全跑完了、数字在日志里。

    那次报警是**对的**：一个变异探针如果默默接受"跑的过程中工作区变了"，
    它就是 v6.89 事故本身。

    但那个版本有个副作用：它让我在跑之前不敢碰任何文件 ——
    而那恰恰是当初要加这道门想避免的状态。**保守到不敢动的门是废门。**

    ## 精确的威胁模型是什么

    `mutate_gen` **只会**变异 `BD.MODULES` 里那几个文件。
    所以真正必须「一个字节都不变」的就是它们。
    其余文件（测试、文档、我自己写的分析脚本）在跑的过程中变化，
    对这次测量**没有任何影响**：测试跑在副本上，副本在 T0 就定好了。

    于是分两级：
      · BD.MODULES 变了 -> 硬失败
      · 其余变了       -> 打印出来，不失败
    """
    import hashlib

    out = {}
    for name in sorted(modules):
        f = root / name
        out[name] = (hashlib.sha256(f.read_bytes()).hexdigest()
                     if f.is_file() else None)
    return out


def _is_under(path: Path, root: Path) -> bool:
    """path 是否在 root 之下（realpath 比较，防 .. 与软链绕过）。"""
    try:
        Path(os.path.realpath(str(path))).relative_to(
            Path(os.path.realpath(str(root))))
        return True
    except ValueError:
        return False


def _pick_modules(mods, only=(), skip=()):
    """按 --only / --skip 收窄模块集合（mods 由调用方传进来）。

    为什么不自己 import：`import analysis.boundaries as BD` 是在
    boundary_run 内部做的（为了 --check 走快路径时不拖慢启动），
    模块级拿不到它。
    Semantics are an INTERSECTION: pick by `only` first, then remove `skip`
    from what is left.  Neither given = everything (denominator stays 85).

    `--only X --skip X` therefore yields an empty set and the caller exits 1
    instead of falling back to the full run.  That is deliberate: a typo that
    silently runs everything *looks* fine while the denominator is wrong,
    which is the hardest kind of error to notice.
    """
    mods = list(mods)
    if only:
        want = {n if n.endswith(".py") else n + ".py" for n in only}
        unknown = want - set(mods)
        if unknown:
            print(f"  --only 里的模块不在清单内：{sorted(unknown)}")
        mods = [m for m in mods if m in want]
    if skip:
        drop = {n if n.endswith(".py") else n + ".py" for n in skip}
        mods = [m for m in mods if m not in drop]
    return mods


def boundary_run(cap_per_kind: int = 0, validate: int = 6,
                 only: tuple = (), skip: tuple = ()):
    """`only` / `skip` 把要跑的模块收窄到 BD.MODULES 的子集。

    ## 为什么需要它

    全量 `--boundaries` 一次约 90 分钟，而 v6.91 那次实跑**在 67/87 处被
    服务器重启掐断** —— 掐掉的正是 `validate_report.py` 的 20 条，
    于是那 20 条至今一次没跑过。

    没有收窄开关的话，想补一次就得从第 1 条重跑 90 分钟，
    而时间越多被掐断的概率越大。**收窄让「补跑剩下的」变成一次 20 分钟的活。**

    [WARN] 收窄会改变**分母**：报出来的检测率只对 `only`/`skip` 之后的集合成立。
    所以输出里必须把实际参与的模块与边界数一起打出来，
    不能让人拿一个 20 条的检测率当 87 条的去用。
    """
    """**只变异边界** —— 这样检测率能直接换算成「没被钉住的边界数」。

    ## 为什么要有这个模式

    `systematic()` 是全模块随机抽样，回答「这套测试整体有多可靠」。
    但 v6.79~v6.88 我踩的坑（陈旧 `.pyc`、缓存分支、封顶被 Tier 抬上去、
    `total=101`、单字引号、`read_text` 换行转换）**全部落在边界与异常路径**，
    一次典型输入都没有。

    `analysis/boundaries.py` 提取出 **85 个边界**（分母）。
    如果变异只从这 85 个里取，那么：

        没被钉住的边界数 ≈ 85 × (1 − 检测率)

    这就不是一个抽象百分比，而是一份**带编号的待办清单**。

    ## 变异怎么从边界生成

    边界清单给的是 (文件, 行号, 类型)；把它喂给 `mutate_gen`，
    只保留**行号命中该边界**的变异。类型到算子的对应：
      `incl`  → 比较算子翻转（`<` ↔ `<=`）
      `zero`  → 比较算子翻转（`>` ↔ `>=`）
      `len`   → 比较算子翻转 + 数值 +1
      `thresh`→ 数值 +1
      `guard` → 去掉 `not`

    对不上的边界（比如某行没有可翻转的算子）如实跳过并计数 ——
    跳过的部分不能悄悄消失，否则分母又变小了。
    """
    import mutate_gen
    import analysis.boundaries as BD

    if anchors_ok() != 0:
        return 1

    # The module selection and the empty-set guard must sit BEFORE
    # make_copy / run_suite.  Written after them, it burns a full copy plus a
    # ~4 min baseline run before admitting the module name was wrong.
    # Caught by test_boundary_run_refuses_to_continue_with_an_empty_module_set.
    modules = _pick_modules(list(BD.MODULES), only, skip)
    print(f"Modules in this run ({len(modules)}): {', '.join(modules)}")
    if not modules:
        print("  No modules to run -- --only/--skip named something outside the "
              "inventory.  An empty set must NOT fall back to the full run: it "
              "would look like a clean run while the reported denominator is the "
              "wrong one.")
        return 1

    tmp = Path(tempfile.mkdtemp(prefix="drux_mut_bnd_"))
    print()
    print(f"副本：{tmp}")
    print()
    try:
        scr = make_copy(tmp)
        base = run_suite(scr, [scr / "tests"], timeout=BASELINE_TIMEOUT)
        if base != "green":
            print(f"  副本自检没过（{base}），后续结果一律不作数。")
            return 1
        print("  基线 green [OK]")
        print()

        # --- 清单 → 变异 ---
        #
        # [WARN][WARN] **变异必须从副本取**（`scr / f`，不是 `S / f`）。
        #
        # 第一版这里写的是 `S / f`，于是 `Mutant.path` 指向**真文件**，
        # 后面 `p.write_bytes(m.apply(data))` 把变异直接写进了真实工作区 ——
        # 副本隔离被完全绕开。
        #
        # 实测后果：一次前台实跑被我用 `Select-Object -First 30` 掐断管道，
        # 进程被杀、`finally` 的还原没执行，`score.py` 两行
        # （`if not query:` → `if query:`、`if not content:` → `if content:`）
        # **留在工作区没还原**。而那两处不是我提交的改动，
        # 下一次 `git status` 之前我一直以为工作区是干净的。
        #
        # 两条铁律：① 变异对象必须来自副本路径 ② 跑完校验真实树没变。
        inventory = []
        for f in modules:
            p = S / f
            if not p.exists():
                continue
            inventory.extend(BD.extract(p))
        byline = {}
        for b in inventory:
            byline.setdefault((b.file, b.line), []).append(b.kind)

        KIND_OK = {"incl": ("compare",), "zero": ("compare",),
                   "len": ("compare", "const"), "thresh": ("const",),
                   "guard": ("not",)}
        print(f"边界清单：{len(inventory)} 个 —— **这是这批的分母，不是全量的 85**")
        mutants, matched_ids, skipped = [], set(), []
        for f in modules:
            p = S / f
            if not p.exists():
                continue
            # [NOTE] 从**副本**取变异。`Mutant.path` 会跟着走，所以这一行
            #   决定了后面写到哪儿 —— 写 `S / f` 就是往真工作区写。
            cp = scr / f
            if not cp.exists():
                continue
            ms, _ = mutate_gen.generate(cp, cap=10 ** 6)
            for m in ms:
                for kind in byline.get((f, m.line), ()):
                    if m.kind in KIND_OK.get(kind, ()):
                        mutants.append((m, kind))
                        matched_ids.add(f"{f}:{m.line}:{kind}")
                        break

        # 一行多个变异时按 (行, 算子) 去重，只取第一个，避免边界被重复计权
        seen, uniq = set(), []
        for m, kind in mutants:
            k = (m.file, m.line, m.kind)
            if k in seen:
                continue
            seen.add(k)
            uniq.append((m, kind))
        if cap_per_kind:
            bykind = {}
            for m, kind in uniq:
                bykind.setdefault(kind, []).append((m, kind))
            uniq = [x for k in sorted(bykind) for x in bykind[k][:cap_per_kind]]

        uncovered_ids = {b.bid for b in inventory} - matched_ids
        for b in inventory:
            if b.bid in uncovered_ids:
                skipped.append(b)

        bykind = {}
        for m, kind in uniq:
            bykind.setdefault(kind, []).append(m)
        print(f"边界清单 {len(inventory)} 个（分母）")
        for k in sorted(bykind):
            print(f"  {k:<8} 生成变异 {len(bykind[k])}")
        print(f"  合计 {len(uniq)} 个边界变异")
        if skipped:
            print(f"  [WARN] {len(skipped)} 个边界**无法生成变异**（该行没有可翻转的算子/常量）")
            print("     它们仍是分母的一部分，但没有变异能探测 —— 如实列出，不静默丢弃：")
            for b in skipped[:14]:
                print(f"     · {b.file}:{b.line} [{b.kind}] {b.code}")
            if len(skipped) > 14:
                print(f"     …还有 {len(skipped) - 14} 个")
        print()

        # 被测模块：硬失败（见 _module_fingerprint 的说明）
        real_modules = _module_fingerprint(S, modules)
        # 全树：只用于跑完之后把变化打印出来，不作为失败条件
        real_fingerprint = _fingerprint(S)

        results = []
        for i, (m, kind) in enumerate(uniq, 1):
            p = m.path
            assert _is_under(p, tmp), (
                f'变异目标 {p} 不在副本目录 {tmp} 下 —— '
                f'第一版就是这么把变异写进真实工作区的')
            data = p.read_bytes()
            t0 = time.time()
            try:
                p.write_bytes(m.apply(data))
                st = run_suite(scr, tests_touching(scr, p.stem))
                verdict = {"red": "caught", "hang": "caught(挂死)",
                           "green": "SURVIVED"}[st]
            finally:
                p.write_bytes(data)
                clear_pycache(scr)
            dt = time.time() - t0
            bid = f"{m.file}:{m.line}:{kind}"
            print(f"[{i:>2}/{len(uniq)}] {verdict:<11} {bid:<34} {dt:>5.1f}s",
                  flush=True)
            results.append({"bid": bid, "file": m.path.name, "line": m.line,
                            "kind": kind, "op": m.kind, "detail": m.detail,
                            "verdict": verdict, "start": m.start,
                            "end": m.end, "repl": m.repl,
                            "seconds": round(dt, 1)})

        # 跑完核对：真实工作区一个字节都不能变
        now_modules = _module_fingerprint(S, modules)
        broken = [k for k in real_modules if real_modules[k] != now_modules.get(k)]
        if broken:
            raise RuntimeError(
                f'被测模块被改动了：{broken}。\n'
                f'  这就是「改坏工作区而不自知」——比没测更糟。\n'
                f'  变异必须只在副本上跑；Mutant.path 要来自 scr / f。\n'
                f'  （其余文件在跑的过程中变化不影响这次测量，只打印不报错。）')

        # 其余文件的变化：报出来，但不失败
        now = _fingerprint(S)
        touched = ([k for k in real_fingerprint if real_fingerprint[k] != now.get(k)]
                   + [k for k in now if k not in real_fingerprint])
        if touched:
            print()
            print(f'[INFO] 跑的过程中真实树有 {len(touched)} 处变化（不影响本次测量）：'
                  f'{touched[:6]}')
            print('   被测模块（BD.MODULES）逐字节未变 —— 那一项才是硬门。')

        hangs = [r for r in results if r["verdict"] == "caught(挂死)"]
        caught = [r for r in results if r["verdict"] == "caught"]
        n_caught = len(caught) + len(hangs)
        unpin = [r for r in results if r["verdict"] == "SURVIVED"]

        print()
        print("=" * 78)
        print(f"边界 {len(inventory)} 个 · 可探测 {len(uniq)} 个 · "
              f"钉住 {n_caught} · 未钉住 {len(unpin)} · 无变异可探测 {len(skipped)}")
        if uniq:
            print(f"**边界检测率 {n_caught / len(uniq) * 100:.1f}%**")
        print()
        print(f"⇒ 按分母折算：{len(inventory)} 个边界里，**{len(unpin)} 个改了没被发现**")
        print()
        bykind_all = {}
        for b in inventory:
            bykind_all.setdefault(b.kind, [0, 0])
            bykind_all[b.kind][1] += 1
        unpinned_ids = {r["bid"] for r in unpin}
        for b in inventory:
            if b.bid in unpinned_ids:
                bykind_all[b.kind][0] += 1
        print("按类型（未钉住 / 总数）：")
        for k in sorted(bykind_all):
            u, t = bykind_all[k]
            print(f"  {k:<8} {u:>3} / {t:<3}")
        print()
        if unpin:
            print("未钉住的边界（这就是待办清单）：")
            for r in unpin:
                print(f"  {r['bid']:<34} {r['detail'][:44]}")
        if hangs:
            print()
            print("靠挂死抓到的（单列：断言失败说明「测试在验证这个行为」，")
            print("挂死只说明「这个改动让程序停不下来」）：")
            for r in hangs:
                print(f"  {r['bid']}  {r['detail'][:44]}")

        out = S / ".research" / "boundary_mutants.json"
        out.write_text(json.dumps(
            {"inventory_total": len(inventory), "probed": len(uniq),
             "caught": n_caught, "unpinned": len(unpin),
             "no_mutant": len(skipped),
             "unpinned_ids": sorted(unpinned_ids),
             "results": results}, ensure_ascii=False, indent=1),
            encoding="utf-8")
        print()
        print(f"落盘 → {out.name}")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description="变异测试：把代码改坏，看测试会不会红")
    ap.add_argument("--report", action="store_true", help="实跑手工挑的变异（慢）")
    ap.add_argument("--systematic", action="store_true",
                    help="实跑**机械生成**的变异（去选择偏差，慢）")
    ap.add_argument("--boundaries", action="store_true",
                    help="**只变异边界** —— 检测率可折算成「没被钉住的边界数」")
    ap.add_argument("--cap", type=int, default=8, help="每个文件取几个变异")
    ap.add_argument("--check", action="store_true", help="只验变异锚点（秒级）")
    ap.add_argument("--only", action="append", default=[], metavar="FILE",
                    help="--boundaries 只跑这些模块（可重复）。"
                         "**会改变分母**，报出的检测率只对这批成立")
    ap.add_argument("--skip", action="append", default=[], metavar="FILE",
                    help="--boundaries 跳过这些模块（可重复）")
    a = ap.parse_args(argv)
    if a.check:
        return anchors_ok()
    if a.boundaries:
        return boundary_run(only=tuple(a.only), skip=tuple(a.skip))
    if a.systematic:
        return systematic(cap=a.cap)
    return report()


if __name__ == "__main__":
    sys.exit(main())
