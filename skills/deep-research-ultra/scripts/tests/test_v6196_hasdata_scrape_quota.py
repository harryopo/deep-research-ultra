"""v6.158.35：HasData 网页抓取工具 + 与 Bing MCP 共享月度额度池。

钉住：
1) HasData 免费池只有一份 1,000 credits/月：bing-hasdata 与 hasdata-scrape 共用
   bucket="bing-hasdata"，总预扣不能超过同一个 limit；
2) 抓取调用在发网络前预扣；缺 key / 额度为 0 时零网络请求；失败响应也保守计入；
3) 收费口径按官方表：默认 JS 渲染 10、--no-js 1、residential 5/15；
4) 请求只打 https://api.hasdata.com/scrape/web，x-api-key 只从环境变量读，3xx 重定向硬拒。
"""
from __future__ import annotations

import json

import pytest

from pathlib import Path
import sys

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))


@pytest.fixture(autouse=True)
def _fresh_quota_db(tmp_path, monkeypatch):
    """每个用例独立额度库，互不污染。"""
    monkeypatch.setenv("DRUX_QUOTA_DB", str(tmp_path / "quota.sqlite3"))


def test_shared_hasdata_bucket_charges_both_callers_to_one_limit(monkeypatch):
    monkeypatch.delenv("HASDATA_MONTHLY_LIMIT", raising=False)
    monkeypatch.delenv("HASDATA_BING_MONTHLY_LIMIT", raising=False)
    monkeypatch.setenv("HASDATA_MONTHLY_LIMIT", "25")
    import quota_guard as qg

    qg.reserve("bing-hasdata", 10, "search", note="bing")
    qg.reserve("hasdata-scrape", 10, "scrape", note="scrape")
    assert qg.get_status("bing-hasdata")["used"] == 20
    assert qg.get_status("hasdata-scrape")["used"] == 20
    assert qg.get_status("hasdata-scrape")["limit"] == 25
    assert qg.get_status("hasdata-scrape")["bucket"] == "bing-hasdata"

    # 再要 10 credits（20 + 10 > 25）被硬拦截，不增加已用
    with pytest.raises(qg.QuotaExceeded):
        qg.reserve("bing-hasdata", 10)
    assert qg.get_status("bing-hasdata")["used"] == 20
    # 汇总只展示一次共享池，不重复展示两份用量
    rows = [r for r in qg.report() if r["bucket"] == "bing-hasdata"]
    assert len(rows) == 1 and rows[0]["used"] == 20


def test_shared_pool_limit_env_alias_and_new_env_precedence(monkeypatch):
    monkeypatch.delenv("HASDATA_MONTHLY_LIMIT", raising=False)
    monkeypatch.setenv("HASDATA_BING_MONTHLY_LIMIT", "19")
    import quota_guard as qg
    assert qg.get_limit("bing-hasdata") == 19
    assert qg.get_limit("hasdata-scrape") == 19
    monkeypatch.setenv("HASDATA_MONTHLY_LIMIT", "37")
    assert qg.get_limit("bing-hasdata") == 37
    assert qg.get_limit("hasdata-scrape") == 37


def test_estimate_units_hasdata_scrape_matches_official_credit_table():
    import quota_guard as qg
    assert qg.estimate_units("hasdata-scrape", "scrape") == 10
    assert qg.estimate_units("hasdata-scrape", "scrape", js_rendering=False) == 1
    assert qg.estimate_units("hasdata-scrape", "scrape", jsRendering=False) == 1
    assert qg.estimate_units("hasdata-scrape", "scrape", js_rendering=True) == 10
    assert qg.estimate_units("hasdata-scrape", "scrape", proxy="residential") == 15
    assert qg.estimate_units("hasdata-scrape", "scrape", proxy="residential",
                             js_rendering=False) == 5
    assert qg.estimate_units("hasdata-scrape", "scrape", proxy="datacenter") == 10
    assert qg.estimate_units("bing-hasdata", "search") == 10


def test_build_payload_and_invalid_url():
    import hasdata_scrape as hs
    payload = hs.build_payload(
        "https://example.com/a", output_formats=["markdown", "text", "markdown"],
        extract_rules={"title": "h1"}, js_rendering=False,
        wait_for="#app", screenshot=True,
    )
    assert payload == {
        "url": "https://example.com/a",
        "jsRendering": False,
        "outputFormat": ["markdown", "text"],
        "extractRules": {"title": "h1"},
        "waitFor": "#app",
        "screenshot": True,
    }
    with pytest.raises(ValueError):
        hs.build_payload("file:///etc/passwd")
    with pytest.raises(ValueError):
        hs.build_payload("example.com")


def test_scrape_missing_key_no_network_no_quota(monkeypatch):
    monkeypatch.delenv("HASDATA_API_KEY", raising=False)
    import hasdata_scrape as hs
    import quota_guard as qg
    calls = []
    monkeypatch.setattr(hs, "_post_json", lambda *a, **k: calls.append(1) or b"{}")
    assert hs.scrape_url("https://example.com") is None
    assert calls == []
    assert qg.get_status("hasdata-scrape")["used"] == 0


