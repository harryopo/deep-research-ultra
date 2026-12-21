"""v6.142：缺口回填（drill）的门。

这一版要钉的不是"能跑"，而是三件容易被后续改动悄悄破坏的事：
1. **缺口判据只认账本真值**：A/B/C 三类各一条正例 + 各一条反例（不该报的不报）。
2. **清单与任务表确定性**：同一份输入两次必须给出同一份缺口/同一批发查询，
   否则"这一轮补了哪些"永远无法复算。
3. **停因优先级写死**：缺口关了 / 轮次到顶 / 没新查询 / 边际归零，四者撞车时
   报出的是哪一个，两个人读同一份状态必须读出同一个答案。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import drill  # noqa: E402


def _leaf(lid: str, q: str = '主题') -> dict:
    return {'leaf_id': lid, 'question': q}


def _claim(cid: str, text: str = '某条论断', status: str = 'pending',
           domains=('a.com',), urls=()) -> dict:
    return {'id': cid, 'text': text, 'status': status,
            'domains': list(domains), 'urls': list(urls)}


class _Res:
    """最小搜索结果：只带 url / leaf_id（detect_gaps 只用这两个字段）。"""

    def __init__(self, url: str, leaf_id: str = ''):
        self.url = url
        self.leaf_id = leaf_id


# ---------- 1. A 未探索 ----------

def test_a_unexplored_is_reported_when_leaf_has_no_claim():
    leaves = [_leaf('L1'), _leaf('L2')]
    results = [_Res('https://a.com/x', 'L1'), _Res('https://a.com/y', 'L2')]
    claims = [_claim('c1', urls=['https://a.com/x'])]
    gaps = drill.detect_gaps(leaves, claims, results)
    a = [g for g in gaps if g.kind == drill.GAP_UNEXPLORED]
    assert [g.subject for g in a] == ['L2'], a
    assert a[0].facet == 'primary', 'A 类必须打 primary（一手文档），不许退成 fact'


def test_a_not_reported_when_each_leaf_has_a_claim():
    leaves = [_leaf('L1'), _leaf('L2')]
    results = [_Res('https://a.com/x', 'L1'), _Res('https://b.com/y', 'L2')]
    claims = [_claim('c1', domains=('a.com', 'b.com'), urls=['https://a.com/x']),
              _claim('c2', domains=('c.com', 'd.com'), urls=['https://b.com/y'])]
    gaps = drill.detect_gaps(leaves, claims, results)
    assert not [g for g in gaps if g.kind == drill.GAP_UNEXPLORED]


# ---------- 2. B 证据不足 ----------

def test_b_thin_evidence_when_only_one_registered_domain():
    gaps = drill.detect_gaps([_leaf('L1')], [_claim('c1', domains=('a.com',), status='pending')])
    b = [g for g in gaps if g.kind == drill.GAP_THIN]
    assert len(b) == 1 and b[0].subject == 'c1'
    assert b[0].facet == 'counter', 'B 类必须打 counter：单源最怕对面没人找过'


def test_b_not_reported_with_two_domains_or_zero_domains():
    leaves = [_leaf('L1')]
    two = [_claim('c1', domains=('a.com', 'b.com'))]
    assert not [g for g in drill.detect_gaps(leaves, two) if g.kind == drill.GAP_THIN]
    # 0 个域：不是"单源"，是"没有可追溯来源"，不该混进 B 类去补第二源
    zero = [_claim('c2', domains=())]
    assert not [g for g in drill.detect_gaps(leaves, zero) if g.kind == drill.GAP_THIN]


# ---------- 3. C 矛盾未决 ----------

def test_c_conflict_reported():
    gaps = drill.detect_gaps([_leaf('L1')],
                             [_claim('c9', status='conflict', domains=('a.com', 'b.com'))])
    c = [g for g in gaps if g.kind == drill.GAP_CONFLICT]
    assert len(c) == 1 and c[0].subject == 'c9'
    assert c[0].facet == 'primary', 'C 类要回原文裁决，所以是 primary'


def test_c_not_reported_for_pending():
    gaps = drill.detect_gaps([_leaf('L1')],
                             [_claim('c9', status='pending', domains=('a.com', 'b.com'))])
    assert not [g for g in gaps if g.kind == drill.GAP_CONFLICT]


# ---------- 4. 确定性 ----------

def test_gap_order_is_deterministic():
    leaves = [_leaf('L1'), _leaf('L2')]
    claims = [_claim('c1', domains=('a.com',)), _claim('c2', status='conflict',
                                                      domains=('a.com', 'b.com'))]
    first = [g.to_dict() for g in drill.detect_gaps(leaves, claims)]
    second = [g.to_dict() for g in drill.detect_gaps(leaves, claims)]
    assert first == second
    kinds = [g['kind'] for g in first]
    assert kinds == [drill.GAP_UNEXPLORED, drill.GAP_UNEXPLORED,
                     drill.GAP_THIN, drill.GAP_CONFLICT], kinds


def test_url_leaf_map_keeps_every_leaf_that_hit_the_url():
    # 同一 URL 被两个叶子命中：两个叶子都算"有证据"，否则会被判成假缺口
    m = drill.url_leaf_map([_Res('https://A.com/x/', 'L2'), _Res('https://a.com/x', 'L1')])
    assert m == {'https://a.com/x': ['L2', 'L1']}, m


def test_url_leaf_map_reads_merged_leaf_ids():
    r = _Res('https://a.com/x', 'L1')
    r.leaf_ids = ['L1', 'L3']
    assert drill.url_leaf_map([r]) == {'https://a.com/x': ['L1', 'L3']}


# ---------- 5. 查询生成与去重 ----------

def test_plan_round_caps_per_class_and_rotates_engines():
    # 同类 3 项，每轮只取前 2 项（类内上限），不是 3 项全打
    gaps = [drill.Gap(kind=drill.GAP_THIN, subject=f'c{i}', why='w',
                      text=f'稀疏注意力 局限{i}', facet='counter') for i in range(3)]
    steps = drill.plan_round(gaps, ['e1', 'e2', 'e3'], 1)
    assert len(steps) == drill.DEFAULT_PER_CLASS == 2, [s.query for s in steps]
    assert len({s.engine for s in steps}) == 2, '两发要分给不同引擎，不该同一发打两遍'
    assert all('反例' in s.query for s in steps), 'counter 的后缀词必须真的在查询里'


def test_plan_round_class_cap_is_per_kind_not_global():
    gaps = [drill.Gap(kind=drill.GAP_THIN, subject='b1', why='w', text='甲', facet='counter'),
            drill.Gap(kind=drill.GAP_CONFLICT, subject='c1', why='w', text='乙', facet='primary')]
    steps = drill.plan_round(gaps, ['e1'], 1)
    assert [s.gap['kind'] for s in steps] == [drill.GAP_THIN, drill.GAP_CONFLICT]


def test_plan_round_skips_already_sent_queries():
    gaps = [drill.Gap(kind=drill.GAP_CONFLICT, subject='c1', why='w', text='甲 乙',
                      facet='primary')]
    first = drill.plan_round(gaps, ['e1'], 1)
    assert first, '第一轮该有任务'
    already = {(s.engine, s.query) for s in first}
    again = drill.plan_round(gaps, ['e1'], 2, already=already)
    assert again == [], '同一 (引擎, 查询) 不许重复打——去重表就是为了这个'
    # 换一个引擎时同一发查询仍然可以打：不同引擎的语料是不同的一池证据
    other = drill.plan_round(gaps, ['e2'], 2, already=already)
    assert [s.engine for s in other] == ['e2']


def test_plan_round_empty_query_is_dropped():
    gaps = [drill.Gap(kind=drill.GAP_THIN, subject='c1', why='w', text='', facet='counter')]
    assert drill.plan_round(gaps, ['e1'], 1) == [], '主体为空时打出去只会拿回噪声'


def test_claim_query_truncates():
    long_claim = '这是一个非常长的论断' * 10
    q = drill._claim_query(long_claim, 'counter')
    assert len(q) <= drill.CLAIM_QUERY_CHARS + len(drill.FACET_SUFFIX['counter']) + 1


# ---------- 6. 停因优先级 ----------

def test_round_decision_priority():
    assert drill.round_decision(1, 3, 0, 5, 2) == (True, 'gaps_closed')
    assert drill.round_decision(3, 3, 4, 5, 2) == (True, 'rounds_exhausted')
    assert drill.round_decision(1, 3, 4, 5, 0) == (True, 'no_new_queries')
    assert drill.round_decision(1, 3, 4, 0, 2) == (True, 'marginal_zero')
    assert drill.round_decision(1, 3, 4, 1, 2) == (False, '')


def test_round_decision_separates_unavailable_from_marginal():
    # 全部没查成 → environment_unavailable；不许报成 marginal_zero（"再打也补不进去"）
    all_fail = {'done': 0, 'empty': 0, 'unavailable': 4}
    assert drill.round_decision(1, 3, 9, 0, 4, states=all_fail) == \
        (True, 'environment_unavailable')
    # 查成了但没新增 → 才是 marginal_zero
    tried = {'done': 2, 'empty': 2, 'unavailable': 0}
    assert drill.round_decision(1, 3, 9, 0, 4, states=tried) == (True, 'marginal_zero')
    # 部分没查成、但有一条查成了且没新增 → 仍按 marginal_zero，因为确实查过了
    mixed = {'done': 1, 'empty': 0, 'unavailable': 3}
    assert drill.round_decision(1, 3, 9, 0, 4, states=mixed) == (True, 'marginal_zero')


# ---------- 7. 落盘结构 ----------

def test_payload_structure_is_stable():
    before = [drill.Gap(kind=drill.GAP_THIN, subject='c1', why='w'),
              drill.Gap(kind=drill.GAP_CONFLICT, subject='c2', why='w')]
    after = [drill.Gap(kind=drill.GAP_CONFLICT, subject='c2', why='w')]
    res = drill.payload([{'round': 1, 'steps': [{'query': 'q'}], 'new_units': 2}],
                        before, after, 'rounds_exhausted', 2)
    assert set(res) >= {'schema_version', 'enabled', 'max_rounds', 'rounds', 'stopped',
                        'gaps_before', 'gaps_after', 'filled', 'still_open', 'steps'}
    assert res['gaps_before'] == {'A_unexplored': 0, 'B_thin': 1, 'C_conflict': 1}
    assert res['filled'] == [{'kind': 'B_thin', 'subject': 'c1'}]
    assert [g['subject'] for g in res['still_open']] == ['c2']
    assert res['rounds'] == 1 and len(res['steps']) == 1
    assert '轮' in drill.summary_line(res)


def test_empty_payload_says_why_not_fake_gaps():
    res = drill.empty_payload('no_ledger', 3)
    assert res['enabled'] is False and res['stopped'] == 'no_ledger'
    assert res['gaps_before'] == {} and res['steps'] == []
    assert '未启用' in drill.summary_line(res)


# ---------- 9. 去重不许连带扔掉叶子归属 ----------

def test_merge_leaf_ids_keeps_attribution_without_inflating_count():
    from fanout import merge_leaf_ids
    kept = [_Res('https://a.com/x', 'L1')]
    dropped = [_Res('https://a.com/x/?utm_source=t', 'L2')]
    assert merge_leaf_ids(kept, dropped) == 1
    assert kept[0].leaf_ids == ['L1', 'L2']
    assert len(kept) == 1, '归属可以合，条数不能合——去重的本意一点不放松'


def test_merge_leaf_ids_matches_by_title_when_url_differs():
    from fanout import merge_leaf_ids

    class _T:
        def __init__(self):
            self.url = 'https://a.com/1'
            self.title = '稀疏注意力 综述'
            self.leaf_id = 'L1'

    class _D:
        def __init__(self):
            self.url = 'https://mirror.com/2'
            self.title = '稀疏注意力综述'
            self.leaf_id = 'L3'

    kept, dropped = [_T()], [_D()]
    assert merge_leaf_ids(kept, dropped) == 1
    assert kept[0].leaf_ids == ['L1', 'L3']


# ---------- 10. auto claim 不进 B/C（否则缺口会自我繁殖） ----------

def test_auto_claims_do_not_generate_b_or_c_gaps():
    leaves = [_leaf('L1')]
    auto = [dict(_claim('a1', domains=('a.com',), urls=[]), auto=True),
            dict(_claim('a2', status='conflict', domains=('a.com',), urls=[]), auto=True)]
    gaps = drill.detect_gaps(leaves, auto)
    assert not [g for g in gaps if g.kind in (drill.GAP_THIN, drill.GAP_CONFLICT)]
    # 但 auto claim 仍然算"这个叶子有证据落地"（A 类要认它）
    auto_hit = [dict(_claim('a3', domains=('a.com',), urls=['https://a.com/x']), auto=True)]
    assert not [g for g in drill.detect_gaps(leaves, auto_hit,
                                             [_Res('https://a.com/x', 'L1')])
                if g.kind == drill.GAP_UNEXPLORED]


def test_include_auto_flag_opts_back_in():
    auto = [dict(_claim('a1', domains=('a.com',)), auto=True)]
    gaps = drill.detect_gaps([_leaf('L1')], auto, include_auto=True)
    assert [g.kind for g in gaps if g.kind == drill.GAP_THIN]


def test_regressions_reports_kind_that_grew():
    before = {'A_unexplored': 0, 'B_thin': 10, 'C_conflict': 0}
    after = {'A_unexplored': 0, 'B_thin': 20, 'C_conflict': 0}
    assert drill.regressions(before, after) == ['B_thin']
    assert drill.regressions(after, before) == []
    res = drill.payload([], [], [], 'rounds_exhausted', 1)
    assert res['regressed'] == []


def test_payload_marks_auto_claims_only():
    res = drill.payload([], [], [], 'gaps_closed', 2, auto_claims_only=True)
    assert res['auto_claims_only'] is True
    assert drill.payload([], [], [], 'gaps_closed', 2)['auto_claims_only'] is False


# ---------- 8. 账本口径（drill 与 needs_cross_verification 必须同一套） ----------

def test_ledger_domains_by_claim_same_domain_entries_count_once(tmp_path):
    from ledger import ResearchLedger
    L = ResearchLedger(str(tmp_path / 'ledger')).init()
    c = L.add_claim('稀疏注意力在长文本上不一定更快')
    L.add_source(c['id'], 'https://github.com/o/r')
    L.add_source(c['id'], 'https://api.github.com/repos/o/r')
    doms = L.domains_by_claim([c['id']])
    assert doms[c['id']] == ['github.com'], f'同域不同入口算一个来源，实际 {doms}'
    # 与既有的"待交叉验证"口径必须一致：单域就该进待补清单
    assert [x['claim_id'] for x in L.needs_cross_verification()] == [c['id']]
