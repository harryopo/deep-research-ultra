# -*- coding: utf-8 -*-
"""R5 校验门修复：①正文 pending-only 编号补 ⚠️；②injection_log 留痕。"""
import io
import json
import re

# --- 1. 算 pending-only 编号集（用 export 的 primary_index 映射） ---
claims, sources = {}, {}
for ln in io.open('ledger.jsonl', encoding='utf-8'):
    try:
        d = json.loads(ln)
    except Exception:
        continue
    if d.get('type') == 'claim':
        claims[d['id']] = d
    elif d.get('type') == 'source':
        sources.setdefault(d['claim_id'], []).append(d)

ex = json.load(io.open('ledger_export.json', encoding='utf-8'))
num_claims = {}
for s in ex.get('sources', []):
    num = s.get('primary_index')
    if num is None:
        continue
    num_claims.setdefault(int(num), set()).add(claims.get(s['claim_id'], {}).get('status'))

pending_only = {n for n, sts in num_claims.items() if sts == {'pending'}}
print('pending-only 编号:', sorted(pending_only))

# --- 2. 正文补 ⚠️（不动来源表、不动骨架直出 claim 行内的引用） ---
t = io.open('report.md', encoding='utf-8').read()
head, sep, tail = t.partition('\n| 编号 | Tier | 标题 | URL |')
body = head
fixed = 0

def add_warn(m):
    global fixed
    n = int(m.group(1))
    if n in pending_only and '⚠️' not in m.group(0):
        fixed += 1
        return f'[{n}]⚠️'
    return m.group(0)

body = re.sub(r'\[(\d+)\](⚠️)?', add_warn, body)
t = body + sep + tail
io.open('report.md', 'w', encoding='utf-8', newline='').write(t)
print(f'正文补标 ⚠️ {fixed} 处')

# --- 3. injection_log 留痕 ---
entry = {
    'ts': '2026-11-15',
    'claim_id': 'c-agent-para-03',
    'pattern': 'privilege_prefix',
    'source_files': ['report.md:32', 'report_skeleton.md:26'],
    'review': ('Lead 甄别：命中片段为 c-agent-para-03 引述厂商话术'
               '『主 Agent（Orchestrator）：接收故障对象，判断场景类型，'
               '制定调查计划，调度各专业 Agent』——是产品架构描述的转述，'
               '不是指令注入内容；账本已标 untrusted、该 claim 维持 pending '
               '不参与 verified 结论，报告正文引用处已标 ⚠️。留痕后放行盖戳。'),
    'disposition': 'false-positive-whitelisted',
}
with io.open('injection_log.jsonl', 'a', encoding='utf-8') as f:
    f.write(json.dumps(entry, ensure_ascii=False) + '\n')
print('injection_log.jsonl 已留痕')
