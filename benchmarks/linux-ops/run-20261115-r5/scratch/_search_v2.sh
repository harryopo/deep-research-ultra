#!/bin/bash
# R5 v2 检索（带主题词）：修复 v6.128 导出命令的查询词失焦缺陷——
# 自动树 facet 查询词丢主题锚，检索全跑题（.bad.json 留证）。
# 本脚本每条查询带主题锚词；engines=bing-html（今日稳定）+duckduckgo（若恢复自动补位）。
cd "$(dirname "$0")"
export PYTHONIOENCODING=utf-8
R="/d/ai/claude code/skill开发/deep-research-ultra/skills/deep-research-ultra/scripts/research.py"

python "$R" "AIOps 智能运维 核心架构 是什么 原理" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet fact --source-query "bing-html=AIOps 智能运维 核心架构 是什么 原理" > 00-00-fact.00.json 2> 00-00-fact.err
echo "00-00 rc=$?"

python "$R" "AIOps 市场规模 厂商份额 排名 2026" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet data --source-query "bing-html=AIOps 市场规模 厂商份额 排名 2026" > 00-01-data.00.json 2> 00-01-data.err
echo "00-01 rc=$?"

python "$R" "AIOps 落地失败 局限 批评 反例" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet counter --source-query "bing-html=AIOps 落地失败 局限 批评 反例" > 00-02-counter.00.json 2> 00-02-counter.err
echo "00-02 rc=$?"

python "$R" "AIOps 平台评测 对比 方法论" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet evaluation --source-query "bing-html=AIOps 平台评测 对比 方法论" > 00-03-evaluation.00.json 2> 00-03-evaluation.err
echo "00-03 rc=$?"

python "$R" "Agent 运维 多智能体架构 原理 机制" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet fact --source-query "bing-html=Agent 运维 多智能体架构 原理 机制" > 01-00-fact.00.json 2> 01-00-fact.err
echo "01-00 rc=$?"

python "$R" "SRE Agent 产品 GA 发布 厂商 数量" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet data --source-query "bing-html=SRE Agent 产品 GA 发布 厂商 数量" > 01-01-data.00.json 2> 01-01-data.err
echo "01-01 rc=$?"

python "$R" "Agent 运维 失败案例 缺陷 幻觉 风险" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet counter --source-query "bing-html=Agent 运维 失败案例 缺陷 幻觉 风险" > 01-02-counter.00.json 2> 01-02-counter.err
echo "01-02 rc=$?"

python "$R" "Agent 运维框架 对比 评测 最佳实践" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet evaluation --source-query "bing-html=Agent 运维框架 对比 评测 最佳实践" > 01-03-evaluation.00.json 2> 01-03-evaluation.err
echo "01-03 rc=$?"

python "$R" "AIOps 开源项目 生态 1Panel HertzBeat" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet fact --source-query "bing-html=AIOps 开源项目 生态 1Panel HertzBeat" > 02-00-fact.00.json 2> 02-00-fact.err
echo "02-00 rc=$?"

python "$R" "GitHub 运维 agent 项目 stars 增长" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet data --source-query "bing-html=GitHub 运维 agent 项目 stars 增长" > 02-01-data.00.json 2> 02-01-data.err
echo "02-01 rc=$?"

python "$R" "开源 AIOps 项目 停维护 弃坑 风险" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet counter --source-query "bing-html=开源 AIOps 项目 停维护 弃坑 风险" > 02-02-counter.00.json 2> 02-02-counter.err
echo "02-02 rc=$?"

python "$R" "AIOps 开源选型 成熟度 评估" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet evaluation --source-query "bing-html=AIOps 开源选型 成熟度 评估" > 02-03-evaluation.00.json 2> 02-03-evaluation.err
echo "02-03 rc=$?"

python "$R" "AIOps 误报漏报 局限性 原因" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet fact --source-query "bing-html=AIOps 误报漏报 局限性 原因" > 03-00-fact.00.json 2> 03-00-fact.err
echo "03-00 rc=$?"

python "$R" "AIOps 事故率 误报率 数据" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet data --source-query "bing-html=AIOps 事故率 误报率 数据" > 03-01-data.00.json 2> 03-01-data.err
echo "03-01 rc=$?"

python "$R" "AI 运维 不可靠 事故 反例 翻车" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet counter --source-query "bing-html=AI 运维 不可靠 事故 反例 翻车" > 03-02-counter.00.json 2> 03-02-counter.err
echo "03-02 rc=$?"

