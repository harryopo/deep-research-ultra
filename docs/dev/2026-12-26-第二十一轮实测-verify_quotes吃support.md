# 第二十一轮：verify_quotes 吃 support 记录（raw_ref 绑引文）

2026-12-26 ｜ v6.158.15 ｜ 承接 v6.158.14 的 support 记录

---

## 一句话

v6.158.12 的引文绑定靠 source 的 content_sha256 / content_head / title 去 raw 语料认亲——
source 没带 content 就绑不上（source_unbound）。v6.158.14 的 support 记录里 `raw_ref`
是登记时写死的归档名，直接拿来绑：claim→source→quote→span→raw 文件。

---

## 改了什么

- `verify_quotes._ledger_records_by_claim(ledger_dir, rectype)`：抽出通用读法；
  `_ledger_sources_by_claim` 复用它；新增 `_ledger_supports_by_claim`。
- `bind_sources_to_corpus`：把 support 的 `raw_ref`（按 basename 对到 corpus 文件）
  并入该 claim 的绑定文件集。support 指到别的文件不算覆盖（照样 not_in_declared_source）。
- 其余判据不变：有 source 却绑不上仍 fail-closed；没 source 的 claim 仍旧全语料口径。
- verify_quotes 2 个行号锚点重定位（355→382 / 364→391）。

---

## 测试（新增 7 项）

`tests/test_v6176_verify_quotes_supports.py`：

1. support 的 raw_ref 绑定后，引文 0 miss
2. 反向对照：没 support、source 也没 content → source_unbound
3. support 指到 a-1.txt 但引文不在里面 → 仍 miss
4. support 指到 b-1.txt、引文只在 a-1.txt → not_in_declared_source + seen_elsewhere
5. `bind_sources_to_corpus` 合并 support 的文件
6. `_ledger_supports_by_claim` 读回 support 记录
7. raw_ref 带目录（raw/a-1.txt）按 basename 对

verify_quotes 回归（v6440 / v6450 / v6460 / v6470 / v650 / v6173 / v6114）67 项通过。

---

## 没做的

- support 还没进 `evidence_grade` 判据；
- 四态模型（SHARED_ORIGIN / LIKELY_DEPENDENT / INDEPENDENT_SUPPORTED / UNKNOWN）、
  claim 级独立证据对、最小原子事实拆分、36 对标注集仍未做。