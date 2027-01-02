# -*- coding: utf-8 -*-
"""v6.169.0：多 Agent 协作状态层与上下文经济（collab.py + research --brief）。

钉住四件架构不变量：

1. 归属契约不可变、运行状态由磁盘复算：collab.json 的派单项没有 status 字段；
   pending / returned / merged / partial / invalid 只由分片与 ledger.jsonl 决定。
2. 任务分工确定性且互斥：顶层分支分组、叶子 id 重复直接拒绝；跨派单 leaf_id 与
   重复 claim id 必须报 error（merge 会按 id 静默去重）。
3. 上下文经济是可量的：派单卡只含本派单叶子（不含别的派单）；回执单行且不带
   claim 正文；断点卡遵守 --max-chars、只给指针与计数、不搬运 raw 内容；
   research.py --brief 显著缩小 JSON 且丢掉的大块记录在 omitted_fields。
4. 不新增门禁：check 只做一致性诊断（默认有 error 才非零），不替代 validate_report。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import collab as C          # noqa: E402
import research as R        # noqa: E402
from ledger import ResearchLedger  # noqa: E402
from plan import ResearchPlan, SubQuestion  # noqa: E402


def _plan_file(tmp_path: Path) -> Path:
    b1 = SubQuestion(
        id='q_a', question='政策框架与补贴标准是什么', keywords=['政策', '补贴'],
        query_facets=[{'facet': 'fact', 'query': '政策 补贴 标准'},
                      {'facet': 'data', 'query': '补贴 金额 数据'}],
        children=[
            SubQuestion(id='q_a1', question='补贴对象与条件',
                        query_facets=[{'facet': 'fact', 'query': '补贴 对象 条件'}]),
            SubQuestion(id='q_a2', question='补贴金额与期限',
                        query_facets=[{'facet': 'data', 'query': '补贴 金额 期限'}]),
        ],
    )
    b2 = SubQuestion(
        id='q_b', question='企业落地案例有哪些', keywords=['案例', '落地'],
        query_facets=[{'facet': 'primary', 'query': '政策 落地 案例'}],
    )
    plan = ResearchPlan(topic='某政策调研', goal='判断能否申报', issue_tree=[b1, b2])
    p = tmp_path / 'plan.json'
    plan.save(str(p))
    return p


def _new_session(tmp_path: Path) -> Path:
    session = tmp_path / 'session'
    session.mkdir()
    (session / 'ledger').mkdir()
    plan_path = _plan_file(session)
    m = C.build_manifest(session, plan_path, wave_size=1)
    C._atomic_write(session / C.MANIFEST_NAME, json.dumps(m, ensure_ascii=False, indent=2))
    return session


def _claim(cid: str, leaf_id: str = 'q_a1', status: str = 'pending') -> dict:
    return {'id': cid, 'text': f'结论『原文证据-{cid}』', 'topic': '政策框架与补贴标准是什么',
            'status': status, 'leaf_id': leaf_id, 'scope': '样本=1'}


def _source(cid: str, url: str = 'https://example.gov.cn/doc') -> dict:
    return {'claim_id': cid, 'url': url, 'title': '政策原文', 'tier': 1}


def _write_shard(session: Path, slug: str, claims: list, sources: list = None,
                 encoding: str = 'utf-8', log: bool = True) -> Path:
    shard = session / 'ledger' / f'{slug}.json'
    shard.write_text(json.dumps({'claims': claims, 'sources': sources or []},
                                ensure_ascii=False), encoding=encoding)
    if log:
        (session / 'ledger' / f'{slug}-injection.jsonl').write_text('', encoding='utf-8')
    return shard


# ---------- 计划 → 归属契约 ----------

def test_manifest_groups_top_level_branches_without_self_reported_status(tmp_path):
    session = tmp_path / 's'
    session.mkdir()
    m = C.build_manifest(session, _plan_file(tmp_path), wave_size=1)
    assert [a['slug'] for a in m['assignments']] == ['d01', 'd02']
    assert m['assignments'][0]['leaf_ids'] == ['q_a1', 'q_a2']
    assert m['assignments'][1]['leaf_ids'] == ['q_b']
    assert [a['wave'] for a in m['assignments']] == [1, 2]
    assert m['assignments'][0]['shard'] == 'ledger/d01.json'
    for a in m['assignments']:
        assert 'status' not in a, '运行状态不能写进契约，否则会变成自报状态'


def test_duplicate_leaf_ids_are_rejected(tmp_path):
    p = tmp_path / 'bad.json'
    ResearchPlan(topic='x', issue_tree=[
        SubQuestion(id='dup', question='甲'), SubQuestion(id='dup', question='乙')]).save(str(p))
    with pytest.raises(C.CollabError, match='叶子 id 重复'):
        C.build_manifest(tmp_path / 's', p)


def test_plan_command_refuses_silent_overwrite_and_force_rewrites(tmp_path, capsys):
    session = tmp_path / 's'
    plan_path = _plan_file(tmp_path)
    rc = C.main(['plan', '--session', str(session), '--plan', str(plan_path)])
    assert rc == 0 and (session / 'collab.json').is_file()
    assert C.main(['plan', '--session', str(session), '--plan', str(plan_path)]) == 2
    assert C.main(['plan', '--session', str(session), '--plan', str(plan_path), '--force']) == 0
    out = capsys.readouterr().out
    assert '[OK] 协作计划' in out


# ---------- 派单卡与任务分工 ----------

def test_dispatch_card_is_self_contained_and_isolated_to_one_assignment(tmp_path, capsys):
    session = _new_session(tmp_path)
    (session / 'canary.txt').write_text('DRUX_CANARY_TEST1234\n', encoding='utf-8')
    rc = C.main(['dispatch', '--session', str(session), '--slug', 'd01'])
    assert rc == 0
    card = capsys.readouterr().out
    assert 'q_a1' in card and 'q_a2' in card and 'q_b' not in card
    assert '补贴 对象 条件' in card and '--brief' in card and 'DRUX_CANARY_TEST1234' in card
    for token in ('A1 ', 'A2 ', 'A3 ', 'A4 ', 'A5 ', 'A6 ', 'B1 ', 'B2 ',
                  'B3 ', 'B4 ', 'B5 ', 'receipt --session'):
        assert token in card, f'派单卡缺硬约束/回执入口：{token}'
    assert 'ledger/d01.json' not in card  # 卡里用解析后的绝对路径，避免子 Agent 猜工作目录
    assert str(session / 'ledger' / 'd01.json') in card


def test_dispatch_output_and_json_keep_stdout_small(tmp_path, capsys):
    session = _new_session(tmp_path)
    out_file = tmp_path / 'card_d01.md'
    rc = C.main(['dispatch', '--session', str(session), '--slug', 'd01',
                 '--engines', 'bing-academic', '--output', str(out_file)])
    assert rc == 0
    stdout = capsys.readouterr().out
    assert '[OK] 派单卡已写入' in stdout and '\n' not in stdout.strip()
    saved = out_file.read_text(encoding='utf-8')
    assert '--sources "bing-academic"' in saved
    assert C.main(['dispatch', '--session', str(session), '--slug', 'd01', '--json']) == 0
    data = json.loads(capsys.readouterr().out)
    assert data['slug'] == 'd01' and data['chars'] == len(data['card'])
    assert data['est_tokens'] >= 1


# ---------- 状态由磁盘复算 ----------

def test_state_progression_pending_returned_partial_merged(tmp_path):
    session = _new_session(tmp_path)
    assert C.analyze(session)['summary']['pending'] == 2

    _write_shard(session, 'd01', [_claim('c-d01-01', 'q_a1'), _claim('c-d01-02', 'q_a2')],
                 [_source('c-d01-01'), _source('c-d01-02')])
    a = C.analyze(session)
    d1 = next(x for x in a['assignments'] if x['slug'] == 'd01')
    assert d1['status'] == 'returned' and d1['merged'] == 0
    assert d1['leaves_with_claims'] == 2 and not d1['errors']
    assert a['summary']['leaves_with_claims'] == 2

    led = ResearchLedger(str(session / 'ledger'))
    led.add_claim(claim='结论『原文证据-c-d01-01』', claim_id='c-d01-01', leaf_id='q_a1')
    a = C.analyze(session)
    d1 = next(x for x in a['assignments'] if x['slug'] == 'd01')
    assert d1['status'] == 'partial' and d1['merged'] == 1

    led.init()
    led.merge(str(session / 'ledger'))
    a = C.analyze(session)
    d1 = next(x for x in a['assignments'] if x['slug'] == 'd01')
    assert d1['status'] == 'merged' and d1['merged'] == 2
    assert a['summary']['merged'] == 1 and a['summary']['pending'] == 1


def test_manifest_status_is_ignored_when_deriving_state(tmp_path):
    session = _new_session(tmp_path)
    mp = session / 'collab.json'
    m = json.loads(mp.read_text(encoding='utf-8'))
    m['assignments'][0]['status'] = 'merged'  # 伪造自报
    mp.write_text(json.dumps(m, ensure_ascii=False), encoding='utf-8')
    d1 = next(x for x in C.analyze(session)['assignments'] if x['slug'] == 'd01')
    assert d1['status'] == 'pending'


def test_non_utf8_shard_is_invalid_and_blocks_receipt(tmp_path, capsys):
    session = _new_session(tmp_path)
    shard = session / 'ledger' / 'd01.json'
    shard.write_bytes(json.dumps({'claims': [_claim('c-d01-01')], 'sources': []},
                                 ensure_ascii=False).encode('gbk'))
    a = C.analyze(session)
    d1 = next(x for x in a['assignments'] if x['slug'] == 'd01')
    assert d1['status'] == 'invalid'
    assert any(e['code'] == 'invalid_shard' for e in d1['errors'])
    assert C.main(['receipt', '--session', str(session), '--slug', 'd01']) == 2
    assert '[ERROR]' in capsys.readouterr().out


def test_duplicate_claim_id_across_shards_and_cross_leaf_are_errors(tmp_path):
    session = _new_session(tmp_path)
    _write_shard(session, 'd01', [_claim('c-same', 'q_a1')], [_source('c-same')])
    _write_shard(session, 'd02', [_claim('c-same', 'q_b'), _claim('c-x', 'q_a1')],
                 [_source('c-same'), _source('c-x')])
    a = C.analyze(session)
    codes = {(i['slug'], i['code']) for i in a['issues']}
    assert ('d01', 'duplicate_claim_id') in codes and ('d02', 'duplicate_claim_id') in codes
    assert ('d02', 'cross_leaf_claim') in codes
    assert a['summary']['invalid'] == 2 and a['ok'] is False


def test_unknown_leaf_and_empty_shard_are_distinguished(tmp_path):
    session = _new_session(tmp_path)
    _write_shard(session, 'd01', [], [])  # 合法但 0 claim
    _write_shard(session, 'd02', [_claim('c-x', 'q_ghost')], [_source('c-x')])
    a = C.analyze(session)
    d1 = next(x for x in a['assignments'] if x['slug'] == 'd01')
    d2 = next(x for x in a['assignments'] if x['slug'] == 'd02')
    assert d1['status'] == 'empty' and not d1['errors']
    assert d2['status'] == 'invalid'
    assert any(e['code'] == 'unknown_leaf_claim' for e in d2['errors'])
    assert a['summary']['empty'] == 1 and a['summary']['invalid'] == 1


def test_unlabeled_missing_log_no_source_and_unexpected_shard_are_warnings(tmp_path):
    session = _new_session(tmp_path)
    _write_shard(session, 'd01', [_claim('c-d01-01', 'q_a1'), _claim('c-d01-02', '')],
                 [], log=False)
    (session / 'ledger' / 'd99.json').write_text(
        json.dumps({'claims': [], 'sources': []}), encoding='utf-8')
    a = C.analyze(session)
    codes = {i['code'] for i in a['issues'] if i['level'] == 'warn'}
    assert {'unlabeled_claims', 'claims_without_sources', 'missing_injection_log',
            'unexpected_shard'} <= codes
    d1 = next(x for x in a['assignments'] if x['slug'] == 'd01')
    assert d1['status'] == 'returned' and d1['unlabeled'] == 1 and d1['no_source_claims'] == 2
    assert a['ok'] is True  # warn 不阻塞默认诊断；--strict 才变 1


def test_check_exit_codes_strict_and_require_complete(tmp_path, capsys):
    session = _new_session(tmp_path)
    assert C.main(['check', '--session', str(session)]) == 0
    _write_shard(session, 'd01', [_claim('c-d01-01')], [], log=False)  # missing log = warn
    assert C.main(['check', '--session', str(session)]) == 0
    assert C.main(['check', '--session', str(session), '--strict']) == 1
    assert C.main(['check', '--session', str(session), '--require-complete']) == 1
    capsys.readouterr()
    assert C.main(['check', '--session', str(session), '--json']) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload['schema_version'] == 1 and payload['assignments'][0]['slug'] == 'd01'


def test_receipt_is_one_line_and_never_dumps_claim_text(tmp_path, capsys):
    session = _new_session(tmp_path)
    _write_shard(session, 'd01', [_claim('c-d01-01', 'q_a1'), _claim('c-d01-02', 'q_a2')],
                 [_source('c-d01-01'), _source('c-d01-02')])
    rc = C.main(['receipt', '--session', str(session), '--slug', 'd01'])
    assert rc == 0
    line = capsys.readouterr().out.strip()
    assert '\n' not in line and line.startswith('[OK] d01 status=returned')
    assert 'claims=2 sources=2 leaves=2/2' in line and 'merged=0/2' in line
    assert '原文证据' not in line
    assert C.main(['receipt', '--session', str(session), '--slug', 'd99']) == 2


# ---------- 断点卡与上下文预算 ----------

def test_digest_is_compact_pointer_card_and_never_leaks_raw(tmp_path, capsys):
    session = _new_session(tmp_path)
    _write_shard(session, 'd01', [_claim('c-d01-01', 'q_a1'), _claim('c-d01-02', 'q_a2')],
                 [_source('c-d01-01'), _source('c-d01-02'), _source('c-d01-02', 'https://x.example/b')])
    ResearchLedger(str(session / 'ledger')).init().merge(str(session / 'ledger'))
    (session / 'raw').mkdir()
    (session / 'raw' / 'd01-1.txt').write_text('RAW-MARKER-' * 500, encoding='utf-8')
    (session / 'report.md').write_text('# 报告\n正文', encoding='utf-8')
    a = C.analyze(session)
    assert a['summary']['merged'] == 1 and a['summary']['pending'] == 1
    text = C._render_digest(a, 4000)
    assert '# 调研断点卡：某政策调研' in text
    assert 'merged 1' in text and 'pending' in text and 'd02' in text
    assert 'ledger/ledger.jsonl' in text or 'ledger\\ledger.jsonl' in text
    assert 'RAW-MARKER' not in text and '原文证据' not in text
    assert '## 下一步' in text and '## 文件与上下文体积' in text
    assert len(text) <= 4000
    small = C._render_digest(a, 500)
    assert len(small) <= 500


def test_digest_output_writes_file_and_keeps_stdout_one_line(tmp_path, capsys):
    session = _new_session(tmp_path)
    out = session / 'handoff.md'
    rc = C.main(['digest', '--session', str(session), '--output', str(out), '--max-chars', '2000'])
    assert rc == 0
    stdout = capsys.readouterr().out.strip()
    assert stdout.startswith('[OK] 断点卡已写入') and '\n' not in stdout
    assert out.is_file() and len(out.read_text(encoding='utf-8')) <= 2000


# ---------- research.py --brief ----------

def _big_search_data() -> dict:
    return {
        'query': '政策补贴',
        'depth': 'standard',
        'plan': {'issue_tree': [{'question': 'x' * 3000}]},
        'results': [{
            'title': '补贴政策原文', 'url': 'https://gov.example/a', 'content': '内容' * 600,
            'source': 'bing-academic', 'score': 0.7, 'engine': 'bing-academic',
            'published_date': '2026-01-01', 'author': '',
            'craap_score': {'relevance': 80.0, 'total': 72.0, 'grade': 'high',
                            'relevance_reliable': True},
            'query': '政策补贴', 'body_status': 'FULL_TEXT', 'body_chars': 1200,
            'fetch_error': '', 'declared_origin': '',
        }, {
            'title': '无关页', 'url': 'https://x.example/b', 'content': '短摘要',
            'source': 'bing-html', 'engine': 'bing-html',
            'craap_score': {'relevance': 0.0, 'relevance_reliable': False,
                            'relevance_capped': True, 'total': 45.0, 'grade': 'unrated'},
            'query': '另一条查询',
        }],
        'verification': {'claims': ['v' * 3000]},
        'reflections': [{'notes': ['r' * 3000]}],
        'used_engines': ['bing-academic', 'bing-html'],
        'language_note': {'note': '语言不匹配'},
        'discovery': {'candidates': ['d' * 3000]},
        'fanout': {'tasks': ['f' * 3000]},
        'rescue': {'verdict': 'no_gain'},
        'query_fidelity': {'status': 'ok'},
    }


def test_brief_payload_drops_heavy_blocks_and_shrinks_size():
    data = _big_search_data()
    brief = R._brief_payload(data)
    full = json.dumps(data, ensure_ascii=False)
    compact = json.dumps(brief, ensure_ascii=False, separators=(',', ':'))
    assert len(compact) < len(full) * 0.2
    assert brief['brief'] == 1 and brief['result_count'] == 2
    assert 'plan' not in brief and 'verification' not in brief and 'reflections' not in brief
    assert brief['diagnostics']['language_note'] == {'note': '语言不匹配'}
    assert brief['diagnostics']['rescue'] == {'verdict': 'no_gain'}
    assert 'fanout' in brief['omitted_fields'] and 'discovery' not in brief
    r0, r1 = brief['results']
    assert r0['relevance'] == 80.0 and r0['total'] == 72.0 and r0['grade'] == 'high'
    assert r0['content_truncated'] is True and r0['content_chars'] == 1200
    assert len(r0['content']) == R.BRIEF_RESULT_CONTENT_CAP + 1  # 含省略号
    assert 'query' not in r0
    assert r1['relevance_reliable'] is False and r1['relevance_capped'] is True
    assert r1['query'] == '另一条查询'


def test_output_results_brief_emits_valid_compact_json(capsys):
    args = SimpleNamespace(format='json', output=None, brief=True)
    R._output_results(_big_search_data(), args)
    out = capsys.readouterr().out.strip()
    assert '\n' not in out
    payload = json.loads(out)
    assert payload['brief'] == 1 and len(payload['results']) == 2


def test_brief_requires_json_format(monkeypatch, capsys):
    monkeypatch.setattr(sys, 'argv', ['research.py', '主题', '--brief', '--format', 'html'])
    with pytest.raises(SystemExit) as exc:
        R.main()
    assert exc.value.code == 2
    assert '--brief 只能与 --format json 同用' in capsys.readouterr().err
