#!/bin/bash
# R5 检索驱动（静态字面量版）：32 条检索逐条串行执行，结果落本目录。
# R4 教训：串行防限流；跳过已有结果文件可续跑。
cd "$(dirname "$0")"
export PYTHONIOENCODING=utf-8
R="/d/ai/claude code/skill开发/deep-research-ultra/skills/deep-research-ultra/scripts/research.py"

# 00-00 已手动跑过（00-00-fact.00.json 存在则跳过）
[ -s 00-00-fact.00.json ] || python "$R" "现状与主要玩家 原理 是什么 机制" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet fact --source-query "duckduckgo=现状与主要玩家 原理 是什么 机制" --source-query "baidu-serp=现状与主要玩家 原理 是什么 机制" > 00-00-fact.00.json 2> 00-00-fact.err
echo "00-00 rc=$?"

python "$R" "现状与主要玩家 占比 排名 基准测试 数据" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet data --source-query "duckduckgo=现状与主要玩家 占比 排名 基准测试 数据" --source-query "baidu-serp=现状与主要玩家 占比 排名 基准测试 数据" > 00-01-data.00.json 2> 00-01-data.err
echo "00-01 rc=$?"

python "$R" "现状与主要玩家 失败 缺陷 批评 反例" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet counter --source-query "duckduckgo=现状与主要玩家 失败 缺陷 批评 反例" --source-query "baidu-serp=现状与主要玩家 失败 缺陷 批评 反例" > 00-02-counter.00.json 2> 00-02-counter.err
echo "00-02 rc=$?"

python "$R" "现状与主要玩家 评测 基准 方法论 最佳实践" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet evaluation --source-query "duckduckgo=现状与主要玩家 评测 基准 方法论 最佳实践" --source-query "baidu-serp=现状与主要玩家 评测 基准 方法论 最佳实践" > 00-03-evaluation.00.json 2> 00-03-evaluation.err
echo "00-03 rc=$?"

python "$R" "技术路线与实现方式 原理 是什么 机制" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet fact --source-query "duckduckgo=技术路线与实现方式 原理 是什么 机制" --source-query "baidu-serp=技术路线与实现方式 原理 是什么 机制" > 01-00-fact.00.json 2> 01-00-fact.err
echo "01-00 rc=$?"

python "$R" "技术路线与实现方式 占比 排名 基准测试 数据" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet data --source-query "duckduckgo=技术路线与实现方式 占比 排名 基准测试 数据" --source-query "baidu-serp=技术路线与实现方式 占比 排名 基准测试 数据" > 01-01-data.00.json 2> 01-01-data.err
echo "01-01 rc=$?"

python "$R" "技术路线与实现方式 失败 缺陷 批评 反例" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet counter --source-query "duckduckgo=技术路线与实现方式 失败 缺陷 批评 反例" --source-query "baidu-serp=技术路线与实现方式 失败 缺陷 批评 反例" > 01-02-counter.00.json 2> 01-02-counter.err
echo "01-02 rc=$?"

python "$R" "技术路线与实现方式 评测 基准 方法论 最佳实践" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet evaluation --source-query "duckduckgo=技术路线与实现方式 评测 基准 方法论 最佳实践" --source-query "baidu-serp=技术路线与实现方式 评测 基准 方法论 最佳实践" > 01-03-evaluation.00.json 2> 01-03-evaluation.err
echo "01-03 rc=$?"

python "$R" "生态与成熟度 原理 是什么 机制" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet fact --source-query "duckduckgo=生态与成熟度 原理 是什么 机制" --source-query "baidu-serp=生态与成熟度 原理 是什么 机制" > 02-00-fact.00.json 2> 02-00-fact.err
echo "02-00 rc=$?"

python "$R" "生态与成熟度 占比 排名 基准测试 数据" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet data --source-query "duckduckgo=生态与成熟度 占比 排名 基准测试 数据" --source-query "baidu-serp=生态与成熟度 占比 排名 基准测试 数据" > 02-01-data.00.json 2> 02-01-data.err
echo "02-01 rc=$?"

python "$R" "生态与成熟度 失败 缺陷 批评 反例" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet counter --source-query "duckduckgo=生态与成熟度 失败 缺陷 批评 反例" --source-query "baidu-serp=生态与成熟度 失败 缺陷 批评 反例" > 02-02-counter.00.json 2> 02-02-counter.err
echo "02-02 rc=$?"

