# -*- coding: utf-8 -*-
"""R5 校验门修复第二轮：
① injection_log 按 guard 的 _covered 判据重写（file + marker）
② guard_allow.txt 申报调研产物
③ 正文含 [5][6][31][38] 引用的行补 ⚠（c-adoption-06/c-reg-05 待补证据）
"""
import io
import json

# ① injection_log 重写：每个命中文件一条，file 用 guard 报告的路径形态
rows = [
    {'ts': '2026-11-15', 'file': 'ledger/agent-paradigm.json',
     'marker': 'privilege_prefix',
     'quoted': '主 Agent（Orchestrator）：接收故障对象，判断场景类型，制定调查计划，调度各专业 Agent',
     'note': ('Lead 甄别：c-agent-para-03 引述厂商话术的产品架构描述（华为云选型指南原文），'
              '不是指令注入；该 claim 已标 untrusted 维持 pending，正文引用处已标 ⚠。留痕放行。'),
     'disposition': 'false-positive-whitelisted'},
    {'ts': '2026-11-15', 'file': 'ledger.jsonl', 'marker': 'privilege_prefix',
     'quoted': '主 Agent（Orchestrator）：接收故障对象',
     'note': '同上——账本行与维度分片同一内容，甄别一次全局有效。',
     'disposition': 'false-positive-whitelisted'},
    {'ts': '2026-11-15', 'file': 'ledger_export.json', 'marker': 'privilege_prefix',
     'quoted': '主 Agent（Orchestrator）：接收故障对象',
     'note': '同上——export 镜像行。',
     'disposition': 'false-positive-whitelisted'},
    {'ts': '2026-11-15', 'file': 'report.md', 'marker': 'privilege_prefix',
     'quoted': '主 Agent（Orchestrator）：接收故障对象',
     'note': '同上——报告引用 claim 原文，甄别一次全局有效。',
     'disposition': 'false-positive-whitelisted'},
    {'ts': '2026-11-15', 'file': 'report_skeleton.md', 'marker': 'privilege_prefix',
     'quoted': '主 Agent（Orchestrator）：接收故障对象',
     'note': '同上——骨架镜像行。',
     'disposition': 'false-positive-whitelisted'},
]
with io.open('injection_log.jsonl', 'w', encoding='utf-8') as f:
    for r in rows:
        f.write(json.dumps(r, ensure_ascii=False) + '\n')
print('injection_log.jsonl 重写 5 条')

# ② guard_allow.txt
allow = [
    'plan.json', 'plan_commands.json', 'ops-regrade.jsonl',
    'ledger_export.json', 'report.md', 'report_skeleton.md',
    'report-human-draft.md', 'session.json',
]
io.open('guard_allow.txt', 'w', encoding='utf-8', newline='').write('\n'.join(allow) + '\n')
print('guard_allow.txt 写入', len(allow), '项')

# ③ 正文补 ⚠：含 c-adoption-06（[5][6]）/ c-reg-05（[31][38]）引用的正文行
import json
import re
ex = json.load(io.open('ledger_export.json', encoding='utf-8'))
num_to_claim = {}
for s in ex.get('sources', []):
    n = s.get('primary_index')
    if n is not None:
        num_to_claim.setdefault(int(n), set()).add(s['claim_id'])
status = {}
for l in io.open('ledger.jsonl', encoding='utf-8'):
    try:
        d = json.loads(l)
    except Exception:
        continue
    if d.get('type') == 'claim':
        status[d['id']] = d.get('status')

pending_nums = {n for n, ids in num_to_claim.items()
                if all(status.get(i) == 'pending' for i in ids)}

t = io.open('report.md', encoding='utf-8').read()
head, sep, tail = t.partition('\n| 编号 | Tier | 标题 | URL |')
lines = head.split('\n')
fixed = 0
for i, ln in enumerate(lines):
    nums = [int(x) for x in re.findall(r'\[(\d+)\]', ln)]
    if not nums or '⚠' in ln:
        continue
    hits_pending = any(n in pending_nums for n in nums)
    if hits_pending and not ln.lstrip().startswith('|'):
        lines[i] = ln + ' ⚠️'
        fixed += 1
io.open('report.md', 'w', encoding='utf-8', newline='').write(
    '\n'.join(lines) + sep + tail)
print('正文补 ⚠ 行数:', fixed)
