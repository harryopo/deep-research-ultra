"""
Deep Research Ultra v4.0 — Layer 1: 学术直连引擎层

三个学术文献直连引擎（直接调用官方 API，无需 MCP 中转）：
- OpenAlexEngine: 开放学术元数据（474M+ 作品，含引用分析与概念标签）
- SemanticScholarEngine: AI2 语义学术（200M+ 论文，含 TLDR 与 influential citations）
- PubmedEngine: NCBI PubMed 医学文献（36M+ 医学文献，含 MeSH 词表）
- EuropePmcEngine: Europe PMC（MEDLINE 摘要 + PMC 开放获取全文直链，无需 Key）
- CrossrefEngine: Crossref（2 亿+ DOI 注册元数据，跨出版方的引用数/许可/发表日期，无需 Key）

设计说明：
- 这些引擎直接调用各大学术 API 的官方 HTTP 端点
- 无需 API Key（可选 Key 提高速率/进入 polite pool）
- 国内均可直连访问
- HTTP 请求统一走 fallback.py 的 _http_get（含 curl_cffi TLS 指纹伪装）
- 优先级数字小于 Layer 4 降级引擎，确保学术查询优先走专业源
"""

import html as _html
import json
import os
import re
import urllib.parse
from typing import Dict, List, Optional

from .base import SearchEngine, SearchResult, EngineMetadata, paper_meta
from .fallback import _http_get


def _bare_doi(value) -> str:
    """各源的 DOI 写法不一（OpenAlex 给 https://doi.org/10.x、S2 给裸 10.x）：统一成裸 DOI。

    档 B 反查与跨源判等靠这个形态对齐，留着前缀就是同一条 DOI 两种写法。
    """
    text = str(value or '').strip()
    for prefix in ('https://doi.org/', 'http://doi.org/', 'doi:', 'DOI:'):
        if text.lower().startswith(prefix.lower()):
            return text[len(prefix):].strip()
    return text


# ============================================================
# 工具函数
# ============================================================

def _decode_bytes(raw: bytes) -> str:
    """将 bytes 解码为字符串（优先 utf-8）"""
    if not raw:
        return ''
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError:
        for encoding in ('latin-1', 'gbk', 'gb2312'):
            try:
                return raw.decode(encoding)
            except UnicodeDecodeError:
                continue
        return raw.decode('utf-8', errors='ignore')


def _restore_abstract(inverted_index: Optional[Dict[str, List[int]]]) -> str:
    """
    将 OpenAlex 的 abstract_inverted_index 还原为完整摘要文本

    OpenAlex 的摘要以倒排索引形式存储：
        {"word1": [0, 5], "word2": [1, 3], ...}
    需要按位置还原为原始顺序的文本。

    Args:
        inverted_index: 倒排索引字典

    Returns:
        还原后的摘要文本，无摘要返回空字符串
    """
    if not inverted_index or not isinstance(inverted_index, dict):
        return ''
    # 构建 (position, word) 列表
    pos_word: List[tuple] = []
    for word, positions in inverted_index.items():
        if not isinstance(positions, list):
            continue
        for pos in positions:
            if isinstance(pos, int):
                pos_word.append((pos, word))
    if not pos_word:
        return ''
    # 按位置排序后拼接
    pos_word.sort(key=lambda x: x[0])
    return ' '.join(word for _, word in pos_word)


def _json_loads(raw: bytes) -> Optional[Dict]:
    """安全解析 JSON，失败返回 None"""
    try:
        return json.loads(_decode_bytes(raw))
    except (json.JSONDecodeError, ValueError):
        return None


# ============================================================
# 1. OpenAlex 引擎
# ============================================================

