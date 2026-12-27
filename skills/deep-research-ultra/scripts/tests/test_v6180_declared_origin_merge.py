# -*- coding: utf-8 -*-
"""v6.158.19：同 declared_origin 的两条转载要归为同一个根源（出处归一）。

旧写法 `_root_id([origin_decl] + group_urls)` 把 url 也揉进 root id：两条自报
「来源：同一出处」的转载（不同 url）算出两个 root → `independent_roots` 报
2 个 confirmed 根源 → grade_claim 判 CROSS_CORROBORATED（把两篇转载当交叉印证）。
「root 用出处归一」应当是：只按出处名算。
"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import evidence_grade as EG  # noqa: E402
import provenance as PV       # noqa: E402

U1 = 'https://www.a-news.com/n/2026/1.html'
U2 = 'https://www.b-daily.com/n/2026/2.html'
U3 = 'https://www.c-post.com/n/2026/3.html'

_FILL = {
    U1: '第一篇文章的正文段落，讲的是补贴标准调整的背景与适用对象，篇幅足够长以便通过正文门槛。',
    U2: '第二篇文章的正文内容，侧重申报流程与材料清单，行文与第一篇不同，同样足够长。',
    U3: '第三篇文章的正文叙述，讨论资金兑现的时间安排与监督办法，措辞与前两篇都不一样。',
}


def _src(url, origin):
    return {'url': url, 'title': '报道',
            'content': f'本文来源：{origin}。' + _FILL[url] * 3}


def test_two_reprints_same_declared_origin_merge_to_one_root():
    srcs = [_src(U1, '国家发展改革委2026年通知'), _src(U2, '国家发展改革委2026年通知')]
    st = PV.independent_roots(srcs)
    assert st['roots'] == 1 and st['confirmed_roots'] == 1


def test_two_different_declared_origins_stay_two_roots():
    srcs = [_src(U1, '国家发展改革委2026年通知'), _src(U2, '另一部门2026年通知')]
    st = PV.independent_roots(srcs)
    assert st['roots'] == 2 and st['confirmed_roots'] == 2


def test_same_declared_origin_root_id_equal():
    ann = PV.annotate([_src(U1, '国家发展改革委2026年通知'),
                       _src(U2, '国家发展改革委2026年通知')])
    assert ann[0]['root_basis'] == 'attributed_origin'
    assert ann[0]['evidence_root_id'] == ann[1]['evidence_root_id']


def test_two_reprints_of_same_origin_not_cross_corroborated():
    """修前：两条同出处转载 → roots=2/confirmed=2 → CROSS 绿（假绿）；修后：1 个根源 → 黄。"""
    srcs = [_src(U1, '国家发展改革委2026年通知'), _src(U2, '国家发展改革委2026年通知')]
    row = EG.grade_claim({'id': 'c1', 'text': '某补贴标准为每辆 1.2 万元', 'status': 'pending'},
                         srcs)
    assert row['grade'] == 'SINGLE_SOURCE'
    assert row['roots'] == 1


def test_mixed_declared_and_plain_stay_two_roots():
    srcs = [_src(U1, '国家发展改革委2026年通知'),
            {'url': U2, 'title': '另一篇', 'content': '另一篇完全不同的正文内容，'
                                                       '没有出处声明，长度足够通过正文门槛。' * 4}]
    st = PV.independent_roots(srcs)
    assert st['roots'] == 2 and st['confirmed_roots'] == 1


def test_same_origin_group_plus_different_origin():
    srcs = [_src(U1, '出处甲'), _src(U2, '出处甲'), _src(U3, '出处乙')]
    st = PV.independent_roots(srcs)
    assert st['roots'] == 2 and st['confirmed_roots'] == 2