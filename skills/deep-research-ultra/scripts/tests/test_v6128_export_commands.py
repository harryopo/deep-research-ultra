# -*- coding: utf-8 -*-
"""v6.128：--plan-only --export-commands 派单命令清单导出。

旧工作线 X-D18 的派单闭环：Lead 跑 --plan-only 后，每个子问题的 facets
检索命令此前要手动拼——占派单准备时间大头。现在一条 flag 导出 JSON，
子 Agent 直接照抄 command 字段执行。端到端实测（plan-only 不走网络）。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]

FACETS = {'fact', 'data', 'counter', 'evaluation', 'fresh', 'primary'}


def _export(tmp_path):
    out = tmp_path / 'plan.json'
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / 'research.py'), 'RAG 最佳实践',
         '--plan-only', '--export-commands', '--output', str(out)],
        capture_output=True, timeout=120,
        env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
    assert proc.returncode == 0, proc.stderr[-500:]
    cmds_path = tmp_path / 'plan_commands.json'
    assert cmds_path.exists(), '应与 plan.json 同目录导出'
    return json.loads(cmds_path.read_text(encoding='utf-8'))


def test_export_json_structure(tmp_path):
    """顶层 [{subtopic, commands}]，条目四键，facet 合法，命令可照抄。"""
    data = _export(tmp_path)
    assert data, '至少一个子问题'
    for entry in data:
        assert set(entry) == {'subtopic', 'commands'}
        assert entry['commands'], '每个子问题都有命令清单'
        for c in entry['commands']:
            assert set(c) == {'facet', 'query', 'cures', 'command'}
            assert c['facet'] in FACETS
            assert 'research.py' in c['command']
            assert '--facet' in c['command'], '子 Agent 照抄即可带 facet 标记'
            assert '--no-cache' in c['command'], '派单命令不许吃缓存'


def test_command_count_matches_facets(tmp_path):
    """每个子问题的命令数 == 该子问题 query_facets 数（不丢不重）。"""
    sys.path.insert(0, str(SCRIPTS))
    from plan import ResearchPlan
    data = _export(tmp_path)
    plan = ResearchPlan.from_dict(
        json.loads((tmp_path / 'plan.json').read_text(encoding='utf-8')))
    by_topic = {e['subtopic']: e['commands'] for e in data}
    for q in plan.get_all_questions():
        if q.query_facets:
            assert len(by_topic[q.question]) == len(q.query_facets)
