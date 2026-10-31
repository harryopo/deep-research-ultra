"""v6.112.0：所有 setup-mcp.sh 提示必须同时给无 bash 等价路径。

背景：代码层从来没有一处"调用 bash 执行"的依赖——7 处 bash 引用全是**提示文案**，
把 Windows / 无 bash 宿主的用户引向 setup-mcp.sh 这条死路（宿主没 bash 就跑不了）。
mcp_config_writer.py 本来就是完整等价物（直接写 .mcp.json，不依赖任何宿主 CLI）。

本文件钉两条不变量：
1. probe.py / research.py 里每个 setup-mcp.sh 提示点，邻近必须带 mcp_config_writer
   等价路径——将来新增提示漏带等价路径时这条会红；
2. SKILL.md §13.1 保有完整等价命令（含 arxiv 依赖 uvx 的说明）。
"""
from __future__ import annotations

import re
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
SKILL_ROOT = SCRIPTS.parent


def _hint_gaps(name: str) -> list:
    """扫描脚本源码：每个 setup-mcp.sh 出现点的窗口内没有 mcp_config_writer 就算缺口。"""
    src = (SCRIPTS / name).read_text(encoding='utf-8')
    gaps = []
    for m in re.finditer(r'setup-mcp\.sh', src):
        window = src[max(0, m.start() - 250): m.start() + 350]
        if 'mcp_config_writer' not in window:
            gaps.append(m.start())
    return gaps


def test_every_setup_mcp_hint_offers_nobash_path():
    for name in ('probe.py', 'research.py'):
        gaps = _hint_gaps(name)
        assert not gaps, (
            f'{name} 有 {len(gaps)} 处 setup-mcp.sh 提示没带无 bash 等价路径'
            f'（偏移 {gaps}）——Windows/无 bash 宿主的用户会被引向死路')


def test_skill_md_131_holds_the_full_equivalent_commands():
    md = (SKILL_ROOT / 'SKILL.md').read_text(encoding='utf-8')
    sec = md.split('### 13.1', 1)[1].split('\n## ', 1)[0]
    for needle in ('mcp_config_writer', '--server open-websearch',
                   '--server arxiv', '--server paper-search', 'uvx'):
        assert needle in sec, f'§13.1 等价命令缺 {needle!r}'