python "$R" "生态与成熟度 评测 基准 方法论 最佳实践" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet evaluation --source-query "duckduckgo=生态与成熟度 评测 基准 方法论 最佳实践" --source-query "baidu-serp=生态与成熟度 评测 基准 方法论 最佳实践" > 02-03-evaluation.00.json 2> 02-03-evaluation.err
echo "02-03 rc=$?"

python "$R" "风险与局限 原理 是什么 机制" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet fact --source-query "duckduckgo=风险与局限 原理 是什么 机制" --source-query "baidu-serp=风险与局限 原理 是什么 机制" > 03-00-fact.00.json 2> 03-00-fact.err
echo "03-00 rc=$?"

python "$R" "风险与局限 占比 排名 基准测试 数据" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet data --source-query "duckduckgo=风险与局限 占比 排名 基准测试 数据" --source-query "baidu-serp=风险与局限 占比 排名 基准测试 数据" > 03-01-data.00.json 2> 03-01-data.err
echo "03-01 rc=$?"

python "$R" "风险与局限 失败 缺陷 批评 反例" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet counter --source-query "duckduckgo=风险与局限 失败 缺陷 批评 反例" --source-query "baidu-serp=风险与局限 失败 缺陷 批评 反例" > 03-02-counter.00.json 2> 03-02-counter.err
echo "03-02 rc=$?"

python "$R" "风险与局限 评测 基准 方法论 最佳实践" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet evaluation --source-query "duckduckgo=风险与局限 评测 基准 方法论 最佳实践" --source-query "baidu-serp=风险与局限 评测 基准 方法论 最佳实践" > 03-03-evaluation.00.json 2> 03-03-evaluation.err
echo "03-03 rc=$?"

python "$R" "落地成本与路径 原理 是什么 机制" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet fact --source-query "duckduckgo=落地成本与路径 原理 是什么 机制" --source-query "baidu-serp=落地成本与路径 原理 是什么 机制" > 04-00-fact.00.json 2> 04-00-fact.err
echo "04-00 rc=$?"

python "$R" "落地成本与路径 占比 排名 基准测试 数据" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet data --source-query "duckduckgo=落地成本与路径 占比 排名 基准测试 数据" --source-query "baidu-serp=落地成本与路径 占比 排名 基准测试 数据" > 04-01-data.00.json 2> 04-01-data.err
echo "04-01 rc=$?"

python "$R" "落地成本与路径 失败 缺陷 批评 反例" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet counter --source-query "duckduckgo=落地成本与路径 失败 缺陷 批评 反例" --source-query "baidu-serp=落地成本与路径 失败 缺陷 批评 反例" > 04-02-counter.00.json 2> 04-02-counter.err
echo "04-02 rc=$?"

python "$R" "落地成本与路径 发布 更新 最新" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet fresh --source-query "duckduckgo=落地成本与路径 发布 更新 最新" --source-query "baidu-serp=落地成本与路径 发布 更新 最新" > 04-03-fresh.00.json 2> 04-03-fresh.err
echo "04-03 rc=$?"

python "$R" "Agent 化运维产品动作与安全事件（2026 下半年增量） 原理 是什么 机制" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet fact --source-query "duckduckgo=Agent 化运维产品动作与安全事件（2026 下半年增量） 原理 是什么 机制" --source-query "baidu-serp=Agent 化运维产品动作与安全事件（2026 下半年增量） 原理 是什么 机制" > 05-00-fact.00.json 2> 05-00-fact.err
echo "05-00 rc=$?"

python "$R" "Agent 化运维产品动作与安全事件（2026 下半年增量） 占比 排名 基准测试 数据" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet data --source-query "duckduckgo=Agent 化运维产品动作与安全事件（2026 下半年增量） 占比 排名 基准测试 数据" --source-query "baidu-serp=Agent 化运维产品动作与安全事件（2026 下半年增量） 占比 排名 基准测试 数据" > 05-01-data.00.json 2> 05-01-data.err
echo "05-01 rc=$?"

python "$R" "Agent 化运维产品动作与安全事件（2026 下半年增量） 失败 缺陷 批评 反例" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet counter --source-query "duckduckgo=Agent 化运维产品动作与安全事件（2026 下半年增量） 失败 缺陷 批评 反例" --source-query "baidu-serp=Agent 化运维产品动作与安全事件（2026 下半年增量） 失败 缺陷 批评 反例" > 05-02-counter.00.json 2> 05-02-counter.err
echo "05-02 rc=$?"

python "$R" "Agent 化运维产品动作与安全事件（2026 下半年增量） 评测 基准 方法论 最佳实践" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet evaluation --source-query "duckduckgo=Agent 化运维产品动作与安全事件（2026 下半年增量） 评测 基准 方法论 最佳实践" --source-query "baidu-serp=Agent 化运维产品动作与安全事件（2026 下半年增量） 评测 基准 方法论 最佳实践" > 05-03-evaluation.00.json 2> 05-03-evaluation.err
echo "05-03 rc=$?"

