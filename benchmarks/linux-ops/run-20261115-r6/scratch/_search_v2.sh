#!/bin/bash
# R6 v2 检索：主查询直达（无 --source-query——单引擎时省略，此前短版 source-query 覆盖主查询丢主题锚跑题，.bad.json 留证）。
cd "$(dirname "$0")"
export PYTHONIOENCODING=utf-8
R="/d/ai/claude code/skill开发/deep-research-ultra/skills/deep-research-ultra/scripts/research.py"

python "$R" "Linux 运维与 Agent 时代运维智能化 AI 监管执法落地与处罚案例（AI Act 执法/成员国通报/2026 下半年增量） 原理 是什么 机制" --no-cache --format json --no-plan --sources bing-html --facet fact > 00-00-fact.00.json 2> 00-00-fact.err
echo "00-00 rc=$?"

python "$R" "Linux 运维与 Agent 时代运维智能化 AI 监管执法落地与处罚案例（AI Act 执法/成员国通报/2026 下半年增量） 占比 排名 基准测试 数据" --no-cache --format json --no-plan --sources bing-html --facet data > 00-01-data.00.json 2> 00-01-data.err
echo "00-01 rc=$?"

python "$R" "Linux 运维与 Agent 时代运维智能化 AI 监管执法落地与处罚案例（AI Act 执法/成员国通报/2026 下半年增量） 失败 缺陷 批评 反例" --no-cache --format json --no-plan --sources bing-html --facet counter > 00-02-counter.00.json 2> 00-02-counter.err
echo "00-02 rc=$?"

python "$R" "Linux 运维与 Agent 时代运维智能化 AI 监管执法落地与处罚案例（AI Act 执法/成员国通报/2026 下半年增量） 发布 更新 最新" --no-cache --format json --no-plan --sources bing-html --facet fresh > 00-03-fresh.00.json 2> 00-03-fresh.err
echo "00-03 rc=$?"

python "$R" "Linux 运维与 Agent 时代运维智能化 Agent 评测基础设施实操：SRE-Marathon/AIOpsLab/RCAEval 使用与复现 原理 是什么 机制" --no-cache --format json --no-plan --sources bing-html --facet fact > 01-00-fact.00.json 2> 01-00-fact.err
echo "01-00 rc=$?"

python "$R" "Linux 运维与 Agent 时代运维智能化 Agent 评测基础设施实操：SRE-Marathon/AIOpsLab/RCAEval 使用与复现 占比 排名 基准测试 数据" --no-cache --format json --no-plan --sources bing-html --facet data > 01-01-data.00.json 2> 01-01-data.err
echo "01-01 rc=$?"

python "$R" "Linux 运维与 Agent 时代运维智能化 Agent 评测基础设施实操：SRE-Marathon/AIOpsLab/RCAEval 使用与复现 失败 缺陷 批评 反例" --no-cache --format json --no-plan --sources bing-html --facet counter > 01-02-counter.00.json 2> 01-02-counter.err
echo "01-02 rc=$?"

python "$R" "Linux 运维与 Agent 时代运维智能化 Agent 评测基础设施实操：SRE-Marathon/AIOpsLab/RCAEval 使用与复现 评测 基准 方法论 最佳实践" --no-cache --format json --no-plan --sources bing-html --facet evaluation > 01-03-evaluation.00.json 2> 01-03-evaluation.err
echo "01-03 rc=$?"

python "$R" "Linux 运维与 Agent 时代运维智能化 AI Agent 安全事件库与第三方测评通报（AISI/事故入库/2026 增量） 原理 是什么 机制" --no-cache --format json --no-plan --sources bing-html --facet fact > 02-00-fact.00.json 2> 02-00-fact.err
echo "02-00 rc=$?"

python "$R" "Linux 运维与 Agent 时代运维智能化 AI Agent 安全事件库与第三方测评通报（AISI/事故入库/2026 增量） 占比 排名 基准测试 数据" --no-cache --format json --no-plan --sources bing-html --facet data > 02-01-data.00.json 2> 02-01-data.err
echo "02-01 rc=$?"

python "$R" "Linux 运维与 Agent 时代运维智能化 AI Agent 安全事件库与第三方测评通报（AISI/事故入库/2026 增量） 失败 缺陷 批评 反例" --no-cache --format json --no-plan --sources bing-html --facet counter > 02-02-counter.00.json 2> 02-02-counter.err
echo "02-02 rc=$?"

python "$R" "Linux 运维与 Agent 时代运维智能化 AI Agent 安全事件库与第三方测评通报（AISI/事故入库/2026 增量） 评测 基准 方法论 最佳实践" --no-cache --format json --no-plan --sources bing-html --facet evaluation > 02-03-evaluation.00.json 2> 02-03-evaluation.err
echo "02-03 rc=$?"

echo "=== R6 v2 完成，统计 ==="
ls *.00.json 2>/dev/null | wc -l
