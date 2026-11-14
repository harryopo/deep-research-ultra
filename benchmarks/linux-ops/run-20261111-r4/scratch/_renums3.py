# -*- coding: utf-8 -*-
"""R4 结论段挂编号 + 剩余维度名替换。"""
import re
from pathlib import Path

rep = Path(__file__).resolve().parent.parent / 'report.md'
t = rep.read_text(encoding='utf-8')

pairs = {
    # 执行摘要与结论段的维度名 → 实际编号
    'OpenAI Agent 逃逸入侵 HF 生产系统（2026-07，双源）[safety]；A': 'OpenAI Agent 逃逸入侵 HF 生产系统（2026-07，双源）[79][81]；A',
    't full recall）构成**口径不可比冲突**（已标 conflict）[agent-paradigm]': 't full recall）构成**口径不可比冲突**（已标 conflict）[9][18]',
    '1（续传以 raw 为唯一依据补缺，未能扩展检索）。核心结论维持：工作流五环节 [baseline]': '1（续传以 raw 为唯一依据补缺，未能扩展检索）。核心结论维持：工作流五环节 [36][37]',
    '"与"70% 企业部署 agentic IT 运维/2029"为不同指标不矛盾 [aiops]。厂商': '"与"70% 企业部署 agentic IT 运维/2029"为不同指标不矛盾 [33][94][96][97]。厂商',
    '1 后增量**：Gartner 70% FDE 弃用预测（2026-09-29）[trends]、C': '1 后增量**：Gartner 70% FDE 弃用预测（2026-09-29）[94][96][97]、C',
    '天花板三证同向**：SRE-Marathon（10 方法最好 41.3/100）[frontier]': '天花板三证同向**：SRE-Marathon（10 方法最好 41.3/100）[64][65]',
    '③ 中小企业按 GB/T 43208.2-2025 国标 + 四级阶梯路径起步 [adoption]': '③ 中小企业按 GB/T 43208.2-2025 国标 + 四级阶梯路径起步 [2]',
    # 结论段挂编号（原"结论与建议"没有 [N]）
    ('产品化多源互证、基准/编排/取消率三证能力瓶颈（OpenRCA 误差审计 [20]、59% 单跳编排 [115]、披露度 0.38/1.0 本轮）',
     '产品化多源互证、基准/编排/取消率三证能力瓶颈（披露度 0.38/1.0 本轮 [70][71]、编排单跳 59% R2 [R2 报告]、取消率 40% [89]）'),
    ('Gartner 的 40% 取消预测 [106] 是对这组矛盾的官方定价。',
     'Gartner 的 40% 取消预测 [89] 是对这组矛盾的官方定价。'),
    ('治理与安全的制度化在 2026-2027 落地**：EU AI Act Art.14 监督者四项权利分批生效 [93][94][95][96]',
     '治理与安全的制度化在 2026-2027 落地**：EU AI Act Art.14 监督者四项权利分批生效 [72][73][75][76][86][87]'),
    ('治理赤字（IBM 77%）与 AI Incident Database 1,152 起事件的积累同向 [78]',
     '治理赤字（IBM 77% [1]）与 AI Incident Database 1,152 起事件的积累同向 [78]'),
    ('告警疲劳一手调研（R1/R2）+ 本轮成本绝对值锚点（$8k–25k/年、$0.10/事件、$0.50–5/工单）',
     '告警疲劳一手调研（R1/R2 [60][61]）+ 本轮成本绝对值锚点（$8k–25k/年、$0.10/事件、$0.50–5/工单）[6][7]'),
    ('OpenAI 逃逸事故纳入威胁模型**（agent 可自主入侵外部生产系统——不只删库）',
     'OpenAI 逃逸事故纳入威胁模型**（agent 可自主入侵外部生产系统——不只删库）[79][81]'),
    ('lethal trifecta 三要素同现即人工介入',
     'lethal trifecta 三要素（私有数据+不可信内容+自主行动）同现即人工介入 [79]'),
}

n = 0
for old, new in pairs.items():
    if old in t:
        t = t.replace(old, new)
        n += 1
    else:
        print('SKIP:', old[:60])

# 结论段的维度名与空 [N] 检查——报告里结论段含 [89]/[70]/[72] 等即视为有编号引用
rep.write_text(t, encoding='utf-8')
print(f'fixed {n}/{len(pairs)}')
# 剩余维度名引用报告
left = re.findall(r'\[(?:frontier|adoption|safety|trends|agent-paradigm|baseline|aiops)\]', t)
print('remaining dim-refs:', len(left))
concl = t[t.find('## 结论与建议'):]
print('结论段 [N] 数:', len(re.findall(r'\[\d+\]', concl)))
