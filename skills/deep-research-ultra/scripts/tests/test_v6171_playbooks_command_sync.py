# -*- coding: utf-8 -*-
"""v6.158.10：playbooks.md §14.3 命令块必须与 SKILL.md 的签名块逐行一致（运行时副本不得漂移）。

## 为什么

SKILL.md 里那段写着「证据账本（写命令签名照抄，不必再跑 --help）」的 bash 签名，
在 `references/playbooks.md` §14.3 还有一份副本——agent 查手册时抄的是它。
副本一直没有守卫，实测已经漂了：

  - `add-source` 少 `--content`（v6.158.3）与 `--declared-origin`（v6.158.7）
  - `skeleton.py` 还是旧的位置参数写法（`skeleton.py <dir>`，而 SKILL.md 用 `--ledger <dir>`）
  - 注释停在 v6.14 / v6.44 / v6.53

照着旧副本抄命令，就会漏掉能判根源/时效的旗标，或者写出对不上的调用。
`test_v6330_signature_table.py` 只守 SKILL.md 的签名块覆盖全子命令——它管不到副本。

## 钉三条

1. 两块逐行一致（strip 后、去空行）
2. 两份都得有 v6.158.3 / v6.158.7 新加的旗标（防两处一起旧）
3. 两份都是 `skeleton.py --ledger`
"""
from __future__ import annotations

from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[2]
SKILL = SKILL_ROOT / 'SKILL.md'
PLAYBOOKS = SKILL_ROOT / 'references' / 'playbooks.md'


def _skill_block() -> str:
    """SKILL.md §15 的签名块（```bash + 「# 1. 计划确认门」起头）。"""
    text = SKILL.read_text(encoding='utf-8')
    key = '```bash\n# 1. 计划确认门'
    i = text.index(key)
    j = text.index('\n```', i + len(key))
    return text[i:j]


def _playbooks_block() -> str:
    """playbooks.md §14.3 里的同一块（以「# 3. 证据账本」定位、向前后找围栏）。"""
    text = PLAYBOOKS.read_text(encoding='utf-8')
    anchor = text.index('# 3. 证据账本（写命令签名照抄')
    i = text.rindex('```bash', 0, anchor)
    j = text.index('\n```', anchor)
    return text[i:j]


def _norm(block: str):
    return [line.rstrip() for line in block.splitlines() if line.strip()]


def test_playbooks_command_block_matches_skill_md():
    a, b = _norm(_skill_block()), _norm(_playbooks_block())
    assert len(a) > 20, '解析空转：签名块不该这么短'
    if a != b:
        only_a = [l for l in a if l not in b]
        only_b = [l for l in b if l not in a]
        raise AssertionError(
            'playbooks.md §14.3 与 SKILL.md 的签名块漂移了：\n'
            f'  只在 SKILL.md：{only_a[:4]}\n  只在 playbooks.md：{only_b[:4]}')


def test_new_flags_documented_in_both_blocks():
    """两处都得有 --content / --declared-origin —— 防「两处一起旧」。"""
    for name, block in (('SKILL.md', _skill_block()),
                        ('playbooks.md', _playbooks_block())):
        for flag in ('--content', '--declared-origin'):
            assert flag in block, f'{name} 的签名块里少了 {flag}'
        assert 'skeleton.py" --ledger' in block, \
            f'{name} 的 skeleton 还是旧的位置参数写法（应为 skeleton.py --ledger）'
        assert 'verify_quotes.py" --ledger' in block and 'canary.py" check' in block


# ---------------------------------------------------------------------------
# 同批收尾：bench_metrics.probe_independence 也不再白名单重搭（v6.158.10）
# ---------------------------------------------------------------------------

_BODY_A = ('工业和信息化部关于组织开展专精特新中小企业认定工作的通知。'
           '各地中小企业主管部门应于每年五月三十一日前完成申报受理，'
           '对首次通过认定的企业给予一次性奖励并纳入优质中小企业梯度培育库。') * 3
_BODY_B = ('本报讯 记者从省财政厅获悉，今年一季度全省一般公共预算收入同比增长，'
           '其中税收收入占比提高，重点领域支出保障有力，民生支出保持较快增长。') * 3


def test_probe_independence_passes_declared_origin_through():
    """fixture 里带 declared_origin 时，bench 探针必须与 provenance 直接算的一致。

    改之前 probe_independence 自己重搭五键白名单（title/url/tier/content/content_head），
    declared_origin / root_basis 全部被丢掉 → sohu 那条从 syndicated 掉成 aggregator、
    根源进 derivative。修法与 validate_report 那边（v6.158.7）同一处。
    """
    import bench_metrics as BM
    import provenance as PV

    srcs = [
        {"url": "https://www.sohu.com/a/123456_789", "title": "专精特新认定通知转载",
         "tier": 2, "content": _BODY_A, "declared_origin": "工业和信息化部"},
        {"url": "https://www.miit.gov.cn/zwgk/art_1.html", "title": "专精特新认定通知",
         "tier": 1, "content": _BODY_B},
    ]
    got = BM.probe_independence({"sources": srcs}, None)
    want = PV.independent_roots([dict(s) for s in srcs])
    assert want["role_counts"].get("syndicated") == 1, \
        f'样本没按声明判出 syndicated，断言会空转：{want["role_counts"]}'
    assert got["role_counts"] == want["role_counts"], \
        f'probe 丢字段了：probe={got["role_counts"]} provenance={want["role_counts"]}'
    assert got["independent_roots"] == want["roots"]
    assert got["derivative_roots"] == want["derivative_roots"]
    assert got["confirmed_roots"] == want["confirmed_roots"]