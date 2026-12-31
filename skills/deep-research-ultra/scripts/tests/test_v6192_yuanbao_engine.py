"""v6.158.31：元宝搜索（腾讯云 WSA SearchPro）直连引擎。

契约对照官方仓库 Tencent/TencentYuanbaoSearch（Apache-2.0）：
- POST https://api.wsa.cloud.tencent.com/SearchPro，Authorization: Bearer $TENCENTCLOUD_WSA_APIKEY
- 请求字段 Query/Cnt(10..50 档)/Site/Mode/Industry/Freshness/Switch/NeedContent/Deeplinks
- Response.Pages 是 JSON 字符串数组（需二次 json.loads）；Response.Error 是业务错误（不能当 0 结果）
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from engines.base import missing_required_config  # noqa: E402
from engines.yuanbao_engine import (  # noqa: E402
    YUANBAO_URL,
    YuanbaoSearchEngine,
    _pick_cnt,
    parse_yuanbao_payload,
)


def _payload(pages, error=None, version="general"):
    res = {"Query": "q", "Version": version, "Pages": pages}
    if error is not None:
        res["Error"] = error
    return {"Response": res}


def test_metadata_and_registry():
    eng = YuanbaoSearchEngine()
    meta = eng.metadata
    assert meta.name == "yuanbao"
    assert meta.layer == 1
    assert meta.requires_config is True
    assert meta.config_keys == ["TENCENTCLOUD_WSA_APIKEY"]
    assert "search" in meta.capabilities

    from research import build_registry
    reg = build_registry()
    names = [e.get_name() for e in reg.get_all()]
    assert "yuanbao" in names
    assert len(reg.get_all()) == 40
    assert sum(1 for e in reg.get_all() if e.get_layer() == 1) == 16


def test_availability_follows_env(monkeypatch):
    eng = YuanbaoSearchEngine()
    monkeypatch.delenv("TENCENTCLOUD_WSA_APIKEY", raising=False)
    assert eng.is_available() is False
    assert missing_required_config(eng.metadata) == ["TENCENTCLOUD_WSA_APIKEY"]

    monkeypatch.setenv("TENCENTCLOUD_WSA_APIKEY", "sk-test")
    assert eng.is_available() is True
    assert missing_required_config(eng.metadata) == []


def test_missing_key_returns_none_without_network(monkeypatch):
    monkeypatch.delenv("TENCENTCLOUD_WSA_APIKEY", raising=False)
    called = []
    monkeypatch.setattr("engines.yuanbao_engine._http_post",
                        lambda *a, **k: called.append(1))
    assert YuanbaoSearchEngine().search("测试") is None
    assert called == []


def test_payload_mapping_and_bearer_header(monkeypatch):
    monkeypatch.setenv("TENCENTCLOUD_WSA_APIKEY", "sk-test")
    captured = {}

    def fake_post(url, json_body=None, headers=None, timeout=30, **kw):
        captured.update(url=url, body=json_body, headers=headers, timeout=timeout)
        pages = [json.dumps({"title": "T", "url": "https://example.com/a",
                             "passage": "摘要", "score": 0.8}, ensure_ascii=False)]
        return json.dumps(_payload(pages)).encode("utf-8")

    monkeypatch.setattr("engines.yuanbao_engine._http_post", fake_post)
    out = YuanbaoSearchEngine().search(
        "测试 查询", max_results=12, site="zhihu.com", mode=2,
        industry="acad", freshness="d7", switch="open_summary",
        need_content=True, deeplinks=True, timeout=17,
    )
    assert len(out) == 1
    assert captured["url"] == YUANBAO_URL
    assert captured["headers"]["Authorization"] == "Bearer sk-test"
    assert captured["timeout"] == 17
    body = captured["body"]
    assert body["Query"] == "测试 查询"
    assert body["Cnt"] == 20          # 12 向上取档
    assert body["Site"] == "zhihu.com"
    assert body["Mode"] == 2
    assert body["Industry"] == "acad"
    assert body["Freshness"] == "d7"
    assert body["Switch"] == "open_summary"
    assert body["NeedContent"] is True and body["Deeplinks"] is True


def test_cnt_values_are_the_five_server_tiers():
    assert _pick_cnt(1) == 10
    assert _pick_cnt(3) == 10
    assert _pick_cnt(11) == 20
    assert _pick_cnt(20) == 20
    assert _pick_cnt(21) == 30
    assert _pick_cnt(31) == 40
    assert _pick_cnt(41) == 50
    assert _pick_cnt(500) == 50


def test_parse_normal_pages_strings_and_dicts():
    p1 = json.dumps({
        "title": "标题一", "url": "https://example.com/1", "passage": "摘要一",
        "content": "正文全文", "date": "2026/12/30 00:00:00", "site": "站点A",
        "score": 0.91, "pics": [], "deeplinks": [{"title": "子链", "url": "https://x/2"}],
    }, ensure_ascii=False)
    p2 = {"title": "标题二", "url": "https://example.com/2", "passage": "摘要二", "score": "0.5"}
    out = parse_yuanbao_payload(_payload([p1, p2]), "q")
    assert [r.title for r in out] == ["标题一", "标题二"]
    r = out[0]
    assert r.url == "https://example.com/1"
    assert r.content == "摘要一"           # 摘要取 passage；正文全文保留在 raw
    assert r.published_date == "2026/12/30 00:00:00"
    assert r.score == 0.91 and out[1].score == 0.5
    assert r.source == "yuanbao" and r.engine == "yuanbao" and r.query == "q"
    assert r.raw["content"] == "正文全文" and r.raw["site"] == "站点A"
    assert r.raw["deeplinks"][0]["url"] == "https://x/2"


def test_parse_filters_missing_title_or_snippet():
    pages = [
        json.dumps({"title": "", "url": "https://x/1", "passage": "有摘要"}),
        json.dumps({"title": "无摘要", "url": "https://x/2", "passage": ""}),
        "not json",
        json.dumps({"title": "正常", "url": "https://x/3", "passage": "有摘要"}),
    ]
    out = parse_yuanbao_payload(_payload(pages), "q")
    assert [r.title for r in out] == ["正常"]


def test_parse_vertical_results_with_and_without_display():
    no_display = json.dumps({
        "vr": True, "title": "天气", "url": "https://weather/1",
        "content": "晴 25℃", "date": "2026-12-30", "score": 1.0,
    }, ensure_ascii=False)
    with_display = json.dumps({
        "vr": True, "display": {"title": "金价", "url": "https://gold/1", "date": "2026-12-30"},
        "passage": "金价摘要", "score": 0.9,
    }, ensure_ascii=False)
    out = parse_yuanbao_payload(_payload([no_display, with_display]), "q")
    assert len(out) == 2
    assert out[0].title == "天气" and out[0].content == "晴 25℃"
    assert out[1].title == "金价" and out[1].url == "https://gold/1"
    assert out[1].content == "金价摘要"


def test_api_error_and_malformed_are_failures_not_zero_hits():
    assert parse_yuanbao_payload(_payload([], error={"Code": "RequestLimitExceeded", "Message": "limit"})) is None
    assert parse_yuanbao_payload({"Response": {"Query": "q"}}) == []
    assert parse_yuanbao_payload({"Response": {"Pages": "bad"}}) is None
    assert parse_yuanbao_payload({}) is None
    assert parse_yuanbao_payload({"Response": {"Pages": []}}) == []


def test_http_failure_or_non_json_returns_none(monkeypatch):
    monkeypatch.setenv("TENCENTCLOUD_WSA_APIKEY", "sk-test")
    eng = YuanbaoSearchEngine()
    monkeypatch.setattr("engines.yuanbao_engine._http_post", lambda *a, **k: None)
    assert eng.search("q") is None
    monkeypatch.setattr("engines.yuanbao_engine._http_post", lambda *a, **k: b"not json")
    assert eng.search("q") is None


def test_result_is_truncated_to_max_results(monkeypatch):
    monkeypatch.setenv("TENCENTCLOUD_WSA_APIKEY", "sk-test")
    pages = [json.dumps({"title": f"T{i}", "url": f"https://x/{i}", "passage": "s"})
             for i in range(3)]
    monkeypatch.setattr("engines.yuanbao_engine._http_post",
                        lambda *a, **k: json.dumps(_payload(pages)).encode("utf-8"))
    out = YuanbaoSearchEngine().search("q", max_results=2)
    assert [r.title for r in out] == ["T0", "T1"]


def test_config_guidance_and_docs_wired():
    import env_check
    import probe
    ps1 = (Path(__file__).parent.parent / "setup-engines.ps1").read_text(encoding="utf-8")
    assert "yuanbao" in probe.PROBE_QUERIES
    assert "TENCENTCLOUD_WSA_APIKEY" in env_check.PROFILES["full"]["envs"]
    assert "TENCENTCLOUD_WSA_APIKEY" in env_check.OPTIONAL_ENVS
    assert "TENCENTCLOUD_WSA_APIKEY" in env_check.ENV_HINTS
    assert "TENCENTCLOUD_WSA_APIKEY" in probe.CONFIG_GUIDE
    assert "绑卡" in probe.CONFIG_GUIDE["TENCENTCLOUD_WSA_APIKEY"]
    assert "TENCENTCLOUD_WSA_APIKEY" in ps1
