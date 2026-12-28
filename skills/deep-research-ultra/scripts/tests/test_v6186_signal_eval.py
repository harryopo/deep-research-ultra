# -*- coding: utf-8 -*-
"""v6.158.24：三种候选文本信号在 36 对标注集上的离线评估（只量不改判据）。

外部评审 §11：「是否真的需要支持句匹配 / 骨架指纹 / 实体新颖度 —— 这些能力都必须
通过已有基准证明增量价值」。本文件钉住这次评估的**负结果**（不是好消息，但重要）：

1. 「同一通稿的改写版本」（gold 同源）的 jaccard 很低（mean 0.046）—— 与
   「同一事件的独立采访」（gold 独立，mean 0.055）处于同一水平 → 文本相似度识别不了改写；
2. 「相同模板但不同事实根源」（gold 独立）与「同一调查数据的不同分析」（gold 依赖）
   的 jaccard 区间重叠 → 任何阈值都会把独立的模板文误判成依赖，同时仍抓不到改写。
结论：这三种信号在现有标注集上**没有证明增量价值**，不进 production 判据。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import provenance_eval as PE  # noqa: E402


def _rows():
    return PE.signal_table()


def _by_scene(rows, scene):
    return [r for r in rows if r['scene'] == scene]


def test_signal_table_shape():
    rows = _rows()
    assert len(rows) == 36
    none_rows = [r for r in rows if r['jaccard'] is None]
    assert len(none_rows) == 4, '只有「信息不足」那 4 对没有正文 → 三个信号 None（不是 0）'
    assert all(r['scene'] == '信息不足、真实关系未知' for r in none_rows)
    for r in rows:
        if r['jaccard'] is not None:
            assert 0.0 <= r['jaccard'] <= 1.0
            assert 0.0 <= r['skeleton'] <= 1.0
            assert isinstance(r['shared_numbers'], int)


def test_paraphrase_not_separable_from_independent_interviews():
    """改写场景的相似度不高于独立采访——相似度判不出改写。"""
    rows = _rows()
    para = [r['jaccard'] for r in _by_scene(rows, '同一通稿的改写版本')]
    indep = [r['jaccard'] for r in _by_scene(rows, '同一事件的独立采访')]
    assert max(para) < 0.10
    assert sum(para) / len(para) <= sum(indep) / len(indep) + 0.01, \
        '改写场景并不比独立采访更像 → 阈值分不开这两类'


def test_template_and_survey_scenes_overlap():
    """模板独立（gold 独立）与调查依赖（gold 依赖）的相似度区间重叠。"""
    rows = _rows()
    tmpl = [r['jaccard'] for r in _by_scene(rows, '相同模板但不同事实根源')]
    surv = [r['jaccard'] for r in _by_scene(rows, '同一调查数据的不同分析')]
    assert max(tmpl) >= min(surv), '区间不重叠的话阈值或许可分——实测重叠，这里钉住'


def test_signal_summary_and_cli(capsys):
    rows = _rows()
    summ = PE.signal_summary(rows)
    assert '逐字转载' in summ and summ['逐字转载']['min'] == 1.0
    assert '信息不足、真实关系未知' not in summ      # 无正文的场景不进表
    rc = PE.main(['--signals', '--json'])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert len(payload['rows']) == 36 and '逐字转载' in payload['summary']