class OpenAlexEngine(SearchEngine):
    """
    OpenAlex 学术元数据搜索引擎

    能力：search, academic
    数据量：474M+ 作品
    API Key：无需（可选邮箱参数用于 polite pool）
    国内可用：[OK]
    功能：元数据搜索 + 引用分析 + 概念标签

    API 文档：https://docs.openalex.org/
    """

    # OpenAlex Works 搜索端点
    SEARCH_URL = "https://api.openalex.org/works"

    @property
    def metadata(self) -> EngineMetadata:
        return EngineMetadata(
            name="openalex",
            layer=1,
            description="OpenAlex 开放学术元数据（474M+ 作品，含引用分析与概念标签）",
            requires_config=False,
            config_keys=[],
            is_async_supported=False,
            is_china_friendly=True,
            priority=45,
            capabilities=["search", "academic"],
        )

    def is_available(self) -> bool:
        """
        检查 OpenAlex API 是否可达

        OpenAlex 无需 API Key，仅检测 API 端点连通性。
        为避免每次都发请求，仅在轻量端点做一次连通性测试。
        """
        try:
            # 用极小的查询测试连通性
            params = urllib.parse.urlencode({'search': 'test', 'per-page': 1})
            url = f"{self.SEARCH_URL}?{params}"
            raw = _http_get(url, timeout=10, max_retries=1)
            return raw is not None
        except Exception:
            return False

    def search(self, query: str, max_results: int = 10, **kwargs) -> Optional[List[SearchResult]]:
        """
        OpenAlex 元数据搜索

        Args:
            query: 搜索关键词
            max_results: 最大结果数（per-page，上限 200）
            **kwargs:
                mailto: 邮箱（进入 polite pool，提升速率）
                proxy: 代理地址
                filter: OpenAlex 过滤器（如 'from_publication_date:2020-01-01'）

        Returns:
            SearchResult 列表，失败返回 None
        """
        # 限制 per-page 上限
        per_page = max(1, min(int(max_results), 200))
        params_dict: Dict[str, str] = {
            'search': query,
            'per-page': str(per_page),
        }
        # 可选邮箱（polite pool）
        mailto = kwargs.get('mailto') or os.environ.get('OPENALEX_MAILTO', '')
        if mailto:
            params_dict['mailto'] = mailto
        # 可选过滤器
        if kwargs.get('filter'):
            params_dict['filter'] = str(kwargs['filter'])

        params = urllib.parse.urlencode(params_dict)
        url = f"{self.SEARCH_URL}?{params}"

        raw = _http_get(url, timeout=20, proxy=kwargs.get('proxy'))
        if not raw:
            return None

        data = _json_loads(raw)
        if not data or 'results' not in data:
            return None

        results: List[SearchResult] = []
        for item in data.get('results', [])[:per_page]:
            # 标题
            title = item.get('display_name') or item.get('title') or ''
            # URL（优先 landing_page_url，回退到 id）
            url_str = item.get('primary_location', {}).get('landing_page_url') or \
                      item.get('doi_url') or item.get('id', '')
            # 作者列表
            authorships = item.get('authorships', []) or []
            author_names = []
            for a in authorships:
                author_obj = a.get('author') or {}
                name = author_obj.get('display_name') or ''
                if name:
                    author_names.append(name)
            author_str = '; '.join(author_names[:10])
            if len(author_names) > 10:
                author_str += f' et al. ({len(author_names)} authors)'
            # 摘要（倒排索引还原）
            abstract = _restore_abstract(item.get('abstract_inverted_index'))
            # 概念标签（取 score 最高的前 5 个）
            concepts = item.get('concepts', []) or []
            concept_names = []
            for c in concepts[:5]:
                cname = c.get('display_name') or ''
                if cname:
                    concept_names.append(cname)
            # 引用数
            cited_by_count = item.get('cited_by_count', 0) or 0
            # 发布日期
            pub_date = item.get('publication_date', '') or ''

            # 构建内容片段：摘要 + 概念标签 + 引用数
            content_parts = []
            if abstract:
                content_parts.append(abstract)
            if concept_names:
                content_parts.append(f"[Concepts] {', '.join(concept_names)}")
            if cited_by_count:
                content_parts.append(f"[Cited by {cited_by_count}]")
            content = '\n'.join(content_parts)

            # 评分：用 cited_by_count 作为权威性参考（归一化到 0-1）
            score = min(float(cited_by_count) / 100.0, 1.0) if cited_by_count else 0.0

            results.append(SearchResult(
                title=title,
                url=url_str,
                content=content,
                source='openalex',
                score=score,
                published_date=pub_date,
                author=author_str,
                engine='openalex',
                raw=paper_meta(
                    item, title=title, abstract=abstract, published_date=pub_date,
                    venue=((item.get('primary_location') or {}).get('source') or {})
                    .get('display_name', ''),
                    citation_count=cited_by_count, doi=_bare_doi(item.get('doi')),
                    authors=author_names,
                ),
            ))

        return results   # 取数成功但一条没解析出来＝0 结果，不是通道故障；None 会让断路器把引擎记成不可用


# ============================================================
# 2. Semantic Scholar 引擎
# ============================================================

