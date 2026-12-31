"""
Deep Research Ultra v4.0 — Layer 1: MCP 服务器引擎封装

五个 MCP 引擎：
- TavilyMcpEngine: AI 搜索 + 内容提取 + 爬取（1000 次/月免费）
- FirecrawlMcpEngine: 搜索 + 抓取 + 浏览器自动化（1,000 credits/月免费）
- OpenWebsearchMcpEngine: 完全免费、无 Key、Bing/百度/CSDN/掘金多引擎
- ArxivMcpEngine: arXiv 论文搜索与下载（完全免费）
- PaperSearchMcpEngine: 7 个公开学术源聚合（默认 arXiv/Semantic Scholar/Crossref；禁用 Sci-Hub/Google Scholar）

每个引擎通过 McpClient 与 MCP 服务器通信，支持：
- 配置检测（is_available）
- 搜索（search）
- 内容提取（extract，部分引擎）
- 爬取（crawl，部分引擎）
"""

import json
import os
import re
import sys
from typing import Dict, List, Optional, Any

from .base import SearchEngine, SearchResult, EngineMetadata
from .mcp_client import McpClient
import quota_guard  # v6.158.32：月度免费额度闸门（调用前预扣，超额硬拦截）


# ============================================================
# 通用辅助函数
# ============================================================

_JSON_SCAN_LIMIT = 8      # 抬头散文里也可能有花括号，最多试这么多个候选起点


def _loads_loose(text: str) -> Any:
    """整段不是 JSON 时，从文本里找出真正可解析的那段 JSON。

    实测形态：paper-search 的 search_papers 返回 `"Found 10 papers.\n\n[ ... ]"`——
    散文抬头 + JSON 数组。只做整段 json.loads 会把这种响应当成纯文本，条目全丢，
    一个当天正常出数据的好源就被判成"查询词无命中"。解析不出来返回 None。
    """
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    tried = 0
    for i, ch in enumerate(text):
        if ch not in '[{':
            continue
        tried += 1
        if tried > _JSON_SCAN_LIMIT:
            return None
        try:
            return json.loads(text[i:])
        except json.JSONDecodeError:
            continue
    return None


def _items_from_parsed(parsed: Any) -> List[Dict]:
    """把解析出来的 JSON 归一成条目列表（数组直接用，单对象或带 results 的展开）。

    v6.158.26：firecrawl-mcp 3.x 的 firecrawl_search 返回
    `{"success": true, "data": {"web": [{url,title,description,...}]}}`——
    旧实现只认 `results`，整包被当成单条 dict → 没有 url/title → 误报「0 结果」。
    """
    if isinstance(parsed, list):
        return [x for x in parsed if isinstance(x, dict)]
    if isinstance(parsed, dict):
        inner = parsed.get("results")
        if isinstance(inner, list):
            return [x for x in inner if isinstance(x, dict)]
        data = parsed.get("data")
        if isinstance(data, dict):
            for key in ("web", "results", "news", "images"):
                v = data.get(key)
                if isinstance(v, list):
                    return [x for x in v if isinstance(x, dict)]
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict)]
        for key in ("web", "items"):
            v = parsed.get(key)
            if isinstance(v, list):
                return [x for x in v if isinstance(x, dict)]
        return [parsed]
    return []


def _parse_tavily_detailed(text: str) -> List[Dict]:
    """拆 tavily-mcp 0.2.x 的「Detailed Results」文本（v6.158.26）。

    实测 tavily-mcp 0.2.22：tavily_search 返回的不是 JSON，而是一段文本：
        Detailed Results:\\n\\nTitle: ...\\nID: ...\\nURL: ...\\nContent: ...\\n\\nTitle: ...
    旧解析只吃 JSON → 整段被当单条 {"text": ...} → 无 url/title → 判「0 结果」。
    """
    if not text or "Title:" not in text or "URL:" not in text:
        return []
    body = text
    if body.lstrip().startswith("Detailed Results"):
        body = body.split("\n\n", 1)[1] if "\n\n" in body else body
    out: List[Dict] = []
    for part in re.split(r"(?m)^(?=Title: )", body):
        part = part.strip()
        if not part.startswith("Title: "):
            continue
        m = re.match(r"^Title: (.*?)\r?\nID: (.*?)\r?\nURL: (.*?)\r?\nContent: ?(.*)$",
                     part, re.S)
        if m:
            title, rid, url, content = m.groups()
            out.append({"title": title.strip(), "url": url.strip(),
                        "content": content.strip(), "id": rid.strip()})
            continue
        d = {}
        for fm in re.finditer(r"(?m)^(Title|ID|URL|Content):\s*(.*)$", part):
            d.setdefault(fm.group(1).lower(), fm.group(2))
        if d.get("url") or d.get("title"):
            out.append(d)
    return out


