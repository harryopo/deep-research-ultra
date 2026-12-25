# -*- coding: utf-8 -*-
"""v6.138：离线研究质量基准尺（对抗案例集 + 质量回归门）。

## 为什么给"尺子"写测试

尺子坏了比没有尺子更坏：它会给出一个看起来客观的绿灯。所以这里钉的不是
被测系统（呐喊系统由案例自己量），而是**尺子本身**四条性质：

1. 每个案例都写了判据（不能只有场景没有期望，那种案例永远 pass）
2. 每个案例都跑得出 verdict（探针不抛）
3. **夹具本身无噪声**——把缺陷去掉，同一套报表模板必须 0 issue。
   否则 fail 的可能是模板的锅，量出来的不是被测能力。
4. 回归门的方向对：pass→fail 拦、fail→pass 放、新案例不算回归

计数与基线漂移单独一条：基线文件与现跑的 verdict 必须一致，否则
`--assert-no-regression` 会拿一份过期地图指挥。
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import bench_metrics as B


# ---------------------------------------------------------------------------
# 案例集完整性
# ---------------------------------------------------------------------------

def test_case_set_is_well_formed():
    """每个案例都有探针、判据、能力名与理由——缺一样就不该进案例集。"""
    cases = B.load_cases()
    assert len(cases) >= 8, f'案例集只有 {len(cases)} 个，v6.138 基线是 8 个'
    for c in cases:
        assert c['probe'] in B.PROBES, f"{c['id']} 用了未知探针 {c['probe']}"
        assert c.get('expect'), f"{c['id']} 没有 expect——没有判据的案例永远 pass"
        assert c.get('capability'), f"{c['id']} 没写 capability，汇总会漏统计"
        assert c.get('why'), f"{c['id']} 没写 why，后来人看不出它在防什么"
        assert c.get('fix_version'), f"{c['id']} 没写 fix_version，缺口没人认领"


def test_every_case_yields_a_verdict():
    """全部案例跑得通，且 verdict 只有 pass / fail 两种。"""
    for c in B.load_cases():
        r = B.run_case(c)
        assert r['verdict'] in ('pass', 'fail'), r
        assert r['detail'], f"{c['id']} 没给出人话说明"


# ---------------------------------------------------------------------------
# 夹具无噪声（最重要的一条）
# ---------------------------------------------------------------------------

def test_clean_fixture_produces_zero_issues():
    """把一个**没有缺陷**的报告喂进同一套模板，校验器必须 0 issue。

    反过来验：如果干净夹具也报 issue，那么 A2/A3/A4 的 fail 就可能只是模板
    噪声，整个基准失去意义。这条曾经真的红过——`_section_missing` 把表格行
    排除在实质正文外，只给来源表时「来源」节判空壳，于是每个案例都带一条
    无关 issue。
    """
    clean = {
        'claims': [{
            'id': 'c1',
            'text': '该型号电池循环寿命为 1500 次',
            'status': 'verified',
            'topic': 'general',
            'scope': '厂商标称',
        }],
        'sources': [
            # v6.158.13：validate 的 weak 判定与 evidence_grade 同一把尺（confirmed 根源
            # ≥2）——「两个域名」只是按出版者推的 assumed 根源，不再算；干净夹具要给
            # 真正的独立依据（这里用显式声明的 canonical 根源 id）
            {'claim_id': 'c1', 'url': 'https://www.example-a.com/spec',
             'title': '某型号电池产品规格书', 'tier': 2,
             'evidence_root_id': 'doc:spec-sheet-a-2026'},
            {'claim_id': 'c1', 'url': 'https://www.example-b.org/report-2026',
             'title': '第三方电池寿命测试报告', 'tier': 2,
             'evidence_root_id': 'doc:third-party-test-2026'},
        ],
        'report': '该型号电池循环寿命为 1500 次 [1]。',
        'conclusion_extra': '选型时该指标可作为寿命门槛 [1]。',
    }
    with tempfile.TemporaryDirectory(prefix='dru-bench-clean-') as td:
        measured = B.probe_validate(clean, Path(td))
    assert measured['issues'] == [], f"夹具自带噪声：{measured['issues']}"


# ---------------------------------------------------------------------------
# 回归门方向
# ---------------------------------------------------------------------------

def _doc(*pairs):
    return {'cases': [{'id': i, 'verdict': v} for i, v in pairs]}


def test_gate_blocks_pass_to_fail():
    results = [{'id': 'A1', 'title': 't', 'verdict': 'fail', 'detail': 'd'}]
    regressions, improvements, new = B.compare(results, _doc(('A1', 'pass')))
    assert regressions and not improvements and not new


def test_gate_allows_improvement_without_blocking():
    results = [{'id': 'A1', 'title': 't', 'verdict': 'pass', 'detail': 'd'}]
    regressions, improvements, new = B.compare(results, _doc(('A1', 'fail')))
    assert not regressions and improvements and not new


def test_gate_treats_new_case_as_not_a_regression():
    """新增案例没有历史，不能算回归——否则每加一个案例门就红一次。"""
    results = [{'id': 'A9', 'title': 't', 'verdict': 'fail', 'detail': 'd'}]
    regressions, improvements, new = B.compare(results, _doc(('A1', 'pass')))
    assert not regressions and new == ['A9']


# ---------------------------------------------------------------------------
# 基线不许漂
# ---------------------------------------------------------------------------

def test_baseline_matches_current_run():
    """基线里记的 verdict 必须等于现跑结果。

    漂了意味着两种情况之一：有人改了案例没更新基线（门会拿旧地图指挥），
    或者被测代码变了（那正是基线要汇报的事，应该主动 `--write-baseline`
    并在 CHANGELOG 说明为什么退化）。
    """
    baseline = json.loads(B.BASELINE.read_text(encoding='utf-8'))
    old = {c['id']: c['verdict'] for c in baseline['cases']}
    now = {c['id']: B.run_case(c)['verdict'] for c in B.load_cases()}
    assert old == now, f'基线漂移：基线 {old} / 现跑 {now}'


def test_unmeasurable_metrics_are_null_not_zero():
    """量不到的指标写 null，不写 0。

    写 0 会把"还没做"伪装成"做得很差"，然后有人去优化一个不存在的指标。
    """
    results = [B.run_case(c) for c in B.load_cases()]
    level1 = B.summarize(results)['level1'] if 'level1' in B.summarize(results) \
        else B.summarize(results)
    assert level1['requirement_fulfillment'] is None
    assert level1['citation_precision'] is None
    assert 0.0 <= level1['case_pass_rate'] <= 1.0