class SemanticScholarEngine(SearchEngine):
    """
    Semantic Scholar 学术搜索引擎（Allen AI）

    能力：search, academic
    数据量：200M+ 论文
    API Key：可选（S2_API_KEY，无 Key 时限 100 次/5分钟）
    国内可用：[OK]
    功能：AI 引用上下文 + TLDR + influential citations

    API 文档：https://api.semanticscholar.org/api-docs/
    """

    # Semantic Scholar Paper Search 端点
    SEARCH_URL = "https://api.semanticscholar.org/graph/v1/paper/search"

    # 请求字段
    FIELDS = "title,url,abstract,year,authors,citationCount,influentialCitationCount,tldr"

    @property
    def metadata(self) -> EngineMetadata:
        return EngineMetadata(
            name="semantic-scholar",
            layer=1,
            description="Semantic Scholar 学术搜索（200M+ 论文，含 TLDR 与 influential citations）",
            requires_config=False,
            config_keys=["S2_API_KEY"],
            is_async_supported=False,
            is_china_friendly=True,
            priority=46,
            capabilities=["search", "academic"],
        )

    def is_available(self) -> bool:
        """
        检查 Semantic Scholar API 是否可达

        无需 API Key 也可调用（仅速率受限），检测连通性即可。
        """
        try:
            params = urllib.parse.urlencode({
                'query': 'test',
                'limit': 1,
                'fields': 'title',
            })
            url = f"{self.SEARCH_URL}?{params}"
            # 不带 API Key 测试
            raw = _http_get(url, timeout=10, max_retries=1)
            return raw is not None
        except Exception:
            return False

    def search(self, query: str, max_results: int = 10, **kwargs) -> Optional[List[SearchResult]]:
        """
        Semantic Scholar 论文搜索

        Args:
            query: 搜索关键词
            max_results: 最大结果数（limit，上限 100）
            **kwargs:
                api_key: S2 API Key（默认读 S2_API_KEY 环境变量）
                proxy: 代理地址
                year: 年份过滤（如 '2020-2024'）
                fields_of_study: 学科过滤（如 'Computer Science'）

        Returns:
            SearchResult 列表，失败返回 None
        """
        # 限制 limit 上限
        limit = max(1, min(int(max_results), 100))
        params_dict: Dict[str, str] = {
            'query': query,
            'limit': str(limit),
            'fields': self.FIELDS,
        }
        # 可选过滤参数
        if kwargs.get('year'):
            params_dict['year'] = str(kwargs['year'])
        if kwargs.get('fields_of_study'):
            params_dict['fieldsOfStudy'] = str(kwargs['fields_of_study'])

        params = urllib.parse.urlencode(params_dict)
        url = f"{self.SEARCH_URL}?{params}"

        # 可选 API Key
        api_key = kwargs.get('api_key') or os.environ.get('S2_API_KEY', '')
        headers: Dict[str, str] = {}
        if api_key:
            headers['x-api-key'] = api_key

        raw = _http_get(url, headers=headers, timeout=20, proxy=kwargs.get('proxy'))
        if not raw:
            return None

        data = _json_loads(raw)
        if not data or 'data' not in data:
            return None

        results: List[SearchResult] = []
        for item in data.get('data', [])[:limit]:
            # 标题
            title = item.get('title', '') or ''
            # URL
            url_str = item.get('url', '') or ''
            # 摘要
            abstract = item.get('abstract', '') or ''
            # TLDR（AI 生成的一句话摘要）
            tldr_obj = item.get('tldr')
            tldr_text = ''
            if isinstance(tldr_obj, dict):
                tldr_text = tldr_obj.get('text', '') or ''
            # 作者
            authors = item.get('authors', []) or []
            author_names = []
            for a in authors:
                name = a.get('name', '') or ''
                if name:
                    author_names.append(name)
            author_str = '; '.join(author_names[:10])
            if len(author_names) > 10:
                author_str += f' et al. ({len(author_names)} authors)'
            # 引用数
            citation_count = item.get('citationCount', 0) or 0
            influential_count = item.get('influentialCitationCount', 0) or 0
            # 年份
            year = item.get('year')
            pub_date = str(year) if year else ''

            # 构建内容片段
            content_parts = []
            if tldr_text:
                content_parts.append(f"[TLDR] {tldr_text}")
            if abstract:
                content_parts.append(abstract)
            if influential_count:
                content_parts.append(f"[Influential citations: {influential_count}]")
            if citation_count:
                content_parts.append(f"[Cited by {citation_count}]")
            content = '\n'.join(content_parts)

            # 评分：综合 citationCount 与 influentialCitationCount
            score = min(
                (float(citation_count) / 50.0 + float(influential_count) / 10.0) / 2.0,
                1.0,
            ) if (citation_count or influential_count) else 0.0

            results.append(SearchResult(
                title=title,
                url=url_str,
                content=content,
                source='semantic-scholar',
                score=score,
                published_date=pub_date,
                author=author_str,
                engine='semantic-scholar',
                raw=paper_meta(
                    item, title=title, abstract=abstract, published_date=pub_date,
                    venue=item.get('venue', ''), citation_count=citation_count,
                    influential_citation_count=influential_count,
                    doi=_bare_doi((item.get('externalIds') or {}).get('DOI')),
                    authors=author_names,
                ),
            ))

        return results   # 取数成功但一条没解析出来＝0 结果，不是通道故障；None 会让断路器把引擎记成不可用


