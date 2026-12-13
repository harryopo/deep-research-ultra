# 主流调研 skill/agent 能力矩阵（R7 对比轮 · 竞品调研）

> 2026-11-18 检索核实（WebSearch ×4，来源见文末）。定位：deep-research-ultra 与主流方案的差异化对照，诚实记录双方强项。

## 主流方案清单

| 方案 | 形态 | 一句话定位 |
|---|---|---|
| OpenAI Deep Research | 闭源产品 | 精度与严谨取向（5-30 分钟/次，多步推理，引用严谨） |
| Gemini Deep Research | 闭源产品 | 速度与易用取向（Google grounding、计划可控、多模态） |
| GPT Researcher | 开源（assafelovic） | 最活跃的开源 deep research agent，速度/成本优化 |
| STORM | 开源（Stanford） | 学术综述形态（维基式多视角提问） |
| DeerFlow | 开源 | 四方对比文中的主要竞争者之一 |
| Local Deep Research | 开源（LearningCircuit） | 全本地/自托管首选 |
| Open Deep Research | 开源（LangChain/HF） | 极简可配置（BYO 模型/搜索/MCP） |
| **deep-research-ultra** | **skill（本仓库）** | 确定性闸门 + 反方扇出 + 双版报告 |

## 能力矩阵（逐维度）

| 维度 | OpenAI DR | Gemini DR | GPT Researcher | deep-research-ultra |
|---|---|---|---|---|
| 引文逐字对账（确定性闸门） | ❌（模型自觉） | ❌ | ❌（自报引用精度 85.36%/召回 90.82%，无机械门） | **✅ verify_quotes 逐字对账 + --demote 降级留痕** |
| 引用幻觉防护 | 部分（依赖模型） | 部分 | 部分 | **✅ 『』承诺=必须命中原文，否则拦停** |
| 反方证据扇出 | ❌（单线深度） | ❌ | ❌（"rigid pipelines"被评批评） | **✅ X-D18 counter/data/fresh 分类型查询** |
| 口径冲突裁决 | ❌ | ❌ | ❌ | **✅ conflict 登记 + Lead 裁决（AI Act 时间线四轮修正实证）** |
| 双版报告（审计+人读） | ❌ | ❌ | ❌ | **✅ 审计版（编号+逐字引文+scope+盖章）+ 人读版** |
| 报告防伪戳 | ❌ | ❌ | ❌ | ✅ drux:validated 指纹戳 |
| 多引擎降级链 | 封闭 | 封闭 | Tavily 等配置化 | ✅ 36 数据源四层 + 宿主 WebSearch 补位（R6 实证） |
| 离线/本地能力 | ❌ | ❌ | 部分 | 部分（引擎层本地 HTTP + MCP） |
| 检索深度/广度 | **✅ 最强**（5-30 分钟多步） | ✅ 快而广 | ✅ 并行子查询 | 中（3-8 子问题 × 3-5 facets，受引擎/预算约束） |
| 多模态 | 部分 | **✅ 最强** | ❌ | ❌ |
| 速度 | 慢（5-30 分钟） | 快 | **✅ 快**（并行优化） | 中（10-60 分钟，取决于轮次规模） |
| 模型绑定 | OpenAI | Gemini | OpenAI/兼容 | 任意（Claude/GLM 等宿主均可） |
| API key 依赖 | 必须 | 必须 | 必须（LLM+搜索） | 可零 key（免费引擎） |

## 竞品评测基准参照

- **DeepResearch Bench**：Gemini-2.5-Pro DR 最高（48.88），~111 有效引用/任务；GPT Researcher 为对照基线而非头部
- **DEER benchmark**（2026-02 arXiv）：事实准确性与报告质量评测，GPT Researcher 为对比模型
- 学术批评（Caesar 等 steerable deep-research 论文）：gpt-researcher 类刚性管线"优化检索精度而非自适应搜索"

## deep-research-ultra 的差异化定位（诚实版）

**强项**（竞品没有的）：
1. **引文可审计性**——逐字对账门让"引用幻觉"在机械层面不可能混进报告；竞品的引用精度靠模型自觉（自报数字），无第三方可复现的对账机制
2. **反方证据设计**——counter 类扇出命中"主查询永远搜不到的失败审计与口径冲突"（R4-R6 三轮实证：41.3/100、85% 失败率、逃逸事故均来自 counter 类）
3. **口径裁决留痕**——跨轮冲突（AI Act 日期三轮修正）有登记与裁决链，不是"哪边声音大信哪边"
4. **零 API key 可跑**——免费引擎层 + 降级链，成本模型与竞品（强绑定付费 API）不同

**诚实承认的弱项**：
1. **检索深度不如 OpenAI DR**——多步推理与跨站追踪能力受宿主模型与预算约束
2. **无多模态**——竞品（Gemini）的图像/音频整合完全没有
3. **速度不是卖点**——管线纪律（对账/裁决/盖章）以时间为代价；gpt-researcher 的并行速度优化是另一极端
4. **单机单会话**——无竞品大厂的分布式检索基础设施

## 结论

deep-research-ultra 的定位不是"更好的 OpenAI Deep Research"，而是**可审计的调研管线**：当调研结论要进入决策链（采购/合规/架构）时，逐字对账+口径裁决+反方扇出是刚需；当调研只是"快速了解一个领域"时，竞品的速度优势是真实的。A/B 实测（baseline-report.md vs skill 产出）验证这一差距。

## 来源

- [gpt-researcher GitHub](https://github.com/assafelovic/gpt-researcher)
- [GPT Researcher vs Local Deep Research vs STORM vs DeerFlow](https://menuagentic.com/blogs/gpt-researcher-vs-local-deep-research-vs-storm-vs-deerflow)（2026-10）
- [DeepResearch Bench](https://deepresearch-bench.github.io)
- gpt-researcher [Research Evaluation framework](https://gitsummarize.com/assafelovic/gpt-researcher?doc=research-evaluation)（自报 85.36%/90.82%）
- OpenAI vs Gemini DR 对比（GeeksforGeeks 2025-07 等多方）
- DEER benchmark（arXiv 2026-02）
