# -*- coding: utf-8 -*-
"""v6.132：查询词机械精炼层（后缀精简 + 虚词压缩 + 导出 refined 字段）。

R7 实证痛点：--export-commands 20/20 超长告警、Lead 手工精炼 20 条是时间大头。
机械层（确定性规则）能压的部分：①后缀精简（"是什么"口语填充/"基准测试"与
evaluation 重叠/"最佳实践"是 v6.81 泛词）②虚词压缩（与/的/及/和→空格）。
38 字实测仍劣化（1 条弱相关 vs 精炼 14 字 5 条强相关）——语义精炼仍归 Lead。
"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

from plan import QUERY_FACETS, _refine_query, generate_query_facets


def test_suffix_slimmed():
    """后缀精简：fact 不含"是什么"、data 不含"基准测试"、evaluation 不含"最佳实践"。"""
    assert '是什么' not in QUERY_FACETS['fact']['suffix']
    assert '基准测试' not in QUERY_FACETS['data']['suffix']
    assert '最佳实践' not in QUERY_FACETS['evaluation']['suffix']
    # counter 不动（R5 实证四个词都是命中来源）
    assert QUERY_FACETS['counter']['suffix'] == '失败 缺陷 批评 反例'


def test_refine_removes_conjunctions_keeps_content():
    """虚词压缩：连接词删、实词全保、空白合一。"""
    assert _refine_query('现状与主要玩家') == '现状 主要玩家'
    assert _refine_query('Linux 运维与 Agent 时代运维智能化') == 'Linux 运维 Agent 时代运维智能化'
    out = _refine_query('Agent 化运维选型与落地路径的  学习曲线')
    assert '与' not in out and '的' not in out
    assert '选型' in out and '落地路径' in out and '学习曲线' in out


def test_facet_queries_still_carry_topic_anchor():
    """v6.129 不回退：refine 后主题锚（运维）仍在查询词里。"""
    facets = generate_query_facets('Linux 运维与 Agent 时代运维智能化 — 现状与主要玩家',
                                   'standard')
    for f in facets:
        assert '运维' in f['query']
        assert '是什么' not in f['query'], '后缀压缩应生效'


def test_refine_shrinks_but_honest_ceiling():
    """机械层压缩有实效（长度下降），但不假装能到 ≤28（38 字实测仍劣化）。"""
    q = 'Linux 运维与 Agent 时代运维智能化 — 现状与主要玩家 原理 是什么 机制'
    refined = _refine_query(q)
    assert len(refined) < len(q), '机械层应有压缩'
    # 诚实边界：refine 后仍可能 >28（虚词只有这么多）——告警与 Lead 精炼仍是防线
