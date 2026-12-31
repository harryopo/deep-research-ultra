"""元宝搜索（腾讯云 WSA 元宝搜索 API）直连引擎。

官方 Skill/MCP 客户端：https://github.com/Tencent/TencentYuanbaoSearch（Apache-2.0）
后端服务：POST https://api.wsa.cloud.tencent.com/SearchPro（商业 API）
鉴权：请求头 ``Authorization: Bearer <TENCENTCLOUD_WSA_APIKEY>``
免费额度以腾讯云活动页为准（https://console.cloud.tencent.com/wsapi/activity）。

请求/响应契约按官方脚本 tencent-yuanbao-search/scripts/websearch.py 对齐：
- Pages 是 **字符串数组**，每个元素需二次 json.loads；
- 常规结果取 title/url/passage/content/date/site/score/pics/deeplinks；
- vr=True 的垂直信源（天气/股价等）取 display 里的标题/url（无 display 时退回顶层字段）；
- 业务错误放在 Response.Error，不能当「0 结果」。
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

from .base import SearchEngine, SearchResult, EngineMetadata
from .fallback import _http_post
import quota_guard  # v6.158.32：月度免费额度闸门（调用前预扣）

YUANBAO_URL = "https://api.wsa.cloud.tencent.com/SearchPro"
_ALLOWED_CNTS = (10, 20, 30, 40, 50)


def _pick_cnt(max_results: int) -> int:
    """服务端 Cnt 只收 10/20/30/40/50，向上取到最近一档（超 50 封顶）。"""
    n = max(1, int(max_results or 10))
    for c in _ALLOWED_CNTS:
        if n <= c:
            return c
    return 50


def _as_float(v: Any) -> float:
    try:
        return float(v or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _parse_one(page: Any, query: str) -> Optional[SearchResult]:
    if isinstance(page, str):
        try:
            item = json.loads(page)
        except (ValueError, TypeError):
            return None
        raw_text = page
    elif isinstance(page, dict):
        item = dict(page)
        raw_text = json.dumps(item, ensure_ascii=False)
    else:
        return None
    if not isinstance(item, dict):
        return None

    # 垂直信源（天气/股价等）：vr=True，标题/url 常放在 display 里
    if item.get("vr"):
        display = item.get("display") if isinstance(item.get("display"), dict) else {}
        url = str(display.get("url") or item.get("url") or "")
        title = str(display.get("title") or item.get("title") or "")
        date = str(display.get("date") or item.get("date") or "")
        snippet = str(
            display.get("passage") or display.get("content") or display.get("snippet")
            or item.get("passage") or item.get("content") or raw_text
        )
        if not snippet:
            return None
        return SearchResult(
            title=title, url=url, content=snippet, source="yuanbao",
            score=_as_float(item.get("score") or display.get("score")),
            published_date=date, engine="yuanbao", query=query, raw=item,
        )

    title = str(item.get("title") or "")
    url = str(item.get("url") or "")
    passage = str(item.get("passage") or "")
    content = str(item.get("content") or "")
    snippet = passage or content
    if not title or not snippet:
        return None
    return SearchResult(
        title=title,
        url=url,
        content=snippet,
        source="yuanbao",
        score=_as_float(item.get("score")),
        published_date=str(item.get("date") or ""),
        engine="yuanbao",
        query=query,
        raw=item,
    )


def parse_yuanbao_payload(data: Any, query: str = "") -> Optional[List[SearchResult]]:
    """解析 SearchPro 响应。

    Returns:
        SearchResult 列表；None＝响应畸形或 Response.Error（通道故障），
        []＝调用成功但 0 条结果。
    """
    if not isinstance(data, dict):
        return None
    res = data.get("Response")
    if not isinstance(res, dict):
        return None
    if res.get("Error") is not None:
        return None
    pages = res.get("Pages")
    if pages is None:
        return []
    if not isinstance(pages, list):
        return None
    out: List[SearchResult] = []
    for page in pages:
        r = _parse_one(page, query)
        if r is not None:
            out.append(r)
    return out


class YuanbaoSearchEngine(SearchEngine):
    """元宝搜索（腾讯云 WSA 全网搜索，需 TENCENTCLOUD_WSA_APIKEY）。"""

    @property
    def metadata(self) -> EngineMetadata:
        return EngineMetadata(
            name="yuanbao",
            layer=1,
            description="元宝搜索（腾讯云 WSA 全网搜索；需 TENCENTCLOUD_WSA_APIKEY，免费额度以活动页为准）",
            requires_config=True,
            config_keys=["TENCENTCLOUD_WSA_APIKEY"],
            is_async_supported=False,
            is_china_friendly=True,
            priority=120,  # v6.158.32：限额免费引擎只做补充，排在不限次数的源之后
            capabilities=["search", "cn_source"],
        )

    def is_available(self) -> bool:
        """静态判据：有 Key 才算配置就绪（与 missing_required_config 同源）。"""
        return bool(os.environ.get("TENCENTCLOUD_WSA_APIKEY", "").strip())

    def search(self, query: str, max_results: int = 10, **kwargs) -> Optional[List[SearchResult]]:
        """调用 SearchPro。

        Args:
            query: 搜索词（UTF-8 建议 ≤ 1500 字节）
            max_results: 期望条数（服务端 Cnt 取 10/20/30/40/50 档，结果会再截到 max_results）
            **kwargs:
                site: 指定域名（如 zhihu.com）或排除写法 exclude:a.com|b.com
                mode: 0 公开网页 / 1 垂直权威 / 2 混合（1/2 仅旗舰版）
                industry: gov / news / acad / finance（仅旗舰版）
                freshness: d7 / m3 / y1 / 2026-01-01,2026-01-31
                switch: open_summary（模型友好摘要）
                need_content: True 时请求 content 全文
                deeplinks: True 时请求附件子链（仅旗舰版）
                timeout: HTTP 超时秒数
        """
        key = os.environ.get("TENCENTCLOUD_WSA_APIKEY", "").strip()
        if not key:
            return None
        body: Dict[str, Any] = {
            "Query": query,
            "Cnt": _pick_cnt(max_results),
        }
        if kwargs.get("site"):
            body["Site"] = str(kwargs["site"])
        if kwargs.get("mode") is not None:
            body["Mode"] = int(kwargs["mode"])
        if kwargs.get("industry"):
            body["Industry"] = str(kwargs["industry"])
        if kwargs.get("freshness"):
            body["Freshness"] = str(kwargs["freshness"])
        if kwargs.get("switch"):
            body["Switch"] = str(kwargs["switch"])
        if kwargs.get("need_content"):
            body["NeedContent"] = True
        if kwargs.get("deeplinks"):
            body["Deeplinks"] = True

        # 月度额度闸门：发请求前原子预扣，超额直接返回 None（不打网络）
        if not quota_guard.reserve_or_warn("yuanbao", 1, "search", note=str(query)[:80]):
            return None

        raw = _http_post(
            YUANBAO_URL,
            json_body=body,
            headers={"Authorization": f"Bearer {key}"},
            timeout=int(kwargs.get("timeout") or 30),
        )
        if not raw:
            return None
        try:
            data = json.loads(raw.decode("utf-8", "replace"))
        except (ValueError, UnicodeDecodeError):
            return None
        results = parse_yuanbao_payload(data, query)
        if results is None:
            return None
        return results[:max(1, int(max_results or 10))]
