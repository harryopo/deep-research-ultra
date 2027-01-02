#!/usr/bin/env python3
"""preflight — 过程门：对 Lead 自己的工作做机械检查，而不只是对报告做。

## 为什么要有这个

本项目至今 1100+ 项测试**全是检查产出**（报告、账本、防伪戳、文档数字）。
**对过程零检查** —— 这就是缺口。

`docs/dev/v6.84-过程门与文献依据.md` 记了为什么这不是"再加几条提醒"：

- Huang et al. 2024 / 2402.08115：LLM **没有外部信号时无法可靠自我纠正**，
  加自我验证**让性能变差**，应做成 LLM-Modulo（验证交给外部可靠系统）
- 2606.19544：高重测一致性可以与严重偏置**并存** —— 我重读自己的产出觉得
  "没问题"，那是高可复现性配低效度；原始一致率把区分度高估 33–41pp
- 2507.06920：LLM 的错误**高度聚集**，同模型验证者有**相同的盲区**
  （homogenization trap）

所以过程门只做一件事：**用结构上不同、失效模式不相关的东西去查。**
具体就是可执行的检查 —— 脚本要么跑得起来要么跑不起来，没有"感觉"。

## 明确不做的事

**不做自我复述/自我审查环节。** 那是把验证拉回同一个模型的同一次推理，
按上面三篇的结论不但无效还有害。这里只做能机械判定的。

## 检查项

1. `smoke`   每个脚本能 import、`--help` 能跑（抓语法错、缺 import、坏引号）
2. `single`  被钉住的"单一来源"概念只在一处定义（抓同一件事两份实现）
3. `prov`   CHANGELOG 里标了「实测」的条目，其数字能被某个受版本控制的
            脚本或夹具复算（抓"结论挂在一个别人跑不了的草稿上"）

## 用法

    python preflight.py            # 全跑，exit 0 = 过
    python preflight.py --only smoke
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
SKILL = SCRIPTS.parent
# SKILL = <repo>/skills/deep-research-ultra → 往上是
#   parents[0] <repo>/skills    parents[1] <repo>    parents[2] <repo>/skills 的父
# 仓库根是 parents[1]。第一版写的是 parents[2]，指到 <repo>/skills 去了 ——
# 过程门第一次跑就报「找不到 CHANGELOG 的版本段」，它自己把这条抓出来了。
REPO = SKILL.parents[1]

# 「单一来源」概念清单：concept -> 只允许在哪一个文件里定义
# 起因是 v6.83 出现过两份锚词表并存（分析脚本自写了一份，score.py 一份），
# 两份都合理、算出来的收益差一倍，直到把同一个测试挂在两份表上才暴露。
SINGLE_SOURCE = {
    "主题锚词表": SCRIPTS / "score.py",            # ANCHOR_HINTS
}

# 这些文件不是可执行脚本，跑它们没有意义。
# **只排除这几个具体文件，不是排除所有下划线开头的**——第一版用
# `startswith("_")` 过滤，于是 `_v684_tmp_broken.py` 这类坏脚本能溜过去。
_DUNDER = {"__init__.py", "__main__.py"}


def _out(ok: bool, label: str, detail: str = "") -> bool:
    mark = "OK  " if ok else "FAIL"
    print(f"  [{mark}] {label}" + (f"  {detail}" if detail else ""))
    return ok


def _last_line(text: str, fallback: str = "") -> str:
    """取子进程输出的最后一行；**输出为空时给兜底，不许越界**。

    v6.97 的起因：证伪新测试时看到 preflight 崩在
        (r.stdout or "").strip().splitlines()[-1][:70]
    抛 `IndexError: list index out of range`。
    触发条件是子进程「非零退出且 stdout 为空」——
    而这恰恰是**脚本自己崩了**时最常见的样子（Python 把 traceback 写 stderr）。

    也就是说：**子进程崩 → 门也跟着崩**，崩的还是 traceback 而不是 FAIL。
    一道检查工具自己抛异常，比没有它更让人不信任——
    v6.84 那次 `parents[2]` 就是同一类，只是那次是路径错、这次是取值越界。

    检查失败是一个**要报告的结果**，不是一个异常。所以兜底成 stderr 的第一行，
    真的一行都没有才用 fallback，绝不让门因为想打印失败原因而自己失败。
    """
    for src in (text, ""):
        lines = [line.strip() for line in (src or "").splitlines() if line.strip()]
        if lines:
            return lines[-1][:70]
    return fallback


# ---------------------------------------------------------------------------
# 1) smoke：脚本能跑起来
# ---------------------------------------------------------------------------

def _script_ok(p: Path) -> tuple[bool, str]:
    """跑一次 `--help`，判它是不是「argparse 打印帮助后正常退出」。

    **不能用退出码判。** 第一版写成 `returncode not in (0, 1, 2)` 就放行，
    而 `SyntaxError` 的退出码恰好也是 **1** —— 于是本轮 E 类错误的典型形态
    （中文引号提前闭合、缺 import）**整类漏过**，门形同虚设。

    判据改成看输出：正常的 argparse 退出必然打 usage/--help；
    出现 Traceback / SyntaxError 就是崩，哪怕退出码落在 (0,1,2) 里。
    """
    try:
        r = subprocess.run([sys.executable, str(p), "--help"],
                           capture_output=True, text=True,
                           encoding="utf-8", errors="replace",
                           cwd=str(SCRIPTS), timeout=120)
    except subprocess.TimeoutExpired:
        return False, "超时"
    blob = (r.stdout or "") + (r.stderr or "")
    if "Traceback" in blob or "SyntaxError" in blob or "ModuleNotFoundError" in blob:
        first = next((ln for ln in blob.splitlines()
                      if "Error" in ln or "Traceback" in ln), "")
        return False, (first.strip()[:60] or f"exit={r.returncode}")
    if "usage" not in blob.lower() and "--help" not in blob.lower():
        # 没崩，但也没打出帮助——可能是这个脚本本来就不收 --help。
        # 判为可疑而不判为崩：判据放宽是为了不误伤，代价是可能漏掉
        # "脚本忽略了 --help 静默干了别的事"，那属于另一类问题。
        return True, "（未打印 usage，按可疑但不判崩）"
    return True, ""


def check_smoke() -> bool:
    print("smoke —— 每个脚本能 import 且 --help 不崩")
    print("  （v6.84：E 类错误「对运行时行为假设错误」共 4 次，是本轮最高频的一类。"
          "中文引号提前闭合、缺 import 都是这一类，而它们全部表现为"
          "「脚本在真正该干活的那一刻崩」）")
    print()
    ok = True
    scripts = sorted(p for p in SCRIPTS.glob("*.py")
                     if p.name not in _DUNDER)
    crashed = []
    for p in scripts:
        good, why = _script_ok(p)
        if not good:
            crashed.append(f"{p.name}({why})")
    ok &= _out(not crashed,
                f"{len(scripts)} 个脚本 --help 全部正常",
                f"崩的: {crashed}" if crashed else "")

    ana = sorted((SCRIPTS / "analysis").glob("*.py"))
    acrashed = []
    for p in ana:
        good, why = _script_ok(p)
        if not good:
            acrashed.append(f"{p.name}({why})")
    ok &= _out(not acrashed,
                f"{len(ana)} 个 analysis 脚本 --help 全部正常",
                f"崩的: {acrashed}" if acrashed else "")
    return ok


# ---------------------------------------------------------------------------
# 2) single：单一来源
# ---------------------------------------------------------------------------

def check_single_source() -> bool:
    print()
    print("single-source —— 被钉住的概念只在一处定义")
    print("  （v6.83 出过两份锚词表并存：分析脚本自写一份、score.py 一份，"
          "算出来的收益差一倍，直到把同一个测试挂在两份表上才暴露）")
    print()
    ok = True
    for concept, owner in SINGLE_SOURCE.items():
        hits = []
        marker = "ANCHOR_HINTS"
        for p in sorted(SCRIPTS.rglob("*.py")):
            if any(part.startswith('.') for part in p.relative_to(SCRIPTS).parts):
                continue          # gitignore 的草稿目录不参与——它不进包
            if "tests" in p.relative_to(SCRIPTS).parts:
                continue          # 测试里引用不算定义
            try:
                tree = ast.parse(p.read_text(encoding="utf-8"))
            except (SyntaxError, UnicodeDecodeError):
                continue
            for n in ast.walk(tree):
                if isinstance(n, ast.Assign):
                    tgts = [t.id for t in n.targets if isinstance(t, ast.Name)]
                    if marker in tgts:
                        hits.append(p.relative_to(SCRIPTS).as_posix())
        allowed = owner.relative_to(SCRIPTS).as_posix()
        others = [h for h in hits if h != allowed]
        ok &= _out(not others, f"「{concept}」只定义在 {allowed}",
                   f"另有定义: {others}" if others else
                   f"（共 {len(hits)} 处）")
    return ok


# ---------------------------------------------------------------------------
# 3) prov：结论挂在可复算的物件上
# ---------------------------------------------------------------------------

# CHANGELOG 里标「实测」且带数字的版本 → 必须有受版本控制的复算脚本
# 键是 CHANGELOG 里的版本号，值是能复算它的脚本
PROVENANCE = {
    # v6.84.0 之前不强制：那时的版本段里 23 个里有 20 个含实测数字，
    # 全补分析脚本等于补一套没用的东西。检查从 v6.84.0 起生效，
    # 之前的条目视为既有事实（见 BASELINE）。
    "v6.83.0": [SCRIPTS / "analysis" / "relevance.py"],
    "v6.86.0": [SCRIPTS / "analysis" / "holdout.py"],
    # v6.88 的**分母 85** 由 boundaries.py 复算（秒级，进过程门）。
    # 注意同一版的 **56.2% 检测率** 不在此列：它要跑变异探针约 30 分钟，
    # 放进过程门就没人会跑（慢到没人跑的门等于没有）。
    # 那部分靠 `probe_mutation.py --systematic` 手动复算，
    # 结果落在 `.research/mutation_systematic.json`，并在 CHANGELOG 写明样本量。
    "v6.88.0": [SCRIPTS / "analysis" / "boundaries.py"],
    # v6.95 与上面三条不同：它量的是**一阶**问题 ——「产出的东西对不对」，
    # 而前三条量的是「记在案的数字能不能被别人重跑」。它也更快（~4 秒），
    # 所以进 PROVENANCE 而不是 EXEMPT。
    # 第一次跑就红：dr-024 期望 evicted_lru 按条目数淘汰时 +1，实得 0。
    # 修好后 2/2 条评测 8/8 项期望通过，**未纳入 38/40（需人判，不计通过）**。
    "v6.95.0": [SCRIPTS / "evals" / "run_evals.py"],
    # v6.96 的实测数字就是 v6.95 那个评测器的覆盖面（2/40 -> 6/40、28/28 项），
    # 复算脚本仍是同一个。登记两次是因为按版本段核对 ——
    # 「这版没登记新东西」不是豁免的理由，那会让规则形同虚设。
    "v6.96.0": [SCRIPTS / "evals" / "run_evals.py"],
    # v6.100.1 的实测数字是**计数**（全量 1438 项 / 1436 过 / 0 挂 / 2 跳）
    # 与安装位复测结论，复算入口是 run_all_tests.py 与
    # package_release.py 的安装布局验证 —— 都不在 EXEMPT 豁免理由里，
    # 所以按趋势登记，与 v6.83/v6.86/v6.88 同一模式。
    "v6.100.1": [SCRIPTS / "sync_test_counts.py"],
    # v6.103 把 dr-040（拒绝假可用）从散文期望变成 6 条机械判据，
    # 数字（13/13 条评测、57/57 项期望）由同一个评测器复算 —— 秒级、全离线，
    # 所以进 PROVENANCE（与 v6.95/v6.96 同一模式）。
    "v6.103.0": [SCRIPTS / "evals" / "run_evals.py"],
    # v6.104 的数字是跨语言判定的实测（unrated 100% / AUC 0.500 / 四种候选修法
    # 在三套量法上的 precision/recall），复算入口是 analysis/crosslang.py ——
    # 秒级、全离线、结果确定，所以进 PROVENANCE。
    "v6.104.0": [SCRIPTS / "analysis" / "crosslang.py"],
    # v6.105 的回执里引用的那组数字（中文查询 × 外文语料 → 判定器 100% 判
    # unrated、AUC 0.500、recall 0%）与 v6.104 是同一批实测，复算入口不变。
    "v6.105.0": [SCRIPTS / "analysis" / "crosslang.py"],
    # v6.106 的数字是矛盾检测与报告结论章的实测（4 对对立结论旧 0 条 → 新 3 条、
    # 同立场与子串陷阱 0 条、报告结论章的分档与正文），复算入口是
    # analysis/contradictions.py —— 秒级、全离线。
    "v6.106.0": [SCRIPTS / "analysis" / "contradictions.py"],
    # v6.107 的数字是 MECE 校验的两个分数与计划读回的实测（overlap 旧 0.00 → 新 0.50、
    # coverage 旧 1.00 → 新 0.00、读回后能遍历 3 个节点），复算入口是
    # analysis/mece.py —— 秒级、全离线。
    "v6.107.0": [SCRIPTS / "analysis" / "mece.py"],
    # v6.136 的数字是**打包线的实测**：包内 1571 过 / 0 挂 / 9 跳、仓库侧 1581 项、
    # 5 处计数位点对齐。仓库侧计数由 sync_test_counts.py 自量（--write 落盘），
    # 包内那份由 package_release.py 的「包内验证 + 安装布局验证」跑出来。
    # 两个入口都要跑几分钟到十几分钟，所以这道门只核对脚本在库，不每跑一次门就跑一次包。
    "v6.136.0": [SCRIPTS / "sync_test_counts.py", SCRIPTS / "package_release.py"],
    # v6.138 的数字就是**基准尺自己的输出**（2/8 通过、case_pass_rate 0.250、
    # A2/A3/A4 各 0 issue 0 warning），复算入口是 bench_metrics.py ——
    # 全离线、秒级、结果确定，跑一次就是一次复核。
    "v6.138.0": [SCRIPTS / "bench_metrics.py"],
    # v6.139 的数字是**同一个基准尺第二次的输出**（3/9 通过、case_pass_rate 0.333、
    # A9 实测 捞到 21 / 相关 1 / 判不了 0 / 未归属 0），复算入口仍是
    # bench_metrics.py —— 一趟跑完就是一个案例一行、三档数全打出来。
    # 登记两次的理由同 v6.95/v6.96：按版本段核对，「这版没登记新东西」不是豁免理由。
    "v6.139.0": [SCRIPTS / "bench_metrics.py"],
    # v6.140 有两组数字，两组都可复算：
    # ①基准尺（7/10 通过、case_pass_rate 0.700、A1/A2/A3/A6/A10 全绿）→ bench_metrics.py
    # ②数字门在真实报告上的判红率（32/2248 = 1.4%）→ 直接对
    #   benchmarks/linux-ops/run-*/report.md 跑 validate_report.py --json，
    #   读 stats.numbers_unmatched / numbers_checked 即可，不需要额外脚本。
    "v6.140.0": [SCRIPTS / "bench_metrics.py"],
    # v6.141 的数字全部出自两个脚本自己：run_state.py 的 `--state <dir>` 打一行
    # 摘要（查询 / 尝试 / 结果 / 轮次 / 失败 / 用时 / 任务状态分布），碰到"引擎没取
    # 到数据"时的停止原因也在这行里；fanout.py 的任务表与覆盖率矩阵是纯函数输出
    # （额度、截断条数、逐叶子命中数），不联网也能复算。所以复算入口就是这两个脚本，
    # 不需要重跑联网检索：账本与任务表都可从磁盘或计划重放。
    "v6.141.0": [SCRIPTS / "run_state.py", SCRIPTS / "fanout.py"],
    # v6.142 的数字出自两处：①三类缺口的判据与清单（A/B/C 计数、每类每轮 ≤2 条、
    # 停因六种）是 drill.py 的纯函数，`python -c "import drill; ..."` 或跑
    # tests/test_v6141_drill.py 即可复算，不联网；②账本口径（每条 claim 的独立
    # 注册域）由 ledger.py 的 domains_by_claim 给，`--state` 之外不需要新脚本。
    # "越补越坏"（B 从 10 涨到 20）这次实际发生并被 regressions() 拦住，它的
    # 复算方式是同一份 gaps.json 里的 gaps_before/gaps_after/regressed 三个字段。
    "v6.142.0": [SCRIPTS / "drill.py", SCRIPTS / "fanout.py"],
    # v6.143 的数字出自两处：①基准 7/10 → 9/10 的 A4/A5 转 pass 由 bench_metrics.py
    # 复算（全离线、秒级，`--assert-no-regression` 就是回归门）；②三色计数与
    # "缺什么证据"由 evidence_grade.grade_all 复算（纯函数，喂 claims+sources 即可），
    # 34 项测试钉住四档判据的正反例。两处都不联网。
    "v6.143.0": [SCRIPTS / "bench_metrics.py", SCRIPTS / "evidence_grade.py"],
    # v6.144：查询扩展三轴与盲区扫描改的是"搜什么"，基准的 A8/A11 直接量它。
    # A11 的六条变体由 expand.py 复算（纯函数、无网络），A8 的"补进几条候选"
    # 由 discovery.py 复算（清单式扫描，确定性）。
    "v6.144.0": [SCRIPTS / "bench_metrics.py", SCRIPTS / "discovery.py",
                 SCRIPTS / "expand.py"],
    # v6.145：通道保真。判定本体是 q_fidelity.py（纯函数、离线），新通道在
    # engines/fallback.py。复核方式：q_fidelity.assess() 喂结果集即可，或整跑一次看
    # stderr 的「[CHECK] 检索保真」与产出里的 query_fidelity。
    "v6.145.0": [SCRIPTS / "q_fidelity.py", SCRIPTS / "engines" / "fallback.py",
                   SCRIPTS / "bench_metrics.py"],
"v6.146.0": [SCRIPTS / "rescue.py", SCRIPTS / "research.py",
                   SCRIPTS / "bench_metrics.py"],
	# v6.147.0：中文词项边界。**不新增复算脚本是刻意的** —— 2×2 的八个数字
	# （E00/E01/E10/E11 与三个效应）全部可由 `score._score_relevance()` 在冻结夹具
	# `benchmarks/incidents/2026-12-15-policy-subsidy/candidates.json` 上重算：
	# 读 candidates，逐条喂 `snippet`（→当 E01）与 `bodies/*.txt`（→当 E11），配对取均值。
	# 已实测「真函数输出 = 离线预测」0 条不一致，再包一层脚本只是给同一件事造第二个入口。
	"v6.147.0": [SCRIPTS / "score.py"],
    "v6.148.0": [SCRIPTS / "body_fetch.py", SCRIPTS / "score.py"],
    "v6.148.1": [SCRIPTS / "engines" / "fallback.py"],
    "v6.148.2": [SCRIPTS / "body_fetch.py"],
    "v6.149.0": [SCRIPTS / "pdf_text.py", SCRIPTS / "body_fetch.py"],
    "v6.149.1": [SCRIPTS / "attribution.py", SCRIPTS / "plan.py",
                 SCRIPTS / "reflect.py"],
    "v6.150.0": [SCRIPTS / "plan.py"],
    # v6.151~154：同一轮的四个台阶，改动的文件不同，所以分开列——
    # PROVENANCE 的用途是"这个版本号的数字能在哪些文件里复核"，合并会失去追溯价值。
    "v6.151.0": [SCRIPTS / "attribution.py", SCRIPTS / "research.py"],
    "v6.152.0": [SCRIPTS / "reflect.py"],
    "v6.153.0": [SCRIPTS / "plan.py", SCRIPTS / "reflect.py"],
    "v6.154.0": [SCRIPTS / "plan.py"],
    "v6.155.0": [SCRIPTS / "attribution.py", SCRIPTS / "reflect.py"],
    "v6.156.0": [SCRIPTS / "body_fetch.py", SCRIPTS / "reflect.py",
                 SCRIPTS / "research.py"],
    "v6.158.2": [SCRIPTS / "tests" / "test_v6163_privacy_paths.py"],
    "v6.158.3": [SCRIPTS / "provenance.py", SCRIPTS / "ledger.py",
                 SCRIPTS / "research.py",
                 SCRIPTS / "tests" / "test_v6164_ledger_body.py"],
    "v6.158.4": [SCRIPTS / "body_fetch.py",
                 SCRIPTS / "tests" / "test_v6165_body_container.py"],
    "v6.158.5": [SCRIPTS / "attribution.py", SCRIPTS / "plan.py",
                 SCRIPTS / "reflect.py",
                 SCRIPTS / "tests" / "test_v6166_echo_gap.py"],
    "v6.158.6": [SCRIPTS / "body_fetch.py", SCRIPTS / "provenance.py",
                 SCRIPTS / "attribution.py",
                 SCRIPTS / "engines" / "base.py",
                 SCRIPTS / "tests" / "test_v6167_declared_origin.py"],
    "v6.158.7": [SCRIPTS / "ledger.py", SCRIPTS / "research.py",
                 SCRIPTS / "validate_report.py",
                 SCRIPTS / "tests" / "test_v6168_ledger_declared_origin.py"],
    "v6.158.8": [SCRIPTS / "body_fetch.py",
                 SCRIPTS / "tests" / "test_v6169_fetch_priority.py"],
    "v6.158.9": [SCRIPTS / "plan.py", SCRIPTS / "reflect.py",
                 SCRIPTS / "tests" / "test_v6170_two_roots_requirement.py"],
    "v6.158.10": [SKILL / "references" / "playbooks.md",
                  SCRIPTS / "bench_metrics.py",
                  SCRIPTS / "tests" / "test_v6171_playbooks_command_sync.py"],
    "v6.158.11": [SCRIPTS / "ledger.py", SCRIPTS / "plan.py",
                  SCRIPTS / "reflect.py",
                  SCRIPTS / "tests" / "test_v6172_claim_level_requirements.py"],
    "v6.158.12": [SCRIPTS / "evidence_grade.py", SCRIPTS / "provenance.py",
                  SCRIPTS / "verify_quotes.py",
                  SCRIPTS / "tests" / "test_v6173_expert_review_p0.py"],
    "v6.158.13": [SCRIPTS / "provenance.py", SCRIPTS / "validate_report.py",
                  SCRIPTS / "bench_metrics.py",
                  SCRIPTS / "tests" / "test_v6174_unified_independence_verdict.py"],
    "v6.158.14": [SCRIPTS / "ledger.py",
                  SCRIPTS / "tests" / "test_v6175_claim_support_span.py"],
    "v6.158.15": [SCRIPTS / "verify_quotes.py",
                  SCRIPTS / "tests" / "test_v6176_verify_quotes_supports.py"],
    "v6.158.16": [SCRIPTS / "evidence_grade.py", SCRIPTS / "support_report.py",
                  SCRIPTS / "tests" / "test_v6177_support_graded.py"],
    "v6.158.17": [SCRIPTS / "evidence_grade.py",
                  SCRIPTS / "tests" / "test_v6178_complementary_supports.py"],
    "v6.158.18": [SCRIPTS / "provenance.py", SCRIPTS / "evidence_grade.py",
                  SCRIPTS / "tests" / "test_v6179_dependency_states.py"],
    "v6.158.19": [SCRIPTS / "provenance.py",
                  SCRIPTS / "tests" / "test_v6180_declared_origin_merge.py"],
    "v6.158.20": [SCRIPTS / "provenance_eval.py",
                  SCRIPTS.parent / "benchmarks" / "provenance_pairs.json",
                  SCRIPTS / "tests" / "test_v6181_provenance_goldset.py"],
    "v6.158.21": [SCRIPTS / "evidence_grade.py",
                  SCRIPTS / "tests" / "test_v6182_grade_four_states.py"],
    "v6.158.22": [SCRIPTS / "tests" / "test_v6183_eight_invariants.py"],
    "v6.158.23": [SCRIPTS / "policy_slots.py",
                  SCRIPTS / "tests" / "test_v6185_policy_slots.py"],
    "v6.158.24": [SCRIPTS / "provenance_eval.py",
                  SCRIPTS / "tests" / "test_v6186_signal_eval.py"],
    "v6.158.26": [SCRIPTS / "engines" / "mcp_engines.py",
                  SCRIPTS / "tests" / "test_v6188_mcp_tool_parse.py"],
    "v6.158.27": [SCRIPTS / "engines" / "mcp_engines.py",
                  SCRIPTS / "tests" / "test_v6189_firecrawl_params.py"],
    "v6.158.28": [SCRIPTS / "engines" / "patent_engines.py",
                  SCRIPTS / "tests" / "test_v6190_epo_ops_engine.py"],
    "v6.158.29": [SCRIPTS / "engines" / "patent_engines.py",
                  SCRIPTS / "probe.py",
                  SCRIPTS / "setup-engines.ps1",
                  SCRIPTS / "tests" / "test_v6190_epo_ops_engine.py"],
    "v6.158.30": [SCRIPTS / "engines" / "mcp_engines.py",
                  SCRIPTS / "env_check.py",
                  SCRIPTS / "probe.py",
                  SCRIPTS / "setup-engines.ps1",
                  SCRIPTS / "tests" / "test_v6191_paper_search_alignment.py"],
    "v6.170.0": [
        SCRIPTS.parent.parent.parent / "README.md",
        SCRIPTS.parent.parent.parent / "CHANGELOG.md",
        SCRIPTS.parent.parent.parent / "ci" / "fast_checks.py",
        SCRIPTS.parent.parent.parent / "docs" / "dev" / "2027-01-02-第十二轮协作层与brief视图对抗加固记录.md",
        SCRIPTS.parent / "SKILL.md",
        SCRIPTS.parent / "references" / "cli-reference.md",
        SCRIPTS / "collab.py",
        SCRIPTS / "research.py",
        SCRIPTS / "tests" / "test_v6170_collab_hardening.py",
        SCRIPTS / "tests" / "verify_boundary_pins.py",
    ],
    "v6.169.0": [
        SCRIPTS.parent.parent.parent / "README.md",
        SCRIPTS.parent.parent.parent / "CHANGELOG.md",
        SCRIPTS.parent.parent.parent / "ci" / "fast_checks.py",
        SCRIPTS.parent.parent.parent / "docs" / "dev" / "2027-01-02-第十一轮多Agent协作状态层与上下文经济记录.md",
        SCRIPTS.parent.parent.parent / "index.html",
        SCRIPTS.parent / "SKILL.md",
        SCRIPTS.parent / "references" / "cli-reference.md",
        SCRIPTS / "collab.py",
        SCRIPTS / "research.py",
        SCRIPTS / "tests" / "test_v6169_collab_context.py",
        SCRIPTS / "tests" / "verify_boundary_pins.py",
    ],
    "v6.168.0": [
        SCRIPTS.parent.parent.parent / "README.md",
        SCRIPTS.parent.parent.parent / "CHANGELOG.md",
        SCRIPTS.parent.parent.parent / "ci" / "fast_checks.py",
        SCRIPTS.parent.parent.parent / "docs" / "dev" / "2027-01-02-第十轮报告质量审计数字边界与链接引用记录.md",
        SCRIPTS.parent / "references" / "cli-reference.md",
        SCRIPTS / "claim_support.py",
        SCRIPTS / "support_report.py",
        SCRIPTS / "tests" / "test_v6168_claim_support_numeric_links.py",
        SCRIPTS / "tests" / "test_v6168_report_links_alias.py",
    ],
    "v6.167.0": [
        SCRIPTS.parent.parent.parent / "README.md",
        SCRIPTS.parent.parent.parent / "CHANGELOG.md",
        SCRIPTS.parent.parent.parent / "ci" / "fast_checks.py",
        SCRIPTS.parent.parent.parent / "docs" / "dev" / "2027-01-01-第九轮报告质量审计对抗迭代记录.md",
        SCRIPTS.parent / "references" / "cli-reference.md",
        SCRIPTS / "claim_support.py",
        SCRIPTS / "support_report.py",
        SCRIPTS / "tests" / "test_v6167_claim_support_edges.py",
        SCRIPTS / "tests" / "test_v6167_report_audit_edges.py",
    ],
    "v6.166.0": [
        SCRIPTS.parent.parent.parent / "README.md",
        SCRIPTS.parent.parent.parent / "CHANGELOG.md",
        SCRIPTS.parent.parent.parent / "ci" / "fast_checks.py",
        SCRIPTS.parent.parent.parent / "docs" / "dev" / "2027-01-01-第八轮报告质量审计记录.md",
        SCRIPTS.parent / "SKILL.md",
        SCRIPTS.parent / "references" / "cli-reference.md",
        SCRIPTS / "claim_support.py",
        SCRIPTS / "support_report.py",
        SCRIPTS / "tests" / "test_v6166_report_audit.py",
    ],
    "v6.165.0": [
        SCRIPTS.parent.parent.parent / "README.md",
        SCRIPTS.parent.parent.parent / "ci" / "fast_checks.py",
        SCRIPTS.parent.parent.parent / "docs" / "新用户密钥与配置清单.md",
        SCRIPTS.parent.parent.parent / "docs" / "dev" / "2027-01-01-第七轮外部深研后端与证据门记录.md",
        SCRIPTS.parent / "SKILL.md",
        SCRIPTS.parent / "references" / "cli-reference.md",
        SCRIPTS / "external_research.py",
        SCRIPTS / "engines" / "fallback.py",
        SCRIPTS / "tests" / "test_v6165_external_research.py",
    ],
    "v6.164.0": [
        SCRIPTS.parent.parent.parent / "README.md",
        SCRIPTS.parent.parent.parent / "index.html",
        SCRIPTS.parent.parent.parent / "ci" / "fast_checks.py",
        SCRIPTS.parent.parent.parent / "docs" / "新用户密钥与配置清单.md",
        SCRIPTS.parent.parent.parent / "docs" / "非官方自评与多视角评审报告.md",
        SCRIPTS.parent / "SKILL.md",
        SCRIPTS.parent / "requirements.txt",
        SCRIPTS.parent / "references" / "mcp-config.md",
        SCRIPTS.parent / "references" / "cli-reference.md",
        SCRIPTS / "env_check.py",
        SCRIPTS / "setup-mcp.sh",
        SCRIPTS / "setup-engines.ps1",
        SCRIPTS / "scan_corpus_secrets.py",
        SCRIPTS / "engines" / "skill_engines.py",
        SCRIPTS / "install.py",
        SCRIPTS / "tests" / "test_v6164_portability_and_install.py",
    ],
    "v6.163.0": [
        SCRIPTS.parent.parent.parent / "ruff.toml",
        SCRIPTS.parent.parent.parent / "ci" / "fast_checks.py",
        SCRIPTS.parent.parent.parent / "tests" / "test_plugin_shell.py",
        SCRIPTS / "provenance.py",
        SCRIPTS / "ledger.py",
        SCRIPTS / "score.py",
        SCRIPTS / "search.py",
        SCRIPTS / "canary.py",
        SCRIPTS / "gen_cli_reference.py",
        SCRIPTS / "package_release.py",
        SCRIPTS / "relocate_anchors.py",
        SCRIPTS / "research.py",
        SCRIPTS / "skeleton.py",
        SCRIPTS / "validate_report.py",
        SCRIPTS / "tests" / "test_v6163_body_e2e_fixes.py",
        SCRIPTS / "tests" / "verify_boundary_pins.py",
    ],
    "v6.162.0": [
        SCRIPTS.parent.parent.parent / "ruff.toml",
        SCRIPTS.parent.parent.parent / "ci" / "fast_checks.py",
        SCRIPTS.parent.parent.parent / ".github" / "workflows" / "ci-quick.yml",
        SCRIPTS / "similarity.py",
        SCRIPTS / "discovery.py",
        SCRIPTS / "validate_report.py",
        SCRIPTS / "research.py",
        SCRIPTS / "score.py",
        SCRIPTS / "tests" / "test_v6162_iteration_fixes.py",
        SCRIPTS / "tests" / "verify_boundary_pins.py",
    ],
    "v6.161.0": [
        SCRIPTS.parent.parent.parent / "run_all_tests.py",
        SCRIPTS.parent.parent.parent / "ci" / "fast_checks.py",
        SCRIPTS / "validate_report.py",
        SCRIPTS / "evidence_grade.py",
        SCRIPTS / "ledger.py",
        SCRIPTS / "research.py",
        SCRIPTS / "plan.py",
        SCRIPTS / "probe.py",
        SCRIPTS / "engines" / "cn_sources.py",
        SCRIPTS / "engines" / "mcp_client.py",
        SCRIPTS / "engines" / "fallback.py",
        SCRIPTS / "tests" / "test_v6161_iteration_fixes.py",
    ],
    "v6.160.0": [
        SCRIPTS.parent.parent.parent / "run_all_tests.py",
        SCRIPTS / "plan.py",
        SCRIPTS / "research.py",
        SCRIPTS / "engines" / "mcp_client.py",
        SCRIPTS / "probe.py",
        SCRIPTS / "tests" / "test_v6160_plan_audit_fixes.py",
        SCRIPTS / "tests" / "test_v6195_no_emoji_in_product.py",
    ],
    "v6.159.0": [
        SCRIPTS.parent.parent.parent / "run_all_tests.py",
        SCRIPTS / "plan.py",
        SCRIPTS / "research.py",
        SCRIPTS / "validate_report.py",
        SCRIPTS / "ledger.py",
        SCRIPTS / "tests" / "test_v6159_selfeval_fixes.py",
        SCRIPTS / "tests" / "test_core.py",
        SCRIPTS / "tests" / "test_validation_stamp.py",
        SCRIPTS / "tests" / "verify_boundary_pins.py",
    ],
    "v6.158.35": [SCRIPTS / "quota_guard.py",
                  SCRIPTS / "hasdata_scrape.py",
                  SCRIPTS / "tests" / "test_v6196_hasdata_scrape_quota.py"],
    "v6.158.34": [SCRIPTS / "tests" / "test_v6195_no_emoji_in_product.py",
                  SCRIPTS / "tests" / "test_landing_page_facts.py",
                  SCRIPTS / "tests" / "test_v682_readme_facts.py"],
    "v6.158.33": [SCRIPTS / "quota_guard.py",
                  SCRIPTS / "engines" / "mcp_engines.py",
                  SCRIPTS / "engines" / "__init__.py",
                  SCRIPTS / "research.py",
                  SCRIPTS / "plan.py",
                  SCRIPTS / "router.py",
                  SCRIPTS / "probe.py",
                  SCRIPTS / "env_check.py",
                  SCRIPTS / "setup-engines.ps1",
                  SCRIPTS / "tests" / "test_v6194_bing_mcp.py"],
    "v6.158.32": [SCRIPTS / "quota_guard.py",
                  SCRIPTS / "engines" / "fallback.py",
                  SCRIPTS / "engines" / "mcp_engines.py",
                  SCRIPTS / "engines" / "yuanbao_engine.py",
                  SCRIPTS / "research.py",
                  SCRIPTS / "router.py",
                  SCRIPTS / "plan.py",
                  SCRIPTS / "tests" / "conftest.py",
                  SCRIPTS / "tests" / "test_v6193_quota_guard.py"],
    "v6.158.31": [SCRIPTS / "engines" / "yuanbao_engine.py",
                  SCRIPTS / "research.py",
                  SCRIPTS / "probe.py",
                  SCRIPTS / "env_check.py",
                  SCRIPTS / "plan.py",
                  SCRIPTS / "setup-engines.ps1",
                  SCRIPTS / "tests" / "test_v6192_yuanbao_engine.py"],
    "v6.158.1": [SCRIPTS.parent / "SKILL.md",
                SCRIPTS / "tests" / "test_v6162_skillmd_pure.py"],
    "v6.158.0": [SCRIPTS / "provenance.py", SCRIPTS / "attribution.py",
                SCRIPTS / "plan.py",
                SCRIPTS / "tests" / "test_v6161_attribution_roots.py"],
    "v6.157.2": [SCRIPTS / "ledger.py",
                SCRIPTS / "tests" / "test_v6160_publisher_etld.py"],
    "v6.157.1": [SCRIPTS / "body_fetch.py",
                SCRIPTS / "tests" / "test_v6159_nav_run_strip.py"],
    "v6.157.0": [SCRIPTS / "engines" / "fallback.py", SCRIPTS / "provenance.py",
                SCRIPTS / "tests" / "test_v6158_ugc_egress.py"],
    "v6.156.1": [SCRIPTS / "scan_corpus_secrets.py",
                 REPO / "run_all_tests.py"],
}

# 豁免：同样是实测数字，但**不需要**分析脚本 —— 必须在代码里写清理由，
# 否则「忘记登记」和「有理由地豁免」就分不开，那道门形同虚设。
EXEMPT = {
    # v6.137 的数字是**外部站点此刻的状态**（zhihu.sogou.com 无 DNS、www.sogou.com 回
    # 4.7KB 风控页、百度 site:zhihu.com 回 5 条），这类量随时间漂、要真网络，挂成脚本
    # 只会造出假精确度。可复算部分是 1587 计数（run_all_tests.py）；分派逻辑本身
    # （取不到/空壳 → 回退、回退限定 site:zhihu.com、description 不许宣称搜狗可用）
    # 由 test_v6137_zhihu_dead_endpoint.py 六条离线判据钉住。
    "v6.137.0": "可复算部分是 1587 计数（run_all_tests.py）；端点存亡属外部状态"
                "（需真网络、随时间变），分派逻辑由 test_v6137 钉住。",
    # v6.135 是语料脱敏与入库前扫描门的建立：那枚 Mapbox 令牌是第三方公开令牌
    # （pk. 前缀，载荷是用户名+应用 id），脱敏只改两行；数字由常规套件复算，
    # 扫描门行为由 test_v6135_corpus_secrets.py 钉住。
    "v6.135.0": "语料脱敏与凭据扫描门，无新实测数字；计数由常规套件重跑，"
                "扫描门由 test_v6135 钉住。",
    # v6.134 是打包脚本自身缺陷的修正：--dry-run 跳过写入却仍按路径 open zip，
    # 干净仓库上必崩。数字（1575 计数）由 run_all_tests.py 复算；dry-run 的
    # 三条性质（不崩/不落盘/真核对内容）由 test_v6134_package_dry_run.py 钉住。
    "v6.134.0": "纯打包脚本缺陷修正，无新实测数字；计数由常规套件重跑，"
                "dry-run 行为由 test_v6134 钉住。",
    # v6.133 是元数据与门禁自身的修正（版本标题两段式导致扫描静默跳过、
    # evals.json 声明失实、判据文案与重复注释），无新实测数字：计数不变由
    # run_all_tests.py 复算，扫描器行为由 tests/test_v6133_changelog_heading_scan.py 钉住。
    "v6.133.0": "纯元数据与门禁修正，无新实测数字；计数由常规套件重跑，"
                "扫描器行为由 test_v6133 钉住。",
    # v6.132 的数字：查询词长度与相关度的对照（38 字 vs 精炼 14 字的强弱相关
    # 条数）留证于 benchmarks/linux-ops/run-20261118-r7/，属一次性基准观测；
    # 全量 1561 计数由 run_all_tests.py 复算。阈值 28 的实证来自 R6/R7 两轮，
    # 不是离线可复算量 —— 挂成受管脚本只会造出假的精确度。
    "v6.132.0": "可复算部分是 1561 计数（run_all_tests.py）；38 字劣化对照"
                "留证于 run-20261118-r7/，属一次性基准观测。",
    # v6.131 的数字：1557 计数由常规套件复算；R6 的两处缺陷现象（旧
    # --source-query 静默覆盖、40+ 字查询词跑题）留证于 run-20261115-r6/
    # 的 .bad/.bad2.json —— 即"当时确实跑错了"的现场，不是可重跑的判据。
    "v6.131.0": "可复算部分是 1557 计数（run_all_tests.py）；R6 两处缺陷现象"
                "留证于 run-20261115-r6/.bad*.json。",
    # v6.130 的数字：1551 计数由常规套件复算；R5 的 12 段 MISS 属当轮基准现场，
    # 明细在 run-20261115-r5/。
    "v6.130.0": "可复算部分是 1551 计数（run_all_tests.py）；R5 的 12 段 MISS "
                "明细在 run-20261115-r5/。",
    # v6.129 的数字：1548 计数由常规套件复算；R5 首轮 32 条跑题是基准现场
    # （scratch/*.bad.json），上游搜索结果不可复现，只能留证。
    "v6.129.0": "可复算部分是 1548 计数（run_all_tests.py）；32 条跑题现场见 "
                "run-20261115-r5/scratch/。",
    # v6.128 的数字覆盖 v6.125–v6.127 四版（方案书四连一并落库）：1545 计数由
    # 常规套件复算，方案与验收标准见 docs/plans/v6.125-v6.128-优化方案书.md。
    "v6.128.0": "覆盖 v6.125–v6.127 四版；可复算部分是 1545 计数"
                "（run_all_tests.py），方案见 docs/plans/v6.125-v6.128-优化方案书.md。",
    # v6.124 的数字：可复算部分（1540 计数不变）由常规套件重跑；--cache-ttl
    # 参数由真跑验证（--cache-ttl 168 参数链路直通引擎层），无新增测试文件。
    "v6.124.0": "1527 计数不变由常规套件重跑；--cache-ttl 参数链路由真跑验证。",
    # v6.123 的数字：可复算部分（1540 计数、自动裁剪单测 6 项）由常规套件
    # test_v6123 重跑；R4 实测的"某些 facet 类无效检索"是基准账本留档的
    # 一次性事实。
    "v6.123.0": "可复算部分（1540 计数、自动裁剪单测 6 项）由常规套件重跑。",
    # v6.120 的数字：可复算部分（1534 计数不变）由常规套件重跑；本轮改动
    # （X-D18 消费端指引/X-D19 默认值/缓存 key）由既有守卫（v6111/v692/真跑）
    # 覆盖，无新增测试——SKILL.md 派单指引与引擎默认值属行为面，由 R4 基准
    # 实跑验证（来源域名互斥度）。
    "v6.120.0": "1527 计数不变由常规套件重跑；X-D18 消费端与 X-D19 默认值"
                "属行为面，由 R4 基准实跑（域名互斥度）验证。",
    # v6.119 的数字：可复算部分（1534 计数、query_facets 单测 7 项）由常规套件
    # test_v6119 重跑；"--plan-only 回执可见分类型查询"由 test_plan_only_receipt
    # 真跑断言覆盖。旧计划 backfill/算子边界均为单测断言面。
    "v6.119.0": "可复算部分（1534 计数、query_facets 单测 7 项含回执真跑）"
                "由常规套件永久重跑。",
    # v6.118 的数字：可复算部分（1527 计数不变、调用点透传由 87 个既有调用点测试族
    # 与真跑参数链路验证覆盖）由常规套件重跑；"X-D16 九天前缺陷在 v6.88 仍成立"
    # 与"X-D21 已被 claim_support.py 部分实现"是核对性一次性结论（docs/dev 清单留档）。
    "v6.118.0": "可复算部分（1527 计数、透传调用点测试族）由常规套件重跑；"
                "旧缺陷核对结论是 docs/dev 清单留档的一次性事实。",
    # v6.117 的数字：可复算部分（1527 计数不变、引文对账测试族）由常规套件重跑；
    # "R3 300 段命中/50 段降级/显示层错觉 repr 检验"是 R3 基准实跑的一次性事实
    # （基准账本与 INDEX 留档）。本轮无新增测试——内存规范化由 R3 基准对账实证。
    "v6.117.0": "可复算部分（1527 计数、引文测试族）由常规套件重跑；"
                "R3 基准对账与显示层检验是实跑一次性事实，由 benchmarks 账本留档。",
    # v6.116 的数字：可复算部分（1527 计数、去重编号单测、same_underlying_survey
    # 拒升单测、登记表单行断言）由常规套件 test_v6116 重跑；R2 的 [16]/[106]
    # 双登记实例是基准账本留档的一次性事实。
    "v6.116.0": "可复算部分（1527 计数、去重与拒升单测）由常规套件永久重跑；"
                "R2 双登记实例是基准账本留档的一次性事实。",
    # v6.115 的数字：可复算部分（1524 计数、--demote 单测、骨架要素 warning 单测、
    # 白名单/B9/A5b 断言）由常规套件重跑；"R2 session_id 空串"、"两轮时间线缺失"、
    # "c-agent-para-01 引文降级仍 verified"是 R2 基准审计的一次性事实（基准账本留档）。
    "v6.115.0": "可复算部分（1524 计数、--demote 与骨架要素测试）由常规套件永久重跑；"
                "审计发现的具体实例（session_id 空串/时间线缺失/判据缺口实证）"
                "是 R2 基准审计一次性事实，由 benchmarks 账本留档。",
    # v6.114 的数字：可复算部分（1524 计数、--demote 全流程单测、guard 白名单断言、
    # 模板 B9 断言）由常规套件 test_v6114 重跑；"41 段通道错配"与"知乎 link 端点
    # 已下线"是 R2 基准实跑的环境相关一次性事实（基准账本留档）。
    "v6.114.0": "可复算部分（1524 计数、--demote 单测、白名单与 B9 断言）由常规套件"
                "永久重跑；通道错配段数与知乎 404 是环境探测一次性事实，"
                "由 benchmarks 基准账本留档。",
    # v6.113 的数字：可复算部分——微信转链展开 5/5 与知乎 404 是环境相关的探测结果，
    # 复算入口 = `research.py --probe`/单引擎真跑（每次真跑即重算，不挂受管复算脚本，
    # 与 v6.109 的 Store 存根探测同理：不该探测别人机器网络的脚本进不了仓库）；
    # 1520 计数由常规套件重跑；"验证率 10%" 由首轮基准账本（benchmarks/）留档。
    "v6.113.0": "可复算部分（1520 计数、守卫 4 项）由常规套件永久重跑；"
                "转链展开/知乎 404 是环境探测一次性事实；10% 验证率由基准账本留档。",
    # v6.111 的数字：可复算部分全在常规套件里——「1514 计数」由 run_all_tests.py
    # 与计数钉重跑；「30 钉点串/14.3 regexp/fenced 偶数/行数 ≤850」由
    # `tests/test_v6111_skill_slim.py` 六项守卫重跑；「v6330 红 2 项/v6157 红 3 项」
    # 的复算入口就是那两个测试文件自身（它们已被修绿并留在套件里）。
    # 不可复算部分：三次迁移事故的行数（误迁 104 行/模板 55 行）是过程快照，
    # 一次性事实。登记 EXEMPT 而不是 PROVENANCE。
    "v6.111.0": "可复算部分（1514 计数、六项瘦身守卫、v6330/v6157 修复后的断言）"
                "由常规套件永久重跑；不可复算部分（迁移事故的过程行数）是一次性"
                "记档事实。所以登记 EXEMPT 而不是 PROVENANCE。",
    # v6.110 的数字：①可复算：全量 1508（内核 1458＋壳 50）由 `run_all_tests.py`
    # 与 `tests/test_landing_page_facts.py` 的计数钉每次全量重跑；dr-016 的
    # 5 项行为判据就在常规套件 `tests/test_v6108_degrade_notice.py` 里。
    # ②不可复算：「在途时点 OpenCode 记 1507」是 stash 快照时点的历史计数，
    # 无法也不需要复算。所以登记 EXEMPT 而不是 PROVENANCE。
    "v6.110.0": "可复算部分（1508 计数、dr-016 五项行为）由常规套件与计数钉"
                "永久重跑；不可复算部分（stash 时点的 1507 历史快照）是一次性"
                "对账事实。所以登记 EXEMPT 而不是 PROVENANCE。",
    # v6.109 的数字分两类。①可复算：test_v6223「2 挂→10/10 过」的复算入口就是
    # `tests/test_v6223_mcp_config_writer.py` 本身——它已在常规测试套件里，
    # 每次全量都会重跑，再挂一个受管复算脚本是重复；②不可复算：「Store 存根
    # 一跑弹 Python was not found」是 2026-10-24 在本机 Git Bash 环境的一次性
    # 探测（PATH 解析取决于机器的 WindowsApps 别名配置），仓库里不该有去
    # 探测别人机器 PATH 的脚本。
    "v6.109.0": "可复算部分（setup 端到端 10 条）由常规套件 "
                "`tests/test_v6223_mcp_config_writer.py` 永久重跑，无需另挂脚本；"
                "不可复算部分（Store 存根行为、修复前 2 挂的环境快照）是一次性"
                "机器状态探测。所以登记 EXEMPT 而不是 PROVENANCE。",
    # v6.102 的数字：①可复算的（查询词规范化的纯函数行为、评测 12/12 与 51/51），
    # ②一次性网络探测（2026-10-21 的 npm/smithery/GitLab 两组对照查询）。
    "v6.102.0": "本版数字分两类。①可复算：`_ascii_query` / `_registry_query` "
                "的行为、实际发出的查询词形状、结果里的 query_used 与 "
                "query_language 标记，都是纯函数与假端点，"
                "复算入口是 `tests/test_v6102_registry_query_norm.py`（13 项）"
                "与 `evals/run_evals.py` 的 dr-042 判据；"
                "②不可复算：2026-10-21 那三组对照查询（npm 原样传中文回 5 条"
                "不相干包 / 只留 ASCII 词回 5 条切题包；smithery 同理；"
                "GitLab 原样传中文回 HTTP 500）是一次性网络探测，"
                "上游今天的状态明天可能不同，仓库里没有也不该有定时打这些主机的脚本。"
                "所以登记 EXEMPT 而不是 PROVENANCE：挂成受管复算脚本，"
                "过程门每次都要连外网，红绿取决于别人的服务；"
                "而能被离线验证的部分（词元抽取、查询词改写、标记透出）"
                "已全部钉在测试与评测里。",
    # v6.101 的数字分两类：可复算的（36/31/25、引擎 16、评测 11/11 与 47/47、
    # 全量 1455 过）与**一次性网络探测**（2026-10-20 的端点可达性）。
    "v6.101.0": "本版数字分两类。①可复算：数据源 36 / 可搜索 31 / 探针 25、"
                "引擎模块 16、评测 11/11 与期望级 47/47、全量 1455 过，"
                "复算入口是 `sync_test_counts.py`、`evals/run_evals.py`、"
                "`tests/test_v6410_source_count_pin.py` 与 "
                "`tests/test_v6101_marketplaces.py`（19 项 fixture 判据，不发网）。"
                "②不可复算：2026-10-20 的端点可达性（skills.sh / smithery / npm / "
                "crates.io / GitLab 200，glama 401、mcp.so / maven / HF 超时、"
                "PyPI 无 JSON 搜索）是一次性网络探测，上游今天的状态明天可能不同，"
                "仓库里没有也不该有定时打这些主机的脚本。"
                "所以登记 EXEMPT 而不是 PROVENANCE：把它挂成受管复算脚本，"
                "过程门每次都要连外网，红绿取决于别人的服务；"
                "而能被离线验证的部分（解析、轮转合并、路由、出口白名单、fixture 回放）"
                "已全部钉在测试里。",
    "v6.84.0": "本版数字是测试计数（1187）与版本钉子，"
               "由 run_all_tests.py 与 git tag 复算，不是分析结论",
    "v6.85.0": "纯版本对齐，无实测数字",
      "v6.100.0": "本版数字是**评测子集的分母**（10/40 条评测、42/42 项期望、"
                  "未纳入 30/40）与几条实测量（hits 1→2、misses=1、"
                  "写 5 条后缓存目录 1750 字节 / 上限 max_size_mb=100、"
                  "evals.json 40 条结构完整 id 唯一、版本差距 94 个中版本）。"
                  "复算入口是两条命令："
                  "`evals/run_evals.py`（三个分母）与 `preflight.py --only meta`"
                  "（元数据三条判据 + 版本差距）。"
                  "仍登记 EXEMPT 而非 PROVENANCE 的理由："
                  "其中「版本差距」这一条**故意不判红** —— 声明落后不等于"
                  "声明说谎；但它不是「已核实没变」："
                  "2026-10-16 与 10-21 两次提交都往 evals 数组里加过条目，"
                  "而 version/last_updated 自 09-20 建文件起再没动过（v6.133 查实并改正）；"
                  "给它一个受管的复算脚本反而会让人以为那是个待修的缺陷，"
                  "而它其实是「声明该跟却没跟」这类需要人盯的事。",
      "v6.99.0": "本版不含需要复算的分析结论，数字都是**结构性**的"
                 "（包内 248 条目、11 个关键文件、3 项关键修复、6 条 skip 三方一致、"
                 "10 项新测试）。这些的复算入口就是新工具本身："
                 "`python skills/deep-research-ultra/scripts/package_release.py "
                 "--version v7.7.0` 一次跑完会把结构、包内实跑、skip 对账、"
                 "SHA256 全打出来。之所以仍登记 EXEMPT 而不是 PROVENANCE："
                 "它不是「某个分析结论」，而是一条会自己跑全量的发布流程 ——"
                 "把它挂进 PROVENANCE 只会让每次过程门都多花十分钟，"
                 "而它的产出（一枚带 SHA256 的包）本身就是可复算的凭据。",
      "v6.98.0": "本版数字是**评测子集的分母**（9/40 条评测、39/39 项期望、"
                 "未纳入 31/40）与几条实测量（max_sub_questions 3/5/8/12、"
                 "EFFORT_BREADTH quick=2/exhaustive=12、"
                 "resolve_preset_key(quick,extreme)=quick、"
                 "_score_relevance('FastAPI性能')=100、"
                 "SKILL.md 里 待确认/确认门/计划确认 = 5/3/3 处）。"
                 "它们**可复算**：分母三条命令就够 —— "
                 "`evals/run_evals.py` 打出三个分母、"
                 "`python -c \"from plan import PlanGenerator; "
                 "print({k: v['max_sub_questions'] for k, v in "
                 "PlanGenerator.DEPTH_PRESETS.items()})\"`、"
                 "`grep -c 待确认 SKILL.md`。"
                 "之所以仍登记 EXEMPT 而不是 PROVENANCE：复算入口分散在三个不同"
                 "脚本/命令里，为它单独写一个 --check 脚本不值得，"
                 "而登记理由里把命令写全，比让它假装有单一复算脚本更诚实。",
      "v6.97.0": "本版数字来自**一次真实安装**（把 v7.5.0.candidate 装进宿主 skill 目录）"
                 "与对这次修复的证伪，都由临时脚本产生、没有入库，所以没有"
                 "「跑一下就能复算」的脚本可登记。三点交代清楚："
                 "①可复算的部分是**测试判定**——9 条新测试"
                 "（tests/test_v697_noncheckout_preflight.py）钉住两个缺陷的行为，"
                 "证伪方式是把这三行退回成"
                 "`text = changelog.read_text(...) if changelog.exists() else \"\"` "
                 "并删掉 if in_checkout 块，然后跑该文件：安装位相关的 4 条断言会变红。"
                 "②不可复算的数字是那条**未解释的现象**——analysis 的 --check "
                 "曾有一次非零退出且 stdout 为空，事后 12 次复跑全部 exit=0，"
                 "成因至今未定；如实记下而不编故事，正因为它没有复算路径。"
                 "③本版版本号**故意不动** SKILL.md（仍 6.88.0，仍是 README/index.html 的"
                 "单源）：CHANGELOG 走细、内核版本在打包时抬，与 v6.94~v6.96 一致。",
    "v6.91.0": "本版数字是边界实跑结果（61.2% = 41/67）与等价变异实证"
               "（L493 扫 401 个输入、L219 扫 27 个）"
               "以及编码门覆盖的 233 个文件数。"
               "等价变异那两条**没有任何测试能钉**（它们改了行为不变），"
               "要复算就得重跑变异探针；边界钉死那 30 条则已由 "
               "tests/verify_boundary_pins.py 逐条装变异验证过（30/30 变红）",
    "v6.89.0": "本版数字是**行为实测**（_score_accuracy 三档 30/50/100、"
               "时效阶梯 100/90/75/60/45/25、空查询相关性 60，"
               "以及那个事故本身：37/37 全 SURVIVED）。"
               "它们全部由 `test_v688_boundary_pins.py` 逐条钉住，"
               "并由 `tests/verify_boundary_pins.py` 验证过"
               "（装上变异要求它们变红）—— 已是可复算的，"
               "不必为它们再写一支分析脚本",
    "v6.87.0": "检测率 75% 需 `probe_mutation.py --report` 实跑约 20 分钟，"
               "放进过程门就没人会跑 —— 慢到没人跑的门等于没有。"
               "改用秒级的 `--check` 保证变异锚点仍与当前代码吻合，"
               "即记录在案的检测率仍适用；两者一起钉在 "
               "test_v687_mutation_probe.py",
    # v6.94 的过程门不是绿的 —— 是它**自己**先红的：我写了 90.6% 这个
    # 实测数字却没登记，于是报「未登记: ['v6.94.0']」。拦得住。
    # 处置与 v6.87/v6.91 同类：约 40 分钟的探针不进过程门。
    # 凭什么仍然算「可复算」：
    #   · 数字本体 —— `probe_mutation.py --systematic --cap 8`，命令与
    #     样本量（32 个变异、种子 20261013）都写在 CHANGELOG v6.94，
    #     结果落在 `.research/mutation_systematic.json`。
    #   · 那 5 条真缺口的钉死 —— `tests/verify_boundary_pins.py`
    #     逐条装变异验证过（CLAIMED 61/61 变红、EQUIVALENT 10 个确认不该红），
    #     行号漂移由 `test_v692_pin_anchors.py` 兜。
    #   · 2 条等价变异的实证 —— `verify_quotes.py:109` 扫 63 个用例零差异、
    #     `research.py:729` 靠 `bool(Path)` 恒真短路，都在测试里留了夹具。
    #   · 复核修正的方向 —— `test_v694_direction.py` 7 项，含一条端到端证伪。
    "v6.94.0": "本版数字是机械变异抽样认证检测率 90.6%（29/32，含 1 个靠挂死；"
               "只算断言 87.5%），需 `probe_mutation.py --systematic --cap 8` "
               "实跑约 40 分钟，放进过程门就没人会跑 —— 慢到没人跑的门等于没有。"
               "数字本体、样本量（32 个变异、种子 20261013）与落盘路径都写在 "
               "CHANGELOG v6.94；那 5 条真缺口已由 tests/verify_boundary_pins.py "
               "逐条装变异验证（61/61 变红 + 10 个等价变异确认不该红），"
               "2 条等价变异的实证（63 用例零差异 / bool(Path) 短路）留在测试夹具里，"
               "复核修正的方向由 test_v694_direction.py 兜",
}

# 检查从哪个版本开始生效。写成常量而不是"当前版本"，
# 是为了让规则可预测 —— 否则每升一版就等于又豁免了一版。
BASELINE = (6, 84, 0)

# 注意：这个正则**不能**要求开头有 "##" —— `re.split(r"^##\s+")` 切出来的段
# 开头已经是版本号了。第一版这里写着 "##\s+v(...)"，于是扫描永远返回空；
# 而「空」恰好等于「没有未登记项」，两次空抵消，**检查看起来一直是绿的**。
# 这类静默失效比报错更坏：报错会被看见。
_VER = re.compile(r"v(\d+)\.(\d+)\.(\d+)")


def _vtuple(ver):
    m = re.match(r"v(\d+)\.(\d+)\.(\d+)", ver or "")
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else (0, 0, 0)


def _sections_with_measured(text):
    """找出所有「标了实测且带小数」的版本段。

    为什么要扫出来而不是只查 PROVENANCE 里那几项：v6.86 的第一版
    就是这么漏的 —— CHANGELOG 里写了新的实测数字，而 `PROVENANCE` 是
    硬编码的，**没人提醒要登记**，检查照样全绿。只查登记项 = 查自己。
    """
    found = []
    parts = re.split(r"^##\s+", text, flags=re.M)[1:]
    for sec in parts:
        m = _VER.match(sec)
        if not m:
            continue
        ver = f"v{m.group(1)}.{m.group(2)}.{m.group(3)}"
        body = sec[len(m.group(0)):]
        if "实测" in body and re.search(r"\d+\.\d", body):
            found.append(ver)
    return found


def _sections_skipped_by_scanner(text):
    """找出「标题不是三段式 vX.Y.Z，会被上面那个扫描静默跳过」的版本段。

    ## 为什么要有它（v6.133 的起因）

    `_VER` 要求三段式 `v6.132.0`。v6.125–v6.132 八版把标题写成了两段式
    （`## v6.132（2026-11-18）`、`## v6.125–v6.128（…）`），于是
    `_sections_with_measured` 一条也没扫到 —— 而「扫不到」和「没写实测」
    在返回值里长得一模一样，正向检查照样全绿。

    这正是 `_VER` 上面那段注释警告过的同一类失效：**静默跳过比报错更坏**。
    所以这里把「跳过了什么」显式列出来，交给 check_provenance 打红，
    而不是等人某天注意到 CHANGELOG 里有八段从来没人核对过。
    """
    skipped = []
    for sec in re.split(r"^##\s+", text, flags=re.M)[1:]:
        if _VER.match(sec):          # 三段式：扫描看得见，不归这里管
            continue
        head = sec.split("\n", 1)[0].strip()
        m = re.match(r"v[\d.]+", head)
        if not m:
            continue
        ver = m.group(0)
        # 与正向检查同一门槛：v6.84.0 之前的历史标题不追（那时还没有这道门）。
        # 注意不能直接用 _vtuple —— 它同样要求三段式，两段式会被算成 (0,0,0)
        # 从而"低于门槛"被放过，等于用同一个 bug 再放过一次。
        nums = [int(x) for x in re.findall(r"\d+", ver)[:3]]
        while len(nums) < 3:
            nums.append(0)
        if tuple(nums) >= BASELINE:
            skipped.append(ver)
    return skipped


def check_provenance() -> bool:
    print()
    print("provenance —— 标「实测」的结论能被别人重跑")
    print("  （v6.84 的起因：v6.83 的 precision/recall/AUC 写进了 CHANGELOG，"
          "但产出脚本在 gitignore 里 —— 数字只有一半可复算。"
          "对应 2606.19544 的「高可复现性配低效度」）")
    print()
    ok = True
    changelog = REPO / "CHANGELOG.md"
    in_checkout = (REPO / ".git").exists()

    # v6.97 的起因：真把这插件装到宿主 skill 目录才发现的 ——
    # install.py 只拷 skills/deep-research-ultra/，CHANGELOG.md 留在仓库根，
    # 于是 PROVENANCE 登记的 5 个版本段一个都找不到，这道门在安装位**每次都红**。
    # 而 SKILL.md 明写「交付前跑一次 preflight.py」——
    # 一个永远红的门等于没有门，还会教 agent 学会忽略红色。
    #
    # 所以「CHANGELOG 不在」必须分两种，不能一律当缺文件：
    #   仓库检出里它不见了 → 文件被删了，红（该红）
    #   非仓库检出（无 .git）→ 安装包的正常形态，不适用（不是通过）
    # 判据是 .git 在不在，而不是「文件在不在」——
    # 否则把仓库里的 CHANGELOG 删掉也能骗过这道门。
    if changelog.exists():
        text = changelog.read_text(encoding="utf-8")   # 有 CHANGELOG 才读
    else:
        text = None                                  # None = 无从核对（不是「空」）
        if in_checkout:
            ok &= _out(False, "仓库检出里有 CHANGELOG.md",
                       "文件不见了 —— provenance 无从核对")
        else:
            print("  [ -- ] CHANGELOG 不适用：这里不是仓库检出（无 .git），"
                  "CHANGELOG 不随安装包分发")
            print("         「实测数字可复算」只对仓库成立；本项**跳过**，"
                  "跳过不是通过（下面的 analysis 对账照跑）")

    if text is not None:
        # --- 正向：扫描 CHANGELOG，看有没有「该登记却没登记」的版本段 ---
        unregistered = [ver for ver in _sections_with_measured(text)
                        if ver not in PROVENANCE and ver not in EXEMPT
                        and _vtuple(ver) >= BASELINE]
        ok &= _out(not unregistered, "v6.84.0 之后标「实测」的版本段都已登记",
                   f"未登记: {unregistered} —— 要么把复算脚本加进 PROVENANCE，"
                   f"要么在 EXEMPT 里写明为什么不需要（别默默跳过）"
                   if unregistered else
                   f"已登记 {len(PROVENANCE)} 项 + 豁免 {len(EXEMPT)} 项")

        # --- 扫描盲区：标题不是三段式 → 上面那道正向检查根本看不见它 ---
        # v6.133 的起因：八版标题写成 v6.132 / v6.125–v6.128，「未登记」为空的
        # 原因不是登记齐了，而是压根没被扫到。跳过必须被看见。
        skipped = _sections_skipped_by_scanner(text)
        ok &= _out(not skipped,
                   "CHANGELOG 的版本标题都是三段式 vX.Y.Z（扫描才看得见）",
                   f"这些段标题不是三段式、被扫描跳过、等于没核对: {skipped} —— "
                   f"改成 ## vX.Y.Z 再重新登记" if skipped else
                   "无被跳过的版本段")

        for ver, scripts in PROVENANCE.items():
            has_section = f"## {ver}" in text
            if not has_section:
                ok &= _out(False, f"{ver} 在 CHANGELOG 里有条目", "找不到该版本段")
                continue
            missing = [p.relative_to(REPO).as_posix() for p in scripts
                       if not p.exists()]
            ok &= _out(not missing, f"{ver} 的复算脚本已入库",
                       f"缺: {missing}" if missing else
                       "、".join(p.relative_to(REPO).as_posix() for p in scripts))

    # --- 反向：analysis/ 里的脚本必须真的跑得起来且与 CHANGELOG 对账通过 ---
    for p in sorted((SCRIPTS / "analysis").glob("*.py")):
        if "--check" not in p.read_text(encoding="utf-8"):
            ok &= _out(False, f"{p.name} 支持 --check",
                       "进了版本控制的分析脚本必须能自证与 CHANGELOG 一致")
            continue
        r = subprocess.run([sys.executable, str(p), "--check"],
                           capture_output=True, text=True,
                           encoding="utf-8", errors="replace",
                           cwd=str(SCRIPTS), timeout=300)
        ok &= _out(r.returncode == 0, f"{p.name} --check 通过",
                   _last_line(r.stdout, f"退出码 {r.returncode}，无输出；"
                                        f"stderr: {_last_line(r.stderr, '空')}")
                   if r.returncode else "")
    return ok


# ---------------------------------------------------------------------------

def check_evals() -> bool:
    """一阶：跑 `evals.json` 的机械判定子集。

    ## 为什么这道检查与另外三道不同

    smoke / single_source / provenance 都在问「**过程**对不对」，
    而这道在问「**产出的东西**对不对」。

    在它出现之前，本项目所有量化都在二阶：变异检出率 90.6%、
    边界覆盖 72/72、测试 1372 项。它们回答的是「这套测试能不能抓出代码里的 bug」，
    **没有一条回答「插件的产出对不对」**。而 1372 项测试全绿完全可以配一个
    产出平庸结果的插件 —— 绿灯只说明灯是亮的。

    v6.95 第一次跑就红：`dr-024` 期望「按条目数淘汰时 evicted_lru 计数 +1」，
    实得 `evicted_lru=0` —— `cache._evict_if_needed` 把归属写在**清标记之后**，
    于是这个计数器恒为 0。而 1372 项测试里没有一条断言它。

    ## 为什么它敢进过程门

    因为它**只跑得动机械可判定的那几条**，而且**打印三个分母**：
    机械判定 x/y、未纳入 z/40、期望级 a/b。
    没纳入的不计为通过 —— 那 38 条要人判，硬打分只会造出假的精确度。
    慢门没人跑，所以这道只收秒级的；40 分钟的变异探针不进这里。
    """
    runner = SCRIPTS / "evals" / "run_evals.py"
    print()
    print("一阶 —— evals.json 机械判定子集")
    print("-" * 72)
    if not runner.exists():
        print(f"  [FAIL] 评测器不存在: {runner}")
        return False
    import subprocess
    r = subprocess.run([sys.executable, "-X", "utf8", str(runner)],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", cwd=str(REPO), timeout=600)
    lines = [ln.strip() for ln in (r.stdout or "").splitlines()
             if ln.strip().startswith("[FAIL]")]
    # **两个分母都要打**。只打「机械判定 2/2」的话，读的人会以为 40 条都过了 ——
    # 实际有 38 条要人判。「未纳入」那一行就是防这个的。
    for ln in (r.stdout or "").splitlines():
        s = ln.strip()
        if "条评测" in s or s.startswith("未纳入 "):
            print("  " + s)
    for ln in lines:
        print("  " + ln)
    if r.returncode != 0:
        print("  " + _last_line(r.stdout,
                                f"退出码 {r.returncode}，无输出；"
                                f"stderr: {_last_line(r.stderr, '空')}"))
        print("  [NOTE] 这是一阶检查：测出来的不是「测试够不够强」，是「产出对不对」")
    return _out(r.returncode == 0,
                "evals 机械判定子集通过" if not lines else "", "")


# ---------------------------------------------------------------------------


def check_metadata() -> bool:
    """声明的元数据不许在骗人 —— 「它说了什么」与「它是什么」要对得上。

    起因是打包时撞见的一个**至今没有任何门核对**的缺口：
    `SKILL.md` 的 `version:` 是 README / index.html 的单源（`test_v6.py` 在管），
    CHANGELOG 有自己的版本序列，而**这两者之间没有任何检查**。
    打出包的那天我才看见：CHANGELOG 已到 v6.96，SKILL.md 仍写 6.88.0。
    单看每一边都自洽，合起来没有任何东西保证它们对得上。

    三条判据，分工明确：

    1. **SKILL.md 的版本必须在 CHANGELOG 里有对应版本段** —— 判红。
       包里印着的那个版本号，在变更日志里查不到，说不过去。
    2. **evals.json 每条评测结构完整、id 唯一** —— 判红。
       这是规格自身的完整性；`run_evals.py` 按 id 取条目，重复或缺字段会静默出错。
    3. **evals.json 声明版本与 CHANGELOG 的差距** —— **只打印，不判红**。
       这一条**故意不设门**：规格自 2026-09-18 起内容确实没变过，
       声明落后不等于声明说谎。给它设门会逼着人去改一个准确的数字 ——
       **保守到逼人造假的门比没门更坏**。差距该由人判断，判断依据一并打出来。
    """
    print()
    print("metadata —— 声明的元数据不许在骗人")
    print("  （起因：打包时发现 CHANGELOG 已到 v6.96 而 SKILL.md 仍写 6.88.0，")
    print("   而这两者之间没有任何门核对。单看每一边都自洽，合起来没人保证对得上）")
    print()
    ok = True

    # --- 1) SKILL.md 的版本要有 CHANGELOG 版本段 ---
    sk = SKILL / "SKILL.md"
    sk_ver = ""
    if sk.exists():
        for line in sk.read_text(encoding="utf-8").splitlines()[:14]:
            s = line.strip()
            if s.startswith("version:"):
                sk_ver = s.split(":", 1)[1].strip()
                break
    changelog = REPO / "CHANGELOG.md"
    in_checkout = (REPO / ".git").exists()
    bare = sk_ver.lstrip("v")

    # [WARN][WARN] **这一段我第一版写错了，写法与 v6.97 修掉的 provenance 缺陷一模一样。**
    #   「CHANGELOG 不存在」我只当了一种情况（文件被删了）→ 判红。
    #   实际有两种，而**用户安装的位置正落在第二种**：
    #     仓库检出里 CHANGELOG 不见了 → 文件被删了 → 红
    #     非仓库检出（无 .git）→ 安装包的正常形态 → **不适用**（不是通过）
    #   装到宿主 skill 目录后，`REPO = SKILL.parents[1]` 指向共享的 skills 池
    #   （实测 `~/.trae-cn`），那里既没有 CHANGELOG 也没有 `.git` ——
    #   于是这道门**每次交付都红**，一个永远红的门等于没有门。
    #
    #   为什么没被更早抓到：**我只在包布局里验证**。包布局下 `REPO` 恰好等于
    #   包根，CHANGELOG 就在那儿，所以包内全绿。
    #   「包内绿」不等于「装上去能用」—— 这两处的 REPO 指向完全不同的东西。
    #   所以 `package_release.py` 现在除了验包内，还多验一次**安装布局**。
    if changelog.exists():
        cl_text = changelog.read_text(encoding="utf-8")
        has_section = bool(bare) and ("## v%s" % bare) in cl_text
        ok &= _out(has_section,
                   "SKILL.md 的 version=%s 在 CHANGELOG 里有版本段"
                   % (sk_ver or "?"),
                   "找不到 `## v%s` —— 包里印的版本号在变更日志里查不到" % bare
                   if bare and not has_section else
                   ("没读到 SKILL.md 的 version" if not bare else "## v%s [OK]" % bare))
    elif in_checkout:
        ok &= _out(False, "仓库检出里有 CHANGELOG.md",
                   "文件不见了 —— 元数据核对无从进行")
    else:
        print("  [ -- ] CHANGELOG 核对不适用：这里不是仓库检出（无 .git），"
              "CHANGELOG 不随安装包分发")
        print("         SKILL.md 声明 version=%s；「这个版本号在变更日志里查得到吗」"
              "只对仓库成立。**跳过不是通过**（下面的 evals.json 结构核对照跑）"
              % (sk_ver or "?"))

    # --- 2) evals.json 的结构完整性 ---
    spec_path = SKILL / "evals" / "evals.json"
    bad_ids, bad_shape = [], []
    declared = declared_at = ""
    if spec_path.exists():
        try:
            spec = json.loads(spec_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            spec = {}
            bad_shape.append("不是合法 JSON：%s" % exc)
        declared = str(spec.get("version", ""))
        declared_at = str(spec.get("last_updated", ""))
        seen = {}
        for e in spec.get("evals") or []:
            eid = e.get("id")
            if not eid:
                bad_ids.append("<没有 id>")
                continue
            seen[eid] = seen.get(eid, 0) + 1
            miss = [k for k in ("name", "expected_behavior") if not e.get(k)]
            if miss:
                bad_shape.append("%s 缺 %s" % (eid, miss))
        dup = sorted(k for k, v in seen.items() if v > 1)
        if dup:
            bad_ids.append("id 重复：%s" % dup)
    else:
        bad_shape.append("找不到 evals/evals.json")
    ok &= _out(not bad_ids and not bad_shape,
               "evals.json 每条评测结构完整且 id 唯一",
               ("%d 条；%s" % (len(spec.get("evals") or []),
                               "、".join(bad_shape + bad_ids) or "全部完整 [OK]")))

    # --- 3) 版本差距：只打印，不判红 ---
    heads = re.findall(r"^## (v[\d.]+)", cl_text, re.M) if changelog.exists() else []
    latest = heads[0] if heads else ""
    if declared and latest:
        def mid(v):
            nums = re.findall(r"\d+", str(v))
            return int(nums[1]) if len(nums) > 1 else -1
        gap = mid(latest) - mid(declared)
        if gap <= 0:
            # v6.143：声明追平后不该再挂着"差 N 个中版本"的提示——那段话是给
            # 落后情形写的，对齐了还打一遍等于把"已处理"的旧事当新警告。
            print("  [OK  ] evals.json 声明 version=%s（last_updated=%s）与 "
                  "CHANGELOG 最新 %s 已对齐" % (declared, declared_at, latest))
            return ok
        print("  [ -- ] evals.json 声明 version=%s（last_updated=%s），"
              "CHANGELOG 最新 %s" % (declared, declared_at, latest))
        print("         差 %s 个中版本。**不判红**：声明落后不等于声明说谎，"
              "但「这份规格到底变没变」是可查的，不该一直挂着当谜。" % gap)
        print("         判断该由人做：要么内容真的没变（那就留着），"
              "要么忘了更新（那就改声明）。这道门不替人决定。")
        print("         查法：git log --oneline -- skills/deep-research-ultra/evals/evals.json")
    return ok


def main(argv=None):
    ap = argparse.ArgumentParser(description="过程门：Lead 的工作要不要机械检查")
    ap.add_argument("--only", choices=["smoke", "single", "prov", "evals", "meta"])
    a = ap.parse_args(argv)

    print("=" * 72)
    print("过程门 preflight —— 检查过程，不只检查产出")
    print("=" * 72)
    print()
    print("为什么不加「自我审查」环节：LLM 没有外部信号时无法可靠自我纠正，")
    print("加自我验证会让性能变差（ICLR 2024 / 2402.08115）；同模型验证者与")
    print("生成者有相同的盲区（homogenization trap, 2507.06920）。")
    print("所以这里只做能机械判定的检查。详见 docs/dev/v6.84-过程门与文献依据.md")
    print()

    checks = {"smoke": check_smoke,
              "single": check_single_source,
              "prov": check_provenance,
              "evals": check_evals,
              "meta": check_metadata}
    order = [a.only] if a.only else ["smoke", "single", "prov", "evals", "meta"]
    ok = True
    for name in order:
        ok &= checks[name]()

    print()
    print("=" * 72)
    print(f"过程门：{'通过' if ok else '未通过'}"
          + ("　（这只覆盖有机械判据的错误；「没想到要去查」那类挡不住）"
             if ok else ""))
    print("=" * 72)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
