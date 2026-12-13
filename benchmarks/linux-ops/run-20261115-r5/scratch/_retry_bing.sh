#!/bin/bash
# R5 失败条目重试（bing-html 单引擎版）：ddg/baidu 限流，bing-html probe 可用。
cd "$(dirname "$0")"
export PYTHONIOENCODING=utf-8
R="/d/ai/claude code/skill开发/deep-research-ultra/skills/deep-research-ultra/scripts/research.py"

python "$R" "现状与主要玩家 占比 排名 基准测试 数据" --no-cache --format json --no-plan --sources bing-html --facet data --source-query "bing-html=现状与主要玩家 占比 排名 基准测试 数据" > 00-01-data.00.json 2> 00-01-data.err
echo "00-01 rc=$?"

python "$R" "现状与主要玩家 失败 缺陷 批评 反例" --no-cache --format json --no-plan --sources bing-html --facet counter --source-query "bing-html=现状与主要玩家 失败 缺陷 批评 反例" > 00-02-counter.00.json 2> 00-02-counter.err
echo "00-02 rc=$?"

python "$R" "现状与主要玩家 评测 基准 方法论 最佳实践" --no-cache --format json --no-plan --sources bing-html --facet evaluation --source-query "bing-html=现状与主要玩家 评测 基准 方法论 最佳实践" > 00-03-evaluation.00.json 2> 00-03-evaluation.err
echo "00-03 rc=$?"

python "$R" "技术路线与实现方式 占比 排名 基准测试 数据" --no-cache --format json --no-plan --sources bing-html --facet data --source-query "bing-html=技术路线与实现方式 占比 排名 基准测试 数据" > 01-01-data.00.json 2> 01-01-data.err
echo "01-01 rc=$?"

python "$R" "技术路线与实现方式 评测 基准 方法论 最佳实践" --no-cache --format json --no-plan --sources bing-html --facet evaluation --source-query "bing-html=技术路线与实现方式 评测 基准 方法论 最佳实践" > 01-03-evaluation.00.json 2> 01-03-evaluation.err
echo "01-03 rc=$?"

python "$R" "生态与成熟度 占比 排名 基准测试 数据" --no-cache --format json --no-plan --sources bing-html --facet data --source-query "bing-html=生态与成熟度 占比 排名 基准测试 数据" > 02-01-data.00.json 2> 02-01-data.err
echo "02-01 rc=$?"

python "$R" "生态与成熟度 评测 基准 方法论 最佳实践" --no-cache --format json --no-plan --sources bing-html --facet evaluation --source-query "bing-html=生态与成熟度 评测 基准 方法论 最佳实践" > 02-03-evaluation.00.json 2> 02-03-evaluation.err
echo "02-03 rc=$?"

python "$R" "风险与局限 原理 是什么 机制" --no-cache --format json --no-plan --sources bing-html --facet fact --source-query "bing-html=风险与局限 原理 是什么 机制" > 03-00-fact.00.json 2> 03-00-fact.err
echo "03-00 rc=$?"

python "$R" "风险与局限 占比 排名 基准测试 数据" --no-cache --format json --no-plan --sources bing-html --facet data --source-query "bing-html=风险与局限 占比 排名 基准测试 数据" > 03-01-data.00.json 2> 03-01-data.err
echo "03-01 rc=$?"

python "$R" "风险与局限 评测 基准 方法论 最佳实践" --no-cache --format json --no-plan --sources bing-html --facet evaluation --source-query "bing-html=风险与局限 评测 基准 方法论 最佳实践" > 03-03-evaluation.00.json 2> 03-03-evaluation.err
echo "03-03 rc=$?"

python "$R" "落地成本与路径 原理 是什么 机制" --no-cache --format json --no-plan --sources bing-html --facet fact --source-query "bing-html=落地成本与路径 原理 是什么 机制" > 04-00-fact.00.json 2> 04-00-fact.err
echo "04-00 rc=$?"

python "$R" "落地成本与路径 占比 排名 基准测试 数据" --no-cache --format json --no-plan --sources bing-html --facet data --source-query "bing-html=落地成本与路径 占比 排名 基准测试 数据" > 04-01-data.00.json 2> 04-01-data.err
echo "04-01 rc=$?"