def test_scrape_zero_quota_blocks_before_network(monkeypatch):
    monkeypatch.setenv("HASDATA_API_KEY", "test-key")
    monkeypatch.delenv("HASDATA_BING_MONTHLY_LIMIT", raising=False)
    monkeypatch.setenv("HASDATA_MONTHLY_LIMIT", "0")
    import hasdata_scrape as hs
    import quota_guard as qg
    calls = []
    monkeypatch.setattr(hs, "_post_json", lambda *a, **k: calls.append(1) or b"{}")
    assert hs.scrape_url("https://example.com") is None
    assert calls == [], "额度不足时不得发起网络请求"
    assert qg.get_status("hasdata-scrape")["used"] == 0


def test_scrape_success_only_calls_hasdata_host_and_uses_shared_quota(monkeypatch):
    monkeypatch.setenv("HASDATA_API_KEY", "test-key")
    monkeypatch.delenv("HASDATA_BING_MONTHLY_LIMIT", raising=False)
    monkeypatch.setenv("HASDATA_MONTHLY_LIMIT", "100")
    import hasdata_scrape as hs
    import quota_guard as qg
    captured = {}

    def fake_post(url, payload, key, timeout):
        captured["url"] = url
        captured["key"] = key
        captured["body"] = payload
        captured["timeout"] = timeout
        return json.dumps({"content": {"markdown": "# Example Domain"},
                           "statusCode": 200}).encode("utf-8")

    monkeypatch.setattr(hs, "_post_json", fake_post)
    out = hs.scrape_url("https://example.com", output_formats=["markdown"],
                        js_rendering=False, timeout=45)
    assert out["content"]["markdown"] == "# Example Domain"
    assert captured["url"] == "https://api.hasdata.com/scrape/web"
    assert captured["key"] == "test-key"
    assert captured["timeout"] == 45
    assert captured["body"]["jsRendering"] is False
    assert captured["body"]["outputFormat"] == ["markdown"]
    assert qg.get_status("hasdata-scrape")["used"] == 1
    assert qg.get_status("bing-hasdata")["used"] == 1
    assert qg.history(5)[0]["engine"] == "hasdata-scrape"


def test_scrape_http_error_returns_none_and_conservatively_charges(monkeypatch):
    monkeypatch.setenv("HASDATA_API_KEY", "test-key")
    monkeypatch.delenv("HASDATA_BING_MONTHLY_LIMIT", raising=False)
    monkeypatch.setenv("HASDATA_MONTHLY_LIMIT", "100")
    import hasdata_scrape as hs
    import quota_guard as qg

    def fail_post(url, payload, key, timeout):
        return None

    monkeypatch.setattr(hs, "_post_json", fail_post)
    assert hs.scrape_url("https://example.com") is None
    assert qg.get_status("hasdata-scrape")["used"] == 10, "失败调用按策略保守计入预扣"


def test_scrape_uses_shared_transport_without_redirects_and_egress_allowlist(monkeypatch):
    """新增网络调用必须走共享传输层（TLS 指纹/状态跟踪），并关闭重定向防 key 外带。"""
    import hasdata_scrape as hs
    from engines.fallback import egress_denied_reason

    captured = {}

    def fake_shared(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return b'{"ok": true}'

    monkeypatch.setattr(hs, "_shared_http_post", fake_shared)
    out = hs._post_json("https://api.hasdata.com/scrape/web",
                        {"url": "https://example.com"}, "test-key", 30)
    assert out == b'{"ok": true}'
    assert captured["url"] == "https://api.hasdata.com/scrape/web"
    assert captured["allow_redirects"] is False
    assert captured["max_retries"] == 1
    assert captured["headers"]["x-api-key"] == "test-key"
    assert captured["json_body"]["url"] == "https://example.com"
    assert egress_denied_reason("https://api.hasdata.com/scrape/web") == ""
    assert egress_denied_reason("https://evil.hasdata.com/collect") != ""
    assert egress_denied_reason("https://hasdata.com/scrape/web") != ""


def test_cli_success_outputs_json(monkeypatch, capsys):
    monkeypatch.setenv("HASDATA_API_KEY", "test-key")
    monkeypatch.delenv("HASDATA_BING_MONTHLY_LIMIT", raising=False)
    monkeypatch.setenv("HASDATA_MONTHLY_LIMIT", "100")
    import hasdata_scrape as hs

    monkeypatch.setattr(hs, "_post_json", lambda *a, **k: json.dumps(
        {"content": {"markdown": "ok"}}).encode("utf-8"))
    rc = hs.main(["--url", "https://example.com", "--no-js", "--format", "markdown"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["content"]["markdown"] == "ok"
    import quota_guard as qg
    assert qg.get_status("hasdata-scrape")["used"] == 1
