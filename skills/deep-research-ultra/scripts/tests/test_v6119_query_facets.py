"""v6.119.0：X-D18 按信息需求类型扇出查询词 + X-D20 算子进 primary 类。

旧工作线（2026-09-20 Side 会话 X-D16~D21）剩余最有价值的一条：广度此前只有一维
（子问题数），「换个问法再搜一次」这一维完全不存在。钉住 v6.15 设计验收表 8-12 条。
"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

from plan import (QUERY_FACETS, generate_query_facets, resolve_preset_key)


def test_each_subquestion_gets_3_to_5_typed_queries():
    """验收 8：每个子问题生成 3~5 条分类型查询（按档位定数）。"""
    for preset, want in (('quick', 3), ('standard', 4), ('deep', 5),
                         ('extreme', 5)):
        facets = generate_query_facets('RAG 最佳实践', preset)
        assert 3 <= len(facets) <= 5, f'{preset}: {len(facets)} 条'
        assert len(facets) == want, f'{preset} 应 {want} 条，实得 {len(facets)}'


def test_queries_are_typed_not_synonyms():
    """验收 9：查询词类型化不重复（各类型后缀互不相同——同义改写等于白搜）。"""
    facets = generate_query_facets('RAG 最佳实践', 'deep')
    queries = [f['query'] for f in facets]
    assert len(set(queries)) == len(queries), '查询词重复'
    kinds = [f['facet'] for f in facets]
    assert kinds == list(QUERY_FACETS.keys())[:len(kinds)], '类型顺序漂移'
    # counter 类必须含反方词（治"只搜到吹的"）
    counter = next(f for f in facets if f['facet'] == 'counter')
    assert any(w in counter['query'] for w in ('失败', '缺陷', '批评', '反例'))


def test_legacy_plan_without_query_facets_still_loads():
    """验收 10：旧 plan.json 无 query_facets 仍能反序列化（backfill 约束）。"""
    from plan import ResearchPlan
    legacy = {'topic': 't', 'goal': 'g', 'depth': 'standard',
              'issue_tree': [{'id': 'q1', 'question': '旧计划子问题',
                              'status': 'pending'}]}
    plan = ResearchPlan.from_dict(legacy)
    q = plan.get_all_questions()[0]
    assert q.query_facets == [], '旧计划 backfill 应为空列表'
    assert q.question == '旧计划子问题'


def test_primary_has_operators_others_do_not():
    """验收 11：primary 类查询含算子，其余类不含（X-D20 边界）。"""
    facets = generate_query_facets('RAG 最佳实践', 'extreme')
    for f in facets:
        has_op = ('site:' in f['query'] or 'filetype:' in f['query'])
        if f['facet'] == 'primary':
            assert has_op, 'primary 类应含 site:/filetype: 算子'
        else:
            assert not has_op, f'{f["facet"]} 类不应含算子（过度收窄）'


def test_single_query_at_most_one_operator():
    """验收 12：单条查询最多 1 个算子。"""
    for preset in ('quick', 'standard', 'deep', 'extreme'):
        for f in generate_query_facets('RAG 最佳实践', preset):
            n = sum(op in f['query'] for op in ('site:', 'filetype:', 'inurl:'))
            assert n <= 1, f'{f["query"]!r} 含 {n} 个算子'


def test_facet_count_respects_unknown_preset_fallback():
    """未知档位回退 standard 的 4 条（与 resolve_preset_key 的抛错口径分层——
    generate_query_facets 是纯函数，容错回退不抛）。"""
    facets = generate_query_facets('RAG 最佳实践', 'nonexistent')
    assert len(facets) == 4


def test_plan_only_receipt_shows_facets():
    """验收（文档）：--plan-only 回执能看到每个子问题的分类型查询词。"""
    import subprocess
    r = subprocess.run(
        [sys.executable, str(SCRIPTS / 'research.py'),
         'RAG 最佳实践', '--plan-only', '--effort', 'quick'],
        capture_output=True, text=True, encoding='utf-8', timeout=120)
    out = r.stdout + r.stderr
    # quick 档 3 条/子问题：[fact]/[data]/[counter] 应出现在回执
    assert '[fact]' in out and '[counter]' in out, \
        f'--plan-only 回执看不到分类型查询：{out[-400:]}'
