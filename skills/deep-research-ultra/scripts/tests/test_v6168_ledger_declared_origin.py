# -*- coding: utf-8 -*-
"""v6.158.7：账本一路也收 declared_origin + validate_report 独立性判据透传整条 source。

两件都是「上一版修了一半」留下的口子：

1. v6.158.6 把页头「来源：X」从页面骨架取回，但只接到 attribution → provenance；
   账本这一路（`_write_ledger` / `merge` / `add-source` CLI）没传 —— 账本里的
   sohu 来源仍判 aggregator（派生）。
2. `validate_report._effective_independent_count` / `_assumed_independence` 重搭
   五键白名单（url/title/tier/content_head/evidence_root_id），丢掉
   `publisher_id` / `root_basis`（v6.158.3）与 `declared_origin`（v6.158.6）：
   实测两个只按出版者的来源 → provenance 报 confirmed 0 / assumed 2，
   白名单重搭后报 confirmed 2 / assumed 0；带 declared_origin 的 sohu 来源
   独立根源从 1 变 0。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import ledger as LG                               # noqa: E402
import provenance as PV                           # noqa: E402
import research                                   # noqa: E402
import validate_report as VR                      # noqa: E402
from ledger import ResearchLedger                 # noqa: E402

GOV = 'https://www.gov.cn/zhengce/zhengceku/2025-06/12/content_0001.htm'
OTHER = 'https://news-a.example.com/auto/2025/0613/8812.shtml'
SOHU = 'https://www.sohu.com/a/1010944493_121106991'

BODY = ('根据工业和信息化部《优质中小企业梯度培育管理办法》，专精特新中小企业认定标准'
        '包括专业化、精细化、特色化、创新能力四类指标；其中营业收入占比、研发费用投入、'
        '知识产权数量与主导产品市场占有率均设门槛。申报企业须在本省注册登记并连续经营'
        '两年以上，上年度研发费用总额不低于一百万元。' * 2)


def _led(tmp_path, name='ledger'):
    return ResearchLedger(str(tmp_path / name)).init()


# ---------------------------------------------------------------------------
# 一、ledger.add_source 收 declared_origin
# ---------------------------------------------------------------------------

def test_add_source_stores_declared_origin_and_judges_syndicated(tmp_path):
    led = _led(tmp_path)
    c = led.add_claim('结论')
    e = led.add_source(c['id'], SOHU, '专精特新认定标准', tier=2, content=BODY,
                       declared_origin='濮阳工信')
    assert e.get('declared_origin') == '濮阳工信'
    assert e.get('source_role') == 'syndicated', e.get('source_role')
    assert e.get('root_basis') == 'attributed_origin', e.get('root_basis')


def test_add_source_without_declared_origin_stays_aggregator(tmp_path):
    """对照：没给 declared_origin → sohu 仍判 aggregator（派生），不凭空补声明。"""
    led = _led(tmp_path)
    c = led.add_claim('结论')
    e = led.add_source(c['id'], SOHU, '专精特新认定标准', tier=2, content=BODY)
    assert e.get('source_role') == 'aggregator'
    assert 'declared_origin' not in e


# ---------------------------------------------------------------------------
# 二、_write_ledger / merge / add-source CLI 把 declared_origin 传下去
# ---------------------------------------------------------------------------

def test_write_ledger_passes_declared_origin(tmp_path):
    led = _led(tmp_path)
    r = SimpleNamespace(title='专精特新认定标准', url=SOHU, content='摘要',
                        body_text=BODY, declared_origin='濮阳工信',
                        craap_score={'tier': 2, 'total': 80.0}, engine='e', query='q')
    research._write_ledger(led, [r], None, 'q', auto_claim=True)
    src = led.sources()[0]
    assert src.get('declared_origin') == '濮阳工信'
    assert src.get('source_role') == 'syndicated'


def test_write_ledger_dict_result_declared_origin(tmp_path):
    led = _led(tmp_path)
    r = {'title': '专精特新认定标准', 'url': SOHU, 'content': '摘要',
         'body_text': BODY, 'declared_origin': '濮阳工信',
         'craap_score': {'tier': 2, 'total': 80.0}}
    research._write_ledger(led, [r], None, 'q', auto_claim=True)
    assert led.sources()[0].get('declared_origin') == '濮阳工信'


def test_merge_passes_shard_declared_origin(tmp_path):
    led = _led(tmp_path)
    shard_dir = tmp_path / 'shards'
    shard_dir.mkdir()
    (shard_dir / 'shard.json').write_text(json.dumps({
        'claims': [{'id': 'c-d1-01', 'text': '认定标准分四类指标', 'topic': 't'}],
        'sources': [{'claim_id': 'c-d1-01', 'url': SOHU, 'title': '专精特新认定标准',
                     'tier': 2, 'content': BODY, 'declared_origin': '濮阳工信'}],
    }, ensure_ascii=False), encoding='utf-8')
    led.merge(str(shard_dir))
    src = led.sources()[0]
    assert src.get('declared_origin') == '濮阳工信'
    assert src.get('source_role') == 'syndicated'


def test_add_source_cli_accepts_declared_origin(tmp_path):
    led_dir = tmp_path / 'ledger'
    led = ResearchLedger(str(led_dir)).init()
    c = led.add_claim('结论', topic='t')
    rc = LG._main(['add-source', '--ledger', str(led_dir), '--claim-id', c['id'],
                   '--url', SOHU, '--title', 'T', '--declared-origin', '濮阳工信'])
    assert rc == 0
    back = ResearchLedger(str(led_dir)).sources()[0]
    assert back.get('declared_origin') == '濮阳工信'
    assert back.get('source_role') == 'syndicated'


# ---------------------------------------------------------------------------
# 三、validate_report 两处独立性判据透传整条 source（不重搭白名单）
# ---------------------------------------------------------------------------

def test_assumed_independence_reads_root_basis_and_publisher(tmp_path):
    """两个只按出版者的来源：provenance 说 confirmed 0 / assumed 2（v6.158.3 的修法）。

    白名单重搭会丢 publisher_id / root_basis → 以前这里报 confirmed 2 / assumed 0。
    """
    led = _led(tmp_path)
    c = led.add_claim('结论')
    led.add_source(c['id'], GOV, 'a', tier=1)
    led.add_source(c['id'], OTHER, 'b', tier=2)
    srcs = led.sources()
    st = VR._assumed_independence(srcs)
    assert st['confirmed_roots'] == 0 and st['assumed_roots'] == 2, st
    assert VR._effective_independent_count(srcs) == PV.independent_roots(srcs)['roots']


def test_declared_origin_source_counted_after_whitelist_fix(tmp_path):
    """带 declared_origin 的 sohu 来源：两个入口都算 1 个独立根源（不是 0）。"""
    led = _led(tmp_path)
    c = led.add_claim('结论')
    led.add_source(c['id'], SOHU, 't', tier=2, content=BODY, declared_origin='濮阳工信')
    srcs = led.sources()
    assert PV.independent_roots(srcs)['roots'] == 1
    assert VR._effective_independent_count(srcs) == 1
    assert VR._assumed_independence(srcs).get('confirmed_roots') == 1