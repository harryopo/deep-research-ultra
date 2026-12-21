# -*- coding: utf-8 -*-
"""v6.158.5：同源复述（派生根源的回声）不再关闭缺口 + 回声条次单列。

v6.158.0 把「独立根源」摆到了 relevant_count 旁边，但缺口判据仍然只看
relevant_count：sohu / 知乎 / 头条这类聚合站的一堆同题稿在 relevant_count 里
是十几条，独立根源增量是 0。本版把**全是派生根源回声**的叶子判成缺口，并把
回声条次单列（LeafCounts.derivative_relevant_count / summary 明说）。

边界照旧：
- 回声只认 provenance 判出来的派生根源（roles ⊆ {commentary, aggregator}）；
- 没有 URL（root_count is None）时判不了 —— 仍按 relevant_count 判，不许当回声扣分；
- relevant_count 本身不动（条次是检索过程事实）。
"""
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

from attribution import attribute, apply_counts            # noqa: E402
from plan import (EvidenceRequirement, ResearchPlan,       # noqa: E402
                  SubQuestion, fulfill_requirement)
from reflect import Reflector                              # noqa: E402

TOPIC = '专精特新 中小企业 奖励 标准 认定 条件'
Q1 = f'{TOPIC} — 适用对象与认定条件'
Q2 = f'{TOPIC} — 支持力度与奖补标准'
Q3 = f'{TOPIC} — 申报流程与所需材料'

BODY = ('这份文件写明了认定条件：在京注册满两年，上年度研发投入不低于五百万元。'
        '同时要求企业主营业务收入占营业收入比重不低于百分之七十。' * 2)
BODY_GD = ('广东省认定条件：在本省注册满一年，研发费用总额不低于二百万元，'
           '科技人员占比不低于百分之十。' * 3)


def _plan() -> ResearchPlan:
    return ResearchPlan(
        topic=TOPIC,
        dimensions=['适用对象与认定条件', '支持力度与奖补标准', '申报流程与所需材料'],
        issue_tree=[
            SubQuestion(id='L1', question=Q1, keywords=['认定条件']),
            SubQuestion(id='L2', question=Q2, keywords=['奖补标准']),
            SubQuestion(id='L3', question=Q3, keywords=['申报材料']),
        ])


def _plan1() -> ResearchPlan:
    """单叶计划：只让 L1 有结果时，缺口清单不会被 L2/L3 的空叶子淹没。"""
    return ResearchPlan(
        topic=TOPIC, dimensions=[],
        issue_tree=[SubQuestion(id='L1', question=Q1, keywords=['认定条件'])])


def _res(url='', title='', content='', relevance=80.0, body_text='', **kw) -> dict:
    d = {'url': url, 'title': title, 'content': content,
         'craap_score': {'relevance': relevance}}
    if body_text:
        d['body_text'] = body_text
    d.update(kw)
    return d


def _sohu(i, body=BODY, title='专精特新认定条件解读'):
    # 注意：正文里别写「转载/来源：」——那会命中 declared_origin → role 变 syndicated
    #（走「并入所报出处根源」另一条路，不是 aggregator 派生根源）。
    return _res(url=f'https://www.sohu.com/a/{i}', title=title,
                content='认定条件', body_text=f'搜狐号{i}：' + body)


# ---------------------------------------------------------------------------
# 一、缺口判据：全是回声 → 不能关闭缺口
# ---------------------------------------------------------------------------

def test_echo_only_leaf_stays_a_gap():
    """两条相关、两条都是派生根源（sohu 聚合）→ relevant_count=2 但独立根源 0。"""
    plan = _plan1()
    att = attribute(plan, [_sohu(1), _sohu(2, BODY_GD)], min_relevance=50)
    c = att.per_leaf['L1']
    assert c.relevant_count == 2, '条次照数（检索过程事实）'
    assert c.root_count == 0, '派生根源不计独立根源'
    assert c.derivative_relevant_count == 2, f'回声条次应为 2，实得 {c.derivative_relevant_count}'
    assert apply_counts(plan, att) == ['L1'], '全是派生根源的回声，不许关缺口'


def test_origin_beside_echo_closes_the_gap():
    """一条机关原文 + 一条聚合稿：有独立根源，缺口关闭；回声仍要如实标出。"""
    plan = _plan1()
    gov = _res(url='https://www.miit.gov.cn/x.html', title='专精特新认定条件',
               content='认定条件', body_text=BODY)
    att = attribute(plan, [gov, _sohu(9, BODY_GD)], min_relevance=50)
    c = att.per_leaf['L1']
    assert c.relevant_count == 2
    assert c.root_count == 1, f'只有机关原文算独立根源，实得 {c.root_count}'
    assert c.derivative_relevant_count == 1
    assert apply_counts(plan, att) == [], '有一条独立根源就不算缺口'


def test_same_body_copies_are_one_root_not_echo():
    """同正文三站（非派生角色）→ 1 个独立根源、0 条回声、缺口关闭。"""
    plan = _plan1()
    rs = [_res(url=f'https://site{i}.example.com/p{i}', title='专精特新认定条件',
               content='认定条件', body_text=BODY) for i in range(3)]
    att = attribute(plan, rs, min_relevance=50)
    c = att.per_leaf['L1']
    assert c.root_count == 1
    assert c.derivative_relevant_count == 0
    assert apply_counts(plan, att) == []


