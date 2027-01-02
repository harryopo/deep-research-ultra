# -*- coding: utf-8 -*-
"""v6.168.0：claim_support.py 两项确证修复的回归测试。

覆盖两类确证缺陷（修复前失败 / 修复后通过，或作为护栏钉住不许回退）：

A. 数值匹配的边界与单位口径（旧版 `core in pool_flat` 子串判断会误放行）：
   - 子串跨位放行：报告 20 亿 vs 池里 120 亿；21x vs 池里 1216ms；
   - 千分位被 NUM_RE 截断：1,200 万元 / 1200 万元 双向不得误报；
   - 合法取整：报告 41% ← claim 41.2% 不得报；报告 41.2% ← claim 41% 报；
   - 单位不敏感：1.6x ← claim 1.6 倍 不得报；年份口径不变；全角数字归一。

B. 内联 markdown 链接作为引用进对照池：
   - 命中账本 URL 的 `[文本](https://...)` 进池（含同源兄弟 claim）；
   - 未命中账本 URL 的链接不算引用，不替 [N] 池兜底；
   - `[N]` 与链接并存时两者都进池；`[1](url)` 编号语义照旧；
   - `url_to_claims=None` 时与旧行为完全一致（无 `links` 字段、链接不进池）。

对外契约：`check / check_body / _audit_cited_lines` 返回形状仍是
`(int, list[dict])`；`url_to_claims` 是可选关键字参数，默认 None。
"""
from __future__ import annotations

import inspect
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import claim_support as CS          # noqa: E402

URL = 'https://x.example/a.html'
URL2 = 'https://y.example/b.html'
URL_UNKNOWN = 'https://unknown.example/x.html'

CLAIMS = {
    'c1': {'text': '补贴比例为 20%'},
    'c2': {'text': '市场规模增长 30%'},
}
URL_TO = {URL: ['c1'], URL2: ['c2']}


def _body_md(line: str) -> str:
    return f'# 报告\n\n## 行业分析\n\n{line}\n'


def _audit_body(line: str, claims=CLAIMS, reg=None, url_to=None):
    reg = reg or {}
    return CS.check_body(_body_md(line), claims, reg, url_to_claims=url_to)


# ---------------------------------------------------------------------------
# A. 数值边界与单位口径
# ---------------------------------------------------------------------------

def test_substring_cross_position_flagged_yi():
    """钉住 A-a：报告 20 亿 vs 池里 120 亿，旧版子串 core=20 命中 120 → 漏报。

    修复后按数值 token 边界匹配，20 与 120 不相等、四舍五入也不等，必须报。
    （漏报方向：报告小数/小值是池里大数的子串。）
    """
    claims = {'c1': {'text': '市场规模 120 亿'}}
    checked, unsup = _audit_body('市场规模 20 亿 [1]。', claims, {'1': 'c1'})
    assert checked == 1
    assert len(unsup) == 1
    assert unsup[0]['number'] == '20 亿'


def test_thousands_separator_both_directions_not_flagged():
    """钉住 A-b：千分位合法写法双向都不得误报。

    修复前 NUM_RE 把 "1,200 万元" 截断成 "200 万元"；修严子串判断后若不同步
    修千分位提取，合法千分位会变成误报。这里双向各钉一次。
    """
    claims_a = {'c1': {'text': '营收 1,200 万元'}}
    checked, unsup = _audit_body('营收 1200 万元 [1]。', claims_a, {'1': 'c1'})
    assert checked == 1 and unsup == []

    claims_b = {'c1': {'text': '营收 1200 万元'}}
    checked, unsup = _audit_body('营收 1,200 万元 [1]。', claims_b, {'1': 'c1'})
    assert checked == 1 and unsup == []


def test_pool_coarser_rounding_allowed():
    """合法取整：报告 41% ← claim 41.2%，round(41.2, 0)=41，不得误报。"""
    claims = {'c1': {'text': '占比 41.2%'}}
    checked, unsup = _audit_body('占比 41% [1]。', claims, {'1': 'c1'})
    assert checked == 1 and unsup == []


