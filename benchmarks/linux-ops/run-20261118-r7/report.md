# 50 人运维团队 Agent 化运维选型（R7 对比轮 · B 侧）

> **阅读指南**：只关心结论 → 「一页拍板」；需要溯源 → 对应维度的证据 claims（每条挂 [N] 可回源）；审计 → 来源登记表＋引文对账回执。

## 一页拍板
**判断**：50 人团队引入 Agent 化运维的正确姿势不是"买最强 agent"，而是"在己方遥测所在平台启用 agent + 分级自治 + 数据治理先行"。产品形态 2026-09 市场横截面为"治理下运行"：大多数产品默认 rung 0/1（调查/建议档），宣称默认全自主的应存疑 [1][7]。

**推荐**（决策路径）：
1. **选型**：遥测已在 Azure→Azure SRE Agent；已在 Datadog/Dynatrace→平台自带 agent；多云或自建→SigNoz+Keep+Robusta 开源链（避开已归档的 Keptn）[1][2][3]。 ⚠️
2. **预算**：要求书面计量模型（AWS $0.0083/agent-second 是唯一公开价；Azure AAU 无公开汇率）+ 月度花费上限 [1]。
3. **治理**：分级自治引入（先 rung 0/1 全审批）；高风险操作（进程重启/配置修改/服务下线）禁止自动执行、仅推送建议 [4][8]；允许清单动词+爆炸半径上限+月度花费上限+审计落自有日志库上线前定义 [8]。
4. **预期管理**：学术基准 ~40% MTTR 下降（预印本限定语 [5]）；厂商宣称数字只作"宣称值"清单，POC 复测对标（rung-0 回放 20 起历史事故 [1]）。 ⚠️

**主要风险**：①首轮失败率高（单一从业者口径 60%+，根因是组织与数据而非模型 [1][4]）；②定价黑盒导致成本失控（账单随事故数增长 [1]）；③AI agent 自身事件已成独立风险类别（RadarFirst 监测 AI 相关占 28% [8]）；④开源依赖停更（Keptn 实证 [2][3]）。 ⚠️

**下一步**：①数据治理先行（告警质量是 agent 上线前置条件——44% 的 2025 停机始于被学会忽略的告警 [1][4]）；②rung-0 回放 20 起历史事故做 POC 基线；③季度复盘自治边界升级。

## 执行摘要
本轮（R7 B 侧）以 8 条证据、13 来源、4 条 verified（50%）完成选型决策任务。四条主线：**遥测所有权优先于模型能力** [1]；**定价普遍不透明**（12 产品仅 AWS 公开价 [1]）；**开源组件链须核仓库活性**（Keptn 官方归档一手证实 [2][3]）；**厂商宣称与学术基准分层**（~40% MTTR 预印本基准 vs 75%/50% 厂商口径 [5][6]）。治理侧共识：分级自治 + 高风险操作禁自动 + 审批触发按风险分级 [7][8]。适用边界：8 条中 4 条 verified、4 条线索（单源）；引擎层当日基本不可用（3/12 引擎检索有效），全程宿主 WebSearch 补位——摘要级数字（85% 崩溃率、BCG 70%、15 产品 7 个公开定价）未全文核实，一律不挂靠账本；预印本未同行评审已标注。 ⚠️

## Agent 化运维选型

