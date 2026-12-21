"""
Deep Research Ultra v4.0 — 搜索引擎抽象基类

所有数据源（MCP/Skill/内置/降级）都实现此接口，
实现统一的多源并发调度与降级策略。
"""

import os
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional, Dict, List, Any
from datetime import datetime


# ============================================================
# 数据结构定义
# ============================================================

@dataclass
class EngineMetadata:
    """引擎元数据"""
    name: str                        # 引擎唯一标识（如 'tavily'）
    layer: int                       # 架构层（1=MCP, 2=Skill, 3=内置, 4=降级）
    description: str                 # 中文描述
    requires_config: bool = False    # 是否需要配置（API Key/VPN/自建实例）
    config_keys: List[str] = field(default_factory=list)  # 需要的环境变量
    is_async_supported: bool = True  # 是否支持异步
    is_china_friendly: bool = True   # 国内是否可用
    priority: int = 100              # 降级优先级（数字越小优先级越高）
    capabilities: List[str] = field(default_factory=list)  # 能力标签：['search', 'extract', 'crawl', 'academic', 'community']


@dataclass
class SearchResult:
    """统一的搜索结果数据结构"""
    title: str                       # 标题
    url: str                         # 来源 URL
    content: str                     # 摘要/内容
    source: str                      # 数据源名称（如 'tavily'）
    score: float = 0.0               # 原始评分（如有）
    craap_score: Optional[Dict] = None  # CRAAP 五维评分（由 score.py 填充）
    published_date: str = ''         # 发布日期
    author: str = ''                 # 作者
    engine: str = ''                 # 实际使用的引擎
    query: str = ''                  # 命中此结果实际发出去的查询（引擎改写查询时必须记，否则命中不可解释）
    raw: Dict = field(default_factory=dict)  # 原始数据（调试用）
    # v6.148 内容完整性：抓回来的页面正文与「到底抓到了什么」分开记。
    # `body_text` 是判定器读的（`score._score_relevance` 走 `body_text or content`），
    # `content` 仍是引擎给的摘要（报告/markdown 展示读它）——两者混用会让
    # 「摘要」这个词同时指两样东西，事故复盘时正是这么被绕进去的。
    # 正文本身不进 to_dict：2700 字正文塞进每条 JSON 会撑爆输出，需要时按 URL 重抓。
    body_text: str = ''                      # 抓回的页面正文（未抓到为空）
    body_status: str = ''                    # 六态之一，见 body_fetch.ALL_STATUSES
    body_chars: int = 0                      # 正文字数（不计空白）
    fetch_error: str = ''                    # 抓取失败原因（成功为空）
    # v6.158.6：正文容器（v6.158.4）会把页头那行「来源：X」一起削掉 → provenance 看不见
    # 自报出处、syndicated 探出掉了一半。这里把**页面骨架里**的出处声明单独留下来，
    # 当元数据传给 provenance（不塞回正文，免得又变成正文噪声）。
    declared_origin: str = ''                # 页面自报的转载出处（容器外/页头），没有为空

    def to_dict(self) -> Dict:
        """转为字典"""
        return {
            'title': self.title,
            'url': self.url,
            'content': self.content,
            'source': self.source,
            'score': self.score,
            'craap_score': self.craap_score,
            'published_date': self.published_date,
            'author': self.author,
            'engine': self.engine,
            'query': self.query,
            'body_status': self.body_status,
            'body_chars': self.body_chars,
            'fetch_error': self.fetch_error,
            'declared_origin': self.declared_origin,
        }


def missing_required_config(meta: 'EngineMetadata') -> List[str]:
    """真正阻塞使用的缺失项。

    requires_config=False 的引擎，config_keys 只是"配了更好"（如 S2_API_KEY 解限流、
    UNPAYWALL_EMAIL 走默认值），缺了不算没配好——把它当阻塞项会让人去申请一个
    根本不需要的 key。--list 与 --probe 共用这一个判据，别再各写一份。
    """
    if not meta.requires_config:
        return []
    return [k for k in meta.config_keys if not os.environ.get(k)]


