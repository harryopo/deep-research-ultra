# R7 B 侧 · 人读版（人读版草稿）

> 由 `skeleton.py --audience human` 直出，供 Lead 润色为 report-human.md。
> 全部事实出自同一账本的审计版（report.md）；润色时**不得引入账本没有的数字**。
> 账本规模：8 条证据（4 条已验证），来源域名互斥度 54%（7 域名/13 源），润色后在本节写清可信度结构。

## 30 秒结论
【待写：不超过 3 条最重要判断，每条一句人话】

## Agent 化运维选型
【待写：本维度叙事段——关键发现、矛盾与解读，读者视角】

要点：
- 〔已验证〕AIOps/Agent 化改造首轮失败率偏高，且失败根因多为组织与数据问题而非模型能力：腾讯云开发者社区从业者复盘（2026-07-20，自述走访十余家项目）（引文见审计版）；InfraZen 对 agent 效果的前置约束口径（引文见审计版）。practitioner 提示：6…
- 〔已验证〕厂商宣称的 MTTR 改善数字（75%/5x/50%）与学术 ~40% 基准是两类口径，须分层引用且不可横向比较：InfraZen 对 AWS 预览客户数字的显式声明（引文见审计版）；AiFA Labs 厂商博客单一客户案例口径（引文见审计版）。practitioner 提示：a…
- 〔已验证〕成熟 AI SRE Agent 的产品形态是"治理下运行"而非全自主执行，默认档位是人审批：Microsoft Learn 官方文档（Azure SRE Agent，ms.date 2026-06-18）（引文见审计版）；InfraZen 2026-09 市场横截面（引文见审计版…
- 〔已验证〕人审批触发条件可按操作风险分级落地（高风险操作禁止自动执行），且 AI agent 自身事故已成为独立风险类别：腾讯云社区重构后实操口径（引文见审计版）；RadarFirst 外部舆情监测（2026-10，99 条标题/30 周）（引文见审计版）。practitioner 提示：…
- 〔单源待验证〕AI SRE Agent 选型第一原则是买已持有己方遥测读权限的厂商、而非最强模型：InfraZen 十二款 AI SRE Agent 对比（2026-09）（引文见审计版）；同文 Dynatrace 口径（引文见审计版）。practitioner 提示：InfraZen 是 S…
- 〔单源待验证〕AI SRE Agent 定价普遍不透明：十二款产品中仅 AWS 公开美元单价，Azure 以 AAU 计量且无公开汇率：InfraZen 同文（引文见审计版）；同文 FAQ 补充 Azure AAU 口径（引文见审计版）。practitioner 提示：宿主登记的另一口径"15…
- 〔双源已挂载，待 Lead 交叉裁决〕开源告警/AIOps 组件选型须核验仓库活性：Keep 仓库活跃未归档（12,414 stars，最后 push 2026-09-28，定位"The open-source AIOps and alert management platform"），而 Keptn 核心仓库已归档…
- 〔单源待验证〕AIOps 的多系统聚合口径学术基准约为：检出率 +35%、解题准确率 +25%、MTTR -40%：Research Square 预印本（Shah & Divecha，2025-09-09，DOI 10.21203/rs.3.rs-7383044/v1）（引文见审计版）。pr…

本章来源：
- Twelve AI SRE agents compared. Which ones can you let near production?（https://infrazen.io/blog/ai-sre-agents-compared-2026）
- GitHub API metadata: keephq/keep（https://api.github.com/repos/keephq/keep）
- GitHub API metadata: keptn/keptn (archived)（https://api.github.com/repos/keptn/keptn）
- AIOps 落地失败复盘：多数团队智能化运维踩过的相同坑（https://cloud.tencent.com/developer/article/2712762）
- Reducing Mean Time to Repair (MTTR) with AIOps: An Advanced Approach to IT Operations Management (preprint)（https://www.researchsquare.com/article/rs-7383044/latest）
- How Enterprises Cut MTTR in Half | AiFA Labs (vendor blog)（https://www.aifalabs.com/blog/how-enterprises-cut-mttr-in-half）
- Azure SRE Agent documentation | Microsoft Learn（https://learn.microsoft.com/en-us/azure/sre-agent/）
- When AI Agents Cause Incidents: Who Owns the Risk When Autonomous AI Goes Wrong? | RadarFirst（https://www.radarfirst.com/blog/ai-agent-incidents-risk-responsibility）

## 结论与建议
【待写：分层建议——按角色给行动清单；冲突裁决讲成"口径怎么理解"】

