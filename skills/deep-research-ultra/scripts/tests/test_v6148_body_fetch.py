# -*- coding: utf-8 -*-
"""v6.148 正文补全：六态完整性 + 判定吃正文、展示吃摘要。

这一版最容易犯的错不是"抓不到"，而是**抓到了却顺手改坏了别的东西**：
覆盖 `content` 会让报告正文膨胀、把摘要语义抹掉；让正文去抬时效/准确性，
会把一次抓取偷偷记成四个维度的功劳。所以这里的断言一半在测"生效应生效"，
另一半在测"不该变的没变"。
"""
import pytest
import os

from engines.base import SearchResult
import body_fetch as bf
from score import CraapScorer


QUERY = '技术转移 政策 中试平台 补贴'
BODY = ('对通过认定授牌并投入运行的省级新材料中试平台，按技术水平分档给予支持：'
        '技术转移与中试平台补贴单个项目最高 500 万元，中试平台设备购置按 20% 补助，'
        '政策适用范围覆盖省内注册的独立法人单位，有效期至 2028 年 12 月 10 日。') * 4


def _r(**kw):
    base = dict(title='关于中试平台补贴的通知', url='https://www.example.gov.cn/a.html',
                content='合肥市出台政策，对中试平台建设和运营提供高额补贴。', source='bing-academic')
    base.update(kw)
    return SearchResult(**base)


# ---------------------------------------------------------------- 纯函数
def test_six_statuses_are_stable_contract():
    """六态是数据契约，名字被别处引用（报告/账本），不许悄悄改。"""
    assert bf.ALL_STATUSES == ('METADATA_ONLY', 'SNIPPET_ONLY', 'ABSTRACT_ONLY',
                               'PARTIAL_TEXT', 'BODY_EXTRACTED', 'FETCH_FAILED')


@pytest.mark.parametrize('kw,expect', [
    (dict(content='', title='只有标题'), bf.METADATA_ONLY),
    (dict(content='合肥出台政策支持中试平台。'), bf.SNIPPET_ONLY),
    (dict(content='这' * 200, engine='openalex'), bf.ABSTRACT_ONLY),
    (dict(content='这' * 200, engine='tavily'), bf.ABSTRACT_ONLY),
    (dict(body_text='短' * 30), bf.PARTIAL_TEXT),
    (dict(body_text='正' * 500), bf.BODY_EXTRACTED),
    (dict(fetch_error='URLError:timed out', body_text='正' * 500), bf.FETCH_FAILED),
])
def test_classify_six_states(kw, expect):
    assert bf.classify(_r(**kw)) == expect


def test_classify_prefers_recorded_failure_over_long_content():
    """抓失败但手上还留着引擎的长摘要时，不许判成 ABSTRACT_ONLY 把失败藏起来。"""
    r = _r(content='这' * 300, fetch_error='HTTP 403')
    assert bf.classify(r) == bf.FETCH_FAILED


def test_chars_of_ignores_whitespace():
    assert bf.chars_of(' 中 试 平 台\n\n补贴 ') == 6
    assert bf.chars_of('') == 0


def test_nav_ratio_flags_navigation_heavy_text():
    nav = '首页 当前位置：首页 > 政务公开。版权所有 主办单位。联系我们。无障碍浏览。'
    assert bf.nav_ratio(nav) > 0.5
    assert bf.nav_ratio(BODY) == 0.0


def test_looks_like_shell_on_short_and_nav_heavy():
    assert bf.looks_like_shell('跳转中……')
    assert bf.looks_like_shell('首页 当前位置。版权所有 主办单位。联系我们。无障碍浏览。'
                               '扫一扫。返回顶部。更多>。')
    assert not bf.looks_like_shell(BODY)


def test_attachment_suffix_detected():
    assert bf.attachment_suffix('https://x.gov.cn/a.pdf?x=1') == '.pdf'
    assert bf.attachment_suffix('https://x.gov.cn/a.DOCX') == '.docx'
    assert bf.attachment_suffix('https://x.gov.cn/a.html') == ''


