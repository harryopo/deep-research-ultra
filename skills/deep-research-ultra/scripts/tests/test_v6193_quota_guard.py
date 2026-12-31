"""v6.158.32：月度免费额度闸门 + 免费源优先调度。

钉住三件事：
1) 额度账按 (engine, 自然月) 原子预扣：到线即抛 QuotaExceeded、不写计数、不发请求；
2) 各引擎调用点（元宝 / Tavily / Firecrawl）在发网络前先过闸门，限额设 0 时绝不触网；
3) 免费策略：不限额引擎排在前面，Tavily/Firecrawl/元宝只做补充（链尾）。
"""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))


@pytest.fixture(autouse=True)
def _fresh_quota_db(tmp_path, monkeypatch):
    """每个用例独立额度库，互不污染。"""
    monkeypatch.setenv('DRUX_QUOTA_DB', str(tmp_path / 'quota.sqlite3'))


# ------------------------------------------------------------
# 1) 账户与闸门语义
# ------------------------------------------------------------

def test_default_limits_leave_safety_margin_and_are_overridable(monkeypatch):
    import quota_guard as qg
    for eng, spec in qg.SPECS.items():
        assert 0 < spec['default_limit'] <= spec['free_monthly'], eng
        assert spec['default_limit'] < spec['free_monthly'], \
            f'{eng} 默认上限应留安全垫（历史未记账调用/重试/口径差）'
    monkeypatch.setenv('TAVILY_MONTHLY_LIMIT', '123')
    assert qg.get_limit('tavily') == 123
    monkeypatch.setenv('TAVILY_MONTHLY_LIMIT', 'not-a-number')
    assert qg.get_limit('tavily') == qg.SPECS['tavily']['default_limit']


def test_reserve_increments_and_records_event_history():
    import quota_guard as qg
    r1 = qg.reserve('yuanbao', 1, 'search', note='测试查询')
    assert r1['used'] == 1 and r1['remaining'] == qg.get_limit('yuanbao') - 1
    r2 = qg.reserve('yuanbao', 1, 'search')
    assert r2['used'] == 2
    st = qg.get_status('yuanbao')
    assert st['used'] == 2 and st['unit'] == '次'
    hist = qg.history(10)
    assert len(hist) == 2 and hist[-1]['note'] == '测试查询' and hist[-1]['status'] == 'reserved'


def test_over_limit_is_blocked_without_charging(monkeypatch):
    import quota_guard as qg
    monkeypatch.setenv('TRAVEL_TEST', '1')
    monkeypatch.setenv('YUANBAO_MONTHLY_LIMIT', '2')
    qg.reserve('yuanbao', 1)
    qg.reserve('yuanbao', 1)
    with pytest.raises(qg.QuotaExceeded) as exc:
        qg.reserve('yuanbao', 1)
    assert '剩余 0' in str(exc.value) and '已拦截' in str(exc.value)
    assert qg.get_status('yuanbao')['used'] == 2, '被拦截的调用不能增加已用计数'
    assert qg.is_exhausted('yuanbao') is True
    # 需要 2 个单位但只剩 1：也不放行、也不部分扣
    monkeypatch.setenv('YUANBAO_MONTHLY_LIMIT', '3')
    with pytest.raises(qg.QuotaExceeded):
        qg.reserve('yuanbao', 2)


def test_month_rollover_is_isolated():
    import quota_guard as qg
    qg.reserve('tavily', 5, month='2026-12')
    qg.reserve('tavily', 2, month='2027-01')
    assert qg.get_status('tavily', '2026-12')['used'] == 5
    assert qg.get_status('tavily', '2027-01')['used'] == 2
    assert qg.get_status('tavily', '2027-02')['used'] == 0


def test_concurrent_reserve_never_exceeds_limit(monkeypatch):
    import quota_guard as qg
    monkeypatch.setenv('TAVILY_MONTHLY_LIMIT', '5')
    ok, denied = [], []
    lock = threading.Lock()

    def worker(i):
        try:
            qg.reserve('tavily', 1, note=f't{i}')
            with lock:
                ok.append(i)
        except qg.QuotaExceeded:
            with lock:
                denied.append(i)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(ok) == 5 and len(denied) == 7
    assert qg.get_status('tavily')['used'] == 5


