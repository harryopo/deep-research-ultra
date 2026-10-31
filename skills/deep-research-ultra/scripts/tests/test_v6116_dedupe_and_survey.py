"""v6.116.0：来源表 URL 去重复用编号 + 同底层调研拒升。

R2 审计实证的两个问题：
1. 同一 Gartner 40% 新闻稿 URL 在登记表出现两行（[16] verified / [106] pending）——
   同一事实两套状态并存，执行摘要引用的还是 pending 版。
2. NeuBird 同一份调研的两个报道（infrazen+Businesswire）被当独立互证升 verified。

钉住：primary_index 按 URL 复用；登记表同 URL 单行；same_underlying_survey: true
的 claim 拒升 verified。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))


def test_export_json_reuses_primary_index_for_same_url(tmp_path):
    import ledger
    led = ledger.ResearchLedger(str(tmp_path / 'ledger'))
    led.init()
    with (tmp_path / 'ledger' / 'ledger.jsonl').open('a', encoding='utf-8') as f:
        f.write(json.dumps({'type': 'claim', 'id': 'c-1', 'text': '事实A',
                            'topic': 'T', 'status': 'pending'}, ensure_ascii=False) + '\n')
        f.write(json.dumps({'type': 'claim', 'id': 'c-2', 'text': '事实B',
                            'topic': 'T', 'status': 'pending'}, ensure_ascii=False) + '\n')
        f.write(json.dumps({'type': 'source', 'claim_id': 'c-1',
                            'url': 'https://x.example.com/same',
                            'title': 'X', 'tier': 1}, ensure_ascii=False) + '\n')
        f.write(json.dumps({'type': 'source', 'claim_id': 'c-2',
                            'url': 'https://x.example.com/same',
                            'title': 'X again', 'tier': 1}, ensure_ascii=False) + '\n')
        f.write(json.dumps({'type': 'source', 'claim_id': 'c-2',
                            'url': 'https://y.example.com/other',
                            'title': 'Y', 'tier': 2}, ensure_ascii=False) + '\n')
        f.write(json.dumps({'type': 'source', 'claim_id': 'c-1',
                            'url': 'https://x.example.com/same',
                            'title': 'X', 'tier': 1}, ensure_ascii=False) + '\n')
        f.write(json.dumps({'type': 'source', 'claim_id': 'c-2',
                            'url': 'https://x.example.com/same',
                            'title': 'X again', 'tier': 1}, ensure_ascii=False) + '\n')
        f.write(json.dumps({'type': 'source', 'claim_id': 'c-2',
                            'url': 'https://y.example.com/other',
                            'title': 'Y', 'tier': 2}, ensure_ascii=False) + '\n')
    data = led.export_json()
    by_url = {}
    for s in data['sources']:
        by_url.setdefault(s['url'], set()).add(s['primary_index'])
    assert all(len(v) == 1 for v in by_url.values()), \
        f'同 URL 拿到多个编号：{by_url}'
    dup = [s for s in data['sources'] if s.get('duplicate_of') is not None]
    assert dup and all(d['primary_index'] == d['duplicate_of'] for d in dup), \
        'duplicate_of 标记缺失'


def test_registry_renders_same_url_once(tmp_path):
    import skeleton
    led = ledger_env(tmp_path)
    data = led.export_json()
    md = skeleton.build_skeleton(str(tmp_path / 'ledger'), 't')
    urls = [ln for ln in md.splitlines() if 'x.example.com/same' in ln]
    assert len(urls) == 1, f'同 URL 在登记表出现 {len(urls)} 行（应 1）'


def ledger_env(tmp_path):
    import ledger
    led = ledger.ResearchLedger(str(tmp_path / 'ledger'))
    led.init()
    with (tmp_path / 'ledger' / 'ledger.jsonl').open('a', encoding='utf-8') as f:
        f.write(json.dumps({'type': 'claim', 'id': 'c-1', 'text': '事实A',
                            'topic': 'T', 'status': 'pending'}, ensure_ascii=False) + '\n')
        f.write(json.dumps({'type': 'claim', 'id': 'c-2', 'text': '事实B',
                            'topic': 'T', 'status': 'pending'}, ensure_ascii=False) + '\n')
        f.write(json.dumps({'type': 'source', 'claim_id': 'c-1',
                            'url': 'https://x.example.com/same',
                            'title': 'X', 'tier': 1}, ensure_ascii=False) + '\n')
        f.write(json.dumps({'type': 'source', 'claim_id': 'c-2',
                            'url': 'https://x.example.com/same',
                            'title': 'X again', 'tier': 1}, ensure_ascii=False) + '\n')
        f.write(json.dumps({'type': 'source', 'claim_id': 'c-2',
                            'url': 'https://y.example.com/other',
                            'title': 'Y', 'tier': 2}, ensure_ascii=False) + '\n')
    return led


def test_set_status_refuses_same_underlying_survey(tmp_path):
    import ledger
    led = ledger.ResearchLedger(str(tmp_path / 'ledger'))
    led.init()
    entries = tmp_path / 'ledger' / 'ledger.jsonl'
    with entries.open('a', encoding='utf-8') as f:
        f.write(json.dumps({'type': 'claim', 'id': 'c-s1',
                            'text': '某调研数字',
                            'topic': 'T', 'status': 'pending',
                            'scope': 'dual_source=true; same_underlying_survey: true'
                            '（两作品为同一份调研的不同报道）'},
                           ensure_ascii=False) + '\n')
        for u in ('https://p.example.com/r', 'https://q.example.com/r'):
            f.write(json.dumps({'type': 'source', 'claim_id': 'c-s1',
                                'url': u, 'title': u, 'tier': 2},
                               ensure_ascii=False) + '\n')
    n = led.set_status(['c-s1'], 'verified', note='两个域')
    assert n == 0, '同底层调研的双报道被升了 verified'
    e = [json.loads(l) for l in entries.read_text(encoding='utf-8').splitlines()
         if json.loads(l).get('id') == 'c-s1'][0]
    assert e['status'] == 'pending', '状态被改'
