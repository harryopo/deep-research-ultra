#!/usr/bin/env python3
"""provenance_eval.py — 36 对来源关系标注集 + 指标（外部评审 Q4 / v6.158.20）

标注集在 `benchmarks/provenance_pairs.json`：9 场景 × 4 对 = 36 对，每对给
claim + 来源 A + 来源 B + gold_relation（SHARED_ORIGIN / LIKELY_DEPENDENT /
INDEPENDENT_SUPPORTED / UNKNOWN）+ basis（gold 的依据：署名/原始文件/采访与数据来源）。
本脚本用当前模型（`provenance.dependency_relation`）逐对判，再算四个指标：

- False Independence Rate  真实同源（含派生依赖）被明判成「独立」的比例
- False Merge Rate         真实独立被明判成「同源」的比例
- Dependency Recall        已知同源/依赖关系被识别出来的比例
- Unknown Rate             模型给 UNKNOWN 的比例
外加交付指标 FalseGreenRate = 误判为独立的条数 / 模型判独立的条数（没错时显示 0.0；
一个绿的都没有时显示 None，并同时报 green_count —— 不能靠全降级刷出虚假安全）。

用法:
    python provenance_eval.py [--json] [--path <标注集.json>]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

GOLDSET = SCRIPTS.parent / 'benchmarks' / 'provenance_pairs.json'
DEP = ('SHARED_ORIGIN', 'LIKELY_DEPENDENT')


def load_pairs(path: Optional[str] = None) -> List[Dict[str, Any]]:
    p = Path(path) if path else GOLDSET
    data = json.loads(p.read_text(encoding='utf-8'))
    pairs = data.get('pairs') if isinstance(data, dict) else data
    return list(pairs or [])


def _rate(num: int, den: int) -> Optional[float]:
    return round(num / den, 4) if den else None


def evaluate(pairs: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """对标注集逐对跑 `provenance.dependency_relation`，汇总指标（v6.158.20）。"""
    import provenance as PV
    pairs = list(pairs) if pairs is not None else load_pairs()
    rows = []
    for p in pairs:
        got = PV.dependency_relation(p.get('a') or {}, p.get('b') or {})
        rows.append({'id': p.get('id', ''), 'scene': p.get('scene', ''),
                     'gold': p.get('gold_relation', ''), 'got': got})
    n = len(rows)
    dep_gold = [r for r in rows if r['gold'] in DEP]
    ind_gold = [r for r in rows if r['gold'] == 'INDEPENDENT_SUPPORTED']
    green = [r for r in rows if r['got'] == 'INDEPENDENT_SUPPORTED']

    false_ind = sum(1 for r in dep_gold if r['got'] == 'INDEPENDENT_SUPPORTED')
    false_merge = sum(1 for r in ind_gold if r['got'] == 'SHARED_ORIGIN')
    dep_hit = sum(1 for r in dep_gold if r['got'] in DEP)
    unknown = sum(1 for r in rows if r['got'] == 'UNKNOWN')
    wrong_green = sum(1 for r in green if r['gold'] != 'INDEPENDENT_SUPPORTED')

    return {
        'n': n,
        'scenes': len({r['scene'] for r in rows}),
        'counts': {
            'dependency_gold': len(dep_gold),
            'independent_gold': len(ind_gold),
            'green': len(green),
            'unknown': unknown,
        },
        'dependency_recall': _rate(dep_hit, len(dep_gold)),
        'false_independence_rate': _rate(false_ind, len(dep_gold)),
        'false_merge_rate': _rate(false_merge, len(ind_gold)),
        'unknown_rate': _rate(unknown, n),
        'false_green_rate': _rate(wrong_green, len(green)),
        'false_green_count': wrong_green,
        'rows': rows,
    }


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description='来源关系 36 对标注集评估（离线，不联网）')
    ap.add_argument('--json', action='store_true', help='输出机器可读 JSON')
    ap.add_argument('--path', default='', help='标注集路径（缺省 benchmarks/provenance_pairs.json）')
    args = ap.parse_args(argv)
    res = evaluate(load_pairs(args.path or None))
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    c = res['counts']
    print(f"来源关系标注集：{res['n']} 对 / {res['scenes']} 场景")
    print(f"  dependency_recall        {res['dependency_recall']}（{c['dependency_gold']} 对同源/依赖）")
    print(f"  false_independence_rate  {res['false_independence_rate']}")
    print(f"  false_merge_rate         {res['false_merge_rate']}（{c['independent_gold']} 对独立）")
    print(f"  unknown_rate             {res['unknown_rate']}")
    print(f"  false_green_rate         {res['false_green_rate']}"
          f"（误绿 {res['false_green_count']} / 绿 {c['green']}）")
    for r in res['rows']:
        if r['gold'] != r['got']:
            print(f"  Δ {r['id']} {r['scene']}: gold={r['gold']} got={r['got']}")
    return 0


if __name__ == '__main__':
    sys.exit(main())