def test_estimate_units_matches_billing_calibers():
    import quota_guard as qg
    assert qg.estimate_units('yuanbao') == 1
    assert qg.estimate_units('tavily', 'search', search_depth='basic') == 1
    assert qg.estimate_units('tavily', 'search', search_depth='advanced') == 2
    assert qg.estimate_units('tavily', 'extract', urls=['a']) == 1
    assert qg.estimate_units('tavily', 'extract', urls=['a'] * 6) == 2
    assert qg.estimate_units('tavily', 'extract', urls=['a'] * 6,
                             extract_depth='advanced') == 4
    assert qg.estimate_units('tavily', 'crawl', max_pages=10) == 3
    assert qg.estimate_units('firecrawl', 'search', max_results=10) == 2
    assert qg.estimate_units('firecrawl', 'search', max_results=20) == 4
    assert qg.estimate_units('firecrawl', 'search', max_results=10,
                             scrape_options={'formats': ['markdown']}) == 12
    assert qg.estimate_units('firecrawl', 'extract', formats=['markdown']) == 1
    assert qg.estimate_units('firecrawl', 'extract', formats=['json']) == 5
    assert qg.estimate_units('firecrawl', 'map') == 1
    assert qg.estimate_units('firecrawl', 'crawl', max_pages=10) == 10
    assert qg.estimate_units('bing-hasdata', 'search') == 10


# ------------------------------------------------------------
# 2) 引擎入口确实在发网络前过闸门
# ------------------------------------------------------------

def test_yuanbao_blocks_without_network_when_quota_zero(monkeypatch):
    monkeypatch.setenv('TENCENTCLOUD_WSA_APIKEY', 'test-key')
    monkeypatch.setenv('YUANBAO_MONTHLY_LIMIT', '0')
    import engines.yuanbao_engine as yb
    calls = []
    monkeypatch.setattr(yb, '_http_post', lambda *a, **k: calls.append(1) or b'{}')
    eng = yb.YuanbaoSearchEngine()
    assert eng.search('RAG') is None
    assert calls == [], '额度不足时不许发网络请求'


def test_yuanbao_charges_one_per_call_and_stops_at_limit(monkeypatch):
    monkeypatch.setenv('TENCENTCLOUD_WSA_APIKEY', 'test-key')
    monkeypatch.setenv('YUANBAO_MONTHLY_LIMIT', '1')
    import engines.yuanbao_engine as yb
    payload = json.dumps({'Response': {'Pages': [json.dumps({
        'title': 'T', 'url': 'https://example.com/a', 'passage': 'S'})]}}).encode()
    calls = []
    monkeypatch.setattr(yb, '_http_post', lambda *a, **k: calls.append(1) or payload)
    eng = yb.YuanbaoSearchEngine()
    assert len(eng.search('RAG') or []) == 1
    assert eng.search('RAG') is None
    assert len(calls) == 1
    import quota_guard as qg
    assert qg.get_status('yuanbao')['used'] == 1


def test_tavily_all_methods_block_without_network_when_quota_exhausted(monkeypatch):
    monkeypatch.setenv('TAVILY_MONTHLY_LIMIT', '0')
    import engines.mcp_engines as me
    calls = []
    monkeypatch.setattr(me, '_call_mcp_tool_compat',
                        lambda *a, **k: calls.append(1) or {'content': []})
    eng = me.TavilyMcpEngine()
    assert eng.search('q') is None
    assert eng.extract('https://example.com') is None
    assert eng.crawl('https://example.com') is None
    assert calls == []


