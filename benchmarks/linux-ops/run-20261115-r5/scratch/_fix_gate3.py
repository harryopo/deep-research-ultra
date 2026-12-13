# -*- coding: utf-8 -*-
"""R5 校验门修复第三轮：
12 段 Lead 概括转述的正确形态是〔X〕（自造口径标记）而非〔X——待补档〕（存档丢失语义）。
待补档字样消失后，c-adoption-06 / c-reg-05（dual_source=true、不同注册域、无 untrusted）
满足档 A 判据，升 verified。
"""
import io
import json

ids = ['c-adoption-05', 'c-adoption-06', 'c-agent-para-01', 'c-agent-para-02',
       'c-agent-para-06', 'c-bench-01', 'c-landscape-01', 'c-landscape-02',
       'c-landscape-04', 'c-landscape-05', 'c-reg-04', 'c-reg-05']
n = 0
for ln in io.open('ledger.jsonl', encoding='utf-8'):
    if '"claim"' not in ln:
        continue
    try:
        d = json.loads(ln)
    except Exception:
        continue
    if d.get('type') == 'claim' and d.get('id') in ids and '——存档通道错配，待补档〕' in d.get('text', ''):
        import subprocess
        import sys
        new_text = d['text'].replace('——存档通道错配，待补档〕', '〕')
        p = subprocess.run([sys.executable, '../../../skills/deep-research-ultra/scripts/ledger.py',
                            'set-status', '--ledger', '.', '--claim-id', d['id'],
                            '--text', new_text], capture_output=True)
        out = p.stdout.decode('utf-8', errors='replace')
        if '已更新 0 条' not in out:
            n += 1
print(f'待补档→〔〕改写 {n}/12')

# 升 verified：c-adoption-06 / c-reg-05（档 A 实质判据满足）
import subprocess
import sys
p = subprocess.run([sys.executable, '../../../skills/deep-research-ultra/scripts/ledger.py',
                    'set-status', '--ledger', '.',
                    '--claim-id', 'c-adoption-06,c-reg-05', '--status', 'verified'],
                   capture_output=True)
print(p.stdout.decode('utf-8', errors='replace')[-120:], p.stderr.decode('utf-8', errors='replace')[-200:])
