# -*- coding: utf-8 -*-
"""v6.151.0：归属三态——无关 / 主题相关但分不出叶子 / 归到某叶子。

这个文件的起因是一个**看起来很怪的现象**：同一问句跑出来，10 条结果全部落进
第一个叶子，另外 4 个叶子零证据。

原因在 `leaf_anchors`：注释早就写着「主题词（topic）本身要被剔掉：它对每个叶子
都命中，命中数会变成常数，等于没有区分力」，但代码只剔了**整串** topic。叶子
question 是 `{topic} — {维度}`，切分后「专精特新」「中小企业」「奖励」「标准」
「认定」「条件」六个词在每个叶子里都保留着，于是每条结果对每个叶子都命中 4~6 个，
`len(hits) > len(matched)` 严格大于 → 第一个叶子通吃。

修法不是"把词剔掉"就完事：fanout 关着时检索只发主题查询，结果标题里**不可能**
出现维度词，剔掉共享词后这些结果会全部变成 unattributed，覆盖率归零——那是把
沉默的错换成响亮的空。所以要有第三态 `topic_only`：主题相关、但分不出是哪个
子问题。它不关闭任何缺口（没落进任何叶子，硬算就是编），但必须在输出里说出来。
"""

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

from attribution import (Attribution, apply_counts, attribute,  # noqa: E402
                         leaf_anchors, topic_anchors)
from plan import ResearchPlan, SubQuestion                       # noqa: E402

TOPIC = '专精特新 中小企业 奖励 标准 认定 条件'
Q1 = f'{TOPIC} — 适用对象与认定条件'
Q2 = f'{TOPIC} — 支持力度与奖补标准'


def _two_leaves() -> ResearchPlan:
    return ResearchPlan(
        topic=TOPIC, dimensions=['适用对象与认定条件', '支持力度与奖补标准'],
        issue_tree=[
            SubQuestion(id='L1', question=Q1, keywords=['适用对象与认定条件']),
            SubQuestion(id='L2', question=Q2, keywords=['支持力度与奖补标准']),
        ])


def _res(title: str, content: str = '', relevance: float = 80.0,
         query: str = '') -> dict:
    return {
        'title': title,
        'content': content,
        'query': query,
        'craap_score': {'relevance': relevance},
    }


# ---------------------------------------------------------------------------
# 一、主题词不许参与叶子竞争（这一版的起因）
# ---------------------------------------------------------------------------

def test_shared_topic_words_are_not_leaf_anchors():
    """主题词切出来的每个片段都不许留在叶子的区分性锚词里。

    只剔整串 topic 是不够的：`{topic} — {维度}` 里 topic 被空格切成六个词，
    那六个词对每个叶子都命中，命中数变成常数。
    """
    leaf = SubQuestion(id='L1', question=Q1, keywords=['适用对象与认定条件'])
    anchors = leaf_anchors(leaf, TOPIC)
    for shared in ['专精特新', '中小企业', '奖励', '标准', '认定', '条件']:
        assert shared not in anchors, f'主题词 {shared} 不该留在区分性锚词里：{anchors}'
    assert '适用对象与认定条件' in anchors, anchors


def test_topic_anchors_returns_shared_words():
    """主题词由 `topic_anchors()` 单独管，供"与主题有关吗"这一问使用。"""
    shared = topic_anchors(TOPIC)
    assert '专精特新' in shared and '条件' in shared
    assert topic_anchors('') == []


def test_first_leaf_no_longer_eats_everything():
    """修前这条会失败：两个叶子共享全部主题词，结果全落进 L1。

    现在结果只带主题词、不带任何维度词 → 两个叶子都不该收到它。
    """
    plan = _two_leaves()
    results = [_res('2026年专精特新中小企业认定标准', '专精特新 中小企业 认定 标准')]
    att = attribute(plan, results, min_relevance=50)
    assert att.per_leaf['L1'].retrieved_count == 0, '主题词不许把结果拽进第一个叶子'
    assert att.per_leaf['L2'].retrieved_count == 0
    assert att.topic_only == 1, '它与主题有关，只是分不出叶子 → 计入 topic_only'
    assert att.unattributed == 0, '不许把它当"无关"扔掉'


# ---------------------------------------------------------------------------
# 二、三态各自的判据
# ---------------------------------------------------------------------------

def test_specific_anchor_routes_to_the_right_leaf():
    """带维度词面的结果要落到**对的那个**叶子，不是第一个。"""
    plan = _two_leaves()
    results = [_res('奖补标准一览：专精特新支持力度与奖补标准', '支持力度与奖补标准')]
    att = attribute(plan, results, min_relevance=50)
    assert att.per_leaf['L2'].retrieved_count == 1, '应落到 L2（奖补标准）'
    assert att.per_leaf['L1'].retrieved_count == 0
    assert att.topic_only == 0


def test_off_topic_result_is_unattributed_not_topic_only():
    """连主题词都不沾的结果，是"无关"，不许混进 topic_only。"""
    plan = _two_leaves()
    att = attribute(plan, [_res('今天天气不错', '适合出行')], min_relevance=50)
    assert att.unattributed == 1
    assert att.topic_only == 0


def test_query_signal_still_wins_without_any_anchor():
    """结果自带 query 命中叶子查询集时，仍走强信号——三态没破坏这条。"""
    plan = _two_leaves()
    att = attribute(plan, [_res('Annual Report', 'whatever', query=Q2)],
                    min_relevance=50)
    assert att.per_leaf['L2'].retrieved_count == 1
    assert att.topic_only == 0


# ---------------------------------------------------------------------------
# 三、topic_only 不关闭缺口，但必须被说出来
# ---------------------------------------------------------------------------

def test_topic_only_does_not_close_any_gap():
    """"分不出叶子"不能拿去填任何一个叶子的缺口——那就是编。"""
    plan = _two_leaves()
    results = [_res(f'专精特新中小企业认定标准 {i}', '认定 标准') for i in range(5)]
    att = attribute(plan, results, min_relevance=50)
    assert att.topic_only == 5
    gaps = apply_counts(plan, att)
    assert set(gaps) == {'L1', 'L2'}, f'两个叶子都还没证据，实得 {gaps}'


def test_summary_line_explains_topic_only_and_points_at_the_fix():
    """输出里必须解释"为什么有主题相关的结果却覆盖率是 0"，并给出下一步。

    不解释的话，用户看到覆盖率 0 会以为搜不到；真相是搜到了、只是没按子问题去搜。
    """
    plan = _two_leaves()
    att = attribute(plan, [_res('专精特新中小企业认定标准', '认定 标准')],
                    min_relevance=50)
    line = att.summary_line()
    assert '分不出' in line, line
    assert '--auto-facets' in line, f'要指向可执行的下一步：{line}'


def test_summary_line_stays_quiet_when_nothing_is_topic_only():
    """没有第三态时不许往摘要里加噪音。"""
    plan = _two_leaves()
    att = attribute(plan, [_res('今天天气不错')], min_relevance=50)
    assert '分不出' not in att.summary_line()


def test_topic_only_is_serialized():
    """字段要进 JSON——诊断靠它，藏着就等于没测。"""
    assert 'topic_only' in Attribution().to_dict()