# ---------------------------------------------------------------- enrich
def _fake_fetcher(mapping):
    calls = []

    def _f(url):
        calls.append(url)
        return mapping.get(url, ('', 'not_mocked'))
    _f.calls = calls
    return _f


def test_enrich_fills_body_text_but_leaves_content_alone():
    """核心断言：正文进 body_text，content 仍是摘要（报告展示形态一个字都不变）。"""
    r = _r()
    before = r.content
    f = _fake_fetcher({r.url: (BODY, '')})
    stats = bf.enrich([r], fetcher=f)
    assert stats['ok'] == 1 and stats['targets'] == 1
    assert r.body_text == BODY
    assert r.content == before, 'content 被覆盖了——报告/markdown 会跟着膨胀'
    assert r.body_status == bf.BODY_EXTRACTED
    assert r.body_chars == bf.chars_of(BODY)
    assert stats['median_chars'] == bf.chars_of(BODY)


def test_enrich_records_failure_and_keeps_content():
    r = _r()
    before = r.content
    stats = bf.enrich([r], fetcher=_fake_fetcher({r.url: ('', 'URLError:timed out')}))
    assert stats['failed'] == 1
    assert r.fetch_error == 'URLError:timed out'
    assert r.body_status == bf.FETCH_FAILED
    assert r.body_text == ''
    assert r.content == before
    assert stats['errors'] == {'URLError': 1}


def test_enrich_shell_does_not_become_body_text():
    """壳（跳转页/风控页）不许进判定——壳里的无关词会把命中率抬上去。"""
    r = _r()
    stats = bf.enrich([r], fetcher=_fake_fetcher({r.url: ('跳转中，请稍候……', '')}))
    assert stats['ok'] == 0 and stats['shell'] == 1
    assert r.body_text == ''
    assert r.body_status == bf.PARTIAL_TEXT


def test_enrich_skips_attachments_and_academic_in_auto_mode():
    # v6.149 起 `.pdf` 不再"跳过"，改用 .docx 测"附件不读"这条规则本身
    doc = _r(url='https://x.gov.cn/notice.docx')
    paper = _r(url='https://doi.org/10.1/abc', engine='openalex')
    page = _r(url='https://y.gov.cn/b.html')
    f = _fake_fetcher({page.url: (BODY, ''), doc.url: (BODY, ''), paper.url: (BODY, '')})
    stats = bf.enrich([doc, paper, page], fetcher=f, skip_academic=True)
    assert stats['attachment_skipped'] == 1
    assert stats['academic_skipped'] == 1
    assert stats['targets'] == 1
    assert f.calls == [page.url], '附件与学术库不该发起抓取'
    assert doc.raw.get('unread_attachment') == '.docx'


def test_enrich_sends_pdf_into_fetch_queue():
    """v6.149 行为变更：`.pdf` 不再被 attachment_suffix 拦在门外，它要进队列抽文本层。"""
    pdf = _r(url='https://x.gov.cn/notice.pdf')
    f = _fake_fetcher({pdf.url: (BODY, '')})
    stats = bf.enrich([pdf], fetcher=f)
    assert stats['targets'] == 1
    assert f.calls == [pdf.url]
    assert stats['attachment_skipped'] == 0


def test_enrich_breaker_stops_after_three_consecutive_failures():
    rs = [_r(url=f'https://x.gov.cn/{i}.html') for i in range(8)]
    f = _fake_fetcher({})           # 全部失败
    stats = bf.enrich(rs, fetcher=f, workers=1)
    assert stats['stopped'] == 'breaker'
    assert stats['attempted'] == bf.MAX_CONSEC_FAIL
    assert len(f.calls) == bf.MAX_CONSEC_FAIL, '熔断之后不许再发请求'


