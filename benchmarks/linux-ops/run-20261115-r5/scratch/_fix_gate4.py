# -*- coding: utf-8 -*-
"""R5 修复第四轮：先 readlines() 关句柄再跑 subprocess（Windows os.replace 需独占）。
12 条〔X——待补档〕→〔X〕改写 + c-adoption-06/c-reg-05 升 verified，逐条验证 rc=0。
"""
import io
import json
import subprocess
import sys

LEDGER = '../../../skills/deep-research-ultra/scripts/ledger.py'

ids = ['c-adoption-05', 'c-adoption-06', 'c-agent-para-01', 'c-agent-para-02',
       'c-agent-para-06', 'c-bench-01', 'c-landscape-01', 'c-landscape-02',
       'c-landscape-04', 'c-landscape-05', 'c-reg-04', 'c-reg-05']

# 先读完关闭句柄
lines = io.open('ledger.jsonl', encoding='utf-8').read().splitlines()
claims = {}
for ln in lines:
    try:
        d = json.loads(ln)
    except Exception:
        continue
    if d.get('type') == 'claim' and d.get('id') in ids:
        claims[d['id']] = d

n = fail = 0
for cid in ids:
    d = claims.get(cid)
    if not d or '——存档通道错配，待补档〕' not in d.get('text', ''):
        continue
    new_text = d['text'].replace('——存档通道错配，待补档〕', '〕')
    p = subprocess.run([sys.executable, LEDGER, 'set-status', '--ledger', '.',
                        '--claim-id', cid, '--text', new_text],
                       capture_output=True)
    out = p.stdout.decode('utf-8', errors='replace')
    if p.returncode == 0 and '已更新 1 条' in out:
        n += 1
    else:
        fail += 1
        print('FAIL', cid, p.returncode, out[:80],
              p.stderr.decode('utf-8', errors='replace')[-120:])
print(f'改写成功 {n} / 失败 {fail}')

# 升 verified
p = subprocess.run([sys.executable, LEDGER, 'set-status', '--ledger', '.',
                    '--claim-id', 'c-adoption-06,c-reg-05', '--status', 'verified'],
                   capture_output=True)
print('升级:', p.stdout.decode('utf-8', errors='replace')[-100:],
      p.stderr.decode('utf-8', errors='replace')[-200:])