python "$R" "落地成本与路径 失败 缺陷 批评 反例" --no-cache --format json --no-plan --sources bing-html --facet counter --source-query "bing-html=落地成本与路径 失败 缺陷 批评 反例" > 04-02-counter.00.json 2> 04-02-counter.err
echo "04-02 rc=$?"

python "$R" "Agent 化运维产品动作与安全事件（2026 下半年增量） 原理 是什么 机制" --no-cache --format json --no-plan --sources bing-html --facet fact --source-query "bing-html=Agent 化运维产品动作与安全事件（2026 下半年增量） 原理 是什么 机制" > 05-00-fact.00.json 2> 05-00-fact.err
echo "05-00 rc=$?"

python "$R" "Agent 化运维产品动作与安全事件（2026 下半年增量） 占比 排名 基准测试 数据" --no-cache --format json --no-plan --sources bing-html --facet data --source-query "bing-html=Agent 化运维产品动作与安全事件（2026 下半年增量） 占比 排名 基准测试 数据" > 05-01-data.00.json 2> 05-01-data.err
echo "05-01 rc=$?"

python "$R" "Agent 运维能力天花板与基准测评（SRE-Marathon 类） 原理 是什么 机制" --no-cache --format json --no-plan --sources bing-html --facet fact --source-query "bing-html=Agent 运维能力天花板与基准测评（SRE-Marathon 类） 原理 是什么 机制" > 06-00-fact.00.json 2> 06-00-fact.err
echo "06-00 rc=$?"

python "$R" "Agent 运维能力天花板与基准测评（SRE-Marathon 类） 占比 排名 基准测试 数据" --no-cache --format json --no-plan --sources bing-html --facet data --source-query "bing-html=Agent 运维能力天花板与基准测评（SRE-Marathon 类） 占比 排名 基准测试 数据" > 06-01-data.00.json 2> 06-01-data.err
echo "06-01 rc=$?"

python "$R" "Agent 运维能力天花板与基准测评（SRE-Marathon 类） 评测 基准 方法论 最佳实践" --no-cache --format json --no-plan --sources bing-html --facet evaluation --source-query "bing-html=Agent 运维能力天花板与基准测评（SRE-Marathon 类） 评测 基准 方法论 最佳实践" > 06-03-evaluation.00.json 2> 06-03-evaluation.err
echo "06-03 rc=$?"

python "$R" "监管时间线：AI Act 与 Omnibus 修订对运维 Agent 的义务节点 原理 是什么 机制" --no-cache --format json --no-plan --sources bing-html --facet fact --source-query "bing-html=监管时间线：AI Act 与 Omnibus 修订对运维 Agent 的义务节点 原理 是什么 机制" > 07-00-fact.00.json 2> 07-00-fact.err
echo "07-00 rc=$?"

python "$R" "监管时间线：AI Act 与 Omnibus 修订对运维 Agent 的义务节点 占比 排名 基准测试 数据" --no-cache --format json --no-plan --sources bing-html --facet data --source-query "bing-html=监管时间线：AI Act 与 Omnibus 修订对运维 Agent 的义务节点 占比 排名 基准测试 数据" > 07-01-data.00.json 2> 07-01-data.err
echo "07-01 rc=$?"

python "$R" "监管时间线：AI Act 与 Omnibus 修订对运维 Agent 的义务节点 失败 缺陷 批评 反例" --no-cache --format json --no-plan --sources bing-html --facet counter --source-query "bing-html=监管时间线：AI Act 与 Omnibus 修订对运维 Agent 的义务节点 失败 缺陷 批评 反例" > 07-02-counter.00.json 2> 07-02-counter.err
echo "07-02 rc=$?"

python "$R" "监管时间线：AI Act 与 Omnibus 修订对运维 Agent 的义务节点 评测 基准 方法论 最佳实践" --no-cache --format json --no-plan --sources bing-html --facet evaluation --source-query "bing-html=监管时间线：AI Act 与 Omnibus 修订对运维 Agent 的义务节点 评测 基准 方法论 最佳实践" > 07-03-evaluation.00.json 2> 07-03-evaluation.err
echo "07-03 rc=$?"

echo "=== bing 重试完成，统计 ==="
ls *.00.json | wc -l
