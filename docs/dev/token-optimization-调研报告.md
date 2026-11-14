# deep-research-ultra Token 优化调研报告

> 调研日期：2026-11-14。来源：4 组 WebSearch（multi-agent 优化 / prompt caching / Anthropic 工程指南 / structured output）+ R4 实测数据。本文件先做调研汇总，再做与 skill 场景的适配分析，最后给出分层方案。

---

## 一、搜索发现汇总

### 1. SMAS 论文（[arXiv:2510.26585](https://arxiv.org/html/2510.26585v2)）

**核心发现**：SupervisorAgent 风格架构——运行时识别并跳过"不会产生新信息"的 agent 调用，降 token **36-39%** 且保持准确率。

**机制**：Supervisor 在运行时判断"这次子 Agent 调用是否会产出新信息"——如果不会，跳过。不是减少子 Agent 数量，而是**减少无效调用的轮次**。

**与 skill 的映射**：deep-research-ultra 的子 Agent 在"引擎 0 结果"或"备选词重试也 0"时仍会用 LLM 推理"下一步怎么办"——这些推理是可以被"预先规则化"跳过的。

### 2. Anthropic 多 Agent 研究系统（[工程帖](https://www.anthropic.com/research/multi-agent-research-system)）

**核心发现**：
- **Token 用量解释 80% 的性能方差**——tokens 不是"花得越多越好"，但确实是最大的性能预测因子
- 子 Agent 各自维护**独立 context window**（成本复合增长——每个子 Agent 从零开始建上下文）
- Lead 接收**过滤/截断的结果**，不接收完整转录
- **多 Agent 系统比 chat 贵 15 倍**

