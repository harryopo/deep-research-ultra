#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Discovery Pass（v6.144.0）—— 把"问题树里根本没那条"变成可看见的清单。

## 它治的是哪一种病

缺口有两种，长得像但修法完全不同：

- **证据缺口**：问题问对了，这次没捞到 → `drill.py` 回填（v6.142）。
- **认知盲区**：面根本没铺到。此时 `drill` 永远救不了，因为账本里连"该查什么"
  都没有——你不可能从"没捞到"推出"没想过去捞"。

本模块是**确定性退化版**：不做语义聚类、不做向量近邻，就一张**标准盲区清单**
（供给、替代、监管、成本、失败、利益相关方、时间线、地域）逐项对照问题树，
缺哪项就明确地提一条候选子问题出来。克制之处写在下面三条里：

1. **只提候选，不偷偷扩计划**。盲区判断天然粗糙（清单不可能覆盖所有行业），
   猜错的代价是把一份没用的子问题塞进计划、再拿预算去查它。所以默认
   `discover()` 只返回清单，`apply()` 要显式调用才改计划。
2. **判"覆盖"用整串命中，不用相似度**。与 `reflect._evaluate_coverage` 同一口径：
   基准量的必须是主流程的行为，不能另造一套更宽松的命中规则。
3. **说不出来就别说**。抽不出共同主题时，候选问题的句式退回用一个占位描述并
   在 `warnings` 里点明，而不是硬编一个"储能"之类的主题词。

CLI：
    python discovery.py --plan plan.json
    python discovery.py --plan plan.json --json --apply plan.augmented.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

SCHEMA_VERSION = 1
# 主题抽取的最短长度：低于 3 字抽出来的多半是"现状""趋势"这种通用词，
# 用它在候选问题里当主语等于没主语。
TOPIC_MIN_LEN = 3
TOPIC_MAX_LEN = 8

CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")
# 主题抽取时要先剥掉的外壳：年份、括号、疑问与量化词。
_STRIP_RE = re.compile(
    r"(?:19|20)\d{2}\s*年?|[（(][^）)]{0,24}[）)]|如何|怎么样|怎样|是什么|有哪些|多少"
    r"|研究一下|研究下|看一下|看下|研究|调研|现状|趋势|对比|分析|情况")

# 标准盲区清单（industry-agnostic）。words 用来判"计划里已经有这一面了"，
# 命中任何一个词就算覆盖——宁可漏报（少提一条候选），不要误报（把已有面
# 当成盲区重复提，用户会开始怀疑这套清单）。
DIMENSIONS: Tuple[Dict[str, Any], ...] = (
    {"key": "supply_chain", "name": "供应链风险",
     "words": ("供应链", "上游", "原材料", "断供", "产能瓶颈", "供应紧张", "卡脖子"),
     "need": "上游原材料、关键部件与产能瓶颈对交付的影响",
     "why": "供给端断点是最常见的计划外变量，问题树里几乎没有它"},
    {"key": "substitute", "name": "替代技术",
     "words": ("替代", "取代", "竞争技术", "技术替换", "备选路线", "in-house"),
     "need": "可替代路线、替代者进度与切换代价",
     "why": "只盯一条技术路线，一旦被替代，整份结论的适用期会短得意外"},
    {"key": "regulation", "name": "监管处罚",
     "words": ("监管", "处罚", "合规", "执法", "许可", "准入", "牌照"),
     "need": "监管口径、准入许可与已发生的处罚案例",
     "why": "合规成本与处罚往往比技术差距更早决定能不能落地"},
    {"key": "cost", "name": "成本结构",
     "words": ("成本", "价格", "毛利", "投资额", "回本", "资本开支", "capex"),
     "need": "成本构成、价格形成机制与规模效应拐点",
     "why": "没有成本结构的结论无法回答「值不值得做」"},
    {"key": "failure", "name": "失败案例",
     "words": ("失败", "翻车", "事故", "召回", "破产", "退市", "叫停"),
     "need": "已发生的失败/事故/叫停案例及其直接原因",
     "why": "只搜成功样本会系统性高估可行性（存活者偏差）"},
    {"key": "stakeholder", "name": "利益相关方与反对意见",
     "words": ("利益相关", "反对", "工会", "居民", "舆情", "博弈", "抵制"),
     "need": "受影响的各方、他们的诉求与已知的反对理由",
     "why": "落地阻力常来自不被写进技术报告的那几方"},
    {"key": "timeline", "name": "时间线与里程碑",
     "words": ("时间线", "里程碑", "进度", "投产", "排产", "路线图", "计划表"),
     "need": "关键节点、兑现情况与延期记录",
     "why": "没有时间线的「即将」无法核实，也无法判断是否已经过期"},
    {"key": "geography", "name": "地域差异",
     "words": ("地区", "地域", "省份", "海外", "本地化", "区域", "国内与国外"),
     "need": "不同地区/国家的差异与该差异带来的适用边界",
     "why": "全国口径的结论套到单个地区，误差常常大过一个量级"},
)
DIMENSION_KEYS = tuple(d["key"] for d in DIMENSIONS)


