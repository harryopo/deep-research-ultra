"""v6.141.0 第二刀：--auto-facets 扇出（任务表 / 语言分配 / 截断 / 并发顺序 / 去重）。

判据都不是自己想的：任务表必须**确定性**（同样的计划与引擎链必得同样的任务序列），
因为"这次跑出来和上次不一样"会让复盘无从下手；语言分配来自仓库已有成文教训
（`--source-query` 帮助文本：跨语言按字面覆盖打分必然判成噪声）；
去重必须 URL 与标题两道，因为同一条内容在聚合页与原站是两个 URL。

这份测试全部走纯函数：不建注册表、不发请求。research.py 里那段接线跑一次就要
联网，接线正确性由真跑验证（见 CHANGELOG 的实测段）。
"""

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from fanout import (DEFAULT_QUERIES_PER_LEAF, HARD_CAP_FACTOR, MAX_CONCURRENCY,  # noqa: E402
                    Record, Task, build_tasks, coverage_matrix, dedupe,
                    language_fit, query_language, run_tasks, summarize_matrix)


class Q:
    def __init__(self, question, facets):
        self.question = question
        self.query_facets = facets


class P:
    def __init__(self, qs):
        self._qs = qs

    def get_all_questions(self):
        return list(self._qs)


def _facet(name, query):
    return {'facet': name, 'query': query, 'cures': 'x'}


def _plan(n_leaves=2, n_facets=2, zh=True):
    word = '稀疏注意力' if zh else 'sparse attention'
    return P([Q(f'叶子{i}：{word}', [_facet(f'f{j}', f'{word}-{j}')
                                     for j in range(n_facets)])
              for i in range(1, n_leaves + 1)])


# ---------- 语言分配 ----------

def test_query_language_detects_cjk_and_mixed():
    assert query_language('稀疏注意力') == 'zh'
    assert query_language('sparse attention') == 'en'
    # 中英夹算 zh：中文站能吃，英文库吃不动——保守取"能吃的那个"
    assert query_language('RAG 检索增强') == 'zh'
    assert query_language('') == 'en'


def test_language_fit_blocks_cross_language_both_ways():
    assert language_fit('arxiv', '稀疏注意力')[0] is False
    assert language_fit('baidu-serp', 'sparse attention')[0] is False
    assert language_fit('duckduckgo', 'sparse attention')[0] is True
    assert language_fit('duckduckgo', '稀疏注意力')[0] is True     # 通用引擎两边都能吃


def test_cross_language_pairs_are_skipped_and_counted():
    tp = build_tasks(_plan(), ['arxiv', 'duckduckgo'])
    assert tp.skipped_language, '中文查询词不该派给 arxiv，且要记账'
    assert all(t.engine != 'arxiv' for t in tp.tasks)


def test_explicit_sources_override_language_but_warn():
    """点名就是用户的决定，但代价他该知道。"""
    tp = build_tasks(_plan(), ['arxiv'], explicit_engines={'arxiv'})
    assert tp.tasks and tp.cross_language_by_source
    assert 'arxiv' in tp.cross_language_by_source[0]['why']


# ---------- 任务表确定性 ----------

def test_task_order_is_deterministic():
    a = build_tasks(_plan(), ['duckduckgo', 'bing-html'])
    b = build_tasks(_plan(), ['duckduckgo', 'bing-html'])
    assert [t.to_dict() for t in a.tasks] == [t.to_dict() for t in b.tasks]
    # 叶子顺序 → facet 顺序 → 引擎顺序
    assert [(t.leaf_id, t.facet, t.engine) for t in a.tasks[:2]] == [
        ('L1', 'f0', 'duckduckgo'), ('L1', 'f0', 'bing-html')]


def test_task_carries_facet_and_leaf_for_later_attribution():
    tp = build_tasks(_plan(n_leaves=1, n_facets=2), ['duckduckgo'])
    assert {(t.facet, t.leaf_id) for t in tp.tasks} == {('f0', 'L1'), ('f1', 'L1')}


# ---------- 额度与截断 ----------

def test_default_budget_is_leaves_times_coefficient():
    tp = build_tasks(_plan(n_leaves=3, n_facets=2), ['duckduckgo'])
    assert tp.budget == 3 * DEFAULT_QUERIES_PER_LEAF
    assert tp.hard_cap == tp.budget * HARD_CAP_FACTOR


def test_truncation_is_counted_not_silent():
    tp = build_tasks(_plan(n_leaves=3, n_facets=4), ['duckduckgo', 'bing-html'],
                     max_queries=5)
    assert len(tp.tasks) == 5
    assert tp.truncated == 3 * 4 * 2 - 5      # 24 - 5
    assert (tp.available, tp.limit) == (24, 5)


def test_truncation_spreads_across_leaves():
    """额度不够时不许把某个叶子一条不剩地饿死——那会让矩阵看起来"没资料"。"""
    tp = build_tasks(_plan(n_leaves=3, n_facets=2), ['duckduckgo'], max_queries=3)
    assert {t.leaf_id for t in tp.tasks} == {'L1', 'L2', 'L3'}


