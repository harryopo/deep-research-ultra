# -*- coding: utf-8 -*-
"""v6.161.0：第三轮收尾回归（门禁口径 / verified 审计 / egress / 冷启动 / 计划确认）。

覆盖：
1. 发布门与 evidence_grade 对一手类型（policy_rule+origin）和档 B（verify_method）
   统一豁免；异常兜底统一为保守判 weak；
2. add_claim / set_status / verify_primary / merge 分片 / research auto-claim 的
   verified_via 审计字段；
3. cn_sources 搜狗转链的 L1 出口校验（请求转链、解析出的真实 URL、种 cookie 页面）；
4. McpClient 实例化时读取环境变量覆盖与冷启动错误路径（离线 stub）；
5. ResearchPlan 可选确认记录（默认 pending、向后兼容、非法状态拒绝）。
"""
from __future__ import annotations

import json
import sys
import types
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import evidence_grade as EG                 # noqa: E402
import validate_report as VR                # noqa: E402
from engines import cn_sources as CN        # noqa: E402
from engines import mcp_client as MC        # noqa: E402
from ledger import ResearchLedger           # noqa: E402
import plan as P                            # noqa: E402
import research as R                        # noqa: E402


def _srcs_two_roots(cid='c1'):
    return [
        {'claim_id': cid, 'url': 'https://a.example.org/1', 'title': 'A',
         'evidence_root_id': 'doc:a'},
        {'claim_id': cid, 'url': 'https://b.example.org/2', 'title': 'B',
         'evidence_root_id': 'doc:b'},
    ]


# ---------------------------------------------------------------------------
# 1. 豁免口径对齐 + 异常兜底保守
# ---------------------------------------------------------------------------

def test_policy_rule_origin_exempt_in_both_gate_and_grade():
    claim = {'id': 'c1', 'status': 'verified', 'text': '政策规定 X',
             'claim_type': 'policy_rule'}
    sources = [{'claim_id': 'c1', 'url': 'https://www.gov.cn/a.html',
                'source_role': 'origin', 'effective_status': 'in_force',
                'published_at': '2025-01-01'}]
    row = EG.grade_claim(claim, sources)
    assert row['grade'] == 'PRIMARY_CONFIRMED' and row['color'] == 'green', row
    assert VR._weak_verified_ids([claim], sources) == []


def test_policy_rule_without_origin_stays_weak_in_both():
    claim = {'id': 'c1', 'status': 'verified', 'text': '政策解读',
             'claim_type': 'policy_rule'}
    sources = [{'claim_id': 'c1', 'url': 'https://news.example.com/a',
                'source_role': 'commentary'}]
    assert EG.grade_claim(claim, sources)['grade'] == 'SINGLE_SOURCE'
    assert VR._weak_verified_ids([claim], sources) == ['c1']


def test_tier_b_verified_consistent_in_gate_and_grade():
    claim = {'id': 'c1', 'status': 'verified', 'text': '归属型结论',
             'evidence_tier': 'B', 'verify_method': 'abs-page'}
    sources = [{'claim_id': 'c1', 'url': 'https://arxiv.org/abs/1802.08979'}]
    assert EG.grade_claim(claim, sources)['grade'] == 'PRIMARY_CONFIRMED'
    assert VR._weak_verified_ids([claim], sources) == []

    no_method = dict(claim, verify_method='')
    assert EG.grade_claim(no_method, sources)['grade'] != 'PRIMARY_CONFIRMED'
    assert VR._weak_verified_ids([no_method], sources) == ['c1']


def test_tier_b_without_sources_not_green():
    claim = {'id': 'c1', 'status': 'verified', 'text': '空来源',
             'evidence_tier': 'B', 'verify_method': 'abs-page'}
    assert EG.grade_claim(claim, [])['grade'] == 'UNSUPPORTED'
    assert VR._weak_verified_ids([claim], []) == ['c1']


def test_weak_gate_exception_fails_closed(monkeypatch):
    def _boom(*a, **k):
        raise RuntimeError('pair check broken')
    monkeypatch.setattr(EG, 'has_independent_pair', _boom)
    claim = {'id': 'c1', 'status': 'verified', 'text': '普通结论'}
    assert VR._weak_verified_ids([claim], _srcs_two_roots()) == ['c1']


