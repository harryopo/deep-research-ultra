# -*- coding: utf-8 -*-
"""B1（v6.131）：relocate 全表同步——三表一次重写 + 同指纹多锚点不合并。

R6 实证两个坑：①relocate 旧版只认 PIN_ANCHORS 字典，CLAIMED/EQUIVALENT
元组表要 dead 反推法手改；②最近距离策略把同指纹双锚（1132/1164 两条
explicit_sources 拷贝）都吸到 1154。本文件钉住修复后的行为。
"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

from relocate_anchors import relocate

SHIFT = 22   # R6 场景：research.py 908 区域加 12 行、759 区域加 10 行


def _make_shifted_copy(tmp_path):
    """拷贝真三表到 tmp，把 research.py 条目行号全部 -22（模拟平移前旧态）。"""
    tests_dir = tmp_path / 'tests'
    tests_dir.mkdir(parents=True)
    src = SCRIPTS / 'tests' / 'verify_boundary_pins.py'
    text = src.read_text(encoding='utf-8')
    out = []
    for line in text.split('\n'):
        # 只扰动 research.py 条目：元组行 ("research.py", <num>, 与键行 ('research.py', <num>):
        stripped = line.lstrip()
        for q in ('("research.py", ', "('research.py', "):
            if stripped.startswith(q):
                j = line.index(q) + len(q)
                k = j
                while line[k].isdigit():
                    k += 1
                old = int(line[j:k])
                line = line[:j] + str(old - SHIFT) + line[k:]
                break
        out.append(line)
    pf = tests_dir / 'verify_boundary_pins.py'
    pf.write_text('\n'.join(out), encoding='utf-8', newline='')
    return pf


def test_relocate_rewrites_all_three_tables(tmp_path):
    """行号 -22 的三表 → relocate 一次修回；三表同步（v692 两个断言都过）。"""
    pf = _make_shifted_copy(tmp_path)
    moved, miss = relocate(pf=pf, src_root=SCRIPTS)
    assert miss == [], f'不应有 MISS：{miss}'
    # 真三表中 research.py 条目共 14 处行号（CLAIMED 11 + EQUIVALENT 1 + 键 14）
    assert moved >= 14, f'重写条目数不足：{moved}'
    text = pf.read_text(encoding='utf-8')
    import ast
    tables = {}
    for node in ast.parse(text).body:
        if (isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id in ('CLAIMED', 'EQUIVALENT', 'PIN_ANCHORS')):
            tables[node.targets[0].id] = ast.literal_eval(node.value)
    # 每条 research.py 锚点行号回到现行值：指纹必须命中该行
    src = {f: (SCRIPTS / f).read_text(encoding='utf-8').splitlines()
           for f in ('research.py',)}
    claimed_keys = {(e[0], e[1]) for e in tables['CLAIMED'] if e[0] == 'research.py'}
    for (f, ln) in claimed_keys:
        fp = tables['PIN_ANCHORS'].get((f, ln))
        assert fp, f'CLAIMED {f}:{ln} 无指纹'
        assert fp in src[f][ln - 1], f'{f}:{ln} 指纹不在此行'


def test_same_fingerprint_anchors_not_merged(tmp_path):
    """同指纹双锚（explicit_sources 两份拷贝）各归各位，不被合并到同一行。"""
    pf = _make_shifted_copy(tmp_path)
    relocate(pf=pf, src_root=SCRIPTS)
    text = pf.read_text(encoding='utf-8')
    import ast
    for node in ast.parse(text).body:
        if (isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id == 'PIN_ANCHORS'):
            pins = ast.literal_eval(node.value)
    fp = "if not engine.has_capability('search') and name not in explicit_sources:"
    keys = sorted(k[1] for k in pins if k[0] == 'research.py'
                  and pins[k] == fp)
    # 双锚真实位置动态获取（行号随 research.py 演进平移，断言写死会过时）
    src = (SCRIPTS / 'research.py').read_text(encoding='utf-8').splitlines()
    truth = [i + 1 for i, l in enumerate(src) if fp in l]
    assert len(truth) == 2, f'源码应恰有两处 explicit_sources 拷贝：{truth}'
    assert keys == sorted(truth), f'同指纹双锚应各归各位 {truth}，实得 {keys}'
    # 各归各位的硬断言：两个键不同行（合并局限回归即挂）
    assert len(set(keys)) == 2
