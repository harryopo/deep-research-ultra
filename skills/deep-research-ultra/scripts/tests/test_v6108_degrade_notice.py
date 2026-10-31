# -*- coding: utf-8 -*-
"""v6.108：跑在降级链上时**明说**（dr-016 的「明确告知用户当前使用降级模式」）。

## 为什么这是个缺陷而不是「再加一行日志」

`--list` 里有一行「降级链（按优先级）」，那只是**清单**。真正跑起来用的是
哪一层，用户看不见：MCP / 学术直连层没就绪时，Layer 3/4 的结果会把
「本来能拿到的资料」悄悄替代掉，而回执一个字都不提 —— 用户以为这就是全部。

工具不替人决定「要不要先配 MCP」，但**该说的得说**：这一轮是降级链、
覆盖面比配好时窄、要补就跑 setup-mcp.sh --core。

## 这份测试盯住什么

- 只有 Layer 3/4 → 出话，且话里点出**实际用了哪些引擎**与补救命令；
- 链里有任意 Layer 1/2 → 闭嘴（不然每次正常跑都嚎一句，提示就贬值了）；
- 空链 → 闭嘴（空链有别的报错路径，不该在这里重复）；
- **调用点真的接上了** —— 函数写得再好，没人调用等于没做。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

S = Path(__file__).resolve().parents[1]
if str(S) not in sys.path:
    sys.path.insert(0, str(S))

from research import _degrade_notice  # noqa: E402


class _Eng:
    """只需要 get_name / get_layer 两个方法（_degrade_notice 只碰这两个）。"""

    def __init__(self, name, layer):
        self._name = name
        self._layer = layer

    def get_name(self):
        return self._name

    def get_layer(self):
        return self._layer


def test_fallback_only_chain_warns():
    msg = _degrade_notice([_Eng('websearch', 3), _Eng('duckduckgo', 4)])
    assert '降级链' in msg
    # 说清楚是第几层起：用户才能判断「缺的是 MCP 还是学术直连」
    assert 'Layer 3' in msg
    # 点了名才知道这一轮到底用了什么
    assert 'websearch' in msg and 'duckduckgo' in msg
    # 给出可执行的补救
    assert 'setup-mcp.sh --core' in msg


def test_any_high_layer_keeps_quiet():
    assert _degrade_notice([_Eng('arxiv', 1), _Eng('duckduckgo', 4)]) == ''
    assert _degrade_notice([_Eng('websearch', 3), _Eng('semantic-scholar', 2)]) == ''


def test_empty_chain_keeps_quiet():
    assert _degrade_notice([]) == ''
    assert _degrade_notice(None) == ''


class _Legacy:
    """只会报名字的老引擎：没有 get_layer。"""

    def get_name(self):
        return 'legacy'


def test_engine_without_layer_does_not_crash():
    """「不报层」不能把整轮搜索打挂，也不能被说成「你在降级链上」。

    这是 v6.108 实装时撞出来的：第一版直接调 e.get_layer()，
    一个有 get_name 没 get_layer 的引擎让 cmd_search 整条抛 AttributeError。
    """
    assert _degrade_notice([_Eng('duckduckgo', 4), _Legacy()]) == ''
    assert _degrade_notice([_Legacy()]) == ''
    # 混着来时也闭嘴：不知道的不当成「高层」也不当成「降级」
    assert _degrade_notice([_Eng('websearch', 3), _Legacy()]) == ''


def test_notice_is_wired_into_search_path():
    """调用点必须真的在：函数对了但没接上，用户照样看不见。"""
    src = (S / 'research.py').read_text(encoding='utf-8')
    # 在取到配置链之后、开跑之前调用
    assert re.search(r'_notice\s*=\s*_degrade_notice\(chain\)', src), \
        'search 路径里没有调用 _degrade_notice(chain)'
    assert re.search(r'if\s+_notice:\s*\n\s*print\(_notice', src), \
        '拿到了提示却没有打印'
