# -*- coding: utf-8 -*-
"""v6.158.3：账本那一路吃到正文 + 写账时推的根源不再冒充「声明」。

## 两件事，一个根

v6.158.0 把正文带进了 attribution / provenance 的结果层，但账本那一路
（`_write_ledger` → `ledger.add_source`、`ledger.merge`、`add-source` CLI）
没传 `content`：账本 source 记录没有 `content_head`，provenance 的正文近重复 /
自报转载、freshness 的日期与效力都看不见它。

更糟的是回读。`add_source` 把单条 `annotate` 的结果原样存进 `evidence_root_id`
（大多数时候它就等于 `publisher_id`），而 `annotate` 把 `evidence_root_id` 当
「调用方声明（canonical / isBasedOn）」→ `independent_roots(ledger.sources())`
报 confirmed_roots=全部、assumed_roots=0。实测两个只按出版者的来源：
confirmed 2 / assumed 0（应为 0 / 2）——「独立性未核」被算成了「已确认」。

## 修法

1. `_write_ledger` / `merge` / `add-source --content` 把正文（或正文节选）传给 `add_source`
2. `add_source` 多存一个 `root_basis`（这条根源是怎么推出来的）
3. `annotate`：`root_basis == 'publisher_only'`（或老记录没有 root_basis 而
   evidence_root_id 恰好等于 publisher_id）→ 不当 explicit_root，按正文重判
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import evidence_grade as EG                      # noqa: E402
import ledger as LG                               # noqa: E402
import provenance as PV                           # noqa: E402
import research                                   # noqa: E402
from ledger import ResearchLedger                 # noqa: E402

GOV = 'https://www.gov.cn/zhengce/zhengceku/2025-06/12/content_0001.htm'
WIRE = 'https://news-a.example.com/auto/2025/0613/8812.shtml'
OTHER = 'https://news-b.example.cn/finance/2025-06-14/99201.html'

BODY = ('工业和信息化部关于调整新能源汽车推广应用财政补贴政策的通知。'
        '为促进新能源汽车产业高质量发展，经研究，决定自2026年1月1日起调整'
        '新能源汽车推广应用财政补贴政策。一、纯电动乘用车补贴标准由每辆1.8万元'
        '调整为每辆1.2万元。二、插电式混合动力乘用车补贴标准由每辆1万元调整为'
        '每辆0.6万元。三、燃料电池汽车补贴标准维持不变。四、各地不得对新能源汽车'
        '实行限购、限行。本通知自2026年1月1日起施行，此前有关规定与本通知不一致的，'
        '以本通知为准。')


def _led(tmp_path, name='ledger'):
    return ResearchLedger(str(tmp_path / name)).init()


# ---------------------------------------------------------------------------
# 一、_write_ledger 把 body_text 交给 add_source
# ---------------------------------------------------------------------------

def test_write_ledger_passes_body_text_to_source(tmp_path):
    """auto-claim 写出来的 source 得带 content_head —— 之前这里永远是空的。"""
    led = _led(tmp_path)
    r = SimpleNamespace(title='新能源汽车补贴调整通知', url=GOV, content='摘要一句话',
                        body_text=BODY, craap_score={'tier': 1, 'total': 80.0},
                        engine='e', query='q')
    w = research._write_ledger(led, [r], None, 'q', auto_claim=True)
    assert w['claims'] == 1
    src = led.sources()[0]
    assert src.get('content_head', '').startswith(BODY[:40])
    assert src.get('content_sha256')


def test_write_ledger_dict_result_body_text(tmp_path):
    """结果也可能是 dict（缓存里的 results 就是 dict）——取 body_text 两种形态都要认。"""
    led = _led(tmp_path)
    r = {'title': '新能源汽车补贴调整通知', 'url': GOV, 'content': '摘要',
         'body_text': BODY, 'craap_score': {'tier': 1, 'total': 80.0}}
    research._write_ledger(led, [r], None, 'q', auto_claim=True)
    assert led.sources()[0].get('content_head', '').startswith(BODY[:40])


def test_write_ledger_without_body_keeps_no_content_head(tmp_path):
    """抓不到正文就空着——不拿引擎给的摘要冒充正文。"""
    led = _led(tmp_path)
    r = SimpleNamespace(title='只有摘要', url=GOV, content='摘要一句话',
                        craap_score={'tier': 1, 'total': 80.0}, engine='e', query='q')
    research._write_ledger(led, [r], None, 'q', auto_claim=True)
    assert 'content_head' not in led.sources()[0]


def test_write_ledger_body_drives_effective_status(tmp_path):
    """正文里的「已废止」进了账本 → effective_status 判成 repealed（只给摘要时判不出）。"""
    led = _led(tmp_path)
    body = '（已废止）原《新能源汽车补贴管理办法》同时废止。' + BODY
    r = SimpleNamespace(title='关于印发《新能源汽车补贴管理办法》的通知', url=GOV,
                        content='摘要', body_text=body,
                        craap_score={'tier': 1, 'total': 80.0}, engine='e', query='q')
    research._write_ledger(led, [r], None, 'q', auto_claim=True)
    assert led.sources()[0].get('effective_status') == 'repealed'


# ---------------------------------------------------------------------------
# 二、merge 与 add-source CLI 也把正文接进账本
# ---------------------------------------------------------------------------

def test_merge_passes_shard_source_content(tmp_path):
    led = _led(tmp_path)
    shard_dir = tmp_path / 'shards'
    shard_dir.mkdir()
    (shard_dir / 'shard.json').write_text(json.dumps({
        'claims': [{'id': 'c-d1-01', 'text': '补贴标准下调', 'topic': 't'}],
        'sources': [{'claim_id': 'c-d1-01', 'url': GOV, 'title': '通知', 'tier': 1,
                     'content': BODY}],
    }, ensure_ascii=False), encoding='utf-8')
    led.merge(str(shard_dir))
    src = led.sources()[0]
    assert src.get('content_head', '').startswith(BODY[:40])


def test_add_source_cli_accepts_content(tmp_path):
    led_dir = tmp_path / 'ledger'
    led = ResearchLedger(str(led_dir)).init()
    c = led.add_claim('补贴标准下调', topic='t')
    rc = LG._main(['add-source', '--ledger', str(led_dir), '--claim-id', c['id'],
                   '--url', GOV, '--title', '通知', '--content', BODY])
    assert rc == 0
    back = ResearchLedger(str(led_dir)).sources()[0]
    assert back.get('content_head', '').startswith(BODY[:40])


# ---------------------------------------------------------------------------
# 三、写账时推的根源不再冒充「声明」
# ---------------------------------------------------------------------------

def test_add_source_records_root_basis(tmp_path):
    """root_basis 得落盘——回读时才知道 evidence_root_id 是声明还是只按出版者的占位。"""
    led = _led(tmp_path)
    c = led.add_claim('结论')
    e = led.add_source(c['id'], GOV, '通知', tier=1)
    assert e.get('root_basis') == 'publisher_only'


def test_ledger_sources_publisher_only_are_assumed_not_confirmed(tmp_path):
    """两个只按出版者的来源：roots 2，但 confirmed 0 / assumed 2（修前是 2 / 0）。"""
    led = _led(tmp_path)
    c = led.add_claim('结论')
    led.add_source(c['id'], GOV, '通知', tier=1)
    led.add_source(c['id'], OTHER, '另一篇', tier=2)
    st = PV.independent_roots(led.sources())
    assert st['roots'] == 2
    assert st['confirmed_roots'] == 0 and st['assumed_roots'] == 2


def test_ledger_sources_with_same_body_collapse_to_one_root(tmp_path):
    """正文进了账本，近重复才真的比得上：同正文两份来源 → 1 个根源（confirmed）。"""
    led = _led(tmp_path)
    c = led.add_claim('结论')
    led.add_source(c['id'], GOV, '通知', tier=1, content=BODY)
    led.add_source(c['id'], WIRE, '转载稿', tier=2, content=BODY)
    st = PV.independent_roots(led.sources())
    assert st['roots'] == 1
    assert st['confirmed_roots'] == 1 and st['assumed_roots'] == 0


def test_legacy_ledger_records_without_root_basis_remain_assumed():
    """老账本没存 root_basis：evidence_root_id 恰好等于 publisher_id 时同样不算声明。"""
    srcs = [
        {'url': GOV, 'title': 'a', 'publisher_id': PV.publisher_of(GOV),
         'evidence_root_id': PV.publisher_of(GOV)},
        {'url': OTHER, 'title': 'b', 'publisher_id': PV.publisher_of(OTHER),
         'evidence_root_id': PV.publisher_of(OTHER)},
    ]
    st = PV.independent_roots(srcs)
    assert st['roots'] == 2
    assert st['confirmed_roots'] == 0 and st['assumed_roots'] == 2


def test_declared_root_is_still_honored():
    """真正的声明（canonical / isBasedOn）照样算数：同一 declared root 的两条并成 1 个。"""
    srcs = [
        {'url': GOV, 'title': 'a', 'evidence_root_id': 'root:canonical-A'},
        {'url': WIRE, 'title': 'b', 'evidence_root_id': 'root:canonical-A'},
    ]
    st = PV.independent_roots(srcs)
    assert st['roots'] == 1
    assert st['confirmed_roots'] == 1 and st['assumed_roots'] == 0


def test_evidence_grade_sees_body_cluster_in_ledger(tmp_path):
    """结论级：同正文两份来源（不同域）在账本里 → 1 个根源 → SINGLE_SOURCE（黄），
    不再是 CROSS_CORROBORATED。"""
    led = _led(tmp_path)
    c = led.add_claim('补贴标准下调为每辆 1.2 万元')
    led.add_source(c['id'], GOV, '通知', tier=1, content=BODY)
    led.add_source(c['id'], WIRE, '转载稿', tier=2, content=BODY)
    payload = EG.grade_all(led.claims(), led.sources())
    row = payload['claims'][0]
    assert row['roots'] == 1
    assert row['grade'] == 'SINGLE_SOURCE' and row['color'] == 'yellow'


def test_evidence_grade_different_bodies_still_independence_unknown(tmp_path):
    """v6.158.12（外部评审 P0-2）：正文不同只说明没被并成同一个根源（roots=2），
    但两个根源都是「按出版者推」的（assumed）——独立性未确认，不能再判绿。
    「不同措辞不能自动成为独立证据」（外部评审原话）。"""
    led = _led(tmp_path)
    c = led.add_claim('行业普遍如此')
    other_body = ('另一篇独立报道：' + BODY).replace('新能源汽车', '电动车') \
        + '（本报记者独立采写，与任何转载无关）' * 6
    led.add_source(c['id'], GOV, '通知', tier=1, content=BODY)
    led.add_source(c['id'], OTHER, '独立报道', tier=2, content=other_body)
    payload = EG.grade_all(led.claims(), led.sources())
    row = payload['claims'][0]
    assert row['roots'] == 2
    assert row['grade'] == 'SINGLE_SOURCE' and row['color'] == 'yellow'
    assert 'independence_unknown' in row['missing']


def test_evidence_grade_still_cross_corroborates_confirmed_roots():
    """两个根源都有独立性依据（显式声明了不同的根源）→ 仍判 CROSS_CORROBORATED（不误伤）。"""
    srcs = [
        {'url': GOV, 'title': '通知', 'evidence_root_id': 'root:doc-a'},
        {'url': OTHER, 'title': '独立报道', 'evidence_root_id': 'root:doc-b'},
    ]
    row = EG.grade_claim({'id': 'c1', 'text': '行业普遍如此', 'status': 'pending'}, srcs)
    assert row['roots'] == 2
    assert row['grade'] == 'CROSS_CORROBORATED' and row['color'] == 'green'