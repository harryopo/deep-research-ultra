# -*- coding: utf-8 -*-
"""v6.170.0：多 Agent 协作层与 --brief 视图的对抗加固（测试审查轮）。

钉住四类上一轮审查暴露的缺陷：

1. collab 诊断口径与 ledger.merge 对齐：不可溯源 source、source 缺 claim_id、
   片内重复 claim id、自报 status=verified 都是 error；孤儿 source、超
   SHARD_CLAIM_CAP 是 warn；护栏/临时产物（gate*/guard*/_*）不算未登记分片。
2. 脏清单（wave/schema_version 非整数）报可读 CollabError 退 2（不抛原始栈）；
   OSError 同样转 [ERROR] 退 2；计划在会话目录外时存绝对解析路径。
3. 上下文经济：派单卡护栏与 SKILL.md 的 A1–A6 / B1–B9 编号一一对应且路径带
   引号；断点卡覆盖 empty 分片、缺 leaves 时回退 leaf_ids、归并命令用绝对
   路径、超 4 条动作有提示、极小 --max-chars 不超界也不留半截标题。
4. --brief：诊断双闸（字段 1500 / 合计 2000）、保留 tier/tier_label、
   query 比较归一化、非 dict 结果与非 str 内容计数、不可序列化诊断进
   omitted_fields、旁路命令给 [WARN]。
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


def _plan(branches: int = 2) -> ResearchPlan:
    tree = []
    for i in range(branches):
        tree.append(SubQuestion(
            id=f'q_{i}', question=f'维度{i}的问题', keywords=[f'kw{i}'],
            query_facets=[{'facet': 'fact', 'query': f'查询 {i}'}],
            children=[SubQuestion(id=f'q_{i}_1', question=f'叶子{i}',
                                  query_facets=[{'facet': 'data', 'query': f'叶查询 {i}'}])]))
    return ResearchPlan(topic='加固测试主题', goal='验证诊断口径', issue_tree=tree)


def _session(tmp_path: Path, branches: int = 2, wave_size: int = 1) -> Path:
    session = tmp_path / 'session'
    session.mkdir()
    (session / 'ledger').mkdir()
    plan_path = tmp_path / 'plan.json'
    _plan(branches).save(str(plan_path))
    m = C.build_manifest(session, plan_path, wave_size=wave_size)
    C._atomic_write(session / C.MANIFEST_NAME, json.dumps(m, ensure_ascii=False, indent=2))
    return session


def _claim(cid: str, leaf_id: str = 'q_0_1', status: str = 'pending') -> dict:
    return {'id': cid, 'text': f'结论『原文证据-{cid}』', 'topic': '加固测试主题',
            'status': status, 'leaf_id': leaf_id, 'scope': '样本=1'}


def _source(cid: str, url: str = 'https://example.gov.cn/doc') -> dict:
    return {'claim_id': cid, 'url': url, 'title': '政策原文', 'tier': 1}


def _shard(session: Path, slug: str, claims: list, sources: list = None,
           log: bool = True) -> Path:
    p = session / 'ledger' / f'{slug}.json'
    p.write_text(json.dumps({'claims': claims, 'sources': sources or []},
                            ensure_ascii=False), encoding='utf-8')
    if log:
        (session / 'ledger' / f'{slug}-injection.jsonl').write_text('', encoding='utf-8')
    return p


def _detail(a: dict, slug: str) -> dict:
    return next(x for x in a['assignments'] if x['slug'] == slug)


def _codes(a: dict, slug: str = None) -> set:
    return {i['code'] for i in a['issues'] if slug is None or i['slug'] == slug}


# ---------- 1. 诊断口径与 ledger.merge 对齐 ----------

def test_untraceable_source_is_error_and_does_not_count_as_source(tmp_path):
    session = _session(tmp_path, branches=1)
    _shard(session, 'd01', [_claim('c-d01-01')],
           [_source('c-d01-01', '/link?url=123'), _source('c-d01-01', 'https://a.example/x.git')])
    a = C.analyze(session)
    d = _detail(a, 'd01')
    assert d['status'] == 'invalid'
    errs = {e['code'] for e in d['errors']}
    assert 'untraceable_source' in errs
    assert d['no_source_claims'] == 1  # 两条都不可溯源，claim 等于没挂来源


def test_self_reported_verified_is_error(tmp_path):
    session = _session(tmp_path, branches=1)
    _shard(session, 'd01', [_claim('c-d01-01', status='verified')], [_source('c-d01-01')])
    a = C.analyze(session)
    d = _detail(a, 'd01')
    assert d['status'] == 'invalid' and 'self_reported_verified' in _codes(a, 'd01')


def test_duplicate_claim_id_in_same_shard_is_error(tmp_path):
    session = _session(tmp_path, branches=1)
    _shard(session, 'd01', [_claim('c-d01-01'), _claim('c-d01-01')], [_source('c-d01-01')])
    a = C.analyze(session)
    assert _detail(a, 'd01')['status'] == 'invalid'
    assert 'duplicate_claim_id_in_shard' in _codes(a, 'd01')


def test_source_missing_claim_id_is_error_and_orphan_source_is_warn(tmp_path):
    session = _session(tmp_path, branches=1)
    _shard(session, 'd01', [_claim('c-d01-01')],
           [_source('c-d01-01'), _source('ghost-claim'), {'url': 'https://example.gov.cn/y'}])
    a = C.analyze(session)
    d = _detail(a, 'd01')
    assert 'source_missing_claim_id' in {e['code'] for e in d['errors']}
    assert 'orphan_source' in {w['code'] for w in d['warnings']}


def test_over_claim_cap_is_warning_only_above_limit(tmp_path):
    session = _session(tmp_path, branches=2)
    cap = ResearchLedger.SHARD_CLAIM_CAP
    ok_claims = [_claim(f'c-d01-{i:02d}') for i in range(cap)]
    _shard(session, 'd01', ok_claims, [_source(c['id']) for c in ok_claims])
    assert 'over_claim_cap' not in _codes(C.analyze(session), 'd01')
    over = ok_claims + [_claim(f'c-d01-{cap + 1:02d}')]
    _shard(session, 'd01', over, [_source(c['id']) for c in over])
    a = C.analyze(session)
    assert 'over_claim_cap' in _codes(a, 'd01')
    assert _detail(a, 'd01')['status'] != 'invalid'  # warn 不把分片判 invalid


def test_gate_guard_and_temp_files_are_not_unexpected_shards(tmp_path):
    session = _session(tmp_path, branches=1)
    for name in ('gate-report.json', 'guard_l3.json', '_scratch.json', 'l3.json', 'gate.json'):
        (session / 'ledger' / name).write_text('{}', encoding='utf-8')
    assert 'unexpected_shard' not in _codes(C.analyze(session))
    (session / 'ledger' / 'd99.json').write_text('{"claims": []}', encoding='utf-8')
    unexpected = [i for i in C.analyze(session)['issues'] if i['code'] == 'unexpected_shard']
    assert [i['detail'] for i in unexpected if 'd99.json' in i['detail']]


# ---------- 2. 脏清单 / OSError / 计划路径 ----------

def test_dirty_wave_and_schema_are_collab_errors_not_tracebacks(tmp_path, capsys):
    session = _session(tmp_path, branches=1)
    mp = session / C.MANIFEST_NAME
    good = json.loads(mp.read_text(encoding='utf-8'))
    bad = dict(good, assignments=[dict(good['assignments'][0], wave='x')])
    mp.write_text(json.dumps(bad, ensure_ascii=False), encoding='utf-8')
    assert C.main(['check', '--session', str(session)]) == 2
    assert '[ERROR]' in capsys.readouterr().err
    mp.write_text(json.dumps(dict(good, schema_version='garbage'), ensure_ascii=False),
                  encoding='utf-8')
    assert C.main(['check', '--session', str(session)]) == 2
    assert '[ERROR]' in capsys.readouterr().err


def test_main_turns_oserror_into_exit_2(tmp_path, monkeypatch, capsys):
    session = _session(tmp_path, branches=1)

    def boom(_session):
        raise PermissionError('拒绝访问')

    monkeypatch.setattr(C, 'analyze', boom)
    assert C.main(['digest', '--session', str(session)]) == 2
    err = capsys.readouterr().err
    assert '[ERROR]' in err and 'PermissionError' in err


def test_plan_outside_session_is_stored_as_resolved_absolute(tmp_path):
    session = tmp_path / 'session'
    session.mkdir()
    other = tmp_path / 'plans'
    other.mkdir()
    plan_path = other / 'plan.json'
    _plan(1).save(str(plan_path))
    m = C.build_manifest(session, plan_path)
    assert Path(m['plan_path']).is_absolute() and m['plan_path'] == str(plan_path.resolve())


def test_missing_shard_but_ledger_has_slug_claims_warns(tmp_path):
    session = _session(tmp_path, branches=1)
    ResearchLedger(str(session / 'ledger')).init().add_claim(
        claim='结论『原文证据-c-d01-01』', claim_id='c-d01-01', leaf_id='q_0_1')
    a = C.analyze(session)
    d = _detail(a, 'd01')
    assert d['status'] == 'pending' and d['merged_without_shard'] == 1
    assert 'shard_missing_but_merged' in _codes(a, 'd01')


# ---------- 3. 派单卡与断点卡 ----------

def test_card_guardrails_match_skill_md_numbering_and_quote_paths(tmp_path, capsys):
    session = _session(tmp_path, branches=1)
    assert C.main(['dispatch', '--session', str(session), '--slug', 'd01']) == 0
    card = capsys.readouterr().out
    skill = (SCRIPTS.parent / 'SKILL.md').read_text(encoding='utf-8')
    for i in list(range(1, 7)):
        assert f'A{i} ' in card and f'A{i} ' in skill
    for i in list(range(1, 10)):
        assert f'B{i} ' in card and f'B{i} ' in skill
    for token in ('TaskUpdate', 'gh api', 'pushed_at', '自述', '追加一行',
                  'subagent-lessons.md', 'same_underlying_survey', 'json/err'):
        assert token in card, f'派单卡丢了护栏：{token}'
    shard = session / 'ledger' / 'd01.json'
    assert f'"{shard}"' in card
    inv = session / 'ledger' / 'd01-injection.jsonl'
    assert f'"{inv}"' in card


def test_digest_lists_empty_shard_and_absolute_ledger_command(tmp_path):
    session = _session(tmp_path, branches=3)
    _shard(session, 'd01', [], [])                       # empty
    _shard(session, 'd02', [_claim('c-d02-01', 'q_1_1')], [_source('c-d02-01')])  # returned
    text = C._render_digest(C.analyze(session), 4000)
    assert '补交空分片 d01' in text
    ledger_py = Path(C.__file__).resolve().parent / 'ledger.py'
    assert f'python "{ledger_py}" merge' in text


def test_digest_extra_actions_are_announced_not_dropped(tmp_path):
    session = _session(tmp_path, branches=5)
    _shard(session, 'd01', [_claim('c-d01-01', 'q_0_1')], [_source('c-d01-01')])   # returned
    _shard(session, 'd02', [_claim('c-d02-01', 'q_1_1')], [_source('c-d02-01')])   # 手工入账 → merged
    led = ResearchLedger(str(session / 'ledger'))
    led.init()
    led.add_claim(claim='结论『原文证据-c-d02-01』', claim_id='c-d02-01', leaf_id='q_1_1')
    led.add_claim(claim='结论『原文证据-c-conf』', claim_id='c-conf', leaf_id='q_4_1',
                  status='conflict')
    _shard(session, 'd03', [], [])                                                 # empty
    _shard(session, 'd04', [_claim('c-x', 'q_ghost')], [_source('c-x')])           # invalid
    # d05 没有分片 → pending
    a = C.analyze(session)
    assert _detail(a, 'd02')['status'] == 'merged'
    text = C._render_digest(a, 4000)
    assert '另有' in text and 'collab.py check --json' in text


def test_digest_falls_back_to_leaf_ids_when_leaves_block_missing(tmp_path):
    session = _session(tmp_path, branches=1)
    mp = session / C.MANIFEST_NAME
    m = json.loads(mp.read_text(encoding='utf-8'))
    for ad in m['assignments']:
        ad.pop('leaves', None)
    mp.write_text(json.dumps(m, ensure_ascii=False), encoding='utf-8')
    a = C.analyze(session)
    text = C._render_digest(a, 4000)
    assert a['summary']['leaves_total'] == 1
    assert '无落地 1' in text


@pytest.mark.parametrize('cap', [60, 120, 200, 300, 500])
def test_digest_tiny_budget_is_strict_and_never_ends_with_hanging_heading(tmp_path, cap):
    session = _session(tmp_path, branches=2)
    text = C._render_digest(C.analyze(session), cap)
    assert len(text) <= cap
    last = text.strip().splitlines()[-1] if text.strip() else ''
    assert not last.lstrip().startswith('#')
    assert last.strip() != ''
    assert not text.startswith('\n') or cap <= 3      # 极小预算硬截，不拼残缺标记


def test_digest_lost_shard_is_not_listed_as_undispatched(tmp_path):
    session = _session(tmp_path, branches=3)
    ResearchLedger(str(session / 'ledger')).init().add_claim(
        claim='结论『原文证据-c-d02-01』', claim_id='c-d02-01', leaf_id='q_1_1')
    # d02 分片不在盘上，但账本已有 c-d02-* 入账；d01/d03 才是真 pending
    text = C._render_digest(C.analyze(session), 4000)
    assert '找回缺失分片 d02' in text
    assert '派发剩余派单 d01, d03' in text
    assert '派发剩余派单 d01, d02' not in text


def test_card_canary_placeholder_quotes_session_path(tmp_path, capsys):
    session = _session(tmp_path, branches=1)
    assert not (session / 'canary.txt').exists()
    assert C.main(['dispatch', '--session', str(session), '--slug', 'd01']) == 0
    card = capsys.readouterr().out
    assert f'canary.py init --session "{session}"' in card


# ---------- 4. --brief 收紧 ----------

def _data(**extra) -> dict:
    base = {
        'query': '政策补贴', 'depth': 'standard', 'used_engines': ['bing-academic'],
        'plan': {'issue_tree': ['x' * 3000]},
        'results': [{
            'title': '补贴政策原文', 'url': 'https://gov.example/a', 'content': '内容' * 600,
            'source': 'bing-academic', 'engine': 'bing-academic', 'published_date': '2026-01-01',
            'craap_score': {'relevance': 80.0, 'total': 72.0, 'grade': 'high',
                            'tier': 1, 'tier_label': 'T1 官方', 'relevance_reliable': True},
            'query': '政策补贴',
        }],
    }
    base.update(extra)
    return base


def test_brief_keeps_tier_and_tier_label_and_normalizes_query():
    data = _data(query=' Policy ')
    data['results'][0]['query'] = 'policy'          # 只差大小写/空白：不算不同查询
    brief = R._brief_payload(data)
    r0 = brief['results'][0]
    assert r0['tier'] == 1 and r0['tier_label'] == 'T1 官方'
    assert 'query' not in r0
    data['results'][0]['query'] = '另一条查询'
    assert R._brief_payload(data)['results'][0]['query'] == '另一条查询'


def test_brief_diagnostics_have_total_budget():
    data = _data(**{f'diag{i}': 'd' * 1400 for i in range(8)})
    brief = R._brief_payload(data)
    diag_text = json.dumps(brief.get('diagnostics', {}), ensure_ascii=False,
                           separators=(',', ':'))
    assert len(diag_text) <= R.BRIEF_DIAGNOSTICS_TOTAL_CAP
    assert brief['diagnostics']                      # 至少装下第一个
    omitted = brief['omitted_fields']
    assert any(k.startswith('diag') for k in omitted)
    compact = json.dumps(brief, ensure_ascii=False, separators=(',', ':'))
    assert len(compact) < 5000


def test_brief_counts_skipped_records_and_nonstring_content():
    data = _data()
    data['results'] = [data['results'][0], 'not-a-dict', 123, None]
    data['results'][0]['content'] = {'a': 1}
    brief = R._brief_payload(data)
    assert brief['result_count'] == 1
    assert brief['results'][0]['content'] == ''
    assert brief['diagnostics']['skipped_records'] == 3
    assert brief['diagnostics']['nonstring_content'] == 1
    for falsy in (0, False, [], {}):
        data['results'][0]['content'] = falsy
        got = R._brief_payload(data)['diagnostics']
        assert 'nonstring_content' not in got, f'{falsy!r} 按缺失处理，不算非字符串内容'


def test_brief_unserializable_diagnostic_goes_to_omitted_not_diagnostics():
    class Boom:
        def __str__(self):
            raise ValueError('no str')

    brief = R._brief_payload(_data(weird=Boom()))
    assert 'weird' not in brief.get('diagnostics', {})
    assert 'weird' in brief['omitted_fields']


def test_brief_does_not_mutate_input_and_keeps_falsy_scalars():
    data = _data(zero=0, off=False, nothing=None, empty_list=[])
    before = json.dumps(data, ensure_ascii=False, sort_keys=True)
    brief = R._brief_payload(data)
    assert json.dumps(data, ensure_ascii=False, sort_keys=True) == before
    assert brief['diagnostics']['zero'] == 0 and brief['diagnostics']['off'] is False
    assert 'nothing' not in brief['diagnostics'] and 'empty_list' not in brief['diagnostics']


def test_brief_bypass_path_warns(monkeypatch, capsys):
    monkeypatch.setattr(sys, 'argv', ['research.py', '测试主题', '--brief', '--format', 'json',
                                      '--plan-only'])
    try:
        R.main()
    except SystemExit:
        pass
    assert '--brief 仅作用于检索结果' in capsys.readouterr().err


# ---------- 5. 文档对账 ----------

def test_cli_reference_lists_every_collab_subcommand():
    ref = (SCRIPTS.parent / 'references' / 'cli-reference.md').read_text(encoding='utf-8')
    subs = set()
    ap = C._build_parser()
    for action in ap._actions:
        choices = getattr(action, 'choices', None)
        if isinstance(choices, dict):
            subs |= set(choices)
    assert subs == {'plan', 'dispatch', 'receipt', 'check', 'digest'}
    for sub in subs:
        assert f'collab.py {sub}' in ref, f'cli-reference 缺 collab.py {sub} 的说明'
