# 第二十轮：claim→source→quote→span 的 support 记录

2026-12-26 ｜ v6.158.14 ｜ 外部评审「第二阶段：建立证据关联」第一步

---

## 一句话

外部评审列出五个要「可复算的 claim→source→quote→span 关联」的问题：
引文被错归到别的来源、一条 claim 有多份支持证据、同一文档支持不同 claim、
独立性判定缺少具体依据、原文证据无法复算。本版先落**记录格式 + 写入通道**——
下一版再用它当判据（先有数据、再有判据）。

---

## 数据格式

```json
{"type": "support", "id": "sp-…", "claim_id": "c-…", "source_url": "https://…",
 "quote": "逐字片段（空白已折叠）", "raw_ref": "raw/a-1.txt",
 "span": [start, end], "text_sha256": "…", "quote_verified": true, "created_at": "…"}
```

- `span` 的坐标系 = **冻结规范化文本**（`verify_quotes.load_corpus` 同一套：HTML 去标签 +
  空白折叠）；`text_sha256` 是这份文本的指纹 → 重放时指纹变了要先重定位。
- 找不到 → `span=null`、`quote_verified=false`，仍留 `text_sha256`（证明确实比过这份文本）。

## 改了什么

- `ledger._frozen_raw_text(raw_file)`：复用 verify_quotes 的 load_corpus（懒 import）。
- `ResearchLedger.add_support(claim_id, source_url, quote, raw_file='', raw_ref='')`：
  - claim 不存在 / source_url 不在该 claim 已 add-source 的来源里 / quote 空 → ValueError
    （support 只能挂在该 claim **已登记的来源**上：防引文跨来源借用）。
  - 给了 raw_file 才定位 span（按折叠后的文本找子串 → span）；没给 → 只记 quote。
- `ResearchLedger.supports(claim_id=None)` 读回。
- CLI `add-support --ledger <dir> --claim-id <id> --url <u> --quote "<片段>" [--raw-file <path>] [--raw-ref <ref>]`；
  ledger.py 顶 docstring 用法补。
- SKILL.md §14.3 签名块加 add-support 一行（同块内把 add-source 的两行注释并成一行腾出
  1 行，SKILL.md 仍 850 行）；playbooks §14.3 块重抄同步（v6171 守卫）。
- ledger.py 4 个锚点重定位（630→646 / 1071→1133 / 1167→1229 / 1716→1785）。

## 测试（新增 11 项）

`tests/test_v6175_claim_support_span.py`：span 切片 == quote 且 sha 对上冻结文本 /
空白折叠一致 / 找不到记 unverified（仍留 sha）/ 无 raw_file / HTML raw 去标签后定位 /
未登记来源拒收 / 不存在 claim 拒收 / 空 quote 拒收 / supports 过滤 / CLI 写入 / CLI 缺参退 2。

## 没做的

- support 还没被 `evidence_grade` / `verify_quotes` 当判据用（下一版：用 support 做
  「该 claim 的该来源里确实有这段引文」、互补 vs 交叉、四态模型）；
- claim 级独立证据对、最小原子事实拆分、36 对标注集仍未做；support 未进 export/skeleton。