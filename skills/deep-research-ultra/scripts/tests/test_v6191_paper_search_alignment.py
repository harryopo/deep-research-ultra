"""v6.158.30：paper-search 对齐真实 Node MCP schema + 学术来源合规收敛。

2026-12-30 深度调研实测（paper-search-mcp-nodejs tools/list）：
- 真实参数是 query / maxResults / year；旧实现传 limit/source/year_from/year_to 被静默丢弃，
  默认只回 Crossref 10 条、max_results 形同虚设，source=openalex 指向不存在的工具。
- 服务端虽然带 search_scihub / search_google_scholar，但按合规红线不接：
  Sci-Hub（含镜像检查）与 Google Scholar 抓取不调用，显式点名也拒绝且不启动会话。
- 多源搜索在同一个 MCP 会话里顺序调用（npx 冷启动只付一次），合并去重后截到 max_results。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from engines.mcp_engines import PaperSearchMcpEngine  # noqa: E402


def _ok(items):
    text = f"Found {len(items)} papers.\n\n" + json.dumps(items, ensure_ascii=False)
    return {"result": {"content": [{"type": "text", "text": text}], "isError": False}}


def _err(msg="boom"):
    return {"result": {"content": [{"type": "text", "text": msg}], "isError": True}}


class _Session:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []
        self.closed = False
        self.error = ""

    def request(self, method, params):
        assert method == "tools/call", method
        name = params["name"]
        self.calls.append((name, dict(params.get("arguments") or {})))
        resp = self.responses.get(name)
        if callable(resp):
            return resp(params.get("arguments") or {})
        return resp

    def close(self):
        self.closed = True


class _Client:
    server_name = "paper-search"

    def __init__(self, session):
        self.session = session
        self.open_calls = []
        self.last_error = ""

    def open_session(self, timeout=None):
        self.open_calls.append(timeout)
        return self.session


def _engine(responses):
    eng = PaperSearchMcpEngine()
    sess = _Session(responses)
    cli = _Client(sess)
    eng._client = cli
    return eng, sess, cli


# ------------------------------------------------------------
# 1) 默认并查三源、单会话、参数对齐、去重、字段映射
# ------------------------------------------------------------

def test_default_queries_three_sources_in_one_session_and_merges_dedup():
    arxiv_items = [
        {"title": "A1", "url": "https://arxiv.org/abs/1", "doi": "10.1/dup",
         "authors": "X; Y", "abstract": "abs-1", "published_date": "2024-01-01"},
        {"title": "A2", "url": "https://arxiv.org/abs/2"},
    ]
    crossref_items = [
        {"title": "Dup from crossref", "url": "https://doi.org/10.1/dup", "doi": "10.1/dup"},
        {"title": "C3", "url": "https://doi.org/10.3/c3", "doi": "10.3/c3"},
    ]
    eng, sess, cli = _engine({
        "search_arxiv": _ok(arxiv_items),
        "search_semantic_scholar": _err("429 shared pool"),
        "search_crossref": _ok(crossref_items),
    })
    out = eng.search("graph neural network", max_results=4)

    assert len(cli.open_calls) == 1, "三个平台应在同一个 MCP 会话里查（npx 冷启动只付一次）"
    assert sess.closed is True
    names = [c[0] for c in sess.calls]
    assert names == ["search_arxiv", "search_semantic_scholar", "search_crossref"], names
    for _name, args in sess.calls:
        assert args["query"] == "graph neural network"
        assert args["maxResults"] == 4
        assert "limit" not in args and "source" not in args and "year_from" not in args

    assert out is not None and [r.title for r in out] == ["A1", "A2", "C3"], \
        f"按平台轮转合并 + DOI 去重后应剩 3 条：{[r.title for r in out] if out else out}"
    assert out[0].author == "X; Y" and out[0].content == "abs-1"
    assert out[0].engine == "paper-search-arxiv"
    assert out[0].published_date == "2024-01-01"
    assert out[2].engine == "paper-search-crossref"


# ------------------------------------------------------------
# 2) max_results 真生效（写到 maxResults 并截断）
# ------------------------------------------------------------

def test_max_results_is_sent_as_maxResults_and_caps_output():
    items = [{"title": f"T{i}", "url": f"https://arxiv.org/abs/{i}"} for i in range(5)]
    eng, sess, _cli = _engine({"search_arxiv": _ok(items)})
    out = eng.search("q", max_results=2, source="arxiv")
    assert len(out) == 2 and [r.title for r in out] == ["T0", "T1"]
    assert sess.calls[0][1]["maxResults"] == 2
    assert "limit" not in sess.calls[0][1]


def test_maxResults_is_clamped_to_server_max_100():
    eng, sess, _cli = _engine({"search_arxiv": _ok([{"title": "T", "url": "https://x/1"}])})
    eng.search("q", max_results=500, source="arxiv")
    assert sess.calls[0][1]["maxResults"] == 100


# ------------------------------------------------------------
# 3) 合规红线：Sci-Hub / Google Scholar 不接、不启动会话
# ------------------------------------------------------------

def test_blocked_sources_are_refused_without_opening_session(capsys):
    for src in ("scihub", "sci-hub", "google_scholar", "scholar", "googlescholar",
                "scihub,google_scholar"):
        eng, sess, cli = _engine({})
        assert eng.search("q", max_results=3, source=src) is None, f"{src} 应被拒绝"
        assert cli.open_calls == [], f"{src} 不应启动 MCP 会话"
        err = capsys.readouterr().err
        assert "禁用" in err and "合规红线" in err, err


def test_blocked_source_is_dropped_but_allowed_one_still_runs(capsys):
    eng, sess, _cli = _engine({
        "search_arxiv": _ok([{"title": "A", "url": "https://arxiv.org/abs/1"}]),
    })
    out = eng.search("q", max_results=3, source="scihub,arxiv")
    assert [r.title for r in out] == ["A"]
    assert [c[0] for c in sess.calls] == ["search_arxiv"]
    assert "禁用 scihub" in capsys.readouterr().err


def test_unknown_or_removed_source_is_rejected_not_silently_crossref(capsys):
    # openalex 不在 Node 版 23 工具里（旧 SUPPORTED_SOURCES 已移除），未知源不能静默回退到默认查询
    eng, sess, cli = _engine({})
    assert eng.search("q", source="openalex") is None
    assert cli.open_calls == []
    assert "不支持 source" in capsys.readouterr().err


def test_supported_sources_do_not_contain_scihub_or_scholar():
    s = set(PaperSearchMcpEngine.SUPPORTED_SOURCES)
    assert s == {"arxiv", "pubmed", "biorxiv", "medrxiv",
                 "semantic_scholar", "crossref", "iacr"}
    assert "openalex" not in s
    assert not (s & PaperSearchMcpEngine.BLOCKED_SOURCES)


# ------------------------------------------------------------
# 4) 别名、年份/过滤参数映射
# ------------------------------------------------------------

def test_source_alias_and_year_range_become_year_string():
    eng, sess, _cli = _engine({
        "search_semantic_scholar": _ok([{"title": "S", "url": "https://s2.org/1"}]),
    })
    out = eng.search("q", max_results=5, source="semantic",
                     year_from=2020, year_to=2024)
    assert len(out) == 1
    name, args = sess.calls[0]
    assert name == "search_semantic_scholar"
    assert args["year"] == "2020-2024"
    assert args["maxResults"] == 5


def test_arxiv_filters_and_open_ended_year():
    eng, sess, _cli = _engine({
        "search_arxiv": _ok([{"title": "A", "url": "https://arxiv.org/abs/1"}]),
    })
    eng.search("q", source="arxiv", year_from=2022, category="cs.LG", sortBy="date")
    args = sess.calls[0][1]
    assert args["year"] == "2022-"
    assert args["category"] == "cs.LG" and args["sortBy"] == "date"


# ------------------------------------------------------------
# 5) 通道失败 vs 0 命中；字段映射
# ------------------------------------------------------------

def test_all_fail_is_none_but_success_with_zero_items_is_empty_list():
    eng, _sess, _cli = _engine({
        "search_arxiv": _err("timeout"),
        "search_semantic_scholar": _err("429"),
        "search_crossref": _err("timeout"),
    })
    assert eng.search("q", max_results=3) is None

    eng2, _sess2, _cli2 = _engine({"search_arxiv": _ok([])})
    assert eng2.search("q", max_results=3, source="arxiv") == []


def test_paper_item_mapping_doi_url_list_authors_and_abstract():
    item = {"title": "P", "doi": "10.9/x", "authors": ["A", "B"],
            "abstract": "sum", "published_date": "2025-02-03"}
    eng, _sess, _cli = _engine({"search_arxiv": _ok([item])})
    out = eng.search("q", source="arxiv")
    r = out[0]
    assert r.url == "https://doi.org/10.9/x"
    assert r.author == "A; B"
    assert r.content == "sum"
    assert r.published_date == "2025-02-03"
    assert r.source == "paper-search"


# ------------------------------------------------------------
# 6) 配置指引：CROSSREF_MAILTO / S2_API_KEY 进 env_check 与 setup 脚本
# ------------------------------------------------------------

def test_academic_rate_limit_envs_are_declared_everywhere():
    import env_check
    import probe
    for k in ("S2_API_KEY", "CROSSREF_MAILTO"):
        assert k in env_check.OPTIONAL_ENVS
        assert k in env_check.PROFILES["academic"]["envs"]
        assert k in env_check.PROFILES["full"]["envs"]
        assert k in env_check.ENV_HINTS
        assert k in probe.CONFIG_GUIDE
    assert "polite" in probe.CONFIG_GUIDE["CROSSREF_MAILTO"].lower()
    ps1 = (Path(__file__).parent.parent / "setup-engines.ps1").read_text(encoding="utf-8")
    assert "CROSSREF_MAILTO" in ps1


# ------------------------------------------------------------
# 7) 文档口径：不再写 14 学术平台；合规与参数契约写明
# ------------------------------------------------------------

def test_docs_reflect_seven_public_sources_and_redline():
    repo = Path(__file__).resolve().parents[4]
    refs = repo / "skills" / "deep-research-ultra" / "references"
    readme = (repo / "README.md").read_text(encoding="utf-8")
    ds = (refs / "data-sources.md").read_text(encoding="utf-8")
    mc = (refs / "mcp-config.md").read_text(encoding="utf-8")
    assert "7 个公开学术源" in readme
    assert "7 公开源" in ds
    assert "14 学术平台聚合" not in ds and "聚合 14 学术平台" not in mc
    for text in (readme, mc):
        assert "Sci-Hub" in text and "Google Scholar" in text
    assert "maxResults" in mc