def _parse_mcp_result(result: Optional[Dict]) -> List[Dict]:
    """
    解析 MCP 工具调用的返回结果

    MCP 返回格式：
    {
        "content": [
            {"type": "text", "text": "..."},
            {"type": "text", "text": "..."}
        ]
    }

    或一些 MCP 直接返回结构化数据。text 里既可能是纯 JSON，也可能先带一句散文抬头。

    Returns:
        解析后的字典列表
    """
    if not result:
        return []
    # 错误响应
    if "error" in result:
        return []
    # content 字段
    content = result.get("content", [])
    if isinstance(content, list):
        parsed_items = []
        for item in content:
            if not isinstance(item, dict):
                continue
            text = item.get("text", "")
            if not text:
                continue
            items = _items_from_parsed(_loads_loose(text))
            if not items:
                items = _parse_tavily_detailed(text)
            # 一条都没解析出来才退回纯文本，不拿它冒充结果条目
            parsed_items.extend(items) if items else parsed_items.append({"text": text})
        return parsed_items
    # 直接返回字典
    if isinstance(content, dict):
        return [content]
    return []


def _build_search_result(item: Dict, source: str, engine: str) -> SearchResult:
    """从字典构建 SearchResult"""
    return SearchResult(
        title=item.get('title', '') or item.get('name', ''),
        url=item.get('url', '') or item.get('link', ''),
        content=item.get('content', '') or item.get('snippet', '') or item.get('summary', '') or item.get('description', '') or item.get('text', ''),
        source=source,
        score=float(item.get('score', 0.0) or 0.0),
        published_date=item.get('published_date', '') or item.get('published', '') or item.get('date', ''),
        author=item.get('author', ''),
        engine=engine,
        raw=item,
    )


def _call_mcp_tool_compat(client, tool: str, arguments: Dict, timeout: Optional[float] = None):
    """调 MCP 工具；服务端工具名在连字符/下划线两种风格间漂移时自动认一下。

    v6.158.26：实测 tavily-mcp 0.2.22 把工具名改成 `tavily_search`（下划线），
    旧常量写的是 `tavily-search` → MCP error -32601 Unknown tool → 整个 Tavily 判坏。
    这里先看服务端 tools 清单，发现没有原名字就换另一种分隔符再调（旧版本仍兼容）。
    """
    name = tool
    try:
        lister = getattr(client, "list_tools", None)
        tools = lister() if callable(lister) else None
        names = {t.get("name") for t in (tools or []) if isinstance(t, dict)}
        if names and tool not in names:
            alt = tool.replace("_", "-") if "_" in tool else tool.replace("-", "_")
            if alt in names:
                name = alt
    except Exception:
        pass
    return client.call_tool(name, arguments, timeout=timeout)


# ============================================================
# 1. Tavily MCP 引擎
# ============================================================

class TavilyMcpEngine(SearchEngine):
    """
    Tavily MCP 引擎

    能力：search / extract / map / crawl
    需要：TAVILY_API_KEY（1000 次/月免费）
    国内可用：[OK]
    """

    # 工具名常量（v6.158.26：tavily-mcp 0.2.x 是下划线；连字符旧版由 compat 兜底）
    TOOL_SEARCH = "tavily_search"
    TOOL_EXTRACT = "tavily_extract"
    TOOL_MAP = "tavily_map"
    TOOL_CRAWL = "tavily_crawl"

    def __init__(self):
        self._client = McpClient("tavily")

    @property
    def metadata(self) -> EngineMetadata:
        return EngineMetadata(
            name="tavily",
            layer=1,
            description="Tavily AI 搜索引擎（1000 次/月免费，支持搜索/提取/爬取）",
            requires_config=True,
            config_keys=["TAVILY_API_KEY"],
            is_async_supported=True,
            is_china_friendly=True,
            priority=130,  # v6.158.32：限额免费引擎只做补充，排在不限次数的源之后
            # domain_filter：只有 Tavily 的 tavily-search 接受 include_domains /
            # exclude_domains（见本类 search()）；其它源没这个入参，声明了就得兑现。
            capabilities=["search", "extract", "crawl", "domain_filter"],
        )

    def is_available(self) -> bool:
        return self._client.is_available()

    def search(self, query: str, max_results: int = 10, **kwargs) -> Optional[List[SearchResult]]:
        """
        Tavily 搜索

        Args:
            query: 搜索关键词
            max_results: 最大结果数
            **kwargs:
                search_depth: 'basic' 或 'advanced'（高级模式更深入）
                topic: 'general' 或 'news'
                days: 新闻模式下返回最近 N 天
                include_domains: 仅包含这些域名
                exclude_domains: 排除这些域名
        """
        arguments = {
            "query": query,
            "max_results": max_results,
            "search_depth": kwargs.get("search_depth", "basic"),
            "topic": kwargs.get("topic", "general"),
            "include_answer": kwargs.get("include_answer", True),
            # v6.120（X-D19 A 方案）：默认拿 raw_content——证据建立在 snippet 上会
            # 漏限定条件、把"有研究显示"变"定论"（CRAAP/支持度判断全在摘要上做）。
            # 缓存 key 需含该维度（v6.15 设计 4.1 注意项，防不同 effort 串缓存）。
            "include_raw_content": kwargs.get("include_raw_content", True),
        }
        if "days" in kwargs:
            arguments["days"] = kwargs["days"]
        if "include_domains" in kwargs:
            arguments["include_domains"] = kwargs["include_domains"]
        if "exclude_domains" in kwargs:
            arguments["exclude_domains"] = kwargs["exclude_domains"]

        if not quota_guard.reserve_or_warn(
                "tavily",
                quota_guard.estimate_units("tavily", "search",
                                           search_depth=arguments["search_depth"]),
                "search", note=str(query)[:80]):
            return None
        result = _call_mcp_tool_compat(self._client, self.TOOL_SEARCH, arguments,
                                       timeout=kwargs.get('mcp_timeout'))
        if result is None:      # 会话没跑通＝这个源今天没有，不能报成"0 结果"
            return None
        items = _parse_mcp_result(result)
        return [_build_search_result(item, "tavily", "tavily") for item in items if item.get('url') or item.get('title')]

    def extract(self, url: str, **kwargs) -> Optional[str]:
        """Tavily 内容提取"""
        urls = url if isinstance(url, list) else [url]
        units = quota_guard.estimate_units(
            "tavily", "extract", urls=urls,
            extract_depth=kwargs.get("extract_depth", "basic"))
        if not quota_guard.reserve_or_warn("tavily", units, "extract",
                                           note=str(urls[:1])[:80]):
            return None
        result = _call_mcp_tool_compat(self._client, self.TOOL_EXTRACT, {
            "urls": urls,
        })
        items = _parse_mcp_result(result)
        if not items:
            return None
        # 拼接所有提取的内容
        contents = []
        for item in items:
            content = item.get('raw_content', '') or item.get('content', '') or item.get('text', '')
            if content:
                contents.append(content)
        return '\n\n'.join(contents) if contents else None

    def crawl(self, url: str, max_pages: int = 10, **kwargs) -> Optional[List[SearchResult]]:
        """Tavily 网站爬取"""
        units = quota_guard.estimate_units(
            "tavily", "crawl", max_pages=max_pages,
            extract_depth=kwargs.get("extract_depth", "basic"))
        if not quota_guard.reserve_or_warn("tavily", units, "crawl",
                                           note=str(url)[:80]):
            return None
        result = _call_mcp_tool_compat(self._client, self.TOOL_CRAWL, {
            "url": url,
            "max_depth": kwargs.get("max_depth", 2),
            "limit": max_pages,
        })
        items = _parse_mcp_result(result)
        return [_build_search_result(item, "tavily", "tavily-crawl") for item in items if item.get('url')]