def test_enrich_budget_stops_and_reports():
    rs = [_r(url=f'https://x.gov.cn/{i}.html') for i in range(6)]
    t = [0.0]

    def clock():
        t[0] += 50.0
        return t[0]

    f = _fake_fetcher({r.url: (BODY, '') for r in rs})
    stats = bf.enrich(rs, fetcher=f, budget_sec=90, workers=1, clock=clock)
    assert stats['stopped'] == 'budget'
    assert stats['attempted'] < len(rs), '预算用完就该停手，不许硬撑'


def test_enrich_dedupes_same_url():
    a = _r(url='https://x.gov.cn/same.html')
    b = _r(url='https://x.gov.cn/same.html#frag')
    f = _fake_fetcher({a.url: (BODY, '')})
    stats = bf.enrich([a, b], fetcher=f)
    assert len(f.calls) == 1
    assert stats['targets'] == 1


def test_enrich_disabled_sends_no_request():
    r = _r()
    f = _fake_fetcher({})
    stats = bf.enrich([r], fetcher=f, enabled=False)
    assert f.calls == []
    assert stats['enabled'] is False
    assert r.body_status == bf.SNIPPET_ONLY, '关掉补全也要把六态补上，不能留空'


def test_enrich_limit_caps_targets():
    rs = [_r(url=f'https://x.gov.cn/{i}.html') for i in range(10)]
    f = _fake_fetcher({r.url: (BODY, '') for r in rs})
    stats = bf.enrich(rs, fetcher=f, limit=3)
    assert stats['targets'] == 3


def test_summary_line_never_silent():
    """抓成 0 条也必须说清为什么——这一版的存在理由就是"不许静默降级"。"""
    line = bf.summary_line({'enabled': True, 'targets': 5, 'ok': 0, 'failed': 5,
                            'errors': {'URLError': 5}, 'shell': 0,
                            'attachment_skipped': 0, 'academic_skipped': 0,
                            'stopped': '', 'median_chars': 0,
                            'by_status': {bf.FETCH_FAILED: 5}})
    assert '抓成 0/5' in line and 'URLError' in line
    assert '已关闭' in bf.summary_line({'enabled': False})


# ---------------------------------------------------------------- 与 score 的接线
def test_relevance_uses_body_while_other_dimensions_use_snippet():
    sc = CraapScorer()

    def mk(body=''):
        return SearchResult(title='关于中试平台补贴的通知',
                            url='https://www.miit.gov.cn/a.html',
                            content='一句话摘要：政策支持中试平台。',
                            source='bing-academic', body_text=body,
                            published_date='2025-11-01', author='')

    plain = sc.score(mk(), query=QUERY)
    rich = sc.score(mk(BODY), query=QUERY)
    assert rich['relevance'] > plain['relevance'], '正文没进相关性判定'
    for dim in ('currency', 'authority', 'accuracy', 'purpose'):
        assert rich[dim] == plain[dim], f'{dim} 不该因为抓到正文而变'


def test_score_accepts_dict_with_body_text():
    sc = CraapScorer()
    d = {'title': '关于中试平台补贴的通知', 'url': 'https://www.miit.gov.cn/a.html',
         'content': '一句话摘要：政策支持中试平台。', 'source': 'bing-academic',
         'body_text': BODY}
    out = sc.score(d, query=QUERY)
    assert out['relevance'] > 0


# ---------------------------------------------------------------- 数据契约
def test_to_dict_carries_status_but_not_full_body():
    r = _r(body_text=BODY, body_status=bf.BODY_EXTRACTED, body_chars=len(BODY),
           fetch_error='')
    d = r.to_dict()
    assert d['body_status'] == bf.BODY_EXTRACTED
    assert d['body_chars'] == len(BODY)
    assert 'body_text' not in d, '2700 字正文不许进每条 JSON'


