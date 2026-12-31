# -*- coding: utf-8 -*-
"""v6.159.0：非官方自评（docs/非官方自评与多视角评审报告.md）后的 P0/P1 修复回归。

覆盖四块：
1. run_all_tests.py 失败清单一览落盘（不再只剩三行汇总数字）；
2. plan.py 语言感知/实体抽取/意图模板（官方 DRB 6 题 plan-only 回归集）+ MECE
   覆盖度边界声明（结构代理，不是语义覆盖）；
3. validate_report 的 weak_verified 判定对齐 evidence_grade 的成对独立/互补判定；
4. 验戳必须带 --ledger（截断在 test_validation_stamp.py 也有一条）、add-claim CLI
   拒收 --status verified。

DRB 6 题题面取自官方 DRB 数据集（id 2/8/40/52/66/90，见 .research 自评演练副本），
这里内嵌题面使回归离线可复现。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
REPO = Path(__file__).resolve().parents[4]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import plan as P                        # noqa: E402
import validate_report as VR            # noqa: E402


# ---------------------------------------------------------------------------
# 1. run_all_tests 失败清单落盘
# ---------------------------------------------------------------------------

def _load_run_all_tests():
    path = REPO / 'run_all_tests.py'
    spec = importlib.util.spec_from_file_location('run_all_tests_mod', str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_failure_lines_extracts_failed_and_error_rows():
    mod = _load_run_all_tests()
    out = (
        '..F.                                              [100%]\n'
        '=================================== FAILURES ===================================\n'
        'tests/test_a.py:12: AssertionError\n'
        '=========================== short test summary info ============================\n'
        'FAILED tests/test_a.py::test_one - AssertionError: boom\n'
        'ERROR tests/test_b.py::test_two - RuntimeError\n'
        '1 failed, 2 passed in 3.21s\n'
    )
    got = mod.failure_lines(out)
    assert got == [
        'FAILED tests/test_a.py::test_one - AssertionError: boom',
        'ERROR tests/test_b.py::test_two - RuntimeError',
    ]


def test_save_failure_log_writes_timestamped_and_latest(tmp_path):
    mod = _load_run_all_tests()
    p = mod.save_failure_log('内核 scripts/', 'FAILED x\n1 failed in 1s\n',
                             log_dir=tmp_path, ts='20270101-010203')
    assert p == tmp_path / '20270101-010203-内核-scripts.log'
    assert 'FAILED x' in p.read_text(encoding='utf-8')
    latest = tmp_path / '内核-scripts-latest.log'
    assert latest.exists() and 'FAILED x' in latest.read_text(encoding='utf-8')


# ---------------------------------------------------------------------------
# 2. plan.py：语言感知 / 实体抽取 / 意图模板（DRB 6 题回归集）
# ---------------------------------------------------------------------------

DRB = {
    2: ('zh', 'Finance & Business',
        '收集整理目前国际综合实力前十的保险公司的相关资料，横向比较各公司的融资情况、'
        '信誉度、过往五年的增长幅度、实际分红、未来在中国发展潜力等维度，并为我评估出'
        '最有可能在未来资产排名靠前的2-3家公司'),
    8: ('zh', 'Science & Technology',
        '能否给我提供一份详尽的报告，分析机器学习或者深度学习在优化材料元素组合配比以'
        '实现最佳的材料性能方面的研究进展和模型应用现状。请包括活跃的研究课题组，该课题'
        '组具体研究方向，已发表的相关论文，使用的数据库分析，模型准确度评估，面临的挑战'
        '以及对应的模型可行性分析。最后，请详细分析基于现有的研究现状，评估此领域距离实现'
        '理想模型的大规模应用和产业化还有多远'),
    40: ('zh', 'Crime & Law',
         '中国当前的刑罚体系中，死刑、死刑缓期执行、终身监禁的数量、比例、减刑率。 '
         '你能否结合中国刑罚执行的全部数据，进行量化分析？更进一步，能否评估出中国预计'
         '什么时候会彻底废除死刑？'),
    52: ('en', 'Finance & Business',
         'What are the investment philosophies of Duan Yongping, Warren Buffett, '
         'and Charlie Munger? '),
    66: ('en', 'Software Development',
         "Which Obsidian plugins can effectively replicate Notion's multi-view database "
         'functionality (including Table, Kanban, Calendar, and List views)? Please '
         'provide a detailed comparison of the strengths and weaknesses of these plugins.'),
    90: ('en', 'Crime & Law',
         'Analyze the complex issue of liability allocation in accidents involving '
         'vehicles with advanced driver-assistance systems (ADAS) operating in a shared '
         'human-machine driving context. Your analysis should integrate technical '
         'principles of ADAS, existing legal frameworks, and relevant case law to '
         'systematically examine the boundaries of responsibility between the driver and '
         'the system. Conclude with proposed regulatory guidelines or recommendations.'),
}

# 目标模板（自评 C 组实测 5/6 模板错配：id8→market、id52→GENERIC、id90→GENERIC、id66→GENERIC）
EXPECT_TEMPLATE = {2: 'company', 8: 'academic', 40: 'legal',
                   52: 'investment', 90: 'legal', 66: 'tech_compare'}


def _gen():
    return P.PlanGenerator()


def test_drb6_templates_and_languages():
    g = _gen()
    for qid, (lang, _, prompt) in DRB.items():
        got = g.clarify_topic(prompt)
        assert got['language'] == lang, (qid, got['language'])
        assert got['detected_dimension'] == EXPECT_TEMPLATE[qid], (
            qid, got['detected_dimension'], got['template_confidence'])
        assert got['template_confidence'] == 'high', (qid, got)
        assert got['suggested_dimensions'], (qid, '命中模板却没有维度')
        assert got['needs_dimensions'] is False, (qid, got)


def test_drb_english_plans_have_no_chinese_dimension_or_suffix():
    """英文题不许再出现中文维度词/中文 facet 后缀（自评实测 Which Obsidian 龙头厂商…）。"""
    import re
    cjk = re.compile(r'[\u4e00-\u9fff]')
    g = _gen()
    for qid in (52, 66, 90):
        prompt = DRB[qid][2]
        plan = g.generate_plan(prompt, depth='standard')
        assert plan.planning_meta['language'] == 'en'
        for dim in plan.dimensions:
            assert not cjk.search(dim), (qid, dim)
        leaf = plan.issue_tree[0]
        assert leaf.query_facets, qid
        for f in leaf.query_facets:
            assert not cjk.search(f['query']), (qid, f['query'])
            assert len(f['query']) <= P.QUERY_MAX_CHARS_EN, (qid, f['query'])


def test_drb_entities_are_real_entities_not_question_words():
    g = _gen()
    ents = {qid: g.clarify_topic(DRB[qid][2])['detected_entities']
            for qid in DRB}
    assert any('Obsidian' in e for e in ents[66]), ents[66]
    assert any('Notion' in e for e in ents[66]), ents[66]
    assert not any(e.lower() in ('which', 'research') for e in ents[66]), ents[66]
    joined52 = ' '.join(ents[52])
    for name in ('Duan', 'Buffett', 'Munger'):
        assert name in joined52, ents[52]
    assert 'ADAS' in ents[90], ents[90]
    assert 'Your' not in ents[90], ents[90]
    joined8 = ' '.join(ents[8])
    assert '机器学习' in joined8 or '材料' in joined8, ents[8]


def test_english_topic_plan_anchor_keeps_entities_not_question_stem():
    plan = _gen().generate_plan(DRB[66][2], depth='standard')
    q = plan.issue_tree[0].query_facets[0]['query']
    assert 'Obsidian' in q and 'Notion' in q, q
    assert 'Which' not in q and 'Research' not in q, q


def test_low_confidence_topic_asks_lead_for_dimensions():
    """意图识别不出来时不许装懂：needs_dimensions=True，计划带兜底骨架但明确告警。"""
    g = _gen()
    c = g.clarify_topic('Python Web 框架调研')
    assert c['detected_dimension'] == '', c
    assert c['template_confidence'] == 'low'
    assert c['needs_dimensions'] is True
    assert any('--dimensions' in p for p in c['ambiguity_points']), c['ambiguity_points']
    plan = g.generate_plan('Python Web 框架调研', depth='standard')
    assert plan.dimensions, '兜底骨架不能为空（否则计划无子问题）'
    assert plan.planning_meta['dimension_source'] == 'fallback_generic'
    assert plan.planning_meta['needs_lead_dimensions'] is True
    # Lead 显式给 --dimensions 后：不再要求补维度
    plan2 = g.generate_plan('Python Web 框架调研', depth='standard',
                            dimensions=['生态', '性能'])
    assert plan2.planning_meta['dimension_source'] == 'user'
    assert plan2.planning_meta['needs_lead_dimensions'] is False


def test_english_low_confidence_fallback_is_english_skeleton():
    plan = _gen().generate_plan('retrieval augmented generation', depth='quick')
    assert plan.planning_meta['language'] == 'en'
    import re
    cjk = re.compile(r'[\u4e00-\u9fff]')
    for d in plan.dimensions:
        assert not cjk.search(d), d
    for f in plan.issue_tree[0].query_facets:
        assert not cjk.search(f['query']), f['query']


def test_mece_coverage_is_labelled_structural_proxy():
    """覆盖度只是结构代理（3–7 子节点占比），不是语义覆盖——必须明说。"""
    t = P.IssueTree()
    root = t.add_root('根', hypothesis='H0', data_sources=['arxiv'])
    for i, kw in enumerate([['a', 'b'], ['c', 'd'], ['e', 'f']]):
        t.add_child(root, f'子{i}', hypothesis=f'H{i}', data_sources=['arxiv'],
                    keywords=kw)
    v = t.validate_mece()
    assert v['coverage_score'] == 1.0
    assert v['coverage_basis'] == 'structural_proxy'
    assert v['coverage_is_proxy'] is True
    assert '非语义' in v['coverage_definition'] or '不检查语义覆盖' in v['coverage_definition']


# ---------------------------------------------------------------------------
# 3. 门禁对齐：weak_verified 复用 evidence_grade 的成对独立/互补判定
# ---------------------------------------------------------------------------

U1 = 'https://a.example.org/p/1'
U2 = 'https://b.example.org/q/2'
CLAIM_TEXT = '补贴标准为 500 万元，申报截止日期为 6 月 30 日'


def _sources(cid='c1'):
    return [
        {'claim_id': cid, 'url': U1, 'title': 'A 原文', 'evidence_root_id': 'doc:a'},
        {'claim_id': cid, 'url': U2, 'title': 'B 原文', 'evidence_root_id': 'doc:b'},
    ]


def _claim(cid='c1'):
    return {'id': cid, 'status': 'verified', 'text': CLAIM_TEXT}


def _sup(url, quote, verified=True, cid='c1'):
    return {'type': 'support', 'claim_id': cid, 'source_url': url,
            'quote': quote, 'quote_verified': verified}


def test_complementary_supports_do_not_count_as_cross_corroboration():
    """来源 A 证金额、来源 B 证截止日 = 互补证据，不能冒充交叉印证。"""
    sources = _sources()
    supports = [
        _sup(U1, '补贴标准为 500 万元'),
        _sup(U2, '申报截止日期为 6 月 30 日'),
    ]
    # 不看 support 时旧口径放行（confirmed roots=2）
    assert VR._weak_verified_ids([_claim()], sources) == []
    # 带 support 看：互补 → weak
    assert VR._weak_verified_ids([_claim()], sources, supports=supports) == ['c1']


def test_same_clause_supports_still_pass_aligned_gate():
    sources = _sources()
    supports = [
        _sup(U1, '补贴标准为 500 万元'),
        _sup(U2, '补贴标准为 500 万元'),
    ]
    assert VR._weak_verified_ids([_claim()], sources, supports=supports) == []


def test_unverified_support_marks_claim_weak():
    sources = _sources()
    supports = [
        _sup(U1, '补贴标准为 500 万元', verified=True),
        _sup(U2, '补贴标准为 500 万元', verified=False),
    ]
    assert VR._weak_verified_ids([_claim()], sources, supports=supports) == ['c1']


def test_gate_and_grade_agree_on_complementary_supports():
    """三色分级判黄（complementary_only）⇔ 发布门判 weak：同一把尺。"""
    import evidence_grade as EG
    sources = _sources()
    supports = [
        _sup(U1, '补贴标准为 500 万元'),
        _sup(U2, '申报截止日期为 6 月 30 日'),
    ]
    row = EG.grade_claim(_claim(), sources, supports=supports)
    assert row['grade'] == 'SINGLE_SOURCE'
    assert 'complementary_only' in row['missing']
    assert VR._weak_verified_ids([_claim()], sources, supports=supports) == ['c1']


# ---------------------------------------------------------------------------
# 4. P1：add-claim CLI 拒收 --status verified
# ---------------------------------------------------------------------------

def test_add_claim_cli_rejects_verified_status(tmp_path, capsys):
    import ledger as LG
    from ledger import ResearchLedger
    led_dir = tmp_path / 'ledger'
    ResearchLedger(str(led_dir)).init()
    rc = LG._main(['add-claim', '--ledger', str(led_dir),
                   '--text', '直接写成 verified 的结论', '--status', 'verified'])
    assert rc == 2, 'add-claim 接受 --status verified 就是绕过验证护栏的旁路'
    assert '--status verified' in capsys.readouterr().err
    assert ResearchLedger(str(led_dir)).claims() == []
    # pending 仍正常写入
    rc2 = LG._main(['add-claim', '--ledger', str(led_dir),
                    '--text', '正常待验证结论', '--status', 'pending'])
    assert rc2 == 0
    assert len(ResearchLedger(str(led_dir)).claims()) == 1
