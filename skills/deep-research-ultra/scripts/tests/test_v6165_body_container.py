# -*- coding: utf-8 -*-
"""v6.158.4：正文容器定位（readability 式，纯标准库）。

## 为什么还要做这个

v6.157.1 把门户频道条（「新闻 体育 汽车 …」）剥掉了，但剥完露出来的是下一层模板骨架：

    2026年专精特新中小企业认定标准新旧对比 2026年12月21日 商业频道最新文章 商业频道最新文章
    2026年专精特新中小企业认定标准新旧对比 … 查看TA的文章> …

**正则只能删见过的形态，模板骨架有任意多层。** 真正的判据是结构：正文装在一个 DOM
容器里，容器外面是导航 / 日期 / 频道 / 相关阅读。这一版给块级元素打分选容器
（文本量 × (1−链接密度) × 标签/词面权重），再沿「拿到 ≥75% 文本的单个子块」下沉
到最内层；定位不到或容器不足 400 字就回 ''，调用方退回原来的全文去标签——
**宁可不裁，也不误删**。
"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import body_fetch as BF                      # noqa: E402

TEXT = '专精特新中小企业认定标准正文。' * 50      # 15 字 × 50 = 750 字
SKELETON = ('2026年专精特新中小企业认定标准新旧对比 2026年12月21日 '
            '商业频道最新文章 商业频道最新文章 查看TA的文章>')


def _page(body: str) -> str:
    return f'<html><head><title>t</title></head><body>{body}</body></html>'


# ---------------------------------------------------------------------------
# 一、该甩掉的模板骨架
# ---------------------------------------------------------------------------

def test_container_drops_template_skeleton_like_sohu():
    html = _page(f'<div class="header"><div>{SKELETON}</div></div>'
                 f'<article><p>{TEXT}</p></article>')
    got = BF.main_container(html)
    assert got, '应能定位到 article 容器'
    assert '商业频道最新文章' not in got and '查看TA的文章' not in got
    assert '专精特新中小企业认定标准正文' in got


def test_container_prefers_text_dense_block_over_link_list():
    links = ''.join(f'<a href="/x{i}">相关阅读条目{i}</a>' for i in range(40))
    html = _page(f'<div class="nav">{links}</div>'
                 f'<div class="content">{TEXT}</div>')
    got = BF.main_container(html)
    assert got and '相关阅读条目' not in got
    assert '专精特新中小企业认定标准正文' in got


def test_link_dense_block_scores_zero_ish():
    """整块都是链接（链接密度 1）→ 分数 0，抢不走正文。"""
    links = '<a href="/x">' + TEXT + '</a>'
    html = _page(f'<div class="links">{links}</div><div class="body">{TEXT}</div>')
    got = BF.main_container(html)
    assert got and '专精特新中小企业认定标准正文' in got
    # 链接块自身若被选中，会带上 href 的 a 标签文本 —— 不该出现重复的整段
    assert got.count('专精特新中小企业认定标准正文') == TEXT.count('专精特新中小企业认定标准正文')


def test_negative_class_is_penalized():
    """class 命中 comment 的块文本再大 2 倍，也不该压过 article 容器。"""
    comment = '网友评论：这篇写得不错。' * 40        # 12 字×40=480
    html = _page(f'<div class="comment">{comment}</div>'
                 f'<article>{TEXT}</article>')
    got = BF.main_container(html)
    assert got and '网友评论' not in got
    assert '专精特新中小企业认定标准正文' in got


def _score_of(fragment: str) -> float:
    b = BF._DomBuilder()
    b.feed(fragment)
    b.close()
    node = b.root.children[0]
    return BF._container_score(node)[0]


def test_positive_class_gets_boost():
    """同样文本：class 含 content 的块得分要高于普通块。"""
    plain = _score_of(f'<div class="panel">{TEXT}</div>')
    boosted = _score_of(f'<div class="content-box">{TEXT}</div>')
    assert boosted > plain


# ---------------------------------------------------------------------------
# 二、下沉：取到最内层，但不过头
# ---------------------------------------------------------------------------

def test_descent_reaches_innermost_dominant_child():
    html = _page(f'<div class="outer"><div class="wrap"><div class="inner">'
                 f'{TEXT}</div></div><div class="small">小字</div></div>')
    got = BF.main_container(html)
    assert got.strip() == TEXT, f'应下沉到最内层容器，实得 {got[:60]!r}…'


def test_descent_stops_when_no_single_child_dominates():
    """两个子块各占一半 → 停在外层容器，不能只取一个。"""
    half = '专精特新中小企业认定标准正文。' * 25
    html = _page(f'<div class="main"><div class="a">{half}</div>'
                 f'<div class="b">{half}</div></div>')
    got = BF.main_container(html)
    assert got.count('专精特新中小企业认定标准正文') == 50


# ---------------------------------------------------------------------------
# 三、保守：定位不到就回 ''，调用方退回全文
# ---------------------------------------------------------------------------

def test_short_container_returns_empty():
    html = _page('<div class="content">太短了</div>')
    assert BF.main_container(html) == ''


def test_no_block_container_returns_empty():
    html = '<html><body>只有一行文字</body></html>'
    assert BF.main_container(html) == ''


def test_empty_input():
    assert BF.main_container('') == ''
    assert BF.main_container(None) == ''


def test_malformed_html_does_not_raise():
    html = _page(f'<div class="content"><p>{TEXT}<p>未闭合<div>乱套</span></div>')
    got = BF.main_container(html)
    assert '专精特新中小企业认定标准正文' in got


def test_charrefs_are_decoded():
    html = _page(f'<div class="content">{TEXT} A&amp;B &lt;tag&gt;</div>')
    got = BF.main_container(html)
    assert 'A&B' in got and '<tag>' in got


# ---------------------------------------------------------------------------
# 四、接进链路
# ---------------------------------------------------------------------------

def test_fetch_document_uses_container(monkeypatch):
    from engines import fallback as fb
    html = _page(f'<div class="header">{SKELETON}</div>'
                 f'<article><p>{TEXT}</p></article>').encode('utf-8')
    monkeypatch.setattr(fb, '_http_get', lambda *a, **k: html)
    text, err, info = BF.fetch_document('https://www.sohu.com/a/1')
    assert err == '' and info.get('source') == 'web'
    assert '商业频道最新文章' not in text
    assert '专精特新中小企业认定标准正文' in text


def test_fetch_document_falls_back_to_full_text(monkeypatch):
    """容器太短（<400 字）→ 退回旧路径，逐字与改前一致。"""
    from engines import fallback as fb
    page = '<html><body><div>北京市中试平台项目补贴按 20% 补助。</div></body></html>'.encode('utf-8')
    monkeypatch.setattr(fb, '_http_get', lambda *a, **k: page)
    text, err, _ = BF.fetch_document('https://kw.beijing.gov.cn/a.html')
    assert err == '' and '中试平台项目补贴' in text