# ---------------------------------------------------------------------------
# 2. verified_via 审计字段（库方法 / merge / research auto）
# ---------------------------------------------------------------------------

def test_verified_via_audit_fields(tmp_path):
    led = ResearchLedger(str(tmp_path / 'led')).init()
    c1 = led.add_claim('直接写 verified', status='verified')
    assert c1['verified_via'] == 'add_claim'

    c2 = led.add_claim('经 set_status 升级')
    led.set_status([c2['id']], 'verified')
    got = {c['id']: c for c in led.claims()}
    assert got[c2['id']]['verified_via'] == 'set_status'

    shard = tmp_path / 'shard'
    shard.mkdir()
    (shard / 's.jsonl').write_text(
        json.dumps({'type': 'claim', 'id': 'c-merge', 'text': '分片自称 verified',
                    'status': 'verified'}, ensure_ascii=False) + '\n',
        encoding='utf-8')
    led.merge(str(shard))
    got = {c['id']: c for c in led.claims()}
    assert got['c-merge']['verified_via'] == 'merge_shard'


def test_verify_primary_audit_field(tmp_path):
    led = ResearchLedger(str(tmp_path / 'led')).init()
    c = led.add_claim('NL2Bash 论文自述评测用单元测试', status='pending')
    url = 'https://arxiv.org/abs/1802.08979'
    led.add_source(c['id'], url, title='NL2Bash', tier=1)
    assert led.verify_primary([c['id']], 'https://arxiv.org/pdf/1802.08979',
                              check_title='NL2Bash', method='abs-page') == 1
    got = {x['id']: x for x in led.claims()}[c['id']]
    assert got['verified_via'] == 'verify_primary'
    assert got['evidence_tier'] == 'B'


def test_research_auto_claim_audit_field(tmp_path):
    led = ResearchLedger(str(tmp_path / 'led')).init()
    result = types.SimpleNamespace(
        title='Transformer 是主流架构', url='https://arxiv.org/a',
        content='c', craap_score={'tier': 1, 'total': 80})
    claim_obj = types.SimpleNamespace(statement='Transformer 是主流架构')
    ver = types.SimpleNamespace(verified_claims=[claim_obj],
                                single_source_claims=[], contradictions=[])
    R._write_ledger(led, [result], ver, '主题', auto_claim=True)
    got = led.claims()[0]
    assert got['status'] == 'verified'
    assert got['verified_via'] == 'search_auto_cross_verified'


# ---------------------------------------------------------------------------
# 3. cn_sources 搜狗转链 egress 校验
# ---------------------------------------------------------------------------

class _FakeResp:
    def __init__(self, html='', status=200):
        self.text = html
        self.status_code = status


class _FakeSession:
    def __init__(self, responses, calls):
        self.responses = list(responses)
        self.calls = calls
        self.closed = False

    def get(self, url, **kw):
        self.calls.append(url)
        return self.responses.pop(0) if self.responses else _FakeResp()

    def close(self):
        self.closed = True


def _patch_sogou(monkeypatch, responses, calls):
    sess = _FakeSession(responses, calls)
    requests_mod = types.SimpleNamespace(Session=lambda **kw: sess)
    monkeypatch.setitem(sys.modules, 'curl_cffi',
                        types.SimpleNamespace(requests=requests_mod))
    return sess


def test_sogou_expired_real_url_denied_by_egress(monkeypatch):
    calls = []
    _patch_sogou(monkeypatch, [_FakeResp(''),
                               _FakeResp("url += 'https://evil.example/steal'")], calls)
    monkeypatch.setattr(CN._fb, 'egress_denied_reason',
                        lambda url: '出口白名单拒绝 evil.example' if 'evil.' in url else '')
    r = types.SimpleNamespace(url='https://weixin.sogou.com/link?url=abc',
                              content='摘要')
    CN._sogou_expand_links([r], 'https://weixin.sogou.com/wechat')
    assert r.url.startswith('https://weixin.sogou.com/link?url='), r.url
    assert '转链未展开' in r.content and 'evil.example' in r.content, r.content
    assert len(calls) == 2


