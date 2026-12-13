#!/bin/bash
# R7 B 侧检索（Lead 按 v6.131 告警精炼 ≤25 字；引擎已恢复用 duckduckgo,baidu-serp 双引擎）
cd "$(dirname "$0")"
mkdir -p ../raw
export PYTHONIOENCODING=utf-8
R="/d/ai/claude code/skill开发/deep-research-ultra/skills/deep-research-ultra/scripts/research.py"

python "$R" "SRE Agent 能力对比 Azure Datadog Dynatrace" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet fact > 00-00-fact.00.json 2> 00-00-fact.err
echo "00-00 rc=$?"

python "$R" "AI SRE 工具 定价 credits 对比" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet data > 00-01-data.00.json 2> 00-01-data.err
echo "00-01 rc=$?"

python "$R" "AI 运维选型 误区 厂商锁定 批评" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet counter > 00-02-counter.00.json 2> 00-02-counter.err
echo "00-02 rc=$?"

python "$R" "开源 AIOps 栈 Prometheus Keep SigNoz Robusta" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet fact > 01-00-fact.00.json 2> 01-00-fact.err
echo "01-00 rc=$?"

python "$R" "开源运维工具 停维护 弃坑 风险" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet counter > 01-01-counter.00.json 2> 01-01-counter.err
echo "01-01 rc=$?"

python "$R" "AIOps 落地 分阶段 实施步骤 方法" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet fact > 02-00-fact.00.json 2> 02-00-fact.err
echo "02-00 rc=$?"

python "$R" "AIOps 失败率 数据 统计 调研" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet data > 02-01-data.00.json 2> 02-01-data.err
echo "02-01 rc=$?"

python "$R" "AIOps 落地失败 复盘 教训 反例" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet counter > 02-02-counter.00.json 2> 02-02-counter.err
echo "02-02 rc=$?"

python "$R" "AI 运维 生产案例 降本增效 实录" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet fact > 03-00-fact.00.json 2> 03-00-fact.err
echo "03-00 rc=$?"

python "$R" "SRE Agent 产品 GA 最新发布" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet fresh > 03-01-fresh.00.json 2> 03-01-fresh.err
echo "03-01 rc=$?"

python "$R" "运维 Agent 开源项目 GitHub 活跃度" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet data > 04-00-data.00.json 2> 04-00-data.err
echo "04-00 rc=$?"

python "$R" "AI Agent 运维 人工审批 分级自治 治理" --no-cache --format json --no-plan --sources duckduckgo,baidu-serp --facet fact > 04-01-fact.00.json 2> 04-01-fact.err
echo "04-01 rc=$?"

echo "=== R7 B 侧检索完成，统计 ==="
ls *.00.json 2>/dev/null | wc -l