python "$R" "Agent 运维能力天花板与基准测评（SRE-Marathon 类） 原理 是什么 机制" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet fact --source-query "duckduckgo=Agent 运维能力天花板与基准测评（SRE-Marathon 类） 原理 是什么 机制" --source-query "baidu-serp=Agent 运维能力天花板与基准测评（SRE-Marathon 类） 原理 是什么 机制" > 06-00-fact.00.json 2> 06-00-fact.err
echo "06-00 rc=$?"

python "$R" "Agent 运维能力天花板与基准测评（SRE-Marathon 类） 占比 排名 基准测试 数据" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet data --source-query "duckduckgo=Agent 运维能力天花板与基准测评（SRE-Marathon 类） 占比 排名 基准测试 数据" --source-query "baidu-serp=Agent 运维能力天花板与基准测评（SRE-Marathon 类） 占比 排名 基准测试 数据" > 06-01-data.00.json 2> 06-01-data.err
echo "06-01 rc=$?"

python "$R" "Agent 运维能力天花板与基准测评（SRE-Marathon 类） 失败 缺陷 批评 反例" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet counter --source-query "duckduckgo=Agent 运维能力天花板与基准测评（SRE-Marathon 类） 失败 缺陷 批评 反例" --source-query "baidu-serp=Agent 运维能力天花板与基准测评（SRE-Marathon 类） 失败 缺陷 批评 反例" > 06-02-counter.00.json 2> 06-02-counter.err
echo "06-02 rc=$?"

python "$R" "Agent 运维能力天花板与基准测评（SRE-Marathon 类） 评测 基准 方法论 最佳实践" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet evaluation --source-query "duckduckgo=Agent 运维能力天花板与基准测评（SRE-Marathon 类） 评测 基准 方法论 最佳实践" --source-query "baidu-serp=Agent 运维能力天花板与基准测评（SRE-Marathon 类） 评测 基准 方法论 最佳实践" > 06-03-evaluation.00.json 2> 06-03-evaluation.err
echo "06-03 rc=$?"

python "$R" "监管时间线：AI Act 与 Omnibus 修订对运维 Agent 的义务节点 原理 是什么 机制" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet fact --source-query "duckduckgo=监管时间线：AI Act 与 Omnibus 修订对运维 Agent 的义务节点 原理 是什么 机制" --source-query "baidu-serp=监管时间线：AI Act 与 Omnibus 修订对运维 Agent 的义务节点 原理 是什么 机制" > 07-00-fact.00.json 2> 07-00-fact.err
echo "07-00 rc=$?"

python "$R" "监管时间线：AI Act 与 Omnibus 修订对运维 Agent 的义务节点 占比 排名 基准测试 数据" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet data --source-query "duckduckgo=监管时间线：AI Act 与 Omnibus 修订对运维 Agent 的义务节点 占比 排名 基准测试 数据" --source-query "baidu-serp=监管时间线：AI Act 与 Omnibus 修订对运维 Agent 的义务节点 占比 排名 基准测试 数据" > 07-01-data.00.json 2> 07-01-data.err
echo "07-01 rc=$?"

python "$R" "监管时间线：AI Act 与 Omnibus 修订对运维 Agent 的义务节点 失败 缺陷 批评 反例" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet counter --source-query "duckduckgo=监管时间线：AI Act 与 Omnibus 修订对运维 Agent 的义务节点 失败 缺陷 批评 反例" --source-query "baidu-serp=监管时间线：AI Act 与 Omnibus 修订对运维 Agent 的义务节点 失败 缺陷 批评 反例" > 07-02-counter.00.json 2> 07-02-counter.err
echo "07-02 rc=$?"

python "$R" "监管时间线：AI Act 与 Omnibus 修订对运维 Agent 的义务节点 评测 基准 方法论 最佳实践" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet evaluation --source-query "duckduckgo=监管时间线：AI Act 与 Omnibus 修订对运维 Agent 的义务节点 评测 基准 方法论 最佳实践" --source-query "baidu-serp=监管时间线：AI Act 与 Omnibus 修订对运维 Agent 的义务节点 评测 基准 方法论 最佳实践" > 07-03-evaluation.00.json 2> 07-03-evaluation.err
echo "07-03 rc=$?"

echo "=== 全部完成，统计 ==="
ls *.00.json 2>/dev/null | wc -l
