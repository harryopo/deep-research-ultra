"""`sogou-zhihu` 的主端点在 2026-12-13 已不存在 —— 现在它必须说得出自己走了哪条路。

实测（本机两轮，同一结论）：

    zhihu.sogou.com   DNS FAIL  gaierror [Errno 11001] getaddrinfo failed
    weixin.sogou.com  DNS 112.53.10.134（但 curl_cffi 取回 0 字节）
    www.sogou.com/web 200 → 4.7KB，正文里 `验证码` 与 `antispider` 都在（风控页）

也就是说搜狗这条通道整体不在了。旧行为是 `return None` —— 上层只能把它读成
「这个查询没结果」或「通道失败」，而真正的状态是**端点没了**。

修法沿用本文件已有的验证码出口：百度 `site:zhihu.com`。回退结果由百度引擎
自己标 `source/engine=baidu-serp`，所以来源如实；引擎名与 `SEARCH_URL` 保留
（名字是外部契约，端点留着是留痕）。

这几条都**不发网络**：只验分派与标签，不验百度今天回了什么。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from engines import cn_sources as cn      # noqa: E402

SENTINEL = object()

# 真被风控降级时的样子：几百字节的刷新外壳，没有任何结果结构
STUB_PAGE = (b'<html><head><meta http-equiv="refresh" content="0;url=/error.html">'
             b'</head><body>find something</body></html>')


def _engine_with_fallback(monkeypatch, http_returns):
    """把主端点打桩，并把 `_fallback_baidu` 换成记录器 —— 不在测试里发网络。"""
    calls = []
    monkeypatch.setattr(cn, '_http_get', lambda *a, **k: http_returns)
    eng = cn.SogouZhihuEngine()
    monkeypatch.setattr(eng, '_fallback_baidu',
                        lambda q, n, p: calls.append((q, n, p)) or [SENTINEL])
    return eng, calls


def test_dead_primary_falls_back_instead_of_reporting_none(monkeypatch):
    """DNS 失败（`_http_get` 返回 None）时不许 `return None` —— 那会被读成「0 结果」。"""
    eng, calls = _engine_with_fallback(monkeypatch, None)
    got = eng.search('大模型 幻觉', max_results=5)
    assert got == [SENTINEL], '主端点不通时没有落到百度 site:zhihu.com：%r' % (got,)
    assert calls and calls[0][:2] == ('大模型 幻觉', 5), calls


def test_stub_page_also_falls_back(monkeypatch):
    """1.4KB 风控空壳与「取不到」是同一件事，走同一条出口。"""
    eng, calls = _engine_with_fallback(monkeypatch, STUB_PAGE)
    got = eng.search('检索增强', max_results=3)
    assert got == [SENTINEL], '空壳页没有落到回退通道：%r' % (got,)
    assert calls and calls[0][:2] == ('检索增强', 3), calls


def test_fallback_asks_baidu_for_the_zhihu_site_only(monkeypatch):
    """回退必须限定 `site:zhihu.com` —— 否则这个引擎会悄悄变成「又一个百度」。"""
    seen = {}

    class _FakeBaidu:
        def search(self, query, max_results=10, **kwargs):
            seen.update(kwargs)
            seen['query'] = query
            return [SENTINEL]

    monkeypatch.setattr(cn, 'BaiduSerpEngine', _FakeBaidu)
    monkeypatch.setattr(cn, '_http_get', lambda *a, **k: None)
    got = cn.SogouZhihuEngine().search('大模型 幻觉', max_results=4)
    assert got == [SENTINEL]
    assert seen.get('site') == 'zhihu.com', '回退没限定站点，等于放开了整站检索：%r' % (seen,)


def test_metadata_does_not_claim_sogou_still_works():
    """`--list` 会原样印 description。端点没了还写着「搜狗知乎搜索」，就是在骗人。"""
    desc = cn.SogouZhihuEngine().metadata.description
    assert ('下线' in desc) or ('回退' in desc), (
        'description 仍宣称搜狗可用：%r' % desc)


def test_the_dead_url_is_kept_as_a_trace_not_deleted():
    """端点不删：名字与 URL 是外部契约（文档/基准/评测都在引用），删了反而看不清历史。"""
    assert cn.SogouZhihuEngine.SEARCH_URL == 'https://zhihu.sogou.com/zhihu'


def test_parse_path_is_untouched_when_a_real_page_arrives(monkeypatch):
    """回退只挡「取不到」这一支：真页面来了仍走原解析，不能被回退吃掉。"""
    page = (b'<html><div class="vrwrap"><h3 class="vr-title ">'
            b'<a href="/link?url=AAA">RAG \xe6\xa3\x80\xe7\xb4\xa2\xe5\xa2\x9e\xe5\xbc\xba</a></h3>'
            b'<div class="fz-mid space-txt">\xe4\xb8\xba\xe4\xba\x86\xe8\xa7\xa3\xe5\x86\xb3'
            b'\xe8\xbf\x99\xe4\xb8\xaa\xe9\x97\xae\xe9\xa2\x98</div></div>'
            b'<!-- ResultListViewEnd --><!--' + b'x' * 30000 + b'-->')
    monkeypatch.setattr(cn, '_http_get', lambda *a, **k: page)
    monkeypatch.setattr(cn, '_sogou_expand_links', lambda results, *a, **k: results)
    eng = cn.SogouZhihuEngine()
    monkeypatch.setattr(eng, '_fallback_baidu',
                        lambda *a, **k: pytest.fail('真页面不该走回退'))
    got = eng.search('检索增强', max_results=5) or []
    assert got and got[0].title.startswith('RAG'), got
