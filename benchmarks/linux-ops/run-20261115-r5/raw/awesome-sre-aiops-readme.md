# SRE / AIOps / 智能运维开源项目完全汇总

> 整理时间：2026年7月  
> 本文档汇总了国内外各大互联网公司及开源社区在SRE智能体、AIOps、AI原生监控、自动化运维等领域的主流开源项目，涵盖项目地址、核心特点、优缺点及适用场景。

---

## 目录

- [一、SRE 智能体（SRE Agent）](#一sre-智能体sre-agent)
- [二、AIOps 平台](#二aiops-平台)
- [三、监控与可观测性](#三监控与可观测性)
- [四、自动化运维与运维平台](#四自动化运维与运维平台)
- [五、多智能体框架](#五多智能体框架)
- [六、研究与基准测试](#六研究与基准测试)
- [七、专项智能体](#七专项智能体)
- [八、资源汇总](#八资源汇总)
- [快速选型指南](#快速选型指南)
- [备注](#备注)

---

## 一、SRE 智能体（SRE Agent）

| 项目名称 | 公司/来源 | 项目地址 | 定位 | 核心功能 | 优点 | 缺点 | 适用场景 |
|---------|---------|---------|------|---------|------|------|---------|
| **HolmesGPT** | Robusta.Dev / CNCF | [robusta-dev/holmesgpt](https://github.com/robusta-dev/holmesgpt) | CNCF沙箱SRE智能体 | 多数据源（Prometheus/K8s/AWS），Operator Mode主动巡检与自动修复 | CNCF背书，生态完善，7×24巡检，降低MTTR | 配置较复杂，需K8s运维基础 | 快速集成AI到现有监控体系 |
| **OpenSRE** | Tracer Cloud | [Tracer-Cloud/opensre](https://github.com/Tracer-Cloud/opensre) | 结构化工单AI分析平台 | AI分析输出JSON工单，对接PagerDuty/Jira，LangGraph编排 | 严格工单化流程，无缝对接工单系统，Apache 2.0 | 灵活性较低，需适配现有流程 | 需要严格流程管控和审计 |
| **IncidentFox** | IncidentFox社区 | [incidentfox/incidentfox](https://github.com/incidentfox/incidentfox) | 开源AI SRE平台 | Slack自动响应告警、根因分析，多智能体协作，持续学习 | 开箱即用，ChatOps友好，多智能体协作 | 对聊天工具依赖较强 | 以ChatOps为交互界面的团队 |
| **Ongrid** | Ongrid社区 | [ongridio/ongrid](https://github.com/ongridio/ongrid) | 开源运维AI Agent | 协调器+专家子Agent双层架构，零入站端口，浏览器SSH，内置全栈可观测性 | 完全开源自托管，零入站端口安全风险低，支持多IM（飞书/钉钉/Slack），任意LLM模型 | 项目较新，依赖LLM API Key | 追求安全优先的ChatOps闭环 |
| **Nightwatch (ninoxAI)** | alicezyuan社区 | [alicezyuan/nightwatch](https://github.com/alicezyuan/nightwatch) | 只读AI SRE层 | AI Agent自动调查根因，告警风暴聚合成单个事件，全程只读不碰生产 | 只读模式安全可控，专注告警降噪和根因分析，Apache 2.0 | 项目较新（2026.6创建），原始ninoxAI组织已删除，现由alicezyuan维护 | 告警风暴严重，需AI辅助根因分析 |
| **SRE-Copilot** | 字节跳动 | ❌ 未开源 | 多场景智能运维框架 | Multi-Agent协作与动态编排，计划/记忆/反思/推理/ReAct能力 | 抖音/头条生产验证，架构先进 | 未开源，仅有技术分享 | 技术参考与架构学习 |
| **Versus Incident** | VersusControl | [VersusControl/versus-incident](https://github.com/VersusControl/versus-incident) | 自托管AI SRE Agent | 自动学习系统"正常"模式，只对全新或意外问题创建告警 | 无需维护大量告警规则，自托管 | 项目较新，社区规模有限 | 希望减少告警规则维护量的团队 |

## 二、AIOps 平台

| 项目名称 | 公司/来源 | 项目地址 | 定位 | 核心功能 | 优点 | 缺点 | 适用场景 |
|---------|---------|---------|------|---------|------|------|---------|
| **SREWorks** | 阿里巴巴 | [alibaba/sreworks](https://github.com/alibaba/sreworks) | 云原生数智运维平台 | 应用与资源管理、运维开发，覆盖交付/监测/管理/控制/运营全链路 | 阿里生产验证近十年，云原生友好，社区活跃 | 偏向大数据运维，部署较复杂 | 云原生环境规模化运维 |
| **VeAIOps** | 火山引擎 | [volcengine/veaiops](https://github.com/volcengine/veaiops) | AIOps套件 | ChatOps 7×24值班副驾，智能阈值ML驱动自动推荐校准 | 企业级质量，ChatOps+智能阈值双核心，Helm一键部署 | 依赖MongoDB，偏向火山引擎用户 | 希望快速搭建AIOps能力的团队 |
| **ITOps Agent Platform** | 社区（qinshihu） | [qinshihu/itops-agent-platform](https://github.com/qinshihu/itops-agent-platform) | 多Agent自动化平台 | 可视化工作流编排，告警→诊断→决策→执行→验证全链路AI闭环 | 全链路闭环，国内唯一工程化落地，Docker一键部署 | 社区较新，商业用途受限（MPL-2.0） | 希望实现告警自动修复闭环的团队 |
| **Keep** | KeepHQ | [keephq/keep](https://github.com/keephq/keep) | 开源AIOps告警管理平台 | 告警去重/富化/过滤/关联，50+集成，Workflow自动化，AI告警关联 | 集成生态丰富（50+ providers），支持多种AI后端 | 偏重告警管理，根因分析较弱 | 多监控工具并存，需统一告警管理 |
| **AIOps-Platform** | YunlongChen | [YunlongChen/aiops](https://github.com/YunlongChen/aiops) | 智能运维平台参考架构 | Prometheus+Grafana+Alertmanager+ELK+AI异常检测+Ansible自愈 | 完整技术栈整合，模块化架构 | 活跃度一般，更像参考架构 | 学习AIOps架构设计、POC验证 |
| **CloudScope** | 华为 | ❌ 未开源 | 智能运维平台 | 三曲线异常检测、多维告警联动决策、自愈系统 | 华为云生产验证，确定性运维理念 | 未开源 | 技术参考 |

## 三、监控与可观测性

| 项目名称 | 公司/来源 | 项目地址 | 定位 | 核心功能 | 优点 | 缺点 | 适用场景 |
|---------|---------|---------|------|---------|------|------|---------|
| **Apache HertzBeat** | Apache | [apache/hertzbeat](https://github.com/apache/hertzbeat) | Apache顶级可观测性系统 | 统一指标+日志采集，无Agent架构，MCP Server，多渠道告警分发 | Apache顶级项目，无Agent设计，高性能集群 | AI能力尚在发展中，日志功能较新 | 统一可观测性平台建设 |
| **Argus** | precious112 | [precious112/Argus](https://github.com/precious112/Argus) | AI原生可观测性平台 | 对话替代仪表板，ReAct循环自主调查，18+工具，人机回环 | 自然语言交互，LLM无关，Token预算管理 | 新兴项目，生产验证有限 | 追求极简自然语言交互的故障排查 |
| **Databuff** | Databuff Labs | [databufflabs/databuff](https://github.com/databufflabs/databuff) | 国产开源AI原生OTel APM | LLM直接查询Trace/指标/拓扑/告警，多智能体协同，MCP双向开放 | 国产开源中文完善，5分钟部署，三组件架构 | eBPF APM在Roadmap，社区规模小 | 从商业APM迁移到开源方案 |
| **Coroot** | Coroot社区 | [coroot/coroot](https://github.com/coroot/coroot) | 开源可观测性与APM | 整合Metrics/Logs/Traces/Profiling，SLO告警，预置仪表板 | 全栈可观测，AI根因分析，轻量级 | 社区规模中等，定制化能力有限 | 中小团队快速搭建可观测性 |
| **HoloInsight** | 蚂蚁集团 | [traas-stack/holoinsight](https://github.com/traas-stack/holoinsight) | 智能可观测平台 | Metrics/Logs/Traces统一可观测，与TRaaS技术风险体系结合 | 近十年生产验证，支持故障自愈 | 社区活跃度一般，文档以英文为主 | 统一可观测性+故障自愈 |
| **夜莺 (Nightingale)** | 滴滴 | [didi/nightingale](https://github.com/didi/nightingale) | 企业级监控解决方案 | 云原生监控，兼顾裸金属，小到几台大到数十万规模 | 企业级完成度，高可用架构，社区活跃 | 偏向监控，AI能力需额外集成 | 企业级监控系统建设 |
| **HUATUO** | 滴滴 | [ccfos/huatuo](https://github.com/ccfos/huatuo) | 云原生OS可观测性 | 操作系统内核级深度观测，基于eBPF技术 | 内核级深度可观测，CCF孵化，滴滴生产验证 | 偏向底层可观测性 | 需要深度内核可观测性 |
| **Open-Falcon** | 小米 | [open-falcon/falcon-plus](https://github.com/open-falcon/falcon-plus) | 互联网企业级监控 | 实时预警、数据分析 | 200+公司、5000+开发者参与，社区成熟 | 偏向传统监控，AI能力需额外集成 | 企业级监控系统建设 |
| **织云 Metis** | 腾讯 | [Tencent/Metis](https://github.com/Tencent/Metis) | 智能运维学件平台 | 无阈值智能监控，AI算法运维数据决策分析 | 腾讯海量业务训练，首个开源AIOps学件 | 开源范围有限（主要无阈值监控模块） | 需要智能异常检测、不想维护阈值 |

## 四、自动化运维与运维平台

| 项目名称 | 公司/来源 | 项目地址 | 定位 | 核心功能 | 优点 | 缺点 | 适用场景 |
|---------|---------|---------|------|---------|------|------|---------|
| **bk-lite (BlueKing Lite)** | 腾讯 | [TencentBlueKing/bk-lite](https://github.com/TencentBlueKing/bk-lite) | 轻量级AI原生运维平台 | OpsPilot AI底座（RAG+LLM），MCP+LangChain双栈，LangGraph工作流，CMDB/监控/告警/日志中心 | 轻量化部署，AI原生深度集成，渐进式体验，MCP协议兼容 | 项目较新，社区规模与老蓝鲸有差距 | 中小规模团队（50-5000台），快速落地AIOps |

| **OpenOcta（八爪鱼）** | OpenOcta社区 | [openocta/openocta](https://github.com/openocta/openocta) | 企业级运维智能体 | 统一接入监控/日志/CMDB/工单，预设6类专家角色，告警统一Hook接入 | 中文生态完善，单一二进制极简部署，数据安全三重防护 | 依赖Anthropic API Key，社区规模较小 | 中小企业私有化、国央企国产化替代 |
| **BianQue（扁鹊）** | 百度 | [benchen4395/BianQue_Assistant](https://github.com/benchen4395/BianQue_Assistant) | 运维AI框架 | 告警分析/智能巡检/变更守护三大场景，Skill可描述扩展，反馈驱动优化 | 技能可扩展性强，覆盖核心场景 | 项目较新，依赖LLM API | 用AI替代重复性运维分析工作 |

## 五、多智能体框架

| 项目名称 | 公司/来源 | 项目地址 | 定位 | 核心功能 | 优点 | 缺点 | 适用场景 |
|---------|---------|---------|------|---------|------|------|---------|
| **OpenDerisk** | 蚂蚁集团 | [derisk-ai/OpenDerisk](https://github.com/derisk-ai/OpenDerisk) | 多智能体框架（ICSE 2026） | 可插拔推理引擎与知识引擎，多智能体协作解决复杂问题 | 企业级验证（蚂蚁生产环境），学术论文背书，高度可定制 | 上手门槛较高，文档以英文为主 | 深度定制多智能体系统的大型企业 |
| **SentinelCloud** | Code-with-ME-Rohit | [Code-with-ME-Rohit/sentinelcloud](https://github.com/Code-with-ME-Rohit/sentinelcloud) | 闭环多智能体系统 | 观测→诊断→辩论→决策→行动→验证→学习全流程，引入"反对派"辩论 | 严谨决策流程，防幻觉机制，完整闭环 | 架构复杂，部署维护成本高 | 对决策准确性要求极高的关键业务 |
| **Orrery** | BAHALLA | [BAHALLA/orrery](https://github.com/BAHALLA/orrery) | DevOps/SRE智能体平台 | 基于Google ADK，根协调器+专家智能体架构，人机回环确认机制 | 安全审计完善，人机回环，架构清晰 | 项目较新，社区规模有限 | 需严格安全审核与操作留痕的生产环境 |
| **Kagent** | CNCF Sandbox | [kagent.dev](https://kagent.dev) | Kubernetes原生AI运维框架 | 将AI Agent作为K8s一等资源，通过MCP协议规划执行运维任务 | CNCF沙箱项目，K8s原生，MCP协议支持 | 需注意LLM直接运维管理的潜在风险 | Kubernetes环境AI运维集成 |

## 六、研究与基准测试

| 项目名称 | 公司/来源 | 项目地址 | 定位 | 核心功能 | 优点 | 缺点 | 适用场景 |
|---------|---------|---------|------|---------|------|------|---------|
| **AIOpsLab** | 微软/UC伯克利等 | [xlab-uiuc/AIOpsLab](https://github.com/xlab-uiuc/AIOpsLab) | 综合性AI Agent研发评估框架 | 可部署环境、注入故障、生成负载以模拟真实场景，标准化评估 | 顶尖机构联合，标准化评估体系 | 非直接运维工具，需二次开发 | 研发和评估AIOps Agent |
| **ITBench** | IBM等 | [itbench-hub/ITBench](https://github.com/itbench-hub/ITBench) | AI Agent基准测试框架 | K8s环境复现真实事故，衡量Agent在IT自动化任务中的表现 | IBM发起，聚焦真实IT任务基准 | 非直接运维工具 | 开发测试AI Agent性能 |
| **RCAEval** | phamquiluan | [phamquiluan/RCAEval](https://github.com/phamquiluan/RCAEval) | 根因分析基准测试 | 9个数据集、735个真实故障、15个可复现基线方法 | 专注RCA，数据集丰富 | 非直接运维工具 | 根因分析算法研究与评估 |

## 七、专项智能体

| 项目名称 | 公司/来源 | 项目地址 | 定位 | 核心功能 | 优点 | 缺点 | 适用场景 |
|---------|---------|---------|------|---------|------|------|---------|
| **NeuroScale Agents** | sodiq-code | [sodiq-code/neuroscale-agents-v2](https://github.com/sodiq-code/neuroscale-agents-v2) | GitLab原生自治SRE | 异常检测→根因发现→开启MR 60秒内完成，Gemini 2.0驱动，MCP修复 | GitLab原生，响应极快，端到端闭环 | 依赖Gemini API | CI/CD流水线智能运维 |
| **Nightingale (SRE Agent)** | kavyabhand | [kavyabhand/Nightingale](https://github.com/kavyabhand/Nightingale) | CI/CD自主SRE Agent | 监控CI/CD流水线，利用Gemini 3推理能力自动修复故障 | 聚焦CI/CD，Gemini 3驱动 | 依赖Gemini API | CI/CD流水线故障自动修复 |
| **Autonomous AI SRE Agent** | Mrgig7 | [Mrgig7/Autonomous-Al-powered-SRE-Agent](https://github.com/Mrgig7/Autonomous-Al-powered-SRE-Agent) | CI/CD智能运维 | 监控5种主流CI/CD平台，自动故障检测、根因分析、生成代码修复 | 支持5种CI/CD平台，自动生成修复代码 | 项目较新 | 多云CI/CD平台运维 |
| **Aegis (SRE Guardian)** | monsiu | [monsiu/Autonomous-SRE-Self-Healing-Cloud-Guardian](https://github.com/monsiu/Autonomous-SRE-Self-Healing-Cloud-Guardian) | 自主事故响应系统 | 监控/诊断/修复三Agent协同，通过SSH执行自动化修复 | 三Agent协同，自愈闭环 | 需SSH权限，安全需谨慎评估 | 需要自动化自愈能力的云环境 |
| **SRE-agent (K8s)** | martinimarcello00 | [martinimarcello00/SRE-agent](https://github.com/martinimarcello00/SRE-agent) | K8s根因分析 | 多智能体并行执行根因分析，"分而治之"策略 | K8s专精，并行分析效率高 | 针对性较强，通用性有限 | Kubernetes环境根因分析 |
| **SRE-agent (CLI)** | fuzzylabs | [fuzzylabs/sre-agent](https://github.com/fuzzylabs/sre-agent) | CLI运维助手 | 监控CloudWatch日志，诊断后发送Slack报告 | CLI轻量，AWS CloudWatch原生 | 仅支持AWS CloudWatch | AWS环境日志监控告警 |
| **Cloud SRE Agent** | avivl | [avivl/cloud-sre-agent](https://github.com/avivl/cloud-sre-agent) | 多云日志智能分析 | 支持100+AI模型，自动分析多云日志，创建GitHub PR提议修复 | 支持100+模型，多云支持，自动PR修复 | 项目较新 | 多云日志智能分析 |
| **SysOM MCP** | 阿里巴巴 | [alibaba/sysom_mcp](https://github.com/alibaba/sysom_mcp) | 智能系统诊断工具 | 20+生产级诊断工具，MCP协议封装，覆盖内存/I/O/网络/宕机 | 阿里生产验证，MCP标准化，工具丰富 | 侧重单机诊断 | 系统级深度诊断AI集成 |
| **Opsy** | OpsyHQ | [opsyhq/opsy](https://github.com/opsyhq/opsy) | CLI智能助手 | 命令行AI助手，MCP协议支持，Agent-friendly基础设施控制面 | CLI原生，轻量级，支持AWS/Terraform/K8s | 项目较新 | 命令行运维AI辅助 |
| **Igris** | danilotavares-dev | [danilotavares-dev/igris-platform](https://github.com/danilotavares-dev/igris-platform) | ML驱动AIOps平台 | Isolation Forest+Autoencoders异常检测，主动预测基础设施故障 | 机器学习驱动，主动预测 | MVP阶段，待生产验证 | 机器学习驱动的异常预测 |
| **Wuhr AI Ops** | st-lzh | [st-lzh/Wuhr-AI-ops](https://github.com/st-lzh/Wuhr-AI-ops) | 自然语言运维平台 | 通过自然语言管理Linux服务器和Kubernetes集群 | 自然语言交互，现代化UI | 项目较新 | 自然语言驱动的基础设施管理 |
| **KubeAdmiral** | 字节跳动 | [kubewharf/kubeadmiral](https://github.com/kubewharf/kubeadmiral) | 多云多集群管理 | 管理21万台机器、1000万+Pod，多云多集群统一调度 | 超大规模生产验证 | 偏向集群管理，非直接AIOps | 大规模Kubernetes多集群管理 |

## 八、资源汇总

| 名称 | 来源 | 项目地址 | 内容 |
|------|------|---------|------|
| awesome-ai-sre | agamm | [agamm/awesome-ai-sre](https://github.com/agamm/awesome-ai-sre) | 收录100+ AI驱动SRE工具的精选列表 |
| awesome-ai-sre | pavangudiwada | [pavangudiwada/awesome-ai-sre](https://github.com/pavangudiwada/awesome-ai-sre) | 另一个AI SRE工具精选列表，含Agent SRE、Azure SRE Agent等 |

---

## 快速选型指南

| 需求场景 | 推荐项目 |
|---------|---------|
| CNCF生态、生产级SRE智能体 | HolmesGPT |
| 国产化替代、轻量级运维智能体 | OpenOcta、bk-lite（腾讯） |
| ChatOps闭环（飞书/钉钉/Slack） | Ongrid、IncidentFox |
| 统一告警管理、多监控工具集成 | Keep |
| 全链路AI自主闭环（告警→修复） | ITOps Agent Platform、Aegis |
| 开源APM替代Datadog | Databuff、Coroot |
| Apache顶级可观测性平台 | Apache HertzBeat |
| 对话式AI原生可观测性 | Argus |
| 企业级监控系统建设 | 夜莺（滴滴）、Open-Falcon（小米） |
| 深度定制多智能体系统 | OpenDerisk（蚂蚁）、SentinelCloud |
| AI Agent研究与评估 | AIOpsLab（微软/UCB）、ITBench（IBM） |
| CI/CD流水线智能运维 | NeuroScale Agents |
| 多云日志智能分析 | Cloud SRE Agent |
| 系统级深度诊断 | SysOM MCP（阿里） |
| Kubernetes原生AI运维 | Kagent（CNCF） |
| 寻找更多AI SRE工具 | awesome-ai-sre |

---

## 备注

- **开源状态**：标注 ❌ 未开源 的项目虽有技术分享，但无法直接使用。
- **许可证**：商用前请仔细阅读各项目的开源许可证。
- **选型建议**：请结合团队技术栈（监控工具、云平台、编程语言）以及合规审计要求。
- **部署策略**：建议先在小范围试点（如非核心环境），验证效果后再逐步推广。
- **AI依赖**：大多数AI智能体项目依赖LLM API Key，需评估API调用成本和数据安全性。
- **⚠️ 存疑标注**：部分项目仓库可能已变更地址或私有化，建议在使用前二次确认仓库可访问性。

---

> 文档持续更新中，欢迎 Fork 和 PR 补充推荐。  
> 如果对你有帮助，请给个 Star ⭐

---

## 地址验证记录（2026-07-09）

| 验证项 | 详情 |
|--------|------|
| 已验证 GitHub URL | 42 个（含新发现地址） |
| 已修复错误地址 | 4 个（OpenSRE, OpenDerisk, HUATUO, Opsy） |
| 补充缺失地址 | 2 个（HUATUO, 织云 Metis） |
| 标记存疑 | 0 个（Nightwatch 已找到真实地址 alicezyuan/nightwatch） |
| 修正来源归属 | Nightwatch 作者为 alicezyuan（内部名 ninoxAI），非网易；原始 ninoxAI 组织已删除，仓库迁移至 alicezyuan/nightwatch |