# ============================================================
# 2. Firecrawl MCP 引擎
# ============================================================

class FirecrawlMcpEngine(SearchEngine):
    """
    Firecrawl MCP 引擎

    能力：search / scrape / crawl / map / domain_filter
    需要：FIRECRAWL_API_KEY（免费 1,000 credits/月，无需绑卡；无 key 的 keyless 模式也有限额）
    国内可用：[OK]（远程服务）

    v6.158.27：对齐 firecrawl-mcp 3.x 参数面（2026-12-29 实测 schema）——
    search 支持 includeDomains/excludeDomains/tbs/sources/categories/highlights/scrapeOptions；
    scrape 支持 onlyMainContent/waitFor/actions/maxAge；crawl 支持 includePaths/
    excludePaths/maxDiscoveryDepth/sitemap；新增 map()（站点 URL 发现，可带 search 词
    按相关性排序——借鉴 Firecrawl「按需升一级端点」的用法）。
    """

    TOOL_SEARCH = "firecrawl_search"
    TOOL_SCRAPE = "firecrawl_scrape"
    TOOL_CRAWL = "firecrawl_crawl"
    TOOL_MAP = "firecrawl_map"

    def __init__(self):
        self._client = McpClient("firecrawl")

    @property
    def metadata(self) -> EngineMetadata:
        return EngineMetadata(
            name="firecrawl",
            layer=1,
            description="Firecrawl 搜索 + 抓取 + 浏览器自动化（1,000 credits/月免费，无需绑卡）",
            requires_config=True,
            config_keys=["FIRECRAWL_API_KEY"],
            is_async_supported=True,
            is_china_friendly=True,
            priority=140,  # v6.158.32：限额免费引擎只做补充，排在不限次数的源之后
            capabilities=["search", "extract", "crawl", "map", "domain_filter"],
        )

    def is_available(self) -> bool:
        return self._client.is_available()

    def search(self, query: str, max_results: int = 10, **kwargs) -> Optional[List[SearchResult]]:
        """
        Firecrawl 搜索

        Args:
            query: 搜索关键词
            max_results: 最大结果数
            **kwargs:
                include_domains / exclude_domains: 域名黑白名单（→ includeDomains/excludeDomains）
                tbs: 时间过滤（如 'qdr:d' / 'qdr:w' / 'qdr:m'）
                sources: 搜索源列表（如 ['web']）
                categories: 类别（如 ['research'] / ['developer']）
                highlights: 每条结果只要相关段落（省 token）
                scrape_options: 同调用抓全文（scrapeOptions，按 scrape 计费）
                search_options: 旧参数兼容（searchOptions）
        """
        arguments: Dict[str, Any] = {"query": query, "limit": max_results}
        if kwargs.get("include_domains"):
            arguments["includeDomains"] = list(kwargs["include_domains"])
        if kwargs.get("exclude_domains"):
            arguments["excludeDomains"] = list(kwargs["exclude_domains"])
        for key in ("tbs", "sources", "categories", "highlights", "filter", "location"):
            if kwargs.get(key) not in (None, "", [], {}):
                arguments[key] = kwargs[key]
        if kwargs.get("scrape_options"):
            arguments["scrapeOptions"] = kwargs["scrape_options"]
        if "search_options" in kwargs:
            arguments["searchOptions"] = kwargs["search_options"]

        units = quota_guard.estimate_units(
            "firecrawl", "search", max_results=max_results,
            scrape_options=kwargs.get("scrape_options"))
        if not quota_guard.reserve_or_warn("firecrawl", units, "search",
                                           note=str(query)[:80]):
            return None
        result = _call_mcp_tool_compat(self._client, self.TOOL_SEARCH, arguments,
                                       timeout=kwargs.get('mcp_timeout'))
        if result is None:      # 会话没跑通＝这个源今天没有，不能报成"0 结果"
            return None
        items = _parse_mcp_result(result)
        return [_build_search_result(item, "firecrawl", "firecrawl") for item in items if item.get('url') or item.get('title')]

    def extract(self, url: str, **kwargs) -> Optional[str]:
        """Firecrawl 单页抓取（scrape）"""
        arguments: Dict[str, Any] = {
            "url": url,
            "formats": kwargs.get("formats", ["markdown"]),
        }
        for src_key, dst_key in (("only_main_content", "onlyMainContent"),
                                 ("wait_for", "waitFor"),
                                 ("actions", "actions"),
                                 ("max_age", "maxAge"),
                                 ("include_tags", "includeTags"),
                                 ("exclude_tags", "excludeTags")):
            if kwargs.get(src_key) is not None:
                arguments[dst_key] = kwargs[src_key]
        units = quota_guard.estimate_units(
            "firecrawl", "extract", formats=arguments.get("formats"))
        if not quota_guard.reserve_or_warn("firecrawl", units, "extract",
                                           note=str(url)[:80]):
            return None
        result = _call_mcp_tool_compat(self._client, self.TOOL_SCRAPE, arguments)
        items = _parse_mcp_result(result)
        if not items:
            return None
        for item in items:
            content = item.get('markdown', '') or item.get('content', '') or item.get('html', '')
            if content:
                return content
        return None

    def map(self, url: str, search: str = '', limit: int = 100, **kwargs) -> Optional[List[str]]:
        """Firecrawl 站点地图：返回去重 URL 列表（search 参数按相关性排序）。"""
        arguments: Dict[str, Any] = {"url": url, "limit": limit}
        if search:
            arguments["search"] = search
        for src_key, dst_key in (("include_subdomains", "includeSubdomains"),
                                 ("ignore_query_parameters", "ignoreQueryParameters"),
                                 ("sitemap", "sitemap")):
            if kwargs.get(src_key) is not None:
                arguments[dst_key] = kwargs[src_key]
        if not quota_guard.reserve_or_warn(
                "firecrawl", quota_guard.estimate_units("firecrawl", "map"),
                "map", note=str(url)[:80]):
            return None
        result = _call_mcp_tool_compat(self._client, self.TOOL_MAP, arguments)
        if result is None:
            return None
        raw = []
        for it in _parse_mcp_result(result):
            links = it.get("links")
            if isinstance(links, list):
                for x in links:                     # 实测 links 是 [{url,title,description}]
                    if isinstance(x, str):
                        raw.append(x)
                    elif isinstance(x, dict) and x.get("url"):
                        raw.append(str(x["url"]))
            if it.get("url"):
                raw.append(str(it["url"]))
        seen: set = set()
        return [u for u in raw if not (u in seen or seen.add(u))]

    def crawl(self, url: str, max_pages: int = 10, **kwargs) -> Optional[List[SearchResult]]:
        """Firecrawl 网站爬取"""
        arguments: Dict[str, Any] = {"url": url, "limit": max_pages}
        if kwargs.get("include_paths"):
            arguments["includePaths"] = list(kwargs["include_paths"])
        if kwargs.get("exclude_paths"):
            arguments["excludePaths"] = list(kwargs["exclude_paths"])
        if kwargs.get("max_depth") is not None:
            arguments["maxDiscoveryDepth"] = kwargs["max_depth"]
        if kwargs.get("sitemap") is not None:
            arguments["sitemap"] = kwargs["sitemap"]
        if kwargs.get("crawler_options"):
            arguments["crawlerOptions"] = kwargs["crawler_options"]
        units = quota_guard.estimate_units("firecrawl", "crawl", max_pages=max_pages)
        if not quota_guard.reserve_or_warn("firecrawl", units, "crawl",
                                           note=str(url)[:80]):
            return None
        result = _call_mcp_tool_compat(self._client, self.TOOL_CRAWL, arguments)
        items = _parse_mcp_result(result)
        return [_build_search_result(item, "firecrawl", "firecrawl-crawl") for item in items if item.get('url')]


