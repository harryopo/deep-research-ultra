"""
Deep Research Ultra — Layer 1: 专利检索引擎（EPO Open Patent Services v3.2）

EpoOpsEngine: 欧洲专利局 OPS 官方免费 REST API（全球专利著录项：EP/US/CN/WO/JP…）

- 免费注册 https://developers.epo.org → 建 App → Consumer Key + Consumer Secret
- 环境变量：EPO_OPS_KEY / EPO_OPS_SECRET（缺任一 → --probe 报缺配置）
- 认证：OAuth2 client_credentials（Basic key:secret）
        POST https://ops.epo.org/3.2/auth/accesstoken  (grant_type=client_credentials)
- 检索：GET  https://ops.epo.org/3.2/rest-services/published-data/search/biblio
        ?q=<CQL>&Range=1-N    Accept: application/json（BadgerFish 约定）
- CQL 示例：ti="solid state battery" / pa=Siemens / ipc=H01M10 / pd>=2020
- 配额：OPS 非付费档公平使用 4GB/周（免费，官方页面口径）
- 实测（2026-12-29）：ops.epo.org 本机可达（无 key 回 403）；本机没有 EPO key，
  响应解析用离线样例 + 假传输层钉住，真响应待用户拿到 key 后 --probe 实测。

响应形状（BadgerFish JSON，已按官方文档 + 开源客户端核对）：
  ops:world-patent-data
    └ ops:biblio-search (@total-result-count)
        └ ops:search-result
            └ exchange-documents
                └ exchange-document (@country/@doc-number/@kind/@family-id)
                    ├ bibliographic-data
                    │   ├ publication-reference → document-id[] (docdb/epodoc)
                    │   ├ invention-title
                    │   └ parties → applicants → applicant → applicant-name → name
                    └ abstract
"""
from __future__ import annotations

import base64
import json
import os
import re
import time
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

from .base import SearchEngine, SearchResult, EngineMetadata
from .fallback import _http_get, _http_post

OPS_AUTH_URL = "https://ops.epo.org/3.2/auth/accesstoken"
OPS_SEARCH_URL = "https://ops.epo.org/3.2/rest-services/published-data/search/biblio"

# (key, secret) -> (access_token, expires_at_epoch)
_TOKEN_CACHE: Dict[Tuple[str, str], Tuple[str, float]] = {}

# 认得出的 CQL 字段前缀（任意位置出现「字段 比较符」即视为 CQL：
# 行首、带括号/布尔前置的 `(ti=battery) and pa=Siemens`、`not ti=battery` 都算）
_CQL_FIELDS = (r"(?:ti|ab|ta|cl|pa|in|pn|an|ap|pr|pd|ad|ipc|cpc|"
               r"ct|ctr|ag|ec|ic|st)")
_CQL_EXPR = re.compile(r"\b" + _CQL_FIELDS + r"\b\s*(?:=|>=|<=|>|<)", re.IGNORECASE)


def _as_list(v: Any) -> List[Any]:
    """BadgerFish 单值/数组都可能出现 → 一律当列表用。"""
    if v is None:
        return []
    if isinstance(v, list):
        return v
    return [v]


def _node_text(node: Any) -> str:
    """BadgerFish 文本提取：{"$": "…"} / [节点…] / 裸 str；多语种优先 en。"""
    if node is None:
        return ""
    if isinstance(node, str):
        return node.strip()
    if isinstance(node, dict):
        if "$" in node:
            return str(node.get("$") or "").strip()
        if "en" in node:
            return _node_text(node.get("en"))
        for k, v in node.items():
            if str(k).startswith("@"):
                continue          # 属性（@lang/@document-id-type…）不是正文
            t = _node_text(v)
            if t:
                return t
        return ""
    if isinstance(node, list):
        for v in node:
            t = _node_text(v)
            if t:
                return t
    return ""


