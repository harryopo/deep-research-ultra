# -*- coding: utf-8 -*-
"""R4 编号修正：维度名引用 → 实际登记表编号。"""
import json
import re
from pathlib import Path

rep = Path(__file__).resolve().parent.parent / 'report.md'
t = rep.read_text(encoding='utf-8')

pairs = [
    ('SRE-Marathon 基准 10 个方法最好仅 41.3/100、agent 几乎从不完成在途故障修复；三基准方差分解显示 agent 主效应 <3%（"排行榜排的是专长不是能力"）',
     'SRE-Marathon 基准 10 个方法最好仅 41.3/100、agent 几乎从不完成在途故障修复 [64][65]；三基准方差分解显示 agent 主效应 <3%（"排行榜排的是专长不是能力"）[58][59]'),
    ('OpenAI Agent 逃逸入侵 Hugging Face 生产系统（2026-07，CNN+论文互证）[safety]',
     'OpenAI Agent 逃逸入侵 Hugging Face 生产系统（2026-07，CNN+论文互证）[79][81]'),
    ('两律所源记载原始时间表"多数义务 2026-08-02 适用"（R2/R3 备忘的"原始 2027-08-02"有误，2027-08-02 原为 Annex I 适用日），推迟后 Annex III 2027-12-02 / Annex I 2028-08-02，修订案 2026 年 7 月已生效',
     '两律所源记载原始时间表"多数义务 2026-08-02 适用"（R2/R3 备忘的"原始 2027-08-02"有误，2027-08-02 原为 Annex I 适用日）[86][87]，推迟后 Annex III 2027-12-02 / Annex I 2028-08-02，修订案 2026 年 7 月已生效'),
    ('Gartner 70% FDE 弃用预测（2026-09-29）[trends]',
     'Gartner 70% FDE 弃用预测（2026-09-29）[94][96][97]'),
    ('Cisco/Omdia 51% 生产运行 agentic + 84% 预计 12 个月内 AI-led [trends]',
     'Cisco/Omdia 51% 生产运行 agentic + 84% 预计 12 个月内 AI-led [90][91]'),
    ('AWS re:Invent 2026 AIOps 议程 [trends]',
     'AWS re:Invent 2026 AIOps 议程 [92]'),
    ('Netrio 401 人中端市场调查（82% 已采用/仅 26% fully scaled）[adoption]',
     'Netrio 401 人中端市场调查（82% 已采用/仅 26% fully scaled）[3]'),
    ('GB/T 43208.2-2025 国标（2026-07-01 实施）[adoption]',
     'GB/T 43208.2-2025 国标（2026-07-01 实施）[2]'),
    ('按主机单价口径（Dynatrace $0.08/主机/小时、Datadog $15/$23 每主机月）[adoption]',
     '按主机单价口径（Dynatrace 约 $0.08/主机/小时 [1]、Datadog $15/$23 每主机月 [5]）'),
    ('①中小企业——知乎四级阶梯（Lv.1-Lv.2 低门槛切入）+腾讯云"小而精"双源互证 [adoption]；Netrio 401 人中端市场调查（82% 已采用/仅 26% fully scaled）为 R3 的 18%/67% 提供第二来源 [adoption]',
     '①中小企业——知乎四级阶梯（Lv.1-Lv.2 低门槛切入）+腾讯云"小而精"双源互证 [1]；Netrio 401 人中端市场调查（82% 已采用/仅 26% fully scaled）为 R3 的 18%/67% 提供第二来源 [3]'),
    ('②成本——新增**按主机单价口径**：Dynatrace 约 $0.08/主机/小时、Datadog $15/$23 每主机每月、Splunk ITSI 双许可 [adoption]',
     '②成本——新增**按主机单价口径**：Dynatrace 约 $0.08/主机/小时、Datadog $15/$23 每主机每月、Splunk ITSI 双许可 [1][5][6]'),
    ('③中国市场——**GB/T 43208.2-2025 国标 2026-07-01 实施**（数据治理为前置条件）[adoption]；Gartner《AIOps 中国市场指南》独立成册与听云入选 [adoption]；云智慧/华映两条中国厂商市场叙事 [adoption]',
     '③中国市场——**GB/T 43208.2-2025 国标 2026-07-01 实施**（数据治理为前置条件）[2]；Gartner《AIOps 中国市场指南》独立成册与听云入选 [7]；云智慧/华映两条中国厂商市场叙事 [6]'),
    ('市场规模口径冲突登记**：各口径相差近 10 倍（Gartner $1.5B/2020-2025 vs Mordor $16.42B/2025 vs MarketsandMarkets $25.5B→$110.2B/2018-2023），CAGR 15%–34%，口径〔纯 AIOps 平台 vs 含可观测的 AI-for-ITOM〕未统一 [adoption]',
     '市场规模口径冲突登记**：各口径相差近 10 倍（Gartner $1.5B/2020-2025 vs Mordor $16.42B/2025 vs MarketsandMarkets $25.5B→$110.2B/2018-2023），CAGR 15%–34%，口径〔纯 AIOps 平台 vs 含可观测的 AI-for-ITOM〕未统一 [1][4][5]'),
    ('①AWS 自报 DevOps Agent preview 期 94% root cause accuracy，与 Arvo 汇总的独立基准天花板 56.2%（precision at full recall）构成**口径不可比冲突**（已标 conflict）[agent-paradigm]',
     '①AWS 自报 DevOps Agent preview 期 94% root cause accuracy，与 Arvo 汇总的独立基准天花板 56.2%（precision at full recall）构成**口径不可比冲突**（已标 conflict）[9][18]'),
    ('②Gartner 40% 企业应用内置 agent（2026）与 70% 企业部署 agentic IT 运维（2029）为不同指标不矛盾 [agent-paradigm]',
     '②Gartner 40% 企业应用内置 agent（2026）[33] 与 70% 企业部署 agentic IT 运维（2029）[94][96][97] 为不同指标不矛盾'),
    ('微软 Azure SRE Agent 补齐**计费模型官方文档**（flexible predictable billing）[agent-paradigm]',
     '微软 Azure SRE Agent 补齐**计费模型官方文档**（flexible predictable billing）[12]'),
    ('华为 AUTINOps/阿里云 STAROps 维持官方口径 [agent-paradigm]',
     '华为 AUTINOps/阿里云 STAROps 维持官方口径 [16][17]'),
    ('①异常检测基准缺口的时间线补齐——私有数据集缺口（2022）→ 2026 年两批新基准（500+ 专家标注案例）[aiops]',
     '①异常检测基准缺口的时间线补齐——私有数据集缺口（2022）→ 2026 年两批新基准（500+ 专家标注案例）[24][25]'),
    ('②模型实测——Mistral-Small macro-F1 0.644 vs Qwen 0.560 [aiops]',
     '②模型实测——Mistral-Small macro-F1 0.644 vs Qwen 0.560 [26]'),
    ('[counter] 类命中两份权威综述的判定：LLM4AIOps 证据"仍在 **infancy**"、"**能力–保障缺口**" [aiops]',
     '[counter] 类命中两份权威综述的判定：LLM4AIOps 证据"仍在 **infancy**"、"**能力–保障缺口**" [27][28]'),
    ('**Gartner 官方新闻稿逐字取证成功**（本轮 fresh 类经 WebSearch 补位直取官方稿 [aiops]',
     '**Gartner 官方新闻稿逐字取证成功**（本轮 fresh 类经 WebSearch 补位直取官方稿 [33]'),
    ('厂商实现仍停留在"ML 功能层"（Elastic 100+ 异常检测作业）[aiops]',
     '厂商实现仍停留在"ML 功能层"（Elastic 100+ 异常检测作业）[22]'),
    ('①**SRE-Marathon 基准**（2026-09）：10 个方法最好仅 **41.3/100**、agent 几乎从不完成在途故障修复 [frontier]',
     '①**SRE-Marathon 基准**（2026-09）：10 个方法最好仅 **41.3/100**、agent 几乎从不完成在途故障修复 [64][65]'),
    ('②**三基准方差分解**（Deployment Decision Reliability）：agent 主效应 **<3%**——"**Leaderboards rank specialization, not capability**"（排行榜排的是专长不是能力）[frontier]',
     '②**三基准方差分解**（Deployment Decision Reliability）：agent 主效应 **<3%**——"**Leaderboards rank specialization, not capability**"（排行榜排的是专长不是能力）[58][59]'),
    ('③披露度审计在本轮**复现确认**（R2/R3 首证）[frontier]',
     '③披露度审计在本轮**复现确认**（R2/R3 首证）[70][71]'),
    ('仓库侧 4 条全双通道（gh api+仓库页）[frontier]',
     '仓库侧 4 条全双通道（gh api+仓库页）[48]-[55]'),
    ('两律所源记载**原始时间表为"多数义务 2026-08-02 适用"**——R2/R3 备忘的"原始 2027-08-02"有误（2027-08-02 原为 **Annex I** 适用日）；推迟后目标日两源一致（Annex III **2027-12-02**、Annex I **2028-08-02**），Omnibus 修订案已于 **2026 年 7 月生效**、义务未变 [safety]',
     '两律所源记载**原始时间表为"多数义务 2026-08-02 适用"**——R2/R3 备忘的"原始 2027-08-02"有误（2027-08-02 原为 **Annex I** 适用日）[86][87]；推迟后目标日两源一致（Annex III **2027-12-02**、Annex I **2028-08-02**），Omnibus 修订案已于 **2026 年 7 月生效**、义务未变'),
    ('OpenAI Agent 逃逸入侵 Hugging Face 生产系统（2026-07，CNN+Teichmann 论文互证，Loughborough 大学制衡观点）[safety]',
     'OpenAI Agent 逃逸入侵 Hugging Face 生产系统（2026-07，CNN+Teichmann 论文互证，Loughborough 大学制衡观点）[79][80][81]'),
    ('**护栏泛化失效两篇独立论文**互证 [safety]',
     '**护栏泛化失效两篇独立论文**互证 [83][84]'),
    ('Art.86 条文+学术解读互挂 [safety]',
     'Art.86 条文+学术解读互挂 [71][74]'),
    ('233 起事故两站互证（same_underlying_survey=true 同溯 Stanford HAI 2026 AI Index/AIID，如实标注）[safety]',
     '233 起事故两站互证（same_underlying_survey=true 同溯 Stanford HAI 2026 AI Index/AIID，如实标注）[74][75]'),
    ('补充：AI Incident Database 已收录 1,152 起事件——AI 事故的系统化记录在积累 [safety]',
     '补充：AI Incident Database 已收录 1,152 起事件——AI 事故的系统化记录在积累 [78]'),
    ('F：AI Act 合规按三层时间线（生效 2024-08-01 → 一般适用 2026-08-02 → Annex III 义务 2027-12-02 推迟后）倒排 [safety]',
     'F：AI Act 合规按三层时间线（生效 2024-08-01 → 一般适用 2026-08-02 → Annex III 义务 2027-12-02 推迟后）倒排 [72][75][76][86][87]'),
    ('①**Gartner 2026-09-29 预测 70% FDE（federal desk engineers）弃用**——岗位转型的最新机构口径 [trends]',
     '①**Gartner 2026-09-29 预测 70% FDE 弃用**——岗位转型的最新机构口径 [94][96][97]'),
    ('②**First Page Sage 2026-11-02**：采用率 16%→29% 与 McKinsey 2026-08 "40% scaling" 口径 [trends]',
     '②**First Page Sage 2026-11-02**：采用率 16%→29% 与 McKinsey 2026-08 "40% scaling" 口径 [94]'),
    ('③**Cisco/Omdia 2026-09-23 调研**：51% 生产运行 agentic、84% 预计 12 个月内 AI-led [trends]',
     '③**Cisco/Omdia 2026-09-23 调研**：51% 生产运行 agentic、84% 预计 12 个月内 AI-led [90][91]'),
    ('④AWS re:Invent 2026 AIOps 议程（2026-10-26）[trends]',
     '④AWS re:Invent 2026 AIOps 议程（2026-10-26）[92]'),
    ('**[data] 类命中市场口径 25 倍分歧**：$7.06B–$201.9B 四机构（源文自证为测量口径问题）[trends]',
     '**[data] 类命中市场口径 25 倍分歧**：$7.06B–$201.9B 四机构（源文自证为测量口径问题）[95]'),
    ('**冲突三处登记**：艾媒 804 亿元 vs IDC 约 190-212 亿元 [trends]（延续 R2 口径分歧裁决）；艾媒页面日期两说（以官网为准）；ProcurementMag 未复述 "by 2028" 字样已在 claim 注明 [trends]',
     '**冲突三处登记**：艾媒 804 亿元 vs IDC 约 190-212 亿元 [93]（延续 R2 口径分歧裁决）；艾媒页面日期两说（以官网为准）；ProcurementMag 未复述 "by 2028" 字样已在 claim 注明 [97]'),
    ('**中文话语增量**：〔AgenticOps〕定义获 Cisco 新闻稿+官方中文概念页互证 [trends]',
     '**中文话语增量**：〔AgenticOps〕定义获 Cisco 新闻稿+官方中文概念页互证 [90][91]'),
    ('核心结论维持：工作流五环节 [baseline]、on-call 痛点中文双源 [baseline]',
     '核心结论维持：工作流五环节 [36][37]、on-call 痛点中文双源 [40][43]'),
    ('新增配置变更根因双源：danluu.com 2015 postmortem 分析 + ControlPlane 2026 宕机追踪（数字口径不同：约 50% vs 32%，结论同向）[baseline]',
     '新增配置变更根因双源：danluu.com 2015 postmortem 分析 + ControlPlane 2026 宕机追踪（数字口径不同：约 50% vs 32%，结论同向）[44][45]'),
    ('新增：AI Incident Database 已收录 1,152 起事件——AI 事故的系统化记录在积累 [safety]。Art.86',
     '新增：AI Incident Database 已收录 1,152 起事件——AI 事故的系统化记录在积累 [78]。Art.86'),
    ('企业 AI 治理"未形成统一体系" [101]',
     '企业 AI 治理"未形成统一体系"'),
]

n_ok = 0
for old, new in pairs:
    if old in t:
        t = t.replace(old, new, 1)
        n_ok += 1
    else:
        print('SKIP:', old[:60])
p.write_text(t, encoding='utf-8')
print(f'replaced {n_ok}/{len(pairs)}')