# ============================================================
# 3. open-websearch MCP 引擎
# ============================================================

class OpenWebsearchMcpEngine(SearchEngine):
    """
    open-websearch MCP 引擎（v6.158.33 对齐真实 2.x schema）

    能力：search（Bing/百度/CSDN/DuckDuckGo/Exa/Brave/掘金多引擎）
    需要：无（完全免费）
    国内可用：[OK]
    实测 schema（open-websearch@2.2.0 tools/list）：
        search(query, limit=1..50, engines=[...] 默认 ["bing"])
    旧实现传的 `num` / `engine` 被服务端静默忽略（limit 永远默认 10、引擎选择失效）。
    """

    TOOL_SEARCH = "search"

    def __init__(self):
        self._client = McpClient("open-websearch")

    @property
    def metadata(self) -> EngineMetadata:
        return EngineMetadata(
            name="open-websearch",
            layer=1,
            description="open-websearch 多引擎搜索（完全免费，默认 Bing；支持 bing/baidu/csdn/duckduckgo/exa/brave/掘金）",
            requires_config=False,
            config_keys=[],
            is_async_supported=True,
            is_china_friendly=True,
            priority=30,
            capabilities=["search"],
        )

    def is_available(self) -> bool:
        return self._client.is_available()

    @staticmethod
    def _normalize_engines(kwargs: Dict[str, Any]) -> List[str]:
        raw = kwargs.get("engines")
        if raw is None:
            raw = kwargs.get("engine")
        if isinstance(raw, str):
            return [s.strip() for s in raw.split(",") if s.strip()]
        if isinstance(raw, (list, tuple, set)):
            return [str(s).strip() for s in raw if str(s).strip()]
        return []

    def search(self, query: str, max_results: int = 10, **kwargs) -> Optional[List[SearchResult]]:
        """
        open-websearch 搜索

        Args:
            query: 搜索关键词
            max_results: 最大结果数（映射为真实 schema 的 limit，1..50）
            **kwargs:
                engines: 引擎列表（如 ['bing'] / ['bing','baidu']）
                engine: 旧调用名，接受单个引擎名或逗号分隔（映射到 engines）
        """
        arguments: Dict[str, Any] = {
            "query": query,
            "limit": max(1, min(int(max_results or 10), 50)),
        }
        engines = self._normalize_engines(kwargs)
        if engines:
            arguments["engines"] = engines

        result = self._client.call_tool(self.TOOL_SEARCH, arguments,
                                  timeout=kwargs.get('mcp_timeout'))
        if result is None:      # 会话没跑通＝这个源今天没有，不能报成"0 结果"
            return None
        items = _parse_mcp_result(result)
        engine_name = ",".join(engines) if engines else "default"
        return [_build_search_result(item, "open-websearch", f"open-websearch-{engine_name}")
                for item in items if item.get('url') or item.get('title')]