选型决策的四条主线全部有证据支撑。**①遥测所有权优先**：买"已持有己方遥测读权限"的厂商而非最强模型 [1]——50 人团队若遥测已集中在某平台，先试用该平台自带 agent；**②定价黑盒**：12 产品仅 AWS 公开美元价（$0.0083/agent-second），Azure AAU 无公开汇率 [1]——预算前必须要求书面计量模型（agent 账单随事故数增长，是 FinOps 新增运行时成本项）；**③开源组件链要核活性**：Keep 活跃（12,414 stars）而 Keptn 已官方归档（最后 push 2023-12-21）[2][3]——开源栈组件链（SigNoz→Keep→Robusta）不含 Keptn，pushed_at/archived 是硬性检查项；**④厂商口径与学术口径分层**：学术基准 ~40% MTTR（预印本、聚合口径 [5]）vs 厂商宣称 75%/50%/5x（单一客户、未独立核验 [6]）——招标对标只可用作"宣称值"清单并要求 POC 复测（InfraZen 的 rung-0 回放 20 起历史事故是可操作复测法 [1]）。 ⚠️
- ⚠️ 仅作线索：AI SRE Agent 选型第一原则是买已持有己方遥测读权限的厂商、而非最强模型：InfraZen 十二款 AI SRE Agent 对比（2026-09）『Buy the one that already has read access to the signals your incidents are made of. An agent is only as good as what it can query, so the vendor holding your metrics, logs, traces, deploy markers and incident history starts with a structural advantage no model can overcome.』【原文】；同文 Dynatrace 口径『If Dynatrace is your observability platform this is the one to trial; if it is not, the agent's value is bounded by what Dynatrace sees.』【原文】。practitioner 提示：InfraZen 是 SRE 咨询公司，其建议最终导向"先买政策/护栏咨询再买 agent"，立场上有放大咨询含量的动机；但"遥测所有权优先"与 Datadog/New Relic 等厂商文档口径一致（Datadog 段：己方持有 metrics/logs/traces/deploy markers 则 agent 起点即完备）。50 人团队落地含义：若遥测已集中在某平台，先试用该平台自带 agent，避免为 agent 再复制一份数据 [1]（成立范围：（成立范围：样本=1 个全文源（infrazen.io 12-agent 对比，2026-09-01，两段同源引文）; 数据源=webReader全文通道; 年份=2026; dual_source=false; same_underlying_survey=false; facet=fact））（状态 pending，未达 verified 判据）
- ⚠️ 仅作线索：AI SRE Agent 定价普遍不透明：十二款产品中仅 AWS 公开美元单价，Azure 以 AAU 计量且无公开汇率：InfraZen 同文『Only AWS prints a dollar price ($0.0083 per agent-second). Azure meters in Agent Units without a public rate, Datadog bills in AI Credits, PagerDuty bundles "AI Actions" into its plans, and everyone else is bundled or undisclosed.』【原文】；同文 FAQ 补充 Azure AAU 口径『The public pricing page does not print a currency rate per AAU; you get that from an Azure sales quote, and you can cap monthly active-flow spend in the agent settings.』【原文】。practitioner 提示：宿主登记的另一口径"15 产品仅 7 个公开 AI SRE 定价、Datadog AI credits 约 6.5/次自治调查"出自本次未抓取页面，两处数字不可混用；共识是"定价不透明、预算前要求书面计量模型"。agent 账单随事故数增长（FinOps 新增运行时成本项），Azure 月度 AAU cap 与 AWS support credits 是现有仅有的两个封顶机制 [1]（成立范围：（成立范围：样本=1 个全文源（infrazen.io 12-agent 对比，两段同源引文）; 数据源=webReader全文通道; 年份=2026; dual_source=false; same_underlying_survey=false; facet=data））（状态 pending，未达 verified 判据）
- ⚠️ 仅作线索：开源告警/AIOps 组件选型须核验仓库活性：Keep 仓库活跃未归档（12,414 stars，最后 push 2026-09-28，定位"The open-source AIOps and alert management platform"），而 Keptn 核心仓库已归档（archived=true，最后 push 2023-12-21）：GitHub API keephq/keep 元数据『"description": "The open-source AIOps and alert management platform"』与『"stargazers_count": 12414』『"archived": false』【原文】；GitHub API keptn/keptn 元数据『"archived": true』与『"pushed_at": "2023-12-21T11:52:10Z"』【原文】。practitioner 提示：Keptn 已 sunset 得到官方元数据直接证实，开源栈组件链（SigNoz→Keep→Robusta+Grafana OnCall）不应再包含 Keptn 作为持续运营组件；开源依赖停更风险在 2026 有多起先例（MinIO 2026-02 停更，引擎检索佐证），选型时把 pushed_at/archived 列为硬性检查项 [2][3]（成立范围：（成立范围：样本=2 个 GitHub API 官方元数据（keephq/keep、keptn/keptn，抓取日 2026-11-18）; 数据源=webReader全文通道+curl; 年份=2023-2026; dual_source=true; same_underlying_survey=false; facet=data））（状态 pending，未达 verified 判据）
- AIOps/Agent 化改造首轮失败率偏高，且失败根因多为组织与数据问题而非模型能力：腾讯云开发者社区从业者复盘（2026-07-20，自述走访十余家项目）『超过60%的团队第一轮智能化改造都以失败告终』【原文】；InfraZen 对 agent 效果的前置约束口径『an agent that starts from a noisy page starts from noise, and 44% of 2025's outages began with an alert someone had learned to ignore』【原文】。practitioner 提示：60% 是单一从业者非统计样本（十余家项目走访，样本极小且幸存者偏差方向不明），不可与宿主登记的"AI 项目 ~85% pilot→production 崩溃（未复核源）"或"BCG 70% 未达预期"混用；44% 告警忽略口径出自 InfraZen alert-fatigue 专文（本次未抓取原文，经对比文转引）。共同实践教训：接大模型+监控≠提效，AIOps 是运维流程、数据体系、模型适配、权限规范的全方位改造；告警质量与数据治理是 agent 上线前置条件 [1][4]（成立范围：（成立范围：样本=2 个全文源（cloud.tencent.com 失败复盘 2026-07-20 + infrazen.io 2026-09）; 数据源=webReader全文通道; 年份=2026; dual_source=true; same_underlying_survey=false; facet=counter））
- ⚠️ 仅作线索：AIOps 的多系统聚合口径学术基准约为：检出率 +35%、解题准确率 +25%、MTTR -40%：Research Square 预印本（Shah & Divecha，2025-09-09，DOI 10.21203/rs.3.rs-7383044/v1）『Key findings show that AIOps incident detection is increased by 35%, improves problem-solving accuracy by 25%, and reduces MTTR by 40% across multiple services and systems.』【原文】。practitioner 提示：该文是预印本平台（Research Square）发布，未经同行评审，且为聚合口径、非 50 人团队同类环境实测；引用时应标注"预印本、多服务聚合"限定语，作为基准量级参考而非承诺值 [5]（成立范围：（成立范围：样本=1 个学术预印本全文（researchsquare.com rs-7383044）; 数据源=webReader全文通道; 年份=2025; dual_source=false; same_underlying_survey=false; facet=data））（状态 pending，未达 verified 判据）
- 厂商宣称的 MTTR 改善数字（75%/5x/50%）与学术 ~40% 基准是两类口径，须分层引用且不可横向比较：InfraZen 对 AWS 预览客户数字的显式声明『AWS's preview customers reported up to 75% lower MTTR and 94% root-cause accuracy; those are AWS's numbers, not ours.』【原文】；AiFA Labs 厂商博客单一客户案例口径『helping reduce MTTR by up to 50% by eliminating triage time and accelerating root cause identification』【原文】。practitioner 提示：aifalabs 数字来自其自述生命科学单一客户（"Full case study available on request"，未经独立核验），属厂商营销口径；宿主登记的"Ciroos 20x 更快根因"未在本次抓取源中出现，勿挂靠本账本；厂商数字的度量定义、客户选择偏差各不相同，招标对标时只可用作"宣称值"清单并要求 POC 复测（InfraZen 的 rung-0 回放 20 起历史事故是可操作复测法） [1][6]（成立范围：（成立范围：样本=2 个全文源（infrazen.io 2026-09 + aifalabs.com 厂商博客）; 数据源=webReader全文通道; 年份=2026; dual_source=true; same_underlying_survey=false; facet=counter））
- 成熟 AI SRE Agent 的产品形态是"治理下运行"而非全自主执行，默认档位是人审批：Microsoft Learn 官方文档（Azure SRE Agent，ms.date 2026-06-18）『It automates triage, accelerates root cause analysis, and runs governed mitigations across your Azure environment.』【原文】；InfraZen 2026-09 市场横截面『As of 1 September 2026, most products ship at rung 0 or rung 1 by default.』【原文】。practitioner 提示：分级自治四级阶梯（Rung 0 investigate→Rung 1 advised→Rung 2 approved→Rung 3 guardrailed-autonomous）为 InfraZen 提出的私有分级框架，非行业标准词汇；微软官方文档另含"Review and approve mitigations""Audit agent actions"指南条目（TOC 级证据）；任何宣称默认 rung 3 全自主的产品都应存疑（"Nobody sells rung 3 as a checkbox"） [1][7]（成立范围：（成立范围：样本=2 个源（learn.microsoft.com 官方 tier1 + infrazen.io tier3）; 数据源=webReader全文通道; 年份=2026; dual_source=true; same_underlying_survey=false; facet=fact））
- 人审批触发条件可按操作风险分级落地（高风险操作禁止自动执行），且 AI agent 自身事故已成为独立风险类别：腾讯云社区重构后实操口径『针对进程重启、配置修改、服务下线等高风险操作，一律禁止自动执行，仅推送分析报告和建议方案，由运维人工确认后操作。』【原文】；RadarFirst 外部舆情监测（2026-10，99 条标题/30 周）『But AI-related risk accounted for 28%, showing that AI is emerging as a meaningful incident category alongside, rather than replacing, traditional privacy and security risk.』【原文】。practitioner 提示：RadarFirst 的 28% 来自公开新闻标题监测（自述非客户数据），是信号量级而非事故率统计；其责任因果链（Human objective→policy/controls→Agent permissions→AI decision→AI action→outcome）提示 50 人团队上线前需先定义：允许清单动词、爆炸半径上限、月度花费上限、每动作审计落自有日志库；低风险可逆操作（磁盘清理/缓存刷新）可自动执行+留痕，与腾讯云双层风控口径一致 [4][8]（成立范围：（成立范围：样本=2 个全文源（cloud.tencent.com 实操复盘 2026-07 + radarfirst.com 治理博客 2026-10-23）; 数据源=webReader全文通道; 年份=2026; dual_source=true; same_underlying_survey=false; facet=fact））

