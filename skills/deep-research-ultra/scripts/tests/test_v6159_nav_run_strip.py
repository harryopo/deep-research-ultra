"""v6.157.1 —— 正文清洗剥掉「门户频道导航带」。

## 起因

2026-12-17 放行 sohu 出口后，抓回来的 11 条正文，**每一条的开头都是**：

    … 新闻 体育 汽车 房产 旅游 教育 时尚 科技 财经 娱乐 2 一、申报条件：…

页面顶部的频道条被 `_text_of` 当正文留下了。这不影响"抓到了"的计数，
但直接影响"抓到的东西能不能给人看"——报告引用正文片段时会把导航条带出去。

## 为什么不能按词删

频道名单独出现时是正常词：「科技创新是第一生产力」「大健康产业」几乎每篇政策都有。
按词删会把正文删出窟窿。

真正的区别是**分隔符**：

    「新闻 体育 汽车 房产 旅游 教育 时尚 科技 财经 娱乐」  ← 空格，导航带
    「教育、科技、文化、卫生等社会事业」                      ← 顿号，正文枚举

所以判据是「以**空白**分隔、连续 **≥4** 个频道名」。这两个条件缺一不可：
只有前者，正文里恰好用空格分列的三个部门名会被误删；只有后者，正常段落里的
「教育 科技 文化 卫生」也会中招。

## 它是清洗，不是判定

剥完仍要过 `looks_like_shell`。整页都是导航的那种页面，剥完只会更短，
照样判壳——这条函数**不给任何页面洗白**。最后两条测试钉住这一点。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

S = Path(__file__).resolve().parents[1]
if str(S) not in sys.path:
    sys.path.insert(0, str(S))

import body_fetch as BF                     # noqa: E402

# 真实的搜狐频道条（2026-12-17 从 11 条实测正文里取的开头）
SOHU_NAV = '新闻 体育 汽车 房产 旅游 教育 时尚 科技 财经 娱乐'
ARTICLE = '一、申报条件：在京注册满两年，上年度研发投入不低于五百万元。'


# ---------------------------------------------------------------------------
# A. 该剥的剥掉
# ---------------------------------------------------------------------------

def test_sohu_channel_bar_is_removed():
    text = f'2026年专精特新认定标准_办法_要求 {SOHU_NAV} 2 {ARTICLE}'
    out = BF.squash(BF.strip_nav_runs(text))
    assert '体育' not in out and '房产' not in out, f'频道条没剥干净：{out[:80]}'
    assert ARTICLE in out, '正文被一起删掉了'
    assert '专精特新认定标准' in out, '标题不该被删'


def test_four_channels_are_enough_to_be_a_bar():
    """阈值边界内侧：4 个空格分隔的频道名就是导航带。"""
    assert BF.strip_nav_runs('栏目：新闻 体育 汽车 房产 正文开始') \
        .count('体育') == 0


def test_nav_runs_reports_what_it_would_strip():
    """诊断要能说出「剥了哪一段」，否则事后无从判断是不是误删。"""
    got = BF.nav_runs(f'标题 {SOHU_NAV} {ARTICLE}')
    assert got, 'nav_runs 应返回被识别的片段'
    assert '体育' in got[0] and '娱乐' in got[0]


# ---------------------------------------------------------------------------
# B. 不该动的绝不动（这几条比 A 组更重要）
# ---------------------------------------------------------------------------

def test_dunhao_enumeration_in_prose_is_kept():
    """正文用顿号枚举 —— 这是政策文最常见写法，一个字都不能删。"""
    text = '相关内容覆盖教育、科技、文化、卫生等社会事业，由各地统筹安排。'
    assert BF.strip_nav_runs(text) == text, '顿号枚举被误删了'


def test_single_channel_word_is_kept():
    text = '科技创新是第一生产力，本项目的科技含量与健康指标均达标。'
    assert BF.strip_nav_runs(text) == text, '单个频道词不该动'


def test_three_space_separated_channels_are_kept():
    """阈值边界外侧：3 个不动。宁可漏剥一条导航带，也不误删正文。"""
    text = '本页栏目：教育 科技 文化 一、申报条件如下。'
    assert BF.strip_nav_runs(text) == text, '3 个不该被判成导航带'


def test_english_page_footer_is_untouched():
    """这条函数只管中文频道带，英文页脚归 nav_ratio 管，不在这里动。"""
    text = 'Copyright 2026 Sohu.com Inc. All Rights Reserved. 正文如下。'
    assert BF.strip_nav_runs(text) == text


def test_empty_and_none_are_safe():
    for v in ('', None, '   '):
        BF.strip_nav_runs(v)          # 只要不抛


# ---------------------------------------------------------------------------
# C. 它是清洗，不是洗白
# ---------------------------------------------------------------------------

def test_stripping_does_not_rescue_a_nav_only_page():
    """整页只有导航 → 剥完更短 → 仍是壳。绝不能因为"剥掉了垃圾"就判成正文。"""
    page = f'{SOHU_NAV} {SOHU_NAV} {SOHU_NAV}'
    cleaned = BF.squash(BF.strip_nav_runs(page))
    assert BF.chars_of(cleaned) < BF.MIN_BODY_CHARS
    assert BF.looks_like_shell(cleaned) is True, '剥完的导航页被洗白了'


def test_stripping_lowers_nav_ratio_on_a_real_article():
    """真实文章的 nav_ratio 应因剥离而下降（导航词不再被算进句子）。"""
    page = f'{SOHU_NAV} {ARTICLE * 6}'
    before = BF.nav_ratio(page)
    after = BF.nav_ratio(BF.strip_nav_runs(page))
    assert after <= before, f'剥离后 nav_ratio 反而升高：{before} → {after}'


def test_no_space_form_is_a_known_limitation():
    """**已知局限**：频道名之间没有空白时，当前判据不剥。

    真实搜狐页面的 `_text_of` 输出是带空格的（`新闻 体育 汽车 …`，11 条实测都是），
    所以这条没被触发。这里把它写死，是为了让"想放宽正则的人"先看到代价：

        放开零空格匹配 → 「教育科技文化卫生等社会事业」也会被剥掉（正文出窟窿）
        收紧到必须空白 → 「新闻体育汽车…」这种紧凑排版漏剥

    选择"漏剥"：漏剥只是正文里多一段垃圾，误删是**证据缺损**且不可追溯。
    """
    compact = '新闻体育汽车房产旅游教育时尚科技财经娱乐'
    assert BF.strip_nav_runs(compact) == compact, \
        '这条断言故意钉住局限；如果将来放宽判据，必须同时给出不误伤正文的证明'


def test_spaced_form_from_a_real_page_is_removed():
    """真实形态：频道名之间有空白（搜狐 <a> 之间带空白节点时的输出）。"""
    text = '2026年专精特新认定标准 ' + SOHU_NAV + ' 2 ' + ARTICLE
    out = BF.squash(BF.strip_nav_runs(text))
    assert '体育' not in out and '娱乐' not in out, f'真实形态没剥掉：{out[:80]}'
    assert ARTICLE in out


# ---------------------------------------------------------------------------
# D. 接进抓取链路（不是只在函数里生效）
# ---------------------------------------------------------------------------

def test_fetch_document_strips_the_channel_bar(monkeypatch):
    """端到端：patch 掉 HTTP，只给一段带频道条的 HTML，出来的正文里不许有它。

    HTML 用一个**块级 div + 空格**的形态，与实测到的搜狐页面一致
    （`<a>` 紧贴会去标签成无空格，那是上面钉住的已知局限，不在本条覆盖范围）。
    """
    from engines import fallback as fb

    html = (
        '<html><head><title>2026年专精特新认定标准</title></head><body>'
        '<div class="nav">新闻 体育 汽车 房产 旅游 教育 时尚 科技 财经 娱乐</div>'
        '<div class="article"><p>' + ARTICLE * 8 + '</p></div>'
        '</body></html>'
    ).encode('utf-8')

    monkeypatch.setattr(fb, '_http_get', lambda *a, **k: html)
    text, err, info = BF.fetch_document('https://www.sohu.com/a/1')
    assert err == '', f'抓取应成功，实得 {err!r}'
    assert '体育' not in text[:200], f'频道条还在正文开头：{text[:120]}'
    assert ARTICLE[:20] in text, '正文丢了'
    assert info.get('source') == 'web'