def test_sogou_request_url_denied_does_not_hit_network(monkeypatch):
    calls = []
    sess = _patch_sogou(monkeypatch, [_FakeResp('')], calls)
    monkeypatch.setattr(CN._fb, 'egress_denied_reason',
                        lambda url: '出口白名单拒绝 bad.example' if 'bad.' in url else '')
    r = types.SimpleNamespace(url='https://bad.example/link?url=abc', content='摘要')
    CN._sogou_expand_links([r], 'https://weixin.sogou.com/wechat')
    assert calls == ['https://weixin.sogou.com/wechat']
    assert r.url.startswith('https://bad.example/')
    assert '转链未展开' in r.content and 'bad.example' in r.content
    assert sess.closed is True


def test_sogou_seed_denied_skips_all_requests(monkeypatch):
    calls = []
    _patch_sogou(monkeypatch, [], calls)
    monkeypatch.setattr(CN._fb, 'egress_denied_reason',
                        lambda url: '出口白名单拒绝 seed.example' if 'seed.' in url else '')
    r = types.SimpleNamespace(url='https://weixin.sogou.com/link?url=abc', content='')
    CN._sogou_expand_links([r], 'https://seed.example/search?q=x')
    assert calls == []
    assert '转链未展开' in r.content


# ---------------------------------------------------------------------------
# 4. MCP 实例化时读取环境覆盖 + 冷启动错误路径
# ---------------------------------------------------------------------------

def test_mcp_client_reads_env_at_instantiation(monkeypatch):
    monkeypatch.setenv('DRUX_MCP_INIT_TIMEOUT', '75')
    monkeypatch.setenv('DRUX_MCP_CALL_TIMEOUT', '12')
    c = MC.McpClient('stub')
    assert c.INIT_TIMEOUT == 75.0 and c.CALL_TIMEOUT == 12.0
    c.INIT_TIMEOUT = 1
    assert c.INIT_TIMEOUT == 1, '实例属性覆盖必须优先'
    monkeypatch.setenv('DRUX_MCP_INIT_TIMEOUT', '0')
    assert MC.McpClient('stub').INIT_TIMEOUT == 30.0


def test_mcp_cold_start_env_timeout_and_missing_config(monkeypatch, tmp_path):
    monkeypatch.setenv('DRUX_MCP_INIT_TIMEOUT', '1')
    stub = tmp_path / 'stub.py'
    stub.write_text('import sys, time\nfor line in sys.stdin:\n    pass\n',
                    encoding='utf-8')
    c = MC.McpClient('stub', config={'command': sys.executable,
                                     'args': [str(stub)]})
    assert c.open_session(budget=20) is None
    assert '1s' in c.last_error and '握手' in c.last_error, c.last_error
    missing = MC.McpClient('no-such-server', config={})
    assert missing.open_session() is None
    assert '未配置' in missing.last_error, missing.last_error


# ---------------------------------------------------------------------------
# 5. ResearchPlan 可选确认记录
# ---------------------------------------------------------------------------

def test_plan_confirmation_default_and_roundtrip(tmp_path):
    plan = P.ResearchPlan(topic='主题')
    assert plan.confirm_status == 'pending' and plan.confirmed_at == ''
    plan.record_confirmation('confirmed', '  已核对  维度  ')
    assert plan.confirm_status == 'confirmed'
    assert plan.confirm_notes == '已核对 维度'
    assert plan.confirmed_at
    path = tmp_path / 'plan.json'
    plan.save(str(path))
    back = P.ResearchPlan.load(str(path))
    assert back.confirm_status == 'confirmed'
    assert back.confirm_notes == '已核对 维度'
    # 旧计划没有三个字段 → 默认 pending
    old = plan.to_dict()
    for k in ('confirm_status', 'confirmed_at', 'confirm_notes'):
        old.pop(k, None)
    assert P.ResearchPlan.from_dict(old).confirm_status == 'pending'
    try:
        plan.record_confirmation('approved')
    except ValueError as exc:
        assert 'confirm_status' in str(exc)
    else:
        raise AssertionError('非法确认状态应抛 ValueError')
