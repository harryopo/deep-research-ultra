# 四层数据源架构明细（40 源；自 SKILL.md 迁出，v6.111）

> 层次划分、各层引擎清单与适用场景。可用性以 `research.py --probe` 实测为准，> 本清单不构成“全部可用”的承诺。

## 四、四层数据源架构（共 40 个数据源：35 个可搜索，29 个支持 --probe 自检，含 6 个 MCP）

```
┌─────────────────────────────────────────────────────────────────────┐
│  Layer 1: MCP + 学术直连层（16 个引擎）                              │
│  ├── Tavily MCP          AI 搜索 + extract + map + crawl            │
│  ├── Firecrawl MCP       搜索 + scrape + crawl + browser 自动化     │
│  ├── open-websearch MCP  免费无 Key，默认 Bing（2.x schema limit/engines）│
│  ├── Bing MCP（HasData） 结构化 Bing SERP + Copilot/地域（需 HASDATA_API_KEY，免费 1000 credits/月≈100 次）│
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

**降级链**（含断路器；v6.158.32 起**不限次数的源优先，月度限额免费源只做补充排链尾**）：

```
优先级：open-websearch MCP（免费多引擎，不限次数）
   ↓
学术直连（arXiv/OpenAlex/Crossref/PubMed/Europe PMC 等，免费）
   ↓
不限次数的国内/内置源（baidu-serp / sogou-weixin / sogou-zhihu / websearch 等）
   ↓
补充层（按月限额免费，调用前过 quota_guard 闸门，超额硬拦截）：
   yuanbao(约2000次/月) → tavily(1000 credits/月) → firecrawl(1000 credits/月) → bing-hasdata(1000 credits/月≈100次)
   ↓ 断路器 OPEN
降级层：ddgs / baidu-html / bing-html / searxng
```

> 月度额度台账：`python scripts/quota_guard.py`（默认库 `~/.deep-research-ultra/quota_usage.sqlite3`，可用 `DRUX_QUOTA_DB` 重定向）。每次调用**发请求前**预扣，到上限返回拦截、不发网络；`--probe` 也计 1 次起步（Bing MCP 每次 10 credits）。默认上限 1900/2000、950/1000、950/1000、950/1000 留 5% 安全垫，可用 `YUANBAO_MONTHLY_LIMIT` / `TAVILY_MONTHLY_LIMIT` / `FIRECRAWL_MONTHLY_LIMIT` / `HASDATA_MONTHLY_LIMIT`（兼容旧名 `HASDATA_BING_MONTHLY_LIMIT`）覆盖；跨自然月自动从 0 起算。`bing-hasdata` 与 `hasdata_scrape.py` 共用 HasData 桶：Bing MCP 10 credits/次，网页抓取默认 JS 渲染 10、`--no-js` 1、residential 5/15。

---

### 2.2 九类查询-数据源匹配矩阵

| 查询类型 | 关键词特征 | 推荐引擎链 |
|---------|----------|-----------|
| **学术论文** | paper/research/论文/arxiv/doi | arxiv, paper-search, openalex, semantic-scholar, crossref, pubmed, europepmc, **baidu-xueshu** |
| **专利检索** | 专利/patent/知识产权 | epo-ops（需 EPO_OPS_KEY/SECRET）；免 key 替代：tavily/firecrawl 带 --include-domain patents.google.com |
| **Bing 搜索** | bing/必应 | open-websearch（免 key MCP 默认 Bing）→ bing-academic（免 key）→ bing-hasdata（HasData MCP，需 HASDATA_API_KEY，月度限额仅做结构化补充） |
| **开源项目** | github/open source/开源/npm/**skill**/**mcp** | **github-deep-search**, **github-code-search**, **skill-market**（skills.sh/smithery 市场）, **oss-registry**（npm/crates/GitLab）, oss-finder, gitee, open-websearch, tavily |
| **社区口碑** | reddit/评价/口碑/知乎 | agent-reach, last30days, **sogou-zhihu**, **baidu-serp**, tavily |
| **技术文档** | docs/文档/api/tutorial | context7, defuddle, firecrawl |
| **时效新闻** | 最新/今天/近期/2025 | last30days, websearch, **baidu-serp**, tavily |
| **通用搜索** | （默认兜底） | open-websearch, websearch, **baidu-serp**, tavily, yuanbao |
| **定义解释** | 什么是/what is/定义 | websearch, defuddle, **baidu-serp**, tavily |
| **操作指南** | how to/怎么做/教程 | context7, defuddle, tavily |
| **对比分析** | vs/对比/比较 | agent-reach, arxiv, **sogou-weixin**, tavily |



### 2.3 横切关注点

- **时间敏感度**：`realtime`（今天/刚刚/突发）/ `recent`（最近/近期/2025）/ `evergreen`
- **权威性需求**：`high`（论文/官方/doi）/ `medium` / `low`（评价/口碑/论坛）
- **多语言变体**：自动生成中英双语查询变体，提升召回率

### 2.4 断路器（CircuitBreaker）

每个引擎拥有独立断路器，状态机：`CLOSED → OPEN → HALF_OPEN`

- **CLOSED**：正常工作
- **OPEN**：连续失败超阈值，短路拒绝调用
- **HALF_OPEN**：冷却后放行一次试探，成功则 CLOSED，失败则重新 OPEN
