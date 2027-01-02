# -*- coding: utf-8 -*-
"""v6.168.0 回归：计划叶子别名护栏 + 内联 markdown 链接引用识别。

钉住两项确证缺陷（修复前下列用例失败，修复后通过）：

- D1 计划叶子顺序别名（L1/L2…）对不相干计划也会命中，造成假覆盖：
  `plan_coverage` 此前把 L{i}/l{i} 写成无条件顺序别名，主题完全不相干的计划
  配上带别名 leaf_id 的账本，claim 仍被判 covered。修复后别名必须通过主题佐证
  （claim topic 与计划 topic / 叶子 question / 叶子维度双向包含，大小写不敏感）
  才计入覆盖；不能佐证的别名记入 `alias_unconfirmed`，叶子按 unknown/no_evidence
  处理，并在优先动作里给出人话提示。
- D2 正文内联 markdown 链接 `[文本](https://...)` 作引用时识别不到：
  `_cited_claim_ids` 只认登记表 [N]，`_uncited_quantitative` 只把含 [N] 的行
  视为已挂引用。修复后正文内联链接 URL 命中账本同样计入 cited claim；
  无引用数字自查对命中账本的内联链接行予以豁免（不传 url_to_claims 时口径不变）。

本文件只钉 v6.168 新增口径，不重复 v6166/v6167 既有断言。
"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import claim_support as CS          # noqa: E402
import support_report as SR         # noqa: E402
from ledger import ResearchLedger   # noqa: E402
from plan import ResearchPlan, SubQuestion  # noqa: E402

RELEVANT_TOPIC = '深圳市专精特新中小企业申报与奖补'
IRRELEVANT_TOPIC = 'Anthropic Streamable HTTP 工程中的具体实现方案'


def _plan_file(tmp_path: Path, topic: str, questions: list[str],
               ids: list[str] | None = None):
    ids = ids or [f'q_{i}' for i in range(len(questions))]
    plan = ResearchPlan(
        topic=topic,
        dimensions=[q.split(' — ')[-1] for q in questions],
        issue_tree=[SubQuestion(id=qid, question=q)
                    for qid, q in zip(ids, questions)],
    )
    p = tmp_path / 'plan.json'
    plan.save(str(p))
    return p


def _claim(cid: str, topic: str, leaf_id: str, status: str = 'verified'):
    return {'id': cid, 'topic': topic, 'leaf_id': leaf_id, 'status': status}


# ---------------------------------------------------------------------------
# D1. 顺序别名护栏
# ---------------------------------------------------------------------------

def test_alias_corroborated_by_leaf_question_still_covered(tmp_path: Path):
    """D1：好计划主题对得上时，别名 L1/L2 仍计入覆盖（真实 v6163 形态回归）。

    修复前/修复后都应 covered；本条钉住护栏不能把同轮产物的正常别名也挡掉。
    """
    questions = [
        f'{RELEVANT_TOPIC} — 申报时间安排',
        f'{RELEVANT_TOPIC} — 奖补标准',
    ]
    plan = _plan_file(tmp_path, RELEVANT_TOPIC, questions)
    claims = [
        _claim('c1', RELEVANT_TOPIC, 'L1'),
        _claim('c2', RELEVANT_TOPIC, 'L2'),
    ]
    cov = SR.plan_coverage(str(plan), claims, ['c1', 'c2'])
    assert cov['available'] is True
    assert cov['mapping'] == 'leaf_id'
    assert cov['summary']['covered'] == 2
    assert cov['summary']['unknown'] == 0
    assert cov['alias_unconfirmed'] == []
    assert [r['status'] for r in cov['rows']] == ['covered', 'covered']


def test_alias_uncorroborated_plan_not_covered(tmp_path: Path):
    """D1：主题不相干的计划配别名账本，不得判 covered；别名记入 alias_unconfirmed。

    修复前：两条 claim 经 L1/L2 无条件别名命中，rows 全为 covered（假覆盖）。
    修复后：mapping=none，叶子 unknown，covered=0，alias_unconfirmed 记录两条。
    """
    questions = [
        f'{IRRELEVANT_TOPIC} — 现状与主要玩家',
        f'{IRRELEVANT_TOPIC} — 技术路线与实现方式',
        f'{IRRELEVANT_TOPIC} — 生态与成熟度',
    ]
    plan = _plan_file(tmp_path, IRRELEVANT_TOPIC, questions,
                      ids=['q_30a38a1c', 'q_cd0a6bec', 'q_326117ce'])
    claims = [
        _claim('c1', RELEVANT_TOPIC, 'L1'),
        _claim('c2', RELEVANT_TOPIC, 'L2'),
    ]
    cov = SR.plan_coverage(str(plan), claims, ['c1', 'c2'])
    assert cov['available'] is True
    assert cov['mapping'] == 'none'
    assert cov['summary']['covered'] == 0
    assert cov['summary']['unknown'] == 3
    assert len(cov['alias_unconfirmed']) == 2
    unconfirmed = {item['alias']: item for item in cov['alias_unconfirmed']}
    assert set(unconfirmed) == {'L1', 'L2'}
    assert unconfirmed['L1']['claim_id'] == 'c1'
    assert unconfirmed['L1']['leaf_label'] == 'L1'
    assert [r['claims'] for r in cov['rows']] == [0, 0, 0]


def test_empty_topic_alias_cannot_corroborate(tmp_path: Path):
    """D1：claim topic 为空时不能佐证别名，低误报优先，别名不计入覆盖。

    修复前：空 topic 的 claim 照样靠 L1 挂到第一个叶子；修复后记入未佐证别名。
    """
    questions = [f'{RELEVANT_TOPIC} — 申报时间安排']
    plan = _plan_file(tmp_path, RELEVANT_TOPIC, questions)
    claims = [_claim('c1', '', 'L1')]
    cov = SR.plan_coverage(str(plan), claims, ['c1'])
    assert cov['mapping'] == 'none'
    assert cov['summary']['covered'] == 0
    assert cov['rows'][0]['claims'] == 0
    assert len(cov['alias_unconfirmed']) == 1
    assert cov['alias_unconfirmed'][0]['topic'] == ''


def test_real_leaf_id_takes_precedence_over_alias_collision(tmp_path: Path):
    """D1：真实 leaf.id 与别名写法撞名（leaf.id 恰好是 L1）时，真实 id 优先。

    即便主题对不上也按真实 id 命中，不进 alias_unconfirmed。
    """
    questions = ['真实叶子 — 政策']
    plan = _plan_file(tmp_path, '政策专题', questions, ids=['L1'])
    claims = [_claim('c1', '完全不相干的主题', 'L1')]
    cov = SR.plan_coverage(str(plan), claims, [])
    assert cov['mapping'] == 'leaf_id'
    assert cov['alias_unconfirmed'] == []
    assert cov['rows'][0]['claims'] == 1
    # 未被正文引用的 verified claim：evidence_uncited，而不是无证据/未佐证
    assert cov['rows'][0]['status'] == 'evidence_uncited'


def test_topic_fallback_path_unchanged_without_leaf_id(tmp_path: Path):
    """D1 回归：无 leaf_id 时既有 topic 精确映射路径不受护栏改动影响。"""
    questions = [f'{RELEVANT_TOPIC} — 申报时间安排', f'{RELEVANT_TOPIC} — 奖补标准']
    plan = _plan_file(tmp_path, RELEVANT_TOPIC, questions)
    claims = [_claim('c1', '申报时间安排', '')]
    cov = SR.plan_coverage(str(plan), claims, ['c1'])
    assert cov['mapping'] == 'topic'
    assert cov['rows'][0]['status'] == 'covered'
    assert cov['alias_unconfirmed'] == []


def test_alias_corroborated_by_plan_topic_only(tmp_path: Path):
    """D1：叶子 question 不含 claim topic，但计划总 topic 包含它，也算佐证。"""
    questions = ['通用方案 — 维度甲']
    plan = _plan_file(tmp_path, f'{RELEVANT_TOPIC} 专题调研', questions)
    claims = [_claim('c1', RELEVANT_TOPIC, 'L1')]
    cov = SR.plan_coverage(str(plan), claims, ['c1'])
    assert cov['mapping'] == 'leaf_id'
    assert cov['alias_unconfirmed'] == []
    assert cov['rows'][0]['status'] == 'covered'


def test_alias_uncorroborated_surfaces_priority_action(tmp_path: Path):
    """D1 端到端：未佐证别名要在 build 审计的 priority_actions 里出现人话提示。"""
    led = ResearchLedger(str(tmp_path / 'ledger')).init()
    c1 = led.add_claim('申报时间为 9 月 20 日至 10 月 20 日', topic=RELEVANT_TOPIC,
                        status='verified', leaf_id='L1')
    led.add_source(c1['id'], 'https://www.gov.cn/a.html', '政策原文')
    questions = [f'{IRRELEVANT_TOPIC} — 现状', f'{IRRELEVANT_TOPIC} — 路线']
    plan = _plan_file(tmp_path, IRRELEVANT_TOPIC, questions)
    report = tmp_path / 'report.md'
    report.write_text('# 报告\n\n## 摘要\n\n正文一句话。\n\n## 来源\n\n'
                      '| [1] | 政策原文 | https://www.gov.cn/a.html |\n',
                      encoding='utf-8')
    payload = SR.build(str(led.root), str(report), plan_path=str(plan))
    audit = payload['report_audit']
    cov = audit['plan_coverage']
    assert cov['mapping'] == 'none'
    assert len(cov['alias_unconfirmed']) == 1
    text = '\n'.join(audit['priority_actions'])
    assert '顺序别名' in text and '同一轮产物' in text
    md = SR.render_md(payload)
    assert '[WARN]' in md and '顺序别名' in md


# ---------------------------------------------------------------------------
# D2. 内联 markdown 链接引用识别
# ---------------------------------------------------------------------------

def test_cited_claim_ids_recognizes_body_inline_links():
    """D2：正文内联链接 URL 命中账本时计入 cited claim，先 [N] 后链接、去重。

    修复前：正文只出现 [文本](url) 时 cited_claims 恒为空。
    """
    url_to_claims = {
        'https://github.com/nvbn/thefuck': ['c1'],
        'https://www.example.org/b.html': ['c2'],
    }
    body = ('正文引 [thefuck](https://github.com/nvbn/thefuck) 与 '
            '[站点](https://www.example.org/b.html)。\n')
    assert SR._cited_claim_ids(body, url_to_claims) == ['c1', 'c2']


def test_cited_claim_ids_preserves_numbered_first_then_links():
    """D2：同一 claim 既经 [N] 又经内联链接出现时只计一次；[N] 路径排在前。"""
    url_to_claims = {
        'https://www.example.org/b.html': ['c2'],
        'https://github.com/nvbn/thefuck': ['c1'],
    }
    md = ('# 报告\n\n## 摘要\n\n政策 [1]，仓库 [thefuck]'
          '(https://github.com/nvbn/thefuck)。\n\n'
          '## 来源\n\n| [1] | 站点 | https://www.example.org/b.html |\n')
    assert SR._cited_claim_ids(md, url_to_claims) == ['c2', 'c1']


def test_cited_claim_ids_ignores_unresolved_and_anchor_links():
    """D2：未命中账本的站外链接、锚点链接、裸 URL 都不计入 cited claim。"""
    url_to_claims = {'https://github.com/nvbn/thefuck': ['c1']}
    body = ('普通链接 [other](https://unknown.example/x.html)，'
            '锚点 [见附录](#appendix)，裸 URL https://other.example/y。\n')
    assert SR._cited_claim_ids(body, url_to_claims) == []


def test_cited_claim_ids_strips_trailing_punctuation():
    """D2：内联链接 URL 末尾的 ., ) 剥离后再比对账本。"""
    url_to_claims = {'https://github.com/nvbn/thefuck': ['c1']}
    body = '收尾见 [thefuck](https://github.com/nvbn/thefuck)，以及句号后。\n'
    assert SR._cited_claim_ids(body, url_to_claims) == ['c1']


def test_uncited_quantitative_exempts_hit_inline_link_line():
    """D2：带命中账本内联链接的数字行不再判为无引用；不传映射时旧口径不变。"""
    url_to_claims = {'https://github.com/nvbn/thefuck': ['c1']}
    md = ('# 报告\n\n## 分析\n\n'
          '项目规模达到 50 亿元，见 [thefuck](https://github.com/nvbn/thefuck)。\n'
          '另一行规模 30 亿元，见 [other](https://unknown.example/b.html)。\n')
    hits = SR._uncited_quantitative(md, url_to_claims)
    assert len(hits) == 1
    assert hits[0]['numbers'] == ['30 亿元']
    # 旧口径（不传 url_to_claims）：普通链接不豁免，两行都报
    legacy = SR._uncited_quantitative(md)
    assert len(legacy) == 2


def test_uncited_quantitative_numbered_citation_path_unchanged():
    """D2 回归：含 [N] 的行照旧豁免，内联链接改动不影响编号引用路径。"""
    md = ('# 报告\n\n## 分析\n\n带引用的 30% [1] 不算。\n'
          '无引用的 120 亿元要报。\n')
    hits = SR._uncited_quantitative(md, {})
    assert len(hits) == 1
    assert hits[0]['numbers'] == ['120 亿元']


def test_uncited_quantitative_default_param_keeps_legacy_behavior():
    """D2：url_to_claims=None 时签名与返回与旧版完全一致（普通链接不豁免）。"""
    md = '# 报告\n\n## 分析\n\n规模 80 亿元，见 [other](https://unknown.example/x)。\n'
    assert SR._uncited_quantitative(md)  # 旧版会报；默认参数下行为不变
    assert SR._uncited_quantitative(md, None) == SR._uncited_quantitative(md)


# ---------------------------------------------------------------------------
# D3. 收尾接线：报告审计的两条自查路径要把 url_to_claims 传给 claim_support
# ---------------------------------------------------------------------------

LINK_URL = 'https://github.com/nvbn/thefuck'


def _link_ledger(tmp_path: Path, claim_text: str):
    """建一个带来源 URL 的账本：claim 文本可指定，来源 URL 固定 LINK_URL。"""
    led = ResearchLedger(str(tmp_path / 'ledger')).init()
    c1 = led.add_claim(claim_text, topic=RELEVANT_TOPIC, status='verified')
    led.add_source(c1['id'], LINK_URL, '仓库主页')
    return led


def test_report_audit_body_check_pools_hit_inline_link(tmp_path: Path):
    """D3：全正文自查必须把命中账本的内联链接当作引用并进对照池。

    修复前：`_report_audit` 调 `check_body()` 不传 url_to_claims，链接行根本
    不进核对（numbers_checked 为 0），claim 里有的 30% 与没有的 77% 同样沉默。
    修复后：链接行被核对，claim 里有的数字不报。
    """
    led = _link_ledger(tmp_path, '该项目能自动纠正 30% 的常见命令拼写错误')
    report = tmp_path / 'report.md'
    report.write_text(
        '# 报告\n\n## 分析\n\n'
        f'覆盖率 30%，见 [thefuck]({LINK_URL})。\n\n'
        f'## 来源\n\n| [1] | 仓库主页 | {LINK_URL} |\n',
        encoding='utf-8')
    payload = SR.build(str(led.root), str(report))
    body = payload['report_audit']['claim_support_body']
    assert body['numbers_checked'] >= 1
    assert body['findings'] == []


def test_report_audit_body_check_flags_number_outside_linked_claim(tmp_path: Path):
    """D3：链接行进池后，claim 里没有的数字必须报出来，并带上 links 证据。

    修复前：check_body 不传 url_to_claims -> 一行都不查（findings 为空，漏报）。
    """
    led = _link_ledger(tmp_path, '该项目能自动纠正 30% 的常见命令拼写错误')
    report = tmp_path / 'report.md'
    report.write_text(
        '# 报告\n\n## 分析\n\n'
        f'覆盖率 77%，见 [thefuck]({LINK_URL})。\n\n'
        f'## 来源\n\n| [1] | 仓库主页 | {LINK_URL} |\n',
        encoding='utf-8')
    payload = SR.build(str(led.root), str(report))
    findings = payload['report_audit']['claim_support_body']['findings']
    assert len(findings) == 1
    assert findings[0]['number'] == '77%'
    assert findings[0]['links'] == [LINK_URL]
    assert findings[0]['citations'] == []


def test_claim_diagnostics_pools_hit_inline_link(tmp_path: Path):
    """D3：作者手写段自查（_claim_diagnostics）同样要走链接进池口径。"""
    led = _link_ledger(tmp_path, '该项目能自动纠正 30% 的常见命令拼写错误')
    report = tmp_path / 'report.md'
    report.write_text(
        '# 报告\n\n## 执行摘要\n\n'
        f'覆盖率 77%，见 [thefuck]({LINK_URL})。\n\n'
        f'## 来源\n\n| [1] | 仓库主页 | {LINK_URL} |\n',
        encoding='utf-8')
    payload = SR.build(str(led.root), str(report))
    diag = payload['diagnostics']
    assert diag['checked'] is True
    assert diag['numbers_checked'] >= 1
    nums = [f.get('number') for f in diag['findings']]
    assert '77%' in nums
    hit = [f for f in diag['findings'] if f.get('number') == '77%'][0]
    assert hit.get('links') == [LINK_URL]