def test_unattempted_leaf_is_marked_not_silently_zero():
    tp = build_tasks(_plan(n_leaves=2, n_facets=2), ['duckduckgo'], max_queries=1)
    m = coverage_matrix([], leaves=tp.leaves)
    lines = summarize_matrix(m, questions=tp.leaf_questions)
    assert any('未执行' in ln for ln in lines)
    # 叶子表里必须是 L1/L2 这种 id，不能把整句问题当键——否则矩阵会出现两套键
    assert all(leaf.startswith('L') for leaf in tp.leaves)


def test_hard_cap_wins_over_a_greedy_max_queries():
    """--max-queries 再大也不许超过 5 倍——那已经不是"一次跑完扇出"，是烧额度。"""
    tp = build_tasks(_plan(n_leaves=1, n_facets=1), ['duckduckgo'], max_queries=999)
    assert len(tp.tasks) <= tp.hard_cap


# ---------- 执行 ----------

def _tasks(n=3):
    return [Task(leaf_id=f'L{i + 1}', leaf_question='q', facet='f0',
                 query=f'query{i}', engine='duckduckgo') for i in range(n)]


def test_run_tasks_keeps_task_order_under_concurrency():
    calls = []

    def search(t):
        calls.append(t.query)
        return [1, 2] if t.query.endswith('0') else []

    recs = run_tasks(_tasks(3), search, concurrency=4)
    assert [r.task.query for r in recs] == ['query0', 'query1', 'query2']
    assert [r.state for r in recs] == ['done', 'empty', 'empty']


def test_none_raise_and_empty_are_three_different_states():
    """三种情况分开记：没取到数据 ≠ 查了没有 ≠ 成功。"""
    def search(t):
        if t.query == 'query0':
            return None
        if t.query == 'query1':
            raise RuntimeError('boom')
        return []

    recs = run_tasks(_tasks(3), search, concurrency=1)
    assert [r.state for r in recs] == ['unavailable', 'unavailable', 'empty']
    assert 'boom' in recs[1].error


def test_stop_callback_marks_rest_skipped_not_dropped():
    """停下来时剩余任务必须留在表里：静默不跑会让覆盖率看起来是 0 命中。"""
    stopped = []

    def search(t):
        return [1]

    def on_rec(rec):
        if not stopped:
            stopped.append(1)
            return 'budget'
        return None

    recs = run_tasks(_tasks(3), search, concurrency=1, on_record=on_rec)
    assert recs[0].state == 'done'
    assert all(r.state == 'skipped' for r in recs[1:])
    assert len(recs) == 3


def test_concurrency_is_clamped():
    """硬上限 8：再高就不是并发，是把引擎同时打爆。"""
    recs = run_tasks(_tasks(2), lambda t: [], concurrency=999)
    assert len(recs) == 2 and MAX_CONCURRENCY == 8


# ---------- 覆盖率矩阵 ----------

def test_matrix_counts_hits_per_leaf_and_facet():
    recs = [
        Record(task=Task('L1', 'q', 'fact', 'a', 'ddg'), hits=3, state='done'),
        Record(task=Task('L1', 'q', 'fact', 'a', 'bing'), hits=0, state='empty'),
        Record(task=Task('L2', 'q', 'data', 'b', 'ddg'), hits=0, state='unavailable'),
    ]
    m = coverage_matrix(recs)
    assert m['L1']['fact'] == {'done': 1, 'empty': 1, 'unavailable': 0, 'hits': 3}
    # 没取到数据单独计：算进分母会把"引擎坏了"读成"这个 facet 没资料"
    assert m['L2']['data']['unavailable'] == 1 and m['L2']['data']['hits'] == 0
    line = summarize_matrix(m)[0]
    assert '合计 3' in line and '无数据' in summarize_matrix(m)[1]


# ---------- 去重 ----------

class R:
    def __init__(self, url, title):
        self.url, self.title = url, title


def test_dedupe_normalizes_url_and_title():
    items = [R('https://www.Example.com/a/?utm=x#f', '稀疏 注意力 综述'),
             R('http://example.com/a', '另一个标题'),        # 同 URL 归一后重复
             R('https://other.com/b', '稀疏注意力综述')]      # 同标题去标点空白后重复
    kept, dropped = dedupe(items)
    assert len(kept) == 1 and len(dropped) == 2


def test_dedupe_keeps_distinct_items():
    items = [R('https://a.com/1', 'A'), R('https://a.com/2', 'B')]
    kept, dropped = dedupe(items)
    assert len(kept) == 2 and dropped == []


def test_dedupe_does_not_strip_characters_from_titles():
    """标题只去标点与空白，不去字：去字会把"GPT-4 评测"和"GPT-5 评测"并成一条。"""
    items = [R('https://a.com/1', 'GPT-4 评测'), R('https://a.com/2', 'GPT-5 评测')]
    kept, _ = dedupe(items)
    assert len(kept) == 2


def test_dedupe_treats_space_variants_as_same_title():
    """中文标题里多一个空格不该让同一条内容数成两条——这是扇出最常见的重复形态。"""
    items = [R('https://a.com/1', '稀疏 注意力 综述'),
             R('https://b.com/2', '稀疏注意力综述')]
    kept, dropped = dedupe(items)
    assert len(kept) == 1 and len(dropped) == 1
