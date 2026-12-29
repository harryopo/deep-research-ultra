# -*- coding: utf-8 -*-
"""v6.158.27：Firecrawl 引擎对齐 firecrawl-mcp 3.x 的参数面（借鉴 Firecrawl 端点阶梯）。

对照 2026-12-29 实测的 firecrawl_search / firecrawl_scrape / firecrawl_map /
firecrawl_crawl inputSchema：
- search 支持 includeDomains / excludeDomains / tbs / sources / categories /
  highlights / scrapeOptions（旧引擎只传 query+limit → 域名过滤声明不了）
- map 有 url/search/sitemap/includeSubdomains/limit（旧引擎连 map() 方法都没有）
- scrape 支持 onlyMainContent / waitFor / actions / maxAge
- crawl 支持 includePaths / excludePaths / maxDiscoveryDepth / sitemap
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from engines.mcp_engines import FirecrawlMcpEngine  # noqa: E402


class _Client:
    """记下最后一次 (tool, arguments)，返回 None 让 search 走「会话没跑通」早退。"""

    def __init__(self, result=None):
        self.calls = []
        self._result = result
        self.last_tool = None
        self.last_args = None

    def is_available(self):
        return True

    def call_tool(self, tool, arguments, timeout=None):
        self.calls.append((tool, dict(arguments)))
        self.last_tool = tool
        self.last_args = arguments
        return self._result


def _eng(result=None):
    e = FirecrawlMcpEngine()
    e._client = _Client(result)
    return e


def test_firecrawl_declares_domain_filter_capability():
    assert 'domain_filter' in FirecrawlMcpEngine().metadata.capabilities
    assert 'map' in FirecrawlMcpEngine().metadata.capabilities


def test_search_passes_domain_and_filter_params():
    e = _eng()
    e.search('sparse attention', max_results=5,
             include_domains=['arxiv.org'], exclude_domains=['csdn.net'],
             tbs='qdr:m', sources=['web'], categories=['research'],
             highlights=True, scrape_options={'formats': ['markdown']})
    tool, args = e._client.last_tool, e._client.last_args
    assert tool == 'firecrawl_search'
    assert args['includeDomains'] == ['arxiv.org']
    assert args['excludeDomains'] == ['csdn.net']
    assert args['tbs'] == 'qdr:m'
    assert args['sources'] == ['web'] and args['categories'] == ['research']
    assert args['highlights'] is True
    assert args['scrapeOptions'] == {'formats': ['markdown']}


def test_search_without_filters_keeps_minimal_args():
    e = _eng()
    e.search('python', max_results=3)
    assert e._client.last_args == {'query': 'python', 'limit': 3}


def test_map_returns_deduped_urls_and_passes_search_query():
    # 实测 firecrawl_map 3.x 的 links 是 [{url,title,description}]（也兼容纯字符串）
    payload = {'links': [{'url': 'https://docs.x/a', 'title': 'A'},
                         'https://docs.x/b',
                         {'url': 'https://docs.x/a', 'title': 'A2'}]}
    res = {'content': [{'type': 'text', 'text': json.dumps(payload)}]}
    e = _eng(result=res)
    urls = e.map('https://docs.x', search='pricing', limit=10, include_subdomains=True)
    assert urls == ['https://docs.x/a', 'https://docs.x/b']
    assert e._client.last_tool == 'firecrawl_map'
    assert e._client.last_args['search'] == 'pricing'
    assert e._client.last_args['includeSubdomains'] is True


def test_scrape_passes_only_main_content_and_wait_for():
    res = {'content': [{'type': 'text', 'text': json.dumps({'markdown': '# hi'})}]}
    e = _eng(result=res)
    out = e.extract('https://example.org/p', only_main_content=True, wait_for=1500)
    assert out == '# hi'
    assert e._client.last_args['onlyMainContent'] is True
    assert e._client.last_args['waitFor'] == 1500


def test_crawl_passes_path_filters_and_depth():
    e = _eng()
    e.crawl('https://docs.x', max_pages=20, include_paths=['/docs/'],
            exclude_paths=['/blog/'], max_depth=3)
    args = e._client.last_args
    assert args['includePaths'] == ['/docs/']
    assert args['excludePaths'] == ['/blog/']
    assert args['maxDiscoveryDepth'] == 3