**[Context Engineering 帖](https://www.anthropic.com/research/effective-context-engineering-for-ai-agents) 补充**：
- 维护"最优 token 集合"，不是"越多越好"
- **上下文衰减**（context rot）：上下文越长，模型对关键信息的关注度越低
- 把"稳定的系统提示/工具定义"放在前缀（可被 prompt caching 缓存），动态内容放尾部

### 3. Prompt Caching（[跨厂商对比](https://tokenkarma.app/blog/prompt-caching-cross-provider-savings-2026)）

| 提供商 | cached reads | cache writes | 说明 |
|---|---|---|---|
| Claude | **0.1x**（90% 折扣） | 1.25x | 最优惠 |
| OpenAI | ~0.5x（50% 折扣） | 免费 | |
| Azure | 30-50% 折扣 | | |

**关键**：缓存**稳定不变的 prompt 前缀**（系统提示/工具定义/长文档），动态内容放尾部。

**与 skill 的映射**：7 个子 Agent 共享同一个 SKILL.md（849 行 ≈ 25K tokens）作为系统提示的一部分——**前缀缓存可省 90% 的系统提示读取成本**。但前提是宿主的 Agent 工具能利用 prompt caching（ZCode CLI 自动处理）。

### 4. 多模型路由（[MindStudio](https://www.mindstudio.ai/blog/ai-agent-token-cost-optimization-multi-model-routing)）

**共识**：Frontier model 做规划/编排，cheap model 做子 Agent。token 成本可降 **60-80%**。

**与 skill 的映射**：DRUX_MODEL_RETRIEVER/REVIEWER 环境变量已支持（v6.61），但四轮基准从未设置。

### 5. Structured Output（[Claude docs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs)）

**共识**：子 Agent 返回 JSON schema 约束的紧凑摘要（非自由文本），减少下游解析/重试 token。

**与 skill 的映射**：子 Agent 的回报目前是自由文本（Lead 需要解析"条数/源数/冲突/注入"）——如果改为 JSON schema，Lead 可以机器解析而不需要 LLM 推理。

### 6. [Anthropic "Patterns and problems"（2026-08）](https://www.anthropic.com/engineering/emerging-multiagent-patterns)

提到一个 6.5M token 的单次运行——与我们的 R4 agent-paradigm 维度（4.5M）同一量级。说明**我们的 token 消耗在多 Agent 系统中属于正常范围**，不是异常浪费。

---

## 二、根因分析（结合 R4 实测）

R4 七个子 Agent 共 ~1400 万 subagent tokens。分解：

| 消耗来源 | 占比 | 说明 |
|---|---|---|
| **LLM 推理循环** | ~60% | 每次工具调用之间子 Agent 用 LLM 思考"下一步做什么"——这是大头 |
| **搜索结果处理** | ~20% | 子 Agent 读 research.py JSON 输出 → LLM 筛选证据 → 逐字引文提取 |
| **抓取与存档** | ~10% | WebFetch/curl 抓取 → LLM 判断"这段能不能做引文" |
| **分片落盘** | ~5% | 写 JSON → LLM 生成 schema |
| **任务理解** | ~5% | 子 Agent 初始化时读任务书 |

**关键洞察**：60% 的推理循环中，有相当一部分是"确定性操作之间的 LLM 填充"——比如"执行 research.py 命令 → LLM 思考 → 执行下一条命令 → LLM 思考 → ……"。如果命令已经在派单时预生成，中间的 LLM 思考可以大幅减少。

---

## 三、优化方案（按 SMAS 论文 + Anthropic 指南 + skill 场景适配）

### 层级 1：零改动（配置级，立即可用）

| # | 优化 | 来源 | 预期收益 | 改动量 |
|---|---|---|---|---|
| 1.1 | 设置 DRUX_MODEL_RETRIEVER=轻量档 | 多模型路由 | 子 Agent 成本降 60-80% | 环境变量一行 |
| 1.2 | 利用宿主 prompt caching（7 子 Agent 共享 SKILL.md 前缀） | Prompt caching | 系统提示读取成本降 90% | 零（宿主自动） |

### 层级 2：低改动（skill 层，1-2 天）

| # | 优化 | 来源 | 预期收益 | 改动量 |
|---|---|---|---|---|
| 2.1 | --plan-only 输出可执行命令（子 Agent 不推理"怎么搜"） | 命令预生成 | 检索推理 token 降 70% | 低 |
| 2.2 | 按维度裁剪 facets（trends 不需要 counter，frontier 不需要 fresh） | X-D18 裁剪 | 查询次数降 25-50% | 低 |
| 2.3 | 子 Agent 回报改 JSON schema（Lead 机器解析，不需要 LLM 解析自由文本） | Structured Output | Lead 解析 token 降 50% | 低 |

### 层级 3：中改动（skill 层，3-5 天）

| # | 优化 | 来源 | 预期收益 | 改动量 |
|---|---|---|---|---|
| 3.1 | SMAS 式运行时监督：Lead 在子 Agent 中途检查"是否产出新信息"，不够则提前终止 | SMAS 论文 | 无效轮次降 36-39% | 中 |
| 3.2 | 跨轮缓存共享（同主题 R2 的来源 R4 直接复用） | 缓存 | 同主题检索 token 降 40-60% | 中 |
| 3.3 | ledger_import.py 辅助脚本（子 Agent 只输出中间结果，脚本负责落盘） | 结构化输出 | 落盘 token 降 80% | 中 |
| 3.4 | raw 自动规范化固化（归并后自动去标签写回，verify_quotes 读取时不再重复处理） | 内部优化 | 对账速度提升 | 低 |

### 层级 4：高改动（架构级，1-2 周）

| # | 优化 | 来源 | 预期收益 | 改动量 |
|---|---|---|---|---|
| 4.1 | 按"检测→诊断→修复→验证"四段拆分专业 Agent（替代按子问题拆分） | 多 Agent 分布执行范式 | 每段 Agent 更轻、更专注 | 高 |
| 4.2 | Lead 接收 JSON schema 约束的子 Agent 回报（取代自由文本） | Structured Output | Lead 解析 token 大幅下降 | 中 |
| 4.3 | 引入"上下文预算"概念：每个子 Agent 有 token 上限，超出时强制收敛 | Context engineering | 防止 4.5M token 的极端案例 | 中 |

---

## 四、综合建议：三步走

### 第一步（零改动，立即可用）
设置 `DRUX_MODEL_RETRIEVER` 为轻量档 + 利用宿主 prompt caching。
- 预期：子 Agent 成本降 60-80%，无需改任何代码。

### 第二步（低改动，1-2 天）
--plan-only 输出可执行命令 + facets 裁剪 + 子 Agent JSON 回报。
- 预期：检索/解析 token 再降 50%，总计降 80-90%。

### 第三步（中改动，可选）
SMAS 式运行时监督 + 跨轮缓存 + ledger_import.py。
- 预期：无效轮次降 36-39%，同主题增量调研成本降 40-60%。

### 综合预估
- R4 实测 1400 万 tokens → 优化后 **200-400 万 tokens**（降 70-85%）
- 时间从 1-2 小时 → **30-45 分钟**（LLM 推理减少 → 工具执行占比提高）
- 质量保证：四道闸门（档 A/same_survey/待补档/B9）不减少——省的是"推理开销"不是"取证质量"

---

## 五、不建议做的

| 不建议 | 原因 |
|---|---|
| 减少子 Agent 数量 | 并行扇出是"广度"的保证——X-D18 扇出的增量全靠独立上下文 |
| 跳过校验门 | 引文对账/防伪戳是差异化定位——省这个等于降级为"另一个 GPT Researcher" |
| 用更小上下文窗口跑 Lead | Lead 需要 1M 上下文容纳 7 个子 Agent 回报——拆 Lead 反而更贵 |
| 压缩 SKILL.md 到 500 行以下 | 约束前置（v6.64）是防止"Lead 漏读约束"的架构性方案——省 token 省在子 Agent 而不是省在 SKILL.md |

---

## Sources

- [SMAS: Stop Wasting Your Tokens (arXiv:2510.26585)](https://arxiv.org/html/2510.26585v2)
- [Anthropic: How we built our multi-agent research system](https://www.anthropic.com/research/multi-agent-research-system)
- [Anthropic: Effective context engineering for AI agents](https://www.anthropic.com/research/effective-context-engineering-for-ai-agents)
- [Anthropic: Building multi-agent systems](https://www.anthropic.com/engineering/building-multi-agent-systems)
- [Anthropic: Patterns and problems in emerging multiagent systems](https://www.anthropic.com/engineering/emerging-multiagent-patterns)
- [MindStudio: Multi-Model Routing for Token Cost Optimization](https://www.mindstudio.ai/blog/ai-agent-token-cost-optimization-multi-model-routing)
- [TokenKarma: Prompt Caching Cross-Provider Savings 2026](https://tokenkarma.app/blog/prompt-caching-cross-provider-savings-2026)
- [Claude: Structured outputs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs)
- [Confident AI: LLM Agent Evaluation Metrics 2026](https://www.confident-ai.com/blog/llm-agent-evaluation-complete-guide)
- [Toloka: AI agent evaluation benchmarks](https://toloka.ai/blog/ai-agent-evaluation-benchmarks-frameworks)
