# -*- coding: utf-8 -*-
"""v6.155.0：正文进归属 + 多归属（一条证据答多个子问题）。

## 两个独立的错，同一次修

### 一、正文抓了，归属看不见（这是 bug，不是权衡）

v6.148 把页面正文抓进 `body_text`（`content` 保持引擎摘要，报告展示形态不变），
`score._score_relevance` 当场改成 `body_text or content`。但 `attribution._result_text`
是 v6.139 写的，只拼 title/content/snippet，`reflect._blob` 同样漏了。

后果实测（v6.154 那次真跑 65 条）：
  - 5 条抓到正文（1701 / 1801 / 1907 / 2268 / 4850 字），锚词命中**全是 0**
  - 因为摘要只有 89~104 字，不含任何维度词
  - 重抓这 5 条正文后：命中 0/1/1/1/3 —— **同一个结果对象，有两个文本面**

于是"相关性评分看得见正文、覆盖率看不见正文"，两条判据读的不是同一份文本。

### 二、一篇文件答五个子问题，却只算一个的证据

青岛市政府那份 4850 字文件同时写着认定条件、申报材料、有效期。
旧逻辑把它归给命中最多的那一个叶子，另两个叶子判"缺证据"——假缺口，
drill 拿着假缺口去补，补回来的还是同一批文件。

## 修法

- 文本面统一：`attribution._result_text` 与 `reflect._blob` 都补 `body_text`
- 主归属仍单值（query 强信号优先，否则锚词最多，平手取叶子序）
- 次归属要有**具体词面证据**且够得上主归属量级（`SECONDARY_RATIO = 0.5`）
- 条次与条数分开：`per_leaf[*].relevant_count` 求和是条次，
  `unique_relevant` 是去重后的条数（v6.152 的坑：一个数字糊两个轴）
"""

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import attribution as A                                  # noqa: E402
import reflect as R                                      # noqa: E402
from attribution import attribute                        # noqa: E402
from plan import ResearchPlan, SubQuestion                # noqa: E402

TOPIC = '专精特新 中小企业 奖励 标准 认定 条件'
Q1 = f'{TOPIC} — 适用对象与认定条件'
Q2 = f'{TOPIC} — 支持力度与奖补标准'
Q3 = f'{TOPIC} — 申报流程与所需材料'


def _plan() -> ResearchPlan:
    return ResearchPlan(
        topic=TOPIC,
        dimensions=['适用对象与认定条件', '支持力度与奖补标准', '申报流程与所需材料'],
        issue_tree=[
            SubQuestion(id='L1', question=Q1, keywords=['认定条件']),
            SubQuestion(id='L2', question=Q2, keywords=['奖补标准']),
            SubQuestion(id='L3', question=Q3, keywords=['申报材料']),
        ])


def _res(title='', content='', relevance=80.0, query='', **kw) -> dict:
    d = {'title': title, 'content': content, 'query': query,
         'craap_score': {'relevance': relevance}}
    d.update(kw)
    return d


# ---------------------------------------------------------------------------
# A. 正文必须进归属与覆盖率的文本面（v6.148 的正文白抓）
# ---------------------------------------------------------------------------

def test_result_text_reads_body_text():
    """只看摘要命不中，正文里写着维度词 —— 补 body_text 前这里必然 0。"""
    r = _res(title='专精特新中小企业认定标准', content='详见附件')
    assert '申报材料' not in A._result_text(r)

    r['body_text'] = '申报材料包括营业执照、审计报告……'
    assert '申报材料' in A._result_text(r), '正文必须进归属的可匹配文本'


def test_body_text_changes_attribution():
    """结论级：同一份对象的摘要与正文，归属结果必须不同。"""
    plan = _plan()
    snippet_only = _res(title='通知', content='详见附件')
    att1 = attribute(plan, [snippet_only], min_relevance=50)
    assert att1.per_leaf['L3'].relevant_count == 0

    with_body = _res(title='通知', content='详见附件',
                     body_text='一、申报材料 二、奖补标准 三、认定条件')
    att2 = attribute(plan, [with_body], min_relevance=50)
    assert att2.per_leaf['L3'].relevant_count == 1, '正文中的「申报材料」应把结果归到 L3'


def test_reflect_blob_reads_body_text():
    """覆盖率的文本面要和归属同口径，否则又是两条轴读两份文本。"""
    r = _res(title='通知', content='详见附件', body_text='有效期至2026年12月31日')
    blob = R.Reflector._blob(r)
    assert '有效期' in blob, f'_blob 必须含正文，实得 {blob[:60]!r}'


# ---------------------------------------------------------------------------
# B. 多归属：一条证据答多个子问题
# ---------------------------------------------------------------------------