# ============================================================
# 论文类结果的 raw 归一
# ============================================================

def paper_meta(item: Any, **fields: Any) -> Dict[str, Any]:
    """学术结果的 raw：原生 payload + 下游认得的规范键。

    为什么要这一层：`recommend.PaperRecommender.rank_results()` 取的是 `result.raw`，
    评分器读 `citation_count` / `published_date` / `venue`，而各 API 的原生键名不一样
    （OpenAlex 是 `cited_by_count`、Semantic Scholar 是 `citationCount`、PubMed 只有
    `fulljournalname`）。实测因此出现"几千引用的论文引用维 0 分、被判 Skip"。
    原生键一律保留（档 B 反查与账本字段靠它们），规范键只写显式给了值的。
    """
    meta = dict(item) if isinstance(item, dict) else {}
    for key, value in fields.items():
        if value is not None and value != '':
            meta[key] = value
    return meta


# ============================================================
# 抽象基类
# ============================================================

class SearchEngine(ABC):
    """
    搜索引擎抽象基类

    所有数据源（MCP/Skill/内置/降级）都实现此接口。

    使用模式：
        class MyEngine(SearchEngine):
            @property
            def metadata(self) -> EngineMetadata:
                return EngineMetadata(name='my-engine', ...)

            def is_available(self) -> bool:
                ...

            def search(self, query, max_results=10, **kwargs) -> Optional[List[SearchResult]]:
                ...

    调用方式：
        engine = MyEngine()
        results = engine.search("关键词")     # 直接调；回 None＝没取到数据，[]＝调通但 0 命中
        # 不要拿 if engine.is_available() 当调用前的闸门：它现发一次网络探测，
        # 一失败就把一个能出数据的源整个跳过（实测 --sources openalex 两跑之间这样变
        # "未找到结果"）。要不要先配 key 用 is_configured()，此刻灵不灵交给 search() 报。
    """

    @property
    @abstractmethod
    def metadata(self) -> EngineMetadata:
        """返回引擎元数据"""
        pass

    @abstractmethod
    def is_available(self) -> bool:
        """
        检查引擎是否可用

        Returns:
            True 如果引擎配置正确且可达
        """
        pass

    @abstractmethod
    def search(self, query: str, max_results: int = 10, **kwargs) -> Optional[List[SearchResult]]:
        """
        执行搜索

        Args:
            query: 搜索关键词
            max_results: 最大结果数
            **kwargs: 引擎特定参数（如 search_depth, timelimit, language 等）

        Returns:
            SearchResult 列表，失败返回 None
        """
        pass

    def extract(self, url: str, **kwargs) -> Optional[str]:
        """
        从 URL 提取内容（可选实现）

        Args:
            url: 要提取的 URL

        Returns:
            提取的 Markdown/文本内容，不支持返回 None
        """
        return None

    def crawl(self, url: str, max_pages: int = 10, **kwargs) -> Optional[List[SearchResult]]:
        """
        爬取网站（可选实现）

        Args:
            url: 起始 URL
            max_pages: 最大页面数

        Returns:
            SearchResult 列表，不支持返回 None
        """
        return None

    def get_name(self) -> str:
        """获取引擎名称"""
        return self.metadata.name

    def get_layer(self) -> int:
        """获取架构层（1-4）"""
        return self.metadata.layer

    def get_capabilities(self) -> List[str]:
        """获取能力标签"""
        return self.metadata.capabilities

    def has_capability(self, capability: str) -> bool:
        """检查是否具备某项能力"""
        return capability in self.metadata.capabilities

    def is_configured(self) -> bool:
        """配置就绪：只查环境变量，绝不发网络请求。

        与 is_available() 的分工——本方法回答"这个源要不要你先配什么、配齐了没有"，
        答案只随 env 变，所以清单计数可复现；"此刻能不能出数据"是 is_available()
        与 --probe 的事，同一个端点两次超时与否不该改变清单上的数字。
        """
        m = self.metadata
        return not missing_required_config(m)

    def __repr__(self) -> str:
        m = self.metadata
        return f"<{self.__class__.__name__} name={m.name} layer={m.layer} available={self.is_available()}>"


