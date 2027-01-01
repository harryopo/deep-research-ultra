# -*- coding: utf-8 -*-
"""v6.166.0 回归：报告质量审计（非官方诊断，不是门禁）。

覆盖：全正文引用自查（不止手写段）、无引用量化数字、计划叶子覆盖矩阵、
重复段落，以及 support_report CLI 的 --plan 参数与“仍为 exit 0”的契约。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import claim_support as CS          # noqa: E402
import support_report as SR         # noqa: E402
from ledger import ResearchLedger   # noqa: E402
from plan import ResearchPlan, SubQuestion  # noqa: E402

REPORT_HEAD = '# 测试报告\n\n## 执行摘要\n\n'
REGISTRY = (
    '\n## 来源\n\n'
    '| 编号 | 标题 | URL |\n|---|---|---|\n'
    '| [1] | 政策原文 | https://www.gov.cn/a.html |\n'
    '| [2] | 行业报告 | https://www.example.org/b.html |\n'
)


def _ledger(tmp_path: Path):
    led = ResearchLedger(str(tmp_path / 'ledger')).init()
    c1 = led.add_claim('政策规定补贴比例为 20%', topic='政策',
                       status='verified', leaf_id='L1')
    led.add_source(c1['id'], 'https://www.gov.cn/a.html', '政策原文')
    c2 = led.add_claim('市场规模增长 30%', topic='市场',
                       status='verified', leaf_id='L2')
    led.add_source(c2['id'], 'https://www.example.org/b.html', '行业报告')
    return led, c1, c2


def _plan(tmp_path: Path, leaves):
    plan = ResearchPlan(
        topic='测试主题',
        dimensions=['政策', '市场'],
        issue_tree=[SubQuestion(id=f'q_{i}', question=f'测试主题 — {q}')
                    for i, q in enumerate(leaves, 1)],
    )
    p = tmp_path / 'plan.json'
    plan.save(str(p))
    return p


def _report(tmp_path: Path, body: str) -> Path:
    p = tmp_path / 'report.md'
    p.write_text(REPORT_HEAD + body + REGISTRY, encoding='utf-8')
    return p


# ---------------------------------------------------------------------------
# 一、claim_support.check_body：全正文口径
# ---------------------------------------------------------------------------

def test_check_body_catches_non_handwritten_section(tmp_path):
    """手写段之外的行业分析段落，带引用数字超出 claim 也要报。"""
    led, _, _ = _ledger(tmp_path)
    claims, url_to_claims = CS._load_ledger(str(led.root))
    report_md = (
        '# 报告\n\n## 执行摘要\n\n很短的一句。\n\n'
        '## 行业分析\n\n市场规模增长 45% [1]。\n'
        '| 项目 | 120 亿元 [1] |\n|---|---|\n'
        '## 来源\n\n| [1] | 政策原文 | https://www.gov.cn/a.html |\n'
    )
    p = tmp_path / 'report.md'
    p.write_text(report_md, encoding='utf-8')
    reg = CS._registry_map(report_md, url_to_claims)
    hand_checked, hand_findings = CS.check(report_md, claims, reg)
    assert hand_checked == 0 and hand_findings == []
    checked, findings = CS.check_body(report_md, claims, reg)
    assert checked == 1
    assert findings and findings[0]['number'] == '45%'
    assert findings[0]['section'] == '行业分析'


def test_check_body_skips_source_table_and_placeholder(tmp_path):
    led, _, _ = _ledger(tmp_path)
    claims, url_to_claims = CS._load_ledger(str(led.root))
    md = (
        '# 报告\n\n## 分析\n\n增长 45% [1]。\n【待写】补贴 99% [1]\n'
        '| 表格 | 88% [1] |\n'
        '## 来源\n\n| [1] | 政策原文 | https://www.gov.cn/a.html |\n'
    )
    reg = CS._registry_map(md, url_to_claims)
    checked, findings = CS.check_body(md, claims, reg)
    assert checked == 1
    assert len(findings) == 1


def test_check_body_qualitative_scope_widened_in_body(tmp_path):
    led = ResearchLedger(str(tmp_path / 'ledger')).init()
    c = led.add_claim('部分企业可申请补贴', topic='政策', status='verified')
    led.add_source(c['id'], 'https://www.gov.cn/a.html', '政策原文')
    claims, url_to_claims = CS._load_ledger(str(led.root))
    md = ('# 报告\n\n## 对比\n\n所有企业都能申请补贴 [1]。\n'
          '## 来源\n\n| [1] | 政策原文 | https://www.gov.cn/a.html |\n')
    reg = CS._registry_map(md, url_to_claims)
    _, findings = CS.check_body(md, claims, reg)
    assert any(f.get('kind') == 'scope_widened' for f in findings)


# ---------------------------------------------------------------------------
# 二、无引用量化数字 + 重复段落
# ---------------------------------------------------------------------------

def test_uncited_quantitative_flags_numbers_without_citation(tmp_path):
    md = (
        '# 报告\n\n## 执行摘要\n\n预计规模达到 120 亿元。\n\n'
        '## 分析\n\n带引用的 30% [1] 不算。\n\n'
        '（推算：1.8→1.35 万元）不算。\n\n'
        '2026 年启动，没有量化单位也不算。\n'
        '## 调研方法\n\n账本事实：来源域名互斥度 100%。\n'
        '## 来源\n\n| [1] | 标题 | https://example.org/a.html |\n'
    )
    findings = SR._uncited_quantitative(md)
    assert len(findings) == 1
    assert findings[0]['numbers'] == ['120 亿元']
    assert findings[0]['section'] == '执行摘要'


def test_duplicate_paragraphs_detected_and_short_paragraphs_ignored():
    para = ('这是一段足够长的重复段落，用来测试规范化空白之后的重复检测，'
            '它明确超过四十个字并且会在报告的两个不同章节里完整出现两次。')
    md = f'# 报告\n\n## 甲\n\n{para}\n\n## 乙\n\n{para}\n\n短段落。\n\n短段落。\n'
    dups = SR._duplicate_paragraphs(md)
    assert len(dups) == 1
    assert '重复段落' in dups[0]['text']


# ---------------------------------------------------------------------------
# 三、计划叶子覆盖矩阵
# ---------------------------------------------------------------------------

def test_plan_coverage_leaf_id_alias_and_citation(tmp_path):
    led, _, c2 = _ledger(tmp_path)
    plan = _plan(tmp_path, ['政策', '市场', '竞争格局'])
    report = _report(tmp_path, '## 政策\n\n补贴比例为 20% [1]。\n')
    md = report.read_text(encoding='utf-8')
    _, url_to_claims = CS._load_ledger(str(led.root))
    cited = SR._cited_claim_ids(md, url_to_claims)
    cov = SR.plan_coverage(str(plan), led.claims(), cited)
    assert cov['available'] is True
    assert cov['mapping'] == 'leaf_id'
    states = [r['status'] for r in cov['rows']]
    assert states == ['covered', 'evidence_uncited', 'no_evidence']
    assert cov['summary']['covered'] == 1
    assert cov['summary']['evidence_uncited'] == 1
    assert cov['summary']['no_evidence'] == 1
    assert cov['rows'][1]['uncited_verified_ids'] == [c2['id']]


def test_plan_coverage_unverified_only_and_empty_ledger(tmp_path):
    led = ResearchLedger(str(tmp_path / 'ledger')).init()
    c = led.add_claim('待核实的说法', topic='政策', status='pending', leaf_id='L1')
    led.add_source(c['id'], 'https://www.gov.cn/a.html', '政策原文')
    plan = _plan(tmp_path, ['政策', '市场'])
    report = _report(tmp_path, '## 政策\n\n待核实 [1]。\n')
    md = report.read_text(encoding='utf-8')
    _, url_to_claims = CS._load_ledger(str(led.root))
    cov = SR.plan_coverage(str(plan), led.claims(),
                           SR._cited_claim_ids(md, url_to_claims))
    assert cov['rows'][0]['status'] == 'unverified_only'
    assert cov['rows'][1]['status'] == 'no_evidence'

    led2 = ResearchLedger(str(tmp_path / 'ledger2')).init()
    cov2 = SR.plan_coverage(str(plan), led2.claims(), [])
    assert cov2['mapping'] == 'empty'
    assert all(r['status'] == 'no_evidence' for r in cov2['rows'])


def test_plan_coverage_topic_fallback_and_unmapped(tmp_path):
    led = ResearchLedger(str(tmp_path / 'ledger')).init()
    c = led.add_claim('政策规定补贴 20%', topic='政策', status='verified')
    led.add_source(c['id'], 'https://www.gov.cn/a.html', '政策原文')
    plan = _plan(tmp_path, ['政策', '市场'])
    report = _report(tmp_path, '## 政策\n\n补贴 20% [1]。\n')
    md = report.read_text(encoding='utf-8')
    _, url_to_claims = CS._load_ledger(str(led.root))
    cited = SR._cited_claim_ids(md, url_to_claims)
    cov = SR.plan_coverage(str(plan), led.claims(), cited)
    assert cov['mapping'] == 'topic'
    assert cov['rows'][0]['status'] == 'covered'
    assert cov['rows'][1]['status'] == 'no_evidence'

    # topic 既不匹配维度也不匹配 leaf_id → 不猜，统一 unknown
    led2 = ResearchLedger(str(tmp_path / 'ledger2')).init()
    c2 = led2.add_claim('无关主题', topic='完全无关', status='verified')
    led2.add_source(c2['id'], 'https://www.gov.cn/a.html', '政策原文')
    cov2 = SR.plan_coverage(str(plan), led2.claims(), [])
    assert cov2['mapping'] == 'none'
    assert all(r['status'] == 'unknown' for r in cov2['rows'])


def test_plan_coverage_bad_plan_returns_error_not_raise(tmp_path):
    led, _, _ = _ledger(tmp_path)
    cov = SR.plan_coverage(str(tmp_path / 'nope.json'), led.claims(), [])
    assert cov['available'] is False
    assert '计划读取失败' in cov['error']


# ---------------------------------------------------------------------------
# 四、support_report.build / render / CLI
# ---------------------------------------------------------------------------

def test_build_includes_report_audit_and_plan_actions(tmp_path):
    led, _, _ = _ledger(tmp_path)
    plan = _plan(tmp_path, ['政策', '市场', '竞争格局'])
    report = _report(
        tmp_path,
        '## 政策\n\n补贴比例为 20% [1]。\n\n'
        '## 市场\n\n市场规模达到 999 亿元。\n\n'
        '重复段落：这是一段足够长的文字用于测试重复检测，长度超过四十个字，'
        '并且会在报告里出现两次用于检查。\n\n'
        '重复段落：这是一段足够长的文字用于测试重复检测，长度超过四十个字，'
        '并且会在报告里出现两次用于检查。\n',
    )
    payload = SR.build(str(led.root), str(report), plan_path=str(plan))
    audit = payload['report_audit']
    assert audit['checked'] is True
    assert '不是官方' in audit['scope_note']
    assert audit['stats']['verified_claims_total'] == 2
    assert audit['stats']['verified_claims_cited'] == 1
    # 正文未引用数字 + 未引用已验证证据 + 无证据叶子 + 重复段
    assert audit['uncited_quantitative']['count'] == 1
    assert audit['duplicate_paragraphs']
    text = '\n'.join(audit['priority_actions'])
    assert 'L2' in text and 'L3' in text
    assert '未挂 [N]' in text
    md = SR.render_md(payload)
    assert '报告质量审计（非官方、非门禁）' in md
    assert '计划覆盖（映射 leaf_id）' in md
    assert '优先动作' in md


def test_support_report_cli_plan_flag_and_exit_zero(tmp_path):
    led, _, _ = _ledger(tmp_path)
    plan = _plan(tmp_path, ['政策', '市场'])
    report = _report(tmp_path, '## 政策\n\n补贴比例为 20% [1]。\n')
    out_md = tmp_path / 'diag.md'
    out_json = tmp_path / 'diag.json'
    rc = SR.main(['--ledger', str(led.root), '--report', str(report),
                  '--plan', str(plan), '--out', str(out_md),
                  '--json', str(out_json)])
    assert rc == 0                      # 诊断不是门禁：有缺口也 exit 0
    data = json.loads(out_json.read_text(encoding='utf-8'))
    assert data['report_audit']['plan_coverage']['available'] is True
    assert data['report_audit']['plan_coverage']['summary']['total'] == 2
    assert '报告质量审计' in out_md.read_text(encoding='utf-8')


def test_report_audit_missing_report_and_missing_plan(tmp_path):
    led, _, _ = _ledger(tmp_path)
    payload = SR.build(str(led.root), str(tmp_path / 'missing.md'))
    assert payload['report_audit']['checked'] is False
    assert '报告不存在' in payload['report_audit']['error']

    report = _report(tmp_path, '## 政策\n\n补贴比例为 20% [1]。\n')
    payload2 = SR.build(str(led.root), str(report))
    assert payload2['report_audit']['plan_coverage']['available'] is False
    assert payload2['report_audit']['plan_coverage']['reason'] == '未提供 --plan'