def test_one_document_answers_three_sub_questions():
    """核心用例：一份文件同时讲三件事，三个叶子都该拿到这条证据。"""
    plan = _plan()
    doc = _res(title='2026年度专精特新中小企业认定通知',
               content='一、认定条件 二、奖补标准 三、申报材料')
    att = attribute(plan, [doc], min_relevance=50)
    for lid in ('L1', 'L2', 'L3'):
        assert att.per_leaf[lid].relevant_count == 1, f'{lid} 应拿到这条证据'
        assert att.per_leaf[lid].retrieved_count == 1


def test_multi_attribution_is_counted_and_said_out():
    """被多条子问题共用要能看见：不说清会被读成"这里有 3 条独立证据"。"""
    plan = _plan()
    doc = _res(title='认定通知', content='认定条件 奖补标准 申报材料')
    att = attribute(plan, [doc], min_relevance=50)
    assert att.multi_attributed == 1, f'应计 1 条共用，实得 {att.multi_attributed}'
    assert '共用' in att.summary_line(), att.summary_line()


def test_counts_are_times_not_unique_results():
    """条次 ≠ 条数：三个叶子各 +1，但**不同结果**只有 1 条。"""
    plan = _plan()
    doc = _res(title='认定通知', content='认定条件 奖补标准 申报材料')
    att = attribute(plan, [doc], min_relevance=50)
    times = sum(c.relevant_count for c in att.per_leaf.values())
    assert times == 3, f'条次应为 3，实得 {times}'
    assert att.unique_relevant == 1, f'不同结果应为 1，实得 {att.unique_relevant}'


# ---------------------------------------------------------------------------
# C. 次归属要有门槛，不是"命中即归属"
# ---------------------------------------------------------------------------

def test_secondary_needs_comparable_anchor_evidence():
    """主归属命中 4 个锚词、次归属只沾 1 个泛词 → 次归属不许进来。

    没有门槛的话，泛词叶子凭一个短锚词就能蹭满每一条结果，
    那就从"第一个叶子通吃"变成"所有叶子都通吃"。
    """
    plan = ResearchPlan(
        topic=TOPIC,
        dimensions=['适用对象与认定条件', '支持力度与奖补标准'],
        issue_tree=[
            SubQuestion(id='L1', question=Q1,
                        keywords=['认定条件', '适用范围', '适用对象', '门槛指标']),
            SubQuestion(id='L2', question=Q2, keywords=['奖补标准']),
        ])
    # 一条结果把 L1 的四个锚词全覆盖，只擦到 L2 的一个
    doc = _res(title='认定条件 适用范围 适用对象 门槛指标',
               content='文中顺带提了一句奖补标准')
    att = attribute(plan, [doc], min_relevance=50)
    assert att.per_leaf['L1'].retrieved_count == 1
    assert att.per_leaf['L2'].retrieved_count == 0, \
        f'只沾一个泛词不该成为次归属（L2={att.per_leaf["L2"].retrieved_count}）'
    assert att.multi_attributed == 0


def test_secondary_can_be_turned_off():
    """留一条回退路径：单归属的口径要能复现，便于对照与复盘。"""
    plan = _plan()
    doc = _res(title='认定通知', content='认定条件 奖补标准 申报材料')
    att = attribute(plan, [doc], min_relevance=50, include_secondary=False)
    hit = [lid for lid, c in att.per_leaf.items() if c.retrieved_count]
    assert len(hit) == 1, f'关掉次归属后只该落一个叶子，实得 {hit}'
    assert att.multi_attributed == 0


def test_multi_attribution_does_not_break_topic_only():
    """第三态不许被多归属盖掉：连叶子都对不上的结果仍进 topic_only。"""
    plan = _plan()
    att = attribute(plan, [_res(title='专精特新中小企业认定标准', content='认定 标准')],
                    min_relevance=50)
    assert att.topic_only == 1
    assert att.multi_attributed == 0


def test_multi_attribution_fields_are_serialized():
    """字段要进 JSON —— 诊断靠它，藏着就等于没测。"""
    d = A.Attribution().to_dict()
    assert 'multi_attributed' in d
    assert 'unique_relevant' in d


# ---------------------------------------------------------------------------
# D. 多归属要真的能把假缺口关掉（这就是做它的理由）
# ---------------------------------------------------------------------------

def test_multi_attribution_closes_the_fake_gaps():
    """做多归属的目的不是数字好看：它必须让"一份文件答三问"不再报三项缺口。"""
    plan = _plan()
    doc = _res(title='2026年度认定通知', content='认定条件 奖补标准 申报材料')
    att = attribute(plan, [doc], min_relevance=50)
    gaps = A.apply_counts(plan, att)
    assert gaps == [], f'一份文件答三问之后不该还有缺口，实得 {gaps}'

    # 对照：关掉次归属，同样的输入会报两条假缺口
    plan2 = _plan()
    att2 = attribute(plan2, [doc], min_relevance=50, include_secondary=False)
    gaps2 = A.apply_counts(plan2, att2)
    assert len(gaps2) == 2, f'单归属下另两个叶子会被判缺证据，实得 {gaps2}'