def test_report_finer_than_pool_flagged():
    """反向精度差不豁免：报告 41.2% ← claim 41%，池里没有更细的数，必须报。

    口径写进 `_number_supported` docstring：round(41, 1)=41.0 != 41.2。
    """
    claims = {'c1': {'text': '占比 41%'}}
    checked, unsup = _audit_body('占比 41.2% [1]。', claims, {'1': 'c1'})
    assert checked == 1
    assert len(unsup) == 1
    assert unsup[0]['number'] == '41.2%'


def test_half_up_rounding_not_banker_rounding():
    """钉住半偶误伤：取整按 Decimal ROUND_HALF_UP 半进位，半值不得被内置 round 判丢。

    旧版 `round(float(tok), k)` 是半偶（banker's）舍入：40.5→40、8.5→8、2.5→2，
    合法四舍五入被误报成无支撑。修复后半进位：40.5→41、8.5→9、2.5→3、9.9→10。
    """
    cases = [
        ({'c1': {'text': '占比 40.5%'}}, '占比 41% [1]。'),
        ({'c1': {'text': '占比 8.5%'}}, '占比 9% [1]。'),
        ({'c1': {'text': '增速 2.5 倍'}}, '增速 3 倍 [1]。'),
        ({'c1': {'text': '占比 9.9%'}}, '占比 10% [1]。'),
    ]
    for claims, line in cases:
        checked, unsup = _audit_body(line, claims, {'1': 'c1'})
        assert checked == 1 and unsup == [], f'{line} -> {unsup}'


def test_x_unit_substring_flagged():
    """钉住 A-c：21x vs 池里 1216ms，旧版 core=21 是 1216 的子串 → 漏报。"""
    claims = {'c1': {'text': '延迟 1216ms'}}
    checked, unsup = _audit_body('提速 21x [1]。', claims, {'1': 'c1'})
    assert checked == 1
    assert len(unsup) == 1
    assert unsup[0]['number'] == '21x'


def test_x_unit_unit_insensitive_match():
    """单位不敏感：1.6x ← claim 1.6 倍，float 相等，不得报。"""
    claims = {'c1': {'text': '速度提升 1.6 倍'}}
    checked, unsup = _audit_body('速度提升 1.6x [1]。', claims, {'1': 'c1'})
    assert checked == 1 and unsup == []


def test_year_caliber_unchanged():
    """年份口径保持不变：2026 年对得上不得报；2025 年对不上必须报。"""
    claims = {'c1': {'text': '项目 2026 年启动'}}
    checked, unsup = _audit_body('项目 2026 年 [1]。', claims, {'1': 'c1'})
    assert checked == 1 and unsup == []

    checked, unsup = _audit_body('项目 2025 年 [1]。', claims, {'1': 'c1'})
    assert checked == 1 and len(unsup) == 1


def test_fullwidth_digits_normalized():
    """全角数字归一到半角：２０% ← claim 20%，不得报。"""
    claims = {'c1': {'text': '补贴比例为 20%'}}
    checked, unsup = _audit_body('补贴比例为 ２０% [1]。', claims, {'1': 'c1'})
    assert checked == 1 and unsup == []


# ---------------------------------------------------------------------------
# B. 内联 markdown 链接进对照池
# ---------------------------------------------------------------------------

def test_inline_link_hit_enters_pool():
    """命中账本 URL 的链接把对应 claim 拉进对照池，链接行数字可核对且不误报。"""
    line = f'[repo]({URL})：星标 98,387 次。'
    claims = {'c1': {'text': '仓库星标 98,387 次'}}
    checked, unsup = _audit_body(line, claims, {}, URL_TO)
    assert checked == 1 and unsup == []


def test_inline_link_hit_records_links_in_finding():
    """链接命中但数字找不到时，告警里带 `links` 字段（命中并进池的 URL）。"""
    line = f'[repo]({URL})：星标 77,000 次。'
    claims = {'c1': {'text': '仓库星标 98,387 次'}}
    checked, unsup = _audit_body(line, claims, {}, URL_TO)
    assert checked == 1 and len(unsup) == 1
    assert unsup[0]['links'] == [URL]
    assert unsup[0]['citations'] == []


def test_unmatched_link_does_not_rescue_number():
    """未命中账本 URL 的链接不算引用：不进池，也不替 [N] 池兜底。

    行内 [1] 映射到 c1（20%），站外链接 URL_UNKNOWN 不进池；45% 仍必须报。
    """
    line = f'[repo]({URL_UNKNOWN})：占比 45% [1]。'
    checked, unsup = _audit_body(line, CLAIMS, {'1': 'c1'}, URL_TO)
    assert checked == 1 and len(unsup) == 1
    assert unsup[0]['number'] == '45%'
    assert unsup[0]['citations'] == ['1']
    assert unsup[0]['links'] == []


