# -*- coding: utf-8 -*-
"""v6.157.2 — 出版者归一改 eTLD+1，并证明它让「多地政策对比」的独立根源数变准。

这一版修的是一个**看不见的低估**：旧实现取主机名末两段，
`kjj.beijing.gov.cn`（北京市科委）与 `kjj.gd.gov.cn`（广东省科技厅）
都归一成 `gov.cn`，于是两个不同发文机关被算成一个出版者。

方向是保守的（不会假绿），但代价实在：一份五地政策对比的调研，
本来有 5 个独立来源，会被读成 1 个——`evidence_grade` 判 cross_corroborated
的门永远过不去，`drill` 会以为「只有孤证」然后去补，补回来的还是同一批文件。
"""
import pytest

from ledger import _registered_domain


# ---------------------------------------------------------------------------
# A. 这一版真正要修的：不同机关不许归一
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('a,b', [
    ('https://kjj.beijing.gov.cn/a.html', 'https://kjj.gd.gov.cn/b.html'),
    ('https://kjj.beijing.gov.cn/a.html', 'https://www.ndrc.gov.cn/c.html'),
    ('https://kjj.gd.gov.cn/b.html', 'https://www.ndrc.gov.cn/c.html'),
    ('https://www.most.gov.cn/x', 'https://www.mof.gov.cn/y'),
])
def test_different_agencies_are_different_publishers(a, b):
    """北京市科委 / 广东省科技厅 / 发改委 / 科技部 / 财政部 各不相同。"""
    da, db = _registered_domain(a), _registered_domain(b)
    assert da != db, f'不同发文机关被归一成同一个出版者：{a} 与 {b} 都得 {da!r}'


def test_beijing_science_commission_keeps_its_second_level():
    assert _registered_domain('https://kjj.beijing.gov.cn/a.html') == 'beijing.gov.cn'
    assert _registered_domain('https://kjj.gd.gov.cn/b.html') == 'gd.gov.cn'
    assert _registered_domain('https://www.ndrc.gov.cn/c.html') == 'ndrc.gov.cn'
    assert _registered_domain('https://www.most.gov.cn/xxgk') == 'most.gov.cn'


# ---------------------------------------------------------------------------
# B. 不该动的绝不动（回归保护：改这里会撞到档 B 与 GitHub 家族）
# ---------------------------------------------------------------------------

def test_state_council_itself_still_collapses_to_the_suffix():
    """`www.gov.cn` 是国务院本身，没有第三个标签可留。"""
    assert _registered_domain('https://www.gov.cn/zhengce/x.htm') == 'gov.cn'
    assert _registered_domain('https://gov.cn/x') == 'gov.cn'


def test_generic_prefixes_are_not_publishers():
    """`www` / `m` / `news` 这类前缀不是发布单位，剥掉。"""
    assert _registered_domain('https://www.gov.cn/x') == _registered_domain('https://gov.cn/x')
    assert _registered_domain('https://m.weibo.cn/x') == 'weibo.cn'
    assert _registered_domain('https://news.sina.com.cn/a') == 'sina.com.cn'


def test_github_family_still_collapses():
    """档 B 依赖这条：同一制品的三个通道必须算一个域。"""
    for u in ('https://github.com/a/b', 'https://api.github.com/repos/a/b',
              'https://raw.githubusercontent.com/a/b/main/x.md'):
        assert _registered_domain(u) == 'github.com', u


def test_single_label_host_is_safe():
    assert _registered_domain('http://localhost:8080/x') == 'localhost'
    assert _registered_domain('') == ''
    assert _registered_domain('not a url') == ''


def test_second_level_suffixes_outside_cn():
    assert _registered_domain('https://www.bbc.co.uk/news') == 'bbc.co.uk'
    assert _registered_domain('https://www.ox.ac.uk/x') == 'ox.ac.uk'
    assert _registered_domain('https://arxiv.org/abs/2401.00001') == 'arxiv.org'


# ---------------------------------------------------------------------------
# C. 端到端：多地政策不再被读成孤证
# ---------------------------------------------------------------------------

def test_multi_region_policy_is_no_longer_read_as_one_root():
    """五个省市的同一主题政策，必须是五个独立根源——这是本版的目的。"""
    from provenance import independent_roots

    srcs = [
        {'url': 'https://kjj.beijing.gov.cn/a.html', 'title': '北京市专精特新认定办法'},
        {'url': 'https://kjj.gd.gov.cn/b.html', 'title': '广东省专精特新认定办法'},
        {'url': 'https://kjt.zj.gov.cn/c.html', 'title': '浙江省专精特新认定办法'},
        {'url': 'https://kjt.shandong.gov.cn/d.html', 'title': '山东省专精特新认定办法'},
        {'url': 'https://kjt.sichuan.gov.cn/e.html', 'title': '四川省专精特新认定办法'},
    ]
    stats = independent_roots(srcs)
    assert stats['roots'] == 5, \
        f'五地政策被读成 {stats["roots"]} 个根源（修前为 1），stats={stats}'


def test_same_agency_two_pages_is_still_one_root():
    """同一发文机关的两个页面仍是一个发布者——别修过头。"""
    from provenance import independent_roots

    srcs = [
        {'url': 'https://kjj.beijing.gov.cn/a.html', 'title': '北京市专精特新认定办法'},
        {'url': 'https://kjj.beijing.gov.cn/a_2.html', 'title': '北京市专精特新奖补细则'},
    ]
    assert independent_roots(srcs)['roots'] == 1
