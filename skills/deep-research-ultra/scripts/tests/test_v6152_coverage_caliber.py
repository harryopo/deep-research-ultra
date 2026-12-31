# -*- coding: utf-8 -*-
"""v6.152.0：覆盖率口径归位 + 维度假缺口。

## 这一版修的是什么

真跑 standard 档（默认扇出已开）留下自相矛盾的两个人：

    16 条归到 **3/5** 个子问题，2 个叶子证据不足   ← 归属层
    [RUNNING] 覆盖率 **21%**                              ← 反思层

3/5 ≠ 21%。拆开旧的四个分量，病根不是"偏低"，是**错了三样、一样恒错**：

| 分量 | 权重 | 实际算什么 | 问题 |
|---|---|---|---|
| 维度覆盖 | 40% | 维度名整串在正文里出现没 | 中文 `split()` 返回 [整串]，**恒不命中** |
| 来源多样性 | 20% | `len(sources)/4` | 单引擎封顶 0.2；"用几个引擎"不是证据 |
| 结果数量 | 20% | `len(results)/20` | 又是**条数**，v6.149.1 已判定这条轴不管证据 |
| 验证充分性 | 20% | CRAAP high 占比 | 那是**证据硬不硬**，不是**覆盖全不全** |

0 + 0.05 + 0.16 + 0 = 0.21，与实测 21% 吻合。

连带后果比分数难看更严重：`COVERAGE_THRESHOLD = 0.75`，而中文下这个分数的
上限是 0.6（维度恒 0），**永远够不到**——"覆盖足够"这道停止条件在中文调研里
从未生效过，只会一路跑到 max_rounds。

所以下面断言分两类：
  A. 病根可复现（旧函数在中文上恒 0 —— 不是"可能偏低"）
  B. 新口径只回答"覆盖"（条数、引擎数、质量都不许动它）
"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

from plan import ResearchPlan, SubQuestion
from reflect import Reflector


class _R:
    """一条结果的可控替身：只带覆盖率关心的四个字段。"""

    def __init__(self, title='', content='', leaf_id='', body_status='',
                 relevance=80.0, grade=''):
        self.title = title
        self.content = content
        self.leaf_id = leaf_id
        self.body_status = body_status
        self.craap_score = {'relevance': relevance, 'grade': grade}


def _plan(n=5, topic='专精特新 中小企业 奖励 标准 认定 条件') -> ResearchPlan:
    dims = ['适用对象与认定条件', '支持力度与奖补标准', '申报流程与所需材料',
            '执行期限与时间节点', '政策依据与发文机关'][:n]
    leaves = [SubQuestion(id='L%d' % (i + 1), question='%s — %s' % (topic, d),
                          keywords=[d], children=[])
              for i, d in enumerate(dims)]
    return ResearchPlan(topic=topic, dimensions=dims, issue_tree=leaves)


# ---------------------------------------------------------------------------
# A. 病根可复现：中文维度名整串匹配 → 恒 0
# ---------------------------------------------------------------------------

def test_legacy_coverage_is_zero_on_chinese_dimension_names():
    """旧四分量在中文维度名上**恒为 0**——这是病，不是"偏低"。

    正文里明明写着维度名里所有切片（"适用对象""认定条件"），旧实现仍判未覆盖，
    因为它拿整串「适用对象与认定条件」去做子串匹配。
    """
    r = Reflector()
    plan = _plan(5)
    results = [_R(title='专精特新认定条件与适用对象说明',
                  content='适用对象 认定条件 支持力度 奖补标准 申报流程 执行期限 发文机关')]
    got = r._evaluate_coverage_legacy(plan, results)
    assert got < 0.25, '旧函数应当复现"中文下几乎恒为 0"，实得 %r' % got


def test_new_coverage_is_not_zero_on_chinese_dimension_names():
    r = Reflector()
    plan = _plan(5)
    results = [_R(title='专精特新认定条件与适用对象说明',
                  content='适用对象 认定条件 支持力度 奖补标准 申报流程 执行期限 发文机关')]
    got = r._evaluate_coverage(plan, results)
    assert got > 0.0, '新口径不许在中文上掉成 0'


# ---------------------------------------------------------------------------
# B. 只回答"覆盖"
# ---------------------------------------------------------------------------

def test_three_of_five_leaves_scores_point_six():
    """3/5 个子问题有自己的证据 → 覆盖率 0.6（不再报 21%）。"""
    r = Reflector()
    plan = _plan(5)
    results = [_R(title='结果', leaf_id='L1'), _R(title='结果', leaf_id='L3'),
               _R(title='结果', leaf_id='L5')]
    got = r._evaluate_coverage(plan, results)
    assert abs(got - 0.6) < 1e-9, '3/5 叶子有证据，覆盖率应为 0.6，实得 %r' % got


def test_result_count_does_not_inflate_coverage():
    """100 条结果全落 1 个叶子 ≠ 覆盖 5 个叶子。

    旧实现的 `len(results)/20` 会让"堆量"抬高覆盖率——这是 v6.149.1
    撤掉的那根轴（条数），不能在覆盖率里复活。
    """
    r = Reflector()
    plan = _plan(5)
    few = [_R(title='结果', leaf_id='L1')]
    many = [_R(title='结果', leaf_id='L1') for _ in range(100)]
    assert abs(r._evaluate_coverage(plan, few)
               - r._evaluate_coverage(plan, many)) < 1e-9


def test_evidence_quality_does_not_inflate_coverage():
    """CRAAP 全 high 但只覆盖 1/5 叶子 → 覆盖率仍低。

    质量归 `evidence_grade.py`。混进覆盖率就会让"一条很硬的证据"
    冒充"覆盖全了"。
    """
    r = Reflector()
    plan = _plan(5)
    results = [_R(title='结果', leaf_id='L1', grade='high')]
    assert r._evaluate_coverage(plan, results) <= 0.25


def test_engine_count_does_not_inflate_coverage():
    """只有一个引擎的调研不该被"多样性"扣成不及格。"""
    r = Reflector()
    plan = _plan(5)
    results = [_R(title='结果', leaf_id='L%d' % i) for i in range(1, 6)]
    assert abs(r._evaluate_coverage(plan, results) - 1.0) < 1e-9


# ---------------------------------------------------------------------------
# C. 不可判 ≠ 不及格
# ---------------------------------------------------------------------------

def test_body_not_attempted_renormalizes_weights():
    """没尝试抓正文时，覆盖率就是叶子比例（不是 leaf×0.75）。"""
    r = Reflector()
    plan = _plan(5)
    results = [_R(title='结果', leaf_id='L%d' % i) for i in range(1, 6)]
    assert abs(r._evaluate_coverage(plan, results) - 1.0) < 1e-9, (
        '正文没抓过时权重应归一，不该把"没尝试"当"失败"扣掉 25%')


def test_body_ratio_only_counts_attempted():
    """只算试过抓的：7 条没试的不进分母。"""
    r = Reflector()
    results = ([_R(body_status='BODY_EXTRACTED') for _ in range(2)]
               + [_R(body_status='FETCH_FAILED')]
               + [_R() for _ in range(7)])
    assert abs(r._body_ratio(results) - 2 / 3) < 1e-9


def test_partial_text_is_not_a_body():
    """PARTIAL_TEXT 是空壳（导航/水印/登录墙），不算到手。"""
    r = Reflector()
    results = [_R(body_status='PARTIAL_TEXT'), _R(body_status='BODY_EXTRACTED')]
    assert abs(r._body_ratio(results) - 0.5) < 1e-9


def test_no_body_status_at_all_returns_none():
    assert Reflector()._body_ratio([_R(), _R()]) is None


# ---------------------------------------------------------------------------
# D. 没扇出时不许假满分
# ---------------------------------------------------------------------------

def test_distinctive_anchors_are_required_without_leaf_ids():
    """无 leaf_id 时退到区分性锚词：只命中共享主题词**不算**覆盖。

    不这么做的话，fanout 关着时每条结果都"命中"每个叶子，
    覆盖率恒 1.0 —— 比 21% 更坏，因为它会让人以为调研完整。
    """
    r = Reflector()
    plan = _plan(5)
    shared_only = [_R(title='专精特新 中小企业 奖励 标准 认定 条件 综述',
                      content='专精特新 中小企业 奖励 标准 认定 条件')]
    got = r._evaluate_coverage(plan, shared_only)
    assert got < 0.2, '只命中共享主题词却被算成覆盖，实得 %r' % got


def test_distinctive_anchor_hit_counts():
    """命中叶子自己的区分性词（"奖补标准"）才算覆盖。"""
    r = Reflector()
    plan = _plan(5)
    hit = [_R(title='专精特新企业奖补标准一览', content='奖补标准 支持力度')]
    got = r._evaluate_coverage(plan, hit)
    assert got > 0.0, '叶子的区分性词命中却不算覆盖'


# ---------------------------------------------------------------------------
# E. 维度不再假报缺口
# ---------------------------------------------------------------------------

def test_dimension_gap_is_not_reported_when_leaves_exist():
    """有计划树时维度缺口交给叶子判，不许再按维度名报一遍。

    旧行为：每个维度每轮一条 high「维度 X 未被任何结果覆盖」，
    因为 `dim.lower().split()` 对中文永不命中。用户看到的是
    "同一件事报了两次，其中一次永远关不掉"。
    """
    r = Reflector()
    plan = _plan(5)
    results = [_R(title='专精特新认定条件说明', content='认定条件 适用对象')]
    gaps = r._identify_gaps(plan, results, None)
    dim_gaps = [g for g in gaps if '未被任何结果覆盖' in g.reason]
    assert not dim_gaps, f'仍有 {len(dim_gaps)} 条维度假缺口：{[g.dimension for g in dim_gaps]}'


def test_dimension_gap_still_reported_without_leaves():
    """没有叶子时维度节照旧兜底（不然老计划就没人看维度了）。"""
    r = Reflector()
    plan = ResearchPlan(topic='储能电芯', dimensions=['产能', '出货量'], issue_tree=[])
    gaps = r._identify_gaps(plan, [_R(title='无关内容', content='别的行业')], None)
    dim_gaps = [g for g in gaps if '未被任何结果覆盖' in g.reason]
    assert len(dim_gaps) == 2, f'无叶子时应报 2 条维度缺口，实得 {len(dim_gaps)}'


def test_dimension_gap_closes_when_slice_is_present():
    """维度切片出现在标题里就算覆盖（旧实现只看 content，漏掉标题）。"""
    r = Reflector()
    plan = ResearchPlan(topic='储能电芯', dimensions=['产能利用率'], issue_tree=[])
    gaps = r._identify_gaps(plan, [_R(title='产能 利用率 双降', content='')], None)
    assert not [g for g in gaps if '未被任何结果覆盖' in g.reason]


# ---------------------------------------------------------------------------
# F. 判不了 ≠ 不及格（v6.152.1）
# ---------------------------------------------------------------------------

def test_dimension_ratio_used_when_plan_has_no_tree():
    """没有叶子树时退回维度覆盖。

    dr-013 的夹具正是这样：plan 只有 `dimensions=['性能','生态']`，结果覆盖了「性能」
    没覆盖「生态」。首版实现两个分量都判不了就返回 0.0 —— 与"真的没覆盖"在数字上
    分不开，而我自己在同一版里写着"不可判不等于不及格"。
    """
    plan = ResearchPlan(topic='t', dimensions=['性能', '生态'])
    got = Reflector()._evaluate_coverage(
        plan, [_R(title='性能报告', content='关于性能的吞吐数据')])
    assert abs(got - 0.5) < 1e-9, '维度覆盖 1/2 应得 0.5，实得 %r' % got


def test_zero_only_when_there_is_nothing_to_judge():
    """既没叶子也没维度、还没抓正文 → 才允许是 0（那是"没得判"，不是"不及格"）。"""
    assert Reflector()._evaluate_coverage(None, []) == 0.0
