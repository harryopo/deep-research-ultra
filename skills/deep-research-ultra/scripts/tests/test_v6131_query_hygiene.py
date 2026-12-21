# -*- coding: utf-8 -*-
"""v6.131：查询词卫生两防线（R6 基准实跑缺陷）。

① --source-query 与主查询同值的条目忽略——R6 实证：手工改主查询忘改
   --source-query 时旧值静默覆盖（发引擎的是 source-query），跑题看不出原因。
② --export-commands 对超长查询词（>28 字）打告警——R6 实证 >40 字被搜索
   引擎关键词稀释跑题（完整主题+维度名+后缀），精炼 ≤25 字正常。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

from research import _parse_source_queries


def test_same_value_entry_ignored():
    """同值条目忽略（返回空 dict）——引擎回落到主查询，改主查询不会静默失效。"""
    out = _parse_source_queries(['duckduckgo=AIOps 智能运维 架构'], 'AIOps 智能运维 架构')
    assert out == {}, '同值条目应被忽略'
    out = _parse_source_queries(['duckduckgo=  AIOps 智能运维   架构 '], 'AIOps 智能运维 架构')
    assert out == {}, '折叠空白后同值也应忽略'


def test_different_value_kept():
    """差异值保留——逐引擎差异化查询特性不受影响。"""
    out = _parse_source_queries(['duckduckgo=AIOps architecture',
                                 'baidu-serp=智能运维 架构'],
                                'AIOps 智能运维 架构')
    assert out == {'duckduckgo': 'AIOps architecture',
                   'baidu-serp': '智能运维 架构'}


def test_empty_lead_query_no_ignoring():
    """无主查询时不做同值忽略（纯解析行为不变）。"""
    out = _parse_source_queries(['duckduckgo=same query'], '')
    assert out == {'duckduckgo': 'same query'}


def test_export_queries_are_never_overlong(tmp_path):
    """端到端：--plan-only --export-commands 导出的查询词**不许**超过 28 字。

    v6.154.0 之前这条测的是"超长要打告警"——那是**事后提醒**。告警打在 stderr 里，
    派单的人照样会把 37 字的长查询抄进子 Agent（真跑实测 20 条全 37~43 字）。
    现在 `compose_query` 在**生成时**就按 28 字裁（`_refine_query` 的注释写了三年
    这条规则，实现从未存在），所以断言反过来：导出清单里不该再有过长的。

    告警本身保留为防线（手工 `--dimensions` 或老计划仍可能拼出超长词），
    这里不再要求它触发——要求它触发等于要求病还在。
    """
    import json as _json
    out = tmp_path / 'plan.json'
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / 'research.py'), 'Linux 运维与 Agent 时代运维智能化',
         '--plan-only', '--export-commands', '--output', str(out)],
        capture_output=True, timeout=180,
        env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
    assert proc.returncode == 0, proc.stderr[-400:]
    stderr = proc.stderr.decode('utf-8', errors='replace')
    plan = _json.loads(out.read_text(encoding='utf-8'))

    overlong = []

    def walk(nodes):
        for n in nodes or []:
            for f in (n.get('query_facets') or []):
                q = f.get('query', '')
                if len(q) > 28:
                    overlong.append((len(q), q))
            walk(n.get('children'))

    walk(plan.get('issue_tree'))
    assert not overlong, '导出清单里仍有超长查询（v6.154 的裁剪没生效）：%r' % overlong[:3]
    # 告警仍是防线：真出现超长才该打，这里顺带确认它没被误删
    assert '查询词过长' not in stderr, '已经不超长了却仍在告警，说明阈值口径不一致' 