def test_numbered_and_link_both_enter_pool():
    """[N] 与链接并存时两者都进池：链接带到 c2 的 30%，[1] 带到 c1。"""
    line = f'[repo]({URL2}) 与 [1]：增长 30% [1]。'
    checked, unsup = _audit_body(line, CLAIMS, {'1': 'c1'}, URL_TO)
    assert checked == 1 and unsup == []
    # 对照池含两边：再放一个只属于 c1 的数字也应能对上
    line2 = f'[repo]({URL2}) 与 [1]：补贴 20% [1]。'
    checked, unsup = _audit_body(line2, CLAIMS, {'1': 'c1'}, URL_TO)
    assert checked == 1 and unsup == []


def test_number_text_link_keeps_numbered_semantics():
    """`[1](url)` 形态：编号引用照旧识别，链接命中再进一次池。

    不能因为加了链接识别把编号引用弄坏；这里 reg 里 [1] 未映射时，链接仍能
    独立把 c1 拉进池。
    """
    line = f'[1]({URL})：补贴 20%。'
    # reg 故意留空：编号没登记，只靠链接进池
    checked, unsup = _audit_body(line, CLAIMS, {}, URL_TO)
    assert checked == 1 and unsup == []
    # 编号登记上时，citations 仍保留 [N]，links 同时记录命中 URL
    checked, unsup = _audit_body(line, CLAIMS, {'1': 'c1'}, URL_TO)
    assert checked == 1 and unsup == []


def test_link_pool_includes_sibling_claims():
    """链接进池时同样带上同源兄弟 claim（复用 `_pool_claim_ids`）。"""
    claims = {
        'c1': {'text': '补贴 20%', '_urls': [URL]},
        'c2': {'text': '上限 45%', '_urls': [URL]},
    }
    url_to = {URL: ['c1']}
    line = f'[repo]({URL})：上限 45%。'
    checked, unsup = _audit_body(line, claims, {}, url_to)
    assert checked == 1 and unsup == []


def test_anchor_link_is_not_treated_as_citation():
    """锚点链接 `(#section)` 不是 http(s) 引用，不计入，链接行无 [N] 时跳过。"""
    line = '[repo](#section)：补贴 20%。'
    checked, unsup = _audit_body(line, CLAIMS, {}, URL_TO)
    assert checked == 0 and unsup == []


def test_url_to_claims_none_keeps_old_behavior():
    """默认 None：链接不进池，链接行没有 [N] 即跳过，与旧版完全一致。"""
    line = f'[repo]({URL})：补贴 20%。'
    checked, unsup = CS.check_body(_body_md(line), CLAIMS, {'1': 'c1'})
    assert checked == 0 and unsup == []

    md = '## 执行摘要\n\n' + line + '\n'
    checked, unsup = CS.check(md, CLAIMS, {'1': 'c1'})
    assert checked == 0 and unsup == []


def test_no_links_field_when_url_to_claims_none():
    """None 时 findings 形状不得新增 `links` 键（旧调用方不读新字段）。"""
    line = '补贴 45% [1]。'
    _, unsup = CS.check_body(_body_md(line), CLAIMS, {'1': 'c1'})
    assert len(unsup) == 1
    assert 'links' not in unsup[0]


def test_signature_default_parameters_are_none():
    """新参数都是可选关键字参数，默认 None（旧三参调用不受影响）。"""
    for fn in (CS.check, CS.check_body, CS._audit_cited_lines):
        sig = inspect.signature(fn)
        param = sig.parameters['url_to_claims']
        assert param.kind is inspect.Parameter.KEYWORD_ONLY or param.default is None
        assert param.default is None


def test_old_positional_call_matches_none_call():
    """位置三参调用与显式传 None 结果一致（向后兼容护栏）。"""
    line = '补贴 45% [1]。'
    old = CS.check_body(_body_md(line), CLAIMS, {'1': 'c1'})
    new = CS.check_body(_body_md(line), CLAIMS, {'1': 'c1'}, None)
    assert old == new
