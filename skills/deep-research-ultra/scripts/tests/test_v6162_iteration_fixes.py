"""v6.162.0 回归：真实 e2e 演练发现的三处问题。

1. similarity.group_by_similarity 曾把仅同提 Anthropic 的不同标题合并成同一
   claim（日期 / 百度百科后缀 / 美国 等泛词贡献了两个 token），从而在交叉验证
   里虚报 verified；现在要求重叠 ≥2 且覆盖较短陈述的 30%，并先剥日期/站点后缀。
2. discovery.topic_of 的疑问词剥离只去掉"研究"没去掉"研究下"，留下"下Anthro"
   这种半截锚点；现在把"研究下/看一下"纳入剥离。
3. validate_report._section_missing 把表格行一律不算实质正文，导致来源章节只有
   合法编号+URL 登记表时被误报空壳（skeleton 删掉页脚即复现）；来源章节现在
   认带 URL/引用编号的表格行，空表仍拦。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from similarity import group_by_similarity  # noqa: E402
from discovery import topic_of  # noqa: E402
from validate_report import REQUIRED_SECTIONS, _section_missing  # noqa: E402


def test_similarity_does_not_merge_anthropic_boilerplate_titles():
    sents = [
        'Anthropic（美国人工智能股份有限公司）_百度百科',
        'Anthropic（法人主体Anthropic PBC，股票代码：ANT）成立于2021年，总部位于美国加利福尼亚州旧金山',
        '达里奥·阿莫迪_百度百科',
    ]
    groups = group_by_similarity(sents)
    assert all(len(g) == 1 for g in groups), groups


def test_similarity_still_merges_paraphrase_and_numeric_conflict():
    sents = [
        'Transformer 是主流 LLM 架构',
        'Transformer 是当下主流的大模型架构',
        '性能提升 10 倍',
        '性能提升 2 倍',
        'MoE 混合专家降低推理成本',
    ]
    flat = [sorted(g) for g in group_by_similarity(sents)]
    assert [0, 1] in flat
    assert [2, 3] in flat
    assert [4] in flat


def test_discovery_topic_strips_research_xia():
    nodes = [
        {'question': '研究下Anthropic最新发布的Streamable HTTP — 协议机制', 'dimensions': []},
        {'question': '研究下Anthropic最新发布的Streamable HTTP — 服务端实现', 'dimensions': []},
    ]
    topic = topic_of(nodes)
    assert not topic.startswith('下'), topic
    assert topic.startswith('Anthrop'), topic


def test_source_table_is_substantive_without_prose():
    table_only = (
        '## 来源\n\n| 编号 | 标题 | URL |\n|---|---|---|\n'
        '| [1] | P | https://arxiv.org/abs/1 |\n'
    )
    assert _section_missing(table_only, '来源', REQUIRED_SECTIONS['来源']) is False
    empty_table = '## 来源\n\n| 编号 | 标题 | URL |\n|---|---|---|\n'
    assert _section_missing(empty_table, '来源', REQUIRED_SECTIONS['来源']) is True
    empty_section = '## 来源\n\n'
    assert _section_missing(empty_section, '来源', REQUIRED_SECTIONS['来源']) is True


def test_ci_quick_manifest_and_ruff_pin_consistent():
    import re as _re
    repo = Path(__file__).resolve().parents[4]
    fast = (repo / 'ci' / 'fast_checks.py').read_text(encoding='utf-8')
    wf = (repo / '.github' / 'workflows' / 'ci-quick.yml').read_text(encoding='utf-8')
    names = _re.findall(r'"(test_[A-Za-z0-9_]+\.py)"', fast)
    assert 'test_v6162_iteration_fixes.py' in names
    for name in names:
        assert (repo / 'skills' / 'deep-research-ultra' / 'scripts' / 'tests' / name).exists(), name
    assert 'ruff==0.17.8' in fast and 'ruff==0.17.8' in wf
    ruff_cfg = (repo / 'ruff.toml').read_text(encoding='utf-8')
    for rule in ('F401', 'F541', 'F811', 'F841'):
        assert f'"{rule}"' in ruff_cfg
