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
    python provenance_eval.py --signals [--json]   # 三种候选文本信号（v6.158.24 离线评估）
"""
from __future__ import annotations

import argparse
import json
import re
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


def _ngrams(text: str, n: int = 3) -> set:
    s = re.sub(r'\s+', '', str(text or ''))
    return {s[i:i + n] for i in range(max(0, len(s) - n + 1))}


def _skeleton(text: str) -> str:
    """掩掉数字 + 去标点空白（评审 §5.3 的「骨架」的最朴素版本）。"""
    s = re.sub(r'\d+', '#', str(text or ''))
    return re.sub(r'[，。、；：（）()\s%#]', '', s)


def _numbers(text: str) -> set:
    return set(re.findall(r'\d+(?:\.\d+)?', str(text or '')))


def _jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return round(len(a & b) / len(a | b), 3)


def signal_table(pairs: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """三种候选文本信号（v6.158.24 离线评估；只量不改 production 判据）。

    外部评审 §5/§11：「是否真的需要支持句匹配 / 骨架指纹 / 实体新颖度 —— 这些能力
    都必须通过已有基准证明增量价值」。在 36 对标注集上量：
    - jaccard：正文 3-gram Jaccard（近重复）
    - skeleton：掩掉数字后的 3-gram Jaccard（骨架）
    - shared_numbers：两边共有的数字 token 个数（实体/数字重合的粗代理）
    没有正文（body_of 为空）的对子三个信号都给 None（不是 0 —— 「没量到」≠「量出来是 0」）。
    """
    import provenance as PV
    pairs = list(pairs) if pairs is not None else load_pairs()
    rows: List[Dict[str, Any]] = []
    for p in pairs:
        a = PV.body_of(p.get('a') or {})
        b = PV.body_of(p.get('b') or {})
        base = {'id': p.get('id', ''), 'scene': p.get('scene', ''),
                'gold': p.get('gold_relation', '')}
        if not a or not b:
            rows.append(dict(base, jaccard=None, skeleton=None, shared_numbers=None))
            continue
        rows.append(dict(base,
                         jaccard=_jaccard(_ngrams(a), _ngrams(b)),
                         skeleton=_jaccard(_ngrams(_skeleton(a)), _ngrams(_skeleton(b))),
                         shared_numbers=len(_numbers(a) & _numbers(b))))
    return rows


def signal_summary(rows: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """按场景汇总 jaccard 的 min/max/mean（无正文的场景不出现在表里）。"""
    by: Dict[str, List[float]] = {}
    for r in rows:
        if r.get('jaccard') is None:
            continue
        by.setdefault(str(r.get('scene') or ''), []).append(float(r['jaccard']))
    return {k: {'n': len(v), 'min': min(v), 'max': max(v),
                'mean': round(sum(v) / len(v), 3)} for k, v in by.items()}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description='来源关系 36 对标注集评估（离线，不联网）')
    ap.add_argument('--json', action='store_true', help='输出机器可读 JSON')
    ap.add_argument('--path', default='', help='标注集路径（缺省 benchmarks/provenance_pairs.json）')
    ap.add_argument('--signals', action='store_true',
                    help='量三种候选文本信号（jaccard / skeleton / shared_numbers），不改判据')
    args = ap.parse_args(argv)
    pairs = load_pairs(args.path or None)
    if args.signals:
        rows = signal_table(pairs)
        summ = signal_summary(rows)
        if args.json:
            print(json.dumps({'rows': rows, 'summary': summ}, ensure_ascii=False, indent=2))
            return 0
        for scene, s in summ.items():
            print(f"  {scene:<16} n={s['n']} jaccard min={s['min']} max={s['max']} mean={s['mean']}")
        return 0
    res = evaluate(pairs)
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