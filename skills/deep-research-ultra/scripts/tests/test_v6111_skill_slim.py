"""v6.111.0：SKILL.md 瘦身 1500→850 行的守卫。

v6.64 搬了手册＋约束前置（1942→1500）；v6.111 把剩余查阅型内容全部搬进 references/。
目标原定 ≤800，实测被两份"每轮照抄"契约顶回：v6330 要求 §14.3 签名块覆盖**全部**
16 条子命令（panel/canary/validate 也在内）、v6157 要求派单模板以**整块 fenced**
留在 SKILL.md（Lead 整块复制粘贴，外链等于让子 Agent 看不到约束）——两者合计
~90 行，是 v6.64"每轮手边要抄的留 SKILL.md"先例的延伸，不可为凑数破坏。
本文件钉五条不变量：
1. 迁出必有落盘处，且 SKILL.md 真的指向它（v664 同款判据）；
2. 30 个测试钉点串一个都不能丢（丢了哪条，哪条对应的行为约束就没了文档落点）；
3. §14.3 签名块的 regexp 形态仍在（v664/v6330 双钉的取法）；
4. fenced 配对完整（迁移脚本曾误删 fenced 开头/收尾，此门防复发）；
5. 行数 ≤850（三契约约束下的最小可达值；瘦身的量要真的体现在行数上）。
"""
from __future__ import annotations

import re
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[2]
SKILL_MD = SKILL_ROOT / 'SKILL.md'
REF = SKILL_ROOT / 'references'


def _md() -> str:
    return SKILL_MD.read_text(encoding='utf-8')


NEW_FILES = ('report-skeleton.md', 'data-sources.md', 'methodology.md', 'cli-reference.md')


def test_new_reference_files_exist_and_skill_md_points_at_them():
    md = _md()
    for name in NEW_FILES:
        p = REF / name
        assert p.exists(), f'{name} 不存在——搬走了却没有落盘处'
        assert name in md, f'SKILL.md 没有指向 {name} 的指针——搬走了得找得到'
        assert len(p.read_text(encoding='utf-8').splitlines()) >= 20, (
            f'{name} 内容少于 20 行——指针指向了个空壳')


PIN_STRINGS = (
    # 探针与判定表（test_probe）
    '自动重探一次', '| [OK] N 条', '预算内没等到响应', 'scratch/', '/tmp',
    # 环境指引（test_env_guidance_no_card）
    '绑卡',
    # 骨架（test_skeleton）
    'skeleton.py', '一个 session 一轮',
    # 派单（v6310/v6350/v6370）
    '每维度 ≤12', '分波', '每波', '17 种形态',
    # 澄清（v651）
    '三段式澄清', '分流', '强制澄清', '推断',
    # v664 结构钉点
    '待办', 'TaskCreate', '单源结论', '静默降级', '凭据', '破坏', '植入', '越权写', '越级裁决',
    '上移',
    # 签名块（v6330/v664）
    'ledger.py', 'link-identity',
    # v76 conflict 写法
    'conflict', '并陈',
)


def test_all_pin_strings_still_in_skill_md():
    md = _md()
    missing = [p for p in PIN_STRINGS if p not in md]
    assert not missing, f'钉点串丢了 {missing}——对应的行为约束没了文档落点'


def test_signature_block_regexp_still_matches():
    m = re.search(r'### 14\.3.*?```bash(.*?)```', _md(), re.S)
    assert m, '§14.3 签名块不见了——它是每轮执行要抄的那一份（v664/v6330 双钉）'
    assert 'ledger.py' in m.group(1) and 'link-identity' in m.group(1)


def test_fence_count_is_even():
    fences = [l for l in _md().splitlines() if l.startswith('```')]
    assert len(fences) % 2 == 0, (
        f'fenced 配对坏了（{len(fences)} 个，奇数）——迁移时曾误删 fenced 开头，此门防复发')


def test_skill_md_is_at_most_850_lines():
    total = len(_md().splitlines())
    assert total <= 850, f'SKILL.md 回涨到 {total} 行——瘦身的量必须真的体现在行数上'


def test_playbooks_still_referenced_at_least_5_times():
    assert _md().count('references/playbooks.md') >= 5, 'v664 的 ≥5 处指路丢了'
