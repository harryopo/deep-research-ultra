#!/bin/bash
# R6 v3 检索（Lead 精炼查询词，R5 v2 验证过的 ≤25 字形态）：
# v6.129 拼接产物过长（>40 字）被搜索引擎关键词稀释——精炼形态缺陷记 v6.131 待修。
cd "$(dirname "$0")"
export PYTHONIOENCODING=utf-8
R="/d/ai/claude code/skill开发/deep-research-ultra/skills/deep-research-ultra/scripts/research.py"

python "$R" "AI Act 执法 处罚 案例 成员国" --no-cache --format json --no-plan --sources bing-html --facet fact > 00-00-fact.00.json 2> 00-00-fact.err
echo "00-00 rc=$?"

python "$R" "AI Act 罚款 金额 企业 案例" --no-cache --format json --no-plan --sources bing-html --facet data > 00-01-data.00.json 2> 00-01-data.err
echo "00-01 rc=$?"

python "$R" "AI Act 执法 松懈 空转 批评" --no-cache --format json --no-plan --sources bing-html --facet counter > 00-02-counter.00.json 2> 00-02-counter.err
echo "00-02 rc=$?"

python "$R" "AI Act 执法 处罚 通报 最新" --no-cache --format json --no-plan --sources bing-html --facet fresh > 00-03-fresh.00.json 2> 00-03-fresh.err
echo "00-03 rc=$?"

python "$R" "AIOpsLab RCAEval 评测框架 使用方法" --no-cache --format json --no-plan --sources bing-html --facet fact > 01-00-fact.00.json 2> 01-00-fact.err
echo "01-00 rc=$?"

python "$R" "SRE-Marathon benchmark 分数 复现" --no-cache --format json --no-plan --sources bing-html --facet data > 01-01-data.00.json 2> 01-01-data.err
echo "01-01 rc=$?"

python "$R" "Agent 评测基准 复现失败 环境问题 吐槽" --no-cache --format json --no-plan --sources bing-html --facet counter > 01-02-counter.00.json 2> 01-02-counter.err
echo "01-02 rc=$?"

python "$R" "Agent 评测框架 对比 选型 方法论" --no-cache --format json --no-plan --sources bing-html --facet evaluation > 01-03-evaluation.00.json 2> 01-03-evaluation.err
echo "01-03 rc=$?"

python "$R" "AI 事故数据库 AISI 通报 机制" --no-cache --format json --no-plan --sources bing-html --facet fact > 02-00-fact.00.json 2> 02-00-fact.err
echo "02-00 rc=$?"

python "$R" "AI 安全事件 数量 统计 2026" --no-cache --format json --no-plan --sources bing-html --facet data > 02-01-data.00.json 2> 02-01-data.err
echo "02-01 rc=$?"

python "$R" "AI 事故 报告缺口 漏报 批评" --no-cache --format json --no-plan --sources bing-html --facet counter > 02-02-counter.00.json 2> 02-02-counter.err
echo "02-02 rc=$?"

python "$R" "AI 安全测评 框架 对比 方法论" --no-cache --format json --no-plan --sources bing-html --facet evaluation > 02-03-evaluation.00.json 2> 02-03-evaluation.err
echo "02-03 rc=$?"

echo "=== R6 v3 完成，统计 ==="
ls *.00.json 2>/dev/null | wc -l