# ============================================================
# 3. PubMed 引擎
# ============================================================

class PubmedEngine(SearchEngine):
    """
    PubMed 医学文献搜索引擎（NCBI E-utilities）

    能力：search, academic
    数据量：36M+ 医学文献
    API Key：无需（可选 NCBI_API_KEY 提高速率）
    国内可用：[OK]
    功能：医学文献搜索 + MeSH 词表

    API 文档：https://www.ncbi.nlm.nih.gov/books/NBK25501/
    """

    # E-utilities 端点
    ESEARCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
    ESUMMARY_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"

    @property
    def metadata(self) -> EngineMetadata:
        return EngineMetadata(
            name="pubmed",
            layer=1,
            description="PubMed 医学文献搜索（36M+ 医学文献，含 MeSH 词表）",
            requires_config=False,
            config_keys=["NCBI_API_KEY"],
            is_async_supported=False,
            is_china_friendly=True,
            priority=47,
            capabilities=["search", "academic"],
        )

    def is_available(self) -> bool:
        """
        检查 NCBI E-utilities 是否可达

        无需 API Key，仅检测 esearch 端点连通性。
        """
        try:
            params = urllib.parse.urlencode({
                'db': 'pubmed',
                'term': 'test',
                'retmax': 1,
                'retmode': 'json',
            })
            url = f"{self.ESEARCH_URL}?{params}"
            raw = _http_get(url, timeout=10, max_retries=1)
            return raw is not None
        except Exception:
            return False

    def search(self, query: str, max_results: int = 10, **kwargs) -> Optional[List[SearchResult]]:
        """
        PubMed 医学文献搜索（两步：esearch 取 ID → esummary 取详情）

        Args:
            query: 搜索关键词（支持 PubMed 查询语法，如 'cancer[MeSH]'）
            max_results: 最大结果数（retmax，上限 200）
            **kwargs:
                api_key: NCBI API Key（默认读 NCBI_API_KEY 环境变量）
                proxy: 代理地址
                sort: 排序方式（如 'relevance', 'pub_date'）

        Returns:
            SearchResult 列表，失败返回 None
        """
        # 限制 retmax 上限
        retmax = max(1, min(int(max_results), 200))
        api_key = kwargs.get('api_key') or os.environ.get('NCBI_API_KEY', '')
        proxy = kwargs.get('proxy')

        # ---------- 第一步：esearch 获取 PMID 列表 ----------
        esearch_params: Dict[str, str] = {
            'db': 'pubmed',
            'term': query,
            'retmax': str(retmax),
            'retmode': 'json',
        }
        if api_key:
            esearch_params['api_key'] = api_key
        if kwargs.get('sort'):
            esearch_params['sort'] = str(kwargs['sort'])

        esearch_url = f"{self.ESEARCH_URL}?{urllib.parse.urlencode(esearch_params)}"
        raw = _http_get(esearch_url, timeout=20, proxy=proxy)
        if not raw:
            return None

        esearch_data = _json_loads(raw)
        if not esearch_data:
            return None

        # 解析 ID 列表（路径：esearchresult.idlist）
        esearch_result = esearch_data.get('esearchresult', {}) or {}
        id_list = esearch_result.get('idlist', []) or []
        if not id_list:
            return None

        # ---------- 第二步：esummary 获取详情 ----------
        ids_str = ','.join(str(pid) for pid in id_list[:retmax])
        esummary_params: Dict[str, str] = {
            'db': 'pubmed',
            'id': ids_str,
            'retmode': 'json',
        }
        if api_key:
            esummary_params['api_key'] = api_key

        esummary_url = f"{self.ESUMMARY_URL}?{urllib.parse.urlencode(esummary_params)}"
        raw = _http_get(esummary_url, timeout=20, proxy=proxy)
        if not raw:
            return None

        esummary_data = _json_loads(raw)
        if not esummary_data:
            return None

        # 解析详情（路径：result.{pmid}）
        result_obj = esummary_data.get('result', {}) or {}
        uids = result_obj.get('uids', []) or []

        results: List[SearchResult] = []
        for uid in uids:
            item = result_obj.get(str(uid)) or {}
            if not item:
                continue
            # 标题
            title = item.get('title', '') or ''
            # URL（构造 PubMed 永久链接）
            url_str = f"https://pubmed.ncbi.nlm.nih.gov/{uid}/"
            # 作者
            authors = item.get('authors', []) or []
            author_names = []
            for a in authors:
                name = a.get('name', '') or ''
                if name:
                    author_names.append(name)
            author_str = '; '.join(author_names[:10])
            if len(author_names) > 10:
                author_str += f' et al. ({len(author_names)} authors)'
            # 摘要（esummary 不返回 abstract，用摘要构建片段）
            # esummary 的摘要信息在 'abstract' 字段（部分论文有）
            abstract = item.get('abstract', '') or ''
            # MeSH 词表
            mesh_terms = item.get('meshheadinglist', []) or []
            mesh_names = []
            for m in mesh_terms:
                name = m.get('name', '') or ''
                if name:
                    mesh_names.append(name)
            # 期刊
            journal = item.get('fulljournalname', '') or item.get('source', '') or ''
            # 发布日期
            pub_date = item.get('pubdate', '') or ''
            # DOI
            articleids = item.get('articleids', []) or []
            doi = ''
            for aid in articleids:
                if aid.get('idtype') == 'doi':
                    doi = aid.get('value', '') or ''
                    break

            # 构建内容片段
            content_parts = []
            if abstract:
                content_parts.append(abstract)
            if mesh_names:
                content_parts.append(f"[MeSH] {', '.join(mesh_names[:8])}")
            if journal:
                content_parts.append(f"[Journal] {journal}")
            if doi:
                content_parts.append(f"[DOI] {doi}")
            content = '\n'.join(content_parts)

            # 评分：PubMed 无明确评分，用有无 MeSH/DOI 作为质量参考
            score = 0.0
            if mesh_names:
                score += 0.3
            if doi:
                score += 0.2
            if abstract:
                score += 0.2
            score = min(score, 1.0)

            results.append(SearchResult(
                title=title,
                url=url_str,
                content=content,
                source='pubmed',
                score=score,
                published_date=pub_date,
                author=author_str,
                engine='pubmed',
                # 不给 citation_count：PubMed 没有引用数，"缺"不等于 0（评分器会照实说明）
                raw=paper_meta(
                    item, title=title, abstract=abstract, published_date=pub_date,
                    venue=journal, doi=_bare_doi(doi), authors=author_names,
                ),
            ))

        return results   # 取数成功但一条没解析出来＝0 结果，不是通道故障；None 会让断路器把引擎记成不可用


