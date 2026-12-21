"""v6.140 回归：来源身份（根源/角色/独立性）、时效、L2 数字门。

三个靶子都来自基准实测的「0 issue 0 warning 放行」（v6.138 造尺子之前，
这三种错误都能带着防伪戳出门）：

- **A1** 四个站转载同一份政策原文，被算成四个独立来源 → "≥2 独立来源"
  退化成形式上的交叉验证。该数的是**证据根源**，不是注册域。
- **A2** 已被取代的 2022 年修订版被写成"现行有效"。政府侧有成文标注义务
  （国办发〔2017〕47号 第四条(一)4：文件资料修改/废止/失效应"及时公开，
  并在已发布的原文件上作出明确标注"），所以"已废止"是**写在页面上**的，
  不需要猜——判据应当是"来源上有没有这个标注"，而不是"看起来旧不旧"。
- **A3** 账本 100 亿、正文 150 亿。这不是语义难判，是确定性可判（CiteAlign
  把 Temporal/Unit Hallucination 单列一类幻觉，其算术层就是程序核验），
  所以归 L2，不进 LLM 判据。

本文件还钉住一个从真实报告实测出来的分档（见 `test_number_offscope_is_warning`）：
`benchmarks/linux-ops/run-*` 的账本目录含事后追加的分片，装载后来源顺序与报告
写作当时的编号表不再对应，只用"被引 claim"判会报出 59/112、115/154 处假阳性。
分档后：被引证据里没有、账本别处有 = **引用错位**（warning）；全账本都没有
= **无源数字**（issue）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import freshness  # noqa: E402
import provenance  # noqa: E402
from ledger import ResearchLedger  # noqa: E402
from validate_report import validate_report  # noqa: E402

GOV = 'https://www.gov.cn/zhengce/zhengceku/2025-06/12/content_0001.htm'
WIRE_A = 'https://news-a.example.com/auto/2025/0613/8812.shtml'
WIRE_B = 'https://news-b.example.cn/finance/2025-06-14/99201.html'
EXPLAIN = 'https://industry-c.example.net/insight/nev-subsidy-new-policy'

BODY = ('工业和信息化部关于调整新能源汽车推广应用财政补贴政策的通知。'
        '为促进新能源汽车产业高质量发展，经研究，决定自2026年1月1日起调整'
        '新能源汽车推广应用财政补贴政策。一、纯电动乘用车补贴标准由每辆1.8万元'
        '调整为每辆1.2万元。二、插电式混合动力乘用车补贴标准由每辆1万元调整为'
        '每辆0.6万元。三、燃料电池汽车补贴标准维持不变。四、各地不得对新能源汽车'
        '实行限购、限行。本通知自2026年1月1日起施行，此前有关规定与本通知不一致的，'
        '以本通知为准。')
REPRINT_LEAD = '本报讯 记者昨日从工业和信息化部获悉，'
# 转载的真实形态：加一段自己的导语，后半段被分页/付费墙截掉。实测这对文本
# text_similarity=0.79（跌破 0.86）、verbatim_ratio=0.92（远在 0.6 之上）。
REPRINT_A = REPRINT_LEAD + BODY[:int(len(BODY) * 0.85)]
REPRINT_B = BODY + '（本报记者 整理）'
COMMENTARY = ('一文读懂新能源汽车补贴新政。补贴退坡的速度比行业预期更快：纯电动'
              '乘用车从每辆1.8万元降到1.2万元。对整车企业的直接影响是单车毛利被'
              '压缩约六千元，对换电模式和电池租赁是相对利好。专家称短期影响有限。')


def _src(url, title, content='', tier=2):
    return {'url': url, 'title': title, 'content': content, 'tier': tier}


# ---------------------------------------------------------------- 逐字重合
def test_verbatim_ratio_sees_through_a_new_lead():
    """加导语 + 截尾是转载最常见的做法，整篇 Jaccard 会被这两件事一起稀释。

    实测这对文本：`text_similarity`=0.79（跌破 0.86 阈值）、
    `verbatim_ratio`=0.92。只留整篇相似一条判据，"加导语的转载"就判漏。
    """
    from similarity import text_similarity
    assert text_similarity(BODY, REPRINT_A) < provenance.ROOT_SIMILARITY
    assert provenance.verbatim_ratio(BODY, REPRINT_A) > 0.8
    assert provenance.same_root_text(BODY, REPRINT_A)


def test_verbatim_ratio_on_unrelated_text_is_low():
    assert provenance.verbatim_ratio(BODY, COMMENTARY) < 0.2
    assert not provenance.same_root_text(BODY, COMMENTARY)


# ---------------------------------------------------------------- 角色判定
def test_origin_host_is_origin():
    assert provenance.classify_role(GOV, '通知', BODY) == 'origin'


def test_declared_reprint_is_syndicated():
    text = '转载自工业和信息化部' + BODY
    assert provenance.classify_role(WIRE_A, '四部门发文', text) == 'syndicated'
    assert provenance.declared_origin(text)


def test_explainer_title_is_commentary():
    assert provenance.classify_role(
        EXPLAIN, '一文读懂新能源汽车补贴新政', COMMENTARY) == 'commentary'


def test_reporting_verb_is_not_commentary():
    """「专家称」是报道动词，原创新闻稿最常见的写法，不能当派生文体。

    方错方向的代价不对称：漏判只是少一道护栏，误杀会让本来够数的独立来源
    被压到 1 个、好报告被无谓拦下。
    """
    assert provenance.classify_role(
        WIRE_B, '新能源车补贴退坡落地，专家称短期影响有限', BODY) == 'unknown'


def test_aggregator_host_is_aggregator():
    assert provenance.classify_role(
        'https://news.google.com/articles/CBMi', '某标题') == 'aggregator'


# ---------------------------------------------------------------- 根源分组
def test_root_id_is_order_independent():
    a = provenance._root_id([GOV, WIRE_A])
    b = provenance._root_id([WIRE_A, GOV])
    assert a == b and a.startswith('root:')


def test_four_sites_one_root():
    """A1：四条来源、四个注册域，只有一个证据根源，解读那条另计。"""
    srcs = [_src(GOV, '工业和信息化部关于调整新能源汽车推广应用财政补贴政策的通知', BODY, 1),
            _src(WIRE_A, '四部门发文：新能源车补贴标准明年起调整', REPRINT_A),
            _src(WIRE_B, '新能源车补贴退坡落地，专家称短期影响有限', REPRINT_B),
            _src(EXPLAIN, '一文读懂新能源汽车补贴新政', COMMENTARY, 3)]
    st = provenance.independent_roots(srcs)
    assert st['sources'] == 4 and st['publishers'] == 4
    assert st['roots'] == 1
    assert st['confirmed_roots'] == 1 and st['assumed_roots'] == 0
    assert st['derivative_roots'] == 1
    assert st['role_counts']['commentary'] == 1
    assert st['role_counts']['origin'] == 1


def test_no_body_means_unknown_independence():
    """没有正文也没有出处声明时，是否同源**判不出来**。

    两个方向的假装都有代价：假装独立，四份转载冒充交叉验证；假装同源，
    四家各自采访被合并成一条，真结论被判成单源。所以答案是"互不相同的根源，
    但独立性一个都没核"。
    """
    srcs = [_src(GOV, '通知', ''), _src(WIRE_A, '四部门发文', ''),
            _src(WIRE_B, '补贴退坡落地', ''), _src(EXPLAIN, '一文读懂新政', '')]
    st = provenance.independent_roots(srcs)
    assert st['roots'] == 3
    assert st['assumed_roots'] == 3 and st['confirmed_roots'] == 0
    assert st['derivative_roots'] == 1


def test_short_body_is_not_clustered():
    """导航条/摘要尾巴不足 80 字，不足以判近重复——宁可不判。"""
    srcs = [_src(GOV, 't', '很短的一段话'), _src(WIRE_A, 't', '很短的一段话')]
    st = provenance.independent_roots(srcs)
    assert st['roots'] == 2


def test_effective_count_falls_back_without_body():
    """老账本不存正文，不能因为本版上线就把历史报告的独立性全判成"未核"。"""
    srcs = [{'url': GOV, 'title': '通知', 'tier': 1},
            {'url': WIRE_A, 'title': '四部门发文', 'tier': 2}]
    assert provenance.effective_independent_count(srcs) == 2


def test_describe_mentions_assumed_and_derivative():
    st = provenance.independent_roots([_src(GOV, 'n', ''), _src(WIRE_A, 'n', '')])
    text = provenance.describe(st)
    assert '根源' in text and '未核' in text


# ---------------------------------------------------------------- 时效
def test_extract_dates_reads_labelled_fields():
    d = freshness.extract_dates('成文日期：2022年3月1日\n发布日期：2022-03-05\n'
                                '施行日期：2022 年 5 月 1 日')
    assert d['written_at'] == '2022-03-01'
    assert d['published_at'] == '2022-03-05'
    assert d['effective_from'] == '2022-05-01'


def test_extract_dates_reads_imperative_sentence():
    d = freshness.extract_dates('本办法自2023年1月1日起施行。')
    assert d['effective_from'] == '2023-01-01'


def test_repealed_beats_current():
    """页面上同时有"现行有效"字样和废止标注时，以废止为准。"""
    st, why = freshness.effective_status('（已废止）原《办法》同时废止。现行有效版本见附件。')
    assert st == 'repealed'
    assert '废止' in why                      # 依据要能回指到页面上那句话


def test_future_effective_date_is_not_yet():
    st, _ = freshness.effective_status('本通知自2030年1月1日起施行。', today='2026-12-14')
    assert st == 'not_yet_effective'


def test_bare_youxiao_is_not_a_marker():
    """"有效需求""有效沟通"里的"有效"不是效力标注，收了就是纯噪声。"""
    st, _ = freshness.effective_status('要满足有效需求，做好有效沟通。')
    assert st == 'unknown'


def test_summarize_reports_age_and_status():
    s = freshness.summarize(GOV, '通知', '发布日期：2020-01-01\n本办法自2020年3月1日起施行。',
                            today='2026-12-14')
    assert s['published_at'] == '2020-01-01'
    assert s['effective_from'] == '2020-03-01'
    assert s['age_days'] > 2000
    assert s['effective_status'] in ('current', 'unknown')

def test_policy_like_needs_policy_words_or_gov_host():
    assert freshness.is_policy_like('本办法适用于本市行政区域内的补贴管理。', '')
    assert freshness.is_policy_like('任何内容', GOV)
    assert not freshness.is_policy_like('今天我们聊聊显卡选购。', 'https://example.com/x')


# ---------------------------------------------------------------- 账本接线
@pytest.fixture()
def led(tmp_path):
    L = ResearchLedger(str(tmp_path / 'ledger')).init()
    return L


def test_add_source_fills_provenance_fields(led):
    c = led.add_claim('补贴标准下调', topic='补贴')
    e = led.add_source(c['id'], WIRE_A, title='四部门发文', tier=2,
                       content=REPRINT_A)
    assert e['publisher_id'] == 'example.com'
    assert e['source_role'] == 'unknown'
    assert e['independence_status'] == 'unknown'
    assert e['evidence_root_id']
    assert e['effective_status'] == 'unknown'          # 总是有值，不留空
    assert len(e['content_head']) <= 400
    assert e['content_sha256']


def test_add_source_computes_effective_status(led):
    c = led.add_claim('原办法已废止', topic='补贴')
    e = led.add_source(c['id'], GOV, title='关于印发《办法》的通知', tier=1,
                       content='（已废止）《新能源汽车补贴管理办法》')
    assert e['effective_status'] == 'repealed'
    assert e['source_role'] == 'origin'


def test_old_style_add_source_still_works(led):
    c = led.add_claim('老账本写法', topic='t')
    e = led.add_source(c['id'], WIRE_A, title='t', tier=3)
    assert e['url'] == WIRE_A


# ---------------------------------------------------------------- 校验 2d
REPORT = """# 补贴政策变化