def test_firecrawl_all_methods_block_without_network_when_quota_exhausted(monkeypatch):
    monkeypatch.setenv('FIRECRAWL_MONTHLY_LIMIT', '0')
    import engines.mcp_engines as me
    calls = []
    monkeypatch.setattr(me, '_call_mcp_tool_compat',
                        lambda *a, **k: calls.append(1) or {'content': []})
    eng = me.FirecrawlMcpEngine()
    assert eng.search('q') is None
    assert eng.extract('https://example.com') is None
    assert eng.map('https://example.com') is None
    assert eng.crawl('https://example.com') is None
    assert calls == []


def test_firecrawl_search_reserves_two_credits(monkeypatch):
    import engines.mcp_engines as me
    calls = []
    monkeypatch.setattr(me, '_call_mcp_tool_compat',
                        lambda *a, **k: calls.append(1) or {'content': []})
    eng = me.FirecrawlMcpEngine()
    eng.search('q', max_results=10)
    import quota_guard as qg
    assert calls == [1]
    assert qg.get_status('firecrawl')['used'] == 2


# ------------------------------------------------------------
# 3) 免费额度策略：不限次数源优先，限额源靠后
# ------------------------------------------------------------

def test_prioritize_engines_puts_unlimited_first_stably():
    import quota_guard as qg
    engines = ['tavily', 'open-websearch', 'firecrawl', 'arxiv', 'yuanbao', 'websearch', 'bing-hasdata']
    assert qg.prioritize_engines(engines) == [
        'open-websearch', 'arxiv', 'websearch', 'tavily', 'firecrawl', 'yuanbao', 'bing-hasdata']


def test_registry_priorities_rank_quota_engines_behind_unlimited():
    from engines import (TavilyMcpEngine, FirecrawlMcpEngine,
                         OpenWebsearchMcpEngine, BingHasdataMcpEngine)
    from engines.yuanbao_engine import YuanbaoSearchEngine
    unlimited = OpenWebsearchMcpEngine().metadata.priority
    for cls in (TavilyMcpEngine, FirecrawlMcpEngine, YuanbaoSearchEngine,
                BingHasdataMcpEngine):
        assert cls().metadata.priority > unlimited, \
            f'{cls.__name__} 是月度限额免费源，不能排在不限次数的源前面'
    assert YuanbaoSearchEngine().metadata.priority == 120
    assert TavilyMcpEngine().metadata.priority == 130
    assert FirecrawlMcpEngine().metadata.priority == 140
    assert BingHasdataMcpEngine().metadata.priority == 150


def test_router_general_chain_puts_free_unlimited_before_tavily():
    from router import ENGINE_CHAIN_MAP
    chain = ENGINE_CHAIN_MAP['general']
    assert chain.index('open-websearch') < chain.index('tavily')
    assert chain.index('baidu-serp') < chain.index('tavily')


def test_plan_default_sources_puts_tavily_last():
    from plan import DataSourceMatcher
    srcs = DataSourceMatcher.get_default_sources()
    assert srcs[0] == 'open-websearch'
    assert srcs.index('tavily') == len(srcs) - 1


def test_yuanbao_host_egress_is_allowed_but_not_all_tencent_cloud():
    from engines.fallback import egress_denied_reason
    assert egress_denied_reason('https://api.wsa.cloud.tencent.com/SearchPro') == ''
    assert egress_denied_reason('https://api.cloud.tencent.com/x') != ''


def test_cli_report_and_json(monkeypatch, capsys):
    import quota_guard as qg
    assert qg.main([]) == 0
    out = capsys.readouterr().out
    assert '月度免费额度台账' in out and '元宝搜索' in out and 'Tavily' in out and 'Bing MCP' in out
    monkeypatch.setenv('YUANBAO_MONTHLY_LIMIT', '7')
    qg.reserve('yuanbao', 3)
    assert qg.main(['--json', '--history', '5']) == 0
    data = json.loads(capsys.readouterr().out)
    row = next(x for x in data['engines'] if x['engine'] == 'yuanbao')
    assert row['limit'] == 7 and row['used'] == 3 and row['remaining'] == 4
    assert data['history'] and data['history'][0]['units'] == 3
