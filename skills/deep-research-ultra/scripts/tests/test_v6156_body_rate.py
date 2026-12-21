# -*- coding: utf-8 -*-
"""v6.156.0：正文到手率——已知会拒的站不再占抓取名额，额度按档位给。

## 诊断（v6.155 真跑 61 条）

    抓取目标 61 条，DEFAULT_LIMIT=24 → 37 条从没被尝试
    实际尝试 21 条：抓成 5 / 部分 3 / 失败 13
    13 条失败里 12 条是出口白名单拒（sohu 5、zhihu 3、toutiao 等）

于是 24 个抓取名额里有一半花在**必然失败**的请求上。而白名单是启动时固定的
（L1/I2），`egress_denied_reason()` 是纯函数——"会被拒"在发请求之前就已知。

## 三件事

1. **预判**：抓之前先问白名单。会被拒的不占名额、不花预算、不计熔断，
   但写 `raw['egress_denied']` 留痕（这条为什么只有摘要，事后要能查）。
2. **额度按档位**：写死的 24 与结果条数、档位都无关。改成
   quick 12 / standard 40 / deep 60 / extreme 80（`--fetch-limit 0` = 按档位）。
3. **两种"没抓"必须分开说**：`egress_predicted`（要 --allow-host）
   与 `unattempted_limit`（要提 --fetch-limit）上游后果一样、下一步动作完全不同。
   混成"只有摘要"就等于都没说。

## 自测抓到的一个真错

第一版在 `limit` 处直接 `break`，`candidates` 只数到 break 点：
`limit=12` 时报"候选 27、没尝试 0 条"，而真实合格候选 61-15=46、没尝试 34 条。
**"没尝试 0 条"看着完美，实际有 34 条从未被考虑**——正是这一版要修的那类假数。
现在先完整扫描再截断。
"""

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import body_fetch as BF                                  # noqa: E402


def _r(url: str, content: str = '摘要' * 60) -> dict:
    return {'url': url, 'title': '标题', 'content': content, 'query': 'q'}


ALLOWED = 'https://www.miit.gov.cn/zwgk/zcwj/art_1.html'          # 政策站，在白名单内
# v6.157：sohu / zhihu 已默认放行（并在 provenance 里降为派生型来源，
# 见 test_v6158_ugc_egress.py）。这里三个「必拒」样本换成仍然被拒的三家，
# 主题不变——都是「有正文、但出口不认」的站。
DENIED_1 = 'https://www.toutiao.com/article/777/'                 # 仍拒：转载质量最差
DENIED_2 = 'https://www.daifucaigu.com/a/1.html'
DENIED_3 = 'https://www.book118.com/doc/2.html'
UGC_OK_1 = 'https://www.sohu.com/a/123456_789'                    # v6.157 起放行
UGC_OK_2 = 'https://zhuanlan.zhihu.com/p/999'                     # v6.157 起放行


def _fake(u: str):
    """替身抓取器：不发任何请求。"""
    return '', 'stub'


# ---------------------------------------------------------------------------
# A. 预判本身
# ---------------------------------------------------------------------------

def test_precheck_returns_reason_for_blocked_host():
    reason = BF.egress_precheck(DENIED_1)
    assert reason, f'{DENIED_1} 应被判为白名单外，实得 {reason!r}'
    assert '白名单' in reason


def test_precheck_allows_ugc_hosts_since_v6157():
    """v6.157 起 sohu / zhihu 默认放行——预判不该再把它们挡在额度之外。"""
    assert BF.egress_precheck(UGC_OK_1) == '', 'sohu 已放行，预判应返回空串'
    assert BF.egress_precheck(UGC_OK_2) == '', 'zhihu 已放行，预判应返回空串'


def test_precheck_returns_empty_for_allowed_host():
    assert BF.egress_precheck(ALLOWED) == '', '政策站在白名单内，预判必须放行'


def test_precheck_never_raises_on_garbage():
    """预判只负责"说人话地拒"，绝不抛异常。

    注意 'not a url' 会被判"URL 无主机"并拒——这是**正确**的，
    它本来就抓不了；`is_web_url` 在选候选时已经把这类滤掉了，预判见不到它们。
    """
    for junk in ('not a url', '', 'http://', '???', 'ftp://x/y'):
        BF.egress_precheck(junk)          # 只要不抛异常
    assert BF.egress_precheck('https://www.miit.gov.cn/a.html') == ''