## 执行摘要
{summary}

## 方法
检索政策库与主流媒体，逐条对账账本。

## 结论
{conclusion}

## 来源
[1] 政策原文
"""


def _issues(led, summary='一句话摘要。', conclusion='结论一句话。'):
    rep = REPORT.format(summary=summary, conclusion=conclusion)
    return validate_report(rep, ledger=led), rep


def test_stale_source_blocks_current_claim(led):
    """A2：引用已废止的来源却断言"现行有效"，必须拦。"""
    c = led.add_claim('补贴标准下调为 1.2 万元', topic='补贴')
    led.add_source(c['id'], GOV, title='关于印发《补贴办法》的通知', tier=1,
                   content='（已废止）原《补贴办法》同时废止。')
    r, _ = _issues(led, conclusion='上述补贴标准现行有效，适用于 2026 年 [1]。')
    assert any('时效' in i for i in r.issues), r.issues
    assert r.stats['stale_sources'] >= 1


def test_policy_claim_without_dates_is_flagged(led):
    """政策类断言"现行有效"但来源没有任何日期/效力标注 → 时效未核。"""
    c = led.add_claim('本办法适用于补贴管理', topic='补贴')
    led.add_source(c['id'], GOV, title='关于印发《补贴管理办法》的通知', tier=1,
                   content='本办法适用于本市新能源汽车补贴的管理。')
    r, _ = _issues(led, conclusion='该管理办法现行有效 [1]。')
    assert any('时效' in i for i in r.issues), r.issues
    assert r.stats['effectiveness_unknown'] >= 1


def test_no_current_assertion_is_not_flagged(led):
    """没断言"现行有效"就不该管时效——讲历史沿革是合法写法。"""
    c = led.add_claim('本办法适用于补贴管理', topic='补贴')
    led.add_source(c['id'], GOV, title='关于印发《补贴管理办法》的通知', tier=1,
                   content='本办法适用于本市新能源汽车补贴的管理。')
    r, _ = _issues(led, conclusion='该管理办法规定了补贴申请流程 [1]。')
    assert not any('时效' in i for i in r.issues), r.issues


# ---------------------------------------------------------------- 校验 2e
def test_wrong_number_is_blocked(led):
    """A3：账本 100 亿、正文 150 亿。"""
    c = led.add_claim('全年补贴总额 100 亿元', topic='补贴')
    led.add_source(c['id'], GOV, title='关于补贴的通知', tier=1)
    r, _ = _issues(led, conclusion='全年补贴总额 150 亿元 [1]。')
    assert any('150' in i for i in r.issues), r.issues
    assert r.stats['numbers_unmatched'] == 1


def test_unit_conversion_is_not_a_mismatch(led):
    """账本"0.15 万亿元"、正文"1500 亿元"是同一件事，换算不能判成错。"""
    c = led.add_claim('全年补贴总额 0.15 万亿元', topic='补贴')
    led.add_source(c['id'], GOV, title='关于补贴的通知', tier=1)
    r, _ = _issues(led, conclusion='全年补贴总额 1500 亿元 [1]。')
    assert r.stats['numbers_unmatched'] == 0


def test_number_offscope_is_warning(led):
    """数字在账本别处、但不在这一行所引的 claim 里 = 引用错位，不是造假。

    这条来自真实报告实测：`benchmarks/linux-ops/run-*` 的账本目录含事后追加的
    分片，来源顺序与报告写作时的编号表不再对应，[29] 会指到另一条 claim 上。
    只按"被引 claim"判，同一批报告会报出 59/112、115/154 处"无源数字"——
    门这样叫，人第一件事就是把它关掉。
    """
    c1 = led.add_claim('落地失败率 70% 来自从业者统计', topic='落地')
    c2 = led.add_claim('厂商在 2026 年集中出货', topic='落地')
    led.add_source(c1['id'], GOV, title='统计数据', tier=2)
    led.add_source(c2['id'], WIRE_A, title='厂商动向', tier=2)
    r, _ = _issues(led, conclusion='落地失败率约 70% [2]。')
    assert r.stats['numbers_unmatched'] == 0
    assert r.stats['numbers_offscope'] == 1
    assert any('引用错位' in w for w in r.warnings), r.warnings
    assert not any('无源数字' in i for i in r.issues), r.issues


def test_table_rows_are_exempt(led):
    """表格是结构化摘录，逐格核对是另一件事（六维门已管）。"""
    c = led.add_claim('全年补贴总额 100 亿元', topic='补贴')
    led.add_source(c['id'], GOV, title='关于补贴的通知', tier=1)
    rep = REPORT.format(summary='| 指标 | 数 |\n|---|---|\n| 补贴 | 150 亿元 [1] |',
                        conclusion='结论一句话。')
    r = validate_report(rep, ledger=led)
    assert r.stats['numbers_unmatched'] == 0


def test_derived_numbers_are_exempt_but_must_be_marked(led):
    """作者自己算的派生值本来不在 claim 里，但必须标〔推算〕。"""
    c = led.add_claim('全年补贴总额 100 亿元', topic='补贴')
    led.add_source(c['id'], GOV, title='关于补贴的通知', tier=1)
    r, _ = _issues(led, conclusion='单位补贴下降 25%（推算：1.8→1.35 万元）[1]。')
    assert r.stats['numbers_unmatched'] == 0


def test_allow_unmatched_numbers_downgrades_to_warning(led):
    c = led.add_claim('全年补贴总额 100 亿元', topic='补贴')
    led.add_source(c['id'], GOV, title='关于补贴的通知', tier=1)
    rep = REPORT.format(summary='一句话摘要。', conclusion='全年补贴总额 150 亿元 [1]。')
    r = validate_report(rep, ledger=led, allow_unmatched_numbers=True)
    assert not any('无源数字' in i for i in r.issues)
    assert r.stats['numbers_allowed'] == 1


def test_year_from_source_title_is_exempt(led):
    """《办法》（2022 年修订）里的 2022 只体现在来源标题上，要求它进 claim 是判据错配。"""
    c = led.add_claim('修订后补贴标准下调', topic='补贴')
    led.add_source(c['id'], GOV, title='《补贴办法》（2022 年修订）', tier=1)
    r, _ = _issues(led, conclusion='《补贴办法》（2022 年修订）下调了标准 [1]。')
    assert r.stats['numbers_unmatched'] == 0
