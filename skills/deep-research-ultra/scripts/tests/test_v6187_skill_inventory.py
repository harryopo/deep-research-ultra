# -*- coding: utf-8 -*-
"""v6.158.25：启动前把 Agent 侧 skill 引擎「装没装」查清楚，不再统称「配置没就绪」。

实测缺陷（2026-12-29）：--probe 只列 28 个脚本层能探的引擎，6 个 skill 引擎
（context7/oss-finder/sciverse/agent-reach/defuddle/last30days，实际全装在
~/.agents/skills）与 websearch/webfetch 根本不出现；--plan-only 又把被摘掉的
它们和真缺 key 的 tavily 一起说成「这些引擎配置没就绪」——把「装在别的 agent
共享目录、只是脚本派不了」和「没配置」混成同一句话。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import probe                                            # noqa: E402
from engines.builtin import WebSearchEngine             # noqa: E402
from engines.skill_engines import Context7Engine, OssFinderEngine  # noqa: E402


def _install_skill(tmp_path, name):
    d = tmp_path / name
    d.mkdir(parents=True, exist_ok=True)
    (d / 'SKILL.md').write_text('---\nname: %s\n---\n' % name, encoding='utf-8')
    return d


def test_inventory_finds_installed_skill_path(tmp_path, monkeypatch):
    import engines.skill_engines as SE
    _install_skill(tmp_path, 'context7')
    monkeypatch.setattr(SE, '_get_skill_directories', lambda: [tmp_path])
    rows = probe.agent_engine_inventory([Context7Engine(), WebSearchEngine()])
    by = {r['engine']: r for r in rows}
    assert by['context7']['kind'] == 'skill'
    assert by['context7']['installed'] is True
    assert by['context7']['path'] == str(tmp_path / 'context7')
    assert '已安装' in by['context7']['note']


def test_inventory_does_not_claim_installed_when_missing(tmp_path, monkeypatch):
    import engines.skill_engines as SE
    monkeypatch.setattr(SE, '_get_skill_directories', lambda: [tmp_path])
    rows = probe.agent_engine_inventory([OssFinderEngine()])
    row = rows[0]
    assert row['installed'] is False and row['path'] == ''
    assert '未安装' in row['note']


def test_inventory_builtin_is_not_asserted_as_installed_or_missing():
    rows = probe.agent_engine_inventory([WebSearchEngine()])
    assert len(rows) == 1
    assert rows[0]['kind'] == 'builtin'
    assert rows[0]['installed'] is None
    assert '宿主' in rows[0]['note']


def test_probe_engine_skill_note_carries_install_truth(tmp_path, monkeypatch):
    import engines.skill_engines as SE
    _install_skill(tmp_path, 'context7')
    monkeypatch.setattr(SE, '_get_skill_directories', lambda: [tmp_path])
    rep = probe.probe_engine(Context7Engine())
    assert rep['status'] == probe.STATUS_AGENT_ONLY
    assert '已安装' in rep['note'] and 'Agent' in rep['note']
    monkeypatch.setattr(SE, '_get_skill_directories', lambda: [tmp_path / 'none'])
    rep2 = probe.probe_engine(Context7Engine())
    assert '未安装' in rep2['note']


def test_explain_dropped_separates_missing_key_from_skill_engine(monkeypatch):
    import research
    monkeypatch.delenv('TAVILY_API_KEY', raising=False)
    reg = research.build_registry()
    lines = research._explain_dropped(reg, ['tavily', 'websearch', 'oss-finder'])
    by = {ln.split(':')[0].strip('- ').strip(): ln for ln in lines}
    assert 'TAVILY_API_KEY' in by['tavily']
    assert '宿主内置' in by['websearch']
    assert ('skill 已安装' in by['oss-finder']) or ('skill 未安装' in by['oss-finder'])
    assert not any('配置没就绪' in ln for ln in lines)


def test_probe_cli_lists_agent_side_inventory():
    r = subprocess.run([sys.executable, str(SCRIPTS / 'research.py'), '测试', '--probe',
                        '--sources', 'websearch,webfetch'],
                       capture_output=True, text=True, encoding='utf-8',
                       errors='replace', timeout=180, cwd=str(SCRIPTS))
    out = r.stdout + r.stderr
    assert r.returncode == 0, out
    assert 'Agent 侧引擎' in out, out
    assert 'websearch' in out and 'webfetch' in out