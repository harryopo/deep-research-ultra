# 四层数据源架构明细（39 源；自 SKILL.md 迁出，v6.111）

> 层次划分、各层引擎清单与适用场景。可用性以 `research.py --probe` 实测为准，> 本清单不构成“全部可用”的承诺。

## 四、四层数据源架构（共 39 个数据源：34 个可搜索，28 个支持 --probe 自检，含 5 个 MCP）

```
┌─────────────────────────────────────────────────────────────────────┐
│  Layer 1: MCP + 学术直连层（15 个引擎）                              │
│  ├── Tavily MCP          AI 搜索 + extract + map + crawl            │
│  ├── Firecrawl MCP       搜索 + scrape + crawl + browser 自动化     │
│  ├── open-websearch MCP  免费、无 Key、Bing/百度/CSDN/掘金等        │
│  ├── arxiv MCP           arXiv 论文                                  │
│  ├── paper-search MCP    7 公开源（默认 arXiv/S2/Crossref）           │
│  ├── OpenAlex            474M+ 作品，直连无需 MCP                    │
│  ├── Semantic Scholar    200M+ 论文 + AI 引用上下文                  │
│  ├── PubMed              36M+ 医学论文                               │
│  ├── Europe PMC          MEDLINE 摘要 + 开放获取全文直链（无 Key）    │
│  ├── Crossref            DOI 注册元数据 + 出版方落地页（无 Key）      │
│  ├── arXiv Fulltext      检索回元数据，全文按编号另取（见 6.1）       │
│  ├── Unpaywall           DOI→合法 OA PDF                             │
│  ├── S2 Citation Graph   引用图谱 + intents + influential            │
│  ├── EPO OPS             专利检索（官方免费 API，需 EPO_OPS_KEY/SECRET）│
│  └── Yuanbao 元宝搜索    腾讯云 WSA 全网搜索（需 TENCENTCLOUD_WSA_APIKEY）│
├─────────────────────────────────────────────────────────────────────┤
│  Layer 2: 全局 Skill + GitHub 深搜 + 国内源层（16 个引擎）           │
│  ├── agent-reach         13 平台社交（X/Reddit/HN/B站/知乎...）     │
│  ├── oss-finder          GitHub/GitLab/Gitee/npm/PyPI               │
│  ├── skill-market        skills.sh/smithery（skill/MCP 市场）        │
│  ├── oss-registry        npm/crates/GitLab（GitHub 外注册表）        │
│  │                        ↑ 这类源按 ASCII 名索引，中文词会被剔除   │
│  ├── last30days          近 30 天全网                                │
│  ├── sciverse            学术论文深度检索                            │
│  ├── defuddle            网页转 Markdown（替代 Jina）                │
│  ├── context7            库文档拉取                                  │
│  ├── GitHub Deep Search  分桶+低星+依赖图+awesome（不漏项目）        │
│  ├── GitHub Code Search  GitHub Code Search API（代码级）            │
│  ├── Gitee               仓库搜索（v5 搜索端点需 GITEE_TOKEN）        │
│  ├── ModelScope          模型卡详情（仅精确 id；无关键词搜索端点）     │
│  ├── Baidu SERP          百度搜索（国内主力）                        │
│  ├── Sogou 微信          微信公众号文章                              │
│  ├── Sogou 知乎          知乎问答                                    │
│  └── Baidu 学术          百度学术（国内论文）                        │
├─────────────────────────────────────────────────────────────────────┤
│  Layer 3: Claude 内置 + 浏览器自动化层（3 个引擎）                    │
│  ├── WebSearch           实时网络搜索                                │
│  ├── WebFetch            简单网页抓取                                │
│  └── Crawl4AI            Docker 浏览器自动化 + 反检测                │
├─────────────────────────────────────────────────────────────────────┤
│  Layer 4: 降级层（5 个引擎，含 curl_cffi TLS 指纹伪装）              │
│  ├── DuckDuckGo          ddgs 聚合库（多后端轮换，见下注）            │
│  ├── Baidu HTML          百度搜索 HTML 解析                          │
│  ├── Bing HTML           Bing 搜索 HTML 解析                         │
│  └── SearXNG             自建元搜索（Docker）                        │
└─────────────────────────────────────────────────────────────────────┘
```

**降级链**（含断路器）：

```
优先级 1: Tavily MCP（AI 搜索 + 结构化）
   ↓ 断路器 OPEN
优先级 2: open-websearch MCP（免费多引擎）
   ↓ 断路器 OPEN
优先级 3: Claude 内置 WebSearch
   ↓ 断路器 OPEN
优先级 4: ddgs Python 库（curl_cffi TLS 伪装）
```

---

### 2.2 九类查询-数据源匹配矩阵

| 查询类型 | 关键词特征 | 推荐引擎链 |
|---------|----------|-----------|
| **学术论文** | paper/research/论文/arxiv/doi | arxiv, paper-search, openalex, semantic-scholar, crossref, pubmed, europepmc, **baidu-xueshu** |
| **专利检索** | 专利/patent/知识产权 | epo-ops（需 EPO_OPS_KEY/SECRET）；免 key 替代：tavily/firecrawl 带 --include-domain patents.google.com |
| **开源项目** | github/open source/开源/npm/**skill**/**mcp** | **github-deep-search**, **github-code-search**, **skill-market**（skills.sh/smithery 市场）, **oss-registry**（npm/crates/GitLab）, oss-finder, gitee, tavily, open-websearch |
| **社区口碑** | reddit/评价/口碑/知乎 | agent-reach, last30days, tavily, **sogou-zhihu**, **baidu-serp** |
| **技术文档** | docs/文档/api/tutorial | context7, defuddle, firecrawl |
| **时效新闻** | 最新/今天/近期/2025 | last30days, tavily, websearch, **baidu-serp** |
| **通用搜索** | （默认兜底） | **yuanbao**, tavily, open-websearch, websearch, **baidu-serp** |
| **定义解释** | 什么是/what is/定义 | tavily, websearch, defuddle, **baidu-serp** |
| **操作指南** | how to/怎么做/教程 | tavily, context7, defuddle |
| **对比分析** | vs/对比/比较 | tavily, agent-reach, arxiv, **sogou-weixin** |



### 2.3 横切关注点

- **时间敏感度**：`realtime`（今天/刚刚/突发）/ `recent`（最近/近期/2025）/ `evergreen`
- **权威性需求**：`high`（论文/官方/doi）/ `medium` / `low`（评价/口碑/论坛）
- **多语言变体**：自动生成中英双语查询变体，提升召回率

### 2.4 断路器（CircuitBreaker）

每个引擎拥有独立断路器，状态机：`CLOSED → OPEN → HALF_OPEN`

- **CLOSED**：正常工作
- **OPEN**：连续失败超阈值，短路拒绝调用
- **HALF_OPEN**：冷却后放行一次试探，成功则 CLOSED，失败则重新 OPEN
