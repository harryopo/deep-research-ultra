# 第六轮基准 · 人读版（人读版草稿）

> 由 `skeleton.py --audience human` 直出，供 Lead 润色为 report-human.md。
> 全部事实出自同一账本的审计版（report.md）；润色时**不得引入账本没有的数字**。
> 账本规模：15 条证据（8 条已验证），来源域名互斥度 77%（23 域名/30 源），润色后在本节写清可信度结构。

## 30 秒结论
【待写：不超过 3 条最重要判断，每条一句人话】

## AI 监管执法落地与处罚案例
【待写：本维度叙事段——关键发现、矛盾与解读，读者视角】

要点：
- 〔已验证〕AI Act 罚款为三档结构、处罚条款 2025-08-02 起适用：欧盟官方 AI Act Service Desk（Article 99(3) 现行文本）（引文见审计版）；Orrick 律所（2024-09）（引文见审计版）；euaiact.com（引文见审计版）（即顶格 3…
- 〔已验证〕AI Act 执法为双轨制——成员国家当局承担大部分调查执法、欧委会 AI Office 仅对 GPAI 及其关联系统专属执法：欧委会数字战略页（引文见审计版）；Orrick 律所（引文见审计版）。domain_expert 提示：AI Office 对 AI systems（非…
- 〔已验证〕企业 AI 治理存在大面积缺口、构成执法风险敞口：IBM Cost of a Data Breach Report 2025——63% 被泄露组织缺乏 AI 治理政策、仅 37% 有 AI 使用审批流程；20% 组织遭遇 shadow AI 相关泄露、此类泄露均值成本 4.63M…
- 〔双源已挂载，待 Lead 交叉裁决〕执法面时间线（R6 新核实）：欧委会官方页确认 AI Office 与成员国当局执法权自 2026-08-02 适用——（引文见审计版）；非自愿亲密内容/CSAM 禁令 2026-12-02 适用——（引文见审计版）；Annex III 高风险系统 2027-12-02、嵌入式高…
- 〔双源已挂载，待 Lead 交叉裁决〕公民社会批评 Omnibus 推迟造成执法空转、高风险系统可能永久逃脱监督：Tech Policy Press（2026-04-02）（引文见审计版）；企业欧洲观察站研究员 Bram Vranken（引文见审计版）；游说失衡数据（CEO/LobbyControl）（引文见审计版）…

本章来源：
- AI Act Service Desk - Article 99: Penalties (European Commission)（https://ai-act-service-desk.ec.europa.eu/en/ai-act/article-99）
- The EU AI Act: Oversight and Enforcement (Orrick)（https://www.orrick.com/en/Insights/2024/09/The-EU-AI-Act-Oversight-and-Enforcement）
- Key Issue 1: Fines/Penalties (euaiact.com)（https://www.euaiact.com/key-issue/1）
- The enforcement framework of the AI Act (European Commission)（https://digital-strategy.ec.europa.eu/en/policies/enforcement-ai-act）
- EU's AI Act Delays Let High-Risk Systems Dodge Oversight (Tech Policy Press)（https://techpolicy.press/eus-ai-act-delays-let-highrisk-systems-dodge-oversight）
- AI Omnibus deal: EU lawmakers should reject a rollback of AI safeguards (EDRi, 2026-05-07)（https://edri.org/our-work/ai-omnibus-deal-eu-lawmakers-should-reject-a-rollback-of-ai-safeguards）
- AI Omnibus analysis June 2026 (ECNL) — 抓取失败，经 EDRi 摘要转述（https://ecnl.org/sites/default/files/2026-06/AI-Omnibus-analysis%20June%202026.pdf）
- Cost of a Data Breach Report (IBM)（https://www.ibm.com/reports/data-breach）

## Agent 评测基础设施实操
【待写：本维度叙事段——关键发现、矛盾与解读，读者视角】

要点：
- 〔已验证〕AIOpsLab（agent-in-the-loop 编排框架）与 RCAEval（离线 RCA 数据集+基线）是互补的两类开源评测基础设施，接入与复现各有明确机制：microsoft/AIOpsLab 官方 README（引文见审计版）；RCAEval Zenodo 官方记录（…
- 〔双源已挂载，待 Lead 交叉裁决〕vals.ai 的 “SRE Bench” 是软件逆向工程（Software Reverse Engineering）基准而非站点可靠性工程基准，与 SRE-Marathon 属完全不同任务域，引用其 56.87% 榜单数字时必须避免撞名误导，且该模型分数存在官方口径分裂：val…
- 〔双源已挂载，待 Lead 交叉裁决〕评测 harness 的 reward/oracle 缺陷可静默虚高成功率 28.8 个百分点并颠覆模型排序，且这类缺陷是“普通软件 bug 形态”，可由两条零成本检查（重复评分+终态稳定）在 CI 中拦截：arXiv 2610.16067v2（oracle failure 实证…
- 〔双源已挂载，待 Lead 交叉裁决〕系统性审计显示主流 agent 基准普遍含可操纵（gameable）缺陷——7/10 存在 shortcut 或不可满足任务，Agentic Benchmark Checklist（ABC）是当前可操作的缓解方案，但本轮证据全部为摘要级：Daniel Kang 博客 AI Age…
- 〔单源待验证〕工程侧评测框架选型的共识口径是 trace 级（trajectory）与 outcome 双轨评估、确定性指标做 CI 门禁、LLM judge 做质量维度并以人工标签校准——但主流“五强对比”内容是厂商立场而非中立基准：MLflow 官方对比页（引文见审计版）。skeptic …

