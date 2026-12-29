# -*- coding: utf-8 -*-
"""v6.158.26：tavily-mcp 0.2.x / firecrawl-mcp 3.x 的返回格式与工具名适配。

实测（2026-12-29 接上真 key 之后）：
- tavily-mcp 0.2.22 工具名是 `tavily_search`（下划线）；旧常量写的是 `tavily-search`
  → MCP error -32601 Unknown tool → 整个 Tavily 引擎被判「不可用」。
- tavily_search 的返回不再是 JSON，而是 `Detailed Results:\\n\\nTitle: ...\\nID: ...
  \\nURL: ...\\nContent: ...` 的文本 → 旧解析只吃 JSON → 判「0 结果」。
- firecrawl-mcp 3.x 的 firecrawl_search 返回 {"success":true,"data":{"web":[...]}}，
  条目字段是 description 不是 content → 旧解析只认 results → 判「0 结果」。
"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import engines.mcp_engines as ME  # noqa: E402

TAVILY_TEXT = (
    "Detailed Results:\n\n"
    "Title: Python 官方文档\nID: a1b2-00\nURL: https://www.python.org/\n"
    "Content: # Python\nWelcome to Python.org\n\n"
    "Title: Second Hit\nID: c3d4-01\nURL: https://example.org/second\n"
    "Content: line one\nline two\n"
)

FIRECRAWL_JSON = ('{"success":true,"data":{"web":[{"url":"https://www.python.org/",'
                  '"title":"Welcome to Python.org","description":"python desc",'
                  '"position":1,"source":"web"}]}}')


def test_tavily_detailed_text_is_parsed_into_items():
    items = ME._parse_tavily_detailed(TAVILY_TEXT)
    assert len(items) == 2
    assert items[0]["url"] == "https://www.python.org/"
    assert items[0]["title"] == "Python 官方文档"
    assert "Welcome to Python.org" in items[0]["content"]
    assert items[1]["url"] == "https://example.org/second"
    assert "line two" in items[1]["content"]


def test_parse_mcp_result_falls_back_to_tavily_detailed_text():
    result = {"content": [{"type": "text", "text": TAVILY_TEXT}]}
    items = ME._parse_mcp_result(result)
    assert len(items) == 2 and items[0].get("url")


def test_firecrawl_data_web_shape_is_unwrapped():
    parsed = ME._loads_loose(FIRECRAWL_JSON)
    items = ME._items_from_parsed(parsed)
    assert len(items) == 1 and items[0]["url"] == "https://www.python.org/"
    sr = ME._build_search_result(items[0], "firecrawl", "firecrawl")
    assert sr.title == "Welcome to Python.org"
    assert sr.content == "python desc"


def test_parse_mcp_result_understands_firecrawl_text():
    result = {"content": [{"type": "text", "text": FIRECRAWL_JSON}]}
    items = ME._parse_mcp_result(result)
    assert len(items) == 1 and items[0].get("title")


def test_tavily_tool_names_use_underscore_and_compat_resolves():
    assert ME.TavilyMcpEngine.TOOL_SEARCH == "tavily_search"

    class _C:
        def list_tools(self):
            return [{"name": "tavily_search"}, {"name": "other"}]

        def call_tool(self, name, arguments, timeout=None):
            return {"called": name}

    assert ME._call_mcp_tool_compat(_C(), "tavily-search", {})["called"] == "tavily_search"
    assert ME._call_mcp_tool_compat(_C(), "tavily_search", {})["called"] == "tavily_search"

    class _NoLister:                       # 老测试替身没有 list_tools：照旧直接调
        def call_tool(self, name, arguments, timeout=None):
            return {"called": name}

    assert ME._call_mcp_tool_compat(_NoLister(), "tavily_search", {})["called"] == "tavily_search"