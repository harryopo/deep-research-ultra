# -*- coding: utf-8 -*-
"""v6.158.0：归属层补「独立根源」一列 + 抓回来的正文进 provenance。

两个一直没接上的口子：

1. `provenance.body_of()` 只读 `content`（引擎摘要，80~100 字）。v6.148 抓回的
   页面正文存在 `body_text`，却从没进过近重复比对——比的一直是摘要。
2. `attribution.attribute()` 不知道 provenance：同一份内容被 11 个站转载就是
   11 条「不同结果」。现在并排多报一列**独立根源**（与
   `provenance.independent_roots` 同一把尺），条次照旧数条。

另：`cluster_roots` 加了「朴素 3-gram 包含度」预筛，把 difflib 那一步挪到闸后
（24 条唯一全文 3.77s → 0.18s）。判据不变，有逐对暴力版对照钉住。
"""
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import attribution as A                                  # noqa: E402
import provenance as PV                                  # noqa: E402
from attribution import attribute, apply_counts          # noqa: E402
from plan import ResearchPlan, SubQuestion               # noqa: E402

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


def _res(url='', title='', content='', relevance=80.0, body_text='', **kw) -> dict:
    d = {'url': url, 'title': title, 'content': content,
         'craap_score': {'relevance': relevance}}
    if body_text:
        d['body_text'] = body_text
    d.update(kw)
    return d


# ---------------------------------------------------------------------------
# A. 抓回来的正文要进 provenance（body_of 读 body_text）
# ---------------------------------------------------------------------------

def test_body_of_prefers_body_text_over_snippet():
    src = {'content': '摘要' * 60, 'body_text': BODY}
    assert PV.body_of(src) == BODY.strip(), 'body_text 要排在 content 前面'


def test_same_body_with_different_snippet_still_clusters():
    """摘要是两段完全不同的话，但正文同源 —— 只比摘要就并不到一起。"""
    a = {'url': 'https://a.example.com/1', 'title': 'T', 'content': '甲' * 100,
         'body_text': BODY}
    b = {'url': 'https://b.example.com/1', 'title': 'T', 'content': '乙' * 100,
         'body_text': BODY}
    st = PV.independent_roots([a, b])
    assert st['roots'] == 1, f'同一份正文应并成 1 个根源，实得 {st["roots"]}'
    assert st['confirmed_roots'] == 1, '必须是有正文比对支撑的（body_cluster）'


# ---------------------------------------------------------------------------
# B. 归属层的独立根源一列
# ---------------------------------------------------------------------------

def test_three_copies_of_one_article_count_as_one_root():
    """核心用例：3 条同正文、不同站点 → 3 条相关，但只有 1 个独立根源。"""
    plan = _plan()
    rs = [_res(url=f'https://site{i}.example.com/p{i}', body_text=BODY)
          for i in range(3)]
    att = attribute(plan, rs, min_relevance=50)
    c = att.per_leaf['L1']
    assert c.relevant_count == 3, f'条次应照旧数 3，实得 {c.relevant_count}'
    assert c.root_count == 1, f'3 份同正文只算 1 个独立根源，实得 {c.root_count}'
    assert att.unique_relevant == 3
    assert att.unique_roots == 1


def test_two_agencies_are_two_roots():
    """北京市科委与广东省科技厅是两份独立来源（v6.157.2 的 eTLD+1 口径）。"""
    plan = _plan()
    a = _res(url='https://kjj.beijing.gov.cn/a.html', body_text='北京市的' + BODY)
    b = _res(url='https://kjj.gd.gov.cn/b.html', body_text=BODY_GD)
    att = attribute(plan, [a, b], min_relevance=50)
    c = att.per_leaf['L1']
    assert c.relevant_count == 2
    assert c.root_count == 2, f'两个机关应算 2 个独立根源，实得 {c.root_count}'


def test_derivative_root_is_not_an_independent_root():
    """全是 aggregator 的根源不算独立证据（与 independent_roots 同口径）。"""
    plan = _plan()
    # 注意别在正文里写「转载/来源：」——那会命中 declared_origin → role 变 syndicated，
    # 走的是「并入所报出处根源」另一条路（见 provenance._DERIVATION_DECL）。
    a = _res(url='https://www.sohu.com/a/1', body_text='搜狐号甲：' + BODY)
    b = _res(url='https://www.sohu.com/a/2', body_text='搜狐号乙：' + BODY_GD)
    att = attribute(plan, [a, b], min_relevance=50)
    c = att.per_leaf['L1']
    assert c.relevant_count >= 1, '相关条次照数'
    assert c.root_count == 0, f'派生角色占满的根源不计，实得 {c.root_count}'
    assert att.unique_roots == 0


