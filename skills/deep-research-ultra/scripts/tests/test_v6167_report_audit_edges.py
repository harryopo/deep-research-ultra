# -*- coding: utf-8 -*-
"""v6.167 回归：报告质量审计的边界与稳健性补丁。

钉住 v6.166.0 `report_audit` 段在真实回放与边界用例上暴露出的确证缺陷：

- D1 来源区标题变体识别（参考来源 / 参考文献 / 三级标题 / 全角空格）；
- D2 计划叶子空 id 不得进入 leaf_id 映射；
- D3 「方法+结果」混合章节不再被整节豁免无引用数字自查；
- 外加：空报告、损坏计划、散文里出现标题字样、登记表变体标题下的重复段跳过等稳健性用例。

本文件与 test_v6166_report_audit.py 互补：前者钉住 v6.166 主体口径，本文件只钉
v6.167 修复的边界，不重复既有断言。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import support_report as SR  # noqa: E402
from ledger import ResearchLedger  # noqa: E402
from plan import ResearchPlan, SubQuestion  # noqa: E402

REGISTRY = (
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


# ---------------------------------------------------------------------------
# D1. 来源区切分：标题变体识别
# ---------------------------------------------------------------------------

def test_cited_claim_ids_recognizes_source_heading_variants():
    """D1: 来源区标题为「参考来源/参考文献/三级标题/全角空格」时也要切分正文与登记表。

    修复前：`_cited_claim_ids` 硬编码 `find('## 来源')` / `find('## 参考资料')`，
    变体标题 idx=-1，tail 被判为空，正文引用到的 claim 全部落不进 cited_ids，
    统计上表现为 cited_claims=0、verified claim 全部 evidence_uncited。
    """
    url_to_claims = {
        'https://www.gov.cn/a.html': ['c1'],
        'https://www.example.org/b.html': ['c2'],
    }
    body = '正文引政策 [1]，引市场 [2]。\n'
    for heading in ['## 参考来源', '## 参考文献', '### 来源', '##　来源']:
        md = body + heading + '\n\n' + REGISTRY
        assert SR._cited_claim_ids(md, url_to_claims) == ['c1', 'c2'], heading
    # 裸编号登记表行（无方括号）同样兜底解析，口径与 claim_support._registry_map 对齐
    plain_registry = (
        '| 1 | 政策原文 | https://www.gov.cn/a.html |\n'
        '| 2 | 行业报告 | https://www.example.org/b.html |\n')
    md = body + '## 来源\n\n' + plain_registry
    assert SR._cited_claim_ids(md, url_to_claims) == ['c1', 'c2']
    # 没有来源标题时：tail 为空，不伪造引用映射
    assert SR._cited_claim_ids(body, url_to_claims) == []


def test_source_boundary_does_not_swallow_reference_prose_section():
    """裸「参考」不构成来源区：'## 参考方案' 这类正文标题不能被当成来源边界。"""
    md = '正文 [1] 见参考方案。\n\n## 参考方案\n\n还是正文段落。\n'
    assert SR._source_boundary(md) == -1
    assert SR._cited_claim_ids(md, {}) == []


def test_source_boundary_ignores_prose_mention():
    """散文里出现「## 来源」字样不是标题，不得被当成来源区边界。"""
    md = '正文里提到一句 ## 来源 的写法，它不是标题行。\n'
    assert SR._source_boundary(md) == -1


def test_build_stats_use_alternate_source_heading(tmp_path: Path):
    """D1 端到端：登记表标题为「参考来源」时，verified claim 应正确计入已引用。"""
    led, _, _ = _ledger(tmp_path)
    report = tmp_path / 'report.md'
    report.write_text(
        '# 报告\n\n## 执行摘要\n\n政策补贴 20% [1]，市场 30% [2]。\n\n'
        '## 参考来源\n\n' + REGISTRY,
        encoding='utf-8')
    payload = SR.build(str(led.root), str(report))
    stats = payload['report_audit']['stats']
    assert stats['cited_claims'] == 2
    assert stats['verified_claims_total'] == 2
    assert stats['verified_claims_cited'] == 2
    assert stats['uncited_verified_claims'] == 0


# ---------------------------------------------------------------------------
# D2. 计划叶子空 id
# ---------------------------------------------------------------------------

