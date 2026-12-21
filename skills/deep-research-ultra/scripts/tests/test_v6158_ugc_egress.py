"""v6.157.0 —— 放行 sohu/zhihu 出口，同时把它们降为派生型来源。

## 为什么这两件事必须成对改

出口白名单（`engines/fallback.py` 的 `_EGRESS_ALLOW`）决定**抓不抓得到**，
来源角色（`provenance.py` 的 `_AGGREGATOR_HOSTS`）决定**算不算独立证据**。

只改前者会造出一种很隐蔽的假绿：

    政策原文在 miit.gov.cn（origin，1 个根源）
    搜狐转载一份（若 role=unknown，会算成第 2 个根源）
    知乎转载一份（同上，第 3 个）
    → 报告写「3 个独立来源交叉印证」，其实只有 1 份原文

`DERIVATIVE_ROLES` 只含 `commentary` / `aggregator`，**`unknown` 不在其中**——
所以"没被判成派生"就等于"算独立证据"。这就是为什么放行必须配降级。

## 这几条各自守住什么

| 用例 | 如果它失效会怎样 |
|---|---|
| sohu/zhihu 放行 | 放行了但抓不到，等于白改 |
| toutiao 仍拒 | 2026-12-16 的评估结论被悄悄推翻 |
| 形似域名仍拒 | `sohu.com.evil.io` 借白名单混进来（出口侧是注入防线） |
| role 不是 origin | 转载页被当成一手发布，政策类结论假绿 |
| 两份转载不算两个根源 | 上面那个假绿场景 |
| 两个真实来源仍算两个 | 降级写过头，把真证据也一起废掉 |
| 两处名单同步 | 以后再加站点时只改了一边 |
"""
from __future__ import annotations

import sys
from pathlib import Path

S = Path(__file__).resolve().parents[1]
if str(S) not in sys.path:
    sys.path.insert(0, str(S))

from engines import fallback as FB          # noqa: E402
import provenance as PV                     # noqa: E402

# v6.157 放行的 UGC/转载平台。以后再加一家，**只要加进这个元组**，
# 下面「两处名单同步」那条门就会自动要求出口与证据两侧同时到位。
UGC_HOSTS = ('sohu.com', 'zhihu.com')

SOHU_URL = 'https://www.sohu.com/a/123456_789'
ZHIHU_URL = 'https://zhuanlan.zhihu.com/p/999'
TOUTIAO_URL = 'https://www.toutiao.com/article/777/'

POLICY = '各市科技局：为加快中试平台建设，现就申报工作有关事项通知如下。' * 40


def _src(url: str, title: str, content: str) -> dict:
    return {'url': url, 'title': title, 'content': content}


# ---------------------------------------------------------------------------
# A. 出口：放行的真放行，拒的真拒
# ---------------------------------------------------------------------------

def test_ugc_hosts_are_allowed_by_default():
    for url in (SOHU_URL, ZHIHU_URL):
        assert FB.egress_denied_reason(url) == '', \
            f'{url} 应已默认放行（v6.157），实得 {FB.egress_denied_reason(url)!r}'


def test_toutiao_is_still_denied():
    """2026-12-16 的评估结论：toutiao 转载质量最差、站内重复率最高，净增噪音。"""
    reason = FB.egress_denied_reason(TOUTIAO_URL)
    assert reason, 'toutiao 应仍然被拒——要临时放行请用 --allow-host，不要改代码'
    assert '白名单' in reason


def test_lookalike_hosts_do_not_ride_in_on_the_new_whitelist():
    """出口白名单是注入防线（L1/I2），形似域名必须仍然拒。

    后缀匹配要求 `host == d or host.endswith('.' + d)`：
    `sohu.com.evil.io` 的点前缀不是 `sohu.com`，`fakesohu.com` 也不以 `.sohu.com` 结尾。
    """
    for bad in ('https://www.sohu.com.evil.io/a',
                'https://fakesohu.com/a',
                'https://zhihu.com.attacker.net/q',
                'https://notzhihu.com/q'):
        assert FB.egress_denied_reason(bad), f'{bad} 不该被放行'


# ---------------------------------------------------------------------------
# B. 证据侧：放行的站点不得冒充一手，也不得冒充独立根源
# ---------------------------------------------------------------------------

def test_ugc_hosts_are_never_classified_as_origin():
    """转载平台不是一手发布者。判成 origin 会让政策类结论直接进绿档。"""
    for url in (SOHU_URL, ZHIHU_URL):
        role = PV.classify_role(url)
        assert role == 'aggregator', f'{url} 的 role 应为 aggregator，实得 {role!r}'
        assert role not in PV.PRIMARY_ROLES if hasattr(PV, 'PRIMARY_ROLES') else True


def test_two_reposts_of_one_policy_do_not_become_two_roots():
    """核心用例：同一份政策被两家转载，独立根源数必须是 0，不是 2。

    这是"放行"最危险的副作用：正文抓回来了、覆盖率好看了，
    但若这两条被算成两个独立来源，报告会写出"交叉印证"——那是凭空的确定性。
    """
    stats = PV.independent_roots([
        _src('https://www.sohu.com/a/1', '中试平台申报通知', POLICY),
        _src('https://zhuanlan.zhihu.com/p/2', '中试平台申报通知', POLICY),
    ])
    assert stats['roots'] == 0, f'两份转载不该算独立根源，实得 {stats["roots"]}'
    assert stats['derivative_roots'] >= 1, '应记进 derivative_roots 供报告披露'
    assert set(stats['role_counts']) == {'aggregator'}, stats['role_counts']


def test_real_independent_sources_still_count():
    """反向对照：降级不能写过头，把真实的两份独立观察也一起废掉。"""
    stats = PV.independent_roots([
        _src('https://a1.example.com/x', '甲研究组实测报告',
             '实验条件为恒温二十五度，样本量三百例，重复三次取均值。' * 20),
        _src('https://b2.example.org/y', '乙机构独立复核',
             '复核采用双盲设计，样本独立采集，结论方向一致。' * 20),
    ])
    assert stats['roots'] == 2, f'两个不同域的真实来源应算 2 个根源，实得 {stats["roots"]}'


# ---------------------------------------------------------------------------
# C. 成对同步：以后加站点时不许只改一边
# ---------------------------------------------------------------------------

def test_egress_and_provenance_lists_stay_in_pairs():
    """出口放行了、证据侧没降级 = 假绿；证据侧降级了、出口没放行 = 白降。

    这条不读源码字符串，而是按 `UGC_HOSTS` 逐家跑两个真实函数：
    出口必须允许，角色必须是派生。
    """
    for host in UGC_HOSTS:
        url = f'https://www.{host}/some/article'
        assert FB.egress_denied_reason(url) == '', \
            f'{host} 在 UGC_HOSTS 里，但出口仍然拒绝——两处名单不同步'
        assert PV.classify_role(url) == 'aggregator', \
            f'{host} 在 UGC_HOSTS 里，但角色是 {PV.classify_role(url)!r} 而不是派生——' \
            f'它的正文会被算成独立证据（假绿）'