# ============================================================
# 3b. HasData Bing MCP 引擎（v6.158.33）
# ============================================================

def parse_hasdata_bing_result(result: Optional[Dict]) -> Optional[List[SearchResult]]:
    """HasData Bing MCP 返回 → SearchResult 列表（纯函数）。

    响应可能是 content[].text 里的 JSON：{"organicResults": [{position,title,link,
    displayedLink,source,snippet}], "ads": [...], "copilotSearch": {...}}；
    也兼容直接传入上述 dict，或外层再包一层 data。
    Returns: 解析成功（含 [] 空命中）/ None（错误/畸形/无 organicResults 契约漂移）
    """
    if not isinstance(result, dict) or "error" in result:
        return None
    payload: Any = result
    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        payload = structured
    content = result.get("content")
    if isinstance(content, list):
        texts = [x.get("text", "") for x in content if isinstance(x, dict) and x.get("text")]
        if not texts:
            if payload is result:
                return None
        else:
            parsed = None
            for text in texts:
                parsed = _loads_loose(text)
                if parsed is not None:
                    break
            if parsed is None:
                if payload is result:
                    return None
            elif not (isinstance(payload, dict) and isinstance(payload.get("organicResults"), list)):
                payload = parsed
    if not isinstance(payload, dict):
        return None
    containers = [payload]
    if isinstance(payload.get("data"), dict):
        containers.append(payload["data"])
    organic = None
    for box in containers:
        if isinstance(box.get("organicResults"), list):
            organic = box["organicResults"]
            break
    if organic is None:
        return None
    out: List[SearchResult] = []
    for item in organic:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        url = str(item.get("link") or item.get("url") or "").strip()
        snippet = str(item.get("snippet") or item.get("description") or item.get("content") or "").strip()
        if not title and not url:
            continue
        try:
            pos = int(item.get("position") or 0)
        except (TypeError, ValueError):
            pos = 0
        score = round(max(0.1, 1.0 - 0.05 * max(pos - 1, 0)), 2) if pos else 0.0
        out.append(SearchResult(
            title=title or url,
            url=url,
            content=snippet,
            source="bing-hasdata",
            score=score,
            published_date="",
            author=str(item.get("source") or ""),
            engine="bing-hasdata",
            raw=item,
        ))
    return out