## 调研方法
**检索窗口**：2026-11-18（R7 对比轮 B 侧，决策型选型任务——首次换形态测泛化）。**A/B 设计**：A 侧=裸宿主（WebSearch×3+直接综合，无管线）；B 侧=skill 管线（同一任务）。**派单**：--plan-only --export-commands 自动树 20 条命令全部触发 v6.131 超长告警（38-45 字）——Lead 按告警精炼 ≤25 字核心词后派单（v6.131② 实战闭环）。**引擎层当日基本不可用**：12 条引擎检索 3 轮重试后仅 3/12 有效（ddg/baidu 间歇限流，R4 同款）→ 宿主 WebSearch 补位 5 条（R6 验证路径）。**架构**：1 子 Agent（输入=5 web.json+3 引擎检索）→ webReader 抓 8 全文（7 全文+2 GitHub API）→ 8 claim/13 source。**纪律实战**：①**对账 18 段全部逐字命中、0 MISS**（『』统一+v6.130 生效——R5/R6 的降级轮次在本轮归零）；②厂商口径 vs 学术口径分层（75%/5x 厂商宣称 vs ~40% 学术预印本，逐条标注）；③Keptn sunset 官方元数据一手证实（archived=true）；④档 A 判据 → **4/8（50%）**。**已知局限**：①单子 Agent 单轮（对比轮精简）；②techcommunity Ignite 2026 博文反爬未入账；③~85%/BCG 70% 等宿主登记数字未全文核实不挂靠账本。
账本事实：claims 8 条（verified 4 / 仅作线索 4 / 来源冲突 0），来源 13 条，独立域名 7 个，来源域名互斥度 54%（7 域名/13 源）。
<!-- 选型调研判定：仓库链接只出现在证据节时，发布门自动豁免六维；出现在一页拍板/执行摘要/结论与建议里则按选型走六维门。要显式指定，可写一行以「选型调研」开头接是或否的声明 -->

