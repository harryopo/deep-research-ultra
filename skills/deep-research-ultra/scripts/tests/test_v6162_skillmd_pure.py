# -*- coding: utf-8 -*-
"""工作区《CLAUDE.md》§10（SKILL.md 纯净原则）的守卫。

规则原文：**SKILL.md 只保留运行必需内容**；禁止写版本演进史、更新概览、
迁移指南、"vX.Y 新增/升级"等更新性标注（含 frontmatter description、
章节标题括号、文末签名行）。版本更新统一移进 CHANGELOG.md。

v6.158.1 实测：清理前 SKILL.md 里有 57 行带 `v6.x` 标注，已逐条删掉
（只剩一处 docs 路径名 `docs/dev/v6.84-过程门与文献依据.md`，是真实文件名）。
本测试钉住「不再长回来」。
"""
import re
from pathlib import Path

SKILL_MD = Path(__file__).resolve().parents[2] / 'SKILL.md'

_VERSION_TAG = re.compile(r'v\d+\.\d+')
# 指向 docs 下文件的路径（例如 docs/dev/v6.84-过程门与文献依据.md）是文件名，不是版本标注
_DOC_PATH = re.compile(r'docs/[\w./\-]+')


def _version_tag_lines() -> list:
    text = SKILL_MD.read_text(encoding='utf-8')
    text = _DOC_PATH.sub('', text)
    return [(i, line.strip()[:80])
            for i, line in enumerate(text.splitlines(), 1)
            if _VERSION_TAG.search(line)]


def test_skill_md_has_no_version_annotations():
    hits = _version_tag_lines()
    assert not hits, (
        'CLAUDE.md §10：SKILL.md 不得含版本标注（版本历史写 CHANGELOG.md）。'
        f' 实得 {len(hits)} 行：{hits[:5]}')


def test_the_guard_recognizes_a_version_tag():
    """阳性对照：守卫自己得能认出「（v6.84）」这种标注，别是条空断言。"""
    assert _VERSION_TAG.search('## 过程门：检查过程，不只检查产出（v6.84）')
    assert not _VERSION_TAG.search('版本历史见 CHANGELOG.md')
    stripped = _DOC_PATH.sub('', '见 docs/dev/v6.84-过程门与文献依据.md')
    assert not _VERSION_TAG.search(stripped), 'docs 路径名要豁免（它是文件名不是版本标注）'