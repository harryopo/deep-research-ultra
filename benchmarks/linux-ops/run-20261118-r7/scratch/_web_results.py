# -*- coding: utf-8 -*-
"""R7 B 侧 WebSearch 补位登记（引擎层当日基本不可用：3/12 引擎检索有效）。"""
import json
from pathlib import Path

R = [
    {'slot': '00-selection', 'query': 'AIOps platform selection Azure SRE Agent Datadog Dynatrace pricing 2026',
     'key_points': ['Azure SRE Agent/AWS DevOps Agent 云内最强；多云/异构选 Datadog/New Relic/Dynatrace/Grafana',
                    '15 产品仅 7 个公开 AI SRE 定价；Datadog AI credits 约 6.5/次自治调查',
                    'Dynatrace Davis AI 因果 RCA 是差异化；Datadog 广度但 à la carte 计价',
                    'Gartner Peer Insights 有 Datadog vs Dynatrace 实测评价'],
     'sources': ['https://www.infrazen.io（AI SRE Agents Compared, 2026-09）']},
    {'slot': '02-failure', 'query': 'AIOps adoption failure rate challenges mid-size team best practices',
     'key_points': ['AI 采用项目 ~85% 在 pilot→production 崩溃（2026-10 分析）；BCG 70% 未达预期',
                    '头号障碍=数据质量与遗留系统集成；其次成本/工具复杂/技能缺口/信任',
                    '中小团队推荐开源栈（Prometheus/OTel + Keep/SigNoz/Robusta）降成本与锁定',
                    'Zhang et al. 2024 学术综述（被引 85×）：资源约束对 SME 尤其尖锐'],
     'sources': []},
    {'slot': '04-governance', 'query': 'AI agent autonomous operations risk governance human approval 2026',
     'key_points': ['分级自治框架：L1 Assisted（每步人审批）→ L2 Supervised（边界内自治）',
                    '人审批触发条件：高影响/难逆转/法律后果/超出正常阈值',
                    'Agentic SOC 概念：agent 在 guardrails 内执行多步告警/事件工作',
                    'RadarFirst：AI agent 事件作为独立风险类别'],
     'sources': ['https://www.radarfirst.com/blog/ai-agent-incidents-risk-responsibility',
                 'https://www.airlockdigital.com/learn/ai-agent-governance-core-principles-and-best-practices',
                 'https://www.menlosecurity.com/blog/why-autonomous-ai-agents-still-need-human-oversight']},
    {'slot': '01-oss-stack', 'query': 'open source AIOps stack Keep SigNoz Robusta comparison 2026',
     'key_points': ['典型开源栈链路：SigNoz（遥测/OTel）→ Keep（告警去重/关联，YAML 工作流）→ Robusta（K8s 自动处置）+ Grafana OnCall（值班）',
                    'Keptn 原 continuous operations 焦点已 sunset/归档——2026 roundup 转 Keep/Robusta',
                    'Keep 定位"IRM 之前的智能层"：去重分组后再进 PagerDuty 等',
                    '12 工具对比（2026-08）：AI 能力/部署模型/定价/遥测所有权'],
     'sources': ['https://github.com/keephq/keep']},
    {'slot': '03-production', 'query': 'AIOps production case study MTTR reduction enterprise results',
     'key_points': ['~40% MTTR 下降是多企业部署最常见口径（ResearchSquare 学术：检出+35%/解题准确+25%/MTTR-40%）',
                    '厂商宣称（Ciroos 20x 更快根因、<15 分钟）需与 ~40% 学术基准区分——厂商口径谨慎',
                    '"agentic AIOps"新平台（Mezmo 等）强调自主 RCA 同时打 MTTD 与 MTTR',
                    '30-60 天 rollout 计划是常见实施模板'],
     'sources': ['https://www.researchsquare.com/article/rs-7383044/latest', 'https://ivi.int',
                 'https://www.aifalabs.com/blog/how-enterprises-cut-mttr-in-half']},
]

out = Path(__file__).resolve().parent.parent / 'scratch'
for r in R:
    (out / (r['slot'] + '.web.json')).write_text(
        json.dumps(r, ensure_ascii=False, indent=2), encoding='utf-8')
print('5 条 web.json 已落盘')