# ---------------------------------------------------------------------------
# 从计划里读出"问了什么"
# ---------------------------------------------------------------------------

def _as_dict(plan: Any) -> Dict[str, Any]:
    if plan is None:
        return {}
    if isinstance(plan, dict):
        return plan
    if hasattr(plan, "to_dict"):
        try:
            return dict(plan.to_dict())
        except Exception:
            return {}
    return {}


def plan_nodes(plan: Any) -> List[Dict[str, Any]]:
    """统一取出节点列表：兼容 ResearchPlan 对象 / `{'issue_tree': [...]}` /
    `{'plan': [...]}` / 直接一个节点列表。字段缺失一律当空，不抛错。

    踩过的坑：`ResearchPlan.to_dict()` 的键叫 `issue_tree` 而不是 `plan`，
    第一版只认 `plan`，于是把一份真计划读成"0 个节点"，报出"八个面全缺"——
    一个看起来很像"发现了大量盲区"的假警报。所以这里先走对象自己的遍历接口，
    再退到三种字典键。
    """
    if not isinstance(plan, (list, tuple, dict)) and hasattr(plan, "get_all_questions"):
        try:
            return [{"id": str(getattr(q, "id", f"N{i + 1}")),
                     "question": str(getattr(q, "question", "") or ""),
                     "dimensions": [str(d) for d in (getattr(q, "dimensions", None) or [])],
                     "depth": int(getattr(q, "depth", 0) or 0)}
                    for i, q in enumerate(plan.get_all_questions())
                    if str(getattr(q, "question", "") or "").strip()]
        except Exception:
            pass
    if isinstance(plan, (list, tuple)):
        raw = list(plan)
    else:
        d = _as_dict(plan)
        # 基准案例文件把计划放在 fixture 里；直接喂一个 .json 案例应当是能读的，
        # 否则"用同一条命令验一遍"这件最省事的核对动作就得先手写解包脚本。
        if not (d.get("plan") or d.get("issue_tree") or d.get("questions")) \
                and isinstance(d.get("fixture"), dict):
            d = d["fixture"]
        raw = (d.get("plan") or d.get("issue_tree") or d.get("questions")
               or d.get("root") or [])
        if isinstance(raw, dict):
            raw = [raw]
    out: List[Dict[str, Any]] = []

    def _walk(items: Iterable[Any], depth: int = 0) -> None:
        for it in items or []:
            if not isinstance(it, dict):
                continue
            dims = it.get("dimensions") or []
            out.append({"id": str(it.get("id") or f"N{len(out) + 1}"),
                        "question": str(it.get("question") or ""),
                        "dimensions": [str(x) for x in dims if str(x).strip()],
                        "depth": depth})
            kids = it.get("children") or []
            if kids:
                _walk(kids, depth + 1)

    _walk(raw)
    return [n for n in out if n["question"] or n["dimensions"]]


def _blob(nodes: Sequence[Dict[str, Any]]) -> str:
    return " ".join(n["question"] + " " + " ".join(n["dimensions"]) for n in nodes)


def topic_of(nodes: Sequence[Dict[str, Any]]) -> str:
    """抽共同主题：所有问题里都能找到的最长公共子串（剥掉年份/疑问词后）。

    为什么不用"最高频词"：中文没有空格，切词要词典；而"最长公共子串"对
    "储能电芯产能如何""储能电芯成本对比"这种计划恰好给出"储能电芯"，
    且完全可复算——两个人跑同一份计划必须得到同一个主题串。
    """
    texts = [" ".join((n["question"] + " " + " ".join(n["dimensions"])).split())
             for n in nodes]
    texts = [_STRIP_RE.sub(" ", t) for t in texts if t.strip()]
    if not texts:
        return ""
    if len(texts) == 1:
        cand = " ".join(texts[0].split())
        return cand[:TOPIC_MAX_LEN].strip()
    shortest = min(texts, key=len)
    best = ""
    n = len(shortest)
    for length in range(min(TOPIC_MAX_LEN, n), TOPIC_MIN_LEN - 1, -1):
        for start in range(0, n - length + 1):
            piece = shortest[start:start + length].strip()
            if len(piece) < TOPIC_MIN_LEN or piece.count(" ") == length:
                continue
            if all(piece in t for t in texts):
                # 公共子串里带上标点/空格就没意义了，只在纯内容时收下
                if re.search(r"[，,。.;；、()（）\s]", piece):
                    continue
                best = piece
                break
        if best:
            break
    return best


# ---------------------------------------------------------------------------
# 扫盲区
# ---------------------------------------------------------------------------