## 结论与建议
### 核心结论（对比轮 B 侧）

1. **选型第一原则是遥测所有权**：agent 能查到的信号决定其价值上限——己方遥测在哪家就先用哪家的 agent [1]；自建/多云场景开源链 SigNoz→Keep→Robusta 可行，但 Keptn 已归档（官方元数据 [2][3]）不进链。 ⚠️
2. **定价透明度是采购前置风险**：仅 AWS 公开价、Azure AAU 无公开汇率 [1]——预算模型必须书面化+月度封顶。
3. **效果预期分层**：学术聚合口径 ~40% MTTR（预印本 [5]）是基准量级；厂商 75%/50%/5x 是宣称值 [6]——POC（rung-0 回放 20 起历史事故）是唯一可信对标方式 [1]。 ⚠️
4. **治理形态已收敛**：rung 0/1 默认档+高风险禁自动+审批按风险分级 [1][4][7][8]——"全自主运维"在 2026 市场上不存在默认供货。

### 冲突裁决

- **厂商 MTTR 数字 vs 学术基准**：分层引用不可横向比较（度量定义/客户选择偏差各异 [1][5][6]）。 ⚠️
- **"开源 vs 商业"**：不是二选一——开源栈承担遥测/告警层、商业 agent 在其上（云内场景）[1][2]。 ⚠️
- **A/B 同任务对比**（R7 专属）：见 A/B 对比分析文档。

