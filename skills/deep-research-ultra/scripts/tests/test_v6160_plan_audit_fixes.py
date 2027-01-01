# -*- coding: utf-8 -*-
"""v6.160.0：第二轮独立审计（A 规划 / B 门禁 / C 工程 / D 限额）后的回归。

覆盖：
1. plan.py 意图关键词边界与泛词收紧（避免 investments/企业/门槛/比较 误配模板）；
2. 学术强信号优先于主题型，中文“...研究”名词结尾仍识别为 academic；
3. 中英文实体抽取：保留拉丁专名/缩写、合并英文专名短语、去碎片与疑问词；
4. 查询词字符上限（中文 28 / 英文 80）且先裁主题、保留 facet 后缀区分度；
5. 骨架计划 MECE 覆盖度标注 coverage_meaningful=False；
6. MCP 超时环境变量覆盖（非正数/非数字回落默认）；
7. run_all_tests.parse_summary 只认最后一条摘要行。
"""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
REPO = Path(__file__).resolve().parents[4]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import plan as P                        # noqa: E402
from engines import mcp_client as MC    # noqa: E402
import probe as PB                      # noqa: E402


def _gen():
    return P.PlanGenerator()


def test_word_boundary_and_generic_words_no_longer_misroute():
    g = _gen()
    # investments 不命中 investment 关键词；企业单泛词不判 company
    assert g.clarify_topic('Global investments and key initiatives')['detected_dimension'] != 'investment'
    assert g.clarify_topic('如何降低企业使用低代码平台的开发门槛')['detected_dimension'] == ''
    assert g.clarify_topic('比较想了解全国一等奖课程的情况与资料')['detected_dimension'] == ''
    assert g.clarify_topic('有哪些有效的策略可供选择')['detected_dimension'] == ''


def test_academic_strong_signal_wins_over_market_theme():
    c = _gen().clarify_topic(
        'Please write a literature review on the restructuring impact of '
        'Artificial Intelligence on the labor market and various industries.')
    assert c['detected_dimension'] == 'academic', c
    assert c['template_confidence'] == 'high'
    c2 = _gen().clarify_topic('大语言模型微调技术研究')
    assert c2['detected_dimension'] == 'academic', c2


def test_tech_compare_and_comparison_still_detected():
    g = _gen()
    assert g.clarify_topic(
        "Please explain the differences and connections between Google's A2A "
        'protocol and Anthropic MCP')['detected_dimension'] == 'comparison'
    assert g.clarify_topic('Which Obsidian plugins replicate Notion database views?')[
        'detected_dimension'] == 'tech_compare'


def test_english_entity_phrases_and_disabled_words():
    g = _gen()
    c52 = g.clarify_topic(
        'What are the investment philosophies of Duan Yongping, Warren Buffett, '
        'and Charlie Munger?')
    assert 'Duan Yongping' in c52['detected_entities'], c52['detected_entities']
    c88 = g.clarify_topic(
        'How did Netflix manage to successfully adapt One Hundred Years of Solitude, '
        'a notoriously difficult book to bring to the screen?')
    assert 'One Hundred Years of Solitude' in c88['detected_entities'], c88['detected_entities']
    c53 = g.clarify_topic("Researching how the world's wealthiest governments invest.")
    assert not any(e.lower() in ('researching', 'how') for e in c53['detected_entities']), c53


def test_chinese_entities_keep_latin_and_drop_fragments():
    ents = P.extract_entities(
        'prometheus 的高流失率有什么系统方案？Anthropic 最新发布的 Streamable HTTP '
        '工程实现；当体系是经典的单原子催化剂时，分子朝向不确定')
    joined = ' '.join(ents)
    for keep in ('prometheus', 'Anthropic', 'Streamable', 'HTTP', '单原子催化剂'):
        assert keep in joined, (keep, ents)
    for bad in ('promet', 'Ant', '子催', '化剂', '什么', '通常'):
        assert bad not in ents, (bad, ents)


def test_facet_queries_fit_char_limit_and_keep_distinct_suffixes():
    q = '专精特新 中小企业 奖励 标准 认定 条件 适用对象与认定条件'
    facets = P.generate_query_facets(q)
    queries = [f['query'] for f in facets]
    assert len(queries) >= 3
    assert len(set(queries)) == len(queries), queries
    assert all(len(x) <= P.QUERY_MAX_CHARS for x in queries), queries
    assert any(('补贴标准' in x) or ('金额' in x) for x in queries), queries
    plan = _gen().generate_plan(q, depth='standard')
    for leaf in plan.get_all_questions():
        for f in leaf.query_facets:
            assert len(f['query']) <= P.QUERY_MAX_CHARS, f['query']
    en = _gen().generate_plan(
        'Research the differences between Open WebUI and LibreChat for local LLM '
        'deployment in enterprise environments with many users', depth='standard')
    for leaf in en.get_all_questions():
        for f in leaf.query_facets:
            assert len(f['query']) <= P.QUERY_MAX_CHARS_EN, f['query']
            assert not any('\u4e00' <= ch <= '\u9fff' for ch in f['query']), f['query']


def test_mece_coverage_meaningful_flag_distinguishes_skeleton():
    t = P.IssueTree()
    t.add_root('根', hypothesis='H0', data_sources=['arxiv'])
    assert t.validate_mece()['coverage_meaningful'] is False
    tree2 = P.IssueTree()
    root = tree2.add_root('根2', hypothesis='H0', data_sources=['arxiv'])
    for i in range(3):
        tree2.add_child(root, f'子{i}', hypothesis=f'H{i}', data_sources=['arxiv'])
    v = tree2.validate_mece()
    assert v['coverage_meaningful'] is True
    assert v['coverage_score'] == 1.0


def test_mcp_timeout_env_override_and_fallback(monkeypatch):
    monkeypatch.setenv('DRUX_MCP_INIT_TIMEOUT', '75')
    assert MC._env_seconds('DRUX_MCP_INIT_TIMEOUT', 30) == 75.0
    monkeypatch.setenv('DRUX_MCP_INIT_TIMEOUT', '0')
    assert MC._env_seconds('DRUX_MCP_INIT_TIMEOUT', 30) == 30.0
    monkeypatch.setenv('DRUX_MCP_INIT_TIMEOUT', 'abc')
    assert MC._env_seconds('DRUX_MCP_INIT_TIMEOUT', 30) == 30.0
    monkeypatch.delenv('DRUX_MCP_INIT_TIMEOUT', raising=False)
    assert MC._env_seconds('DRUX_MCP_INIT_TIMEOUT', 30) == 30.0
    monkeypatch.setenv('DRUX_MCP_PROBE_BUDGET', '60')
    assert PB._env_probe_budget() == 60.0
    monkeypatch.setenv('DRUX_MCP_PROBE_BUDGET', '-5')
    assert PB._env_probe_budget() == 45.0
    # 默认实例属性覆盖仍生效（既有测试兼容）
    client = MC.McpClient('stub')
    client.INIT_TIMEOUT = 1
    assert client.INIT_TIMEOUT == 1


def test_parse_summary_uses_last_summary_line_only():
    path = REPO / 'run_all_tests.py'
    spec = importlib.util.spec_from_file_location('run_all_tests_v6160', str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    out = (
        'some test stdout: 3 passed in 0.1s\n'
        '........................\n'
        '5 passed, 1 failed, 2 skipped in 9.5s\n'
    )
    assert mod.parse_summary(out) == (5, 1, 2)