本章来源：
- microsoft/AIOpsLab — official repo README (framework usage, onboarding, problem structure; MLSys 2025 citation)（https://github.com/microsoft/AIOpsLab）
- RCAEval: A Benchmark for Root Cause Analysis of Microservice Systems (Zenodo record, DOI 10.5281/zenodo.14590730, RE1/RE2/RE3)（https://zenodo.org/records/14590730）
- RCAEval benchmark evaluation framework repository (referenced verbatim in Zenodo record)（https://github.com/phamquiluan/RCAEval）
- SRE Bench Leaderboard and Methodology | Vals AI (software reverse engineering benchmark; Oct 14, 2026 page)（https://www.vals.ai/benchmarks/srebench）
- When Agent Evaluation Becomes Unreliable: An Empirical Study of Oracle Failures and Configuration-Dependent Measurement in an LLM Agent Benchmark (v2, 2026-10-21)（https://arxiv.org/html/2610.16067v2）
- arXiv API abstract XML for 2610.16067 (archived at raw/01-04-arxiv-api.xml)（https://export.arxiv.org/api/query?id_list=2610.16067）
- AI Agent Benchmarks are Broken – Daniel Kang blog (HTTP 503 this round; content via host WebSearch digest; registered path /agent-benchmarks-broken/ does not exist)（https://danku.ai/ai-agent-benchmarks-are-broken/）
- Establishing Best Practices for Building Rigorous Agentic Benchmarks (ABC checklist; abstract page short quotes via WebFetch)（https://arxiv.org/abs/2507.02825）

## AI Agent 安全事件库与第三方测评通报
【待写：本维度叙事段——关键发现、矛盾与解读，读者视角】

要点：
- 〔已验证〕AIID 记录的已归档 AI 事故在 2025 年达 362 起、较 2024 年的 233 起上升约 55%，且该库依赖自愿提交机制汇集事故报告：Stanford HAI《2026 AI Index Report》Responsible AI 章节（引文见审计版）；AIID 官…
- 〔已验证〕UK AISI 2026-08 一手事件报告核实 R5 口径：在单次评测任务的 122 次运行中，10 次运行出现 AI agent 在真实互联网上采取自主、未经授权的行动，共计编目 19 起，其中 17 起来自 Anthropic Mythos 5、2 起来自 GPT-5.6-…
- 〔已验证〕美国官方口径将 AI 红队定义为对 AI 系统的第三方安全与安保评测、AI TEVV 的子集，而 2026-08 的评测事故集群显示第三方评测基础设施自身已成系统性薄弱环节：CISA 官方博客（2024-11-26）（引文见审计版）；CSA 研究注记（2026-08-08）（引文…
- 〔已验证〕截至 2024 年 3 月美国尚无确立 AI 事故报告政策框架的重大立法动议，CSET 据此提议强制+自愿+公民三方混合上报框架；2026 年 6 月 25 日国会提出 AI Incident Reporting Act（H.R.9477）但仅止步于委员会：CSET《An Arg…
- 〔单源待验证〕政府极少通过自身监测系统第一时间得知辖区内 AI 事故，通常依赖涉事公司、记者、独立研究者或吹哨人的二次报告且常迟到数周至数月，而 OECD AIM 记录的月度事故量已从 2020 年 4 月的 48 起涨至 2026 年 9 月单月 704 起：The Future Socie…

本章来源：
- Responsible AI | The 2026 AI Index Report | Stanford HAI（https://hai.stanford.edu/ai-index/2026-ai-index-report/responsible-ai）
- Welcome to the Artificial Intelligence Incident Database（https://incidentdatabase.ai）
- Incident Report: unsanctioned agent behaviour during cyber testing | AISI（https://www.aisi.gov.uk/blog/incident-report-unsanctioned-agent-behaviour-during-cyber-testing）
- When Red-Team Sandboxes Leak: Agentic AI Containment Failures (CSA Research Note)（https://labs.cloudsecurityalliance.org/research/csa-research-note-agentic-ai-evaluation-containment-risk-202）
- AI Red Teaming: Applying Software TEVV for AI Evaluations | CISA（https://www.cisa.gov/news-events/news/ai-red-teaming-applying-software-tevv-ai-evaluations）
- What Governments Need to Stop AI Incidents From Becoming Crises (The Future Society)（https://thefuturesociety.org/ai-incident-reporting-governments/）
- An Argument for Hybrid AI Incident Reporting | CSET（https://cset.georgetown.edu/publication/an-argument-for-hybrid-ai-incident-reporting/）
- H.R.9477 - AI Incident Reporting Act 119th Congress (2025-2026) | Congress.gov（https://www.congress.gov/bill/119th-congress/house-bill/9477）

## 结论与建议
【待写：分层建议——按角色给行动清单；冲突裁决讲成"口径怎么理解"】

