# -*- coding: utf-8 -*-
"""R6 校验门修复：guard_allow + pending-only 编号补 ⚠ + 选型豁免声明。"""
import io
import json
import re

# guard_allow.txt
allow = ['plan.json', 'plan_commands.json', 'ops-regrade.jsonl',
         'report_skeleton.md', 'report-human-draft.md', 'session.json']
io.open('guard_allow.txt', 'w', encoding='utf-8', newline='').write('\n'.join(allow) + '\n')
print('guard_allow.txt 写入', len(allow), '项')

# 选型豁免声明（仓库链接只出现在证据节）
t = io.open('report.md', encoding='utf-8').read()
if '选型调研' not in t:
    t = t.replace('# Linux 运维与 Agent 时代运维智能化（第六轮基准 · 增量面）\n',
                  '# Linux 运维与 Agent 时代运维智能化（第六轮基准 · 增量面）\n\n选型调研: 否\n')

# pending-only 编号补 ⚠
claims, ex = {}, json.load(io.open('ledger_export.json', encoding='utf-8'))
for ln in io.open('ledger.jsonl', encoding='utf-8'):
    try:
        d = json.loads(ln)
    except Exception:
        continue
    if d.get('type') == 'claim':
        claims[d['id']] = d.get('status')
num_claims = {}
for s in ex.get('sources', []):
    n = s.get('primary_index')
    if n is not None:
        num_claims.setdefault(int(n), set()).add(claims.get(s['claim_id']))
pending_only = {n for n, sts in num_claims.items() if sts == {'pending'}}
print('pending-only 编号:', sorted(pending_only))

head, sep, tail = t.partition('\n| 编号 | Tier | 标题 | URL |')
lines = head.split('\n')
fixed = 0
for i, ln in enumerate(lines):
    nums = [int(x) for x in re.findall(r'\[(\d+)\]', ln)]
    if not nums or '⚠' in ln or ln.lstrip().startswith('|'):
        continue
    if any(n in pending_only for n in nums):
        lines[i] = ln + ' ⚠️'
        fixed += 1
io.open('report.md', 'w', encoding='utf-8', newline='').write(
    '\n'.join(lines) + sep + tail)
print('正文补 ⚠ 行数:', fixed)