def test_plan_coverage_empty_leaf_id_does_not_absorb_unmarked_claim(tmp_path: Path):
    """D2: leaf.id 为空串时不得进入 id_map。

    修复前：空 id 也写进 id_map['']，账本里没有 leaf_id 的 claim（leaf_id 为 ''）
    会被错挂到这个空叶子上，把 no_evidence 的叶子虚标成 covered。
    """
    plan = ResearchPlan(topic='t', dimensions=[], issue_tree=[
        SubQuestion(id='q1', question='主题 — 政策'),
        SubQuestion(id='', question='主题 — 市场'),
    ])
    p = tmp_path / 'plan.json'
    plan.save(str(p))
    claims = [{'id': 'a', 'topic': '政策', 'status': 'verified', 'leaf_id': ''}]
    cov = SR.plan_coverage(str(p), claims, ['a'])
    rows = cov['rows']
    assert rows[0]['claims'] == 1 and rows[0]['status'] == 'covered'
    assert rows[1]['claims'] == 0 and rows[1]['status'] == 'no_evidence'


# ---------------------------------------------------------------------------
# D3. 混合章节不再整节豁免
# ---------------------------------------------------------------------------

def test_meta_section_mixed_results_not_exempt_but_pure_method_still_is():
    """D3: 「评估方法与结果」这类方法+结论混合章节不再整节豁免；纯方法/附录仍豁免。

    修复前：裸关键词子串命中「方法」就整节跳过，结论段里的无引用百分比被漏报。
    """
    mixed = ('# 报告\n\n## 评估方法与结果\n\n'
             '测试集规模达到 5000 条样本，准确率 92%。\n')
    hits = SR._uncited_quantitative(mixed)
    assert len(hits) == 1
    assert hits[0]['numbers'] == ['92%']

    pure = ('# 报告\n\n## 调研方法\n\n过程统计：来源域名互斥度 100%。\n\n'
            '## 附录 A：账本\n\n账本共收录 42 条 claim。\n')
    assert SR._uncited_quantitative(pure) == []


# ---------------------------------------------------------------------------
# 既有口径回归：invalid leaf_id 退回 topic、重复段跳过来源区变体标题
# ---------------------------------------------------------------------------

def test_plan_coverage_invalid_leaf_id_falls_back_to_topic(tmp_path: Path):
    """leaf_id 对不上时退回 topic 映射；未被正文引用的 verified claim 记 evidence_uncited。"""
    plan = ResearchPlan(topic='t', dimensions=[], issue_tree=[
        SubQuestion(id='q1', question='主题 — 政策'),
        SubQuestion(id='q2', question='主题 — 市场'),
    ])
    p = tmp_path / 'plan.json'
    plan.save(str(p))
    claims = [{'id': 'a', 'topic': '市场', 'status': 'verified', 'leaf_id': 'ZZZ'}]
    cov = SR.plan_coverage(str(p), claims, [])
    assert cov['mapping'] == 'topic'
    assert cov['rows'][0]['status'] == 'no_evidence'
    assert cov['rows'][1]['status'] == 'evidence_uncited'
    assert cov['rows'][1]['uncited_verified_ids'] == ['a']


def test_duplicate_paragraphs_skip_reference_source_section():
    """来源区用「参考来源」标题时，区内段落同样不计入重复段。"""
    para = ('这是一段足够长的重复段落，用来测试规范化空白之后的重复检测，'
            '它明确超过四十个字并且会在两处完整出现。')
    md = f'# 报告\n\n## 参考来源\n\n{para}\n\n## 后记\n\n{para}\n'
    assert SR._duplicate_paragraphs(md) == []


# ---------------------------------------------------------------------------
# 稳健性：空报告 / 损坏计划 / 可序列化 / exit 0
# ---------------------------------------------------------------------------

def test_report_audit_blank_report_and_corrupt_plan_are_nonfatal(tmp_path: Path):
    """空报告、损坏计划 JSON 不抛异常；诊断恒 exit 0，计划错误只写进 coverage 错误字段。"""
    led = ResearchLedger(str(tmp_path / 'ledger')).init()
    c = led.add_claim('说法', topic='t', status='verified')
    led.add_source(c['id'], 'https://x.com/a', 'a')
    blank = tmp_path / 'blank.md'
    blank.write_text('', encoding='utf-8')
    bad = tmp_path / 'bad.json'
    bad.write_text('{broken', encoding='utf-8')

    payload = SR.build(str(led.root), str(blank), plan_path=str(bad))
    aud = payload['report_audit']
    assert aud['checked'] is True
    cov = aud['plan_coverage']
    assert cov['available'] is False
    assert '计划读取失败' in cov['error']
    json.dumps(payload, ensure_ascii=False)  # 输出结构必须可序列化

    rc = SR.main(['--ledger', str(led.root), '--report', str(blank),
                  '--plan', str(bad)])
    assert rc == 0  # 诊断不是门禁：有缺口、有损坏也不改变退出码