# ---------------------------------------------------------------------------
# B. 预判跳过：不占名额、不花预算、仍留痕
# ---------------------------------------------------------------------------

def test_predicted_denials_do_not_consume_the_quota():
    """核心用例：3 条必拒 + 2 条可抓、limit=2 → 两条可抓的都该被抓。

    改之前：3 条必拒先吃掉名额，limit=2 时一条可抓的都进不去。
    """
    results = [_r(DENIED_1), _r(DENIED_2), _r(DENIED_3),
               _r(ALLOWED), _r('https://gxt.shandong.gov.cn/x.html')]
    stats = BF.enrich(results, fetcher=_fake, limit=2, budget_sec=999)
    assert stats['egress_predicted'] == 3
    assert stats['targets'] == 2, f'两条可抓的都应进入抓取，实得 {stats["targets"]}'
    assert stats['attempted'] >= 1


def test_predicted_denial_leaves_a_trace_on_the_result():
    """这条为什么只有摘要，事后要能查——不许静默。"""
    r = _r(DENIED_1)
    BF.enrich([r], fetcher=_fake, limit=10, budget_sec=999)
    box = r.get('raw') or {}
    assert box.get('egress_denied'), f'应写 raw.egress_denied，实得 {box}'


# ---------------------------------------------------------------------------
# C. 统计必须扫完再截断（自测抓到的那个假数）
# ---------------------------------------------------------------------------

def test_candidates_are_counted_fully_even_when_limit_is_small():
    """limit=1 时 candidates 仍要数到全部——否则"没尝试 N 条"是假数。

    改之前：limit 处 break，candidates 只数到 break 点，
    `unattempted_limit` 恒 0，看起来"全部都在抓、没有漏"。
    """
    results = [_r(ALLOWED + f'?i={i}') for i in range(10)]
    stats = BF.enrich(results, fetcher=_fake, limit=1, budget_sec=999)
    assert stats['candidates'] == 10, f'候选应完整数到 10，实得 {stats["candidates"]}'
    assert stats['targets'] == 1
    assert stats['unattempted_limit'] == 9, \
        f'应报 9 条没排进额度，实得 {stats["unattempted_limit"]}'


def test_candidates_include_predicted_denials():
    results = [_r(ALLOWED), _r(DENIED_1), _r(DENIED_2)]
    stats = BF.enrich(results, fetcher=_fake, limit=10, budget_sec=999)
    assert stats['candidates'] == 3
    assert stats['egress_predicted'] == 2
    assert stats['targets'] == 1


# ---------------------------------------------------------------------------
# D. 两种"没抓"要分开说，并给出可复制的域名
# ---------------------------------------------------------------------------

def test_summary_separates_the_two_kinds_of_not_fetching():
    results = [_r(ALLOWED + f'?i={i}') for i in range(5)] + [_r(DENIED_1)]
    stats = BF.enrich(results, fetcher=_fake, limit=2, budget_sec=999)
    line = BF.summary_line(stats)
    assert '白名单外' in line, line
    assert '--allow-host' in line, f'要告诉用户怎么办：{line}'
    assert '--fetch-limit' in line, f'额度不足与白名单是两件事：{line}'


def test_summary_names_the_hosts_to_allow():
    """只说"要 --allow-host"不够，用户要知道填什么。"""
    results = [_r(DENIED_1) for _ in range(1)] + [_r(DENIED_2)]
    stats = BF.enrich(results, fetcher=_fake, limit=10, budget_sec=999)
    line = BF.summary_line(stats)
    assert 'toutiao.com' in line or 'daifucaigu.com' in line, f'应点名具体域名：{line}'


def test_summary_says_nothing_extra_when_all_is_clean():
    """全都抓成时不许加噪音。"""
    results = [_r(ALLOWED)]
    stats = BF.enrich(results, fetcher=lambda u: ('正' * 600, ''), limit=10,
                      budget_sec=999)
    assert stats['egress_predicted'] == 0
    line = BF.summary_line(stats)
    assert '白名单外' not in line
    assert '--fetch-limit' not in line
