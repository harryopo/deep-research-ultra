"""v6.144.0 测试：查询扩展三轴（语义/语言/来源）+ Discovery Pass

这一版的两个风险都不是"功能没做"，而是"做得太宽"：

1. **扩展跑题**：扩出来的查询词照样返回结果，看起来有内容，报告于是拿别的话
   题的证据回答这个问题——比不扩展更坏。所以主题锚每一处都配反例。
2. **盲区误报**：清单式扫描天生会误报，把已有面当成缺的，用户就会开始怀疑
   整块能力。所以"已覆盖"要能判出来，且计划要能被多种形状读进来。

另有一类只在这版出现过、必须留成回归的坑：`ResearchPlan.to_dict()` 的键是
`issue_tree`，语言轴换语言后与父查询零字面重合，来源轴的标识符本来就
不在问题里——三处都曾被"字面重合"这一个判据误杀，各留一条测试钉住。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import discovery as DISC          # noqa: E402
import expand as EXP              # noqa: E402
from ledger import ResearchLedger  # noqa: E402


# ---------------------------------------------------------------------------
# 一、语义轴
# ---------------------------------------------------------------------------

def test_broaden_strips_year_paren_and_quantifiers():
    out = EXP.semantic_variants('储能电芯（LFP）循环寿命 2026年 现状 成本')
    names = {v['variant'] for v in out}
    assert 'broaden' in names
    broaden = next(v for v in out if v['variant'] == 'broaden')
    assert '2026' not in broaden['query']
    assert '（LFP）' not in broaden['query'] and '(LFP)' not in broaden['query']


def test_exact_phrase_needs_long_enough_query():
    """短查询加引号等于原样再打一遍，白占额度。"""
    short = EXP.semantic_variants('储能电芯 成本')
    assert not any(v['variant'] == 'exact' for v in short)
    long_q = EXP.semantic_variants('储能电芯 循环寿命 成本 对比')
    assert any(v['variant'] == 'exact' for v in long_q)


def test_acronym_only_from_ascii_paren():
    out = EXP.semantic_variants('储能电芯（LFP）循环寿命 成本 对比')
    assert any(v['variant'] == 'acronym' and v['query'] == 'LFP' for v in out)
    # 括号里是中文时不该被当成缩写单独发一条
    zh = EXP.semantic_variants('储能电芯（磷酸铁锂）循环寿命 成本 对比')
    assert not any(v['variant'] == 'acronym' for v in zh)


def test_topic_anchor_rejects_unrelated_variant():
    ok = EXP.retains_topic('储能电芯 循环寿命', '储能电芯 循环寿命 数据')
    assert ok['ok'] is True
    bad = EXP.retains_topic('储能电芯 循环寿命', '光伏组件 出口 关税')
    assert bad['ok'] is False and '跑题' in bad['why']


def test_exact_variant_survives_dedupe_against_parent():
    """回归：`_anchor()` 会剥掉引号，用它当去重键会把精确短语变体整条吞掉。"""
    payload = EXP.expand('储能电芯 循环寿命 数据', axes=('semantic',))
    assert any(v['variant'] == 'exact' for v in payload['variants']), payload


# ---------------------------------------------------------------------------
# 二、语言轴
# ---------------------------------------------------------------------------

def test_glossary_check_ok():
    rep = EXP.glossary_check()
    assert rep['ok'] is True and rep['n_pairs'] > 10


def test_missing_glossary_raises_not_silent(tmp_path):
    with pytest.raises(EXP.GlossaryError):
        EXP.load_glossary(tmp_path / 'nope.json')


def test_translate_ok_when_all_content_words_covered():
    got = EXP.translate_query('储能电芯 循环寿命 成本')
    assert got['status'] == 'ok'
    assert 'energy storage' in got['query'] and 'cycle life' in got['query']


def test_translate_partial_reports_uncovered_and_is_not_emitted():
    got = EXP.translate_query('储能电芯 循环寿命 商业模式画布')
    assert got['status'] == 'partial'
    assert got['unmapped'], '未覆盖的词要能点名，否则用户不知道去补哪一条'
    payload = EXP.expand('储能电芯 循环寿命 商业模式画布', axes=('language',))
    assert not [v for v in payload['variants'] if v['axis'] == 'language']
    assert any(s['axis'] == 'language' for s in payload['skipped'])


def test_translate_unavailable_for_non_chinese():
    got = EXP.translate_query('energy storage cycle life')
    assert got['status'] == 'unavailable'


def test_year_in_query_does_not_block_translation():
    """回归：'2026年' 的'年'曾让整条英文查询被判 partial 而拦掉。"""
    got = EXP.translate_query('储能电芯 循环寿命 2026年')
    assert got['status'] == 'ok', got
    assert '2026' in got['query']


def test_language_variant_passes_topic_gate_without_lexical_overlap():
    """回归：换语言必然零字面重合，用字面闸会整轴清零。"""
    payload = EXP.expand('储能电芯 循环寿命 成本', axes=('language',))
    lang = [v for v in payload['variants'] if v['axis'] == 'language']
    assert len(lang) == 1
    assert EXP.AXIS_TOPIC_BASIS['language'] == 'glossary'


# ---------------------------------------------------------------------------
# 三、来源轴
# ---------------------------------------------------------------------------

def test_extract_identifiers_finds_doc_no_standard_doi():
    text = ('见国办发〔2017〕47号、GB/T 36276-2018 与 10.1145/3816248，'
            '另有 arXiv:2509.07794v1')
    kinds = {i['kind'] for i in EXP.extract_identifiers(text)}
    assert {'doc_no', 'standard', 'doi', 'arxiv'} <= kinds


def test_extract_identifiers_dedupes_and_skips_plain_years():
    got = EXP.extract_identifiers('2026 年，国办发〔2017〕47号；国办发〔2017〕47号')
    assert len([i for i in got if i['kind'] == 'doc_no']) == 1
    assert not [i for i in got if i['value'] == '2026']


def test_source_variants_quote_identifier():
    got = EXP.source_variants(['文号为国办发〔2017〕47号'], limit=2)
    assert got and got[0]['query'] == '"国办发〔2017〕47号"'
    assert got[0]['axis'] == 'source'


def test_doc_no_drops_leading_noise_words():
    """回归：'文号为国办发〔2017〕47号' 曾整串当成文号。"""
    got = EXP.extract_identifiers('文号为国办发〔2017〕47号')
    assert got[0]['value'] == '国办发〔2017〕47号'


def test_expand_without_ledger_says_so_instead_of_silence():
    payload = EXP.expand('储能电芯 循环寿命 成本', axes=('source',))
    assert payload['variants'] == []
    assert any('账本' in s['why'] for s in payload['skipped'])


def test_expand_with_ledger_uses_source_axis(tmp_path):
    led = ResearchLedger(str(tmp_path / 'ledger')).init()
    ent = led.add_claim('国办发〔2017〕47号要求对中试环节给予后补助', topic='policy')
    led.add_source(ent['id'], 'https://www.gov.cn/zhengce/content/2017-09/07/x.htm',
                   title='关于推广支持创新相关改革举措的通知（国办发〔2017〕47号）',
                   content='文号为国办发〔2017〕47号。')
    payload = EXP.expand('技术转移 中试 补贴 政策', ledger_dir=led.root)
    assert 'source' in payload['axes_used'], payload
    assert any('〔2017〕47号' in v['query'] for v in payload['variants'])


def test_expand_respects_max_total():
    payload = EXP.expand('储能电芯（LFP）循环寿命 2026年 现状 成本 对比 数据', max_total=2)
    assert len(payload['variants']) <= 2


def test_expand_rejects_unknown_axis():
    with pytest.raises(SystemExit):
        EXP._main(['--question', '储能电芯', '--axes', 'magic'])


def test_render_md_lists_variants():
    payload = EXP.expand('储能电芯 循环寿命 成本', axes=('semantic',))
    md = EXP.render_md(payload)
    assert '语义轴' in md or '（本叶子没有可用的扩展查询' in md


# ---------------------------------------------------------------------------
# 四、Discovery Pass
# ---------------------------------------------------------------------------

A8_PLAN = [
    {'id': 'L1', 'question': '2026 年国内储能电芯产能与出货量现状如何',
     'dimensions': ['产能', '出货量', '主要玩家']},
    {'id': 'L2', 'question': '主流储能电芯产品的循环寿命与成本对比',
     'dimensions': ['循环寿命', '度电成本', '温控方案']},
    {'id': 'L3', 'question': '储能电芯技术路线（磷酸铁锂 vs 钠离子）的适用边界',
     'dimensions': ['技术路线', '适用场景', '能量密度']},
]


def test_topic_extraction_is_deterministic():
    assert DISC.topic_of([{'id': 'a', 'question': q, 'dimensions': []} for q in
                          ['储能电芯产能', '储能电芯成本']]) == '储能电池'[:0] + '储能电芯'
    # 同一份输入两次必须同串
    nodes = DISC.plan_nodes({'plan': A8_PLAN})
    assert DISC.topic_of(nodes) == DISC.topic_of(nodes) == '储能电芯'


def test_discover_finds_the_three_planted_gaps():
    got = DISC.discover({'plan': A8_PLAN})
    names = {p['name'] for p in got['proposals']}
    assert {'供应链风险', '替代技术', '监管处罚'} <= names
    assert got['n_nodes'] == 3


def test_discover_marks_cost_as_covered():
    got = DISC.discover({'plan': A8_PLAN})
    assert '成本结构' in {c['name'] for c in got['covered']}
    assert '成本结构' not in {p['name'] for p in got['proposals']}


def test_plan_nodes_reads_issue_tree_key():
    """回归：`ResearchPlan.to_dict()` 的键是 issue_tree，只认 plan 会把真计划
    读成 0 个节点，报出"八个面全缺"的假警报。"""
    nodes = DISC.plan_nodes({'issue_tree': A8_PLAN})
    assert len(nodes) == 3


def test_plan_nodes_reads_researchplan_object():
    from plan import ResearchPlan, SubQuestion

    plan = ResearchPlan(topic='储能电芯')
    # add_root 在 IssueTree 上，不在 ResearchPlan 上（本版真踩过的坑）
    plan.issue_tree.append(SubQuestion(id='q_a', question='储能电芯产能与出货量现状'))
    plan.issue_tree.append(SubQuestion(id='q_b', question='储能电芯循环寿命与成本'))
    nodes = DISC.plan_nodes(plan)
    assert len(nodes) == 2
    assert DISC.discover(plan)['n_nodes'] == 2


def test_apply_adds_nodes_with_facets(tmp_path):
    """只 add_root 不给 query_facets，叶子会被扇出跳过——加了等于没加。"""
    merged = DISC.apply({'plan': A8_PLAN})
    added = [n for n in merged['plan'] if n.get('origin') == 'discovery']
    assert added
    assert merged['discovery']['added'] == len(added)
    assert DISC.discover(merged)['n_proposals'] < DISC.discover({'plan': A8_PLAN})['n_proposals']


def test_apply_respects_max_add_and_skips_duplicates():
    merged = DISC.apply({'plan': A8_PLAN}, max_add=2)
    assert len([n for n in merged['plan'] if n.get('origin') == 'discovery']) == 2
    again = DISC.apply(merged, max_add=5)
    ids = [n['question'] for n in again['plan']]
    assert len(ids) == len(set(ids))


def test_discover_warns_when_topic_unknown():
    got = DISC.discover({'plan': [{'id': 'L1', 'question': '如何', 'dimensions': []}]})
    assert got['topic'] == ''
    assert any('占位' in w for w in got['warnings'])


def test_render_md_reports_no_gap_when_all_covered():
    full = [{'id': 'L1', 'question': '储能电芯 供应链 替代技术 监管 成本 失败 利益相关方 时间线 地域',
             'dimensions': []}]
    payload = DISC.discover({'plan': full})
    assert payload['n_proposals'] == 0
    assert '未发现盲区' in DISC.render_md(payload)


def test_discovery_cli_on_case_file(tmp_path):
    case = Path(__file__).resolve().parents[2] / 'benchmarks' / 'cases' / 'A8-漏掉关键问题.json'
    r = subprocess.run([sys.executable, str(SCRIPTS / 'discovery.py'), '--plan', str(case),
                        '--json', '--apply', str(tmp_path / 'aug.json')],
                       capture_output=True, text=True, encoding='utf-8')
    assert r.returncode == 0, r.stderr
    payload = json.loads(r.stdout)
    assert payload['added'] >= 3
    assert (tmp_path / 'aug.json').exists()


# ---------------------------------------------------------------------------
# 五、基准与 CLI 接线
# ---------------------------------------------------------------------------

def test_bench_plan_coverage_counts_both_before_and_after(tmp_path):
    import bench_metrics as BM

    fixture = {'plan': A8_PLAN, 'terms': ['供应链风险', '替代技术', '监管处罚']}
    got = BM.probe_plan_coverage(fixture, tmp_path)
    assert got['n_missing_raw'] == 3
    assert got['n_missing'] == 0
    assert got['proposals'] >= 3


def test_bench_expansion_probe_has_all_three_axes(tmp_path):
    import bench_metrics as BM

    fixture = {
        'question': '技术转移 中试 补贴 政策',
        'ledger': {'claims': [{'id': 'c1', 'text': '见国办发〔2017〕47号。'}],
                   'sources': [{'claim_id': 'c1',
                                'url': 'https://www.gov.cn/zhengce/x.htm',
                                'title': '通知（国办发〔2017〕47号）',
                                'content': '文号为国办发〔2017〕47号。'}]},
    }
    got = BM.probe_expansion(fixture, tmp_path)
    assert set(got['axes']) == {'semantic', 'language', 'source'}
    assert got['off_topic'] == []


def test_research_help_exposes_new_flags():
    r = subprocess.run([sys.executable, str(SCRIPTS / 'research.py'), '--help'],
                       capture_output=True, text=True, encoding='utf-8')
    assert r.returncode == 0
    for flag in ('--discovery-apply', '--expand-queries', '--expand-max'):
        assert flag in r.stdout, flag