def test_fetch_text_goes_through_project_transport(monkeypatch):
    """必须走 engines.fallback._http_get（出口白名单/TLS/失败原因都在那层）。"""
    import engines.fallback as fb
    seen = {}

    def fake_get(url, **kw):
        seen['url'] = url
        seen['kw'] = kw
        return '<html><body><p>中试平台补贴最高 500 万元</p></body></html>'.encode('utf-8')

    monkeypatch.setattr(fb, '_http_get', fake_get)
    text, err = bf.fetch_text('https://x.gov.cn/a.html', timeout=7)
    assert err == '' and '中试平台补贴最高 500 万元' in text
    assert seen['url'] == 'https://x.gov.cn/a.html'
    assert seen['kw'].get('timeout') == 7


def test_fetch_text_reports_reason_instead_of_raising(monkeypatch):
    import engines.fallback as fb
    monkeypatch.setattr(fb, '_http_get', lambda url, **kw: None)
    monkeypatch.setattr(fb, 'LAST_HTTP_ERROR', 'HTTP 403 被拦', raising=False)
    text, err = bf.fetch_text('https://x.gov.cn/a.html')
    assert text == ''
    assert '403' in err


def test_body_fetch_source_has_no_bare_urlopen():
    """v6.148 自检：新模块不许自己发请求（全库传输契约 test_v6151 的要求）。"""
    import pathlib
    src = pathlib.Path(bf.__file__).read_text(encoding='utf-8')
    assert 'urlopen' not in src


# ---------------------------------------------------------------- 剥脚本（真跑撞出来的坑）
def test_strip_boilerplate_removes_script_body_not_just_tags():
    """`<script>` **里面的代码**也必须删。

    实跑证据：6 条北京市政府政策页，未剥离时"正文"中位 17114 字，点开全是
    `var _yfx_nodeid = "..."` 与 `$("#closets").click(...)`；而且 JS 里内联着
    `_yfx_title = "关于做好2026年本市中试平台项目…"`，标题词被重复计入命中，
    相关性因此虚高。剥离后同一批页面降到 2705 字，相关性中位仍是 58——
    说明分数来自正文，不是脚本噪声。
    """
    html = ('<html><head><style>.leftbox{float:left}</style>'
            '<script>var _yfx_nodeid="79476";$("#closets").click(function(){hide()});</script>'
            '</head><body><p>中试平台补贴最高 500 万元。</p>'
            '<!-- 注释里也藏着东西 --></body></html>')
    out = bf.strip_boilerplate(html)
    assert '中试平台补贴最高 500 万元' in out
    for junk in ('_yfx_nodeid', 'float:left', '#closets', '注释里也藏着东西'):
        assert junk not in out, f'{junk} 没被剥掉'


def test_strip_boilerplate_handles_unclosed_script():
    truncated = '<body><p>正文一句。</p><script>var x=1;function(){'
    out = bf.strip_boilerplate(truncated)
    assert '正文一句' in out
    assert 'var x=1' not in out


def test_fetch_text_extracts_in_the_right_order(monkeypatch):
    """端到端：必须先剥 script 再去标签，顺序反了代码就混进正文。"""
    import engines.fallback as fb
    page = ('<html><head><script>var a=1;document.write("x")</script></head>'
            '<body><div>北京市中试平台项目补贴按 20% 补助。</div></body></html>')
    monkeypatch.setattr(fb, '_http_get', lambda url, **kw: page.encode('utf-8'))
    text, err = bf.fetch_text('https://kw.beijing.gov.cn/a.html')
    assert err == ''
    assert '中试平台项目补贴' in text
    assert 'document.write' not in text and 'var a=1' not in text
    assert bf.code_hits(text) == 0


def test_code_hits_flags_residual_script():
    raw = '正文 ' + ' '.join('var a%d=1;function(){document.x=1}' % i for i in range(5))
    assert bf.code_hits(raw) > 3
    assert bf.code_hits('这是正常的中文正文，一句代码都没有。') == 0