def test_aggregator_beside_origin_counts_only_the_origin():
    plan = _plan()
    gov = _res(url='https://www.most.gov.cn/x.html', body_text=BODY)
    sohu = _res(url='https://www.sohu.com/a/9', body_text='搜狐号丙：' + BODY_GD)
    att = attribute(plan, [gov, sohu], min_relevance=50)
    assert att.per_leaf['L1'].root_count == 1


def test_unique_roots_matches_provenance_same_ruler():
    """同一把尺：attribution.unique_roots 与 provenance.independent_roots 相等。"""
    plan = _plan()
    rs = [_res(url='https://kjj.beijing.gov.cn/a.html', body_text=BODY),
          _res(url='https://kjj.gd.gov.cn/b.html', body_text=BODY_GD),
          _res(url='https://www.sohu.com/a/1', body_text='搜狐号丁：' + BODY)]
    att = attribute(plan, rs, min_relevance=50)
    assert att.unique_roots == PV.independent_roots(rs)['roots']


def test_no_url_means_unknown_not_zero():
    """没有 URL 就判不了 —— 留 None，不许编 0（「没判」≠「零个根源」）。"""
    plan = _plan()
    att = attribute(plan, [_res(content='认定条件 说明', body_text=BODY)],
                    min_relevance=50)
    assert att.per_leaf['L1'].relevant_count == 1
    assert att.per_leaf['L1'].root_count is None
    assert att.unique_roots is None
    assert '独立根源' not in att.summary_line()


def test_summary_line_reports_independent_roots():
    plan = _plan()
    rs = [_res(url=f'https://site{i}.example.com/p{i}', body_text=BODY)
          for i in range(3)]
    line = attribute(plan, rs, min_relevance=50).summary_line()
    assert '独立根源 1 个' in line, line


def test_to_dict_carries_root_fields():
    plan = _plan()
    att = attribute(plan, [_res(url='https://kjj.beijing.gov.cn/a.html',
                                body_text=BODY)], min_relevance=50)
    d = att.to_dict()
    assert 'unique_roots' in d
    assert all('root_count' in x for x in d['leaves'])


def test_apply_counts_writes_root_count_to_leaf():
    plan = _plan()
    rs = [_res(url=f'https://site{i}.example.com/p{i}', body_text=BODY)
          for i in range(3)]
    att = attribute(plan, rs, min_relevance=50)
    apply_counts(plan, att)
    l1 = plan.issue_tree[0]
    assert l1.relevant_count == 3
    assert l1.root_count == 1


# ---------------------------------------------------------------------------
# C. 预筛不改变判据（逐对暴力版对照）
# ---------------------------------------------------------------------------

def _bruteforce_groups(bodies):
    n = len(bodies)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(n):
        for j in range(i + 1, n):
            if PV.same_root_text(bodies[i], bodies[j], PV.ROOT_SIMILARITY):
                ri, rj = find(i), find(j)
                if ri != rj:
                    parent[max(ri, rj)] = min(ri, rj)
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return sorted(sorted(v) for v in groups.values())


def _corpus():
    base = ('某省工业和信息化厅发布专精特新中小企业认定办法，明确认定条件、申报流程与奖补标准。'
            '企业须在本省注册登记满两年，上年度研发费用总额占营业收入比重不低于百分之三。' * 4)
    intro = '编者按：本文整理自公开文件，仅供学习参考。' + base
    other = ('农业农村部部署秋粮收购工作，要求各地做好仓储与运输保障，'
             '完善收购资金供应机制，确保农民售粮渠道畅通无阻。' * 4)
    en = ('The quick brown fox jumps over the lazy dog near the river bank every morning. ' * 6)
    en2 = en + ' Additional trailing sentence with extra words appended at the end.'
    return [base, base, intro, other, en, en2]


def test_cluster_roots_matches_bruteforce_pairwise():
    bodies = _corpus()
    got = sorted(sorted(g) for g in PV.cluster_roots([{'content': b} for b in bodies]))
    want = _bruteforce_groups(bodies)
    assert got == want, f'预筛改了判据：{got} != {want}'


def test_english_prefix_pair_still_clusters():
    """朴素字符 3-gram 的闸不能把英文的 verbatim 命中误筛掉。"""
    bodies = _corpus()
    en_groups = PV.cluster_roots([{'content': bodies[4]}, {'content': bodies[5]}])
    assert en_groups == [[0, 1]], f'英文前缀对没并到一起：{en_groups}'