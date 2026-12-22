# 第十五轮实测：`two_independent_roots` 需求规则可判了（用叶子的 root_count）

2026-12-22 ｜ v6.158.9 ｜ 全量 2117 passed / 0 failed / 4 skipped（静态收集见 `sync_test_counts.py`）

---

## 一句话

`FULFILLMENT_RULES` 里列着 `two_independent_roots`，但 `fulfill_requirement` 只认
`has_relevant_evidence` / `any_retrieved`，其余一律 `unknown`——在 reflect 眼里
`unknown` 永远不等于 resolved → **带这条规则的计划永远报缺口**。
v6.158.0 起叶子上已有 `root_count`（与 provenance 同尺：派生根源不计），这一版把它接上。

---

## 一、为什么

`fulfill_requirement` 的老注释写着「`verified_claim*` / `primary_claim` /
`two_independent_roots` 这几条要账本 claim 带 `leaf_id` 才能判……一律返回 unknown」。
v6.139 那时确实判不了；但 v6.158.0 之后：

- `attribution.attribute()` 算出逐叶 `root_count`（独立证据根源数，与
  `provenance.independent_roots` 同一把尺）；
- `apply_counts()` 把它写回 `SubQuestion.root_count`。

`two_independent_roots` 问的正是「是不是有 ≥2 个独立根源」——它已经可判。

---

## 二、改了什么

- `plan.fulfill_requirement(..., roots=None)`：新增规则分支
  `two_independent_roots` → roots ≥2 `resolved` / 1 `partially` / 0 `unresolved` /
  `None` `unknown`（没 URL 判不了，不冒充 unresolved）。
- `SubQuestion.requirement_statuses()` 传 `self.root_count`；
  `reflect._fulfill` / `_identify_gaps` 也传（无 plan 的兜底分支实现同一判据）。
- `plan.py` 的 `FULFILLMENT_RULES` 注释与 `EvidenceRequirement` 文档同步改口径。

---

## 三、实测

同批 61 条那份计划（`.research/ab/v61550_multi.json`）里，需求规则全部是默认的
`has_relevant_evidence`（`two_independent_roots` 计数 = 0）→ **数字不变**：
96 条次相关 / 61 条不同结果 / 独立根源 24 个（v6.158.8 抓取优先级之后的那组）。

这一版修的是那条「一用就死循环」的规则，不是批次数字。

---

## 四、测试（新增 8 项）

`tests/test_v6170_two_roots_requirement.py`：

- 规则四态（None→unknown / 0→unresolved / 1→partially / 2→resolved）
- 只看 roots 不看 relevant（relevant=99 roots=1 仍 partially）
- `requirement_statuses()` 读叶子 `root_count`
- 默认需求（has_relevant_evidence）不变
- reflect：1 根 → 报缺口 / 2 根 → 不报 / None → 仍报（不冒充满足）
- 无 plan 兜底分支同一判据（monkeypatch `_plan_fulfill=None`）

---

## 五、没解决的（如实）

- claim 级规则（`any_claim` / `verified_claim*` / `primary_claim`）仍 `unknown`——
  账本 claim 还没有 `leaf_id`。
- `two_independent_roots` 目前只有手写计划会用（`derive_requirements` 只生成
  `has_relevant_evidence`）；要不要把它变成某个档位的默认需求，是策略问题，没做。
- 文档级聚类（claim 级独立性）、字段层六槽仍押后。

---

## 附：验证命令

```powershell
& "D:\Miniconda3\python.exe" -X utf8 -m pytest tests/test_v6170_two_roots_requirement.py -q
& "D:\Miniconda3\python.exe" -X utf8 run_all_tests.py
```