def _strip_html(value) -> str:
    """学术接口的正文字段普遍混着标记语言：Europe PMC 用 `<h4>`，Crossref 用 JATS `<jats:p>`，
    同一批真件里还有 `&amp;`/`&lt;` 这类实体（会议名里的 `&`、摘要里的 `p < 0.001`）。

    顺序必须是**先删标签、再解实体**：反过来会把 `&lt;` 解成真 `<`，
    下一步删标签时就把从那里起的正文当标签吃掉了。
    """
    text = _html.unescape(re.sub(r'<[^>]+>', ' ', str(value or '')))
    return re.sub(r'\s+', ' ', text).strip()


class EuropePmcEngine(SearchEngine):
    """
    Europe PMC 文献搜索（EBI  RESTful Web Services）

    能力：search, academic
    覆盖：MEDLINE 摘要 + PMC/PPR 等开放获取全文（真件里 hitCount 量级 2 万+）
    API Key：无需（公开接口，直接 GET）
    国内可用：[OK]（但实测本机出口对整条 /europepmc/webservices/rest 前缀回 HTTP 503，
              换网络出口正常——是通道限制，不是查询写错）
    独有优势：fullTextUrlList 会给出**开放获取全文的直链**（html/pdf），
              PubMed 只回摘要页，这块补齐的是"能不能真读到正文"。

    取到的 url 一律来自接口自己返回的 fullTextUrlList（不自己拼 URL）：
    真件里 OA 条目回 `https://europepmc.org/articles/PMC…`，非 OA 条目只回 doi 链接。
    一条都没有就丢掉该条——回不去原文的 claim 不该进账本。

    API 文档：https://europepmc.org/RestfulWebService
    """

    SEARCH_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
    PAGE_SIZE_MAX = 1000          # 接口上限，超了会 400，不能把调用方给的数原样塞进去

    @property
    def metadata(self) -> EngineMetadata:
        return EngineMetadata(
            name="europepmc",
            layer=1,
            description="Europe PMC 文献搜索（MEDLINE 摘要 + 开放获取全文直链，无需 Key）",
            requires_config=False,
            config_keys=[],
            is_async_supported=False,
            is_china_friendly=True,
            priority=46,
            capabilities=["search", "academic"],
        )

    def is_available(self) -> bool:
        """真发一次最小请求：接口活着不等于这个主题到得了数据，这里只判通道。"""
        try:
            params = urllib.parse.urlencode({
                'query': 'diabetes', 'format': 'json',
                'pageSize': '1', 'resultType': 'core',
            })
            raw = _http_get(f"{self.SEARCH_URL}?{params}", timeout=15, max_retries=1,
                            headers={'Accept': 'application/json'})
            return raw is not None
        except Exception:
            return False

    def search(self, query: str, max_results: int = 10, **kwargs) -> Optional[List[SearchResult]]:
        """Europe PMC 搜索（一次请求即回核心字段，无需像 PubMed 分两步取详情）

        Args:
            query: 检索词。接口是布尔全文检索：整句长查询会大幅掉命中，
                   中文原样发给它必然 0 条（与 arXiv/OpenAlex 同一形态，见 SKILL「检索词要按语料语言给」）
            max_results: 结果数上限（pageSize，封顶 1000）
            **kwargs: proxy 代理地址

        Returns:
            SearchResult 列表；None＝没取到数据（被拦/服务挂/非 JSON），[]＝调通了但 0 命中
        """
        page_size = max(1, min(int(max_results), self.PAGE_SIZE_MAX))
        params = urllib.parse.urlencode({
            'query': query, 'format': 'json',
            'pageSize': str(page_size), 'resultType': 'core',
        })
        raw = _http_get(f"{self.SEARCH_URL}?{params}", timeout=25, proxy=kwargs.get('proxy'),
                        headers={'Accept': 'application/json'})
        if not raw:
            return None
        data = _json_loads(raw)
        if not data:
            # 网关页（实测 503 回的是 nginx HTML）不是 JSON：当成通道故障，不能报成 0 命中
            return None

        items = (data.get('resultList') or {}).get('result') or []
        results: List[SearchResult] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            parsed = self._to_result(item, query)
            if parsed:
                results.append(parsed)
        return results

    def _to_result(self, item: dict, query: str) -> Optional[SearchResult]:
        url = self._pick_url(item)
        if not url:
            return None

        title = _strip_html(item.get('title'))
        abstract = _strip_html(item.get('abstractText'))
        journal_info = item.get('journalInfo') or {}
        journal = (journal_info.get('journal') or {}).get('title', '') or ''
        jissn = (journal_info.get('journal') or {}).get('issn', '') or ''
        pub_date = (item.get('electronicPublicationDate')
                    or item.get('firstPublicationDate')
                    or journal_info.get('printPublicationDate')
                    or item.get('pubYear') or '')

        authors = [a.get('fullName', '') for a in
                   (item.get('authorList') or {}).get('author', []) if a.get('fullName')]
        author_str = '; '.join(authors[:10])
        if len(authors) > 10:
            author_str += f' et al. ({len(authors)} authors)'
        if not author_str:
            author_str = item.get('authorString', '') or ''

        keywords = (item.get('keywordList') or {}).get('keyword', []) or []
        mesh = [m.get('descriptorName', '') for m in
                (item.get('meshHeadingList') or {}).get('meshHeading', [])
                if m.get('descriptorName')]

        parts = []
        if abstract:
            parts.append(abstract)
        if keywords:
            parts.append('[关键词] ' + ', '.join(keywords[:8]))
        if mesh:
            parts.append('[MeSH] ' + ', '.join(mesh[:8]))
        if journal:
            parts.append(f'[Journal] {journal}')
        if item.get('doi'):
            parts.append(f"[DOI] {_bare_doi(item['doi'])}")
        if item.get('isOpenAccess') == 'Y':
            parts.append('[开放获取全文]')

        score = 0.0
        if item.get('isOpenAccess') == 'Y':
            score += 0.3          # 能真读到正文，不只是摘要
        if item.get('doi'):
            score += 0.2
        if abstract:
            score += 0.2
        if journal:
            score += 0.2
        if mesh or keywords:
            score += 0.1
        score = min(score, 1.0)

        return SearchResult(
            title=title,
            url=url,
            content='\n'.join(parts),
            source='europepmc',
            score=score,
            published_date=pub_date,
            author=author_str,
            engine='europepmc',
            query=query,
            raw=paper_meta(
                item, title=title, abstract=abstract, published_date=pub_date,
                venue=journal, issn=jissn, doi=_bare_doi(item.get('doi')),
                authors=authors, citation_count=item.get('citedByCount'),
                pmid=item.get('pmid', '') or (item.get('id') if item.get('source') == 'MED' else ''),
                pmcid=item.get('pmcid', ''), license=item.get('license', ''),
                is_open_access=item.get('isOpenAccess', ''),
            ),
        )

    @staticmethod
    def _pick_url(item: dict) -> str:
        """全文链接优先级：OA 的正文页 > DOI > 其它返回的链接 > 本站记录页。

        真件里非 OA 条目只有 DOI 一条，OA 条目会同时给 DOI/html/pdf 三条——
        取第一条会撞上订阅墙，反查就读不到正文（档 B 的制品核对要落空）。
        """
        entries = (item.get('fullTextUrlList') or {}).get('fullTextUrl', []) or []
        for want_oa_html in (True, False):
            for entry in entries:
                url = entry.get('url', '') or ''
                if not url:
                    continue
                is_oa_html = (entry.get('availabilityCode') == 'OA'
                              and entry.get('documentStyle') == 'html')
                is_doi = entry.get('documentStyle') == 'doi' or entry.get('site') == 'DOI'
                if want_oa_html and is_oa_html:
                    return url
                if not want_oa_html and is_doi:
                    return url
        for entry in entries:
            if entry.get('url'):
                return entry['url']
        source, item_id = item.get('source', ''), item.get('id', '')
        if source and item_id:
            return f"https://europepmc.org/article/{source}/{item_id}"
        return ''


