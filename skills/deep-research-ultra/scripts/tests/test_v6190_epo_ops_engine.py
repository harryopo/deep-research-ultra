"""v6.158.28：EPO OPS 专利引擎（离线，不联网）。

钉死四件事：
1. CQL 归一：裸关键词包成 ti="…"；已是 CQL 的原样用（`ti=battery` 不会被再包一层）
2. BadgerFish JSON 解析：公开号/标题/公开日/申请人/摘要/链接都对；缺 doc-number 的条目丢弃
3. 凭据门：缺 EPO_OPS_KEY/SECRET → search() 返回 None（不碰网络）
4. 认证 + 检索请求形状：Basic 认证、grant_type=client_credentials、Bearer 头、
   Range=1-N；token 进程内缓存（第二次不重复换 token）
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import pytest  # noqa: E402

from engines import patent_engines as PE  # noqa: E402
from engines.patent_engines import EpoOpsEngine, normalize_cql, parse_ops_search  # noqa: E402

SAMPLE = {
    "ops:world-patent-data": {
        "ops:biblio-search": {
            "@total-result-count": "2",
            "ops:search-result": {
                "exchange-documents": [
                    {
                        "exchange-document": {
                            "@country": "EP",
                            "@doc-number": "1000000",
                            "@kind": "A1",
                            "@family-id": "19768124",
                            "bibliographic-data": {
                                "publication-reference": {
                                    "document-id": [
                                        {"@document-id-type": "docdb", "date": {"$": "20000517"}},
                                        {"@document-id-type": "epodoc", "date": {"$": "20000520"}},
                                    ]
                                },
                                "invention-title": [
                                    {"@lang": "en", "$": "Solid state battery"},
                                    {"@lang": "de", "$": "Festkoerperbatterie"},
                                ],
                                "parties": {
                                    "applicants": {
                                        "applicant": [
                                            {"applicant-name": {"name": {"$": "Siemens AG"}}},
                                            {"applicant-name": {"name": {"$": "BASF SE"}}},
                                        ]
                                    }
                                },
                            },
                            "abstract": {"@lang": "en", "p": {"$": "A solid state battery with high stability."}},
                        }
                    },
                    {"exchange-document": {"@country": "US", "@doc-number": "", "@kind": "A1"}},
                ]
            },
        }
    }
}


def test_normalize_cql_wraps_keywords_and_keeps_cql():
    assert normalize_cql("solid state battery") == 'ti="solid state battery"'
    assert normalize_cql("ti=battery") == "ti=battery"
    assert normalize_cql("ipc=H01M10 and pd>=2020") == "ipc=H01M10 and pd>=2020"
    assert normalize_cql('  pa="Siemens AG" ') == 'pa="Siemens AG"'
    # 带括号 / 前置布尔 / ta 等索引字段也是合法 CQL，不能被包成标题短语
    assert normalize_cql("(ti=battery) and pa=Siemens") == "(ti=battery) and pa=Siemens"
    assert normalize_cql("not ti=battery") == "not ti=battery"
    assert normalize_cql("ta=battery") == "ta=battery"
    # 普通英文短语里出现 and 不算 CQL
    assert normalize_cql("research and development") == 'ti="research and development"'


def test_parse_ops_search_extracts_fields():
    out = parse_ops_search(SAMPLE, query="battery")
    assert len(out) == 1, "缺 doc-number 的条目应被丢弃"
    r = out[0]
    assert r.title == "Solid state battery"
    assert r.url == "https://patents.google.com/patent/EP1000000A1/en"
    assert r.published_date == "2000-05-17", "docdb 日期优先"
    assert r.author == "Siemens AG; BASF SE"
    assert "A solid state battery" in r.content
    assert r.source == r.engine == "epo-ops"
    assert r.raw.get("publication_number") == "EP1000000A1"
    assert r.raw.get("family_id") == "19768124"


def test_parse_error_envelope_is_empty_list():
    assert parse_ops_search({"fault": {"description": "quota"}}) == []
    assert parse_ops_search(None) == []


def test_missing_env_returns_none_and_does_not_touch_network(monkeypatch):
    monkeypatch.delenv("EPO_OPS_KEY", raising=False)
    monkeypatch.delenv("EPO_OPS_SECRET", raising=False)
    eng = EpoOpsEngine()
    assert eng.is_available() is False
    called = []
    monkeypatch.setattr(PE, "_http_post", lambda *a, **k: called.append("post"))
    monkeypatch.setattr(PE, "_http_get", lambda *a, **k: called.append("get"))
    assert eng.search("battery") is None
    assert called == []


def test_search_does_auth_then_cql_request_and_caches_token(monkeypatch):
    monkeypatch.setenv("EPO_OPS_KEY", "k-test")
    monkeypatch.setenv("EPO_OPS_SECRET", "s-test")
    PE._TOKEN_CACHE.clear()
    posts, gets = [], []

    def fake_post(url, **kw):
        posts.append((url, kw))
        return json.dumps({"access_token": "tok-1", "expires_in": 1200}).encode()

    def fake_get(url, **kw):
        gets.append((url, kw))
        return json.dumps(SAMPLE).encode()

    monkeypatch.setattr(PE, "_http_post", fake_post)
    monkeypatch.setattr(PE, "_http_get", fake_get)
    eng = EpoOpsEngine()
    assert eng.is_available() is True

    out = eng.search("solid state battery", max_results=5)
    assert [r.title for r in out] == ["Solid state battery"]
    assert len(posts) == 1
    auth_url, auth_kw = posts[0]
    assert auth_url == PE.OPS_AUTH_URL
    assert auth_kw["data"] == b"grant_type=client_credentials"
    assert auth_kw["headers"]["Authorization"].startswith("Basic ")
    get_url, get_kw = gets[0]
    assert "published-data/search/biblio" in get_url
    assert "Range=1-5" in get_url
    assert "ti%3D%22solid+state+battery%22" in get_url or "ti%3D%22solid%20state%20battery%22" in get_url
    assert get_kw["headers"]["Authorization"] == "Bearer tok-1"
    assert get_kw["headers"]["Accept"] == "application/json"

    # 第二次命中 token 缓存
    eng.search("ti=battery", max_results=3)
    assert len(posts) == 1
    assert len(gets) == 2
    assert "Range=1-3" in gets[1][0]


def test_auth_failure_returns_none(monkeypatch):
    monkeypatch.setenv("EPO_OPS_KEY", "bad")
    monkeypatch.setenv("EPO_OPS_SECRET", "bad")
    PE._TOKEN_CACHE.clear()
    monkeypatch.setattr(PE, "_http_post", lambda *a, **k: None)
    assert EpoOpsEngine().search("battery") is None


def test_registered_and_probeable():
    from research import build_registry
    import probe
    reg = build_registry()
    eng = reg.get("epo-ops")
    assert eng is not None and "search" in eng.metadata.capabilities
    assert probe.PROBE_QUERIES.get("epo-ops") == "ti=battery"


def test_setup_engines_script_lists_epo_keys():
    """一键体检脚本不能让新引擎的必需配置在清单里缺席（v6.158.29 修补）。"""
    ps1 = (SCRIPTS / "setup-engines.ps1").read_text(encoding="utf-8")
    assert "EPO_OPS_KEY" in ps1 and "EPO_OPS_SECRET" in ps1
    assert "4GB/周" in ps1 and "4GB/月" not in ps1