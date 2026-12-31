#!/usr/bin/env python3
"""policy_slots.py — 政策六槽「字段层」判定（v6.158.23；外部评审 §9.2 政策 profile 扩展）

外部评审：完整的字段层六槽是 P2，**六槽应作为政策类研究协议的扩展**，
不应污染通用证据账本。所以这里只在账本已有的记录上做一层「报价单」：

- `claim['slots']`：作者给这条政策 claim 填的六槽取值（槽名见 profiles/policy.json：
  doc_number / issuer / published_at / effective_at / effectiveness / region）
- `support['slot']`：这条 quote→span 锚定的是哪一槽（ledger.add_support(..., slot=…)）
- `support['quote_verified']`：只有 True（引文在 raw 原文逐字命中、span 落在冻结文本上）
  的 support 才算「支撑」

逐槽判态（status）：

| status     | 含义 |
|------------|------|
| supported  | 值非空 + 至少一条已核 support 锚定该槽 |
| unverified | 值非空 + 没有已核 support 锚定（「填了但没锚到原文段」） |
| missing    | 必填槽没有值 |
| absent     | 非必填槽没有值（不算缺口） |

只评估「填过 slots 或有 support 标了 slot」的 claim（六槽是 opt-in 的字段层）。
不改 grade_claim / validate_report 的任何判据；这是给 support_report 与人读诊断
用的字段层清单。

用法:
    python policy_slots.py --ledger <dir> [--profile policy] [--json]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

SCHEMA_VERSION = 1


def slot_report(claims: Sequence[Dict[str, Any]],
                supports: Sequence[Dict[str, Any]],
                profile: Dict[str, Any]) -> Dict[str, Any]:
    """逐 claim × 逐槽的字段层状态表。结构稳定，给人读也给程序读。"""
    import profile as PF
    fields = PF.field_template(profile)
    req = set(PF.required_slot_keys(profile))

    by_claim: Dict[str, List[Dict[str, Any]]] = {}
    for sp in supports or []:
        if isinstance(sp, dict):
            cid = str(sp.get('claim_id') or '')
            if cid:
                by_claim.setdefault(cid, []).append(sp)

    status_counts = {'supported': 0, 'unverified': 0, 'missing': 0, 'absent': 0}
    gap_counts: Dict[str, int] = {}
    out_claims: List[Dict[str, Any]] = []

    for c in claims or []:
        cid = str(c.get('id') or '')
        declared = c.get('slots') if isinstance(c.get('slots'), dict) else {}
        sup = by_claim.get(cid, [])
        if not declared and not any(str(s.get('slot') or '') for s in sup):
            continue                    # 没填过槽：不属于字段层
        rows: Dict[str, Dict[str, Any]] = {}
        gaps: List[str] = []
        for f in fields:
            key = f['key']
            if not key:
                continue
            val = str(declared.get(key) or '').strip()
            anchors = [str(s.get('source_url') or '') for s in sup
                       if str(s.get('slot') or '') == key and s.get('quote_verified')]
            anchors = [a for a in dict.fromkeys(anchors) if a]
            if not val:
                status = 'missing' if key in req else 'absent'
            elif anchors:
                status = 'supported'
            else:
                status = 'unverified'
            status_counts[status] = status_counts.get(status, 0) + 1
            if status in ('missing', 'unverified'):
                gaps.append(key)
                gap_counts[key] = gap_counts.get(key, 0) + 1
            rows[key] = {'label': f['label'], 'value': val,
                         'status': status, 'sources': anchors}
        out_claims.append({'claim_id': cid, 'text': str(c.get('text') or '')[:80],
                           'slots': rows, 'gaps': gaps, 'ok': not gaps})

    return {
        'schema_version': SCHEMA_VERSION,
        'profile': str(profile.get('name') or ''),
        'slots': [{'key': f['key'], 'label': f['label'], 'required': f['required']}
                  for f in fields if f['key']],
        'claims': out_claims,
        'summary': {'claims': len(out_claims),
                    'ok': sum(1 for c in out_claims if c['ok']),
                    'status_counts': status_counts,
                    'gaps': gap_counts},
    }


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description='政策六槽字段层：逐 claim 看每个槽填没填、有没有逐字 support 锚定')
    ap.add_argument('--ledger', required=True, help='账本目录')
    ap.add_argument('--profile', default='policy', help='协议名或路径（缺省 policy）')
    ap.add_argument('--json', action='store_true', help='输出机器可读 JSON')
    args = ap.parse_args(argv)

    from ledger import ResearchLedger
    import profile as PF
    prof = PF.load_profile(args.profile)
    led = ResearchLedger(args.ledger)
    rep = slot_report(led.claims(), led.supports(), prof)
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0
    print(f"政策六槽字段层（{rep['profile']}）：{rep['summary']['claims']} 条 claim，"
          f"全槽通过 {rep['summary']['ok']} 条")
    for c in rep['claims']:
        flag = '[OK]' if c['ok'] else '[WARN]'
        print(f"  {flag} {c['claim_id']} 缺口: {','.join(c['gaps']) or '无'}")
        for key, row in c['slots'].items():
            print(f"      {key:<14} [{row['status']:<10}] {row['value'][:40]}")
    gaps = rep['summary']['gaps']
    if gaps:
        print('  缺槽统计：' + '、'.join(f'{k}×{v}' for k, v in gaps.items()))
    return 0


if __name__ == '__main__':
    try:
        from console import force_utf8
        force_utf8()
    except Exception:
        pass
    sys.exit(main())