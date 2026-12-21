"""检索通道保真（v6.145）：新通道 + "只搜了首项"的判定。

实测背景（2026-12-15，本机同一出口）：

| 通道 | 发 `技术转移 政策` 拿回什么 | 能不能连打 |
| --- | --- | --- |
| `bing-html` | 10 条「技术」的词条页（baike/技术、runoob…），页面标题仍回显整条查询 | 能，但永远只搜首项 |
| `bing-academic` | 10 条 gov.cn / most.gov.cn 的政策原文，带摘要 | 能（实测 3 连打都正常） |
| `baidu-html` | 正确结果，但连打两三发后回 0（风控） | 不能当主力 |
| `duckduckgo` / `mojeek` / `brave` / `startpage` / `yandex` | None | 不可用 |

同一问句的整跑对照（`--depth quick`）：
- `--sources bing-html`：10 条结果，**0 条相关**、锚词 0/10、保真判 `degenerate`；
- `--sources bing-academic`：10 条结果，**8 条相关**、8 条落进叶子、保真判 `ok`。

这份文件钉两件事：
1. 新通道能解析、且**不许带 setlang**（带了整条通道空转，实测 249KB→71KB、aca_algo 10→0）；
2. "只搜首项"能被判定出来，且**判不了不算通过**（`untestable` ≠ `ok`）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import q_fidelity as qf                                # noqa: E402
from engines import fallback as fb                     # noqa: E402


# ---------------------------------------------------------------- 夹具

# 从真实学术端点缩出来的两条结果：li.aca_algo > h2 a + .aca_caption
ACADEMIC_FIXTURE = '''
<ol id="b_results">
  <li class="aca_algo">
    <h2 class=""><a href="https://www.gov.cn/zhengce/content/2017-09/26/content_1.htm" h="ID=SERP,5312.1">
      国务院关于印发国家<strong>技术转移</strong>体系建设方案的通知_科技 ...</a></h2>
    <div class="aca_caption">
      <div class="caption_display_url"><cite>https://www.gov.cn/zhengce/content/2017-09/26/...</cite></div>
      <div class="caption_abstract"><p>建设和完善国家技术转移体系，对于促进科技成果资本化产业化 …</p></div>
    </div>
  </li>
  <li class="aca_algo">
    <h2 class=""><a href="https://www.most.gov.cn/xxgk/xinxifenlei/fgzc/gfxwj/t2020.htm" h="ID=SERP,5313.1">
      关于印发国家<strong>技术转移</strong>促进行动实施方案的通知</a></h2>
    <div class="aca_caption">
      <div class="caption_display_url"><cite>https://www.most.gov.cn/xxgk/...</cite></div>
      <div class="caption_abstract"><p>技术转移是我国实施自主创新战略的重要内容 …</p></div>
    </div>
  </li>
</ol>
'''

# 解析不出结果的页面（取到了，但没有 aca_algo）
ACADEMIC_NO_ITEMS = '<html><body><div id="b_results">没有结果块</div></body></html>'


def _page(html: str) -> bytes:
    """补齐到真 SERP 量级，否则 `_stub_page` 会判成"被风控的空壳页"（另一条测试）"""
    filler = '<!--' + 'x' * (fb.SERP_MIN_BYTES + 1024) + '-->'
    return (html + filler).encode('utf-8')


def _fake_get(page: bytes, seen: list):
    def _get(url, **kwargs):
        seen.append(url)
        return page
    return _get


# ---------------------------------------------------------------- 1. 新通道解析

def test_academic_parses_items(monkeypatch):
    seen = []
    monkeypatch.setattr(fb, '_http_get', _fake_get(_page(ACADEMIC_FIXTURE), seen))
    got = fb.BingAcademicHtmlEngine().search('技术转移 政策', max_results=10)
    assert got and len(got) == 2
    first = got[0]
    assert first.title.startswith('国务院关于印发国家技术转移体系建设方案的通知')
    assert first.url == 'https://www.gov.cn/zhengce/content/2017-09/26/content_1.htm'
    assert '建设和完善国家技术转移体系' in first.content
    # 摘要尾巴的省略号是排版，不是内容
    assert not first.content.endswith('…')
    assert first.source == 'bing-academic'
    assert first.engine == 'bing-academic'


def test_academic_url_has_no_setlang(monkeypatch):
    """带 setlang 时学术端点回的是通用外壳（0 个 aca_algo）——这条是回归钉。

    实测：同一个 q 加 `setlang=zh-CN` → 71KB / aca_algo 0；不加 → 249KB / aca_algo 10。
    """
    seen = []
    monkeypatch.setattr(fb, '_http_get', _fake_get(_page(ACADEMIC_FIXTURE), seen))
    fb.BingAcademicHtmlEngine().search('技术转移 政策', max_results=10)
    assert seen, '没有发出请求'
    assert 'setlang' not in seen[0]
    assert 'q=' in seen[0]


def test_academic_empty_when_no_items(monkeypatch):
    """取到页面但一条没解析出来 → []（真 0 结果），不是 None（通道故障）"""
    monkeypatch.setattr(fb, '_http_get', _fake_get(_page(ACADEMIC_NO_ITEMS), []))
    assert fb.BingAcademicHtmlEngine().search('技术转移 政策') == []


def test_academic_none_when_stub(monkeypatch):
    """空壳页（被风控）→ None，让断路器把它记成通道失败"""
    monkeypatch.setattr(fb, '_http_get', lambda url, **kw: b'<html>blocked</html>')
    assert fb.BingAcademicHtmlEngine().search('技术转移 政策') is None


def test_academic_rejects_pseudo_links(monkeypatch):
    """伪链接不许当结果（会一路进证据账本）"""
    html = ('<ol><li class="aca_algo"><h2><a href="javascript:;">假结果</a></h2>'
            '</li></ol>')
    monkeypatch.setattr(fb, '_http_get', _fake_get(_page(html), []))
    assert fb.BingAcademicHtmlEngine().search('技术转移 政策') == []


def test_academic_metadata():
    m = fb.BingAcademicHtmlEngine().metadata
    assert m.name == 'bing-academic'
    assert m.layer == 4
    assert m.requires_config is False
    assert 'search' in m.capabilities


def test_academic_priority_before_baidu_and_bing():
    """排序按实测保真度：ddg(300) → bing-academic(305) → baidu(310) → bing(320)"""
    prio = {}
    for cls in (fb.DuckDuckGoEngine, fb.BingAcademicHtmlEngine,
                fb.BaiduHtmlEngine, fb.BingHtmlEngine):
        prio[cls().metadata.name] = cls().metadata.priority
    assert prio['duckduckgo'] < prio['bing-academic'] < prio['baidu-html'] < prio['bing-html']


def test_registry_has_academic_engine():
    import research
    reg = research.build_registry()
    assert 'bing-academic' in reg.get_names()
    assert 'bing-academic' in [e.get_name() for e in reg.get_by_layer(4)]


# 站内实体卡 + href 里带实体：真实页面查 `python` 时整页都是这种
BING_ENTITY_FIXTURE = '''
<ol id="b_results">
  <li class="aca_algo"><h2><a href="/academic/profile?id=b42a484b&amp;e=a1">Machine Learning</a></h2>
    <div class="aca_caption"><div class="caption_venue">Nature</div></div></li>
  <li class="aca_algo"><h2><a href="https://cn.bing.com/academic/profile?id=7f70d">Python</a></h2></li>
  <li class="aca_algo"><h2><a href="https://gxt.jiangxi.gov.cn/a.html?x=1&amp;y=2">江西省制造业中试平台管理办法</a></h2>
    <div class="aca_caption"><div class="caption_abstract"><p>为规范中试平台管理 …</p></div></div></li>
</ol>
'''


def test_academic_drops_bing_internal_entity_cards(monkeypatch):
    '''必应自己的实体页不是一手来源：查泛词时它能把整页占满。

    实测询 'python'：10 条全是 `/academic/profile?id=…`，标题是「Python」这种词条名。
    这种结果**点得开、但不是来源**，收进账本会让 Tier 分级与引用追溯失真。
    '''
    monkeypatch.setattr(fb, '_http_get', _fake_get(_page(BING_ENTITY_FIXTURE), []))
    got = fb.BingAcademicHtmlEngine().search('python', max_results=10)
    assert [r.title for r in got] == ['江西省制造业中试平台管理办法'], got


def test_academic_unescapes_amp_in_href(monkeypatch):
    '''`&amp;` 不解放进账本，报告里的链接就点不干净（实体在 shell 里还能跑）'''
    monkeypatch.setattr(fb, '_http_get', _fake_get(_page(BING_ENTITY_FIXTURE), []))
    got = fb.BingAcademicHtmlEngine().search('中试平台 管理办法', max_results=10)
    assert got[0].url == 'https://gxt.jiangxi.gov.cn/a.html?x=1&y=2', got[0].url


def test_academic_has_probe_registered():
    '''没登记探针的引擎会以「--list 绿、实跑 0 条」的形态逃过闸门（v6.41 教训）'''
    import probe
    q = probe.PROBE_QUERIES.get('bing-academic')
    assert q, 'bing-academic 没有登记功能探针'
    # 探针词必须多词：单词/英文泛词会退化成必应实体卡（已过滤）→ 探针误报 0 条
    assert len(q.split()) >= 2, f'探针词 {q!r} 太短，会被实体卡打成 0 条'
    names = [e.get_name() for e in probe.probeable_engines(
        __import__('research').build_registry().get_all())]
    assert 'bing-academic' in names


# ---------------------------------------------------------------- 1b. 三种病因

class _R:
    """探针夹具：一条结果的最小形状（与 v6.105 的夹具同构）"""

    def __init__(self, title, engine, capped=True):
        self.title = title
        self.content = title
        self.engine = engine
        self.craap_score = {'relevance': 0.0 if capped else 40.0,
                            'relevance_capped': capped}


def _diag(results, fidelity=None, capsys=None):
    import research
    out = research._report_language_mismatch(
        results, '技术转移 政策 中试平台 补贴', fidelity=fidelity)
    return out, (capsys.readouterr().err if capsys else '')


def _paper():
    return _R('中韩移动支付平台技术架构与用户体验对比', 'openalex')


def test_academic_corpus_is_named_as_wrong_source(capsys):
    """论文库里捞不到政策原文，不是"词写窄了"——真跑：openalex 10 条全跑偏。"""
    out, err = _diag([_paper(), _R('电力技术中节能技术应用', 'openalex')], capsys=capsys)
    assert out['source_choice'] is True
    assert '源选错了' in err and '论文/期刊' in err
    assert 'bing-academic' in err            # 指路必须给能用的源
    assert '查询词太窄' not in err


def test_web_corpus_still_says_narrow_query(capsys):
    """网页源上没命中，才是真的"词太窄/太泛"——不能一并改口径"""
    out, err = _diag([_R('向量数据库选型实践', 'baidu-serp')], capsys=capsys)
    assert out['source_choice'] is False
    assert '查询词太窄' in err


def test_academic_whitelist_excludes_bing_academic():
    """`bing-academic` 名叫 academic，实际能直出 gov.cn 政策原文——不算论文库"""
    import research
    assert 'bing-academic' not in research.ACADEMIC_CORPUS_ENGINES
    assert {'openalex', 'semantic-scholar', 'pubmed'} <= research.ACADEMIC_CORPUS_ENGINES


def test_degenerate_branch_needs_the_engine_to_be_in_this_group(capsys):
    """削词发生在**别的**引擎上时，不许对这批结果说"只搜了首项"。

    真跑形态：openalex 的 unrated（库选错）被告知"换 bing-academic"，
    而削词的是 bing-html —— 指路指反比不说更坏。
    """
    out, err = _diag([_paper()], fidelity={'worst': 'degenerate',
                                           'degenerate_engines': ['bing-html']},
                     capsys=capsys)
    assert '只搜了首项' not in err
    assert out['source_choice'] is True     # 回到"源选错了"


def test_degenerate_branch_fires_when_engine_matches(capsys):
    out, err = _diag([_R('技术（人类在生产劳动中积累的经验）_百科', 'bing-html')],
                     fidelity={'worst': 'degenerate',
                               'degenerate_engines': ['bing-html']}, capsys=capsys)
    assert '只搜了首项' in err
    assert out['source_choice'] is False


# ---------------------------------------------------------------- 2. 内容词

def test_terms_drop_operators_and_quotes():
    got = qf.content_terms('"技术转移" 政策 site:gov.cn -知乎 2025 中试')
    assert got == ['技术转移', '政策', '知乎', '中试']


def test_terms_keep_short_latin():
    assert qf.content_terms('LFP 储能 度电成本') == ['LFP', '储能', '度电成本']


def test_terms_dedup_and_empty():
    assert qf.content_terms('中试 中试') == ['中试']
    assert qf.content_terms('') == []
    assert qf.content_terms('2025 2026') == []


# ---------------------------------------------------------------- 3. 判定

def _results(titles, engine='bing-html', query='技术转移 政策'):
    return [{'title': t, 'content': '', 'engine': engine, 'query': query} for t in titles]


DEGENERATE_TITLES = [
    '技术（人类在生产劳动中积累的经验、知识及操作技巧 …',
    '技术（技术在世界知识产权中的定义）_百度百科',
    '技术：定义、分类与特性-CSDN博客',
    '菜鸟教程',
    '技术导航-精选全球技术网站',
]

OK_TITLES = [
    '国务院关于印发国家技术转移体系建设方案的通知',
    '科技部 教育部推进高等学校专业化技术转移机构建设',
    '国家技术转移促进行动实施方案',
    '技术转移 政策问答：谁能享受补贴',
]


def test_degenerate_detected_on_real_shape():
    """真实失效长这样：首词以「技术」形态出现（字面不含整词），其余词全 0"""
    a = qf.assess('技术转移 政策', _results(DEGENERATE_TITLES))
    assert a['verdict'] == 'degenerate'
    assert a['missing'] == ['政策']
    assert a['support']['技术转移'] >= 3      # 前缀档放宽后才有的命中
    assert a['n_results'] == 5


def test_ok_when_all_terms_hit():
    a = qf.assess('技术转移 政策', _results(OK_TITLES))
    assert a['verdict'] == 'ok'
    assert a['missing'] == []


def test_partial_lists_missing_terms():
    titles = [t for t in OK_TITLES]           # 有「技术转移」有「政策」
    a = qf.assess('技术转移 政策 中试', _results(titles))
    assert a['verdict'] == 'partial'
    assert '中试' in a['missing']


def test_single_term_is_untestable_not_ok():
    a = qf.assess('中试平台', _results(DEGENERATE_TITLES))
    assert a['verdict'] == 'untestable'
    assert '没有"被削成首项"这回事' in a['reason']


def test_too_few_results_is_untestable():
    a = qf.assess('技术转移 政策', _results(DEGENERATE_TITLES[:2]))
    assert a['verdict'] == 'untestable'


def test_leading_zero_is_untestable_not_degenerate():
    """首词一条都没命中 → 判不出是被削词还是走偏，不许硬判成 degenerate"""
    a = qf.assess('技术转移 政策', _results(['红烧肉做法', '家常菜谱', '美食天下']))
    assert a['verdict'] == 'untestable'
    assert '判不出' in a['reason']


def test_assess_run_groups_by_engine_and_query():
    rs = _results(DEGENERATE_TITLES, engine='bing-html') + \
        _results(OK_TITLES, engine='bing-academic')
    p = qf.assess_run(rs)
    assert p['n_groups'] == 2
    assert p['degenerate_engines'] == ['bing-html']
    assert p['by_verdict']['degenerate'] == 1
    assert p['by_verdict']['ok'] == 1
    assert p['worst'] == 'degenerate'


def test_assess_run_skips_results_without_query():
    rs = _results(OK_TITLES) + [{'title': 'x', 'content': '', 'engine': 'bing-html'}]
    p = qf.assess_run(rs)
    assert p['n_groups'] == 1
    assert p['n_skipped_no_query'] == 1


def test_assess_run_empty():
    p = qf.assess_run([])
    assert p['n_groups'] == 0
    assert p['worst'] == 'untestable'


def test_one_line_silent_when_clean():
    assert qf.one_line(qf.assess_run(_results(OK_TITLES))) == ''
    assert qf.one_line(None) == ''


def test_one_line_names_engine_and_route_out():
    line = qf.one_line(qf.assess_run(_results(DEGENERATE_TITLES)))
    assert 'bing-html' in line
    assert 'bing-academic' in line          # 指路，不只报病
    assert '不是「没资料」' in line


def test_render_md_has_table():
    md = qf.render_md(qf.assess_run(_results(DEGENERATE_TITLES)))
    assert '检索保真' in md and '| 引擎 |' in md and '只搜了首项' in md


# ---------------------------------------------------------------- 4. 接线

def test_research_wires_fidelity():
    """产出必须带 query_fidelity，且语言诊断要能读到它（否则误诊照旧）"""
    src = (Path(__file__).parent.parent / 'research.py').read_text(encoding='utf-8')
    assert "'query_fidelity': query_fidelity" in src
    assert 'import q_fidelity' in src
    assert 'fidelity=query_fidelity' in src
    # 误诊修正：保真判 degenerate 时不再说"查询词太窄"
    assert '这次不是词的问题' in src
    # 顺序：保真必须在语言诊断之前算（否则那条调用拿到的是未定义变量）
    assert src.find('import q_fidelity') < src.find('fidelity=query_fidelity')
