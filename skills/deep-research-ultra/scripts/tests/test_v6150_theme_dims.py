# -*- coding: utf-8 -*-
"""v6.150.0：主题类型决定维度骨架与查询口吻。

为什么要有这个测试文件：这一版修的是一个**结构性错配**——计划器只有技术/学术五套
维度模板，命中不了就落 GENERIC_DIMENSIONS（技术选型骨架）。一个"奖励标准是多少"
的政策问题被拆成「技术路线与实现方式」「生态与成熟度」，那四个叶子天然不可能有证据。

真跑实测（同一问句、同一通道 bing-academic、standard 档）：
    修前  plan 5 个叶子全是技术骨架 → 10 条结果全落进"现状与主要玩家"，
          其余 4 个叶子一条都没有 → 空叶子 4/5，`--reflect-rounds 3` 三轮不动
    修后  叶子换成 适用对象与认定条件 / 支持力度与奖补标准 / 申报流程与所需材料 /
          执行期限与时间节点 / 政策依据与发文机关（政策原文正是这么分段写的）
    再开 --auto-facets（fanout 本就有，只是默认关）：
          唯一结果 49 条、25 条过相关性线、空叶子降到 1/5

这些断言只钉**分流**，不钉检索结果的数字——数字会随通道和网络变，分流不该变。
"""

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import plan as P                      # noqa: E402

POLICY_Q = '专精特新 中小企业 奖励 标准 认定 条件'


def _gen():
    return P.PlanGenerator()


# ---------------------------------------------------------------------------
# 一、主题 → 维度骨架
# ---------------------------------------------------------------------------

def test_policy_topic_gets_policy_dimensions_not_tech_skeleton():
    """政策问句必须拿到政策维度，不能落技术骨架。

    这是本版的起点：`GENERIC_DIMENSIONS` 里"技术路线与实现方式"对政策问题
    没有任何意义，它的存在本身就把覆盖率上限压到 1/5。
    """
    got = _gen().clarify_topic(POLICY_Q)
    assert got['detected_dimension'] == 'policy', got['detected_dimension']
    dims = got['suggested_dimensions']
    assert dims, '政策主题不该退回通用骨架'
    assert '适用对象与认定条件' in dims
    assert not any('技术路线' in d or '生态与成熟度' in d for d in dims), dims


def test_market_and_company_topics_get_their_own_dimensions():
    """市场类、尽调类各有各的骨架，不许互相顶替。"""
    market = _gen().clarify_topic('2026 深圳 新能源汽车 市场规模 竞争格局')
    assert market['detected_dimension'] == 'market', market['detected_dimension']
    assert '市场规模与增速' in market['suggested_dimensions']

    company = _gen().clarify_topic('某某科技 公司 尽调 财报 估值')
    assert company['detected_dimension'] == 'company', company['detected_dimension']
    assert '财务与经营质量' in company['suggested_dimensions']


def test_policy_wins_over_comparison_when_both_words_appear():
    """「补贴标准 对比 哪个省更高」是政策问题，不是技术选型。

    这条钉的是检测**顺序**：两个词都命中时，政策语境更具体。
    若顺序反了，用户问"哪个省补贴高"会被拆成"特性对比/性能基准"。
    """
    got = _gen().clarify_topic('补贴标准 对比 哪个省更高')
    assert got['detected_dimension'] == 'policy', got['detected_dimension']


def test_tech_topics_are_not_hijacked_by_theme_detection():
    """技术类主题不许被新加的主题检测抢走——回归面。

    「FastAPI vs Flask 对比」里没有政策/市场/企业词，必须仍走 comparison。
    """
    assert _gen().clarify_topic('FastAPI vs Flask 对比')['detected_dimension'] == 'comparison'
    assert _gen().clarify_topic('大模型 技术趋势 演进')['detected_dimension'] == 'trend'


# ---------------------------------------------------------------------------
# 二、主题 → 查询口吻（facet 后缀）
# ---------------------------------------------------------------------------

def test_policy_facets_use_policy_wording():
    """政策的 facet 要问"门槛/金额/驳回"，不能问"原理机制/失败反例"。

    实测代价：沿用技术后缀时，同一批结果的 relevance 中位从 79 掉到 55，
    噪音挤占额度。四种信息需求是通用的（基础面/量化/反面/时效/原文），
    只有**问法**要换。
    """
    facets = P.generate_query_facets(f'{POLICY_Q} 适用对象与认定条件')
    text = ' '.join(f['query'] for f in facets)
    assert '补贴标准' in text or '金额' in text, text
    assert '原理 机制' not in text, f'政策问句不该带技术口吻：{text}'
    assert [f['facet'] for f in facets], 'facet 名不该被换掉（下游 skip_facets 依赖它）'


def test_tech_facets_keep_original_wording():
    """技术主题的 facet 必须还是原来那套——不许为了政策去动技术口吻。"""
    facets = P.generate_query_facets('FastAPI vs Flask 对比 性能')
    text = ' '.join(f['query'] for f in facets)
    assert '原理 机制' in text, f'技术问句的口吻被改坏了：{text}'


def test_theme_suffix_tables_share_the_same_facet_names():
    """换后缀不换 facet 名——钉在**表**上，不钉在某个问句的生成结果上。

    下游（`research.py` 的 skip_facets、`fanout` 覆盖矩阵、`cures` 文案）
    全部按 facet 名对齐，名字一换整条链就断。

    刻意不断言"两个问句生成的 facet 集合相同"：v6.123 的裁剪规则本来就会按问题内容
    跳过不适用面（趋势判断不要 counter、盘点不要 fresh），两个不同问句集合不同是**对的**。
    要钉的是「表里有同样的键」，因为那才是"换口吻"的边界。
    """
    keys = set(P.QUERY_FACETS)
    for theme, table in P.QUERY_FACETS_BY_THEME.items():
        assert set(table) == keys, f'{theme} 的 facet 名与通用表不一致：{sorted(set(table) ^ keys)}'
        for name, spec in table.items():
            assert spec.get('suffix') and spec.get('cures'), f'{theme}.{name} 缺字段'


def test_sme_is_not_a_landing_path_signal():
    """「中小企业」是主体词，不许因为它就砍掉评测面（v6.150.0）。

    修之前：政策问句里"中小企业"必然出现 → 必然 skip evaluation →
    永远问不到"审核/评分/认定办法"，而那是政策调研的核心面之一。
    """
    facets = P.generate_query_facets(POLICY_Q)
    names = {f['facet'] for f in facets}
    assert 'evaluation' in names, f'政策问句被砍掉了评测面：{sorted(names)}'
    ev = next(f for f in facets if f['facet'] == 'evaluation')
    assert '审核' in ev['query'] or '评分' in ev['query'], ev['query']


# ---------------------------------------------------------------------------
# 三、检测函数本身
# ---------------------------------------------------------------------------

def test_detect_theme_returns_empty_for_unrelated_text():
    """认不出就返回空串，让调用方退回通用口吻——不许猜。

    猜错的代价比"用通用口吻"更大：把一个技术问句套上政策后缀，
    搜出来的政策页面会挤掉真正需要的技术文档。
    """
    assert P.detect_theme('FastAPI vs Flask 对比 性能') == ''
    assert P.detect_theme('') == ''


def test_facets_for_theme_falls_back_to_generic():
    """没有专属后缀表的主题（如 comparison/trend）退回通用表。"""
    assert P.facets_for_theme('comparison') is P.QUERY_FACETS
    assert P.facets_for_theme('') is P.QUERY_FACETS
    assert P.facets_for_theme('policy') is P.QUERY_FACETS_BY_THEME['policy']
