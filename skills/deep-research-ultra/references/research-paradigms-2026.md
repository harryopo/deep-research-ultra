# 2026 研究范式与方法架构（AI 运维方向）

> 由 2026-11-06 三方向搜索汇总。本文件供 Lead 调研时参考最新研究范式，避免用过时方法。
> 引用格式：[来源] 描述。所有条目均在 2026-11 时点验证可回源。

---

## 一、学术综述锚点（2026 下半年）

| 综述/论文 | 覆盖范围 | 意义 |
|---|---|---|
| [arXiv:2605.12729](https://arxiv.org/abs/2605.12729) — Large Language Models for Agentic NetOps and AIOps（Bilal et al., 2026-05 更新 10 月，被引 12） | 2020-01–2026-05 的 LLM Agent 网络运维与 AIOps 全景 | **最佳起点**：observe→plan→act 三阶段分类框架 |
| [arXiv:2606.01581](https://arxiv.org/html/2606.01581) — Agent System Operations: Categorization, Challenges | LLM Agent 系统自身的异常分类（intra-agent / inter-agent） | **Agent 系统自身的运维**是新范式——不只"用 AI 做运维"，还要"运维 AI Agent" |
| [arXiv:2608.26226](https://arxiv.org/pdf/2608.26226) — LLM Agents for Time-Series（Chen, 2026） | 时序异常检测+预测的 LLM Agent 设计指南 | AIOps 监控数据本质是时序——这综述给出 task-oriented 设计方法 |
| [ACM DL](https://dl.acm.org/doi/pdf/10.1145/3803437.3805240) — LLM Agents for AIOps in Kubernetes（Red Hat OpenShift 行业报告, 2026） | 生产环境 K8s 中 LLM Agent 的实际运营 | 从原型到部署的行业实证 |
| [arXiv:2608.05179](https://arxiv.org/html/2608.05179) — AI Scientists & Verification Gap（2026-06） | 2023–2026 LLM-agent 全景综述 | 指出"验证缺口"——agent 产出缺乏系统性验证方法论 |
| [arXiv:2503.16416](https://arxiv.org/html/2503.16416v2) — Evaluation of LLM-based Agents | Agent 评测五维度框架 | 规划/工具调用/记忆/安全/协作 |

## 二、架构范式（2026 共识）

### 范式 1：三明治架构（Deterministic + AI + Human）

Daimler Truck on AWS（[AWS Blog, 2026-10](https://aws.amazon.com/blogs/industries/automating-incident-resolution-with-a-multi-agent-self-healing-sre-solution-on-aws)）与
[Agentic Self-Healing for Data & AI Pipelines（arXiv, 2026-08）] 共同确认的架构模式：

```
确定性策略检查（deterministic policy checks）
  ↓ 通过
AI 辅助诊断与修复建议（AI-assisted diagnosis）
  ↓ 通过
人工审批（approval workflows）
  ↓ 执行
执行后校验（post-execution validation）
```

**与 deep-research-ultra 的映射**：校验门（validate_report）= 确定性策略检查；
Lead 组稿 = AI 辅助诊断；计划确认门（Phase 1.5）= 人工审批；
引文对账（verify_quotes）= 执行后校验。架构模式一致。

### 范式 2：多 Agent 分布执行

2026 架构优先级是 **distributed execution across specialized agents**（多专业 Agent 并行执行），
不再是单 Agent 串行处理所有任务。deep-research-ultra 的 Phase 2.5 分波并行派单模式
与此一致，但可以进一步借鉴：**按能力拆分专业 Agent**（检测 Agent/诊断 Agent/修复 Agent/
验证 Agent），而非按子问题拆分。

### 范式 3：Governance 内嵌

[GeekyAnts](https://geekyants.com/blog/the-self-healing-cloud-a-strategic-blueprint-for-autonomous-operations-with-agentic-ai) 与
[Locus.sh](https://locus.sh/blogs/agentic-ai-self-healing-supply-chains) 共同确认：
Agent 自治处理 routine（detect→diagnose→remediate），人保留 critical decisions——
**自治在治理约束内运行**（within governance constraints），不是无边界自治。

## 三、评测方法论（2026 最佳实践）

[Confident AI](https://www.confident-ai.com/blog/llm-agent-evaluation-complete-guide)、
[Toloka](https://toloka.ai/blog/ai-agent-evaluation-benchmarks-frameworks)、
[arXiv:2503.16416](https://arxiv.org/html/2503.16416v2) 共识：

| 实践 | 说明 | deep-research-ultra 现状 |
|---|---|---|
| **Task-specific rubrics**（任务级评分细则） | 不依赖单一 binary pass/fail，逐任务定义成功标准 | [OK] 校验门的校验项表 = 逐项判定 |
| **Trace-based evaluation**（轨迹级评测） | 评测 Agent 的每步（工具调用/推理链），不只看最终结果 | [WARN] 校验门只看最终报告——可增加"过程轨迹"审计（子 Agent 留痕账已保存但未接入校验门） |
| **LLM-as-a-judge + human review** | LLM 评与人工审结合 | [WARN] 专家团评审（Phase 3.5）= LLM 评；人工 = 计划确认门。但评审维度未覆盖"轨迹质量" |
| **Failure root-cause analysis**（失败根因分析作为评测正式阶段） | 评测不只是打分，还要**分析失败原因** | [WARN] 子 Agent 回报有 0 结果引擎/冲突，但缺少"失败模式分类"（哪类查询失败/为什么/下次怎么避免） |
| **Continuous production monitoring** | 离线基准 + 在线生产监控结合 | [OK] INDEX.md 基准对比 = 离线监控；但缺在线生产监控 |
| **Multi-dimensional scoring**（多维度打分） | 正确性/忠实度/相关性/安全性分别打分 | [OK] CRAAP/Tier/引文对账已多维；可增加"扇出覆盖度"维度（每子问题的 facet 命中率） |

## 四、对 deep-research-ultra 的改进建议（优先级排序）

| # | 改进 | 来源 | 优先级 | 实现难度 |
|---|---|---|---|---|
| 1 | QUERY_FACETS 增加 `evaluation` 类（评测基准/方法论/最佳实践）——对应本文第三节 | 评测方法论共识 | 高 | 低（加一行模板） |
| 2 | 子 Agent 回报增加"失败模式分类"（哪类查询 0 结果/为什么/下次怎么避免） | Failure RCA 最佳实践 | 中 | 中 |
| 3 | 校验门增加"轨迹质量"审计（子 Agent 留痕账的 injection/regrade 比例） | Trace-based eval | 中 | 中 |
| 4 | 按"检测→诊断→修复→验证"四段拆分专业 Agent（替代按子问题拆分） | 多 Agent 分布执行范式 | 低 | 高（架构重构） |
| 5 | INDEX.md 增加"在线监控"维度（真跑时的 token 消耗/限流碰撞次数/续传次数） | Continuous monitoring | 低 | 低 |
| 6 | references/ 增加"Agent 系统自身的运维"参考（X-D16 类问题的 agent-ops 方向） | arXiv:2606.01581 | 低 | 低 |

---

*本文件由 2026-11-06 三方向 WebSearch 汇总生成；下次更新时检查链接有效性（URL 腐烂率约为每月 5%）。*
