# -*- coding: utf-8 -*-
"""v6.158.8：抓取名额先给一手原文，再给聚合 / 解读站。

同批 61 条（预算 40）的实况：11 条失败里 8 条是 zhihu 403；没排进额度的 9 条里
gov.cn 等一手站占多数 —— 名额被最没希望 / 最没价值的那批吃掉。
`enrich` 截断前按 `_fetch_priority` 稳定排序：0=一手站（province/genv 形态），
2=聚合或解读标题，1=其余；同桶按 CRAAP tier、再按 relevance 高者优先。
只用已有判据（provenance 的 looks_* 函数，不另造名单）。
"""
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import body_fetch as BF                                  # noqa: E402


def _r(url, tier=3, rel=50.0, title='标题'):
    return {'url': url, 'title': title, 'content': '摘要' * 60, 'query': 'q',
            'craap_score': {'tier': tier, 'relevance': rel}}


def _rec_fetcher(sink):
    def _f(url):
        sink.append(url)
        return '正' * 600, ''
    return _f


def test_origin_pages_are_fetched_before_aggregators():
    gov = _r('https://www.miit.gov.cn/a.html', 1, 55)
    sohu = _r('https://www.sohu.com/a/1', 3, 70)
    zhihu = _r('https://zhuanlan.zhihu.com/p/1', 4, 75)
    seen = []
    stats = BF.enrich([sohu, zhihu, gov], fetcher=_rec_fetcher(seen),
                      limit=1, budget_sec=999)
    assert stats['targets'] == 1
    assert seen == [gov['url']], f'一手站应先抓，实得 {seen}'


def test_commentary_title_goes_last():
    plain = _r('https://baike.baidu.com/item/a', 3, 50, title='企业申报指南')
    comm = _r('https://baike.baidu.com/item/b', 3, 80, title='一文读懂专精特新新规')
    seen = []
    BF.enrich([comm, plain], fetcher=_rec_fetcher(seen), limit=1, budget_sec=999)
    assert seen == [plain['url']], f'解读标题应排到最后，实得 {seen}'


def test_tier_then_relevance_break_ties():
    a = _r('https://baike.baidu.com/item/a', tier=3, rel=80)
    b = _r('https://baike.baidu.com/item/b', tier=2, rel=50)
    assert BF._fetch_priority(b) < BF._fetch_priority(a), '同桶 tier 小者先'
    c = _r('https://baike.baidu.com/item/c', tier=3, rel=90)
    assert BF._fetch_priority(c) < BF._fetch_priority(a), '同 tier relevance 高者先'


def test_equal_priority_keeps_original_order():
    u1 = _r('https://baike.baidu.com/item/u1', 3, 55)
    u2 = _r('https://baike.baidu.com/item/u2', 3, 55)
    seen = []
    BF.enrich([u1, u2], fetcher=_rec_fetcher(seen), limit=1, budget_sec=999)
    assert seen == [u1['url']], '同键必须保持原序（稳定排序）'


def test_unattempted_count_still_covers_everything():
    rs = [_r(f'https://www{i}.gov.cn/a.html', 1, 50) for i in range(5)]
    stats = BF.enrich(rs, fetcher=_rec_fetcher([]), limit=2, budget_sec=999)
    assert stats['candidates'] == 5
    assert stats['targets'] == 2
    assert stats['unattempted_limit'] == 3


def test_priority_helper_never_raises_on_junk():
    for junk in ({}, {'url': ''}, {'url': 'not a url'}, {'url': 'https://x.gov.cn',
                                                         'craap_score': {'tier': 'bad'}}):
        got = BF._fetch_priority(junk)
        assert isinstance(got, tuple) and len(got) == 3