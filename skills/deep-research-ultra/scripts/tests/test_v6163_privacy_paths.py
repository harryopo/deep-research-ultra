# -*- coding: utf-8 -*-
"""v6.158.2 隐私脱敏的守卫：仓库树里不许再出现本机路径 / 用户名形态。

背景（2026-12-21 工作区审查）：本仓库是 PUBLIC。当前树曾有约 20 个文件含
Windows 用户目录路径（含用户名）、工作区绝对路径、pytest 临时目录名。
已按工作区 CLAUDE.md §12 / README §六「推往 Public 远程前必须敏感扫描」
做批量脱敏（见 CHANGELOG v6.158.2）。

本测试：扫全仓文本文件（跳过 gitignore 的 .research / .mimosa 等本地目录），
命中即红。阳性对照用字符串拼接构造旧形态，避免自己把自己扫出来。
"""
import os
import re
import subprocess
from pathlib import Path

# skills/deep-research-ultra/scripts/tests/this.py → parents[4] = 仓库根
REPO = Path(__file__).resolve().parents[4]

_ADM = 'Admin' + 'istrator'
_PATTERNS = [
    re.compile('C:[\\\\/]+Users[\\\\/]+' + _ADM, re.I),
    re.compile('/[cC]/Users/' + _ADM),
    re.compile('D:[\\\\/]+ai[\\\\/]+claude code', re.I),
    re.compile('pytest-of-' + _ADM, re.I),
]

_SKIP_DIRS = {'.git', '__pycache__', '.pytest_cache', '.research', '.mimosa', '.superpowers'}
_EXTS = {'.md', '.py', '.json', '.jsonl', '.txt', '.html', '.htm', '.yml', '.yaml',
         '.toml', '.cfg', '.ini', '.ps1', '.sh', '.css', '.js', '.csv', '.bak'}


def _tracked_names():
    """git 能跑就只扫「被跟踪的文件」（那才是 PUBLIC 看到的内容）。"""
    git = os.environ.get('DRUX_GIT') or 'git'
    try:
        out = subprocess.run([git, 'ls-files', '-z'], cwd=str(REPO),
                             capture_output=True).stdout
    except OSError:
        return None
    names = [n for n in out.decode('utf-8', 'replace').split('\0') if n]
    return names or None


def _scan():
    hits = []
    names = _tracked_names()
    if names is not None:
        paths = [REPO / n for n in names if (REPO / n).suffix.lower() in _EXTS]
    else:                        # 没有 git：退回目录遍历（跳过本地/工具目录）
        paths = [p for p in REPO.rglob('*')
                 if p.is_file() and p.suffix.lower() in _EXTS
                 and not (_SKIP_DIRS & set(p.parts))]
    for p in paths:
        try:
            raw = p.read_bytes()
        except OSError:
            continue
        if b'\0' in raw[:8192]:
            continue
        s = raw.decode('utf-8', 'ignore')
        for rx in _PATTERNS:
            m = rx.search(s)
            if m:
                hits.append((str(p.relative_to(REPO)), m.group(0)[:40]))
                break
    return hits


def test_repo_tree_has_no_personal_machine_paths():
    hits = _scan()
    assert not hits, f'仓库树里出现本机路径/用户名形态（PUBLIC 仓）：{hits[:8]}'


def test_guard_patterns_catch_old_forms():
    """阳性对照：旧形态得能被认出来（拼接构造，别真写进文件）。"""
    old = [
        'C:' + '\\Users\\' + _ADM + '\\.qoder\\logs',
        'C:/Users/' + _ADM + '/.agents',
        '/c/Users/' + _ADM + '/.qoder',
        'D:' + '\\ai\\claude code' + '\\skill开发',
        'pytest-of-' + _ADM,
    ]
    for s in old:
        assert any(rx.search(s) for rx in _PATTERNS), f'守卫认不出旧形态：{s!r}'
    # 无害的公开示例不放行也无所谓，这里只保证不误伤到常见正常文本
    assert not any(rx.search('C:\\Users\\Public\\Documents') for rx in _PATTERNS)