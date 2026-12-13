#!/usr/bin/env python3
"""
Deep Research Ultra v5.1 — 主入口（v5 CLI）

四阶段工作流：Plan → Execute → Synthesize → Reflect
四层数据源：MCP + 学术直连/全文/引用图谱 → Skill → 内置/浏览器自动化 → 降级（含 curl_cffi TLS 伪装）
v5.0 新增：智能路由（--auto-route）+ 学术直连引擎 + 反爬虫升级
v5.1 新增：论文全文下载(arXiv/Unpaywall) + 引用图谱(S2) + Crawl4AI浏览器自动化 + 方法论落地(秘塔问题链/Kimi多信号停止)

与 v3 search.py 的关系：
- search.py 保留为 v3 兼容入口（--sources baidu,bing 等）
- research.py 是 v5 推荐入口（--depth standard --format html --auto-route 等）

用法示例：
  # 标准深度调研（HTML 报告，默认）
  python research.py "深度调研 2025 年 AI Agent 框架"

  # v5.0 智能路由（自动选择数据源）
  python research.py "最新 LLM 论文" --auto-route

  # 深度模式（多轮反思）
  python research.py "深度调研大语言模型微调" --depth deep --reflect-rounds 3

  # 查看路由分析（不执行搜索）
  python research.py "RAG 开源实现" --route

  # 仅生成 MECE 计划
  python research.py "深度调研 RAG 最佳实践" --plan-only

  # MCP 健康检查
  python research.py --mcp-check

  # 列出所有可用引擎
  python research.py --list
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Optional

# 添加 scripts 目录到路径
SCRIPT_DIR = Path(__file__).parent.resolve()
sys.path.insert(0, str(SCRIPT_DIR))

SKILL_MD = SCRIPT_DIR.parent / 'SKILL.md'

# effort → 建议 breadth（并行子主题数）。SKILL.md 的 effort 表抄的就是这张表，
# 由 test_v6330_signature_table 对撞，改这里不同步改表就会红。
EFFORT_BREADTH = {'quick': 2, 'standard': 4, 'deep': 8, 'exhaustive': 12}

# 一波能同时发出去的几个子 Agent。上限不是调参：实测有账号在 breadth=8 一波全发时被
# 宿主直接打回 user concurrency limit exceeded，整轮停在那里。4 是保守起点，
# 撞上还要再折半（见 --plan-only 回执里的降级动作）。
WAVE_MAX = 4


def skill_version() -> str:
    """版本号单一来源：SKILL.md frontmatter（此前 banner 硬编码 v4.0，与实际版本漂移）。"""
    import re
    try:
        for line in SKILL_MD.read_text(encoding='utf-8').splitlines()[:15]:
            m = re.match(r'\s*version:\s*(\S+)', line)
            if m:
                return m.group(1)
    except OSError:
        pass
    return '0.0.0'


# ============================================================
# 引擎注册（导入所有引擎并注册到 Registry）
# ============================================================

def build_registry():
    """构建引擎注册表，注册所有可用引擎（v5.2 含 GitHub 深度搜索 + 国内内容源）"""
    from engines.base import EngineRegistry
    from engines import (
        TavilyMcpEngine, FirecrawlMcpEngine, OpenWebsearchMcpEngine,
        ArxivMcpEngine, PaperSearchMcpEngine,
        OpenAlexEngine, SemanticScholarEngine, PubmedEngine, EuropePmcEngine,
        CrossrefEngine,
        ArxivFulltextEngine, UnpaywallEngine, CitationGraphEngine,
        AgentReachEngine, OssFinderEngine, Last30DaysEngine,
        SciverseEngine, DefuddleEngine, Context7Engine,
        GitHubDeepSearchEngine, GitHubCodeSearchEngine,
        SkillMarketEngine, OssRegistryEngine,   # v6.101：市场与注册表
        BaiduSerpEngine, SogouWeixinEngine, SogouZhihuEngine, BaiduXueshuEngine,
        WebSearchEngine, WebFetchEngine,
        Crawl4aiEngine, LayeredCrawler,
        GiteeEngine, ModelScopeEngine,  # v6.1：国内开源平台
        DuckDuckGoEngine, BaiduHtmlEngine, BingHtmlEngine, SearXNGEngine,
    )

    registry = EngineRegistry()
    engine_classes = [
        # Layer 1: MCP 服务器
        TavilyMcpEngine, FirecrawlMcpEngine, OpenWebsearchMcpEngine,
        ArxivMcpEngine, PaperSearchMcpEngine,
        # Layer 1: 学术直连引擎（v5.0 新增，无需 MCP，直连免费 API）
        OpenAlexEngine, SemanticScholarEngine, PubmedEngine,
        # Layer 1: Europe PMC（v6.41 新增：唯一能给开放获取全文直链的学术源）
        EuropePmcEngine,
        # Layer 1: Crossref（v6.42 新增：DOI 注册方，带出版方落地页与引用数）
        CrossrefEngine,
        # Layer 1: 学术全文+引用图谱（v5.1 新增）
        ArxivFulltextEngine, UnpaywallEngine, CitationGraphEngine,
        # Layer 2: Skill
        AgentReachEngine, OssFinderEngine, Last30DaysEngine,
        SciverseEngine, DefuddleEngine, Context7Engine,
        # Layer 2: GitHub 深度搜索（v5.2 新增：分桶+低星+依赖图+awesome，不漏项目）
        GitHubDeepSearchEngine, GitHubCodeSearchEngine,
        # Layer 2: 市场与注册表（v6.101 新增：skills.sh/smithery 市场 + npm/crates/GitLab）
        SkillMarketEngine, OssRegistryEngine,
        # Layer 2: 国内内容源（v5.2 新增：百度/搜狗微信/搜狗知乎/百度学术）
        BaiduSerpEngine, SogouWeixinEngine, SogouZhihuEngine, BaiduXueshuEngine,
        # Layer 3: 内置
        WebSearchEngine, WebFetchEngine,
        # Layer 3: 浏览器自动化（v5.1 新增）
        Crawl4aiEngine,
        # Layer 2: 国内开源平台（v6.1 新增：Gitee/ModelScope 免费 API 直连）
        GiteeEngine, ModelScopeEngine,
        # Layer 4: 降级（含 curl_cffi TLS 指纹伪装）
        DuckDuckGoEngine, BaiduHtmlEngine, BingHtmlEngine, SearXNGEngine,
    ]
    for cls in engine_classes:
        try:
            registry.register(cls())
        except Exception as e:
            print(f"⚠️ 引擎 {cls.__name__} 注册失败: {e}", file=sys.stderr)
    return registry


# ============================================================
# 命令：--mcp-check
# ============================================================

def cmd_mcp_check(registry):
    """MCP 健康检查：静态配置之外，真起进程握一次手，数得出工具才算连上。"""
    from probe import MCP_PROBE_BUDGET, engine_kind

    print("=" * 60)
    print(f"Deep Research Ultra v{skill_version()} — MCP 健康检查")
    print("=" * 60)
    print()

    mcp_engines = [e for e in registry.get_by_layer(1, only_available=False)
                   if engine_kind(e) == 'mcp']
    if not mcp_engines:
        print("⚠️ 未注册任何 MCP 引擎")
        return

    available_count = 0
    for engine in mcp_engines:
        m = engine.metadata
        if not engine.is_available():
            missing = [k for k in m.config_keys if not os.environ.get(k)]
            reason = f"缺少环境变量: {', '.join(missing)}" if missing \
                else "配置文件里没有这个 server，或 command 不可执行"
            print(f"  ❌ 未配置    {m.name:<20} {reason}")
            continue
        client = getattr(engine, '_client', None)
        tools = client.list_tools(timeout=MCP_PROBE_BUDGET) if client else []
        if tools:
            available_count += 1
            print(f"  ✅ 已连接    {m.name:<20} {len(tools)} 个工具")
        else:
            reason = str(getattr(client, 'last_error', '') or '握手无响应')
            print(f"  ❌ 连不上    {m.name:<20} {reason}")

    print()
    print(f"总计: {available_count}/{len(mcp_engines)} 个 MCP 真连得通")

    if available_count == 0:
        print()
        print("💡 建议运行一键配置脚本（免费 MCP）：")
        print("   bash scripts/setup-mcp.sh --core")
        print("   无 bash/Windows：python scripts/mcp_config_writer.py --out ./.mcp.json 逐条注册（§13.1）")
        print("   首次跑要下载包，配好后先 --mcp-check 预热再 --probe")
    elif available_count < len(mcp_engines):
        print()
        print("💡 如需解锁全部 MCP，运行：")
        print("   bash scripts/setup-mcp.sh --all")
        print("   无 bash/Windows：python scripts/mcp_config_writer.py --out ./.mcp.json 逐条注册（§13.1）")


# ============================================================
# 命令：--env-check（v6.1 环境分级门控）
# ============================================================

def cmd_env_check(args):
    """环境分级验证：按调研场景（profile）声明所需环境并逐项验证"""
    from env_check import run_env_check, format_report, PROFILES

    profile = getattr(args, 'env_profile', 'full')
    if profile not in PROFILES:
        print(f"❌ 未知 profile: {profile}（可选: {', '.join(PROFILES)}）", file=sys.stderr)
        sys.exit(2)

    include_net = not getattr(args, 'no_net', False)
    print("=" * 60)
    print(f"Deep Research Ultra — 环境验证（profile: {profile}）")
    print("=" * 60)
    report = run_env_check(profile, include_net=include_net)
    print(format_report(report, verbose=False))

    if not report.ready:
        print()
        print("💡 尚未就绪：请先完成上述缺失项配置，再重跑 --env-check 验证通过后开始调研。")
        sys.exit(1)
    sys.exit(0)


# ============================================================
# 命令：--route（v5.0 智能路由）
# ============================================================

def cmd_route(args, registry):
    """智能路由分析 — 展示查询分类和推荐引擎链"""
    from router import QueryRouter

    print("=" * 70)
    print(f"Deep Research Ultra v{skill_version()} — 智能路由分析")
    print("=" * 70)
    print()

    router = QueryRouter()
    decision = router.route(args.query, {})

    # 查询类型
    type_labels = {
        'academic': '学术论文', 'opensource': '开源项目', 'community': '社区口碑',
        'docs': '技术文档', 'news': '时效新闻', 'general': '通用搜索',
        'definition': '定义解释', 'guide': '操作指南', 'comparison': '对比分析',
    }
    type_label = type_labels.get(decision.query_type, decision.query_type)
    print(f"📋 查询: {args.query}")
    print(f"🏷️  类型: {decision.query_type}（{type_label}）")
    if decision.secondary_types:
        secondary_labels = [type_labels.get(t, t) for t in decision.secondary_types]
        print(f"     次要类型: {', '.join(secondary_labels)}")
    print(f"📊 置信度: {decision.confidence:.0%}")
    print(f"⏰ 时间敏感度: {decision.time_sensitivity}")
    print(f"🏛️ 权威性需求: {decision.authority_need}")
    print()

    # 多语言变体
    if decision.query_variants:
        print("🌍 多语言查询变体:")
        for v in decision.query_variants:
            print(f"   [{v.get('lang', '?')}] {v.get('q', '')}")
        print()

    # 推荐引擎链
    print("🔗 推荐引擎链（按优先级）:")
    from probe import agent_invoked
    # ✅/❌ 只回答"要不要先配 key、配齐了没有"（只看 env，可复现）。
    # 判据与 --list 共用 v6.16.2 定下的那条：拿 is_available() 的实时探测打这个标记，
    # 会把"此刻探测超时"印成 ❌，Lead 读成"这源坏了"就从 --sources 里划掉
    configured_names = {e.get_name() for e in registry.get_configured()}
    # skill 封装与宿主内置的 is_available() 恒 True，但脚本层 search() 恒返 None：
    # 光看可用性会给它们打 ✅，照建议命令跑就是白跑一路（实测 oss-finder 排第一）。
    agent_only = {e.get_name() for e in registry.get_all() if agent_invoked(e)}
    for i, eng_name in enumerate(decision.engine_chain, 1):
        if eng_name in agent_only:
            status = "🤖"
        else:
            status = "✅" if eng_name in configured_names else "❌"
        engine = registry.get(eng_name)
        desc = engine.metadata.description[:50] if engine else "(未注册)"
        print(f"   {i}. {status} {eng_name:<20} {desc}")
    if agent_only & set(decision.engine_chain):
        print("   🤖 ＝数据只有 Agent 亲自调用对应工具才拿得到，"
              "research.py（脚本层）跑它必返 0 条")
    print("   ℹ️  ✅/❌ ＝配置就绪与否，不代表此刻出得出数据；后者用 --probe 实测")
    print()

    # 断路器过滤后的可用引擎链
    filtered = router.filter_engines_by_breaker(decision.engine_chain)
    removed = set(decision.engine_chain) - set(filtered)
    if removed:
        print(f"⚡ 断路器过滤: {', '.join(removed)}（暂时不可用，已跳过）")
        print()

    # 路由推理
    if decision.reasoning:
        print("📝 路由推理:")
        print(f"   {decision.reasoning}")
        print()

    runnable = [n for n in filtered if n not in agent_only and n in configured_names]
    print("💡 使用以下命令执行调研:")
    if runnable:
        print(f"   python research.py \"{args.query}\" --sources {','.join(runnable[:5])}")
    else:
        print("   （没有可写进 --sources 的引擎：先按上面的 ❌ 把配置补齐，再重跑 --route）")
    print(f"   或直接运行（自动路由）:")
    print(f"   python research.py \"{args.query}\" --auto-route")
    dropped = sorted(agent_only & set(filtered))
    if dropped:
        print(f"   🤖 {', '.join(dropped)} 不写进 --sources：脚本层取不到，"
              f"要由 Lead/子 Agent 直接调用对应 skill 或内置工具")
    # 同一条回执不能自相矛盾：上面刚给某个引擎打了 ❌（配置没就绪），
    # 下面就不能再把它写进建议命令——实测 --route "什么是 RAG" 就是这样把 tavily
    # 推荐给没配 TAVILY_API_KEY 的人，照抄的人第一步就打在一条死通道上。
    unconfigured = sorted(set(filtered) - configured_names - agent_only)
    if unconfigured:
        print(f"   ⛔ {', '.join(unconfigured)} 未写进 --sources：配置没就绪（见上面的 ❌），"
              f"缺的变量 --probe 会按引擎逐条打印去哪申请")


# ============================================================
# 命令：--list
# ============================================================

def cmd_list(registry):
    """列出所有引擎"""
    print("=" * 80)
    print(f"Deep Research Ultra v{skill_version()} — 引擎清单（四层架构）")
    print("=" * 80)
    print()

    layer_names = {
        1: "Layer 1: MCP 服务器层（首选）",
        2: "Layer 2: 全局 Skill 层（复用）",
        3: "Layer 3: Claude 内置工具层",
        4: "Layer 4: 降级引擎层（兜底）",
    }

    for layer in [1, 2, 3, 4]:
        engines = registry.get_by_layer(layer, only_available=False)
        if not engines:
            continue
        print(f"┌─ {layer_names[layer]}")
        for engine in engines:
            m = engine.metadata
            status = "✅" if engine.is_configured() else "❌"
            caps = ", ".join(m.capabilities) if m.capabilities else "-"
            config_hint = ""
            if m.requires_config:
                missing = [k for k in m.config_keys if not os.environ.get(k)]
                if missing:
                    config_hint = f" [需配置: {', '.join(missing)}]"
            print(f"│  {status} {m.name:<20} {m.description[:50]}{config_hint}")
            print(f"│     能力: {caps}  优先级: {m.priority}  国内可用: {'是' if m.is_china_friendly else '否'}")
        print("└─")
        print()

    # 降级链（配置就绪顺序；实时可达由 --probe 判）
    chain = registry.get_configured_chain()
    print("降级链（按优先级）：")
    print("  " + " → ".join(e.get_name() for e in chain))
    print()

    summary = registry.summary()
    print(f"总计: {summary['total']} 个引擎，配置就绪 {summary['configured']} 个"
          f"（{summary['needs_config']} 个需先配 key/服务）")
    # v6.66：分层同时给**注册表全量**与**配置就绪**两个口径。
    # 原先只打 configured_by_layer（11/14/2/3），而 SKILL.md §四 的结构图写的是
    # 全量（13/14/3/4）——两个数字都"对"，但没人标口径，读者一对就以为文档漂移了
    # （体检初稿就是这么误判的）。
    # 注意别用 summary['by_layer']：它是按 available 分的，而 available 走实时探测
    # （本机 MCP 未连 → L1 反而只剩 6，比"就绪"还少），拿来当"全量"是第三个口径。
    all_engines = registry.get_all()
    all_layers = {l: sum(1 for e in all_engines if e.get_layer() == l)
                  for l in (1, 2, 3, 4)}
    layers = summary['configured_by_layer']
    def _fmt(d):
        return '  '.join(f"L{l}: {d.get(l, 0)}" for l in (1, 2, 3, 4))
    print(f"  全量分层      {_fmt(all_layers)}")
    print(f"  配置就绪分层  {_fmt(layers)}")
    print()
    print("ℹ️  ✅ ＝配置就绪（免配置，或所需 key 已给），与本机能连上吗无关；"
          "某源此刻出不出数据请用 --probe 实测")
    print("ℹ️  两行分层口径不同：「全量」＝注册表里有的（与 SKILL.md §四 结构图同源），"
          "「配置就绪」＝此刻不需要额外配置就能调用的")


def filter_by_relevance(results, min_relevance: float, target_count: int,
                        strict_anchor: bool = False):
    """按 CRAAP 相关性维度过滤：返回 (保留, 实际丢弃数, 低相关条数)。

    只在高相关结果够数时才丢弃 —— 跨语言调研（中文主题命中英文源）相关性天然偏低，
    无脑过滤会把整份报告清空。低相关结果不会静默混过：够数就丢，不够数就保留并让
    调用方告警（结论不得只靠它们）。

    v6.83：`strict_anchor=True` 时再加一道**主题锚词**过滤（标题须命中锚词表）。
    默认关闭 —— 实测它在 211 条标注样本上 precision 84.2%→95.3%、recall 只掉 1.5，
    收益明确；但它有实测出来的天花板（**15 条**噪声命中锚词，含书评与
    `benchmark` 捞进来的 EEG/珊瑚礁/降水数据集；**4 条**切题未命中，如
    `alibaba/zvec`、`isrealei/eks-production-infra`），所以默认只报数、
    要它动行为得显式开。这与本项目「提示不是门」一致。

    **`strict_anchor` 显式开启时不受"够数才丢"门槛约束。** 第一版没写这一条，
    于是显式加了 `--strict-anchor` 也看不到任何效果：锚词过滤后剩 2 条，
    而 `needed = max(1, min(target_count, 5))` 在 target_count>=3 时是 5，
    2 < 5 → **全部放回**。那是给用户一个假装生效的开关，比没有更糟。
    那个门槛本身是对的（跨语言调研相关性天然偏低，无脑过滤会把报告清空），
    但它的存在理由与"显式要求过滤"是两回事。
    """
    if min_relevance <= 0:
        return list(results), 0, 0

    def _relevance(r) -> float:
        score = getattr(r, 'craap_score', None) or {}
        return float(score.get('relevance', 0) or 0)

    strong = [r for r in results if _relevance(r) >= min_relevance]
    weak = len(results) - len(strong)
    if strict_anchor:
        from score import CraapScorer
        strong = [r for r in strong
                  if CraapScorer.topic_anchor_hits(getattr(r, 'title', '') or '')]
        weak = len(results) - len(strong)
        # 显式要求过滤：用户已经表态了，不该被"数量不够"推翻。
        # 留一条兜底，避免全被滤空时把报告清空（那是门槛原本要防的事）。
        return (strong or list(results)[:1]), weak, weak
    needed = max(1, min(target_count, 5))
    if len(strong) >= needed:
        return strong, weak, weak
    return list(results), 0, weak


def _cmd_theme_preflight(registry, args):
    """主题级预演：拿 Lead 派给子 Agent 的实际查询词逐条打一次。

    --probe 用的是登记死的通用词，它 ✅ 只说明引擎今天活着。实测探针 ✅ 的
    arxiv-fulltext 对每一条真实查询都 HTTP 406 —— 于是"指定引擎没结果"被读成
    "这个主题没资料"。本命令在派单前先量一次到得到数据吗，并拒绝把 0 命中当结论。
    """
    from probe import THEME_USABLE, format_theme_rows, theme_probe

    if not args.sources:
        print("❌ 主题预演必须配 --sources：它按实际查询词逐条打真请求，"
              "不限引擎范围＝全部源×全部词，白烧额度", file=sys.stderr)
        print('   用法：research.py --probe --sources arxiv-fulltext,github-code-search '
              '--theme-query "本维度要用的查询词"（可重复给多条）', file=sys.stderr)
        sys.exit(2)

    queries = [q.strip() for q in args.theme_query if q and q.strip()]
    if not queries:
        print("❌ --theme-query 给了空值：要预演的是 Lead 真正要派出去的那句查询",
              file=sys.stderr)
        sys.exit(2)

    wanted = {s.strip() for s in args.sources.split(',') if s.strip()}
    engines = [e for e in registry.get_all() if e.get_name() in wanted]
    unknown = sorted(wanted - {e.get_name() for e in engines})
    if unknown:
        print(f"❌ --sources 里有引擎不存在：{', '.join(unknown)}"
              f"（--list 看可用引擎名；少跑一个源会被读成\"本主题到不了\"）", file=sys.stderr)
        sys.exit(2)

    print("=" * 72)
    print(f"主题级预演 — {len(engines)} 个引擎 × {len(queries)} 条实际查询词")
    print("=" * 72)
    rows = theme_probe(engines, queries, max_results=max(3, min(args.limit, 5)))
    for line in format_theme_rows(rows):
        print(line)

    usable = [r for r in rows if r['verdict'] == THEME_USABLE]
    print("-" * 72)
    if usable:
        print(f"✅ 可派单：{len(usable)}/{len(rows)} 个引擎对本主题到得了数据"
              f"（{'、'.join(r['engine'] for r in usable)}）")
        return
    print("⛔ 没有任何引擎对本主题到得了数据 —— 这不等于主题没资料：")
    print("   · 先换查询词形态（整句长查询拆成 2-3 个短词组／分类式查询）重跑预演")
    print("   · 或补同层替代源（--list --caps academic,fulltext 看候选）")
    print("   · 仍要开跑时：报告里写明本主题仅由哪几个源支撑，0 命中不得写成\"无相关文献\"")
    sys.exit(4)


def cmd_probe(registry, args):
    """引擎功能自检 + 环境充分性硬门（Phase 0）。

    --list 的 ✅ 只代表配置就绪；本命令才代表"这个引擎今天真的能用"。
    环境不足时退出码非 0（3）——Lead 看到 0 就会直接进 Phase 1 开跑。
    """
    import time
    from probe import (STATUS_AGENT_ONLY, STATUS_EMPTY, STATUS_FAILED, STATUS_OK,
                       STATUS_SKIPPED, ENGINE_FAMILY, FAMILY_GAP_SECONDS,
                       engine_kind, probe_engine, probeable_engines,
                       source_gate, summarize)

    if getattr(args, 'theme_query', None):
        _cmd_theme_preflight(registry, args)
        return

    scoped = bool(args.sources)
    if scoped:
        wanted = {s.strip() for s in args.sources.split(',') if s.strip()}
        engines = [e for e in registry.get_all() if e.get_name() in wanted]
    else:
        engines = probeable_engines(registry.get_all())

    mcp_n = sum(1 for e in engines if engine_kind(e) == 'mcp')
    scope = f"{len(engines)} 个引擎 · 含 {mcp_n} 个 MCP（真连一次）" if mcp_n \
        else f"{len(engines)} 个引擎"
    print("=" * 72)
    print(f"Deep Research Ultra v{skill_version()} — 引擎功能自检（{scope}）")
    print("=" * 72)

    marks = {STATUS_OK: '✅', STATUS_EMPTY: '⚠️', STATUS_FAILED: '❌',
             STATUS_SKIPPED: '⏭ ', STATUS_AGENT_ONLY: '🤖'}
    reports = []
    # 同族引擎之间让一拍：共用同一个上游时背靠背连发会互相限流，而限流的表现
    # （429）在回执里很像"这个源没配好"——自检制造它本该检测的故障（体检 P1-11 实测：
    # s2-citation-graph 委托 S2，与 semantic-scholar 连发双双 429，而单发能通）。
    gap = max(0.0, float(getattr(args, 'probe_gap', FAMILY_GAP_SECONDS) or 0))
    seen_family: Dict[str, str] = {}
    for engine in engines:
        name = engine.get_name()
        fam = ENGINE_FAMILY.get(name)
        if gap and fam and fam in seen_family:
            time.sleep(gap)
        rep = probe_engine(engine, query=args.probe_query or '',
                           max_results=max(3, min(args.limit, 5)))
        if fam:
            seen_family.setdefault(fam, name)
            if rep.get('status') != STATUS_OK:
                # 只说"可能"，不说"就是"——同族连发是候选原因之一，
                # 不是已证实的结论（v6.68 第一版就是在这里过度归因，被实测否掉了）。
                rep['note'] += (f'（与 {seen_family[fam]} 共用 {fam}，'
                                '连发可能加剧限流）')
        reports.append(rep)
        print(f"{marks.get(rep['status'], '?')} {rep['engine']:<20} "
              f"{rep['count']:>2} 条  {rep['note']}")

    counts = summarize(reports)
    print("-" * 72)
    print(f"功能正常 {counts.get(STATUS_OK, 0)} ｜ 0 结果 {counts.get(STATUS_EMPTY, 0)} ｜ "
          f"不可用 {counts.get(STATUS_FAILED, 0)} ｜ 跳过 {counts.get(STATUS_SKIPPED, 0)}"
          f" ｜ 🤖 需 Agent 调用 {counts.get(STATUS_AGENT_ONLY, 0)}")
    judged = [r for r in reports
              if r['status'] not in (STATUS_AGENT_ONLY, STATUS_SKIPPED)]
    if not counts.get(STATUS_OK) and not judged:
        # --sources 只点了脚本层取不到数据的引擎：这是"看不见"，不是"坏了"。
        # 判成 rc=1「不要开始调研」会把一轮正常调研拦停在假红上（实测）。
        print("🤖 这一轮点的引擎都得由 Agent 亲自调工具才有数据，脚本层探不了它们。")
        print("   别据此说引擎坏了，也别用 --probe 判它们；要探的是脚本层那批源。")
        return
    if not counts.get(STATUS_OK):
        print("❌ 没有任何引擎通过功能自检 —— 不要开始调研，先按上面的缺项修环境", file=sys.stderr)
        sys.exit(1)

    gate = source_gate(reports)
    if scoped:
        print("ℹ️  局部自检（--sources 指定了引擎范围）：只验证这几个引擎出不出数据，"
              "不判定全局环境充分性")
        for line in gate['guidance']:
            print(f"  · {line}")
        return

    print("-" * 72)
    print(f"🚦 环境闸门：真出数据 {len(gate['available'])} 个"
          f" ｜ 覆盖层 {gate['layers']}"
          f" ｜ 一手通道 {gate['primary_channels'] or '无'}")
    if gate['ok']:
        print("✅ 环境可开工")
        if gate['guidance']:
            print(f"⚠️ 有 {len(gate['guidance'])} 个源没配好。先与用户确认"
                  f"「现在配 / 就这样开跑」，不要默认降级：")
            for line in gate['guidance']:
                print(f"  · {line}")
        return

    if getattr(args, 'allow_degraded', False):
        print(f"⚠️ 环境不足 —— 已按 --allow-degraded 放行：{'；'.join(gate['blockers'])}")
        print("   报告里必须写明数据源受限，未验证的结论不得当作定论")
        return

    print("⛔ 环境不足 —— 停下，先配置再调研：")
    for b in gate['blockers']:
        print(f"   · {b}")
    if gate['guidance']:
        print("📋 怎么配（配好后重跑 --probe，直到闸门放行）：")
        for line in gate['guidance']:
            print(f"   - {line}")
    print("→ 把这些缺项转述给用户，等他配好环境再开跑（退出码 3）；"
          "确需带缺口调研时由用户显式加 --allow-degraded")
    sys.exit(3)


# ============================================================
# 命令：--plan-only
# ============================================================

def cmd_plan_only(args, registry):
    """仅生成 MECE 计划（v6.0：含多视角 + 待确认清单）"""
    from plan import PlanGenerator, IssueTree

    gen = PlanGenerator()
    perspectives = None
    if getattr(args, 'perspectives', None) == '0':
        perspectives = []
    elif getattr(args, 'perspectives', None):
        perspectives = [p.strip() for p in args.perspectives.split(',')]

    plan = gen.generate_plan(
        topic=args.query,
        goal=args.goal or '',
        depth=args.depth,
        effort=args.effort,
        dimensions=args.dimensions.split(',') if args.dimensions else None,
        time_range=args.time_range or '',
        language=args.language or 'auto',
        region=args.region or '',
        perspectives=perspectives,
    )

    # 数据源里的"配置没就绪"引擎摘掉（A18：同会话 --probe 已判缺 key，计划却照写）
    from plan import prune_unconfigured_sources
    from probe import agent_invoked as _agent_invoked
    _cfg = {e.get_name() for e in registry.get_configured()}
    _cfg -= {e.get_name() for e in registry.get_all() if _agent_invoked(e)}
    dropped, emptied = prune_unconfigured_sources(plan, _cfg)
    if dropped:
        print(f"   ⛔ 计划里已摘掉 {', '.join(dropped)}：这些引擎配置没就绪，"
              f"照原样派子 Agent 会一路回 0 条（缺的变量 --probe 按引擎逐条打印去哪申请）",
              file=sys.stderr)
    if emptied:
        print(f"   ⚠️ 摘完之后没有数据源剩下的子问题：{', '.join(emptied)}——"
              f"派单前先给它们改配引擎或补 key，别空着派出去", file=sys.stderr)

    # 构建 IssueTree 对象以便验证和可视化
    tree = IssueTree()
    tree.roots = list(plan.issue_tree)

    print("=" * 60)
    print(f"Deep Research Ultra v{skill_version()} — MECE 调研计划")
    print("=" * 60)
    print()
    print(f"主题: {plan.topic}")
    print(f"目标: {plan.goal or '(未指定)'}")
    print(f"深度: {plan.depth}")
    print(f"维度: {', '.join(plan.dimensions) if plan.dimensions else '(自动)'}")
    print(f"预计耗时: {plan.estimated_duration}")
    print(f"预计来源数: {plan.estimated_sources}")
    print()

    # MECE 问题树
    print("─" * 60)
    print("MECE 问题树：")
    print("─" * 60)
    if plan.issue_tree:
        for i, q in enumerate(plan.issue_tree, 1):
            print(f"\n  Q{i}: {q.question}")
            if q.hypothesis:
                print(f"      假设: {q.hypothesis}")
            if q.data_sources:
                print(f"      数据源: {', '.join(q.data_sources)}")
            if q.keywords:
                print(f"      关键词: {', '.join(q.keywords)}")
            for j, child in enumerate(q.children, 1):
                print(f"      Q{i}.{j}: {child.question}")
                if child.hypothesis:
                    print(f"            假设: {child.hypothesis}")
                if child.data_sources:
                    print(f"            数据源: {', '.join(child.data_sources)}")
    else:
        print("  (空)")
    print()

    # MECE 验证
    validation = tree.validate_mece()
    print("─" * 60)
    print("MECE 验证：")
    print("─" * 60)
    print(f"  是否满足 MECE: {'✅ 是' if validation.get('is_mece') else '⚠️ 否'}")
    print(f"  重叠度评分: {validation.get('overlap_score', 0):.2f}")
    print(f"  覆盖度评分: {validation.get('coverage_score', 0):.2f}")
    print(f"  总问题数: {validation.get('total_questions', 0)}")
    print(f"  叶子问题: {validation.get('leaf_questions', 0)}")
    print(f"  最大深度: {validation.get('max_depth', 0)}")
    if validation.get('issues'):
        print("  问题：")
        for issue in validation['issues']:
            print(f"    - {issue}")
    if validation.get('suggestions'):
        print("  建议：")
        for sug in validation['suggestions']:
            print(f"    - {sug}")
    print()

    # Mermaid 图
    mermaid = tree.to_mermaid()
    if mermaid and mermaid != "graph TD":
        print("─" * 60)
        print("Mermaid 问题树图：")
        print("─" * 60)
        print(mermaid)
        print()

    # v6.0：待确认清单（计划确认门输入，供用户增删子问题/调整深度）
    from plan import resolve_preset_key, DEPTH_TO_EFFORT
    preset_key = resolve_preset_key(args.effort, args.depth)
    effort = DEPTH_TO_EFFORT[preset_key]
    breadth = args.breadth or EFFORT_BREADTH.get(effort, 4)
    print("─" * 60)
    print("📋 待确认清单（计划确认门）：")
    print("─" * 60)
    print(f"  建议 effort: {effort}{'（--effort 指定）' if args.effort else f'（{args.depth} 深度）'}")
    print(f"  建议 breadth（并行子主题数）: {breadth} ｜ 分波派发：每波 ≤{WAVE_MAX}，"
          f"{breadth} → {-(-breadth // WAVE_MAX)} 波")
    print(f"  ↪ 一波全发会被宿主打回 user concurrency limit exceeded：撞上就把这一波折半重发"
          f"（{WAVE_MAX}→{max(1, WAVE_MAX // 2)}），连续两波仍超限则该维度改由 Lead 自己跑检索")
    pv = [', '.join(q.perspectives) for q in plan.issue_tree if q.perspectives] or ['(默认域专家/怀疑者/实践者)']
    print(f"  专家团视角: {'; '.join(dict.fromkeys(pv))}")
    # v6.61：子 Agent 按角色配模型。回执是 Lead 派单前最后一眼，档位写在这才有人照抄
    retriever = os.environ.get('DRUX_MODEL_RETRIEVER', '').strip()
    reviewer = os.environ.get('DRUX_MODEL_REVIEWER', '').strip()
    ret_txt = (f'DRUX_MODEL_RETRIEVER={retriever}' if retriever
               else '宿主轻量档（未设 DRUX_MODEL_RETRIEVER）')
    rev_txt = (f'DRUX_MODEL_REVIEWER={reviewer}' if reviewer
               else '宿主最强档（未设 DRUX_MODEL_REVIEWER）')
    print(f"  派单模型: 检索子 Agent → {ret_txt} ｜ 判断型派出 → {rev_txt}"
          f" ｜ Lead 不传 model")
    print(f"  子问题（共 {len(plan.unanswered_questions)} 个待执行主题）:")
    for i, q in enumerate(plan.unanswered_questions, 1):
        print(f"    {i}. {q}")
        # v6.119（X-D18）：分类型查询扇出展示——验收标准"计划里能看到每个子问题的
        # 3~5 条分类型查询词"。子 Agent 派单时按 facets 逐类发查询（B9 通道各自存档）。
        # v6.122：升级为**可执行命令**——子 Agent 收到后逐条 subprocess.run() 即可，
        # 不需要 LLM 推理"怎么搜"（token 优化：命令预生成替代推理）。
        leaf = next((n for n in plan.get_all_questions()
                     if n.question == q and n.query_facets), None)
        if leaf:
            for f in leaf.query_facets:
                print(f"       [{f['facet']}] {f['query']}"
                      f"  （治：{f['cures']}）")
            print(f"       📋 可执行命令（Lead 复制到派单任务书，子 Agent 逐条执行）：")
            for f in leaf.query_facets:
                engs = 'duckduckgo,baidu-serp'  # 默认推荐引擎；Lead 按维度替换
                print(f'       python "${{SKILL_DIR}}/scripts/research.py" "{f["query"]}"'
                      f' --no-cache --format json --no-plan'
                      f' --sources {engs} --facet {f["facet"]}'
                      f' --source-query "duckduckgo={f["query"]}"'
                      f' --source-query "baidu-serp={f["query"]}"')
    if plan.dropped_dimensions:
        # 丢弃告警原先只在 stderr：Lead 只看 stdout（或 `| tail`）就会以为维度齐了
        print(f"  ⚠️ 被档位上限丢弃的维度（{len(plan.dropped_dimensions)} 个）："
              f"{'、'.join(plan.dropped_dimensions)} —— 需要它们就提高 --effort/--depth")
    print("  提示: 可增删子问题、调整 --depth/--effort/--breadth/--perspectives，批准后再执行搜索。")

    # 保存计划（v6.62：先补父目录，--plan-only -o 到不存在的目录不再崩）
    if args.output:
        p = Path(args.output)
        if p.parent and not p.parent.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
        plan.save(args.output)
        print(f"💾 计划已保存到: {args.output}")

    # v6.128（X-D18 派单命令自动化）：导出每个子问题的 facets 命令清单为 JSON
    if getattr(args, 'export_commands', False):
        export_cmds = []
        long_warned = 0
        for q in plan.get_all_questions():
            if q.query_facets:
                cmds = []
                for f in q.query_facets:
                    # v6.131：查询词超长告警——R6 实证 >40 字会被搜索引擎关键词稀释
                    # 跑题（完整主题+完整维度名+后缀），精炼形态 ≤25 字命中正常
                    if len(f['query']) > 28:
                        long_warned += 1
                        print(f"⚠️ 查询词过长（{len(f['query'])} 字 > 28）："
                              f"{f['query'][:40]}…——搜索引擎可能关键词稀释跑题"
                              f"（R6 实证），建议 Lead 精炼为 ≤25 字核心词后再派单",
                              file=sys.stderr)
                    engs = 'duckduckgo,baidu-serp'
                    cmd = (f'python "${{SKILL_DIR}}/scripts/research.py" "{f["query"]}"'
                           f' --no-cache --format json --no-plan'
                           f' --sources {engs} --facet {f["facet"]}'
                           f' --source-query "duckduckgo={f["query"]}"'
                           f' --source-query "baidu-serp={f["query"]}"')
                    entry_item = {'facet': f['facet'], 'query': f['query'],
                                  'cures': f.get('cures', ''), 'command': cmd}
                    # v6.132：超长查询词附 refined 精炼替代（虚词压缩形态）——
                    # 机械层只能压到 30-38 字（38 字实测仍劣化），剩余靠 Lead 语义精炼
                    if len(f['query']) > 28:
                        from plan import _refine_query
                        refined = _refine_query(f['query'])
                        if len(refined) < len(f['query']) and refined != f['query']:
                            entry_item['refined'] = refined
                    cmds.append(entry_item)
                export_cmds.append({'subtopic': q.question, 'commands': cmds})
        out_path = Path(getattr(args, 'output', '') or 'plan_commands.json')
        cmds_path = out_path.parent / 'plan_commands.json'
        _write_out(json.dumps(export_cmds, ensure_ascii=False, indent=2),
                   str(cmds_path))
        print(f"📦 派单命令清单已导出: {cmds_path}")
        if long_warned:
            print(f"⚠️ 共 {long_warned} 条查询词超长（已附 refined 机械精炼形态）——"
                  f"语义精炼仍需 Lead 完成（R6/R7 基准实证教训）",
                  file=sys.stderr)


# ============================================================
# 命令：默认搜索（v4 模式）
# ============================================================

def _extract_claim_texts(obj_list, attr='statement'):
    """从 Claim 对象列表或 dict 列表提取文本（兼容缓存命中与新鲜验证结果）。"""
    out = []
    for c in obj_list or []:
        v = getattr(c, attr, None) if not isinstance(c, dict) else c.get(attr, '')
        if v:
            out.append(str(v))
    return out


def _ledger_summary(written) -> str:
    n_drop = written.get('dropped', 0)
    tail = f"，{n_drop} 条命中点不回原文已丢弃" if n_drop else ''
    if not written['claims']:
        return (f"{written['evidence']} 条证据（未建 claim——读完内容用 add-claim 立论；"
                f"沿用旧行为加 --auto-claim）{tail}")
    return (f"{written['evidence']} 条证据 + {written['claims']} 条 auto-claim"
            f"（按交叉验证分流 status）{tail}")


def _write_ledger(ledger, results, verification, query, auto_claim: bool = False):
    """搜索结果落盘（v6.10：默认只登记证据，不再自动生成 claim）。

    引擎给回的标题是别人页面的标题，不是本调研的论断。实测把 `--ledger` 打开跑
    4 个 session，子 Agent 自报约 391 条 claim，merge 后变 602 条——多出来的几乎
    全是 5 星空仓库名与培训班广告，它们却进了覆盖率与引用统计。
    claim 现在必须由 Lead/子 Agent 读完内容后 add-claim 显式立论。

    auto_claim=True 保留旧行为（按交叉验证结果分流 status）：
    - 命中 verified_claims（≥2 独立来源）→ 'verified'
    - 命中 contradictions → 'conflict'
    - 命中 single_source_claims 或未命中 → 'pending'
    """
    if ledger is None:
        return {'claims': 0, 'evidence': 0, 'dropped': 0}
    ver = verification if verification is not None else None
    if isinstance(ver, dict):
        verified_texts = _extract_claim_texts(ver.get('verified_claims'))
        single_texts = _extract_claim_texts(ver.get('single_source_claims'))
        conflict_texts = []
        for con in ver.get('contradictions') or []:
            ca = con.get('claim_a', '') if isinstance(con, dict) else ''
            cb = con.get('claim_b', '') if isinstance(con, dict) else ''
            conflict_texts += [str(ca), str(cb)]
    elif ver is not None:
        verified_texts = _extract_claim_texts(getattr(ver, 'verified_claims', []))
        single_texts = _extract_claim_texts(getattr(ver, 'single_source_claims', []))
        conflict_texts = []
        for con in getattr(ver, 'contradictions', []) or []:
            conflict_texts += [str(getattr(con, 'claim_a', '')),
                               str(getattr(con, 'claim_b', ''))]
    else:
        verified_texts, single_texts, conflict_texts = [], [], []

    def _match(text, pool):
        t = str(text).strip()
        for p in pool:
            if t and (t in p or p in t):
                return True
        return False

    written = {'claims': 0, 'evidence': 0, 'dropped': 0}
    for r in results:
        try:
            title = r.title if hasattr(r, 'title') else r.get('title', '')
            url = r.url if hasattr(r, 'url') else r.get('url', '')
            craap = r.craap_score if hasattr(r, 'craap_score') else r.get('craap_score', {})
            if not isinstance(craap, dict):
                craap = {}
            text = title or ''
            if not text:
                content = (r.content if hasattr(r, 'content')
                           else (r.get('content', '') if isinstance(r, dict) else ''))
                text = str(content)[:80] or '(无标题)'
            engine = (getattr(r, 'engine', '')
                      or (r.get('engine', '') if isinstance(r, dict) else '')) or ''
            # 引擎改写（归一）过查询时会在结果上记下实际发出去的那条；账本要记的是它，
            # 不是 Lead 的主题查询——记主题查询会让按账本复现检索必然复现不出来
            hit_query = ((getattr(r, 'query', '')
                          or (r.get('query', '') if isinstance(r, dict) else '')) or '').strip()
            ev = ledger.add_evidence(url=url, title=title, query=hit_query or query,
                                     engine=engine,
                                     tier=craap.get('tier'),
                                     craap_score=craap.get('total'),
                                     # v6.81：只存 total 等于把 relevance 扔了，而 total
                                     # 不是它的代理（实测两张名次 1/29 重合）。连同
                                     # capped 一起存——capped 表示这次判定失效、
                                     # 分数被压成 0，缺了它就分不清"评出来 0"与"没评"。
                                     relevance=craap.get('relevance'),
                                     relevance_capped=craap.get('relevance_capped'))
            if ev is not None:
                written['evidence'] += 1
            elif not auto_claim:
                written['dropped'] += 1     # 点不回原文的命中不入账，只记个数
            if not auto_claim:
                continue
            if _match(text, conflict_texts):
                status = 'conflict'
                conf = 0.3
            elif _match(text, verified_texts):
                status = 'verified'
                conf = 0.8
            elif _match(text, single_texts):
                status = 'pending'      # 单源：待交叉验证
                conf = 0.4
            else:
                status = 'pending'      # v6.3：未验证一律 pending
                conf = 0.4
            claim = ledger.add_claim(
                claim=str(text), topic=query, status=status,
                perspective='engine', confidence=conf,
                note='auto: from search results (status by cross-verification)')
            if url:
                ledger.add_source(
                    claim['id'], str(url), str(title),
                    tier=craap.get('tier') if craap else None,
                    craap_score=craap.get('total') if craap else None)
            written['claims'] += 1
        except Exception as e:
            print(f"⚠️ 账本写入失败: {e}", file=sys.stderr)
    return written


def _parse_source_queries(items, lead_query=''):
    """解析 --source-query 引擎名=查询词，返回 {引擎名: 查询词}。

    相关性打分是字面词覆盖，中文提问打到英文库必然判成噪声（实测同一批切题论文
    中文 23.6/34.5/28.6、英文 29.2/58.3/47.5）。词典翻译兜不住专业词，
    所以由 Lead 按语料语言给词：学术库给英文，国内平台给中文。
    v6.131：查询词与主查询相同（折叠空白后）的条目忽略——R6 基准实证：手工改
    主查询忘改 --source-query 时，旧值静默覆盖主查询（发引擎的是 source-query），
    跑题了都看不出原因。同值无差异化意义，忽略即防坑。
    """
    out = {}
    lead_fold = ' '.join((lead_query or '').split())
    for it in items or []:
        if '=' not in it:
            print(f"⚠️ --source-query 写法应为 引擎名=查询词，已忽略：{it!r}",
                  file=sys.stderr)
            continue
        name, q = it.split('=', 1)
        name, q = name.strip(), q.strip()
        if not name or not q:
            print(f"⚠️ --source-query 引擎名或查询词为空，已忽略：{it!r}", file=sys.stderr)
            continue
        if lead_fold and ' '.join(q.split()) == lead_fold:
            print(f"ℹ️ --source-query {name} 的查询词与主查询相同，已忽略"
                  f"（该引擎直接用主查询；同值条目会让\"只改主查询\"的调整静默失效）",
                  file=sys.stderr)
            continue
        out[name] = q
    return out


def _stamp_lead_query(results, lead_query):
    """把 Lead 下发给这个引擎的查询词记到没自报查询的命中上。

    引擎自己改写过查询的（如 github-deep-search 归一）以引擎记录为准——那才是真正
    上线的字符串；没记的说明原样发出了，两者都该由账本承接，否则按账本复现不出检索。
    """
    for r in results:
        if not (getattr(r, 'query', '') or '').strip():
            r.query = lead_query


def cmd_search(args, registry):
    """v4 搜索模式"""
    from cache import LRUCache
    from score import CraapScorer
    from verify import CrossVerifier
    from report import ReportGenerator

    # 0. 断路器接线（惰性 router，失败容忍）
    breaker_router = None
    try:
        from router import QueryRouter
        breaker_router = QueryRouter()
    except Exception:
        breaker_router = None

    # 1. 缓存检查（v6.3：key 含 ledger/effort/breadth/perspectives/reflect 参数，
    #    防止带账本的二跑命中旧缓存导致账本为空）
    cache = LRUCache(ttl=timedelta(hours=getattr(args, 'cache_ttl', 1)))
    source_queries = _parse_source_queries(getattr(args, 'source_query', None),
                                           getattr(args, 'query', ''))
    cache_key = LRUCache.make_key(
        args.query, sources=args.sources,
        language=args.language, region=args.region,
        depth=args.depth,
        ledger=bool(args.ledger), effort=args.effort,
        breadth=args.breadth, perspectives=getattr(args, 'perspectives', None),
        reflect_rounds=args.reflect_rounds,
        # v6.119（X-D16/D19）：深度/时间窗进缓存 key——advanced 与 basic 的结果集
        # 不同，复用会串；include_raw_content 默认 True 后同理
        search_depth=getattr(args, 'search_depth', 'basic'),
        time_range=getattr(args, 'time_range', '') or None,
        facet=getattr(args, 'facet', '') or None,
        # 专用查询词变了就是另一次检索，不得复用上一跑的缓存
        source_queries=';'.join(f'{k}={v}' for k, v in sorted(source_queries.items())),
    )
    if not args.no_cache:
        cached = cache.get(cache_key)
        if cached:
            print(f"✅ 缓存命中（key: {cache_key[:8]}...）", file=sys.stderr)
            # v6.3：缓存命中也落盘（此前直接 return 导致 --ledger 二跑账本为空）
            ledger = None
            if args.ledger:
                from ledger import ResearchLedger
                ledger = ResearchLedger(args.ledger).init()
                n = _write_ledger(ledger, cached.get('results', []),
                                  cached.get('verification'), args.query,
                                  auto_claim=args.auto_claim)
                print(f"📒 落盘（缓存结果）：{_ledger_summary(n)}", file=sys.stderr)
            # v6.81：缓存命中同样要报相关性分布。这条分支直接 return，
            # 漏了它就等于「越常用缓存越看不到这个信号」——而缓存命中恰恰是常见路径。
            _report_relevance_spread(cached.get('results', []), args.min_relevance)
            # v6.83 同理：锚词命中统计也要在这条路径报（第一版漏了，
            # 表现是「加不加 --strict-anchor 输出一样」，看着像开关没生效）。
            _report_anchor_hits(cached.get('results', []),
                                getattr(args, 'strict_anchor', False))
            # v6.105：语言不匹配的诊断同样要在这条路径报（缓存命中也是常见路径）
            _report_language_mismatch(cached.get('results', []), args.query)
            _output_results(cached, args)
            return

    # 2. 生成计划（除非 --no-plan；v6.3：透传 perspectives/goal/dimensions/time_range）
    plan = None
    if not args.no_plan:
        from plan import PlanGenerator
        gen = PlanGenerator()
        _persp = None
        if getattr(args, 'perspectives', None) == '0':
            _persp = []
        elif getattr(args, 'perspectives', None):
            _persp = [p.strip() for p in args.perspectives.split(',')]
        plan = gen.generate_plan(
            topic=args.query,
            goal=getattr(args, 'goal', '') or '',
            depth=args.depth,
            effort=args.effort,
            dimensions=(args.dimensions.split(',')
                        if getattr(args, 'dimensions', None) else None),
            time_range=getattr(args, 'time_range', '') or '',
            language=args.language or 'auto',
            region=getattr(args, 'region', '') or '',
            perspectives=_persp,
        )
        print(f"📋 MECE 计划已生成（{len(plan.issue_tree)} 个子问题）",
              file=sys.stderr)

    # v6.0：证据账本（可选，--ledger 指定目录）
    ledger = None
    if args.ledger:
        from ledger import ResearchLedger
        ledger = ResearchLedger(args.ledger).init()
        print(f"📒 证据账本已初始化: {args.ledger}", file=sys.stderr)

    # 3. 执行搜索（按降级链）
    #    候选集取"配置就绪"而不是"实时探测可用"：后者对每个引擎现发一次网络请求，
    #    探测一失败该源就从链里消失——实测 --sources openalex 两跑之间就这样变成
    #    "❌ 未找到结果"，把"你的源此刻探测失败"说成了"这个主题没资料"。
    #    真出不出数据由下面那次 search() 如实报（None→没取到数据，[]→调通但 0 结果）
    chain = registry.get_configured_chain()
    if not chain:
        print("❌ 没有配置就绪的引擎！请运行 --probe 检查配置", file=sys.stderr)
        sys.exit(1)
    # v6.108：整条链都在 Layer 3/4 时**明说**这一轮跑的是降级链
    # （dr-016「明确告知用户当前使用降级模式」；此前 --list 里看得见降级链，
    #  真跑起来却一个字不提 —— 覆盖面变窄了用户不知道）。
    _notice = _degrade_notice(chain)
    if _notice:
        print(_notice, file=sys.stderr)

    all_results = []
    score_queries = []      # 与 all_results 同序：Lead 下发给该引擎的查询词，用于打分
    used_engines = []
    empty_engines = []      # 调通但 0 结果
    unavailable = []        # 返回 None / 抛异常
    # 用户显式 --sources 点名的引擎即使不声明 search 能力也照样调用（如 modelscope 详情查询）
    explicit_sources = {s.strip() for s in args.sources.split(',')} if args.sources else set()

    # 如果指定了 --sources，过滤引擎
    if args.sources:
        source_names = [s.strip() for s in args.sources.split(',')]
        chain = [e for e in chain if e.get_name() in source_names]
        if not chain:
            # 尝试 v3 兼容映射
            v3_to_v4 = {
                'baidu': 'baidu-html', 'bing': 'bing-html',
                'duckduckgo': 'duckduckgo',
            }
            mapped = [v3_to_v4.get(s, s) for s in source_names]
            chain = [e for e in registry.get_configured_chain() if e.get_name() in mapped]
            if chain:
                print(f"⚠️ v3 引擎名自动映射到 v4 Layer 4（建议配置 MCP）", file=sys.stderr)
                print("💡 运行 setup-mcp.sh --core 配置免费 MCP（无 bash/Windows："
                  "scripts/mcp_config_writer.py 逐条注册，见 SKILL.md §13.1）", file=sys.stderr)
    elif getattr(args, 'auto_route', False):
        # v5.0 智能路由：自动根据查询意图选择引擎链
        try:
            from router import QueryRouter
            router = QueryRouter()
            decision = router.route(args.query, {})
            route_names = set(decision.engine_chain)
            # 断路器过滤
            filtered_names = set(router.filter_engines_by_breaker(decision.engine_chain))
            type_labels = {
                'academic': '学术论文', 'opensource': '开源项目', 'community': '社区口碑',
                'docs': '技术文档', 'news': '时效新闻', 'general': '通用搜索',
                'definition': '定义解释', 'guide': '操作指南', 'comparison': '对比分析',
            }
            print(f"🧭 智能路由: {decision.query_type}（{type_labels.get(decision.query_type, '')}）"
                  f" 置信度={decision.confidence:.0%}", file=sys.stderr)
            print(f"   引擎链: {', '.join(decision.engine_chain)}", file=sys.stderr)
            # 过滤出可用引擎
            routed_chain = [e for e in chain if e.get_name() in filtered_names]
            if routed_chain:
                chain = routed_chain
            else:
                # 路由推荐的引擎都不可用，降级到默认链
                print(f"⚠️ 路由推荐引擎均不可用，降级到默认降级链", file=sys.stderr)
        except ImportError:
            print(f"⚠️ 智能路由模块未找到（router.py），使用默认降级链", file=sys.stderr)
        except Exception as e:
            print(f"⚠️ 智能路由失败: {e}，使用默认降级链", file=sys.stderr)

    # 搜索（取第一个可用引擎或聚合多个；v6.3：断路器接线——
    #     OPEN 的引擎跳过，成功/失败记账，恢复走 HALF_OPEN 试探）
    def _breaker_ok(name):
        if breaker_router is None:
            return True
        try:
            return breaker_router.get_breaker(name).can_call()
        except Exception:
            return True

    def _breaker_record(name, ok):
        if breaker_router is None:
            return
        try:
            b = breaker_router.get_breaker(name)
            b.record_success() if ok else b.record_failure()
        except Exception:
            pass

    # 专用查询词点名了不在本次引擎链里的源＝写错了引擎名。不吭声的话，那个源照旧
    # 收主题查询，看上去"搜过了"，实际换词没生效
    chain_names = {e.get_name() for e in chain}
    for bogus in sorted(set(source_queries) - chain_names):
        print(f"⚠️ --source-query 点名的引擎 {bogus!r} 不在本次检索链里，"
              f"该查询词不会生效（引擎名对不对？有没有被 --sources 排除？）",
              file=sys.stderr)

    if args.all:
        # 搜索所有可用引擎
        for engine in chain:
            name = engine.get_name()
            if not engine.has_capability('search') and name not in explicit_sources:
                continue
            if not _breaker_ok(name):
                print(f"⚡ 断路器 OPEN，跳过: {name}", file=sys.stderr)
                continue
            print(f"🔍 搜索中: {name}...", file=sys.stderr)
            q = source_queries.get(name) or args.query
            try:
                results = engine.search(q, max_results=args.limit,
                                search_depth=getattr(args, 'search_depth', 'basic'),
                                time_range=getattr(args, 'time_range', '') or None)
                if results is None:
                    # 基类契约：None = 引擎没取到数据（依赖/鉴权/契约变更）
                    _breaker_record(name, False)
                    unavailable.append(name)
                elif results:
                    _breaker_record(name, True)
                    _stamp_lead_query(results, q)
                    all_results.extend(results)
                    score_queries.extend([q] * len(results))
                    used_engines.append(name)
                else:
                    _breaker_record(name, True)
                    empty_engines.append(name)
            except Exception as e:
                _breaker_record(name, False)
                unavailable.append(name)
                print(f"⚠️ {name} 搜索失败: {e}", file=sys.stderr)
    else:
        # 按降级链搜索，命中即停（或聚合前 N 个）
        for engine in chain:
            name = engine.get_name()
            if not engine.has_capability('search') and name not in explicit_sources:
                continue
            if not _breaker_ok(name):
                print(f"⚡ 断路器 OPEN，跳过: {name}", file=sys.stderr)
                continue
            print(f"🔍 搜索中: {name}...", file=sys.stderr)
            q = source_queries.get(name) or args.query
            try:
                results = engine.search(q, max_results=args.limit,
                                search_depth=getattr(args, 'search_depth', 'basic'),
                                time_range=getattr(args, 'time_range', '') or None)
                if results is None:
                    _breaker_record(name, False)
                    unavailable.append(name)
                    continue
                _breaker_record(name, True)
                if results:
                    _stamp_lead_query(results, q)
                    all_results.extend(results)
                    score_queries.extend([q] * len(results))
                    used_engines.append(name)
                    if len(all_results) >= args.limit and not args.sources:
                        # 没点名源时命中即停，省时间；但用户显式 --sources 点了多个源，
                        # 要的就是多源交叉验证——第一个源填满额度就走会把其余源全挤掉
                        # （实测：点名 6 个源只搜了 1 个，验证率 0%）
                        break
                else:
                    empty_engines.append(name)
            except Exception as e:
                _breaker_record(name, False)
                unavailable.append(name)
                print(f"⚠️ {name} 搜索失败: {e}", file=sys.stderr)

    if not all_results:
        # v6.5：如实区分「调通了但 0 结果」与「引擎没取到数据」，
        # 不再把两者的失败统一甩锅成"所有引擎都不可用，请运行 --mcp-check"
        print("❌ 未找到结果", file=sys.stderr)
        if empty_engines:
            print(f"⚠️ 已调通但 0 结果: {', '.join(empty_engines)}"
                  f"（查询词过窄 / 端点契约变更）", file=sys.stderr)
        if unavailable:
            print(f"❌ 未取到数据: {', '.join(unavailable)}", file=sys.stderr)
        print("💡 先跑 --probe 看哪些引擎今天真的出得来数据，再调整 --sources 或查询词",
              file=sys.stderr)
        sys.exit(1)

    print(f"📊 找到 {len(all_results)} 条结果（来自 {len(used_engines)} 个引擎）", file=sys.stderr)

    # 4. CRAAP 评分：按**各家自己的检索词**判相关性。相关性打分是字面词覆盖，
    #    用中文主题去判英文库的命中必然判成噪声（实测同一篇切题论文 28.0 vs 76.7）
    scorer = CraapScorer()
    for r, rq in zip(all_results, score_queries):
        try:
            r.craap_score = scorer.score(r, query=rq, enable_llm=args.llm_score)
        except Exception as e:
            print(f"⚠️ CRAAP 评分失败: {e}", file=sys.stderr)

    # 5. 过滤低分
    if args.min_score > 0:
        before = len(all_results)
        all_results = [r for r in all_results if r.craap_score and r.craap_score.get('total', 0) >= args.min_score]
        print(f"🎯 过滤后: {len(all_results)}/{before} 条（min_score={args.min_score}）", file=sys.stderr)

    # 5b. 相关性过滤（v6.5）：无关结果不得静默混进报告
    #     （实测：中文查询 "向量数据库 开源" 曾带回土地覆盖/图像质量论文，
    #       总分 60-68 却无一条被拦，因为总分把"权威/时效"和"相关"混加权了）
    all_results, dropped, weak = filter_by_relevance(
        all_results, args.min_relevance, args.limit,
        strict_anchor=getattr(args, 'strict_anchor', False))
    if dropped:
        print(f"🎯 相关性过滤：丢弃 {dropped} 条（relevance < {args.min_relevance}）",
              file=sys.stderr)
    elif weak:
        print(f"⚠️ {weak} 条与查询词几乎无重叠（relevance < {args.min_relevance}），"
              f"因高相关结果不足而保留 —— 结论不得只靠它们，建议换查询词或补 --sources",
              file=sys.stderr)

    # 5c. v6.81：把"留下来的这些到底有多切题"摊开给 Lead 看。两条路径都要调，
    #     所以抽成函数（缓存命中那条分支会直接 return）。
    _report_relevance_spread(all_results, args.min_relevance)

    # 5c-2. v6.105：语言不匹配的诊断（中文查询 × 英文语料 → 判定器判不了）。
    #     工具不自动翻词（playbooks §1.6 已实测否决三条自动取词的路子），
    #     但必须把「为什么这批证据没有先后」和「怎么给词」说清楚。
    language_note = _report_language_mismatch(all_results, args.query)

    # 5d. v6.83：主题锚词命中情况——**默认只报数不过滤**。详见 _report_anchor_hits。
    _report_anchor_hits(all_results, getattr(args, 'strict_anchor', False))

    # 6. 交叉验证
    verifier = CrossVerifier()
    verification = verifier.verify(all_results, query=args.query)
    print(f"✓ 交叉验证: {len(verification.verified_claims)} 已验证, "
          f"{len(verification.single_source_claims)} 单源, "
          f"{len(verification.contradictions)} 矛盾",
          file=sys.stderr)

    # 6.5 落盘证据账本（v6.3：前移到反思循环之前——
    #     此前落盘在反思之后导致 evidence_sufficient/marginal 恒读空账本）
    if ledger:
        written = _write_ledger(ledger, all_results, verification, args.query,
                                auto_claim=args.auto_claim)
        print(f"📒 落盘：{_ledger_summary(written)}", file=sys.stderr)

    # 7. 反思循环（如果 --reflect-rounds > 0；账本已就绪，证据充分性停止生效）
    reflections = []
    if args.reflect_rounds > 0 and plan:
        from reflect import Reflector
        reflector = Reflector(max_rounds=args.reflect_rounds)
        prev_claims = None
        for round_num in range(1, args.reflect_rounds + 1):
            reflection = reflector.reflect(plan, all_results, round_num, verification,
                                           ledger=ledger, previous_claim_count=prev_claims)
            reflections.append(reflection)
            print(f"🔄 反思轮 {round_num}: 覆盖率 {reflection.coverage_score:.0%}, "
                  f"{'需 Drill-down' if reflection.should_drill_down else '停止: ' + (reflection.stop_reason or '')}",
                  file=sys.stderr)
            if not reflection.should_drill_down:
                break
            if ledger is not None:
                prev_claims = len(ledger.claims())

    # 8. 准备输出数据（所有对象转为可 JSON 序列化的字典）
    def _to_dict_safe(obj):
        """安全转为字典（用于 JSON 序列化）"""
        if hasattr(obj, 'to_dict'):
            return obj.to_dict()
        elif hasattr(obj, '__dict__'):
            return {k: _to_dict_safe(v) for k, v in obj.__dict__.items()}
        elif isinstance(obj, list):
            return [_to_dict_safe(item) for item in obj]
        elif isinstance(obj, dict):
            return {k: _to_dict_safe(v) for k, v in obj.items()}
        else:
            return obj

    output_data = {
        'query': args.query,
        'depth': args.depth,
        'plan': _to_dict_safe(plan) if plan else None,
        'results': [r.to_dict() if hasattr(r, 'to_dict') else _to_dict_safe(r) for r in all_results],
        'verification': _to_dict_safe(verification),
        'reflections': [_to_dict_safe(r) for r in reflections],
        'used_engines': used_engines,
        # v6.105：语言不匹配的诊断也进产出（账本/报告读者看到的和回执一样）
        'language_note': _to_dict_safe(language_note),
    }

    # 9. 缓存
    if not args.no_cache:
        cache.set(cache_key, output_data)
        print(f"💾 已缓存（key: {cache_key[:8]}...）", file=sys.stderr)

    # v6.0：组装调研元信息（报告头显示）
    options = None
    if args.effort or args.breadth or args.perspectives:
        options = {}
        if args.effort:
            options['effort'] = args.effort
        if args.breadth:
            options['breadth'] = args.breadth
        if args.depth:
            options['depth'] = args.depth
        if args.perspectives:
            options['perspectives'] = args.perspectives

    # 10. 输出
    _output_results(output_data, args, plan, all_results, verification, reflections,
                    options=options, ledger=ledger)


def _write_out(text: str, dest: str) -> None:
    """落盘前先建父目录（v6.62）。

    实测踩过的坑：Lead 按交付契约把报告写到会话目录 `.research/<session_id>/`，
    那层目录若还没建，`Path(...).write_text()` 直接 FileNotFoundError——
    检索、落账、反思全做完了，最后一步崩掉，退出码 1 还会被读成"调研失败"。
    写产物不该是可以失败的操作，这里自己把父目录补上。
    """
    p = Path(dest)
    if p.parent and not p.parent.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding='utf-8')


def _rel_note(craap) -> str:
    """把 relevance 渲染成一句人话（v6.81）。

    判定失效（capped）时**明说是失效而不是 0 分**——那是 v6.63「不可判定时不装懂」
    的同一个区分，写成 "0" 会把它重新变回一个看起来可信的判断。
    """
    if not isinstance(craap, dict):
        return '未知'
    if craap.get('relevance_capped'):
        return '未判定（判定器没听懂这个语料，不等于不相关）'
    v = craap.get('relevance')
    return f'{v:.0f}/100' if isinstance(v, (int, float)) else '未知'


def _craap_of_any(r):
    """结果有两种形状：新鲜检索是带属性的对象，缓存命中是 JSON 反序列化出的 dict。"""
    c = getattr(r, 'craap_score', None)
    if c is None and isinstance(r, dict):
        c = r.get('craap_score')
    return c if isinstance(c, dict) else None


def _result_text(r):
    """取结果的标题+正文（两种形状都取得到）。"""
    if isinstance(r, dict):
        return f"{r.get('title') or ''} {r.get('content') or ''}"
    return f"{getattr(r, 'title', '') or ''} {getattr(r, 'content', '') or ''}"


def _corpus_script(r):
    """这条结果的语料是中文还是外文：**看标题**，不看正文。

    为什么不看正文：市场/注册表类引擎的 `content` 是**我们自己拼的**
    （"[Market] skills.sh（Agent Skill 市场）；来源仓库 github.com/…"），
    里面**永远有中文**——拿它判语种，每个市场结果都会被误判成「中文语料」
    （第一版就这么写错了，skill-market 被归进「查询词太窄」那一组）。
    标题才是语料本身。标题里没有文字时退回正文。
    """
    title = r.get('title') if isinstance(r, dict) else getattr(r, 'title', '')
    t = title or ''
    if re.search(r'[\u4e00-\u9fff]', t):
        return 'cjk'
    if re.search(r'[A-Za-z]', t):
        return 'latin'
    body = _result_text(r)
    if re.search(r'[\u4e00-\u9fff]', body):
        return 'cjk'
    if re.search(r'[A-Za-z]', body):
        return 'latin'
    return 'unknown'


def _result_engine(r):
    if isinstance(r, dict):
        return r.get('engine') or r.get('source') or '?'
    return getattr(r, 'engine', None) or getattr(r, 'source', None) or '?'


def _report_language_mismatch(results, query: str) -> dict:
    """**语言不匹配**的诊断：中文查询打英文语料，判定器判不了（v6.105）。

    ## 为什么要单独报一段

    v6.104 量出来的事实：中文查询 × 英文语料时，判定器 **100% 判 unrated**
    （AUC 0.500、recall 0%——它从来没判过任何一条）。后果不是「结果少」，
    是**证据集里没有先后**：所有条目的 relevance 都是 0，Lead 读到的
    证据集与「这批全是噪声」长得一模一样。

    而修法**不是工具能做的**：`references/playbooks.md` §1.6 已经把三条
    「让工具自动取词」的路子实测否决（词典翻译：34 个通用词、专业词零覆盖，
    命中也是中英混排串；引文扩引：precision 0/10；取主题词：precision 0/10），
    结论是**检索词的判断留给 Lead**。所以工具该做的是**把这件事说出来**，
    并给出 Lead 能直接抄的命令形式。

    ## 报什么

    分两组，因为两种病不一样：
    - **语料是英文**：语言不匹配 → 给英文机制描述（`--source-query`）
    - **语料是中文**：语料里没有查询词 → 查询词太窄/太泛 → 换更具体的说法

    只在**判定失效（unrated）确实存在**且**查询含中文**时说话；
    英文查询不报（那条路径判定是有效的，见 playbooks §1.6 的同语种实测）。
    """
    out = {'triggered': False, 'query_cjk': False, 'unrated': 0,
           'foreign_corpus': [], 'same_script_corpus': []}
    if not query or not re.search(r'[\u4e00-\u9fff]', query):
        return out
    out['query_cjk'] = True
    unrated = [r for r in (results or [])
               if (_craap_of_any(r) or {}).get('relevance_capped')]
    if not unrated:
        return out
    out['triggered'] = True
    out['unrated'] = len(unrated)
    foreign, same = {}, {}
    for r in unrated:
        script = _corpus_script(r)
        bucket = foreign if script == 'latin' else same
        eng = _result_engine(r)
        bucket[eng] = bucket.get(eng, 0) + 1
    out['foreign_corpus'] = sorted(foreign.items())
    out['same_script_corpus'] = sorted(same.items())

    if foreign:
        engines = ', '.join(f'{e}({n} 条)' for e, n in out['foreign_corpus'])
        print(f"🌐 语言不匹配：{engines} 的语料是外文（标题是外文），"
              f"而这次查询是中文 —— 判定器**判不了**（{out['unrated']} 条 unrated，"
              f"不是「不相关」）。", file=sys.stderr)
        print("   实测：中文整句主题发给英文学术库，切题 0/5（references/playbooks.md §1.6）。"
              "   工具**不自动翻**（三条自动取词的路子已实测否决），词由你给：",
              file=sys.stderr)
        print("     --source-query \"<引擎名>=<一句英文机制描述>\"", file=sys.stderr)
        print("   例：--source-query \"openalex=verifying generated code citations "
              "against sources\"", file=sys.stderr)
    if same:
        engines = ', '.join(f'{e}({n} 条)' for e, n in out['same_script_corpus'])
        print(f"🔍 查询词太窄：{engines} 的语料是中文（或看不出语种），"
              f"却一个查询词都没命中（unrated）—— 换更具体的说法，或补 --sources。",
              file=sys.stderr)
    return out


def _degrade_notice(chain) -> str:
    """本轮用的是**降级链**时，给用户一句明说（dr-016 的「明确告知降级模式」）。

    为什么要有这句：--list 里那行「降级链（按优先级）」只是清单，
    真正跑起来用的是哪一层，用户看不见 —— 于是「配好 MCP 才拿得到的东西」
    被 Layer 3/4 的结果悄悄替代，而回执一个字都不提。
    **提示不是门**，但这属于「该说的没说」。

    判据：链里**没有** Layer 1/2 的引擎（即整条链都在第 3 层以下）才算降级。
    有高层（哪怕只有一个 MCP 引擎）就不必喊。
    """
    engines = list(chain or [])
    if not engines:
        return ''

    def _layer(e):
        """取层级；拿不到就返回 None（**绝不因为「引擎不报层」把整轮搜索打挂**）。"""
        fn = getattr(e, 'get_layer', None)
        if not callable(fn):
            return None
        try:
            return fn()
        except Exception:
            return None

    def _name(e):
        fn = getattr(e, 'get_name', None)
        if callable(fn):
            try:
                return str(fn())
            except Exception:
                pass
        return type(e).__name__

    layers = [_layer(e) for e in engines]
    known = [x for x in layers if x is not None]
    # 有任一高层（1/2）就是正常链路，不喊；
    # 有「不知道在哪层」的引擎时也**保守闭嘴** —— 宁可少说一句，
    # 不能把「不知道」说成「你在降级链上」。
    if not known or len(known) != len(layers) or min(known) < 3:
        return ''
    names = ', '.join(sorted(_name(e) for e in engines))
    return (f"⚠️ 本轮用的是**降级链**（Layer {min(known)}+：{names}）—— "
            "MCP / 学术直连层没就绪，覆盖面比配好 MCP 时窄；"
            "想要那部分资料就跑 setup-mcp.sh --core"
            "（无 bash/Windows：scripts/mcp_config_writer.py 逐条注册，见 SKILL.md §13.1）。")


def _report_relevance_spread(results, threshold) -> None:
    """报"留下来的这些到底有多切题"（v6.81）。

    **为什么要有这一段**：原有过滤只在「一条都没丢」时才告警。一旦丢了若干条，
    剩下的就被默认当成好的——但**被丢与被留不是同一件事**。实跑（2026-10-12，
    臂 1 指标维度）29 条落盘、其中 17 条 relevance < 50，控制台只说"丢弃 19 条"，
    对这 17 条一声不吭；Lead 读账本又只能看到 total，于是噪声就这么进了证据集。

    **刻意不改成「再过滤一遍」**：实测算过 relevance 排序本身也会把噪声排到前面
    （L-FAME 第 4/29，高于真正切题的 MultiHop-RAG 第 5），所以排序不可信时
    少报几条不等于报得准。这里只如实报数，判断留给 Lead——与本项目
    「提示不是门」一致。
    """
    rels = sorted(float(v) for v in
                  ((_craap_of_any(r) or {}).get('relevance') for r in (results or []))
                  if isinstance(v, (int, float)))
    if rels:
        mid = rels[len(rels) // 2]
        print(f"📐 相关性分布（留下的 {len(rels)} 条）：{rels[0]:.0f} ~ {rels[-1]:.0f}，"
              f"中位 {mid:.0f}", file=sys.stderr)
        below = sum(1 for v in rels if v < threshold)
        if below:
            print(f"⚠️ 其中 {below} 条仍低于 {threshold} —— 过滤只保证"
                  f"「高相关的够数」，不保证「留下的都切题」。读证据时优先看分布上半段。",
                  file=sys.stderr)
    capped = sum(1 for r in (results or []) if (_craap_of_any(r) or {}).get('relevance_capped'))
    if capped:
        print(f"ℹ️ {capped} 条相关性判定失效（封顶 0、grade=unrated）："
              f"那是判定器没听懂这个语料，**不是「评出来不相关」**，别当零分读。",
              file=sys.stderr)


def _report_anchor_hits(results, strict: bool = False) -> None:
    """报标题的主题锚词命中情况（v6.83）。

    **默认只报数，不过滤。** 锚词是字面命中，天花板是实测出来的：
    - `Review of: "GeAR: Generation Augmented Retrieval"`（书评、无实质内容）
      标题里 retrieval/augmented/generation 三个锚词全中，**仍是噪声**
    - `alibaba/zvec`（真·向量数据库，16099 star）标题里没有 "vector"，**会被误杀**

    收益也是实测的（211 条标注样本）：precision 78.8% → 95.3%，recall 只掉 1.0%。
    滤掉的 20 条里 17 条是真噪声，误杀 1 条。

    既然收益明确而误杀存在，那就按本项目一贯的做法——**提示不是门**：
    要它动行为得显式 `--strict-anchor`。

    v6.86 补了一条更要紧的行为：**命中率过低时必须显眼地说「表可能不覆盖你这个
    主题」**。留出集实测（207 条，锚词表定稿后才采）：

        F-金融（可转债定价）   0/52 命中 (0%)
        G-医学（肺癌 CT 筛查） 0/52 命中 (0%)
        H-法律（法条解释）     0/51 命中 (0%)
        I-RAG 对照            50/52 命中 (96%)   ← 对照组证明表本身没坏

    那三组 relevance>=50 的前 14 条逐条看过，**全部明显切题**
    （`Pricing Convertible Bonds…` rel=100、`Early Detection of Lung Cancer…`
    rel=100、`Statutory Interpretation…` rel=100），只是表里全是技术词。

    所以 v6.83 那句「不命中不等于不相关」太温和了：看到「52 条里 0 条命中」，
    用户需要立刻知道**不是检索没跑出东西，是判据不适用于这个主题**，
    否则会误以为源坏了。

    两条路径都要调（缓存命中那条会提前 return），所以抽成函数。
    """
    results = results or []
    if not results:
        return
    from score import CraapScorer as _CS
    miss = [r for r in results
            if not _CS.topic_anchor_hits(getattr(r, 'title', '') or '')]
    hit = len(results) - len(miss)
    ratio = hit / len(results)
    print(f"📎 主题锚词：{hit}/{len(results)} 条标题命中锚词", file=sys.stderr)

    if ratio < 0.25 and miss:
        # 命中率这么低，几乎不是「结果都不切题」，而是「这张表不覆盖你这个主题」。
        # 这条**加在**原有的未命中说明之上，不是替换它 —— 两层意思都要在，
        # 原句说的是「个别条目会漏」，这条说的是「整批都可能判据不适用」。
        print(f"   ⚠️ 命中率只有 {ratio * 100:.0f}%——**这张锚词表很可能不覆盖你这个"
              f"主题**。实测它在金融/医学/法律三个领域是 0/155（对照的 RAG 主题 "
              f"96%），所以低命中通常说明判据不适用，不是检索没跑出东西。"
              f"别把这当成「结果都不相关」，也别为此开 --strict-anchor："
              f"那会让这个主题全军覆没，一份报告都产不出。", file=sys.stderr)
    if miss:
        mode = "已过滤（--strict-anchor）" if strict else "仅提示，未过滤"
        print(f"   未命中的 {len(miss)} 条（{mode}）：泛词捞进来的跨领域结果最常见。"
              f"不命中不等于不相关——主题只在正文体现的条目也会落在这里。",
              file=sys.stderr)


def _output_results(data, args, plan=None, results=None, verification=None, reflections=None,
                    options=None, ledger=None):
    """输出结果（v6.0：options/ledger 透传到报告生成）"""
    format = args.format

    def emit(text: str):
        """文本产物一律认 -o：以前只有 html 认，`--format json -o x.json` 会静默不落盘。"""
        if args.output:
            _write_out(text, args.output)
            print(f'💾 {format} 输出已保存: {args.output}', file=sys.stderr)
        else:
            print(text)

    if format == 'json':
        emit(json.dumps(data, ensure_ascii=False, indent=2, default=str))
        return

    if format == 'csv':
        import csv
        import io
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator='\n')
        # v6.81：加 relevance / relevance_capped 两列。原先只有 total，而 total
        # 不是 relevance 的代理——拿它排"哪条最切题"会排错（实测两张名次 1/29 重合）。
        writer.writerow(['title', 'url', 'source', 'craap_total', 'craap_grade',
                         'relevance', 'relevance_capped', 'published_date'])
        for r in (results or data.get('results', [])):
            craap = r.craap_score if hasattr(r, 'craap_score') else r.get('craap_score', {}) or {}
            writer.writerow([
                r.title if hasattr(r, 'title') else r.get('title', ''),
                r.url if hasattr(r, 'url') else r.get('url', ''),
                r.source if hasattr(r, 'source') else r.get('source', ''),
                craap.get('total', '') if isinstance(craap, dict) else '',
                craap.get('grade', '') if isinstance(craap, dict) else '',
                craap.get('relevance', '') if isinstance(craap, dict) else '',
                craap.get('relevance_capped', '') if isinstance(craap, dict) else '',
                r.published_date if hasattr(r, 'published_date') else r.get('published_date', ''),
            ])
        emit(buf.getvalue())
        return

    if format == 'markdown':
        if plan and results:
            from report import ReportGenerator
            reporter = ReportGenerator()
            md = reporter.generate(plan, results, verification, reflections,
                                   format='markdown', ledger=ledger, options=options)
            emit(md)
        else:
            # 简单 markdown（无 plan 时）
            lines = [f"# {data['query']}\n"]
            for r in data.get('results', []):
                lines.append(f"## {r.get('title', '')}")
                lines.append(f"URL: {r.get('url', '')}")
                lines.append(f"来源: {r.get('source', '')}")
                craap = r.get('craap_score', {}) or {}
                if craap:
                    # v6.81：把 relevance 与 total 并列写出。只给 total 时，读的人
                    # 无法知道这条到底切不切题（total 把权威/时效掺了进来）。
                    lines.append(
                        f"CRAAP: {craap.get('total', 0)}/100 ({craap.get('grade', '-')})"
                        f"　相关性: {_rel_note(craap)}")
                lines.append(f"\n{r.get('content', '')}\n")
            emit('\n'.join(lines))
        return

    if format == 'html':
        if plan and results:
            # 完整 HTML 报告（含 Mermaid 图表、CRAAP 评分表；v6.0 含证据账本附录）
            from report import ReportGenerator
            reporter = ReportGenerator()
            html = reporter.generate(plan, results, verification, reflections,
                                     format='html', ledger=ledger, options=options)
        elif results:
            # 简单 HTML 报告（无 plan，仅展示搜索结果）
            html = _generate_simple_html(data, results, verification)
        else:
            html = "<html><body><h1>无数据</h1></body></html>"

        if args.output:
            _write_out(html, args.output)
            print(f"💾 HTML 报告已保存: {args.output}", file=sys.stderr)
        else:
            print(html)
        return

    # 默认 JSON
    emit(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def _generate_simple_html(data, results, verification=None):
    """生成简单 HTML 报告（无 MECE 计划时使用）"""
    import html as html_lib

    query = data.get('query', '')
    used_engines = data.get('used_engines', [])

    html_parts = [
        "<!DOCTYPE html>",
        "<html lang='zh-CN'>",
        "<head>",
        "<meta charset='UTF-8'>",
        f"<title>{html_lib.escape(query)} — 深度调研报告</title>",
        "<style>",
        "body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; "
        "max-width: 900px; margin: 0 auto; padding: 20px; line-height: 1.6; color: #333; }",
        "h1 { color: #2c3e50; border-bottom: 2px solid #3498db; padding-bottom: 10px; }",
        ".result { background: #f9f9f9; border-left: 4px solid #3498db; padding: 15px; margin: 15px 0; }",
        ".result h3 { margin-top: 0; color: #2c3e50; }",
        ".meta { color: #7f8c8d; font-size: 0.9em; margin-bottom: 10px; }",
        ".craap { display: inline-block; background: #e8f5e9; color: #2e7d32; "
        "padding: 2px 8px; border-radius: 3px; font-size: 0.85em; }",
        ".content { margin-top: 10px; }",
        ".engines { background: #fff3e0; padding: 10px; border-radius: 4px; margin: 20px 0; }",
        "</style>",
        "</head>",
        "<body>",
        f"<h1>🔍 {html_lib.escape(query)}</h1>",
        f"<div class='engines'>📊 使用引擎: {', '.join(used_engines)} | 结果数: {len(results)}</div>",
    ]

    if verification:
        verified = len(getattr(verification, 'verified_claims', []) or [])
        single = len(getattr(verification, 'single_source_claims', []) or [])
        contra = len(getattr(verification, 'contradictions', []) or [])
        html_parts.append(
            f"<div class='engines'>✓ 交叉验证: {verified} 已验证, {single} 单源, {contra} 矛盾</div>"
        )

    for i, r in enumerate(results, 1):
        title = getattr(r, 'title', '') or (r.get('title', '') if isinstance(r, dict) else '')
        url = getattr(r, 'url', '') or (r.get('url', '') if isinstance(r, dict) else '')
        source = getattr(r, 'source', '') or (r.get('source', '') if isinstance(r, dict) else '')
        content = getattr(r, 'content', '') or (r.get('content', '') if isinstance(r, dict) else '')
        craap = getattr(r, 'craap_score', None) or (r.get('craap_score', {}) if isinstance(r, dict) else {})
        craap_total = craap.get('total', 0) if isinstance(craap, dict) else 0
        craap_grade = craap.get('grade', '') if isinstance(craap, dict) else ''

        html_parts.append(f"<div class='result'>")
        html_parts.append(f"<h3>{i}. {html_lib.escape(title)}</h3>")
        html_parts.append(f"<div class='meta'>")
        html_parts.append(f"🔗 <a href='{html_lib.escape(url)}' target='_blank'>{html_lib.escape(url)}</a><br>")
        html_parts.append(f"📡 来源: {html_lib.escape(source)}")
        if craap_total:
            html_parts.append(f" | <span class='craap'>CRAAP: {craap_total}/100 ({craap_grade})</span>")
        html_parts.append(f"</div>")
        if content:
            # 截取前 500 字符避免过长
            display_content = content[:500] + ('...' if len(content) > 500 else '')
            html_parts.append(f"<div class='content'>{html_lib.escape(display_content)}</div>")
        html_parts.append(f"</div>")

    html_parts.extend([
        "<hr>",
        f"<p style='color:#999;font-size:0.85em;text-align:center;'>"
        f"Generated by Deep Research Ultra v{skill_version()} — {datetime.now().strftime('%Y-%m-%d %H:%M')}</p>",
        "</body>",
        "</html>",
    ])

    return '\n'.join(html_parts)


# ============================================================
# 主函数
# ============================================================

def main():
    parser = argparse.ArgumentParser(
        description=f'Deep Research Ultra v{skill_version()} — '
                    '深度调研工具（智能路由 + 学术直连 + 反爬虫升级）',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
四阶段工作流: Plan → Execute → Synthesize → Reflect
四层数据源: MCP + 学术直连 → Skill → 内置 → 降级（curl_cffi TLS 伪装）
能力: 智能路由(--auto-route) | 学术直连引擎(OpenAlex/S2/PubMed) | 反爬虫升级

示例:
  %(prog)s "深度调研 2025 年 AI Agent 框架"
  %(prog)s "最新 LLM 论文" --auto-route
  %(prog)s "RAG 开源实现" --route
  %(prog)s "FastAPI vs Django" --depth standard --format html
  %(prog)s "大语言模型微调" --depth deep --reflect-rounds 3
  %(prog)s "RAG 最佳实践" --plan-only
  %(prog)s --mcp-check
  %(prog)s --list

v3 兼容（自动降级到 Layer 4）:
  %(prog)s "AI" --sources baidu,bing,duckduckgo --format markdown

详细文档: SKILL.md（十四节签名表 + Phase 0-6 工作流）
        """
    )

    # 位置参数
    parser.add_argument('query', nargs='?', default='',
                        help='调研主题或搜索关键词')

    # 深度与策略
    parser.add_argument('--depth', '-d', default='standard',
                        choices=['quick', 'standard', 'deep', 'extreme'],
                        help='调研深度（quick=2-3子问题, standard=4-6, deep=7-10, extreme=10+）')
    # v6.0：努力程度分级（映射 depth + breadth 上限）
    parser.add_argument('--effort', default=None,
                        choices=['quick', 'standard', 'deep', 'exhaustive'],
                        help='努力程度（quick=1轮检索跳过专家团 ... exhaustive=red-team对抗评审）')
    parser.add_argument('--breadth', type=int, default=0,
                        help='并行子主题数（0=随 effort 自动；供主 Agent 并行派发参考）')
    parser.add_argument('--auto-claim', action='store_true',
                        help='把每条搜索结果的标题自动写成一条 claim（默认关闭：标题是'
                             '别人页面的标题而不是本调研的论断，会灌进 5 星空仓库与广告'
                             '噪声并虚高覆盖率；只在需要旧版逐条落 claim 的行为时用）')
    parser.add_argument('--ledger', default=None,
                        help='证据账本目录（.research/session/ledger），搜索结果落盘并用于反思/报告')
    parser.add_argument('--perspectives', default=None,
                        help='专家团视角，逗号分隔（如 domain_expert,skeptic,practitioner；"0" 关闭）')
    parser.add_argument('--reflect-rounds', type=int, default=1,
                        help='反思循环轮数（0=禁用, 1=默认, 3=深度模式）')
    parser.add_argument('--goal', help='用户的真实用途与期望结论形态（例：要在 2026 招生季前选定报志愿用的备考系统，''读完能直接说出选哪个）。写不出具体用途说明意图没问清——先问用户，别编一个。')
    parser.add_argument('--dimensions', help='调研维度，逗号分隔（如：性能,生态,案例）')
    parser.add_argument('--time-range', help='时间范围（如：2024-2025, 近1年）')
    parser.add_argument('--language', help='查询语言（auto/zh/en）')
    parser.add_argument('--region', help='查询区域（cn/global）')

    # 数据源
    parser.add_argument('--sources', '-s',
                        help='指定数据源，逗号分隔（v3 引擎名自动映射到 Layer 4）；'
                             '未指定时回退读环境变量 DRUX_RETRIEVER（逗号分隔，同格式）——'
                             '子 Agent 不带 CLI 参数也能继承 Lead 的引擎选择')
    parser.add_argument('--source-query', action='append', metavar='引擎名=查询词',
                        help='给指定引擎换检索词，可重复；未点名的引擎仍用主题查询。'
                             '英文学术库（arxiv/openalex/semantic-scholar）给英文词，'
                             '国内平台（baidu-xueshu/sogou-weixin）给中文词——'
                             '相关性打分按字面词覆盖算，跨语言必然判成噪声')
    parser.add_argument('--facet', default='',
                        help='X-D18 分类型查询标记（fact/data/counter/evaluation/fresh/primary）'
                             '——进缓存 key 使不同 facet 不串缓存，子 Agent 分片 scope 标注用')
    parser.add_argument('--all', '-a', action='store_true',
                        help='搜索所有可用引擎（聚合模式）')
    parser.add_argument('--no-plan', action='store_true',
                        help='跳过 MECE 计划生成（快速搜索模式）')
    parser.add_argument('--auto-route', action='store_true',
                        help='智能路由：自动根据查询意图选择引擎链（学术→论文引擎，开源→GitHub，理论+联网+实际）')
    parser.add_argument('--route', action='store_true',
                        help='仅展示路由分析结果（不执行搜索）')

    # 输出
    parser.add_argument('--format', '-f', default='html',
                        choices=['html', 'markdown', 'json', 'csv'],
                        help='输出格式（v4 默认 html，含 Mermaid 图表）')
    parser.add_argument('--output', '-o',
                        help='输出文件路径（html 格式推荐）')
    parser.add_argument('--limit', '-n', type=int, default=10,
                        help='每个引擎最大结果数')
    # v6.118（X-D16 编排层断链收口）：引擎层早已支持的关键检索参数，此前在
    # 编排层收不到值（调用点只传 max_results）——search_depth 形同虚设；
    # time_range 复用已有 --time-range（v6.55），本轮起也透传到引擎层。
    parser.add_argument('--search-depth', choices=['basic', 'advanced'],
                        default='basic',
                        help='Tavily 类引擎检索深度（advanced 更深入，多消耗配额）')


    # 评分
    parser.add_argument('--min-score', type=float, default=0,
                        help='最低 CRAAP 总分（0-100），低于此分过滤')
    parser.add_argument('--min-relevance', type=float, default=50,
                        help='最低 CRAAP 相关性分（0-100），高相关结果够数时丢弃低相关结果；0=关闭')
    parser.add_argument('--strict-anchor', action='store_true',
                        help='再加一道主题锚词过滤（标题须命中锚词表）。'
                             '实测 211 条标注样本 precision 84%%→95%%、recall 只掉 2%%；'
                             '默认关闭，只报数——它有实测天花板（书评类标题三个锚词全中仍是噪声，'
                             '而 alibaba/zvec 这种真·向量数据库标题里没有 vector 会被误杀）')
    parser.add_argument('--llm-score', action='store_true',
                        help='启用 LLM 语义评分（更准确，消耗 token）')

    # 缓存
    parser.add_argument('--no-cache', action='store_true',
                        help='禁用缓存')
    # v6.124（跨轮缓存）：同主题跨轮调研可延长缓存 TTL 省钱——
    # 搜索结果 7 天内通常不会变（除非跟踪实时事件）
    parser.add_argument('--cache-ttl', type=int, default=1, metavar='HOURS',
                        help='缓存生存时间（小时），默认 1；同主题跨轮调研可设 168（7 天）省钱——'
                             '搜索结果一周内通常不变（X-D18 同主题跨轮复用）')

    # 工具命令
    parser.add_argument('--mcp-check', action='store_true',
                        help='MCP 健康检查')
    parser.add_argument('--probe', action='store_true',
                        help='引擎功能自检：真实发探针查询，验证引擎今天是否出得来数据')
    parser.add_argument('--probe-gap', type=float, default=None,
                        help='同族引擎（同上游）之间的间隔秒数，默认 3；设 0 关掉。'
                             '共用一个上游时背靠背连发会互相限流（实测 S2 族双双 429）')
    parser.add_argument('--probe-query', default=None,
                        help='覆盖探针查询词（默认按引擎定制，见 probe.py 的 PROBE_QUERIES）')
    parser.add_argument('--theme-query', action='append', default=None, metavar='查询词',
                        help='主题级预演：把 Lead 本维度真要派出去的查询词逐条打一次（可重复），'
                             '须配 --sources；区分"引擎活着"与"对本主题到得到数据"')
    parser.add_argument('--allow-degraded', action='store_true',
                        help='--probe 环境闸门不足时仍放行（默认退出码 3 停住，先配环境再调研）')
    # v6.1: 环境分级门控
    parser.add_argument('--env-check', action='store_true',
                        help='环境分级验证（minimal/opensource/academic/full）')
    parser.add_argument('--env-profile', default='full',
                        choices=['minimal', 'opensource', 'academic', 'full'],
                        help='环境验证 profile（默认 full）')
    parser.add_argument('--no-net', action='store_true',
                        help='跳过网络连通性探测（--env-check 用）')
    parser.add_argument('--list', '-l', action='store_true',
                        help='列出所有引擎（四层架构）')
    parser.add_argument('--plan-only', action='store_true',
                        help='仅生成 MECE 计划，不执行搜索')
    # v6.128（X-D18 派单命令自动化）：导出每个子问题的 facets 命令清单为 JSON
    parser.add_argument('--export-commands', action='store_true',
                        help='导出每个子问题的分类型查询命令清单为 JSON 文件（与 --plan-only 联用）')
    parser.add_argument('--proxy', help='HTTP 代理地址')

    args = parser.parse_args()
    # v6.57 P0：DRUX_RETRIEVER 环境变量作为 --sources 的回退默认值——
    # 子 Agent 不带 CLI 参数也能继承 Lead 的引擎选择（GPT-Researcher 的
    # RETRIEVER=tavily,arxiv 模式对齐，见对比报告 v6.54 P0 建议）
    if not args.sources:
        args.sources = os.environ.get('DRUX_RETRIEVER', '').strip() or None

    # 设置代理
    if args.proxy:
        os.environ['HTTP_PROXY'] = args.proxy
        os.environ['HTTPS_PROXY'] = args.proxy
        print(f"🌐 使用代理: {args.proxy}", file=sys.stderr)

    # 构建引擎注册表
    registry = build_registry()

    # 命令分发
    if args.mcp_check:
        cmd_mcp_check(registry)
        return

    if args.env_check:
        cmd_env_check(args)
        return

    if args.probe or args.theme_query:
        cmd_probe(registry, args)
        return

    if args.list:
        cmd_list(registry)
        return

    if args.route:
        if not args.query:
            print("❌ --route 需要指定查询", file=sys.stderr)
            sys.exit(1)
        cmd_route(args, registry)
        return

    if args.plan_only:
        if not args.query:
            print("❌ --plan-only 需要指定调研主题", file=sys.stderr)
            sys.exit(1)
        cmd_plan_only(args, registry)
        return

    if not args.query:
        parser.print_help()
        return

    # 默认：执行搜索
    cmd_search(args, registry)


if __name__ == '__main__':
    from console import force_utf8
    force_utf8()
    main()
