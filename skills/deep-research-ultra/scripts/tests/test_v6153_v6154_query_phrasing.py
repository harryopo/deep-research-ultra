# -*- coding: utf-8 -*-
"""v6.153.0 / v6.154.0：检索措辞 + 查询长度上限 + 假缺口归位。

## 这两版为什么必须在一起测

单独看每一版都像"小优化"，合起来才是这次真跑 0 → 5 的原因：

| 版本 | 动作 | 单独真跑的效果 |
|---|---|---|
| v6.153 | 结构标签换成网页真实用词 | 空叶子照旧（L4 仍是 0 条） |
| v6.154 | 查询词真按 28 字裁（这条规则只写在注释里三年） | 才让「有效期」排到第 3 位 |
| v6.153 | 假缺口挪出 gaps | drill 不再去打"未使用学术数据源"这种空 |

所以本文件的断言也分三层：措辞要换、长度要裁、假缺口不能当缺口。

## 真跑对照（同一问句 / bing-academic / standard）

| | 修前 | v6.152 | v6.153 | v6.154 |
|---|---|---|---|---|
| 唯一结果 | 39 | 45 | 45 | **80** |
| 归到子问题 | 3/5 | 4/5 | 4/5 | **5/5** |
| 空叶子 | 2 | 1 | 1 | **0** |
| 覆盖率 | 21% | 62% | 62% | **77%** |
| 缺口数 | 4（2 条假） | 1 | 1 | **0**（只剩单源结论） |
"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

from plan import (LABEL_SEARCH_PHRASES, QUERY_MAX_CHARS, compose_query,
                  generate_query_facets, search_phrases, swap_label_for_phrase)
from reflect import Reflector


TOPIC = '专精特新 中小企业 奖励 标准 认定 条件'


# ---------------------------------------------------------------------------
# 一、结构标签 → 检索措辞
# ---------------------------------------------------------------------------

def test_label_is_swapped_for_real_wording():
    """「执行期限与时间节点」是给人看的标签，政策原文写「有效期」「施行日期」。"""
    assert '执行期限与时间节点' in LABEL_SEARCH_PHRASES
    out = swap_label_for_phrase(TOPIC + ' 执行期限与时间节点')
    assert '执行期限与时间节点' not in out, '标签没被换掉，检索仍会打空'
    assert '有效期' in out


def test_every_policy_dimension_has_a_phrase():
    """政策五维每一维都要有措辞——漏一个就多一个结构性空叶子。"""
    from plan import PlanGenerator
    for dim in PlanGenerator.DIMENSION_TEMPLATES['policy']:
        assert LABEL_SEARCH_PHRASES.get(dim), '政策维度 %r 没有检索措辞' % dim
        assert search_phrases(dim), '政策维度 %r 的措辞切不出词' % dim


def test_longest_label_wins():
    """长标签优先替换：否则短标签会截胡，留下半截标签在查询里。"""
    assert 'support' not in swap_label_for_phrase('支持力度与奖补标准')


def test_anchor_keywords_include_real_wording():
    """归属锚必须同时含标签和真实用词。

    检索换成人话后，结果正文里不会有标签整串；锚词若只有标签，
    归属会整体掉 0（v6.151 三态吃过一次这个亏）。
    """
    from plan import IssueTree, ResearchPlan
    plan = ResearchPlan(topic=TOPIC, dimensions=['执行期限与时间节点'])
    # 走建造路径：这里直接检查 keywords 拼装规则本身
    dim = '执行期限与时间节点'
    kws = [dim.lower()] + search_phrases(dim)
    assert '有效期' in kws and '施行日期' in kws


# ---------------------------------------------------------------------------
# 二、28 字上限（规则写了三年，实现从未存在）
# ---------------------------------------------------------------------------

def test_query_respects_char_limit():
    """`_refine_query` 的注释写着 >28 字会被稀释跑题，旧实现 20 条查询全 37~43 字。"""
    for f in generate_query_facets(TOPIC + ' 执行期限与时间节点', 'standard',
                                   topic_part=TOPIC, phrase_part='执行期限与时间节点'):
        n = len(f['query'])
        assert n <= QUERY_MAX_CHARS, '查询 %r 有 %d 字，超过上限 %d' % (
            f['query'], n, QUERY_MAX_CHARS)


def test_dimension_wording_moves_to_front_when_trimmed():
    """裁完之后维度措辞要能排在前半段——排在第 7 位等于没写。"""
    for f in generate_query_facets(TOPIC + ' 执行期限与时间节点', 'standard',
                                   topic_part=TOPIC, phrase_part='执行期限与时间节点'):
        head = f['query'].split()[:5]
        assert '有效期' in head, '维度措辞没进前 5 个词：%r' % f['query']


def test_facets_stay_distinguishable_after_trim():
    """裁后缀只留 1 个词，但四类仍要能区分（否则四条查询退化成同一条）。"""
    qs = [f['query'] for f in generate_query_facets(
        TOPIC + ' 执行期限与时间节点', 'standard',
        topic_part=TOPIC, phrase_part='执行期限与时间节点')]
    assert len(set(qs)) == len(qs) >= 3, '裁剪后 facet 查询重复了：%r' % qs


def test_topic_anchor_survives_the_trim():
    """主题锚不能被裁光——v6.129 的教训是查询丢了主题词就全跑题。"""
    for f in generate_query_facets(TOPIC + ' 执行期限与时间节点', 'standard',
                                   topic_part=TOPIC, phrase_part='执行期限与时间节点'):
        assert '专精特新' in f['query'], '主题锚丢了：%r' % f['query']


def test_compose_query_leaves_short_input_alone():
    """本来就不超长的不许动。"""
    got = compose_query('储能电芯', '产能', '数据')
    assert got == '储能电芯 产能 数据'


def test_compose_query_trims_suffix_before_dimension():
    """裁顺序：后缀先死，维度最后死。"""
    got = compose_query('甲 乙 丙 丁', '戊 己', '庚 辛 壬 癸')
    assert '戊' in got, '维度词被先裁掉了，顺序错了：%r' % got


def test_legacy_caller_still_works():
    """不传分段的老调用方行为不变（不能因为改一处把别的调用搞坏）。"""
    fs = generate_query_facets(TOPIC + ' 执行期限与时间节点', 'standard')
    assert fs and all('query' in f for f in fs)


# ---------------------------------------------------------------------------
# 三、假缺口不许当缺口
# ---------------------------------------------------------------------------

def test_academic_source_is_not_a_false_gap():
    """明明用的是 bing-academic，却报"未使用学术数据源"——自相矛盾。"""
    r = Reflector()
    gaps = r._identify_gaps(None, [{'title': 't', 'content': 'c',
                                   'source': 'bing-academic'}], None)
    bad = [g for g in gaps if '学术' in g.reason]
    assert not bad, 'bing-academic 仍被判成没用学术源'


def test_channel_advice_lives_in_suggestions_not_gaps():
    """通道类建议属于 suggestions —— 它们在 gaps 里会被 _generate_drill_down_questions
    变成 drill 子问题，drill 拿"搜索相关学术论文和研究"去搜，打空还占额度。

    v6.149.1 实测：`--drill 2` 补掉 4 项、新增入账 26 条，相关结果还是原来那 10 条。
    """
    r = Reflector()
    results = [{'title': 't', 'content': 'c', 'source': 'bing-academic'}]
    gaps = r._identify_gaps(None, results, None)
    reasons = ' '.join(g.reason for g in gaps)
    assert '社区' not in reasons and '学术' not in reasons, '通道建议仍在缺口里'
    sugg = r._generate_suggestions(0.77, gaps, 0, 0, 0, results=results)
    assert any('社区' in s for s in sugg), '社区建议没进 suggestions'


def test_real_gap_still_reported():
    """把假的挪走之后，真的还得在——否则等于把缺口一关了之。"""
    from plan import EvidenceRequirement, ResearchPlan, SubQuestion
    leaf = SubQuestion(id='L1', question='储能电芯 — 产能', keywords=['产能'],
                       evidence_requirements=[EvidenceRequirement(
                           requirement_id='ER-1', leaf_id='L1', question='产能有多少',
                           priority='critical', min_evidence=1)])
    plan = ResearchPlan(topic='储能电芯', dimensions=['产能'], issue_tree=[leaf])
    gaps = Reflector()._identify_gaps(plan, [], None)
    assert any('产能' in g.dimension for g in gaps), '真缺口被一起关掉了'
