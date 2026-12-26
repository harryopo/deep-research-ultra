# 第二十二轮：evidence_grade 进 support 感知模式

2026-12-26 ｜ v6.158.16 ｜ 承接 v6.158.14/15 的 support 记录

---

## 一句话

外部评审 7.1：`CROSS_CORROBORATED` 要「至少两份**分别支持该事实**、且独立性具有积极依据的证据」。
v6.158.12 只修了后半句（独立性）；v6.158.14 落了 support（claim→source→quote→span），
这一版把「分别支持」接进分级——要有逐字锚定。

---

## 改了什么

- `evidence_grade.grade_claim(claim, srcs, supports=None)`：
  - `supports is None` → 与旧行为一字不差（老测试/老调用不被误伤）；
  - 给了（哪怕空表）→ support 感知模式：`CROSS_CORROBORATED` 还要求 ≥2 个 confirmed 根源的
    来源各自带一条 `quote_verified=True` 的 support（`_anchored_urls(supports)` 收 source_url）；
    不够 → 黄档 `SINGLE_SOURCE` + 新 missing 枚举 `support_unverified`；
  - `PRIMARY_CONFIRMED` 不受影响（一手文件即可成立的断言，原文本身就是依据）。
- `grade_all(claims, sources, supports=None)` 按 claim_id 归组传下去。
- `support_report._grade_payload` 与 `evidence_grade` CLI 都把 `led.supports()` 传进来。

## 测试（新增 8 项）

`tests/test_v6177_support_graded.py`：空表 → 黄 + support_unverified / supports=None 旧行为 /
一条锚定仍黄 / 两条锚定 → 绿 / quote_verified=False 不算 / 别的 URL 的 support 忽略 /
grade_all 按 claim 归组三态（旧/空/锚定）/ support_report 加 support 前黄后绿（走 ledger.add_support）。

## 没做的

- 互补 vs 交叉（同一条 claim 的多个子句被不同来源分别证明）——最小原子事实拆分；
- 四态模型、claim 级独立证据对、36 对标注集。

## 副作用说明（如实）

`support_report` / `evidence_grade --ledger` 对**老账本**（无 support 记录）来说，
「交叉印证」这一档会掉成黄（`support_unverified`）——这是有意收紧：「分别支持」要有锚点。
`PRIMARY_CONFIRMED` 与「独立性未确认」等其他档位的判法不变。