def scan(nodes: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """逐维对照。返回 {covered, missing}；covered 里带"是被哪个节点覆盖的"。"""
    blob = _blob(nodes)
    covered, missing = [], []
    for dim in DIMENSIONS:
        hit = next((w for w in dim["words"] if w in blob), "")
        if hit:
            covered.append({"key": dim["key"], "name": dim["name"], "hit": hit})
        else:
            missing.append({"key": dim["key"], "name": dim["name"],
                            "need": dim["need"], "why": dim["why"]})
    return {"covered": covered, "missing": missing}


def propose(nodes: Sequence[Dict[str, Any]], topic: str = "",
            warn: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """把缺的维度变成可以立刻去查的候选子问题 + 候选查询词。"""
    topic = (topic or topic_of(nodes) or "").strip()
    warnings = warn if warn is not None else []
    if not topic:
        warnings.append("抽不出共同主题，候选问题用「该主题」占位——"
                        "请人工把主语补上再进计划")
    subject = topic or "该主题"
    out = []
    for dim in scan(nodes)["missing"]:
        out.append({
            "axis": "dimension",
            "dimension": dim["key"],
            "name": dim["name"],
            "question": f"{subject}的{dim['name']}：{dim['need']}",
            "query": f"{subject} {dim['name']}",
            "why": dim["why"],
        })
    return out


def discover(plan: Any) -> Dict[str, Any]:
    """对外主入口：只诊断，不改计划。"""
    nodes = plan_nodes(plan)
    topic = topic_of(nodes)
    warnings: List[str] = []
    proposals = propose(nodes, topic, warnings)
    sc = scan(nodes)
    return {
        "schema_version": SCHEMA_VERSION,
        "topic": topic,
        "n_nodes": len(nodes),
        "covered": sc["covered"],
        "missing": sc["missing"],
        "proposals": proposals,
        "n_proposals": len(proposals),
        "warnings": warnings,
    }


def apply(plan: Any, proposals: Optional[Sequence[Dict[str, Any]]] = None,
          max_add: int = 0) -> Dict[str, Any]:
    """把候选并进计划（显式调用才会发生）。返回新的计划 dict。

    `max_add=0` 表示全加；设了上限就按 DIMENSIONS 顺序取前 N 条——
    顺序固定，所以"加了哪几条"也是可复算的。
    """
    nodes = plan_nodes(plan)
    props = list(proposals if proposals is not None else propose(nodes))
    if max_add > 0:
        props = props[:max_add]
    if isinstance(plan, dict):
        out = json.loads(json.dumps(plan, ensure_ascii=False))
        bucket = out.setdefault("plan", [])
        if not isinstance(bucket, list):
            bucket = []
            out["plan"] = bucket
    else:
        out = {"plan": []}
        bucket = out["plan"]
    existing = {n["question"].strip() for n in nodes}
    try:                                    # facet 是"这条子问题会不会被扇出"的开关
        from plan import generate_query_facets as _gqf
    except Exception:                       # 独立运行（无 plan 模块）时给空表并说明
        _gqf = None
    added = []
    for i, p in enumerate(props, 1):
        if p["question"] in existing:
            continue
        node = {"id": f"D{i}", "question": p["question"],
                "dimensions": [p["name"]], "hypothesis": "",
                "data_sources": [], "depth": 1, "parent_id": None,
                "children": [], "origin": "discovery",
                "query_facets": ([dict(f) for f in _gqf(p["question"])]
                                 if _gqf else [])}
        bucket.append(node)
        existing.add(p["question"])
        added.append(node)
    out["discovery"] = {"topic": topic_of(nodes), "added": len(added),
                        "added_ids": [n["id"] for n in added]}
    return out


def render_md(payload: Dict[str, Any]) -> str:
    lines = [f"### 盲区扫描（主题：{payload.get('topic') or '未抽出'}，"
             f"计划节点 {payload.get('n_nodes')} 个）"]
    cov = "、".join(f"{c['name']}({c['hit']})" for c in payload.get("covered", []))
    lines.append(f"- 已覆盖：{cov or '无'}")
    if not payload.get("proposals"):
        lines.append("- 未发现盲区（清单内八项都有着落）")
    for p in payload.get("proposals", []):
        lines.append(f"- 候选 `{p['question']}`（查：`{p['query']}`）——{p['why']}")
    for w in payload.get("warnings", []):
        lines.append(f"- [WARN] {w}")
    return "\n".join(lines)


def _main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="Discovery Pass：按标准盲区清单找「计划里根本没问」的面")
    ap.add_argument("--plan", required=True, help="计划 JSON 文件")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--apply", default="", help="把候选并进计划并写到该文件")
    ap.add_argument("--max-add", type=int, default=0, help="最多加几条（0=全加）")
    args = ap.parse_args(argv)

    path = Path(args.plan)
    if not path.exists():
        ap.error(f"计划文件不存在：{path}")
    try:
        plan = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        ap.error(f"计划不是合法 JSON：{exc}")
    payload = discover(plan)
    if args.apply:
        merged = apply(plan, payload["proposals"], max_add=args.max_add)
        out = Path(args.apply)
        out.write_text(json.dumps(merged, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        payload = dict(payload, applied_to=str(out),
                       added=(merged.get("discovery") or {}).get("added", 0))
    print(json.dumps(payload, ensure_ascii=False, indent=2)
          if args.json else render_md(payload))
    return 0


if __name__ == "__main__":
    sys.exit(_main())
