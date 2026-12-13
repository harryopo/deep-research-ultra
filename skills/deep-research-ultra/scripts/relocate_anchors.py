# -*- coding: utf-8 -*-
"""三表同步工具（B1 重构版）：行号平移后一键重写 CLAIMED/EQUIVALENT/PIN_ANCHORS。

## 用法
    python relocate_anchors.py [--dry-run] [--file tests/verify_boundary_pins.py]
    python relocate_anchors.py --help        # v6.133 起支持；此前 --help 会被当没看见并直接执行

## 算法（v6.131 重写，修 R6 实证的同指纹合并局限）

1. ast 解析三表（CLAIMED 4 元组 / EQUIVALENT 5 元组 / PIN_ANCHORS dict），
   不再用正则抓文本——条目跨行（EQUIVALENT 的 why 字符串）也不怕。
2. 以**锚点**为单位：每个唯一 (文件, 旧行号) 一个锚点，指纹取 PIN_ANCHORS 值。
3. 指纹在现行源码中找全部命中行；**同指纹多锚点按旧行号升序、命中行升序
   依次分配最近且未占用的行**——R5 实证局限：最近距离策略会把
   1132/1164 两个同指纹锚都吸到 1154（|1164-1154|=10 < |1164-1186|=22），
   破坏"两行各自钉位"的有意设计（见 verify_boundary_pins.py ANCHORS 注）。
4. 一次重写三表：CLAIMED/EQUIVALENT 的行号字段 + PIN_ANCHORS 的键，
   三表必然同步（此前元组表要 dead 反推法手改）。

## 已知边界
- 指纹在源码中命中 0 行 → 打 MISS 不动（该锚点行内容变了，需人工核对）。
- 无指纹的锚点（CLAIMED 有条目但 PIN_ANCHORS 无键，missing 测试会拦）跳过。
"""
import argparse
import ast
from collections import defaultdict
from pathlib import Path

S = Path(__file__).resolve().parent
DEFAULT_PF = S / 'tests' / 'verify_boundary_pins.py'


def _load_tables(text):
    """ast 解析三表，返回 {名字: (值, Assign节点)}。"""
    tree = ast.parse(text)
    tables = {}
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id in ('CLAIMED', 'EQUIVALENT', 'PIN_ANCHORS')):
            tables[node.targets[0].id] = (ast.literal_eval(node.value), node)
    return tables


def relocate(pf=DEFAULT_PF, dry_run=False, src_root=None):
    """主入口：读三表 → 定位 → 重写。返回 (moved, miss 列表)。"""
    src_root = src_root or pf.parents[1]
    text = pf.read_text(encoding='utf-8')
    tables = _load_tables(text)
    claimed, equiv, pins = (tables['CLAIMED'][0], tables['EQUIVALENT'][0],
                            tables['PIN_ANCHORS'][0])

    # 锚点集合：(file, old_line) → 指纹（来自 PIN_ANCHORS；同指纹多锚点各自带值）
    anchors = {}   # (file, old_line) → fingerprint
    for (f, old), fp in pins.items():
        anchors[(f, old)] = fp
    # CLAIMED/EQUIVALENT 里可能有 PIN_ANCHORS 没盖到的行号（missing 测试会拦）
    for e in list(claimed) + list(equiv):
        anchors.setdefault((e[0], e[1]), None)

    # 指纹 → 源码命中行
    src_cache = {}
    hits_by_key = {}   # (file, fingerprint) → 排序命中行列表
    misses = []
    for (f, old), fp in anchors.items():
        if fp is None:
            continue
        if f not in src_cache:
            src_cache[f] = (src_root / f).read_text(encoding='utf-8').splitlines()
        hits = [i + 1 for i, l in enumerate(src_cache[f]) if fp in l]
        if not hits:
            misses.append((f, old, fp[:40]))
            continue
        hits_by_key[(f, fp)] = sorted(hits)

    # 同指纹多锚点分配（按旧行号升序、命中行升序，贪心取最近未占用）
    by_key = defaultdict(list)
    for (f, old), fp in sorted(anchors.items(), key=lambda kv: kv[0][1]):
        if (f, fp) in hits_by_key:
            by_key[(f, fp)].append(old)
    mapping = {}
    for (f, fp), olds in by_key.items():
        used = set()
        for old in olds:
            cand = [h for h in hits_by_key[(f, fp)] if h not in used]
            if not cand:
                misses.append((f, old, '命中行已被同指纹锚点占满'))
                continue
            new = min(cand, key=lambda h: abs(h - old))
            used.add(new)
            mapping[(f, old)] = new

    # 重写：按 ast 定位每个行号字面量的 (行, 列)，从后往前替换
    tree = ast.parse(text)
    edits = []   # (lineno, col_offset, old_text, new_text)
    def _collect(tname, value_node):
        if tname == 'PIN_ANCHORS':
            for k_node in value_node.keys:
                key = ast.literal_eval(k_node)
                if key in mapping and mapping[key] != key[1]:
                    ln = k_node.elts[1]   # ('file', line) 的 line
                    edits.append((ln.lineno, ln.col_offset,
                                  str(key[1]), str(mapping[key])))
        else:
            for tup in value_node.elts:
                e = ast.literal_eval(tup)
                key = (e[0], e[1])
                if key in mapping and mapping[key] != key[1]:
                    ln = tup.elts[1]
                    edits.append((ln.lineno, ln.col_offset,
                                  str(key[1]), str(mapping[key])))
    for name, (val, node) in tables.items():
        _collect(name, node.value)

    moved = len(edits)
    if edits and not dry_run:
        lines = text.split('\n')
        for lineno, col, old_s, new_s in sorted(edits, reverse=True):
            i = lineno - 1
            line = lines[i]
            assert line[col:col + len(old_s)] == old_s, \
                f'{lineno}:{col} 处应为 {old_s!r}，实得 {line[col:col+len(old_s)]!r}'
            lines[i] = line[:col] + new_s + line[col + len(old_s):]
        pf.write_text('\n'.join(lines), encoding='utf-8', newline='')

    # 报告
    for (f, old), new in sorted(mapping.items()):
        if new != old:
            print(f'  moved: {f} {old}→{new}')
    for f, old, why in misses:
        print(f'  MISS: {f}:{old} {why}')
    print(f'{"[dry-run] " if dry_run else ""}edits: {moved}, miss: {len(misses)}')
    return moved, misses


def main(argv=None):
    # v6.133：改用 argparse。此前是手工扫 argv，`--help` 与拼错的参数都被静默忽略、
    # 然后**直接按写入模式执行**——一个会改写三张行号表的脚本，最不该有的行为
    # 就是"看不懂的参数当没看见"。默认仍是写入（与文档用法一致），
    # 但未知参数现在会以退出码 2 拒绝执行。
    ap = argparse.ArgumentParser(
        description='三表同步：行号平移后一键重写 CLAIMED/EQUIVALENT/PIN_ANCHORS')
    ap.add_argument('--dry-run', action='store_true',
                    help='只打印将要移动的锚点，不写文件')
    ap.add_argument('--file', default=str(DEFAULT_PF),
                    help='锚点表文件（默认 tests/verify_boundary_pins.py）')
    a = ap.parse_args(argv)
    relocate(pf=Path(a.file), dry_run=a.dry_run)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