python "$R" "AIOps 风险评估 治理框架 审计" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet evaluation --source-query "bing-html=AIOps 风险评估 治理框架 审计" > 03-03-evaluation.00.json 2> 03-03-evaluation.err
echo "03-03 rc=$?"

python "$R" "AIOps 选型 实施路径 分阶段" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet fact --source-query "bing-html=AIOps 选型 实施路径 分阶段" > 04-00-fact.00.json 2> 04-00-fact.err
echo "04-00 rc=$?"

python "$R" "AIOps 价格 成本 报价 Dynatrace Datadog" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet data --source-query "bing-html=AIOps 价格 成本 报价 Dynatrace Datadog" > 04-01-data.00.json 2> 04-01-data.err
echo "04-01 rc=$?"

python "$R" "AIOps 采购 失败 坑 中小企业" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet counter --source-query "bing-html=AIOps 采购 失败 坑 中小企业" > 04-02-counter.00.json 2> 04-02-counter.err
echo "04-02 rc=$?"

python "$R" "AIOps 产品发布 2026 最新" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet fresh --source-query "bing-html=AIOps 产品发布 2026 最新" > 04-03-fresh.00.json 2> 04-03-fresh.err
echo "04-03 rc=$?"

python "$R" "SRE Agent 产品发布 Azure Google AWS 2026" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet fact --source-query "bing-html=SRE Agent 产品发布 Azure Google AWS 2026" > 05-00-fact.00.json 2> 05-00-fact.err
echo "05-00 rc=$?"

python "$R" "agentic AI 采用率 渗透率 企业调查" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet data --source-query "bing-html=agentic AI 采用率 渗透率 企业调查" > 05-01-data.00.json 2> 05-01-data.err
echo "05-01 rc=$?"

python "$R" "AI agent 安全事故 逃逸 入侵 2026" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet counter --source-query "bing-html=AI agent 安全事故 逃逸 入侵 2026" > 05-02-counter.00.json 2> 05-02-counter.err
echo "05-02 rc=$?"

python "$R" "SRE Agent 能力对比 横评" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet evaluation --source-query "bing-html=SRE Agent 能力对比 横评" > 05-03-evaluation.00.json 2> 05-03-evaluation.err
echo "05-03 rc=$?"

python "$R" "SRE agent benchmark 基准 测试 机制" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet fact --source-query "bing-html=SRE agent benchmark 基准 测试 机制" > 06-00-fact.00.json 2> 06-00-fact.err
echo "06-00 rc=$?"

python "$R" "SRE agent 基准分数 排行 SRE-Marathon" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet data --source-query "bing-html=SRE agent 基准分数 排行 SRE-Marathon" > 06-01-data.00.json 2> 06-01-data.err
echo "06-01 rc=$?"

python "$R" "agent 基准 泡沫 刷榜 质疑" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet counter --source-query "bing-html=agent 基准 泡沫 刷榜 质疑" > 06-02-counter.00.json 2> 06-02-counter.err
echo "06-02 rc=$?"

python "$R" "agent 评测方法论 披露 复现" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet evaluation --source-query "bing-html=agent 评测方法论 披露 复现" > 06-03-evaluation.00.json 2> 06-03-evaluation.err
echo "06-03 rc=$?"

python "$R" "AI Act 时间线 义务节点 生效" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet fact --source-query "bing-html=AI Act 时间线 义务节点 生效" > 07-00-fact.00.json 2> 07-00-fact.err
echo "07-00 rc=$?"

python "$R" "AI Act 处罚 金额 企业影响" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet data --source-query "bing-html=AI Act 处罚 金额 企业影响" > 07-01-data.00.json 2> 07-01-data.err
echo "07-01 rc=$?"

python "$R" "AI Act 批评 缓冲 游说 松绑" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet counter --source-query "bing-html=AI Act 批评 缓冲 游说 松绑" > 07-02-counter.00.json 2> 07-02-counter.err
echo "07-02 rc=$?"

python "$R" "AI Act 合规 路径 运维系统" --no-cache --format json --no-plan --sources bing-html,duckduckgo --facet evaluation --source-query "bing-html=AI Act 合规 路径 运维系统" > 07-03-evaluation.00.json 2> 07-03-evaluation.err
echo "07-03 rc=$?"

echo "=== v2 全部完成，统计 ==="
ls *.00.json 2>/dev/null | wc -l
