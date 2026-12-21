"""v6.141 W5：域名黑白名单（--include-domain / --exclude-domain）。

守三件事：
1. **只传给声明了 domain_filter 的源**——没这个入参的引擎收到 kwargs 会炸或静默忽略；
2. **不支持的源必须被点名**——静默忽略会让用户把全网结果当站内结果读；
3. **域名限定必须进缓存 key**——不进就会串：限定 arxiv 的一跑被不限定的缓存命中。

不发任何网络请求：假引擎断言 kwargs 形状；Tavily 那条只断言"请求体里有没有这俩字段"。
"""
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

from research import _domain_kwargs                      # noqa: E402
from cache import LRUCache                               # noqa: E402


class _Args:
    def __init__(self, inc=None, exc=None):
        self.include_domain = inc
        self.exclude_domain = exc


class _Engine:
    def __init__(self, name='tavily', caps=('search', 'domain_filter'), boom=False):
        self._name = name
        self._caps = set(caps)
        self._boom = boom
        self.calls = []

    def get_name(self):
        return self._name

    def has_capability(self, cap):
        if self._boom:
            raise RuntimeError('capability 查不动')
        return cap in self._caps

    def search(self, query, max_results=10, **kwargs):
        self.calls.append({'query': query, 'kwargs': dict(kwargs)})
        return []


def test_supported_engine_gets_both_keys():
    eng = _Engine()
    kw = _domain_kwargs(eng, _Args(['arxiv.org'], ['csdn.net']))
    assert kw == {'include_domains': ['arxiv.org'], 'exclude_domains': ['csdn.net']}


def test_only_include_sends_only_include():
    """只给白名单时不许凭空塞一个空 exclude_domains——某些服务端会把空数组当"全部排除"。"""
    kw = _domain_kwargs(_Engine(), _Args(['arxiv.org'], None))
    assert kw == {'include_domains': ['arxiv.org']}


def test_unsupported_engine_is_named_not_silently_ignored():
    bad = set()
    eng = _Engine(name='duckduckgo', caps=('search',))
    assert _domain_kwargs(eng, _Args(['arxiv.org']), bad) == {}
    assert bad == {'duckduckgo'}


def test_capability_probe_failure_degrades_to_unsupported():
    bad = set()
    eng = _Engine(name='weird', boom=True)
    assert _domain_kwargs(eng, _Args(None, ['x.com']), bad) == {}
    assert bad == {'weird'}


def test_no_flags_no_kwargs_no_noise():
    bad = set()
    assert _domain_kwargs(_Engine(caps=()), _Args(None, None), bad) == {}
    assert bad == set()


def test_args_without_the_attributes_do_not_crash():
    """老调用方（或测试替身）没有这两个字段时，等价于没给参数。"""
    class Bare:
        pass
    assert _domain_kwargs(_Engine(), Bare()) == {}


def test_cache_key_separates_domain_scopes():
    """限定 arxiv 的一跑不能命中不限定的缓存——否则站内结果变成全网结果。"""
    base = dict(sources='tavily', language='auto', region='cn', depth='quick')
    a = LRUCache.make_key('稀疏注意力', include_domains='arxiv.org', **base)
    b = LRUCache.make_key('稀疏注意力', **base)
    c = LRUCache.make_key('稀疏注意力', include_domains='csdn.net', **base)
    assert len({a, b, c}) == 3


def test_tavily_declares_the_capability_it_actually_supports():
    """声明了就得兑现：tavily-search 的入参里确实有 include_domains/exclude_domains。"""
    from engines.mcp_engines import TavilyMcpEngine
    eng = TavilyMcpEngine()
    assert 'domain_filter' in eng.metadata.capabilities

    captured = {}

    class _Client:
        def is_available(self):
            return True

        def call_tool(self, tool, arguments, timeout=None):
            captured.update(arguments)
            return None      # 会话没跑通 → search 返回 None，正好不用碰解析

    eng._client = _Client()
    eng.search('sparse attention', max_results=5,
               include_domains=['arxiv.org'], exclude_domains=['csdn.net'])
    assert captured['include_domains'] == ['arxiv.org']
    assert captured['exclude_domains'] == ['csdn.net']
