# -*- coding: utf-8 -*-
"""v6.158.6：正文容器削掉的页头「来源：X」——从页面骨架取回，当元数据交 provenance。

v6.158.4 的正文容器只留正文块：页头「来源: 濮阳工信」跟着骨架没了 →
provenance.declared_origin 看不见它 → sohu 稿的 role 从 syndicated 掉成 aggregator、
其根源进了 derivative（不计独立根源）。同批 34 条对照：syndicated 9 → 2、roots 17 → 14。

这版在切容器**之前**的全文上取一次出处声明（`body_fetch.declared_origin_of_page`），
写进 `SearchResult.declared_origin`（不塞回正文），经 attribution → provenance 一路用上。
"""
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import body_fetch as BF                                  # noqa: E402
import provenance as PV                                  # noqa: E402
from attribution import attribute                        # noqa: E402
from engines.base import SearchResult                    # noqa: E402
from plan import ResearchPlan, SubQuestion               # noqa: E402

BODY = ('根据工业和信息化部《优质中小企业梯度培育管理办法》，专精特新中小企业认定标准'
        '包括专业化、精细化、特色化、创新能力四类指标；其中营业收入占比、研发费用投入、'
        '知识产权数量与主导产品市场占有率均设门槛。申报企业须在本省注册登记并连续经营'
        '两年以上，上年度研发费用总额不低于一百万元。' * 3)

HTML_DECL = (
    '<html><head><title>2026年专精特新中小企业认定标准新旧对比</title></head><body>'
    '<div class="top-nav">新闻 体育 汽车 房产 旅游</div>'
    '<div class="article-header">2026-04-17 17:14 来源: 濮阳工信 发布于：北京市</div>'
    '<article class="article-content"><p>' + BODY + '</p></article>'
    '</body></html>'
)


def _fake_http(html):
    return lambda *a, **k: html.encode('utf-8')


# ---------------------------------------------------------------------------
# 一、fetch_document：容器切完，出处声明作为元数据从骨架取回
# ---------------------------------------------------------------------------

def test_fetch_document_keeps_declared_origin_from_skeleton(monkeypatch):
    from engines import fallback as fb
    monkeypatch.setattr(fb, '_http_get', _fake_http(HTML_DECL))
    text, err, info = BF.fetch_document('https://www.sohu.com/a/101')
    assert err == '', f'抓取应成功，实得 {err!r}'
    assert '来源' not in text, f'容器文本里不应再有页头那行：{text[:120]}'
    assert info.get('declared_origin') == '濮阳工信', info


def test_no_meta_when_body_already_declares(monkeypatch):
    """正文里自己写着「来源：X」→ 不需要元数据补（原样靠正文判）。"""
    from engines import fallback as fb
    html = HTML_DECL.replace('<p>' + BODY, '<p>来源：工业和信息化部 ' + BODY)
    monkeypatch.setattr(fb, '_http_get', _fake_http(html))
    text, err, info = BF.fetch_document('https://www.sohu.com/a/102')
    assert err == '' and '来源：工业和信息化部' in text
    assert not info.get('declared_origin'), f'正文已有声明就不该再补元数据：{info}'


def test_declared_origin_of_page_is_empty_without_declaration():
    assert BF.declared_origin_of_page('只有正文，没有任何出处声明。' * 20, '只有正文') == ''


# ---------------------------------------------------------------------------
# 二、provenance：declared 元数据进角色与源头
# ---------------------------------------------------------------------------

def test_classify_role_accepts_declared_metadata():
    assert PV.classify_role('https://www.sohu.com/a/1', '专精特新认定标准', BODY) == 'aggregator'
    got = PV.classify_role('https://www.sohu.com/a/1', '专精特新认定标准', BODY,
                           declared='濮阳工信')
    assert got == 'syndicated', f'带出处声明应判 syndicated，实得 {got}'


def test_annotate_uses_declared_origin_metadata():
    ann = PV.annotate([{'url': 'https://www.sohu.com/a/1',
                        'title': '专精特新认定标准与申报流程',
                        'content': '摘要', 'body_text': BODY,
                        'declared_origin': '濮阳工信'}])[0]
    assert ann['source_role'] == 'syndicated'
    assert ann['root_basis'] == 'attributed_origin'
    assert ann['declared_origin'] == '濮阳工信'


def test_annotate_metadata_does_not_override_body_declaration():
    """正文有声明时用正文那句（正文优先），不被元数据盖掉。"""
    body = '本文转载自广东省工业和信息化厅。' + BODY
    ann = PV.annotate([{'url': 'https://www.sohu.com/a/2', 'title': 'T',
                        'content': '摘要', 'body_text': body,
                        'declared_origin': '濮阳工信'}])[0]
    assert ann['declared_origin'] == '广东省工业和信息化厅'


# ---------------------------------------------------------------------------
# 三、接进 attribution：syndicated 的 sohu 稿不再算 aggregator 回声
# ---------------------------------------------------------------------------

def _plan1() -> ResearchPlan:
    topic = '专精特新 中小企业 奖励 标准 认定 条件'
    return ResearchPlan(
        topic=topic, dimensions=[],
        issue_tree=[SubQuestion(id='L1',
                                question=f'{topic} — 适用对象与认定条件',
                                keywords=['认定条件'])])


def _sohu_result(**kw) -> dict:
    d = {'url': 'https://www.sohu.com/a/101',
         'title': '专精特新中小企业认定条件解读',
         'content': '认定条件 说明', 'body_text': BODY,
         'declared_origin': '濮阳工信',
         'craap_score': {'relevance': 80.0}}
    d.update(kw)
    return d


def test_attribution_uses_declared_origin_as_syndicated():
    att = attribute(_plan1(), [_sohu_result()], min_relevance=50)
    c = att.per_leaf['L1']
    assert c.relevant_count == 1
    assert c.derivative_relevant_count == 0, 'syndicated 不是派生角色（不算回声）'
    assert c.root_count == 1, f'有自报出处的转载要归到那个出处根源，实得 {c.root_count}'


def test_attribution_without_declared_origin_stays_aggregator():
    """对照：没有出处声明（容器把页头削掉又没补回来）→ sohu 仍是 aggregator 回声。"""
    att = attribute(_plan1(), [_sohu_result(declared_origin='')], min_relevance=50)
    c = att.per_leaf['L1']
    assert c.root_count == 0
    assert c.derivative_relevant_count == 1


# ---------------------------------------------------------------------------
# 四、enrich 把元数据写回结果；SearchResult.to_dict 带字段
# ---------------------------------------------------------------------------

def test_enrich_writes_declared_origin(monkeypatch):
    r = {'title': '专精特新认定标准', 'url': 'https://www.sohu.com/a/101',
         'content': '摘要', 'source': 'e', 'craap_score': {'relevance': 80.0}}
    monkeypatch.setattr(BF, 'egress_precheck', lambda u: '')
    monkeypatch.setattr(BF, 'fetch_document', lambda u, **k: (
        BODY, '', {'source': 'web', 'chars': len(BODY), 'kind': 'html',
                   'declared_origin': '濮阳工信'}))
    stats = BF.enrich([r], limit=5, budget_sec=30)
    assert stats['ok'] == 1
    assert r.get('declared_origin') == '濮阳工信'
    assert r.get('body_status') == BF.BODY_EXTRACTED


def test_search_result_to_dict_carries_declared_origin():
    r = SearchResult(title='T', url='https://www.sohu.com/a/1', content='c',
                     source='e', declared_origin='濮阳工信')
    assert r.to_dict().get('declared_origin') == '濮阳工信'