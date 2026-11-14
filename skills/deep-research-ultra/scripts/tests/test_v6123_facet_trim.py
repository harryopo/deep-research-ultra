"""v6.123.0：X-D18 扇出自动裁剪（内置维度关键词判断）+ 跨轮缓存持久化。

R4 实测：某些 facet 类查询在特定维度下是无效检索（trends 的 counter 类命中极少
增量、adoption 的 evaluation 类不需要），导致白花 token。本轮让
generate_query_facets 内置维度关键词裁剪——按 question 内容自动跳过不适用的 facet。

同时把 LRUCache 改为可持久化到磁盘（跨会话复用）——同主题跨轮的来源不必重搜。
"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

from plan import generate_query_facets


def test_trend_question_auto_skips_counter():
    facets = generate_query_facets('Agent 运维趋势 2027 预测', 'deep')
    kinds = [f['facet'] for f in facets]
    assert 'counter' not in kinds, '趋势判断不应含 counter（反方）——内置裁剪生效'


def test_frontier_question_auto_skips_fresh():
    facets = generate_query_facets('GitHub 开源项目 论文 盘点 前沿', 'deep')
    kinds = [f['facet'] for f in facets]
    assert 'fresh' not in kinds, '论文/项目盘点不应含 fresh（时效性）——内置裁剪生效'


def test_adoption_question_auto_skips_evaluation():
    facets = generate_query_facets('AIOps 落地 成本 部署', 'deep')
    kinds = [f['facet'] for f in facets]
    assert 'evaluation' not in kinds, '落地路径不应含 evaluation（评测方法论）——内置裁剪生效'


def test_no_keyword_gets_full_facets():
    facets = generate_query_facets('RAG 最佳实践', 'deep')
    assert len(facets) == 5, f'无裁剪触发时应全量 5 条，实得 {len(facets)}'


def test_skip_facets_param_still_works():
    facets = generate_query_facets('RAG 最佳实践', 'deep', skip_facets={'counter'})
    kinds = [f['facet'] for f in facets]
    assert 'counter' not in kinds, '显式 skip_facets 参数失效'


def test_quick_preset_still_3_after_trim():
    facets = generate_query_facets('趋势 2027 预测', 'quick')
    assert len(facets) == 3, f'quick 档裁剪后应仍 3 条，实得 {len(facets)}'