def _date_parts(node) -> str:
    """Crossref 的日期是 date-parts 数组，精度按真件里出现过的三种都放行：

    `[[2026, 7, 15]]` → '2026-07-15'；`[[2020, 7]]` → '2020-07'；`[[2020]]` → '2020'。
    只有年份时**不许补成 01-01**——那等于凭空造出发表月日，下游按日期筛选就会被误导。
    """
    parts = ((node or {}).get('date-parts') or [[]])[0]
    if not parts:
        return ''
    if len(parts) == 1:
        return str(parts[0])
    if len(parts) == 2:
        return f'{parts[0]}-{parts[1]:02d}'
    return f'{parts[0]}-{parts[1]:02d}-{parts[2]:02d}'


class CrossrefEngine(SearchEngine):
    """
    Crossref 学术元数据搜索（DOI 注册表本体）

    能力：search, academic
    覆盖：2 亿+ DOI 元数据，跨出版方（含会议/期刊/数据集），带 is-referenced-by-count
    API Key：无需（公开 REST；可选 CROSSREF_MAILTO 进 polite pool，不配也能查——实测 200）
    国内可用：[OK]（2026-09-29 本机直发 HTTP 200）
    独特价值：它是 DOI 的**注册方**，OpenAlex/S2/Europe PMC 的 DOI 最终都指向这里；
              同一条论文在 Europe PMC 拿到的是 europepmc/DOI 页，这里能拿到
              `resource.primary.URL`（出版方落地页）——档 B 反查要的正是"同一制品的另一条通道"。

    实测过的形状（别按想当然写）：
    - 总数键是 `message.total-results`，**不是** `totalResults`（读错键不报错，只会静默 0 条）
    - `title` / `container-title` 是**数组**；正文混 JATS 标签与 `&amp;`/`&lt;` 实体
    - 会议条目常常没有 abstract 与 license；`issued.date-parts` 可以只有年份
    - 参数写错回 HTTP 400 + JSON 错误体（没有 message.items）——那是通道故障，不是 0 命中

    API 文档：https://api.crossref.org/works （query.bibliographic 为相关性检索入口）
    """

    API_URL = "https://api.crossref.org/works"
    ROWS_MAX = 1000               # 接口上限，超了会被拒

    @property
    def metadata(self) -> EngineMetadata:
        return EngineMetadata(
            name="crossref",
            layer=1,
            description="Crossref DOI 元数据搜索（2 亿+ 注册条目 + 引用数，无需 Key）",
            requires_config=False,
            config_keys=["CROSSREF_MAILTO"],
            is_async_supported=False,
            is_china_friendly=True,
            priority=45,
            capabilities=["search", "academic"],
        )

    def is_available(self) -> bool:
        try:
            params = urllib.parse.urlencode({
                'query.bibliographic': 'transformer', 'rows': '1',
            })
            raw = _http_get(f"{self.API_URL}?{params}", timeout=15, max_retries=1,
                            headers={'Accept': 'application/json'})
            return raw is not None
        except Exception:
            return False

    def search(self, query: str, max_results: int = 10, **kwargs) -> Optional[List[SearchResult]]:
        """Crossref 相关性搜索（一次请求即回，无需二跳）

        Args:
            query: 检索词。走 `query.bibliographic`——整句长查询与中文原样发给它会大幅掉命中
                   （与 arXiv/OpenAlex 同一形态，见 SKILL「检索词要按语料语言给」）
            max_results: rows（封顶 1000）
            **kwargs: proxy 代理地址；mailto 覆盖环境变量

        Returns:
            SearchResult 列表；None＝没取到数据（被拦/坏参数/非 JSON），[]＝调通了但 0 命中
        """
        rows = max(1, min(int(max_results), self.ROWS_MAX))
        params = {'query.bibliographic': query, 'rows': str(rows)}
        mailto = kwargs.get('mailto') or os.environ.get('CROSSREF_MAILTO', '')
        if mailto:
            params['mailto'] = mailto
        raw = _http_get(f"{self.API_URL}?{urllib.parse.urlencode(params)}",
                        timeout=25, proxy=kwargs.get('proxy'),
                        headers={'Accept': 'application/json'})
        if not raw:
            return None
        data = _json_loads(raw)
        if not data or not isinstance(data.get('message'), dict):
            # 错误信封（实测 400 回 {"status":400,"message":"..."}）没有 items 可读：
            # 当成通道故障，不能报成"这个主题 0 条"
            return None

        items = data['message'].get('items') or []
        results: List[SearchResult] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            parsed = self._to_result(item, query)
            if parsed:
                results.append(parsed)
        return results

    def _to_result(self, item: dict, query: str) -> Optional[SearchResult]:
        doi = _bare_doi(item.get('DOI'))
        title = _strip_html((item.get('title') or [''])[0])
        if not doi or not title:
            return None           # 点不回原文或没有标题的条目不进账本
        url = item.get('URL') or f"https://doi.org/{doi}"

        venue = _strip_html((item.get('container-title') or [''])[0])
        abstract = _strip_html(item.get('abstract'))
        cited = item.get('is-referenced-by-count')
        pub_date = (_date_parts(item.get('issued'))
                    or _date_parts(item.get('published'))
                    or _date_parts(item.get('published-online'))
                    or _date_parts(item.get('published-print')))

        names = []
        for a in (item.get('author') or []):
            given, family = a.get('given', ''), a.get('family', '')
            name = f'{given} {family}'.strip() or a.get('name', '')
            if name:
                names.append(name)
        author_str = '; '.join(names[:10])
        if len(names) > 10:
            author_str += f' et al. ({len(names)} authors)'

        parts = []
        if abstract:
            parts.append(abstract)
        if venue:
            parts.append(f'[Journal/Proc.] {venue}')
        parts.append(f'[DOI] {doi}')
        if item.get('page'):
            parts.append(f'[页码] {item["page"]}')
        if item.get('publisher'):
            parts.append(f'[出版方] {item["publisher"]}')
        content = '\n'.join(parts)

        score = 0.2                                   # 有 DOI 就有的底分
        if cited:
            score += 0.2
        if abstract:
            score += 0.2
        if venue:
            score += 0.2
        if item.get('type') in ('journal-article', 'proceedings-article'):
            score += 0.2
        score = min(score, 1.0)

        return SearchResult(
            title=title,
            url=url,
            content=content,
            source='crossref',
            score=score,
            published_date=pub_date,
            author=author_str,
            engine='crossref',
            query=query,
            raw=paper_meta(
                item, title=title, abstract=abstract, published_date=pub_date,
                venue=venue, issn=(item.get('ISSN') or [''])[0], doi=doi,
                authors=names, citation_count=cited,
                publisher=item.get('publisher', ''), work_type=item.get('type', ''),
                page=item.get('page', ''),
                publisher_url=((item.get('resource') or {}).get('primary') or {}).get('URL', ''),
                license_url=self._pick_license(item),
                indexed_version=str((item.get('indexed') or {}).get('version', '') or ''),
            ),
        )

    @staticmethod
    def _pick_license(item: dict) -> str:
        """真件里一条论文给了两条 license（vor 正式版 + tdm 文本挖掘版）。

        取 vor：报告要说的是"读者能拿到的那份"的许可，tdm 许可是给机器挖掘的，
        拿它当开放许可会把限制说松。
        """
        entries = item.get('license') or []
        for entry in entries:
            if entry.get('content-version') == 'vor' and entry.get('URL'):
                return entry['URL']
        for entry in entries:
            if entry.get('URL'):
                return entry['URL']
        return ''