### 落地建议（按角色）

- **运维团队**：数据治理先行（告警质量前置 [1][4]）；单场景试点（告警降噪）度量 MTTR/降噪率；分级自治引入+季度复盘升级 [1][7]。
- **技术决策者**：采购前书面计量模型+花费上限 [1]；POC 用 rung-0 回放法对标学术基准 [1][5]；开源依赖核 archived/pushed_at [2][3]。 ⚠️
- **安全与合规**：高风险操作禁自动执行清单 [4]；允许清单动词+爆炸半径+审计落自有日志 [8]；跟踪 AI agent 事件类别（28% 信号量级 [8]）。

## 来源

| 编号 | Tier | 标题 | URL |
|------|------|------|-----|
| [1] | 3 | Twelve AI SRE agents compared. Which ones can you let near production? | https://infrazen.io/blog/ai-sre-agents-compared-2026 |
| [2] | 1 | GitHub API metadata: keephq/keep | https://api.github.com/repos/keephq/keep |
| [3] | 1 | GitHub API metadata: keptn/keptn (archived) | https://api.github.com/repos/keptn/keptn |
| [4] | 3 | AIOps 落地失败复盘：多数团队智能化运维踩过的相同坑 | https://cloud.tencent.com/developer/article/2712762 |
| [5] | 2 | Reducing Mean Time to Repair (MTTR) with AIOps: An Advanced Approach to IT Operations Management (preprint) | https://www.researchsquare.com/article/rs-7383044/latest |
| [6] | 3 | How Enterprises Cut MTTR in Half | AiFA Labs (vendor blog) | https://www.aifalabs.com/blog/how-enterprises-cut-mttr-in-half |
| [7] | 1 | Azure SRE Agent documentation | Microsoft Learn | https://learn.microsoft.com/en-us/azure/sre-agent/ |
| [8] | 3 | When AI Agents Cause Incidents: Who Owns the Risk When Autonomous AI Goes Wrong? | RadarFirst | https://www.radarfirst.com/blog/ai-agent-incidents-risk-responsibility |

---
> 本文件由 `skeleton.py` 从证据账本生成，引用编号与来源登记表不可手改。标了"待写"的段落（摘要 / 调研方法 / 结论建议 / 每条冲突的裁决）必须由 Lead 写掉——标记不删净就过不了校验门，骨架也就永远不会被当成报告交付。未验证的 claim 已就地渲染为 ⚠️ 仅作线索，不必逐条改写；但正文引用它们时不得写成结论，校验门会查这处标注。

<!-- drux:validated v=1 body=058261d8e7207fb8 ledger=475d8206f96e6905 claims=8 sources=13 -->
