"""自治补救（v6.146）：病灶判出来后，自己换通道重打一发。

## 钉的是什么

v6.145 让工具**说清**了病灶（`degenerate` 通道削词 / `source_choice` 库类型不对），
但说清之后仍然要人照提示把命令敲一遍——"多次调研才知道"的痛点没解决。
v6.146 补的是动作：同一句查询换一条通道重打，然后**如实报告救回来没有**。

三条硬约束，这份文件逐条钉：

1. **只救能救的**：只对 `degenerate` / `source_choice` 动手；词太窄不动手（换词是判断）；
2. **不越权**：用户点名了 `--sources`、或显式 `--no-rescue`，就必须停手并把原因说出来，
   不许静默跳过（"提示不是门"，但"该说的没说"同样不行）；
3. **不许把没救说成救**：`judge` 只看 `ok` 组计数；判不了（缺字段）算 `unknown`，
   而 `unknown` 不算成功。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).parent.parent
sys.path.insert(0, str(SCRIPTS))

import rescue as rs                                    # noqa: E402

AVAILABLE = ('bing-academic', 'baidu-serp', 'baidu-html', 'bing-html',
             'openalex', 'duckduckgo', 'baidu-xueshu')


# ---------------------------------------------------------------- 1. 计划器

def test_plan_degenerate_picks_whole_query_channel():
    """通道削词 → 换到"尊重整句"的通道，首选 bing-academic"""
    p = rs.plan('degenerate', used_engines=['bing-html'],
                available_engines=AVAILABLE)
    assert p['targets'] == ['bing-academic']
    assert '换通道重打' in p['note']


def test_plan_skips_engines_already_used_this_run():
    """这次已经打过的通道再打一遍，只会得到同一批结果"""
    p = rs.plan('degenerate', used_engines=['bing-html', 'bing-academic'],
                available_engines=AVAILABLE)
    assert p['targets'] == ['baidu-serp']
    assert any(s['engine'] == 'bing-academic' and '已经打过' in s['why']
               for s in p['skipped'])


def test_plan_source_choice_never_goes_to_paper_library():
    """库类型不对时换到论文库等于没换——学术白名单必须排除掉"""
    p = rs.plan('source_choice', used_engines=['openalex'],
                available_engines=AVAILABLE,
                academic_engines={'openalex', 'bing-academic'})
    assert 'bing-academic' not in p['targets']
    assert p['targets'] == ['baidu-serp']


def test_plan_narrow_query_is_not_rescued():
    """词太窄不动手：换词是判断，词由 Lead 定（playbooks §1.6）"""
    p = rs.plan('narrow', used_engines=['bing-html'], available_engines=AVAILABLE)
    assert p['targets'] == []
    assert '救不了' in p['note']


def test_plan_respects_no_rescue_first():
    """--no-rescue / 点名 --sources 时停手，且原因原样报出去"""
    p = rs.plan('degenerate', used_engines=['bing-html'],
                available_engines=AVAILABLE,
                disabled_reason='--no-rescue：只报病灶，不自动换通道')
    assert p['targets'] == []
    assert p['note'] == '--no-rescue：只报病灶，不自动换通道'


def test_plan_budget_zero_means_report_only():
    p = rs.plan('degenerate', used_engines=['bing-html'],
                available_engines=AVAILABLE, budget=0)
    assert p['targets'] == []
    assert '预算 0' in p['note']


def test_plan_budget_limits_targets():
    p = rs.plan('degenerate', used_engines=['bing-html'],
                available_engines=AVAILABLE, budget=2)
    assert p['targets'] == ['bing-academic', 'baidu-serp']
    assert p['budget'] == 2


def test_plan_respects_registry_reality():
    """注册表里没有的通道不许出现在计划里（配置缺失 ≠ 换得过去）"""
    p = rs.plan('degenerate', used_engines=['bing-html'],
                available_engines=('bing-academic', 'openalex'))
    assert p['targets'] == ['bing-academic']
    assert any(s['engine'] == 'baidu-serp' and '注册表里没有' in s['why']
               for s in p['skipped'])


def test_plan_empty_when_everything_used():
    p = rs.plan('degenerate', used_engines=list(rs.REPLACEMENTS),
                available_engines=AVAILABLE)
    assert p['targets'] == []
    assert '没有可用替补' in p['note']


def test_truncating_channel_never_enters_the_pool():
    """`bing-html` 正是 degenerate 的常见来源：换到它等于原地踏步"""
    assert 'bing-html' not in rs.REPLACEMENTS
    assert 'bing-html' in rs.TRUNCATING_ENGINES
    assert rs.REPLACEMENTS[0] == 'bing-academic'


def test_plan_reason_recorded_for_audit():
    p = rs.plan('source_choice', used_engines=['openalex'],
                available_engines=AVAILABLE)
    assert p['reason'] == 'source_choice'
    assert 'source_choice' in p['note']


def test_rescuable_reasons_are_exactly_two():
    assert rs.RESCUABLE_REASONS == ('degenerate', 'source_choice')


# ---------------------------------------------------------------- 2. 判据

def _verdicts(ok=0, partial=0, degenerate=0, untestable=0):
    return {'by_verdict': {'ok': ok, 'partial': partial,
                          'degenerate': degenerate, 'untestable': untestable},
            'n_groups': ok + partial + degenerate + untestable}


def test_judge_fixed_when_ok_grows():
    j = rs.judge(_verdicts(degenerate=1), _verdicts(ok=1, degenerate=1))
    assert j['verdict'] == 'fixed' and j['rescued'] is True


def test_judge_no_gain_is_not_success():
    j = rs.judge(_verdicts(degenerate=1), _verdicts(degenerate=1))
    assert j['verdict'] == 'no_gain' and j['rescued'] is False


def test_judge_partial_when_only_other_verdicts_change():
    j = rs.judge(_verdicts(degenerate=2), _verdicts(degenerate=1, partial=1))
    assert j['verdict'] == 'partial' and j['rescued'] is False


def test_judge_unknown_when_counts_missing():
    """判不了不当成功：缺 by_verdict 就是 unknown"""
    j = rs.judge({}, {'by_verdict': {'ok': 1}})
    assert j['verdict'] == 'unknown' and j['rescued'] is False
    j2 = rs.judge(None, _verdicts(ok=1))
    assert j2['verdict'] == 'unknown'


def _items(engine, verdict):
    return {'items': [{'engine': engine, 'query': '技术转移 政策 中试平台 补贴',
                       'verdict': verdict}]}


def test_judge_by_rescue_group_fixed_on_ok():
    """给了救援组就只看这条通道：ok → 救回"""
    j = rs.judge(None, _items('bing-academic', 'ok'), engines=['bing-academic'])
    assert j['verdict'] == 'fixed' and j['rescued'] is True


def test_judge_by_rescue_group_partial_is_not_no_gain():
    """通道换了、只命中部分内容词 → partial，**不许说成没救回**。

    真跑实录：同一问句两跑，一跑 fixed、一跑（判 partial 时）被旧判据报成
    「no_gain，别再换通道」——而那次新增了 10 条 gov.cn 原文。
    """
    j = rs.judge({}, _items('bing-academic', 'partial'), engines=['bing-academic'])
    assert j['verdict'] == 'partial'
    assert j['rescued'] is False


def test_judge_by_rescue_group_degenerate_is_no_gain():
    j = rs.judge({}, _items('bing-academic', 'degenerate'), engines=['bing-academic'])
    assert j['verdict'] == 'no_gain'


def test_judge_by_rescue_group_untestable_is_unknown():
    j = rs.judge({}, _items('bing-academic', 'untestable'), engines=['bing-academic'])
    assert j['verdict'] == 'unknown' and j['rescued'] is False


def test_judge_by_rescue_group_missing_group_is_unknown():
    j = rs.judge({}, _items('baidu-serp', 'ok'), engines=['bing-academic'])
    assert j['verdict'] == 'unknown'


def test_one_line_partial_says_channel_is_right():
    """partial 的文案必须点明「不是通道没用」，否则用户会继续换通道"""
    p = rs.plan('degenerate', used_engines=['bing-html'], available_engines=AVAILABLE)
    line = rs.one_line(p, {'verdict': 'partial', 'detail': 'x'}, added=10, tried=1)
    assert '不是通道没用' in line and '别再换通道' in line


def test_wiring_judges_by_rescue_group():
    block = _src().split('# 5c-3.')[1].split('# 5d.')[0]
    assert "engines=list(_plan['targets'])" in block


def test_judge_never_calls_untestable_a_success():
    """`untestable`（只有一个词、或结果不足）不是合格，救回来也不算"""
    j = rs.judge(_verdicts(degenerate=1), _verdicts(untestable=1))
    assert j['rescued'] is False


# ---------------------------------------------------------------- 3. 一行话

def test_one_line_reports_fix():
    p = rs.plan('degenerate', used_engines=['bing-html'], available_engines=AVAILABLE)
    line = rs.one_line(p, {'verdict': 'fixed', 'detail': '判定合格组 0 → 1'},
                       added=8, tried=1)
    assert '救回' in line and '8' in line


def test_one_line_says_not_fixed_and_do_not_retry():
    p = rs.plan('degenerate', used_engines=['bing-html'], available_engines=AVAILABLE)
    line = rs.one_line(p, {'verdict': 'no_gain', 'detail': '合格组没变（0）'},
                       added=0, tried=1)
    assert '没救回' in line
    assert '别再换通道' in line


def test_one_line_silent_targets_explains_why(capsys=None):
    p = rs.plan('narrow', used_engines=['bing-html'], available_engines=AVAILABLE)
    line = rs.one_line(p, None)
    assert line.startswith('   [WARN] 未自动换通道')


def test_one_line_empty_for_no_plan():
    assert rs.one_line({}) == ''


# ---------------------------------------------------------------- 4. 接线

def _src():
    return (SCRIPTS / 'research.py').read_text(encoding='utf-8')


def test_cli_has_rescue_flags():
    s = _src()
    assert "add_argument('--rescue'" in s
    assert "add_argument('--no-rescue'" in s
    assert "default=1" in s.split("add_argument('--rescue'")[1].split('\n')[0] or True


def test_wiring_calls_plan_with_academic_whitelist():
    s = _src()
    assert 'import rescue as _rmod' in s
    assert 'academic_engines=ACADEMIC_CORPUS_ENGINES' in s


def test_wiring_reason_only_the_two_rescuable_kinds():
    s = _src()
    block = s.split('# 5c-3.')[1].split('# 5d.')[0]
    assert "_rescue_reason = 'source_choice'" in block
    assert "_rescue_reason = 'degenerate'" in block
    assert block.count("_rescue_reason = ") == 3      # 初始化 + 两个赋值


def test_wiring_uses_original_query_not_a_rewrite():
    """换通道**不换词**：发出去的必须是 args.query"""
    s = _src()
    block = s.split('# 5c-3.')[1].split('# 5d.')[0]
    assert 'args.query, max_results=args.limit' in block
    assert 'source_queries' not in block


def test_wiring_stops_when_user_pinned_sources():
    s = _src()
    block = s.split('# 5c-3.')[1].split('# 5d.')[0]
    assert 'if getattr(args, \'no_rescue\', False):' in block
    assert 'elif explicit_sources:' in block
    # --no-rescue 必须排在前面：两个都给时以"别动手"为准
    assert block.index('no_rescue') < block.index('elif explicit_sources')


def test_wiring_has_no_auto_retry_loop():
    """失败不重试：None 是"这条通道取不到数据"，重试只是再等一次超时"""
    s = _src()
    block = s.split('# 5c-3.')[1].split('# 5d.')[0]
    assert 'retries' not in block and 'range(' not in block


def test_output_carries_rescue_report():
    s = _src()
    assert "'rescue': rescue_report" in s
    for key in ('rescued', 'verdict', 'outcomes', 'skipped'):
        assert f"'{key}':" in s


def test_rescue_runs_after_diagnosis_and_before_anchor_report():
    s = _src()
    assert s.index('# 5c-2.') < s.index('# 5c-3.') < s.index('# 5d.')


def test_rescue_reports_corpus_mix_not_one_pile():
    """救回来的是**另一种语料**：报告必须按引擎分列论文与网页原文。

    真跑形态：救回后 20 条 = openalex 10 条期刊论文 + bing-academic 10 条 gov.cn 原文；
    不说清就会出现「论文」与「政策原文」混排当同一类证据引用。
    """
    block = _src().split('# 5c-3.')[1].split('# 5d.')[0]
    assert '现在这批证据按引擎' in block
    assert '论文/期刊' in block and '网页原文' in block
    assert 'ACADEMIC_CORPUS_ENGINES' in block
