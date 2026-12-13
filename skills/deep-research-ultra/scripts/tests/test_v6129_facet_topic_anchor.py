# -*- coding: utf-8 -*-
"""v6.129：facet 查询词必须带主题锚（R5 基准缺陷修复）。

R5 实跑发现：自动树的 facet 查询词只拼维度名（"现状与主要玩家 原理 是什么
机制"），检索词丢主题词全跑题——游戏 ELO/生态环境/技术路线定义；--export-commands
照抄执行即失焦。修复：generate_plan 骨架分支传 f'{topic} {dim}'。
"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

from plan import PlanGenerator, generate_query_facets

TOPIC = 'Linux 运维与 Agent 时代运维智能化'


def _skeleton_facets(topic, depth='standard'):
    gen = PlanGenerator()
    plan = gen.generate_plan(topic, depth=depth)
    return [f for q in plan.get_all_questions() for f in q.query_facets]


def test_skeleton_facet_queries_carry_topic_anchor():
    """骨架分支生成的每条 facet 查询词必须含主题词（防失焦复发）。"""
    facets = _skeleton_facets(TOPIC)
    assert facets, '骨架分支应生成 query_facets'
    for f in facets:
        assert '运维' in f['query'], f'查询词丢主题锚: {f["query"]!r}'


def test_skeleton_facet_queries_contain_dimension_word():
    """查询词 = 主题 + 维度 + 类型后缀，维度词也必须在场。"""
    facets = _skeleton_facets(TOPIC)
    joined = ' '.join(f['query'] for f in facets)
    assert '现状' in joined or '技术路线' in joined, '维度词丢失'


def test_direct_call_still_uses_given_question():
    """直接调 generate_query_facets 不受影响（调用方自带完整语义时行为不变）。"""
    facets = generate_query_facets('RAG 最佳实践', 'standard')
    assert facets[0]['query'].startswith('RAG 最佳实践 '), '直接调用应保留传入 question'
