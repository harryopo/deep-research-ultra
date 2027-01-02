# -*- coding: utf-8 -*-
"""v6.167 边界回归：claim_support.py 的对抗性审计（误报优先，其次漏报）。

本文件钉住 v6.166 全正文口径上线后复现的确证缺陷。每条用例的 docstring 写明
钉住的根因与复现形态；不重复 test_v6166_report_audit.py 已覆盖的
"手写段之外正文行 / 表格与占位 / 正文 scope_widened"。

覆盖的缺陷：
1. 登记表标题只认 `## 来源` / `## 参考资料` 两个固定子串，其它常用标题定位失败
   → reg 全空 → 正文带引用数字被批量误判无支撑（误报放大根因）。
2. 登记表行只认方括号编号，裸编号表格行（`| 1 | ... | url |`）映射失败。
3. 正文侧用裸「参考」前缀吞节，`参考方案 / 参考案例` 等正文整节被跳过（漏报）。
4. `startswith('#')` 判定标题，`#1 结论：...` 这类散文行被误当标题丢掉（漏报）。
5. 引用全部未登记/未映射时 pool 为空，数字仍被判无支撑，与定性闸 `if pool:` 不对称。

对外契约保持不变：`_registry_map -> Dict[str, str]`、`check/check_body -> (int, list[dict])`、
`_body_prose_lines -> List[(str, str)]` 的形状与 check() 退出码口径不变。
"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import claim_support as CS          # noqa: E402
from ledger import ResearchLedger   # noqa: E402

URL = "https://x.example/a.html"
URL2 = "https://y.example/b.html"
CLAIMS = {"c1": {"text": "补贴比例为 20%"}, "c2": {"text": "市场规模增长 30%"}}
URL_TO = {URL: ["c1"], URL2: ["c2"]}


# ---------------------------------------------------------------------------
# 1. 登记表标题定位：其它常用标题不能再把映射打空
# ---------------------------------------------------------------------------

def test_registry_map_finds_alternate_source_headings():
    """钉住 F1：`## 参考文献 / 参考来源 / 引用清单 / 引用来源` 等标题也要定位到 tail。

    修复前 `idx = max(md.find('## 来源'), md.find('## 参考资料'))` 只认这两个子串，
    其它标题下 tail 为空、reg 全空；修复后这些标题下的 [N] 仍能经 URL 映射到 claim。
    """
    for head in ("## 参考文献", "## 参考资料", "## 引用清单", "## 参考来源",
                 "## 引用来源", "## 参考书目", "## 引用文献", "##　来源"):
        md = (f"# 报告\n\n## 正文\n\n补贴 20% [1]。\n\n"
              f"{head}\n[1] 标题 {URL}\n")
        reg = CS._registry_map(md, URL_TO)
        assert reg == {"1": "c1"}, f"{head} 映射失败: {reg}"


def test_registry_map_level_three_headings_still_match():
    """三级标题 `### 来源` 与全角空格 `##　来源` 都不能丢。"""
    md = (f"# 报告\n\n## 正文\n\n补贴 20% [1]。\n\n"
          f"### 来源\n[1] 标题 {URL}\n")
    assert CS._registry_map(md, URL_TO) == {"1": "c1"}


def test_registry_map_without_head_returns_empty():
    """没有任何登记表标题时返回空字典，不得抛异常（与旧契约一致）。"""
    md = f"# 报告\n\n## 正文\n\n补贴 20% [1]。\n"
    assert CS._registry_map(md, URL_TO) == {}


def test_registry_map_bracketed_row_takes_precedence():
    """同一行既有方括号编号又长得像表格行时，以方括号编号为准。"""
    md = (f"## 来源\n| [1] | 标题 | {URL} |\n")
    assert CS._registry_map(md, URL_TO) == {"1": "c1"}


# ---------------------------------------------------------------------------
# 2. 裸编号表格行
# ---------------------------------------------------------------------------

def test_registry_map_bare_number_table_row():
    """钉住 F2：登记表用裸编号表格（无方括号）时，行首单元格编号也要映射。

    真实样例：linux-corr-20261228 报告的来源表是 `| 1 | — | 标题 | url |`，
    旧正则强制 `[N]`，整表映射失败。修复后取行首数字 + 行内 URL。
    """
    md = ("## 来源\n"
          "| 编号 | 标题 | URL |\n|---|---|---|\n"
          f"| 1 | 仓库 | {URL} |\n"
          f"| 2 | 仓库 B | {URL2} |\n")
    reg = CS._registry_map(md, URL_TO)
    assert reg == {"1": "c1", "2": "c2"}


# ---------------------------------------------------------------------------
# 3. 正文散文行的章节归属
# ---------------------------------------------------------------------------

def test_body_prose_keeps_reference_solution_sections():
    """钉住 F3：`参考方案 / 参考案例` 是正文，不能被裸「参考」前缀整节吞掉。

    修复前标题以 `^(来源|参考文献|引用清单|参考)` 匹配，`## 参考方案` 被当成来源区，
    节内带引用行全部漏检。修复后只吞真正的来源/文献章节。
    """
    md = ("# 报告\n\n## 参考方案\n\n对比 50% [1]。\n\n"
          "## 参考案例\n\n差距 40% [1]。\n")
    lines = CS._body_prose_lines(md)
    sections = [sec for sec, _ in lines]
    assert "参考方案" in sections and "参考案例" in sections
    assert [line for _, line in lines] == ["对比 50% [1]。", "差距 40% [1]。"]


def test_body_prose_keeps_body_section_titled_with_source_word():
    """标题以「数据/信息」开头、内含「来源」二字的仍是正文，不能误判成来源区。"""
    md = ("# 报告\n\n## 数据来源分析\n\n补贴 20% [1]。\n\n"
          "## 信息来源与口径\n\n增长 30% [1]。\n")
    lines = CS._body_prose_lines(md)
    assert [sec for sec, _ in lines] == ["数据来源分析", "信息来源与口径"]


def test_body_prose_still_skips_real_registry_sections():
    """反向护栏：真正的来源/文献章节行仍须跳过，不能放宽前缀后漏吞。"""
    md = ("# 报告\n\n## 正文\n\n补贴 20% [1]。\n\n"
          f"## 参考文献\n[1] 标题 {URL}\n")
    lines = CS._body_prose_lines(md)
    assert [line for _, line in lines] == ["补贴 20% [1]。"]


def test_body_prose_non_heading_hash_line_is_kept():
    """钉住 F4：`#1 结论：...` 不是 Markdown 标题（# 后无空白），不能被当标题丢掉。

    修复前 `startswith('#')` 判定标题，该行连同其引用一起从正文序列中消失（漏报）。
    """
    md = "# 报告\n\n## 正文\n\n#1 结论：补贴 45% [1]。\n"
    lines = CS._body_prose_lines(md)
    assert len(lines) == 1
    assert lines[0] == ("正文", "#1 结论：补贴 45% [1]。")


# ---------------------------------------------------------------------------
# 4. 未登记/未映射引用：空 pool 不做无对照对象的判定
# ---------------------------------------------------------------------------

def test_audit_skips_when_cited_claim_is_unmapped():
    """钉住 F5：引用的 [N] 在登记表/账本里都没有对应 claim 时，pool 为空。

    修复前数字仍进入对照，被判为"无支撑"，claim_texts 为空——没有对照对象却下了
    忠实度结论；定性闸本就按 `if pool:` 跳过。修复后数字与定性一并跳过。
    """
    md = "## 执行摘要\n\n补贴 45% [9]。\n"
    reg = {"1": "c1"}          # [9] 未登记
    checked, unsup = CS.check(md, CLAIMS, reg)
    assert checked == 0
    assert unsup == []


def test_audit_skips_qualitative_when_pool_is_empty():
    """空 pool 时全称/极性定性告警同样不能发（与数字闸对称）。"""
    md = "## 执行摘要\n\n所有企业都能申请补贴 [9]。\n"
    checked, unsup = CS.check(md, CLAIMS, {})
    assert checked == 0
    assert unsup == []


def test_audit_partial_pool_is_still_audited():
    """F5 的护栏：多个引用里只有一部分映射上时，仍要拿已映射的 claim 做对照，
    不能因存在未映射编号就整句跳过。
    """
    md = "## 执行摘要\n\n补贴 45% [1][9]。\n"
    reg = {"1": "c1"}
    checked, unsup = CS.check(md, CLAIMS, reg)
    assert checked == 1
    assert len(unsup) == 1
    assert unsup[0]["number"] == "45%"
    assert unsup[0]["claim_texts"] == ["补贴比例为 20%"]


# ---------------------------------------------------------------------------
# 5. 对外形状与 check() 基线行为不变
# ---------------------------------------------------------------------------

def test_check_and_check_body_return_shape():
    """返回形状必须仍是 (int, list[dict])；诚实样本不得出现误报。"""
    md = ("## 执行摘要\n\n补贴比例为 20% [1]。\n"
          "## 来源\n[1] 标题 https://x.example/a.html\n")
    reg = {"1": "c1"}
    checked, unsup = CS.check(md, CLAIMS, reg)
    assert isinstance(checked, int) and isinstance(unsup, list)
    assert checked == 1 and unsup == []

    body_checked, body_unsup = CS.check_body(md, CLAIMS, reg)
    assert isinstance(body_checked, int) and isinstance(body_unsup, list)
    assert body_checked == 1 and body_unsup == []


def test_check_body_misses_numeric_in_non_handwritten_section():
    """v6.166 既有口径回归：手写段之外的正文行仍由 check_body 管，check() 不管。"""
    md = ("# 报告\n\n## 执行摘要\n\n很短。\n\n"
          "## 行业分析\n\n市场规模增长 45% [1]。\n"
          "## 来源\n[1] 标题 https://x.example/a.html\n")
    reg = {"1": "c1"}
    hand_checked, hand_unsup = CS.check(md, CLAIMS, reg)
    assert hand_checked == 0 and hand_unsup == []
    body_checked, body_unsup = CS.check_body(md, CLAIMS, reg)
    assert body_checked == 1
    assert body_unsup[0]["number"] == "45%"


# ---------------------------------------------------------------------------
# 6. 同源兄弟 claim 进对照池（真实报告回放抓到的最大误报源）
# ---------------------------------------------------------------------------

def _two_claims_same_url(tmp_path):
    led = ResearchLedger(str(tmp_path / "ledger")).init()
    c1 = led.add_claim("补贴比例为 20%", topic="政策", status="verified")
    led.add_source(c1["id"], URL, "政策原文")
    c2 = led.add_claim("补贴上限为 45%", topic="政策", status="verified")
    led.add_source(c2["id"], URL, "政策原文")
    return led, c1, c2


def test_sibling_claims_under_same_url_enter_pool(tmp_path):
    """钉住 F6：一个来源 URL 在账本里派生出多条 claim 时，对照池要含同源兄弟。

    修复前 `_registry_map` 用 `setdefault(num, ids[0])` 只留首条 claim，
    `_audit_cited_lines` 也只取那一条的 text：报告引 [1] 写兄弟 claim 的 45%
    会被判无支撑。真实回放 e2e-v629 的 34 条告警里 33 条是这么来的。
    """
    led, c1, c2 = _two_claims_same_url(tmp_path)
    claims, url_to_claims = CS._load_ledger(str(led.root))
    assert url_to_claims[URL] == [c1["id"], c2["id"]]
    reg = CS._registry_map(f"## 来源\n[1] 政策原文 {URL}\n", url_to_claims)
    assert reg == {"1": c1["id"]}

    checked, unsup = CS.check("## 执行摘要\n\n补贴上限 45% [1]。\n", claims, reg)
    assert checked == 1 and unsup == []

    # 护栏：同源兄弟里也找不到的数字仍必须报
    checked2, unsup2 = CS.check("## 执行摘要\n\n补贴比例 77% [1]。\n", claims, reg)
    assert checked2 == 1 and len(unsup2) == 1
    assert unsup2[0]["number"] == "77%"


def test_full_body_audit_uses_sibling_pool(tmp_path):
    """check_body 走同一对照池：正文非手写段引用同源兄弟数字也不误报。"""
    led, c1, _ = _two_claims_same_url(tmp_path)
    claims, url_to_claims = CS._load_ledger(str(led.root))
    md = (f"# 报告\n\n## 执行摘要\n\n很短。\n\n## 政策分析\n\n补贴上限 45% [1]。\n\n"
          f"## 来源\n[1] 政策原文 {URL}\n")
    reg = CS._registry_map(md, url_to_claims)
    checked, unsup = CS.check_body(md, claims, reg)
    assert checked == 1 and unsup == []


def test_manual_claims_without_source_urls_keep_single_claim_pool():
    """手工构造的 claims 没有 `_urls` 时退回只取自身，旧调用行为不变。"""
    md = "## 执行摘要\n\n补贴 45% [1]。\n"
    checked, unsup = CS.check(md, CLAIMS, {"1": "c1"})
    assert checked == 1 and len(unsup) == 1
    assert unsup[0]["number"] == "45%"
