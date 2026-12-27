# -*- coding: utf-8 -*-
"""v6.158.20：36 对来源关系标注集 + FalseGreenRate 指标（外部评审 Q4）。

benchmarks/provenance_pairs.json：9 场景 × 4 对 = 36 对；
provenance_eval.evaluate() 用当前模型（provenance.dependency_relation）逐对判并算四个指标。
改模型/阈值时先跑一遍它——别让「假绿」悄悄回来。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import provenance as PV        # noqa: E402
import provenance_eval as PE   # noqa: E402

VALID = set(PV.DEPENDENCY_STATES)


def test_goldset_shape():
    pairs = PE.load_pairs()
    assert len(pairs) == 36, f'应为 9 场景 × 4 对 = 36，实得 {len(pairs)}'
    scenes = {}
    for p in pairs:
        for k in ('id', 'scene', 'claim', 'a', 'b', 'gold_relation', 'basis'):
            assert p.get(k), f'{p.get("id")} 缺 {k}'
        assert p['gold_relation'] in VALID, p['gold_relation']
        assert p['a'].get('url') and p['b'].get('url')
        assert p['a']['url'] != p['b']['url'], f'{p["id"]} 两个来源 URL 撞了'
        scenes[p['scene']] = scenes.get(p['scene'], 0) + 1
    assert len(scenes) == 9, scenes
    assert all(v == 4 for v in scenes.values()), scenes
    assert len({p['id'] for p in pairs}) == 36


def test_goldset_covers_gold_relations():
    pairs = PE.load_pairs()
    kinds = {p['gold_relation'] for p in pairs}
    assert kinds == VALID, f'gold 关系没覆盖全四态：{kinds}'
    # 同源/依赖 24 对（6 场景），独立 8 对（2 场景），未知 4 对（1 场景）
    assert sum(1 for p in pairs if p['gold_relation'] in PE.DEP) == 24
    assert sum(1 for p in pairs if p['gold_relation'] == 'INDEPENDENT_SUPPORTED') == 8
    assert sum(1 for p in pairs if p['gold_relation'] == 'UNKNOWN') == 4


def test_evaluate_metrics_snapshot():
    res = PE.evaluate()
    assert res['n'] == 36 and res['scenes'] == 9
    assert res['false_independence_rate'] == 0.0, '已知同源被明判成独立 → 假绿'
    assert res['false_merge_rate'] == 0.0, '独立的对子被并成同源信息'
    assert res['false_green_rate'] == 0.0
    assert res['false_green_count'] == 0
    assert res['counts'] == {'dependency_gold': 24, 'independent_gold': 8,
                             'green': 8, 'unknown': 8}
    # 唯一没认出来的是「同一通稿的改写版本」4 对（改写逃逸），如实记在 recall 里
    assert res['dependency_recall'] == round(20 / 24, 4)
    assert res['unknown_rate'] == round(8 / 36, 4)


def test_only_paraphrase_scene_is_missed():
    res = PE.evaluate()
    bad = [r for r in res['rows'] if r['gold'] != r['got']]
    assert len(bad) == 4
    assert all(r['scene'] == '同一通稿的改写版本' and r['got'] == 'UNKNOWN' for r in bad)


def test_eval_cli_json(capsys):
    rc = PE.main(['--json'])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload['n'] == 36 and payload['false_green_rate'] == 0.0