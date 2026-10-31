# -*- coding: utf-8 -*-
"""定位 PIN_ANCHORS 指纹的现行号，输出漂移清单（只读，不改文件）。"""
import sys
from pathlib import Path

S = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(S / 'tests'))

from verify_boundary_pins import PIN_ANCHORS  # noqa: E402

drift = []
for (fname, lineno), frag in sorted(PIN_ANCHORS.items()):
    src = (S / fname).read_text(encoding='utf-8').splitlines()
    if lineno <= len(src) and frag in src[lineno - 1]:
        continue  # 未漂
    hits = [i for i, l in enumerate(src, 1) if frag in l]
    drift.append((fname, lineno, frag[:60], hits))

for fname, old, frag, hits in drift:
    print(f'{fname}:{old} -> 现行号 {hits} | {frag}')
print(f'\n漂移 {len(drift)} 条 / 共 {len(PIN_ANCHORS)} 条')
