"""v6.141 `--sparse-tasks`：规则驱动的稀疏调度。

守四条规则（对应方案书 §2 收紧①，评分公式被明确砍掉）：
1. 每个叶子先保底一条——不许有叶子一条没打；
2. 剩余额度按缺口优先级（critical > important > optional）降序；
3. 补缺口时反例/一手源先于"再确认一遍基础面"；
4. 同一叶子同一 facet 最多换 N 个引擎，之后标 exhausted（而不是无限重试）。

四条都是**可离线钉住**的：不建注册表、不发请求、时间不进判据。
"""
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

from fanout import (FACET_KIND, MAX_ATTEMPTS_PER_FACET, facet_insensitivity,  # noqa: E402
                    schedule_tasks)


class _Leaf:
    def __init__(self, qid, question, facets, priority=None):
        self.id = qid
        self.question = question
        self.query_facets = [{'facet': f, 'query': q, 'cures': ''} for f, q in facets]
        self.evidence_requirements = (
            [type('R', (), {'priority': priority, 'required_source_role': 'any'})()]
            if priority else [])


class _Plan:
    def __init__(self, leaves):
        self.issue_tree = leaves

    def get_all_questions(self):
        return self.issue_tree


def _facets(prefix='问', n=3):
    names = ['fact', 'data', 'counter', 'primary', 'fresh', 'evaluation'][:n]
    return [(n_, f'{prefix} {n_}') for n_ in names]


def test_sparse_covers_every_leaf_first():
    plan = _Plan([_Leaf(f'q{i}', f'叶子{i}', _facets(f'叶子{i}')) for i in range(4)])
    tp = schedule_tasks(plan, ['bing-html'], max_queries=4)
    assert {t.leaf_id for t in tp.tasks} == {'L1', 'L2', 'L3', 'L4'}
    assert all(t.why.startswith('保底') for t in tp.tasks)
    assert len(tp.guarantee) == 4


def test_sparse_priority_orders_critical_leaves_first():
    plan = _Plan([
        _Leaf('q1', '低优先', _facets('低'), priority='optional'),
        _Leaf('q2', '高优先', _facets('高'), priority='critical'),
    ])
    tp = schedule_tasks(plan, ['bing-html'], max_queries=1)
    assert len(tp.tasks) == 1
    assert tp.tasks[0].leaf_question == '高优先'
    assert 'critical' in tp.tasks[0].why


def test_sparse_fill_prefers_counter_over_refact():
    """保底给了 fact 之后，补缺口的顺序必须先去打反例面。"""
    plan = _Plan([_Leaf('q1', '叶子', _facets('叶子', n=3))])
    tp = schedule_tasks(plan, ['e1', 'e2'], max_queries=3)
    facets = [t.facet for t in tp.tasks]
    assert facets[0] == 'fact'          # 保底先基础面
    assert facets[1] == 'counter'       # 其后先打反例
    assert tp.tasks[1].why == '补缺口'


def test_attempt_cap_marks_exhausted_not_silent():
    """同一叶子同一 facet 换引擎有上限；换满后必须留痕，不能无限重试也不能静默停。"""
    plan = _Plan([_Leaf('q1', '叶子', _facets('叶子'))])
    engines = [f'e{i}' for i in range(MAX_ATTEMPTS_PER_FACET + 2)]
    tp = schedule_tasks(plan, engines, max_queries=99)
    per_facet = {}
    for t in tp.tasks:
        per_facet[t.facet] = per_facet.get(t.facet, 0) + 1
    assert per_facet and all(n <= MAX_ATTEMPTS_PER_FACET for n in per_facet.values())
    assert tp.exhausted, '换满上限仍无进展必须留痕，不能静默停下'


def test_sparse_never_exceeds_budget():
    plan = _Plan([_Leaf(f'q{i}', f'叶子{i}', _facets(f'叶子{i}', n=6)) for i in range(3)])
    tp = schedule_tasks(plan, ['e1', 'e2', 'e3'], max_queries=5)
    assert len(tp.tasks) == 5
    assert tp.truncated == 0, '稀疏调度是规则判掉的，不是一刀切掉的截断'


def test_sparse_is_deterministic():
    plan = _Plan([_Leaf(f'q{i}', f'叶子{i}', _facets(f'叶子{i}')) for i in range(3)])
    a = schedule_tasks(plan, ['e1', 'e2'], max_queries=5)
    b = schedule_tasks(plan, ['e1', 'e2'], max_queries=5)
    assert [(t.leaf_id, t.facet, t.engine) for t in a.tasks] == \
           [(t.leaf_id, t.facet, t.engine) for t in b.tasks]


def test_sparse_respects_language_fit():
    plan = _Plan([_Leaf('q1', '叶子', [('fact', '稀疏注意力 机制')])])
    tp = schedule_tasks(plan, ['arxiv', 'bing-html'], max_queries=5)
    assert all(t.engine != 'arxiv' for t in tp.tasks)
    assert tp.skipped_language, '跨语言组合要被记下来，不能悄悄跳过'


def test_sparse_task_carries_kind_and_why():
    plan = _Plan([_Leaf('q1', '叶子', _facets('叶子'))])
    tp = schedule_tasks(plan, ['e1'], max_queries=2)
    for t in tp.tasks:
        assert t.kind == FACET_KIND.get(t.facet, 'keyword')
        assert t.why in ('补缺口',) or t.why.startswith('保底')


def test_empty_plan_yields_empty_table_without_crash():
    tp = schedule_tasks(_Plan([]), ['e1'], max_queries=3)
    assert tp.tasks == [] and tp.limit == 0


def test_no_engines_yields_empty_table():
    tp = schedule_tasks(_Plan([_Leaf('q1', '叶子', _facets('叶子'))]), [], max_queries=3)
    assert tp.tasks == []


# ---------- facet 不敏感检测（真跑实测：bing-html 对 fact / counter 返回同一批）----------

def test_identical_facet_results_are_reported():
    urls = {'L1': {'bing-html': {'fact': ['https://a.com/x', 'https://b.com/y'],
                                 'counter': ['https://a.com/x/', 'https://b.com/y?utm=1']}}}
    hits = facet_insensitivity({(leaf, eng): v for leaf, d in urls.items() for eng, v in d.items()})
    assert len(hits) == 1
    assert hits[0]['facets'] == ['fact', 'counter']
    assert hits[0]['unique_urls'] == 2


def test_different_facet_results_are_not_flagged():
    urls = {('L1', 'bing-html'): {'fact': ['https://a.com/x'],
                                  'counter': ['https://c.com/z']}}
    assert facet_insensitivity(urls) == []


def test_single_facet_is_never_flagged():
    """只有一个 facet 谈不上"不同 facet 返回同一批"，别误报。"""
    assert facet_insensitivity({('L1', 'e'): {'fact': ['https://a.com/x']}}) == []


def test_empty_results_are_ignored():
    """空结果不参与比较：两个 facet 都 0 条不是"不敏感"，是"没资料"。"""
    assert facet_insensitivity({('L1', 'e'): {'fact': [], 'counter': []}}) == []