class BingHasdataMcpEngine(SearchEngine):
    """
    Bing MCP（HasData 托管：https://github.com/HasData/bing-mcp）

    能力：search（结构化 Bing SERP：organicResults + ads + Copilot + 地域/语言/设备/分页参数）
    需要：HASDATA_API_KEY（https://app.hasdata.com 注册免费，无需绑卡）
    免费额度：1,000 credits/月 = 100 次 Bing 调用（每成功调用 10 credits，经 quota_guard 预扣）
    无官方 Bing Search API：微软已于 2025-08-11 退役旧 Bing Search API；这是第三方读取公开
    Bing 结果页的 MCP（支持 stdio launcher `npx -y @hasdata/bing-mcp`）。
    """

    TOOL_SEARCH = "hasdata_bing_serp_getSearchResults"

    def __init__(self):
        self._client = McpClient("bing-hasdata")

    @property
    def metadata(self) -> EngineMetadata:
        return EngineMetadata(
            name="bing-hasdata",
            layer=1,
            description="Bing MCP（HasData 结构化 SERP + Copilot/地域；免费 1000 credits/月≈100 次，需 HASDATA_API_KEY）",
            requires_config=True,
            config_keys=["HASDATA_API_KEY"],
            is_async_supported=True,
            is_china_friendly=True,
            priority=150,  # 月度限额源：排在不限次数源之后做补充（同 v6.158.32 策略）
            capabilities=["search"],
        )

    def is_available(self) -> bool:
        return bool(os.environ.get("HASDATA_API_KEY", "").strip()) and self._client.is_available()

    @staticmethod
    def _build_arguments(query: str, kwargs: Dict[str, Any]) -> Dict[str, Any]:
        args: Dict[str, Any] = {"q": query}
        aliases = (
            ("location", "location"), ("lat", "lat"), ("lon", "lon"),
            ("mkt", "mkt"), ("market", "mkt"),
            ("cc", "cc"), ("country", "cc"),
            ("setLang", "setLang"), ("set_lang", "setLang"), ("lang", "setLang"),
            ("safeSearch", "safeSearch"), ("safe_search", "safeSearch"),
            ("filters", "filters"),
            ("deviceType", "deviceType"), ("device_type", "deviceType"),
            ("first", "first"),
        )
        for src, dst in aliases:
            val = kwargs.get(src)
            if val not in (None, ""):
                args[dst] = val
        # research.py 的通用 time_range 透传：day/week/month → Bing 的 ex1 过滤器
        tr = str(kwargs.get("time_range") or "").strip().lower()
        if tr and "filters" not in args:
            mapping = {"day": 'ex1:"ez1"', "week": 'ex1:"ez2"', "month": 'ex1:"ez3"',
                       "d": 'ex1:"ez1"', "w": 'ex1:"ez2"', "m": 'ex1:"ez3"'}
            if tr in mapping:
                args["filters"] = mapping[tr]
        return args

    def search(self, query: str, max_results: int = 10, **kwargs) -> Optional[List[SearchResult]]:
        """调用 HasData Bing MCP。

        Args:
            query: 搜索词
            max_results: 客户端截断上限（HasData 一页返回条数浮动，不按 10 固定）
            **kwargs: location/lat/lon/mkt/cc/setLang/safeSearch/filters/deviceType/first，
                      兼容 market/country/lang/safe_search/device_type/time_range
        Returns:
            SearchResult 列表；None＝缺 key/会话失败/额度不足/畸形；[]＝成功但 0 有机结果
        """
        if not os.environ.get("HASDATA_API_KEY", "").strip():
            return None
        arguments = self._build_arguments(query, kwargs)
        units = quota_guard.estimate_units("bing-hasdata", "search")
        if not quota_guard.reserve_or_warn("bing-hasdata", units, "search",
                                            note=str(query)[:80]):
            return None
        result = _call_mcp_tool_compat(self._client, self.TOOL_SEARCH, arguments,
                                       timeout=kwargs.get("mcp_timeout"))
        if result is None:
            return None
        parsed = parse_hasdata_bing_result(result)
        if parsed is None:
            return None
        return parsed[:max(1, int(max_results or 10))]


# ============================================================
# 4. arXiv MCP 引擎
# ============================================================

class ArxivMcpEngine(SearchEngine):
    """
    arXiv MCP 引擎

    能力：search / download / list / read（学术论文）
    需要：无（完全免费，需 uvx）
    国内可用：[OK]
    """

    TOOL_SEARCH = "search_papers"
    TOOL_DOWNLOAD = "download_paper"
    TOOL_LIST = "list_papers"
    TOOL_READ = "read_paper"

    def __init__(self):
        self._client = McpClient("arxiv")

    @property
    def metadata(self) -> EngineMetadata:
        return EngineMetadata(
            name="arxiv",
            layer=1,
            description="arXiv 学术论文搜索（完全免费，含下载与全文阅读）",
            requires_config=False,
            config_keys=[],
            is_async_supported=True,
            is_china_friendly=True,
            priority=40,
            capabilities=["search", "academic"],
        )

    def is_available(self) -> bool:
        return self._client.is_available()

    def search(self, query: str, max_results: int = 10, **kwargs) -> Optional[List[SearchResult]]:
        """
        arXiv 论文搜索

        Args:
            query: 搜索关键词
            max_results: 最大结果数
            **kwargs:
                sort_by: 排序字段（relevance/date）
                sort_order: 排序方向（ascending/descending）
        """
        arguments = {
            "query": query,
            "max_results": max_results,
        }
        if "sort_by" in kwargs:
            arguments["sort_by"] = kwargs["sort_by"]
        if "sort_order" in kwargs:
            arguments["sort_order"] = kwargs["sort_order"]

        result = self._client.call_tool(self.TOOL_SEARCH, arguments,
                                  timeout=kwargs.get('mcp_timeout'))
        if result is None:      # 会话没跑通＝这个源今天没有，不能报成"0 结果"
            return None
        items = _parse_mcp_result(result)
        results = []
        for item in items:
            if not (item.get('url') or item.get('title')):
                continue
            # arXiv 特定字段映射
            paper_id = item.get('paper_id', '') or item.get('id', '')
            if paper_id and not item.get('url'):
                item['url'] = f"https://arxiv.org/abs/{paper_id}"
            results.append(_build_search_result(item, "arxiv", "arxiv"))
        return results