# ============================================================
# 引擎注册表
# ============================================================

class EngineRegistry:
    """
    引擎注册表 — 管理所有已注册的搜索引擎

    用途：
        - 按名称获取引擎
        - 按 layer 获取一组引擎
        - 按 capability 获取一组引擎
        - 按可用性过滤引擎
    """

    def __init__(self):
        self._engines: Dict[str, SearchEngine] = {}

    def register(self, engine: SearchEngine) -> None:
        """注册引擎"""
        name = engine.get_name()
        if name in self._engines:
            raise ValueError(f"引擎已注册: {name}")
        self._engines[name] = engine

    def get(self, name: str) -> Optional[SearchEngine]:
        """按名称获取引擎"""
        return self._engines.get(name)

    def get_by_layer(self, layer: int, only_available: bool = True) -> List[SearchEngine]:
        """按架构层获取引擎"""
        engines = [e for e in self._engines.values() if e.get_layer() == layer]
        if only_available:
            engines = [e for e in engines if e.is_available()]
        # 按 priority 排序（数字越小优先级越高）
        engines.sort(key=lambda e: e.metadata.priority)
        return engines

    def get_by_capability(self, capability: str, only_available: bool = True) -> List[SearchEngine]:
        """按能力获取引擎"""
        engines = [e for e in self._engines.values() if e.has_capability(capability)]
        if only_available:
            engines = [e for e in engines if e.is_available()]
        engines.sort(key=lambda e: e.metadata.priority)
        return engines

    def get_available(self) -> List[SearchEngine]:
        """获取所有可用引擎"""
        return [e for e in self._engines.values() if e.is_available()]

    def get_all(self) -> List[SearchEngine]:
        """获取所有已注册引擎"""
        return list(self._engines.values())

    def get_names(self, only_available: bool = False) -> List[str]:
        """获取引擎名称列表"""
        if only_available:
            return [e.get_name() for e in self._engines.values() if e.is_available()]
        return list(self._engines.keys())

    def get_fallback_chain(self) -> List[SearchEngine]:
        """
        获取降级链（按优先级排序的可用引擎）

        优先级顺序：
            Layer 1 (MCP) → Layer 2 (Skill) → Layer 3 (内置) → Layer 4 (降级)
        """
        available = self.get_available()
        # 先按 layer，再按 priority
        available.sort(key=lambda e: (e.get_layer(), e.metadata.priority))
        return available

    def __len__(self) -> int:
        return len(self._engines)

    def __contains__(self, name: str) -> bool:
        return name in self._engines

    def get_configured(self) -> List[SearchEngine]:
        """获取所有配置就绪的引擎（纯 env 判据，不发网络请求）"""
        return [e for e in self._engines.values() if e.is_configured()]

    def get_configured_chain(self) -> List[SearchEngine]:
        """配置就绪引擎按（层，优先级）排序 —— 给清单类报告用，结果可复现"""
        engines = self.get_configured()
        engines.sort(key=lambda e: (e.get_layer(), e.metadata.priority))
        return engines

    def summary(self) -> Dict:
        """返回引擎注册表摘要

        available＝实时判据（可能触发网络探测，随网络状态浮动）；
        configured＝配置就绪（只看 env，同一台机器上必然复现）。
        清单类报告必须用 configured，否则两次运行给出两个数。
        """
        available = self.get_available()
        configured = self.get_configured()
        return {
            "total": len(self._engines),
            "available": len(available),
            "configured": len(configured),
            "needs_config": len(self._engines) - len(configured),
            "configured_by_layer": {
                layer: len([e for e in configured if e.get_layer() == layer])
                for layer in (1, 2, 3, 4)
            },
            "by_layer": {
                1: len([e for e in available if e.get_layer() == 1]),
                2: len([e for e in available if e.get_layer() == 2]),
                3: len([e for e in available if e.get_layer() == 3]),
                4: len([e for e in available if e.get_layer() == 4]),
            },
            "available_names": [e.get_name() for e in available],
            "configured_names": [e.get_name() for e in configured],
        }
