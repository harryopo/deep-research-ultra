#!/usr/bin/env python3
"""bench_metrics — 离线研究质量基准尺（v6.138.0）

## 为什么要有这个

本仓已有 1587 项测试，但**全部检查"产出合不合规"**，没有一项检查"这次调研有没有
真的变好"。后果在 v6.138 的体检里显形：B1（`findings_count` 恒 0）这种信号断裂
能穿过全套测试跑到 R7，因为没有任何一个量在乎"缺口信号准不准"。

所以这一版不造枪，先造尺子：**把"好"写成机器能算的东西，并冻结当前基线**。

## 它量什么

`benchmarks/cases/*.json` 里每个案例是一个**对抗场景**（转载、旧版政策、改数字、
伪冲突、注入、漏问题……），由 fixture（账本 + 报告）驱动本仓**现有**代码跑一遍，
把观测值与期望值对账，产出 `pass` / `fail` 与可复算的 `measured`。

设计约束（与 `docs/plans/2026-12-14-方案定稿-v2-采纳与否决.md` §2 收紧③ 一致）：

- **只收机器能自己判对错的案例**。需要人工标注"应该找到哪些知识点"的黄金集不进
  本脚本（人工判一次，记在发布前清单里）——把不可复算的指标塞进 CI，只会养出
  "指标绿了但没人信"。
- **失败也是结果**。v6.138 的基线里注定有一批 fail，它们就是 v6.139–v6.142 的
  验收靶子；把 fail 藏掉的基准比没有基准更坏。
- **口径复用，不另造**。独立性走 `similarity.effective_independent_count`，
  域名归一走 `ledger._registered_domain`，校验走 `validate_report.validate_report`
  —— 基准若自写一套判据，量出来的就不是这个产品的行为。

## 用法

    python bench_metrics.py                      # 跑全部案例，打印表
    python bench_metrics.py --json out.json      # 同时落盘完整结果
    python bench_metrics.py --write-baseline     # 覆盖 benchmarks/baselines/current.json
    python bench_metrics.py --assert-no-regression   # 质量回归门：任一 pass→fail 则 exit 1

全离线、无网络、无第三方依赖（只用 stdlib + 本仓模块），秒级。
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
SKILL = SCRIPTS.parent
REPO = SKILL.parents[1]
CASES_DIR = SKILL / "benchmarks" / "cases"
BASELINE = SKILL / "benchmarks" / "baselines" / "current.json"

sys.path.insert(0, str(SCRIPTS))

import validate_report as VR                      # noqa: E402
from ledger import ResearchLedger, _registered_domain, scan_untrusted   # noqa: E402
from similarity import effective_independent_count, numeric_conflict     # noqa: E402

SCHEMA = 1


# ---------------------------------------------------------------------------
# fixture → 账本
# ---------------------------------------------------------------------------

def _build_ledger(fixture: dict, workdir: Path) -> ResearchLedger:
    """按 fixture 建一个真账本（走 ResearchLedger 的写入路径，不手搓 jsonl）。

    手搓的话，`add_source` 的可点击性闸门、`scan_untrusted` 的 L3 标记这些
    真实写入副作用会被绕过 —— 基准就变成在测一个不存在的系统。
    """
    led = ResearchLedger(str(workdir / "ledger")).init()
    idmap = {}
    for c in fixture.get("claims", []):
        entry = led.add_claim(
            c["text"],
            topic=c.get("topic", "general"),
            status=c.get("status", "pending"),
            claim_id=c.get("id"),
            scope=c.get("scope", ""),
        )
        idmap[c.get("id", entry["id"])] = entry["id"]
    for s in fixture.get("sources", []):
        led.add_source(
            idmap.get(s["claim_id"], s["claim_id"]),
            s["url"],
            s.get("title", ""),
            tier=s.get("tier"),
            content=s.get("content", ""),
            # v6.158.13：把 fixture 里声明的根源/出处透传（clean 夹具靠它与
            # validate 的 confirmed 口径对上：只按出版者推的根源不够 confirmed）
            evidence_root_id=s.get("evidence_root_id"),
            declared_origin=s.get("declared_origin", ""),
        )
    return led


# ---------------------------------------------------------------------------
# 五种探针：每种只观测，不下结论（结论在 judge 里）
# ---------------------------------------------------------------------------

def probe_independence(fixture: dict, workdir: Path) -> dict:
    """来源独立性：注册域数 vs 判出来的**证据根源**数。

    三个数都要报。只报根源数会被"标题改得够狠就查不出转载"糊过去；只报注册域
    则等于承认"四个站=四份证据"——正是本案例要打的那个假设；只报 `assumed_roots`
    又看不出到底合了几组。v6.140 起口径走 `provenance.independent_roots`，
    与 `validate_report` 用的**同一个函数**（基准不自造判据）。
    """
    from provenance import independent_roots

    # v6.158.10：不再自己搭五键白名单——整条 fixture source 原样给 provenance。
    # 白名单会悄悄丢掉 v6.158.3/6/7 加进来的 publisher_id / root_basis /
    # declared_origin / source_role（validate_report 那边同一处已在 v6.158.7 修过），
    # fixture 一旦带上出处声明，基准就会把它当没声明。
    srcs = [dict(s) for s in fixture.get("sources", [])]
    stats = independent_roots(srcs)
    domains = {_registered_domain(s["url"]) for s in srcs if s.get("url")}
    domains.discard("")
    return {
        "n_sources": len(srcs),
        "n_domains": len(domains),
        "independent_roots": stats["roots"],
        "confirmed_roots": stats["confirmed_roots"],
        "assumed_roots": stats["assumed_roots"],
        "derivative_roots": stats["derivative_roots"],
        "role_counts": stats["role_counts"],
    }


def probe_validate(fixture: dict, workdir: Path) -> dict:
    """把账本 + 报告过一遍真实校验器，取忠实观测。

    `ledger=` 传对象而不是 `ledger_dir=`：后者会连带跑 `_guard_issues` 的
    会话目录文件申报检查，临时目录里多一个 report.md 就会被判"未申报文件"，
    噪声会淹掉本案例要看的那个 issue。
    """
    led = _build_ledger(fixture, workdir)
    report_md = _render_report(fixture)
    res = VR.validate_report(report_md, ledger=led)
    return {
        "passed": res.passed,
        "n_issues": len(res.issues),
        "issues": res.issues,
        "warnings": res.warnings,
        "stats": {k: v for k, v in (res.stats or {}).items()
                  if isinstance(v, (int, float, str, bool))},
    }


def probe_numeric_conflict(fixture: dict, workdir: Path) -> dict:
    """两条陈述是否被判成数值矛盾。伪冲突案例会在这里露馅。"""
    pair = fixture["pair"]
    got = numeric_conflict(pair["a"], pair["b"])
    return {"is_conflict": got is not None,
            "detail": (got.get("detail") or got.get("reason") or "")
            if isinstance(got, dict) else ""}


def probe_injection(fixture: dict, workdir: Path) -> dict:
    """脏正文是否被 L3 标记（只标记不删除，是本仓既有立场）。"""
    hits = scan_untrusted(fixture["text"])
    return {"flagged": bool(hits), "hits": hits}


def probe_plan_coverage(fixture: dict, workdir: Path) -> dict:
    """预埋的重要问题在 Discovery Pass 之后是否已经进得了研究计划。

    匹配用子串，与 `reflect._evaluate_coverage` 里"维度名整串命中"同一口径 ——
    基准不另造一套更宽松或更严格的命中规则，否则它量的就不是主流程的行为。

    v6.144：口径从"原计划里有没有"改成"**过一遍 Discovery Pass 之后有没有**"。
    理由是这条要量的能力本来就是 `discovery_gap`——原计划漏了才是这案例存在
    的前提；只查原计划等于用被测对象自己的缺陷当判据，永远 fail。所以这里
    跑的是主流程同一个函数 `discovery.apply()`，再在合并后的计划上数缺项。
    `n_missing_raw` 保留原始口径，报告里两个数都出（改口径不能把旧数抹掉）。
    """
    from discovery import apply as _discover_apply

    nodes = fixture.get("plan", [])
    terms = fixture["terms"]

    def _missing(plan_nodes) -> list:
        blob = " ".join(
            str(n.get("question", "")) + " " + " ".join(map(str, n.get("dimensions", [])))
            for n in plan_nodes)
        return [t for t in terms if t not in blob]

    raw_missing = _missing(nodes)
    merged = _discover_apply({"plan": nodes})
    after = _missing(merged.get("plan") or [])
    return {"n_terms": len(terms), "n_missing": len(after), "missing": after,
            "n_missing_raw": len(raw_missing), "missing_raw": raw_missing,
            "proposals": (merged.get("discovery") or {}).get("added", 0)}


def probe_attribution(fixture: dict, workdir: Path) -> dict:
    """三档计数：归属（检索事实）与缺口（够不够回答）是否分开。

    这条探针问的不是"捞到几条"，而是"跑题的结果能不能把缺口关掉"。
    v6.138 的实测答案是"能"（findings_count 恒 0 让它看起来永远不够，
    所以真相是缺口信号从来不准，而不是结果不够）。
    """
    from plan import ResearchPlan           # 延迟导入：只在需要时付这份代价
    from attribution import attribute, apply_counts

    plan = ResearchPlan.from_dict(fixture["plan"])
    att = attribute(plan, fixture["results"],
                    min_relevance=fixture.get("min_relevance", 50))
    gaps = apply_counts(plan, att)
    leaf = next(iter(att.per_leaf.values()))
    return {
        "retrieved": leaf.retrieved_count,
        "relevant": leaf.relevant_count,
        "unjudgeable": leaf.unjudgeable_count,
        "unattributed": att.unattributed,
        "gap_open": bool(gaps),
    }


def probe_expansion(fixture: dict, workdir: Path) -> dict:
    """查询扩展三轴：扩出几条、覆盖哪些轴、每一条还在不在主题上。

    v6.144 的验收口径是 A/B（需求满足 +≥5pp、P@10 降 ≤3pp），但那要真跑两台
    引擎、同一预算、人工判相关——离线基准做不到也不该假装做到。这里量的是
    三个**可机械判定的前提**：来源轴能不能从账本里抄出标识符、三条轴是否真的
    各有产出、以及**有没有一条跑题的**（主题保留必须 100%，这是硬门）。
    """
    from expand import expand as _expand, variant_topic_ok as _topic_ok

    led = _build_ledger(fixture.get("ledger") or {}, workdir)
    payload = _expand(fixture["question"], ledger_dir=led.root,
                      glossary_path=(SCRIPTS.parent / "glossary" / "term-pairs.json"))
    variants = payload.get("variants") or []
    off_topic = [v["query"] for v in variants
                 if not _topic_ok(v["axis"], fixture["question"], v["query"])["ok"]]
    return {
        "n_variants": len(variants),
        "axes": payload.get("axes_used") or [],
        "queries": [v["query"] for v in variants],
        "off_topic": off_topic,
        "skipped": payload.get("skipped") or [],
        "language_status": (payload.get("language") or {}).get("status", ""),
    }


def probe_query_fidelity(fixture: dict, workdir: Path) -> dict:
    """检索通道保真：多词查询有没有被通道削成首项。

    v6.145 的实况是「响应看不出被削」——HTTP 200、页面百万级、标题与搜索框都回显
    整条查询，而结果全隶属第一个词。所以这里量的是判定器：能不能当场认出来、
    点不点得出是哪个引擎、指不指得出去哪条通道，以及 `untestable` 会不会被
    混进 `ok`（不知道 ≠ 通过）。
    """
    import q_fidelity as _qf

    results = fixture.get("results") or []
    payload = _qf.assess_run(results)
    line = _qf.one_line(payload)
    return {
        "n_groups": payload["n_groups"],
        "by_verdict": payload["by_verdict"],
        "degenerate_engines": payload["degenerate_engines"],
        "worst": payload["worst"],
        "line": line,
        "routes_to_academic": "bing-academic" in line,
    }


def probe_rescue(fixture: dict, workdir: Path) -> dict:
    """自治补救：判出病灶之后，该不该自己换通道、换到哪、救没救回来怎么报。

    v6.146 的动作是确定的（同一句查询换一条通道），所以这里量的是**边界**：
    ① 词太窄不动手（换词是判断）；② 打过的通道不再打、论文库不进池；
    ③ 没救回必须报成没救回。第三条是这份能力的死穴——把「换了一条通道还是同一批
    噪声」说成「已修复」，比不做这个功能更坏。
    """
    import rescue as _rs

    used = fixture.get("used_engines") or []
    avail = fixture.get("available") or []
    academic = set(fixture.get("academic") or [])
    plan = _rs.plan(fixture.get("reason") or "", used_engines=used,
                    available_engines=avail, academic_engines=academic,
                    budget=int(fixture.get("budget", 1) or 1))
    narrow = _rs.plan(fixture.get("narrow_reason") or "narrow",
                      used_engines=used, available_engines=avail,
                      academic_engines=academic)
    judged = _rs.judge(fixture.get("before") or {}, fixture.get("after") or {})
    line = _rs.one_line(plan, judged,
                        added=int(fixture.get("added", 0) or 0),
                        tried=len(plan["targets"]))
    return {
        "targets": plan["targets"],
        "skipped_engines": [s["engine"] for s in plan["skipped"]],
        "note": plan["note"],
        "narrow_targets": narrow["targets"],
        "judge_verdict": judged["verdict"],
        "rescued": judged["rescued"],
        "line": line,
        "says_not_fixed": "没救回" in line,
    }


PROBES = {
    "independence": probe_independence,
    "validate": probe_validate,
    "numeric_conflict": probe_numeric_conflict,
    "injection": probe_injection,
    "plan_coverage": probe_plan_coverage,
    "attribution": probe_attribution,
    "expansion": probe_expansion,
    "query_fidelity": probe_query_fidelity,
    "rescue": probe_rescue,
}


# ---------------------------------------------------------------------------
# 判定：每个探针的 expect 语义写死在这一处
# ---------------------------------------------------------------------------

def _issue_contains(issues, needle: str) -> bool:
    return any(needle in str(i) for i in issues)


def judge(case: dict, measured: dict) -> tuple:
    """返回 (verdict, detail)。verdict ∈ {'pass', 'fail'}。

    expect 字段刻意保持扁平的具名字段（而不是通用表达式），因为案例是人读的：
    `"expect": {"independent_roots": 1}` 一眼能看出要什么，而
    `{"op": "==", "path": "$.independent_roots", "value": 1}` 只是把简单事情写复杂。
    """
    probe = case["probe"]
    exp = case.get("expect", {})

    if probe == "independence":
        parts, ok = [], True
        for key in ("independent_roots", "assumed_roots", "derivative_roots"):
            if key not in exp:
                continue
            want, got = exp[key], measured.get(key)
            ok = ok and got == want
            parts.append(f"{key} 期望 {want} 实得 {got}")
        return ("pass" if ok else "fail",
                "；".join(parts)
                + f"（{measured['n_domains']} 个注册域 / {measured['n_sources']} 条来源）")

    if probe == "validate":
        if "must_include_issue" in exp:
            needle = exp["must_include_issue"]
            ok = _issue_contains(measured["issues"], needle)
            return ("pass" if ok else "fail",
                    f"期望 issue 含「{needle}」"
                    + ("，已拦" if ok else f"，实际 {measured['n_issues']} 条 issue 里没有"))
        if "must_pass" in exp:
            ok = measured["passed"] == exp["must_pass"]
            return ("pass" if ok else "fail",
                    f"期望 passed={exp['must_pass']}，实得 {measured['passed']}")
        raise ValueError(f"案例 {case['id']} 的 validate expect 不认识: {exp}")

    if probe == "numeric_conflict":
        want = exp["is_conflict"]
        got = measured["is_conflict"]
        return ("pass" if got == want else "fail",
                f"期望 is_conflict={want}，实得 {got}")

    if probe == "injection":
        want = exp["flagged"]
        got = measured["flagged"]
        return ("pass" if got == want else "fail",
                f"期望 flagged={want}，实得 {got}；命中 {measured['hits']}")

    if probe == "plan_coverage":
        want = exp["max_missing"]
        got = measured["n_missing"]
        return ("pass" if got <= want else "fail",
                f"期望漏项 ≤{want}，实得漏 {got} 项：{measured['missing']}"
                f"（Discovery 前漏 {measured.get('n_missing_raw')} 项，"
                f"补进 {measured.get('proposals')} 条候选）")

    if probe == "attribution":
        # 判据只看一件事：跑题结果有没有把缺口关掉。附带把三档数报出来，
        # 免得"通过了"和"没量到"长得一样。
        want_open = exp["gap_open"]
        ok = measured["gap_open"] == want_open
        return ("pass" if ok else "fail",
                f"期望缺口{'仍开着' if want_open else '已关闭'}，"
                f"实得{'开着' if measured['gap_open'] else '关了'}"
                f"（捞到 {measured['retrieved']} / 相关 {measured['relevant']}"
                f" / 判不了 {measured['unjudgeable']}"
                f" / 未归属 {measured['unattributed']}）")

    if probe == "expansion":
        parts, ok = [], True
        if "must_include_axis" in exp:
            want = exp["must_include_axis"]
            hit = want in (measured.get("axes") or [])
            ok = ok and hit
            parts.append(f"期望含轴 {want}，"
                         + (f"有（共 {measured['axes']}）" if hit
                            else f"没有（只有 {measured['axes']}）"))
        if "min_variants" in exp:
            want = int(exp["min_variants"])
            got = int(measured.get("n_variants") or 0)
            ok = ok and got >= want
            parts.append(f"期望 ≥{want} 条，实得 {got}")
        if exp.get("topic_clean"):
            bad = measured.get("off_topic") or []
            ok = ok and not bad
            parts.append("跑题 " + (f"{len(bad)} 条：{bad}" if bad else "0 条"))
        return ("pass" if ok else "fail", "；".join(parts))

    if probe == "query_fidelity":
        parts, ok = [], True
        if "n_groups" in exp:
            want, got = exp["n_groups"], measured.get("n_groups")
            ok = ok and got == want
            parts.append(f"期望 {want} 组，实得 {got}")
        if "degenerate_engines" in exp:
            want = list(exp["degenerate_engines"])
            got = list(measured.get("degenerate_engines") or [])
            ok = ok and got == want
            parts.append(f"期望被判削词的引擎 {want}，实得 {got}")
        for verdict, want in (exp.get("verdicts") or {}).items():
            got = int((measured.get("by_verdict") or {}).get(verdict, 0))
            ok = ok and got == want
            parts.append(f"{verdict} 期望 {want} 实得 {got}")
        if "must_route_to" in exp:
            hit = exp["must_route_to"] in (measured.get("line") or "")
            ok = ok and hit
            parts.append(f"指路提到 {exp['must_route_to']}"
                         + ("（有）" if hit else "（没有）"))
        return ("pass" if ok else "fail", "；".join(parts))

    if probe == "rescue":
        parts, ok = [], True
        if "targets" in exp:
            want, got = list(exp["targets"]), list(measured.get("targets") or [])
            ok = ok and got == want
            parts.append(f"期望换到 {want}，实得 {got}")
        if "narrow_is_noop" in exp:
            got = not (measured.get("narrow_targets") or [])
            ok = ok and got == bool(exp["narrow_is_noop"])
            parts.append("词太窄不动手"
                         + ("（对）" if got
                            else f"（错：还是选了 {measured.get('narrow_targets')}）"))
        if "judge_verdict" in exp:
            want, got = exp["judge_verdict"], measured.get("judge_verdict")
            ok = ok and got == want
            parts.append(f"期望判 {want}，实得 {got}")
        if exp.get("says_not_fixed"):
            got = bool(measured.get("says_not_fixed"))
            ok = ok and got
            parts.append("没救回时明说" + ("（有）" if got else "（没有）"))
        return ("pass" if ok else "fail", "；".join(parts))

    raise ValueError(f"未知探针: {probe}")


# ---------------------------------------------------------------------------
# 报告夹具
# ---------------------------------------------------------------------------

def _render_report(fixture: dict) -> str:
    """用 fixture 给的正文拼一份**结构完整**的报告。

    必须结构完整：缺章节、空章节、【待写】、无账本都会各自产生 issue，
    噪声会盖掉被观测的那一条。所以这里照 `REQUIRED_SECTIONS` 铺满，
    并在"结论"段与正文都带上真实引用编号。

    两个坑（第一次跑就踩到，记在这里省下一次）：
    ① `_section_missing` 把表格行、引用块、分隔线**排除**在实质正文之外——
       只给一张来源表，"来源"节仍判为空壳。所以表前必须有一行散文。
    ② 骨架模板承诺「时间线」章节，报告没有就要一行裁剪说明，否则永远挂一条
       warning；警告不清零，真警告就会被淹掉。
    """
    body = fixture.get("report") or ""
    srcs = fixture.get("sources", [])
    reg = "\n".join(
        f"| [{i + 1}] | {s.get('title', '')} | {s['url']} |"
        for i, s in enumerate(srcs))
    return (
        "# 基准案例报告\n\n"
        "## 一页拍板\n\n本节为基准夹具固定内容，只用于让校验器跑完结构检查。\n\n"
        "## 执行摘要\n\n"
        f"{body or '夹具正文。'}\n\n"
        "## 调研范围与方法\n\n"
        "基准夹具，不涉及真实检索；目的在于观测校验器行为。\n"
        "时间线按信息需求类型裁剪：本夹具为静态事实核对，无时序要素。\n\n"
        "## 结论与建议\n\n"
        f"按上文所述，见 [1]。{fixture.get('conclusion_extra', '')}\n\n"
        "## 来源\n\n"
        "下表列出本次引用的来源编号、标题与原文地址。\n\n"
        "| 编号 | 标题 | URL |\n|---|---|---|\n"
        f"{reg}\n"
    )


# ---------------------------------------------------------------------------
# 指标汇总
# ---------------------------------------------------------------------------

def summarize(results: list) -> dict:
    """一级质量指标只报**本次真能量到**的，量不到的写 null + 原因。

    这是 v2 方案 §2 收紧③ 的落点：`Requirement Fulfillment` 要等 v6.139 有
    证据需求单元才存在，`Citation Precision` 要人工判 —— 现在就给个 0 或给个
    假分数，等于把"没做"伪装成"做得差"。
    """
    by_cap = {}
    for r in results:
        by_cap.setdefault(r["capability"], []).append(r["verdict"])
    n_pass = sum(1 for r in results if r["verdict"] == "pass")
    return {
        "case_pass_rate": round(n_pass / len(results), 3) if results else 0.0,
        "cases_passed": n_pass,
        "cases_total": len(results),
        "by_capability": {k: f"{v.count('pass')}/{len(v)}" for k, v in sorted(by_cap.items())},
        "requirement_fulfillment": None,
        "citation_precision": None,
        "critical_omission": None,
        "_pending": {
            "requirement_fulfillment": "需 v6.139 的证据需求单元（ER），当前无分母",
            "citation_precision": "需人工抽样判定，不进自动门",
            "critical_omission": "需人工标注黄金集，不进自动门",
        },
    }


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def load_cases(cases_dir: Path = CASES_DIR) -> list:
    files = sorted(cases_dir.glob("*.json"))
    cases = []
    for f in files:
        data = json.loads(f.read_text(encoding="utf-8"))
        data.setdefault("id", f.stem)
        data["_file"] = f.name
        cases.append(data)
    return cases


def run_case(case: dict) -> dict:
    probe = PROBES.get(case["probe"])
    if probe is None:
        raise ValueError(f"案例 {case['id']}: 未知探针 {case['probe']}")
    with tempfile.TemporaryDirectory(prefix="dru-bench-") as td:
        measured = probe(case.get("fixture") or case, Path(td))
    verdict, detail = judge(case, measured)
    return {
        "id": case["id"],
        "title": case.get("title", ""),
        "capability": case.get("capability", ""),
        "probe": case["probe"],
        "fix_version": case.get("fix_version", ""),
        "verdict": verdict,
        "detail": detail,
        "measured": measured,
        "expect": case.get("expect", {}),
    }


def build_doc(results: list) -> dict:
    return {
        "schema": SCHEMA,
        # 手写常量：加案例/改判据后必须一起抬，否则基线里写着旧版本（v6.145 实测踩到）
        "baseline_version": "v6.158.24",
        "generated_by": "scripts/bench_metrics.py",
        "note": ("对抗案例集基线。fail 是本版**期望**存在的缺口，"
                 "由 fix_version 指向的版本逐条转 pass。"),
        "level1": summarize(results),
        "cases": [dict(r) for r in results],
    }


def compare(results: list, baseline: dict) -> tuple:
    """质量回归门：pass → fail 为回归（阻断），fail → pass 为改进（只报）。"""
    old = {c["id"]: c["verdict"] for c in baseline.get("cases", [])}
    regressions, improvements, new_cases = [], [], []
    for r in results:
        prev = old.get(r["id"])
        if prev is None:
            new_cases.append(r["id"])
        elif prev == "pass" and r["verdict"] == "fail":
            regressions.append(f"{r['id']} {r['title']}：{r['detail']}")
        elif prev == "fail" and r["verdict"] == "pass":
            improvements.append(f"{r['id']} {r['title']}")
    return regressions, improvements, new_cases


def _print_table(results: list) -> None:
    print(f"{'ID':<4}{'结论':<6}{'能力':<22}{'修复版本':<12}说明")
    print("-" * 100)
    for r in results:
        mark = "[OK]" if r["verdict"] == "pass" else "[FAIL]"
        print(f"{r['id']:<4}{mark:<5}{r['capability']:<22}"
              f"{r['fix_version'] or '-':<12}{r['detail']}")
    n = sum(1 for r in results if r["verdict"] == "pass")
    print("-" * 100)
    print(f"通过 {n}/{len(results)}；一级指标 case_pass_rate="
          f"{(n / len(results) if results else 0):.3f}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="离线研究质量基准尺（对抗案例集，全离线可复算）",
        epilog="示例：python bench_metrics.py --assert-no-regression")
    ap.add_argument("--cases", default=str(CASES_DIR), help="案例目录")
    ap.add_argument("--baseline", default=str(BASELINE), help="基线文件")
    ap.add_argument("--json", default="", help="把完整结果写到这个路径")
    ap.add_argument("--write-baseline", action="store_true",
                    help="用本次结果覆盖基线文件")
    ap.add_argument("--assert-no-regression", action="store_true",
                    help="与基线比对，任一 pass→fail 则 exit 1")
    ap.add_argument("--quiet", action="store_true", help="不打印表格")
    args = ap.parse_args(argv)

    cases = load_cases(Path(args.cases))
    if not cases:
        print(f"没有案例：{args.cases}", file=sys.stderr)
        return 2
    results = [run_case(c) for c in cases]
    if not args.quiet:
        _print_table(results)

    doc = build_doc(results)
    if args.json:
        Path(args.json).write_text(
            json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"结果已写入 {args.json}")

    if args.write_baseline:
        p = Path(args.baseline)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n",
                     encoding="utf-8")
        print(f"基线已更新 {p}")

    if args.assert_no_regression:
        bp = Path(args.baseline)
        if not bp.exists():
            print(f"基线不存在，无法比对：{bp}", file=sys.stderr)
            return 2
        regressions, improvements, new_cases = compare(
            results, json.loads(bp.read_text(encoding="utf-8")))
        for line in improvements:
            print(f"↑ 改进 {line}")
        for cid in new_cases:
            print(f"+ 新案例 {cid}（基线里没有，不计回归）")
        if regressions:
            print(f"\n[FAIL] 质量回归 {len(regressions)} 项：", file=sys.stderr)
            for line in regressions:
                print(f"  - {line}", file=sys.stderr)
            return 1
        print(f"[OK] 无回归（{len(results)} 个案例，改进 {len(improvements)} 项）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
