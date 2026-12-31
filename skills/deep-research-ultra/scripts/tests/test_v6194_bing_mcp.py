"""v6.158.33：Bing MCP 接入 + open-websearch 2.x 真实 schema 对齐。

依据 2026-12-31 调研/实测：
- 微软官方 Bing Search API 已于 2025-08-11 退役；官方无搜索 MCP（Grounding with Bing 需 Azure/付费）
- HasData Bing MCP（https://github.com/HasData/bing-mcp）：stdout stdio launcher
  `npx -y @hasdata/bing-mcp`；工具 `hasdata_bing_serp_getSearchResults`，免费 1000 credits/月
  ≈100 次（10 credits/次，无需绑卡），需 HASDATA_API_KEY；走 quota_guard 预扣
- open-websearch@2.2.0 的 search schema 是 query/limit/engines（旧代码发 num/engine 被静默忽略）
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))


@pytest.fixture(autouse=True)
def _fresh_bing_quota_db(tmp_path, monkeypatch):
    monkeypatch.setenv('DRUX_QUOTA_DB', str(tmp_path / 'quota.sqlite3'))


class _FakeClient:
    def __init__(self, result=None):
        self.arguments = []
        self.result = result

    def is_available(self):
        return True

    def call_tool(self, name, arguments=None, timeout=None):
        self.arguments.append((name, arguments))
        return self.result


def _hasdata_result(organic, ads=None, copilot=None):
    payload = {'organicResults': organic}
    if ads is not None:
        payload['ads'] = ads
    if copilot is not None:
        payload['copilotSearch'] = copilot
    return {'content': [{'type': 'text', 'text': json.dumps(payload, ensure_ascii=False)}]}


# ------------------------------------------------------------
# 1) open-websearch MCP：真实 2.x schema
# ------------------------------------------------------------

def _open_setup(monkeypatch, results=None):
    import engines.mcp_engines as me
    eng = me.OpenWebsearchMcpEngine()
    eng._client = _FakeClient({'content': [{'type': 'text', 'text': json.dumps(results or [
        {'title': 'T', 'url': 'https://example.com/a', 'description': 'D'}])}]})
    return eng


def test_openwebsearch_sends_limit_and_engines_not_num_engine(monkeypatch):
    eng = _open_setup(monkeypatch)
    out = eng.search('RAG 检索增强生成', max_results=5, engine='bing')
    assert len(out) == 1 and out[0].url == 'https://example.com/a'
    name, args = eng._client.arguments[0]
    assert name == 'search'
    assert args == {'query': 'RAG 检索增强生成', 'limit': 5, 'engines': ['bing']}
    assert 'num' not in args and 'engine' not in args


def test_openwebsearch_clamps_limit_and_accepts_engines_list(monkeypatch):
    eng = _open_setup(monkeypatch)
    eng.search('q', max_results=99)
    assert eng._client.arguments[0][1] == {'query': 'q', 'limit': 50}
    eng.search('q', max_results=3, engines=['bing', 'baidu'])
    assert eng._client.arguments[1][1] == {'query': 'q', 'limit': 3, 'engines': ['bing', 'baidu']}
    eng.search('q', max_results=2, engine='bing,baidu')
    assert eng._client.arguments[2][1] == {'query': 'q', 'limit': 2, 'engines': ['bing', 'baidu']}


def test_openwebsearch_session_failure_is_none_not_empty(monkeypatch):
    eng = _open_setup(monkeypatch)
    eng._client.result = None
    assert eng.search('q') is None


# ------------------------------------------------------------
# 2) HasData Bing MCP 注册 / 配置 / 元数据
# ------------------------------------------------------------

def test_bing_hasdata_registered_and_exposed_in_docs_counts():
    from research import build_registry
    from probe import PROBE_QUERIES, CONFIG_GUIDE
    import env_check
    reg = build_registry()
    eng = reg.get('bing-hasdata')
    assert eng is not None
    m = eng.metadata
    assert m.name == 'bing-hasdata' and m.layer == 1
    assert m.requires_config is True and m.config_keys == ['HASDATA_API_KEY']
    assert m.priority == 150
    assert len(reg.get_all()) == 40
    assert sum(1 for e in reg.get_all() if e.get_layer() == 1) == 16
    assert 'bing-hasdata' in PROBE_QUERIES
    assert 'HASDATA_API_KEY' in CONFIG_GUIDE and '绑卡' in CONFIG_GUIDE['HASDATA_API_KEY']
    assert 'HASDATA_API_KEY' in env_check.PROFILES['full']['envs']
    assert 'HASDATA_API_KEY' in env_check.OPTIONAL_ENVS
    setup = (SCRIPTS / 'setup-engines.ps1').read_text(encoding='utf-8')
    assert 'HASDATA_API_KEY' in setup and '@hasdata/bing-mcp' in setup


def test_bing_metadata_priority_is_behind_unlimited_engines():
    from engines import OpenWebsearchMcpEngine, BingHasdataMcpEngine
    assert BingHasdataMcpEngine().metadata.priority > OpenWebsearchMcpEngine().metadata.priority
    import quota_guard as qg
    assert qg.is_quota_limited('bing-hasdata')


def test_plan_bing_keywords_rank_openwebsearch_first_and_hasdata_last():
    from plan import DataSourceMatcher
    for q in ('bing 搜索', '必应 搜索'):
        srcs = DataSourceMatcher.match(q)
        assert srcs.index('open-websearch') < srcs.index('bing-hasdata'), srcs
    assert 'bing-hasdata' in DataSourceMatcher.match('bing 搜索')


# ------------------------------------------------------------
# 3) HasData 响应解析（有机结果 / 广告忽略 / 空结果 / 畸形）
# ------------------------------------------------------------

def test_hasdata_parser_maps_organic_and_ignores_ads():
    from engines.mcp_engines import parse_hasdata_bing_result
    result = _hasdata_result(
        [
            {'position': 1, 'title': 'T1', 'link': 'https://example.com/1',
             'displayedLink': 'example.com › 1', 'source': 'Example', 'snippet': 'S1'},
            {'position': 2, 'title': 'T2', 'link': 'https://example.com/2',
             'source': 'Example2', 'snippet': 'S2'},
        ],
        ads=[{'position': 1, 'title': 'AD', 'link': 'https://bing.com/aclk?x', 'description': 'ad'}],
        copilot={'textBlocks': [{'type': 'heading', 'snippet': 'AI answer'}], 'references': []},
    )
    out = parse_hasdata_bing_result(result)
    assert out is not None and len(out) == 2
    assert out[0].title == 'T1' and out[0].url == 'https://example.com/1'
    assert out[0].content == 'S1' and out[0].author == 'Example'
    assert out[0].engine == 'bing-hasdata' and out[0].raw['position'] == 1
    assert out[0].score > out[1].score
    assert all(r.url != 'https://bing.com/aclk?x' for r in out)


def test_hasdata_parser_handles_empty_and_malformed():
    from engines.mcp_engines import parse_hasdata_bing_result
    assert parse_hasdata_bing_result(_hasdata_result([])) == []
    assert parse_hasdata_bing_result({'content': [{'type': 'text', 'text': 'not json'}]}) is None
    assert parse_hasdata_bing_result({'content': [{'type': 'text', 'text': '{"foo": 1}'}]}) is None
    assert parse_hasdata_bing_result({'error': {'message': 'bad key'}}) is None
    assert parse_hasdata_bing_result(None) is None


def test_hasdata_parser_accepts_structured_content_and_data_wrapper():
    from engines.mcp_engines import parse_hasdata_bing_result
    r1 = parse_hasdata_bing_result({'structuredContent': {'organicResults': [
        {'title': 'T', 'link': 'https://example.com/s', 'snippet': 'S'}]}})
    assert r1 and r1[0].url == 'https://example.com/s'
    wrapped = {'content': [{'type': 'text', 'text': json.dumps({'data': {'organicResults': [
        {'title': 'T', 'link': 'https://example.com/d', 'snippet': 'S'}]}})}]}
    r2 = parse_hasdata_bing_result(wrapped)
    assert r2 and r2[0].url == 'https://example.com/d'


# ------------------------------------------------------------
# 4) 引擎调用：参数映射 / Key / 月度额度硬拦截
# ------------------------------------------------------------

def test_bing_hasdata_missing_key_returns_none_without_network(monkeypatch):
    monkeypatch.delenv('HASDATA_API_KEY', raising=False)
    import engines.mcp_engines as me
    eng = me.BingHasdataMcpEngine()
    calls = []
    eng._client = _FakeClient()
    monkeypatch.setattr(me, '_call_mcp_tool_compat',
                        lambda *a, **k: calls.append(1) or _hasdata_result([]))
    assert eng.search('q') is None
    assert calls == []


def test_bing_hasdata_arguments_quota_and_slice(monkeypatch):
    monkeypatch.setenv('HASDATA_API_KEY', 'test-key')
    monkeypatch.setenv('HASDATA_BING_MONTHLY_LIMIT', '19')
    import engines.mcp_engines as me
    import quota_guard as qg
    data = _hasdata_result([
        {'position': 1, 'title': 'T1', 'link': 'https://example.com/1', 'snippet': 'S1'},
        {'position': 2, 'title': 'T2', 'link': 'https://example.com/2', 'snippet': 'S2'},
        {'position': 3, 'title': 'T3', 'link': 'https://example.com/3', 'snippet': 'S3'},
    ])
    calls = []
    monkeypatch.setattr(me, '_call_mcp_tool_compat',
                        lambda client, tool, args, timeout=None: calls.append((tool, args)) or data)
    eng = me.BingHasdataMcpEngine()
    out = eng.search('技术转移 政策', max_results=2, market='zh-cn', country='cn',
                     setLang='zh-hans', safe_search='moderate', device_type='mobile',
                     time_range='week', location='深圳')
    assert len(out) == 2
    assert out[0].url == 'https://example.com/1'
    tool, args = calls[0]
    assert tool == 'hasdata_bing_serp_getSearchResults'
    assert args['q'] == '技术转移 政策'
    assert args['mkt'] == 'zh-cn' and args['cc'] == 'cn' and args['setLang'] == 'zh-hans'
    assert args['safeSearch'] == 'moderate' and args['deviceType'] == 'mobile'
    assert args['location'] == '深圳' and args['filters'] == 'ex1:"ez2"'
    assert qg.get_status('bing-hasdata')['used'] == 10

    # 第二次需要 10 credits，本月只剩 9 → 闸门硬拦截，不再发网络
    assert eng.search('技术转移 政策', max_results=2) is None
    assert len(calls) == 1, '额度不足时不得再发 MCP 调用'
    assert qg.get_status('bing-hasdata')['used'] == 10


def test_bing_hasdata_malformed_result_is_none(monkeypatch):
    monkeypatch.setenv('HASDATA_API_KEY', 'test-key')
    import engines.mcp_engines as me
    monkeypatch.setattr(me, '_call_mcp_tool_compat',
                        lambda *a, **k: {'content': [{'type': 'text', 'text': '{"unexpected": true}'}]})
    eng = me.BingHasdataMcpEngine()
    assert eng.search('q') is None