def test_without_url_it_is_unknown_not_echo():
    """没有 URL → 根源身份判不了（root_count=None）→ 照旧按 relevant_count 判。

    「判不了」≠「零个独立根源」，更不许当成回声扣分（v6.62「没查过 ≠ 查过了没有问题」）。
    """
    plan = _plan1()
    rs = [_res(title='专精特新认定条件', content='认定条件', relevance=80.0)]
    att = attribute(plan, rs, min_relevance=50)
    c = att.per_leaf['L1']
    assert c.relevant_count == 1
    assert c.root_count is None
    assert c.derivative_relevant_count == 0
    assert apply_counts(plan, att) == [], '判不了就照旧，不许扣成缺口'


# ---------------------------------------------------------------------------
# 二、需求状态（plan.fulfill_requirement）也认回声
# ---------------------------------------------------------------------------

def test_fulfill_echo_only_is_partially():
    req = EvidenceRequirement(requirement_id='ER-x', leaf_id='L1',
                              fulfillment_rule='has_relevant_evidence')
    assert fulfill_requirement(req, retrieved=3, relevant=3, derivative=3) == 'partially', \
        '全是回声：有相关条次但不算满足'
    assert fulfill_requirement(req, retrieved=3, relevant=3, derivative=2) == 'resolved', \
        '只要有一条非回声就是满足'
    assert fulfill_requirement(req, retrieved=3, relevant=3) == 'resolved', \
        '默认 derivative=0，不改旧行为'


def test_requirement_statuses_reads_leaf_derivative_count():
    leaf = SubQuestion(id='L1', question='认定条件')
    leaf.retrieved_count = 3
    leaf.relevant_count = 3
    leaf.derivative_relevant_count = 3
    assert leaf.requirement_statuses()['ER-L1-1'] == 'partially'


def test_apply_counts_writes_derivative_count_to_leaf():
    plan = _plan1()
    att = attribute(plan, [_sohu(1), _sohu(2, BODY_GD)], min_relevance=50)
    apply_counts(plan, att)
    leaf = plan.issue_tree[0]
    assert leaf.derivative_relevant_count == 2
    assert leaf.relevant_count == 2


# ---------------------------------------------------------------------------
# 三、reflect 侧：缺口理由要说「全是派生根源的回声」
# ---------------------------------------------------------------------------

def test_reflect_reports_echo_only_leaf():
    plan = _plan1()
    rs = [_sohu(1), _sohu(2, BODY_GD)]
    att = attribute(plan, rs, min_relevance=50)
    apply_counts(plan, att)
    gaps = Reflector(max_rounds=1)._identify_gaps(plan, rs, None)
    leaf_gaps = [g for g in gaps if g.dimension == Q1]
    assert leaf_gaps, '全是回声的叶子必须报缺口'
    reason = leaf_gaps[0].reason
    assert '派生根源' in reason and '回声' in reason, reason
    # 有独立根源的对照叶子不被报缺口（L3 没结果本来就缺，这里看 L2 没被牵连即可）
    assert not [g for g in gaps if g.dimension == Q2]


def test_reflect_does_not_report_gap_when_origin_present():
    plan = _plan1()
    gov = _res(url='https://www.miit.gov.cn/x.html', title='专精特新认定条件',
               content='认定条件', body_text=BODY)
    rs = [gov, _sohu(9, BODY_GD)]
    att = attribute(plan, rs, min_relevance=50)
    apply_counts(plan, att)
    gaps = Reflector(max_rounds=1)._identify_gaps(plan, rs, None)
    assert not [g for g in gaps if g.dimension == Q1], '有独立根源不该报缺口'


# ---------------------------------------------------------------------------
# 四、回声条次可见：summary 与 to_dict
# ---------------------------------------------------------------------------

def test_summary_line_names_the_echo_share():
    plan = _plan1()
    att = attribute(plan, [_sohu(1), _sohu(2, BODY_GD)], min_relevance=50)
    line = att.summary_line()
    assert '独立根源 0 个' in line, line
    assert '派生根源' in line and '2 条' in line, f'summary 要明说回声条数：{line}'


def test_to_dict_carries_derivative_fields():
    plan = _plan1()
    att = attribute(plan, [_sohu(1)], min_relevance=50)
    d = att.to_dict()
    assert d['derivative_relevant_count'] == 1
    assert all('derivative_relevant_count' in x for x in d['leaves'])


def test_derivative_count_is_per_leaf_times():
    """一条回声同时归两个叶子 → 两个叶子的回声条次各 +1；Attribution 层去重只算 1。"""
    plan = _plan()
    rs = [_res(url='https://www.sohu.com/a/7', title='专精特新认定条件与奖补标准',
               content='认定条件 奖补标准', body_text='搜狐号：' + BODY)]
    att = attribute(plan, rs, min_relevance=50)
    assert att.per_leaf['L1'].derivative_relevant_count == 1
    assert att.per_leaf['L2'].derivative_relevant_count == 1
    assert att.derivative_relevant_count == 1, '去重后只有一条相关结果'