def test_gov_cn_is_allowed_by_default_but_boundary_holds():
    """默认放行 `.gov.cn`：这是唯一按「内容性质」进白名单的一类，边界必须钉住。

    放行它的依据是「政府公开信息、来源可审计」，不是「用户可能想抓」——
    所以这条测试同时钉两件事：政策站默认可抓，以及形似域名不许跟着进来。
    """
    from engines.fallback import egress_denied_reason

    for url in ('https://www.gov.cn/zhengce/x.htm',
                'https://www.miit.gov.cn/zwgk/a.html',
                'https://kjj.wuhan.gov.cn/a.html',
                'https://kw.beijing.gov.cn/a.html'):
        assert egress_denied_reason(url) == '', f'{url} 应默认放行（政策正文所在站）'

    for url in ('https://evil.example/gov.cn',
                'https://gov.cn.evil.io/x',
                'https://fakegov.cn/x',
                'https://gov-cn.example/x'):
        assert egress_denied_reason(url), f'{url} 必须仍被拒（形似域名不许搭便车）'


def test_default_allowlist_does_not_open_arbitrary_sites():
    """放开政策站不等于放开任意站：商业转载站仍要显式声明。"""
    from engines.fallback import egress_denied_reason

    assert egress_denied_reason('https://blog.csdn.net/x/article/details/1')
    assert egress_denied_reason('https://www.sc.xinhuanet.com/x')


# ---------------------------------------------------------------- 出口白名单（L1/I2）
def test_egress_denial_is_not_counted_as_network_failure():
    """白名单拒是策略决定，不许混进"抓取失败"，更不许触发熔断。

    实跑证据：不区分时，一次政策调研会报「3 条没抓到，连续 3 次失败已熔断」，
    读起来像整站不可达；真相是白名单没放行，用户该做的是 --allow-host。
    """
    rs = [_r(url=f'https://www{i}.gov.cn/a.html') for i in range(5)]
    deny = ('出口白名单拒绝 www0.gov.cn：不在启动时固定的允许清单内（L1/I2）', '')
    f = _fake_fetcher({})
    f = lambda url: ('', '出口白名单拒绝 %s：不在启动时固定的允许清单内（L1/I2）'
                     % url.split('/')[2])
    stats = bf.enrich(rs, fetcher=f, workers=1)
    assert stats['egress_denied'] == 5
    assert stats['failed'] == 0, '被拒不许算成网络失败'
    assert stats['stopped'] == '', '被拒不许触发熔断'
    line = bf.summary_line(stats)
    assert '白名单' in line and '--allow-host' in line


def test_is_egress_denial_matches_only_policy_refusals():
    assert bf.is_egress_denial('出口白名单拒绝 x.gov.cn：不在启动时固定的允许清单内（L1/I2）')
    assert not bf.is_egress_denial('URLError:timed out')
    assert not bf.is_egress_denial('HTTP 403')


def test_allow_host_is_startup_fixed_and_revocable(monkeypatch):
    """授予靠环境变量（启动时固定），撤掉必须立刻回到拒绝——I2 的强度就靠这一条。"""
    from engines.fallback import egress_denied_reason

    url = 'https://blog.csdn.net/zixun/article/details/139291640'
    assert egress_denied_reason(url), '默认必须拒（商业转载站不在白名单）'
    monkeypatch.setenv('DRUX_EGRESS_ALLOW', 'csdn.net')
    assert egress_denied_reason(url) == '', '声明后该后缀应放行'
    monkeypatch.delenv('DRUX_EGRESS_ALLOW', raising=False)
    assert egress_denied_reason(url), '撤掉后同一主机必须被拒'


def test_allow_host_rejects_ip_and_private_names():
    import research

    assert research._is_declarable_host('miit.gov.cn')
    assert research._is_declarable_host('kjj.wuhan.gov.cn')
    for bad in ('10.0.0.5', '127.0.0.1', '192.168.1.1/x', 'my.local',
                'cache.internal', 'localhost', 'https://x.gov.cn/a', ''):
        assert not research._is_declarable_host(bad), bad