def normalize_cql(query: str) -> str:
    """自然语言/关键词 → OPS CQL：已是 CQL 的原样用，否则包成 ti="…"。

    判定看**整条查询**里有没有「字段 比较符」：行首 `ti=…`、带括号前置的
    `(ti=battery) and pa=Siemens`、`not ti=battery` 都原样透传；纯关键词
    （含带 and 的普通英文短语）仍包成标题短语查询。
    """
    q = str(query or "").strip()
    if not q:
        return ""
    if _CQL_EXPR.search(q):
        return q
    return 'ti="%s"' % q.replace('"', " ")


def _parse_doc(doc: Dict[str, Any], query: str) -> Optional[SearchResult]:
    """一条 exchange-document → SearchResult（缺公开号的不要）。"""
    biblio = doc.get("bibliographic-data") or {}
    country = str(doc.get("@country") or "")
    docnum = str(doc.get("@doc-number") or "")
    kind = str(doc.get("@kind") or "")
    num = f"{country}{docnum}{kind}"
    if not docnum:
        return None

    title = (_node_text(biblio.get("invention-title"))
             or _node_text(doc.get("invention-title")) or num)

    pub_date = ""
    for did in _as_list((biblio.get("publication-reference") or {}).get("document-id")):
        if not isinstance(did, dict):
            continue
        date = _node_text(did.get("date"))
        if did.get("@document-id-type") == "docdb" and date:
            pub_date = date
            break
        if date and not pub_date:
            pub_date = date
    if len(pub_date) == 8 and pub_date.isdigit():
        pub_date = f"{pub_date[:4]}-{pub_date[4:6]}-{pub_date[6:]}"

    applicants: List[str] = []
    parties = biblio.get("parties") or {}
    for a in _as_list((parties.get("applicants") or {}).get("applicant")):
        if isinstance(a, dict):
            name = _node_text((a.get("applicant-name") or {}).get("name"))
            if name and name not in applicants:
                applicants.append(name)

    abstract = _node_text(doc.get("abstract"))

    # 点得开的公开页面：Google Patents 的固定 URL 形态（国内可打开）
    url = f"https://patents.google.com/patent/{num}/en"

    parts: List[str] = [title]
    if applicants:
        parts.append("申请人: " + "; ".join(applicants[:8]))
    if pub_date:
        parts.append("公开日: " + pub_date)
    parts.append("公开号: " + num)
    if doc.get("@family-id"):
        parts.append("同族: " + str(doc.get("@family-id")))
    if abstract:
        parts.append(abstract)
    content = "\n".join(parts)

    score = 0.5 + (0.2 if abstract else 0.0) + (0.2 if applicants else 0.0)
    return SearchResult(
        title=title,
        url=url,
        content=content,
        source="epo-ops",
        score=round(min(score, 0.9), 2),
        published_date=pub_date,
        author="; ".join(applicants[:6]),
        engine="epo-ops",
        query=query,
        raw={
            "publication_number": num,
            "country": country,
            "doc_number": docnum,
            "kind": kind,
            "family_id": str(doc.get("@family-id") or ""),
            "applicants": applicants,
            "published_date": pub_date,
            "title": title,
        },
    )


def parse_ops_search(data: Any, query: str = "") -> List[SearchResult]:
    """OPS biblio 搜索 JSON → SearchResult 列表（纯函数，离线可测）。"""
    if not isinstance(data, dict):
        return []
    root = data.get("ops:world-patent-data")
    if not isinstance(root, dict):
        return []
    biblio_search = root.get("ops:biblio-search") or {}
    if not isinstance(biblio_search, dict):
        return []
    sr = biblio_search.get("ops:search-result") or {}
    docs: List[Dict[str, Any]] = []
    for block in _as_list(sr.get("exchange-documents") if isinstance(sr, dict) else None):
        if isinstance(block, dict):
            for d in _as_list(block.get("exchange-document")):
                if isinstance(d, dict):
                    docs.append(d)
    # 有些返回把 exchange-document 直接放在 search-result 里
    for d in _as_list(sr.get("exchange-document") if isinstance(sr, dict) else None):
        if isinstance(d, dict):
            docs.append(d)
    out: List[SearchResult] = []
    for d in docs:
        parsed = _parse_doc(d, query)
        if parsed:
            out.append(parsed)
    return out


