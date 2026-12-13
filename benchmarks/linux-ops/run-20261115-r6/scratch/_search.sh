#!/bin/bash
# R6 检索驱动（静态字面量）：12 条 bing-html 串行执行（R5 验证稳定通道）。
cd "$(dirname "$0")"
mkdir -p ../raw
export PYTHONIOENCODING=utf-8
R="/d/ai/claude code/skill开发/deep-research-ultra/skills/deep-research-ultra/scripts/research.py"

python "$R" "Linux 运维与 Agent 时代运维智能化 AI 监管执法落地与处罚案例（AI Act 执法/成员国通报/2026 下半年增量） 原理 是什么 机制" --no-cache --format json --no-plan --sources bing-html --facet fact --source-query "bing-html=AI 监管执法落地与处罚案例 原理 是什么 机制" > 00-00-fact.00.json 2> 00-00-fact.err
echo "00-00 rc=$?"

python "$R" "AI Act 执法 处罚金额 成员国通报 2026" --no-cache --format json --no-plan --sources bing-html --facet data --source-query "bing-html=AI Act 执法 处罚金额 成员国通报 2026" > 00-01-data.00.json 2> 00-01-data.err
echo "00-01 rc=$?"

python "$R" "AI Act 执法 松懈 批评 空转 反例" --no-cache --format json --no-plan --sources bing-html --facet counter --source-query "bing-html=AI Act 执法 松懈 批评 空转 反例" > 00-02-counter.00.json 2> 00-02-counter.err
echo "00-02 rc=$?"

python "$R" "AI Act 执法 2026 最新 处罚 通报" --no-cache --format json --no-plan --sources bing-html --facet fresh --source-query "bing-html=AI Act 执法 2026 最新 处罚 通报" > 00-03-fresh.00.json 2> 00-03-fresh.err
echo "00-03 rc=$?"

python "$R" "Agent 评测基础设施实操 AIOpsLab RCAEval 使用与复现 原理 机制" --no-cache --format json --no-plan --sources bing-html --facet fact --source-query "bing-html=Agent 评测基础设施实操 AIOpsLab RCAEval 使用与复现 原理 机制" > 01-00-fact.00.json 2> 01-00-fact.err
echo "01-00 rc=$?"

python "$R" "SRE-Marathon benchmark 分数 排行 复现" --no-cache --format json --no-plan --sources bing-html --facet data --source-query "bing-html=SRE-Marathon benchmark 分数 排行 复现" > 01-01-data.00.json 2> 01-01-data.err
echo "01-01 rc=$?"

python "$R" "Agent 评测基准 复现失败 环境问题 吐槽 反例" --no-cache --format json --no-plan --sources bing-html --facet counter --source-query "bing-html=Agent 评测基准 复现失败 环境问题 吐槽 反例" > 01-02-counter.00.json 2> 01-02-counter.err
echo "01-02 rc=$?"

python "$R" "AIOpsLab RCAEval 评测方法论 最佳实践 对比" --no-cache --format json --no-plan --sources bing-html --facet evaluation --source-query "bing-html=AIOpsLab RCAEval 评测方法论 最佳实践 对比" > 01-03-evaluation.00.json 2> 01-03-evaluation.err
echo "01-03 rc=$?"

python "$R" "AI Agent 安全事件库 事故入库 AISI 测评通报 机制" --no-cache --format json --no-plan --sources bing-html --facet fact --source-query "bing-html=AI Agent 安全事件库 事故入库 AISI 测评通报 机制" > 02-00-fact.00.json 2> 02-00-fact.err
echo "02-00 rc=$?"

python "$R" "AI 事故数据库 事件数量 统计 2026" --no-cache --format json --no-plan --sources bing-html --facet data --source-query "bing-html=AI 事故数据库 事件数量 统计 2026" > 02-01-data.00.json 2> 02-01-data.err
echo "02-01 rc=$?"

python "$R" "AI 事故报告 缺口 隐瞒 漏报 批评 反例" --no-cache --format json --no-plan --sources bing-html --facet counter --source-query "bing-html=AI 事故报告 缺口 隐瞒 漏报 批评 反例" > 02-02-counter.00.json 2> 02-02-counter.err
echo "02-02 rc=$?"

python "$R" "AI 安全事件 测评 评估框架 对比 方法论" --no-cache --format json --no-plan --sources bing-html --facet evaluation --source-query "bing-html=AI 安全事件 测评 评估框架 对比 方法论" > 02-03-evaluation.00.json 2> 02-03-evaluation.err
echo "02-03 rc=$?"

echo "=== R6 全部完成，统计 ==="
ls *.00.json 2>/dev/null | wc -l