def test_apply_allow_hosts_merges_env_and_ignores_junk(monkeypatch):
    import research

    monkeypatch.setenv('DRUX_EGRESS_ALLOW', 'gov.cn')
    got = research._apply_allow_hosts(['miit.gov.cn, 10.0.0.5', 'my.local'])
    assert got == ['miit.gov.cn']
    assert 'gov.cn' in os.environ['DRUX_EGRESS_ALLOW']
    assert 'miit.gov.cn' in os.environ['DRUX_EGRESS_ALLOW']
    assert '10.0.0.5' not in os.environ['DRUX_EGRESS_ALLOW']


# ---------------------------------------------------------------- v6.148.2 二进制防线
def test_sniff_binary_recognizes_pdf_and_zip():
    assert bf.sniff_binary(b'%PDF-1.7\n1 0 obj') == 'pdf'
    assert bf.sniff_binary(b'PK\x03\x04\x14\x00') == 'zip_ooxml'
    assert bf.sniff_binary(b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1') == 'ole_office'


def test_sniff_binary_recognizes_nul_bytes():
    assert bf.sniff_binary(b'garbage\x00more') == 'nul_bytes'


def test_sniff_binary_leaves_html_alone():
    assert bf.sniff_binary('<html><body>中试平台补贴</body></html>'.encode('utf-8')) == ''
    assert bf.sniff_binary(b'') == ''
    assert bf.sniff_binary(None) == ''
    # 带 BOM 的网页不许被误判
    assert bf.sniff_binary(b'\xef\xbb\xbf' + '<html>正文</html>'.encode('utf-8')) == ''


def test_fetch_text_never_returns_pdf_bytes_as_text(monkeypatch):
    """实测回归：qingdao.gov.cn 的 .pdf 直链曾被当正文返回 78316 字。

    v6.149 起语义升级——PDF 会真去抽文本层；这份假字节抽不出东西，于是回
    `attachment_scanned:`（要 OCR）。但**不管哪一版，返回值里都不许出现 `%PDF-` 字节**，
    这条性质是这条测试的真正目的，不随错误码改变。
    """
    import engines.fallback as fb
    monkeypatch.setattr(fb, '_http_get', lambda url, **kw: b'%PDF-1.7\n1 0 obj /Type/Catalog')
    text, err = bf.fetch_text('https://www.qingdao.gov.cn/zwgk/x.pdf')
    assert text == ''
    assert '%PDF' not in text
    assert err.startswith('attachment_'), err


def test_enrich_counts_binary_as_unread_attachment_not_failure(monkeypatch):
    """二进制不是网络故障：不设 body_status、不计 failed、不进熔断计数。

    链接刻意**不带 .pdf 后缀**——带后缀的会被 `attachment_suffix` 先拦住，测不到字节层防线。
    真实的漏法就是 `?id=123&download=1` 这种：URL 看不出来，响应是 PDF。
    """
    import engines.fallback as fb
    page = ('<html><body><p>' + '正文' * 400 + '</p></body></html>').encode('utf-8')

    def fake_get(url, **kw):
        return b'%PDF-1.7\n1 0 obj' if 'download' in url else page

    monkeypatch.setattr(fb, '_http_get', fake_get)
    rs = [{'url': 'https://x.gov.cn/attach?download=1'}, {'url': 'https://x.gov.cn/b.html'}]
    stats = bf.enrich(rs)
    # v6.149：PDF 不再算"附件未读"，它被真去读了；这份假 PDF 没有文本层 → 判扫描件
    assert stats['scanned'] == 1
    assert stats['attachment_skipped'] == 0
    assert stats['ok'] == 1 and stats['failed'] == 0
    assert rs[0]['raw']['needs_ocr'] == 'pdf'
    assert not rs[0].get('fetch_error')
    assert rs[1]['body_status'] == bf.BODY_EXTRACTED


def test_enrich_counts_non_pdf_binary_as_unread_attachment(monkeypatch):
    """非 PDF 的二进制（zip/OOXML/OLE）仍然只标记不读。"""
    import engines.fallback as fb
    monkeypatch.setattr(fb, '_http_get', lambda url, **kw: b'PK\x03\x04' + b'\x00' * 64)
    rs = [{'url': 'https://x.gov.cn/attach?download=1'}]
    stats = bf.enrich(rs)
    assert stats['attachment_skipped'] == 1
    assert stats['scanned'] == 0
    assert rs[0]['raw']['unread_attachment'] == 'zip_ooxml'


def _make_cn_pdf(lines):
    """用 reportlab 现造一份带中文的 PDF，给抽取测试用（没有 reportlab 就跳过）。"""
    pytest.importorskip('reportlab')
    import io as _io
    from reportlab.pdfgen import canvas
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    pdfmetrics.registerFont(UnicodeCIDFont('STSong-Light'))
    buf = _io.BytesIO()
    c = canvas.Canvas(buf)
    c.setFont('STSong-Light', 12)
    y = 760
    for ln in lines:
        c.drawString(50, y, ln)
        y -= 20
    c.showPage()
    c.save()
    return buf.getvalue()


def test_real_pdf_text_layer_is_extracted(monkeypatch):
    """真 PDF 的文本层能被抽出来——这是 v6.149 的全部意义所在。"""
    raw = _make_cn_pdf([
        '中试平台补助标准：按项目总投资25%给予补助，最高不超过5000万元。',
        '申报条件：上年度研发费用总额不低于100万元，占营业收入不低于3%。',
    ])
    assert raw[:4] == b'%PDF'
    import engines.fallback as fb
    monkeypatch.setattr(fb, '_http_get', lambda url, **kw: raw)
    text, err, info = bf.fetch_document('https://x.gov.cn/a.pdf')
    assert err == ''
    assert info['source'] == 'pdf'
    assert info['kind'] == 'text' and info['backend']
    assert '最高不超过5000万元' in text
    assert '不低于100万元' in text


def test_short_pdf_is_not_mistaken_for_shell(monkeypatch):
    """短 PDF 不许被判空壳：网页那 400 字门槛是用来识别导航壳的，PDF 没有导航。

    实测这份 PDF 抽出来只有 31 字，原来会落 PARTIAL_TEXT、不进判定。
    """
    raw = _make_cn_pdf(['批复：同意立项。'])
    import engines.fallback as fb
    monkeypatch.setattr(fb, '_http_get', lambda url, **kw: raw)
    t, e, info = bf.fetch_document('https://x.gov.cn/pifu.pdf')
    assert e == '' and len(t) < bf.MIN_BODY_CHARS, '这份样本要短于网页门槛才有意义'
    r = {'url': 'https://x.gov.cn/pifu.pdf'}
    stats = bf.enrich([r])
    assert stats['shell'] == 0, 'PDF 不该被判空壳'
    assert stats['pdf_ok'] == 1
    assert r['body_status'] == bf.BODY_EXTRACTED


def test_real_pdf_body_is_marked_as_attachment_in_enrich(monkeypatch):
    raw = _make_cn_pdf(['专精特新中小企业认定标准：上年度研发费用总额不低于100万元。'])
    import engines.fallback as fb
    monkeypatch.setattr(fb, '_http_get', lambda url, **kw: raw)
    r = {'url': 'https://x.gov.cn/std.pdf'}
    stats = bf.enrich([r])
    assert stats['pdf_ok'] == 1 and stats['ok'] == 1
    assert r['body_status'] == bf.BODY_EXTRACTED
    assert r['raw']['from_attachment'] == 'pdf'
    assert '不低于100万元' in r['body_text']
