# 50 人运维团队引入 Agent 化运维：选型建议与落地路径（A 侧 · 裸宿主 Baseline）

> **A/B 对比实验的 A 侧**。产出方式：裸宿主（WebSearch ×3 + LLM 直接综合），
> **不使用** deep-research-ultra 管线——模拟"没有调研 skill 时一个 Agent 的默认调研形态"。
> 成本：3 次 WebSearch、约 10 分钟、无引文对账、无反方扇出设计。

## 选型建议

**主推荐（按团队云分布）**：
- 若团队以 **Azure** 为主：Azure SRE Agent（官方口径"automates triage + governed mitigations"，云内最强）。
- **多云/异构环境**：Datadog（监控/链路/日志广度最全，AI SRE 能力按 AI credits 计价，约 6.5 credits/次自治调查）或 Dynatrace（Davis AI 因果根因分析、确定性 RCA 是差异化卖点）。
- **成本敏感的中型团队**：考虑开源栈（Prometheus + OpenTelemetry + Keep/SigNoz/Robusta）减少厂商锁定——行业榜单有开源 AIOps 方向推荐。

**实施要点**（来源：行业分析，2026-10 更新）：
- 15 个被评产品中仅 7 个公开 AI SRE 功能定价——采购前必须询价，预算按 usage（credits/次）而非订阅估。
- 分级自治：Level 1（Assisted，每步人审批）→ Level 2（Supervised，边界内自治）——高风险、不可逆、法律后果类动作必须保留人工审批。
- 先聚焦单场景（告警降噪/事件关联）再扩展，避免大爆炸式部署。

**主要风险**：
- AI 项目失败率高：~85% 的 AI 采用项目在 pilot→production 之间崩溃（行业口径）；BCG 口径 70% 未达预期。
- 头号障碍是数据质量与遗留系统集成；其次是成本、工具复杂度、技能缺口。
- 文化阻力与对 AI 决策的不信任需要 explainability + human-in-the-loop 工作流对冲。

**落地路径**（综合建议）：
1. 数据管道治理先行（Prometheus/OTel 采集标准化）；
2. 单场景试点（告警降噪），度量 MTTR/降噪率；
3. Agent 自治分级引入（先 L1 全审批）；
4. 每季度复盘自治边界（哪些动作可升 L2）。

## 来源（A 侧登记，未逐字核验）

- infrazen.io《AI SRE Agents Compared 2026》（2026-09）
- 《Best AI SRE Tools in 2026》（2026-10，15 产品横评）
- Datadog vs Dynatrace 对比文（2026-10）
- AI adoption failure 分析（2026-10，85% 口径）；BCG 70% 口径
- Selector AI / CIO 的 AIOps hurdles 系列
- RadarFirst/Menlo Security/Airlock Digital 的 agent 治理文（2026-09/10）

## A 侧自评（诚实记录）

- 3 次检索拿到的是**媒体/厂商博客层**信息——无官方文档逐字引文、无独立基准数字；
- 无引文对账：所有"6.5 credits/次""85% 失败率"等数字**未核验原始出处**；
- 无反方扇出设计：失败率是碰巧命中，不是刻意找反方；
- 无口径裁决：Datadog "à la carte" 定价、Dynatrace "causal AI" 均为厂商自述，未标注；
- 结论可用但**不可审计**——每一步"谁说的"回不去原文。