# ============================================================
# 5. paper-search MCP 引擎
# ============================================================

class PaperSearchMcpEngine(SearchEngine):
    """
    paper-search MCP 引擎

    能力：search（只走 7 个公开学术平台：arXiv/PubMed/bioRxiv/medRxiv/
          Semantic Scholar/Crossref/IACR；默认并查 arXiv + Semantic Scholar + Crossref）
    合规：Sci-Hub（含镜像检查）与 Google Scholar 抓取不接入（不调用、不候补）
    需要：无（完全免费，需 Node.js）
    国内可用：[OK]
    """

    # 公开且无订阅/授权门槛的平台（显式 source 可查）
    SUPPORTED_SOURCES = [
        "arxiv", "pubmed", "biorxiv", "medrxiv",
        "semantic_scholar", "crossref", "iacr",
    ]
    # 默认并查三源：只查 Crossref 会把"多源聚合"退化成单库
    DEFAULT_SOURCES = ["arxiv", "semantic_scholar", "crossref"]
    # 合规红线：Sci-Hub 镜像与 Google Scholar 抓取不接（见 2026-12-30 调研报告）
    BLOCKED_SOURCES = frozenset({"scihub", "google_scholar"})
    _SOURCE_ALIASES = {
        "semantic": "semantic_scholar",
        "semantic-scholar": "semantic_scholar",
        "googlescholar": "google_scholar",
        "google-scholar": "google_scholar",
        "scholar": "google_scholar",
        "sci-hub": "scihub",
        "sci_hub": "scihub",
    }

    def __init__(self):
        self._client = McpClient("paper-search")

    @property
    def metadata(self) -> EngineMetadata:
        return EngineMetadata(
            name="paper-search",
            layer=1,
            description="paper-search 学术聚合（7 个公开源；默认 arXiv/Semantic Scholar/Crossref；禁用 Sci-Hub/Google Scholar）",
            requires_config=False,
            config_keys=[],
            is_async_supported=True,
            is_china_friendly=True,
            priority=50,
            capabilities=["search", "academic"],
        )

    def is_available(self) -> bool:
        return self._client.is_available()

    @classmethod
    def _norm_source(cls, raw: str) -> str:
        s = str(raw or "").strip().lower()
        if not s:
            return ""
        s = cls._SOURCE_ALIASES.get(s, s)
        return s.replace("-", "_").replace(" ", "_")

    def _selected_sources(self, raw_source: Any) -> Optional[List[str]]:
        """解析 source（支持逗号分隔）；红线源/未知源跳过并写 stderr，全被拒返 None。"""
        if isinstance(raw_source, (list, tuple)):
            parts = [str(x) for x in raw_source]
        else:
            parts = str(raw_source or "").split(",")
        requested = [self._norm_source(p) for p in parts if str(p).strip()]
        if not requested:
            return list(self.DEFAULT_SOURCES)
        out: List[str] = []
        for s in requested:
            if s in self.BLOCKED_SOURCES:
                print(f"[WARN] paper-search 已禁用 {s}（合规红线：不接 Sci-Hub / Google Scholar 抓取）",
                      file=sys.stderr)
                continue
            if s not in self.SUPPORTED_SOURCES:
                print(f"[WARN] paper-search 不支持 source={s!r}（可选：{', '.join(self.SUPPORTED_SOURCES)}）",
                      file=sys.stderr)
                continue
            if s not in out:
                out.append(s)
        return out or None

    @staticmethod
    def _build_arguments(platform: str, query: str, max_results: int,
                         kwargs: Dict[str, Any]) -> Dict[str, Any]:
        """对齐 paper-search-mcp-nodejs 真实 schema：query + maxResults。

        旧实现传 limit/source/year_from/year_to，服务端没有这些参数——被静默丢弃后
        永远只回默认 10 条 Crossref。这里按实际 schema 组装，年份合成 year 串。
        """
        args: Dict[str, Any] = {
            "query": query,
            "maxResults": max(1, min(int(max_results or 10), 100)),
        }
        year = kwargs.get("year")
        if year:
            args["year"] = str(year)
        else:
            yf, yt = kwargs.get("year_from"), kwargs.get("year_to")
            if yf and yt:
                args["year"] = f"{yf}-{yt}"
            elif yf:
                args["year"] = f"{yf}-"
        if platform == "arxiv":
            for key in ("category", "sortBy"):
                if kwargs.get(key):
                    args[key] = kwargs[key]
        if platform == "semantic_scholar":
            for key in ("fieldsOfStudy", "sortBy"):
                if kwargs.get(key):
                    args[key] = kwargs[key]
        return args

    def _call_platforms(self, calls: List[tuple], timeout: Optional[float]) -> Dict[str, Optional[List[Dict]]]:
        """一次会话内顺序调用多平台工具（npx 冷启动只付一次；单平台失败不拖垮其它源）。"""
        results: Dict[str, Optional[List[Dict]]] = {p: None for p, _, _ in calls}
        name = getattr(self._client, "server_name", "paper-search")
        open_session = getattr(self._client, "open_session", None)
        if not callable(open_session):
            # 只暴露 call_tool 的客户端/测试替身：逐平台调，语义相同
            for platform, tool, args in calls:
                result = self._client.call_tool(tool, args, timeout=timeout)
                results[platform] = None if result is None else _parse_mcp_result(result)
            return results
        session = open_session(timeout)
        if session is None:
            return results
        try:
            for platform, tool, args in calls:
                response = session.request("tools/call", {"name": tool, "arguments": args})
                if not response:
                    self._client.last_error = (
                        f"{name}: {getattr(session, 'error', '') or 'tools/call 无响应'}")
                    results[platform] = None
                    continue
                if "error" in response:
                    self._client.last_error = f"{name}: {response.get('error')}"
                    results[platform] = None
                    continue
                result = response.get("result") or {}
                if result.get("isError"):
                    text = " ".join(
                        str(x.get("text") or "") for x in (result.get("content") or [])
                        if isinstance(x, dict))
                    self._client.last_error = f"{name}: {text[:300] or 'tool error'}"
                    results[platform] = None
                    continue
                results[platform] = _parse_mcp_result(result)
                self._client.last_error = ""
        finally:
            session.close()
        return results

    @staticmethod
    def _paper_to_result(item: Dict[str, Any], platform: str) -> Optional[SearchResult]:
        """paper-search 条目（authors/abstract/published_date）→ SearchResult。"""
        title = str(item.get("title") or item.get("name") or "").strip()
        url = str(item.get("url") or item.get("link") or "").strip()
        doi = str(item.get("doi") or "").strip()
        if not url and doi:
            url = f"https://doi.org/{doi}"
        if not title and not url:
            return None
        authors = item.get("authors") if item.get("authors") is not None else item.get("author", "")
        if isinstance(authors, list):
            authors = "; ".join(str(a) for a in authors if a)
        content = (item.get("abstract") or item.get("summary") or item.get("content")
                   or item.get("snippet") or item.get("description") or "")
        return SearchResult(
            title=title,
            url=url,
            content=str(content or ""),
            source="paper-search",
            score=0.0,
            published_date=str(item.get("published_date") or item.get("published")
                               or item.get("date") or ""),
            author=str(authors or ""),
            engine=f"paper-search-{platform}",
            raw=item,
        )

    @staticmethod
    def _dedup_key(res: SearchResult) -> str:
        raw = res.raw if isinstance(res.raw, dict) else {}
        doi = str(raw.get("doi") or "").strip().lower()
        if doi:
            doi = doi.removeprefix("https://doi.org/").removeprefix("http://doi.org/")
            doi = doi.removeprefix("doi:").strip()
            if doi:
                return "doi:" + doi
        url = re.sub(r"^https?://", "", (res.url or "").strip().lower()).rstrip("/")
        if url:
            return "url:" + url
        return "title:" + re.sub(r"\s+", " ", (res.title or "").strip().lower())

    def search(self, query: str, max_results: int = 10, **kwargs) -> Optional[List[SearchResult]]:
        """
        paper-search 学术搜索

        Args:
            query: 搜索关键词
            max_results: 最大结果数（写到服务端 maxResults，合并后再截断）
            **kwargs:
                source: 指定源（逗号分隔；arxiv/pubmed/biorxiv/medrxiv/
                        semantic_scholar/crossref/iacr；不传＝默认并查三源）
                year / year_from / year_to: 年份过滤
                category / sortBy / fieldsOfStudy: 传给对应平台的过滤项
        """
        sources = self._selected_sources(kwargs.get("source"))
        if sources is None:
            return None
        limit = max(1, int(max_results or 10))
        calls = [(p, f"search_{p}", self._build_arguments(p, query, limit, kwargs))
                 for p in sources]
        by_platform = self._call_platforms(calls, kwargs.get("mcp_timeout"))

        per: List[List[SearchResult]] = []
        any_ok = False
        for p in sources:
            items = by_platform.get(p)
            if items is None:
                continue
            any_ok = True
            built = [self._paper_to_result(it, p) for it in items if isinstance(it, dict)]
            per.append([b for b in built if b is not None][:limit])
        if not any_ok:
            return None      # 所有平台都没跑通＝通道故障，不能报成"0 结果"

        # 平台间轮转合并（各源先出第 1 条再出第 2 条），按 DOI/URL/标题去重
        merged: List[SearchResult] = []
        seen = set()
        idx = 0
        while len(merged) < limit and any(idx < len(lst) for lst in per):
            for lst in per:
                if idx >= len(lst) or len(merged) >= limit:
                    continue
                res = lst[idx]
                key = self._dedup_key(res)
                if key in seen:
                    continue
                seen.add(key)
                merged.append(res)
            idx += 1
        return merged