def _get_token(key: str, secret: str, proxy: Optional[str] = None,
               timeout: int = 20) -> str:
    """OAuth2 client_credentials 取 token（带进程内缓存）。"""
    now = time.time()
    ck = (key, secret)
    hit = _TOKEN_CACHE.get(ck)
    if hit and hit[1] > now + 30:
        return hit[0]
    basic = base64.b64encode(f"{key}:{secret}".encode("utf-8")).decode("ascii")
    raw = _http_post(
        OPS_AUTH_URL,
        data=b"grant_type=client_credentials",
        headers={
            "Authorization": f"Basic {basic}",
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
        timeout=timeout,
        proxy=proxy,
    )
    if not raw:
        return ""
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        return ""
    token = str((data or {}).get("access_token") or "").strip()
    if token:
        try:
            expires = int((data or {}).get("expires_in") or 1200)
        except Exception:
            expires = 1200
        _TOKEN_CACHE[ck] = (token, now + expires)
    return token


class EpoOpsEngine(SearchEngine):
    """
    EPO OPS 全球专利检索（官方免费 REST API）

    能力：search, patent
    需要：EPO_OPS_KEY + EPO_OPS_SECRET（https://developers.epo.org 免费注册建 App）
    国内可用：端点可达（2026-12-29 无 key 实测 403，非超时）；需自有 key
    配额：OPS 非付费档公平使用 4GB/周（官方页面口径）
    用法提示：query 可直接写 CQL（如 ti="solid state battery" and pa=Samsung、ipc=H01M10），
              也可写关键词（自动包成 ti="…"）。结果链接指向 Google Patents 公开页。
    """

    MAX_RANGE = 100   # 单次请求最多 100 条（OPS 也支持分页，本引擎先取首页）

    @property
    def metadata(self) -> EngineMetadata:
        return EngineMetadata(
            name="epo-ops",
            layer=1,
            description="EPO OPS 全球专利检索（官方免费 REST API，需 EPO_OPS_KEY/SECRET）",
            requires_config=True,
            config_keys=["EPO_OPS_KEY", "EPO_OPS_SECRET"],
            is_async_supported=False,
            is_china_friendly=True,
            priority=45,
            capabilities=["search", "patent"],
        )

    def is_available(self) -> bool:
        """静态判据：两个 env 都在就算配置就绪（不发网络，与缺失提示同一判据）。"""
        return bool(os.environ.get("EPO_OPS_KEY", "").strip()
                    and os.environ.get("EPO_OPS_SECRET", "").strip())

    def search(self, query: str, max_results: int = 10, **kwargs) -> Optional[List[SearchResult]]:
        """EPO OPS 专利检索。

        Args:
            query: 关键词或 CQL（见类文档）
            max_results: 1..100（Range=1-N）
            **kwargs: proxy=代理；cql=直接给 CQL；timeout=秒
        Returns:
            SearchResult 列表；None＝没取到数据（缺 key/认证失败/被拦/非 JSON），
            []＝调通了但 0 命中
        """
        key = os.environ.get("EPO_OPS_KEY", "").strip()
        secret = os.environ.get("EPO_OPS_SECRET", "").strip()
        if not key or not secret:
            return None
        proxy = kwargs.get("proxy")
        token = _get_token(key, secret, proxy=proxy)
        if not token:
            return None
        cql = kwargs.get("cql") or normalize_cql(query)
        if not cql:
            return None
        n = max(1, min(int(max_results or 10), self.MAX_RANGE))
        params = urllib.parse.urlencode({"q": cql, "Range": f"1-{n}"})
        raw = _http_get(
            f"{OPS_SEARCH_URL}?{params}",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            timeout=int(kwargs.get("timeout") or 30),
            proxy=proxy,
        )
        if not raw:
            return None
        try:
            data = json.loads(raw.decode("utf-8", "replace"))
        except Exception:
            return None
        if not isinstance(data, dict) or "ops:world-patent-data" not in data:
            # 错误信封（fault / 401 / quota）不是 0 命中——当通道故障
            return None
        return parse_ops_search(data, query)