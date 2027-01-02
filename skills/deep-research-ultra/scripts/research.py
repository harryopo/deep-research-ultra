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
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict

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


# v6.141：当前进程正在用的运行账。只由 cmd_search 写入、只由 main() 的中断兜底读取。
_ACTIVE_RUN_STATE = None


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
        BingHasdataMcpEngine,  # v6.158.33：Bing MCP（HasData）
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
        Crawl4aiEngine, GiteeEngine, ModelScopeEngine,  # v6.1：国内开源平台
        EpoOpsEngine,  # v6.158.28：专利检索（EPO OPS）
        YuanbaoSearchEngine,  # v6.158.31：元宝搜索（腾讯云 WSA）
        DuckDuckGoEngine, BaiduHtmlEngine, BingHtmlEngine,
        BingAcademicHtmlEngine, SearXNGEngine,
    )

    registry = EngineRegistry()
    engine_classes = [
        # Layer 1: MCP 服务器
        TavilyMcpEngine, FirecrawlMcpEngine, OpenWebsearchMcpEngine,
        BingHasdataMcpEngine,  # v6.158.33：Bing MCP（HasData，月度限额免费）
        ArxivMcpEngine, PaperSearchMcpEngine,
        # Layer 1: 学术直连引擎（v5.0 新增，无需 MCP，直连免费 API）
        OpenAlexEngine, SemanticScholarEngine, PubmedEngine,
        # Layer 1: Europe PMC（v6.41 新增：唯一能给开放获取全文直链的学术源）
        EuropePmcEngine,
        # Layer 1: Crossref（v6.42 新增：DOI 注册方，带出版方落地页与引用数）
        CrossrefEngine,
        # Layer 1: 学术全文+引用图谱（v5.1 新增）
        ArxivFulltextEngine, UnpaywallEngine, CitationGraphEngine,
        # Layer 1: 专利检索（v6.158.28 新增：EPO OPS 官方免费 API，需 key）
        EpoOpsEngine,
        # Layer 1: 元宝搜索（v6.158.31 新增：腾讯云 WSA 全网搜索，需 TENCENTCLOUD_WSA_APIKEY）
        YuanbaoSearchEngine,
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
        # v6.145：bing-academic 单列——它尊重整条查询，是本机唯一能连续打的免 key 通道
        DuckDuckGoEngine, BingAcademicHtmlEngine,
        BaiduHtmlEngine, BingHtmlEngine, SearXNGEngine,
    ]
    for cls in engine_classes:
        try:
            registry.register(cls())
        except Exception as e:
            print(f"[WARN] 引擎 {cls.__name__} 注册失败: {e}", file=sys.stderr)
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
        print("[WARN] 未注册任何 MCP 引擎")
        return

    available_count = 0
    for engine in mcp_engines:
        m = engine.metadata
        if not engine.is_available():
            missing = [k for k in m.config_keys if not os.environ.get(k)]
            reason = f"缺少环境变量: {', '.join(missing)}" if missing \
                else "配置文件里没有这个 server，或 command 不可执行"
            print(f"  [FAIL] 未配置    {m.name:<20} {reason}")
            continue
        client = getattr(engine, '_client', None)
        tools = client.list_tools(timeout=MCP_PROBE_BUDGET) if client else []
        if tools:
            available_count += 1
            print(f"  [OK] 已连接    {m.name:<20} {len(tools)} 个工具")
        else:
            reason = str(getattr(client, 'last_error', '') or '握手无响应')
            print(f"  [FAIL] 连不上    {m.name:<20} {reason}")

    print()
    print(f"总计: {available_count}/{len(mcp_engines)} 个 MCP 真连得通")

    if available_count == 0:
        print()
        print("[HINT] 建议运行一键配置脚本（免费 MCP）：")
        print("   bash scripts/setup-mcp.sh --core")
        print("   无 bash/Windows：python scripts/mcp_config_writer.py --out ./.mcp.json 逐条注册（§13.1）")
        print("   首次跑要下载包，配好后先 --mcp-check 预热再 --probe")
    elif available_count < len(mcp_engines):
        print()
        print("[HINT] 如需解锁全部 MCP，运行：")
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
        print(f"[FAIL] 未知 profile: {profile}（可选: {', '.join(PROFILES)}）", file=sys.stderr)
        sys.exit(2)

    include_net = not getattr(args, 'no_net', False)
    print("=" * 60)
    print(f"Deep Research Ultra — 环境验证（profile: {profile}）")
    print("=" * 60)
    report = run_env_check(profile, include_net=include_net)
    print(format_report(report, verbose=False))

    if not report.ready:
        print()
        print("[HINT] 尚未就绪：请先完成上述缺失项配置，再重跑 --env-check 验证通过后开始调研。")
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
    print(f"[PLAN] 查询: {args.query}")
    print(f"[TAG]  类型: {decision.query_type}（{type_label}）")
    if decision.secondary_types:
        secondary_labels = [type_labels.get(t, t) for t in decision.secondary_types]
        print(f"     次要类型: {', '.join(secondary_labels)}")
    print(f"[STATS] 置信度: {decision.confidence:.0%}")
    print(f"[TIME] 时间敏感度: {decision.time_sensitivity}")
    print(f"[ORG] 权威性需求: {decision.authority_need}")
    print()

    # 多语言变体
    if decision.query_variants:
        print("[GLOBAL] 多语言查询变体:")
        for v in decision.query_variants:
            print(f"   [{v.get('lang', '?')}] {v.get('q', '')}")
        print()

    # 推荐引擎链
    print("[LINK] 推荐引擎链（按优先级）:")
    from probe import agent_invoked
    # [OK]/[FAIL] 只回答"要不要先配 key、配齐了没有"（只看 env，可复现）。
    # 判据与 --list 共用 v6.16.2 定下的那条：拿 is_available() 的实时探测打这个标记，
    # 会把"此刻探测超时"印成 [FAIL]，Lead 读成"这源坏了"就从 --sources 里划掉
    configured_names = {e.get_name() for e in registry.get_configured()}
    # skill 封装与宿主内置的 is_available() 恒 True，但脚本层 search() 恒返 None：
    # 光看可用性会给它们打 [OK]，照建议命令跑就是白跑一路（实测 oss-finder 排第一）。
    agent_only = {e.get_name() for e in registry.get_all() if agent_invoked(e)}
    for i, eng_name in enumerate(decision.engine_chain, 1):
        if eng_name in agent_only:
            status = "[AGENT]"
        else:
            status = "[OK]" if eng_name in configured_names else "[FAIL]"
        engine = registry.get(eng_name)
        desc = engine.metadata.description[:50] if engine else "(未注册)"
        print(f"   {i}. {status} {eng_name:<20} {desc}")
    if agent_only & set(decision.engine_chain):
        print("   [AGENT] ＝数据只有 Agent 亲自调用对应工具才拿得到，"
              "research.py（脚本层）跑它必返 0 条")
    print("   [INFO] [OK]/[FAIL] ＝配置就绪与否，不代表此刻出得出数据；后者用 --probe 实测")
    print()

    # 断路器过滤后的可用引擎链
    filtered = router.filter_engines_by_breaker(decision.engine_chain)
    removed = set(decision.engine_chain) - set(filtered)
    if removed:
        print(f"[BREAKER] 断路器过滤: {', '.join(removed)}（暂时不可用，已跳过）")
        print()

    # 路由推理
    if decision.reasoning:
        print("[NOTE] 路由推理:")
        print(f"   {decision.reasoning}")
        print()

    runnable = [n for n in filtered if n not in agent_only and n in configured_names]
    print("[HINT] 使用以下命令执行调研:")
    if runnable:
        print(f"   python research.py \"{args.query}\" --sources {','.join(runnable[:5])}")
    else:
        print("   （没有可写进 --sources 的引擎：先按上面的 [FAIL] 把配置补齐，再重跑 --route）")
    print("   或直接运行（自动路由）:")
    print(f"   python research.py \"{args.query}\" --auto-route")
    dropped = sorted(agent_only & set(filtered))
    if dropped:
        print(f"   [AGENT] {', '.join(dropped)} 不写进 --sources：脚本层取不到，"
              f"要由 Lead/子 Agent 直接调用对应 skill 或内置工具")
    # 同一条回执不能自相矛盾：上面刚给某个引擎打了 [FAIL]（配置没就绪），
    # 下面就不能再把它写进建议命令——实测 --route "什么是 RAG" 就是这样把 tavily
    # 推荐给没配 TAVILY_API_KEY 的人，照抄的人第一步就打在一条死通道上。
    unconfigured = sorted(set(filtered) - configured_names - agent_only)
    if unconfigured:
        print(f"   [ERROR] {', '.join(unconfigured)} 未写进 --sources：配置没就绪（见上面的 [FAIL]），"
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
            status = "[OK]" if engine.is_configured() else "[FAIL]"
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
    all_layers = {layer: sum(1 for e in all_engines if e.get_layer() == layer)
                  for layer in (1, 2, 3, 4)}
    layers = summary['configured_by_layer']
    def _fmt(d):
        return '  '.join(f"L{layer}: {d.get(layer, 0)}" for layer in (1, 2, 3, 4))
    print(f"  全量分层      {_fmt(all_layers)}")
    print(f"  配置就绪分层  {_fmt(layers)}")
    print()
    print("[INFO] [OK] ＝配置就绪（免配置，或所需 key 已给），与本机能连上吗无关；"
          "某源此刻出不出数据请用 --probe 实测")
    print("[INFO] 两行分层口径不同：「全量」＝注册表里有的（与 SKILL.md §四 结构图同源），"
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

    --probe 用的是登记死的通用词，它 [OK] 只说明引擎今天活着。实测探针 [OK] 的
    arxiv-fulltext 对每一条真实查询都 HTTP 406 —— 于是"指定引擎没结果"被读成
    "这个主题没资料"。本命令在派单前先量一次到得到数据吗，并拒绝把 0 命中当结论。
    """
    from probe import THEME_USABLE, format_theme_rows, theme_probe

    if not args.sources:
        print("[FAIL] 主题预演必须配 --sources：它按实际查询词逐条打真请求，"
              "不限引擎范围＝全部源×全部词，白烧额度", file=sys.stderr)
        print('   用法：research.py --probe --sources arxiv-fulltext,github-code-search '
              '--theme-query "本维度要用的查询词"（可重复给多条）', file=sys.stderr)
        sys.exit(2)

    queries = [q.strip() for q in args.theme_query if q and q.strip()]
    if not queries:
        print("[FAIL] --theme-query 给了空值：要预演的是 Lead 真正要派出去的那句查询",
              file=sys.stderr)
        sys.exit(2)

    wanted = {s.strip() for s in args.sources.split(',') if s.strip()}
    engines = [e for e in registry.get_all() if e.get_name() in wanted]
    unknown = sorted(wanted - {e.get_name() for e in engines})
    if unknown:
        print(f"[FAIL] --sources 里有引擎不存在：{', '.join(unknown)}"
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
        print(f"[OK] 可派单：{len(usable)}/{len(rows)} 个引擎对本主题到得了数据"
              f"（{'、'.join(r['engine'] for r in usable)}）")
        return
    print("[ERROR] 没有任何引擎对本主题到得了数据 —— 这不等于主题没资料：")
    print("   · 先换查询词形态（整句长查询拆成 2-3 个短词组／分类式查询）重跑预演")
    print("   · 或补同层替代源（--list --caps academic,fulltext 看候选）")
    print("   · 仍要开跑时：报告里写明本主题仅由哪几个源支撑，0 命中不得写成\"无相关文献\"")
    sys.exit(4)


def cmd_probe(registry, args):
    """引擎功能自检 + 环境充分性硬门（Phase 0）。

    --list 的 [OK] 只代表配置就绪；本命令才代表"这个引擎今天真的能用"。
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

    marks = {STATUS_OK: '[OK]', STATUS_EMPTY: '[WARN]', STATUS_FAILED: '[FAIL]',
             STATUS_SKIPPED: '[SKIP] ', STATUS_AGENT_ONLY: '[AGENT]'}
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
          f" ｜ [AGENT] 需 Agent 调用 {counts.get(STATUS_AGENT_ONLY, 0)}")

    # v6.158.25：Agent 侧引擎（skill 封装 / 宿主内置）也要在启动前查一遍「装没装」。
    # 旧版 --probe 只列脚本层能探的那批，--plan-only 又把被摘掉的 skill 引擎统称
    # 「配置没就绪」——实测 6 个 skill 全装在 ~/.agents/skills（其它 agent 共享目录）
    # 却被误报成没装。这里只念磁盘事实（skill_install_path 找到 SKILL.md 才算装）。
    from probe import agent_engine_inventory
    from engines.base import missing_required_config
    _inv = agent_engine_inventory(registry.get_all())
    if _inv:
        print("-" * 72)
        print("[AGENT] Agent 侧引擎（脚本层探不到；这里只查「装没装」，不等于「今天能出数据」）：")
        for _row in _inv:
            if _row['kind'] == 'skill':
                _mark = '[OK]' if _row['installed'] else '[FAIL]'
                print(f"  {_mark} {_row['engine']:<16} {_row['note']}")
            else:
                print(f"  [AGENT] {_row['engine']:<16} {_row['note']}")
    _inv_names = {r['engine'] for r in _inv}
    _probeable_names = {e.get_name() for e in probeable_engines(registry.get_all())}
    for _e in registry.get_all():
        if _e.get_name() in _probeable_names or _e.get_name() in _inv_names:
            continue
        _miss = missing_required_config(_e.metadata)
        _why = (f"未配置：缺 {'、'.join(_miss)}" if _miss
                else '未进探针（非搜索类或未登记探针）')
        print(f"  [SKIP]  {_e.get_name():<16} {_why}")
    judged = [r for r in reports
              if r['status'] not in (STATUS_AGENT_ONLY, STATUS_SKIPPED)]
    if not counts.get(STATUS_OK) and not judged:
        # --sources 只点了脚本层取不到数据的引擎：这是"看不见"，不是"坏了"。
        # 判成 rc=1「不要开始调研」会把一轮正常调研拦停在假红上（实测）。
        print("[AGENT] 这一轮点的引擎都得由 Agent 亲自调工具才有数据，脚本层探不了它们。")
        print("   别据此说引擎坏了，也别用 --probe 判它们；要探的是脚本层那批源。")
        return
    if not counts.get(STATUS_OK):
        print("[FAIL] 没有任何引擎通过功能自检 —— 不要开始调研，先按上面的缺项修环境", file=sys.stderr)
        sys.exit(1)

    gate = source_gate(reports)
    if scoped:
        print("[INFO] 局部自检（--sources 指定了引擎范围）：只验证这几个引擎出不出数据，"
              "不判定全局环境充分性")
        for line in gate['guidance']:
            print(f"  · {line}")
        return

    print("-" * 72)
    print(f"[STATUS] 环境闸门：真出数据 {len(gate['available'])} 个"
          f" ｜ 覆盖层 {gate['layers']}"
          f" ｜ 一手通道 {gate['primary_channels'] or '无'}")
    if gate['ok']:
        print("[OK] 环境可开工")
        if gate['guidance']:
            print(f"[WARN] 有 {len(gate['guidance'])} 个源没配好。先与用户确认"
                  f"「现在配 / 就这样开跑」，不要默认降级：")
            for line in gate['guidance']:
                print(f"  · {line}")
        return

    if getattr(args, 'allow_degraded', False):
        print(f"[WARN] 环境不足 —— 已按 --allow-degraded 放行：{'；'.join(gate['blockers'])}")
        print("   报告里必须写明数据源受限，未验证的结论不得当作定论")
        return

    print("[ERROR] 环境不足 —— 停下，先配置再调研：")
    for b in gate['blockers']:
        print(f"   · {b}")
    if gate['guidance']:
        print("[PLAN] 怎么配（配好后重跑 --probe，直到闸门放行）：")
        for line in gate['guidance']:
            print(f"   - {line}")
    print("→ 把这些缺项转述给用户，等他配好环境再开跑（退出码 3）；"
          "确需带缺口调研时由用户显式加 --allow-degraded")
    sys.exit(3)


# ============================================================
# 命令：--plan-only
# ============================================================

def _explain_dropped(registry, dropped):
    """逐条说清「为什么被摘掉」——别再一句「配置没就绪」把 skill 已装/缺 key 混成同一个。

    v6.158.25：实测 --plan-only 把 context7/oss-finder/sciverse（已装在
    ~/.agents/skills、只是脚本层派不了）与 tavily（真缺 TAVILY_API_KEY）统称
    「这些引擎配置没就绪」。两种原因要分开说，且 skill 引擎要先查磁盘再下结论。
    """
    from engines.base import missing_required_config
    from probe import agent_invoked as _agent_invoked
    lines = []
    for name in dropped:
        eng = registry.get(name)
        if eng is None:
            lines.append(f'      - {name}: 不在注册表里')
            continue
        mod = type(eng).__module__ or ''
        if _agent_invoked(eng):
            if 'skill_engines' in mod:
                try:
                    from engines.skill_engines import skill_install_path
                    path = skill_install_path(name)
                except Exception:
                    path = None
                if path:
                    lines.append(f'      - {name}: skill 已安装（{path}）→ 只能由 Agent 亲自调用，脚本派不了')
                else:
                    lines.append(f'      - {name}: skill 未安装（.agents/.claude/.trae-cn/.qoder 等 skill 目录都没找到）→ 装好才能由 Agent 亲自调用')
            else:
                lines.append(f'      - {name}: 宿主内置工具（脚本层探不到）→ 只能由 Agent 亲自调用')
            continue
        miss = missing_required_config(eng.metadata)
        if miss:
            lines.append(f'      - {name}: 缺配置 {"、".join(miss)}（跑 --probe 看申请指引）')
        else:
            lines.append(f'      - {name}: 脚本侧目前不可用（--probe 有具体原因）')
    return lines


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
        print(f"   [ERROR] 计划里已摘掉 {len(dropped)} 个脚本侧不能直接派发的数据源："
              f"{', '.join(dropped)}（脚本派单 ≠ Agent 亲自调，原因逐条看）",
              file=sys.stderr)
        for _ln in _explain_dropped(registry, dropped):
            print(_ln, file=sys.stderr)
    if emptied:
        print(f"   [WARN] 摘完之后没有数据源剩下的子问题：{', '.join(emptied)}——"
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
    # v6.159.0：把规划依据摊开——语言/识别模板/置信度/抽取实体/是否要求补 --dimensions
    _meta = plan.planning_meta or {}
    if _meta:
        print(f"语言: {_meta.get('language', plan.language or '(未知)')}")
        _tpl = _meta.get('detected_template') or '(未识别)'
        print(f"识别模板: {_tpl}（置信度: {_meta.get('template_confidence', 'low')}）")
        _ents = _meta.get('detected_entities') or []
        print(f"抽取实体: {', '.join(_ents) if _ents else '(无)'}")
        if _meta.get('needs_lead_dimensions'):
            print("  [WARN] 未识别调研类型（低置信），当前维度只是通用兜底骨架："
                  "请 Lead 用 --dimensions 显式指定维度后再派单")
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
    print(f"  是否满足 MECE: {'[OK] 是' if validation.get('is_mece') else '[WARN] 否'}")
    print(f"  重叠度评分: {validation.get('overlap_score', 0):.2f}")
    _cov_note = '结构代理：子节点数 3–7 的父节点占比，非语义覆盖' if validation.get('coverage_meaningful', True) else '结构代理；骨架计划无子节点，1.00 只是默认值，不代表覆盖'
    print(f"  覆盖度评分: {validation.get('coverage_score', 0):.2f}（{_cov_note}）")
    if validation.get('coverage_definition'):
        print(f"  覆盖度口径: {validation['coverage_definition']}")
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
    print("[PLAN] 待确认清单（计划确认门）：")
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
            print("       [PLAN] 可执行命令（Lead 复制到派单任务书，子 Agent 逐条执行）：")
            for f in leaf.query_facets:
                engs = 'duckduckgo,baidu-serp'  # 默认推荐引擎；Lead 按维度替换
                print(f'       python "${{SKILL_DIR}}/scripts/research.py" "{f["query"]}"'
                      f' --no-cache --format json --no-plan'
                      f' --sources {engs} --facet {f["facet"]}'
                      f' --source-query "duckduckgo={f["query"]}"'
                      f' --source-query "baidu-serp={f["query"]}"')
    if plan.dropped_dimensions:
        # 丢弃告警原先只在 stderr：Lead 只看 stdout（或 `| tail`）就会以为维度齐了
        print(f"  [WARN] 被档位上限丢弃的维度（{len(plan.dropped_dimensions)} 个）："
              f"{'、'.join(plan.dropped_dimensions)} —— 需要它们就提高 --effort/--depth")
    print("  提示: 可增删子问题、调整 --depth/--effort/--breadth/--perspectives，批准后再执行搜索。")

    # v6.144：计划定稿这一步最该看见盲区——批准之后再去想"是不是漏了一个面"
    # 就晚了（那正是"挖完又要再问几次"的来源）。这里只报告，不改计划。
    try:
        import discovery as _disc
        _sc = _disc.discover(plan)
        _props = _sc.get('proposals') or []
        if _props:
            print(f"[ROUTE] 盲区扫描（清单内 {len(_props)} 个面没问过，要查就加进计划）：")
            for _p in _props:
                print(f"   · {_p['question']}  （查：{_p['query']}）")
        else:
            print("[ROUTE] 盲区扫描：清单八项都有着落")
    except Exception as _exc:
        print(f"   [WARN] 盲区扫描跳过：{type(_exc).__name__}: {_exc}")

    # 保存计划（v6.62：先补父目录，--plan-only -o 到不存在的目录不再崩）
    _plan_confirm = getattr(args, 'plan_confirm', None)
    if _plan_confirm:
        plan.record_confirmation(_plan_confirm,
                                 notes=getattr(args, 'plan_confirm_notes', '') or '')
        if not args.output:
            print('[WARN] --plan-confirm 需要配合 --output 才会落盘（本次仅内存中标记）',
                  file=sys.stderr)
    if args.output:
        p = Path(args.output)
        if p.parent and not p.parent.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
        plan.save(args.output)
        print(f"[PACKAGE] 计划已保存到: {args.output}")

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
                    if len(f['query']) > (80 if getattr(plan, 'language', 'zh') == 'en' else 28):
                        long_warned += 1
                        print(f"[WARN] 查询词过长（{len(f['query'])} 字 > {80 if getattr(plan, 'language', 'zh') == 'en' else 28}）："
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
                    if len(f['query']) > (80 if getattr(plan, 'language', 'zh') == 'en' else 28):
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
        print(f"[DONE] 派单命令清单已导出: {cmds_path}")
        if long_warned:
            print(f"[WARN] 共 {long_warned} 条查询词超长（已附 refined 机械精炼形态）——"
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
            # v6.158.3：账本那一路也要吃到正文。v6.148 抓回的 body_text 之前只喂了
            # 判定与归属（score 的 body_text or content、attribution._result_text），
            # 落账这一步却没带 —— add_source 不传 content 就没有 content_head，
            # 账本里的来源在 provenance / evidence_grade 眼里只剩「按出版者推」。
            # 抓不到正文就空着，不拿引擎给的摘要冒充正文。
            body = ((getattr(r, 'body_text', '')
                     or (r.get('body_text', '') if isinstance(r, dict) else '')) or '')
            # v6.158.7：页面自报的转载出处（v6.158.6 从页面骨架里取回的元数据）也落账 ——
            # 账本一路的 provenance 才能判 syndicated（容器把页头「来源：X」削掉了）。
            decl = ((getattr(r, 'declared_origin', '')
                     or (r.get('declared_origin', '') if isinstance(r, dict) else '')) or '')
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
                note='auto: from search results (status by cross-verification)',
                verified_via='search_auto_cross_verified')
            if url:
                ledger.add_source(
                    claim['id'], str(url), str(title),
                    tier=craap.get('tier') if craap else None,
                    craap_score=craap.get('total') if craap else None,
                    content=str(body),
                    declared_origin=str(decl))
            written['claims'] += 1
        except Exception as e:
            print(f"[WARN] 账本写入失败: {e}", file=sys.stderr)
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
            print(f"[WARN] --source-query 写法应为 引擎名=查询词，已忽略：{it!r}",
                  file=sys.stderr)
            continue
        name, q = it.split('=', 1)
        name, q = name.strip(), q.strip()
        if not name or not q:
            print(f"[WARN] --source-query 引擎名或查询词为空，已忽略：{it!r}", file=sys.stderr)
            continue
        if lead_fold and ' '.join(q.split()) == lead_fold:
            print(f"[INFO] --source-query {name} 的查询词与主查询相同，已忽略"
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


def _domain_kwargs(engine, args, unsupported=None):
    """域名黑白名单 → 引擎 kwargs。**只传给声明了 domain_filter 的源**。

    v6.141 W5。不支持的源必须被记进 `unsupported`（由调用方汇总打一条提示），
    不许静默忽略：用户给了 `--include-domain arxiv.org` 却什么也没发生，他会以为
    结果是"只在 arxiv 里搜过"的——这类"限定看起来生效了"的误读，比报错贵得多。
    """
    inc = list(getattr(args, 'include_domain', None) or [])
    exc = list(getattr(args, 'exclude_domain', None) or [])
    if not inc and not exc:
        return {}
    try:
        supported = engine.has_capability('domain_filter')
    except Exception:
        supported = False
    if not supported:
        if unsupported is not None:
            try:
                unsupported.add(engine.get_name())
            except Exception:
                pass
        return {}
    kw = {}
    if inc:
        kw['include_domains'] = inc
    if exc:
        kw['exclude_domains'] = exc
    return kw


def _drill_rounds(args, plan, ledger, chain, all_results, rs, domain_unsupported,
                  breaker_ok=None, breaker_record=None):
    """v6.142：按账本真值找缺口，定向补查询，最多 `--drill N` 轮。

    返回值结构由 `drill.payload` 给定（也是 gaps.json 的内容）；`--drill 0`
    时**根本不进这个函数**，输出与改动前逐字节一致。

    两条硬边界，写在这里防止后来人放宽：
    1. 没有 `--ledger` 直接退出 2——没有账本就没有缺口判据，"我觉得还缺"不是判据。
    2. 没有 `--auto-claim` 也退出 2——账本里没有 claim 时，B/C 两类缺口判不出来、
       A 类永远关不上（叶子永远"无 claim"），于是每一轮都在重打同一批发散查询
       并把"补不动"报成"补过了"。宁可不启动，也不许假装补过。
    """
    from drill import (detect_gaps, plan_round, payload,
                       regressions, round_decision, summary_line)
    from fanout import leaf_items, run_tasks

    max_rounds = int(getattr(args, 'drill', 0) or 0)
    if max_rounds <= 0:
        return None
    if ledger is None:
        print('[FAIL] --drill 需要 --ledger：没有证据账本就判不出缺口'
              '（不许用 findings_count 假装有判据）', file=sys.stderr)
        raise SystemExit(2)
    if not getattr(args, 'auto_claim', False):
        print('[FAIL] --drill 需要 --auto-claim：账本里没有 claim 时 B/C 判不出来、'
              'A 永远关不上，每一轮都会重打同一批发散查询并把"补不动"报成"补过了"。'
              '加上 --auto-claim 再试', file=sys.stderr)
        raise SystemExit(2)
    if plan is None:
        print('[FAIL] --drill 需要计划（叶子由 plan 给出）：不能与 --no-plan 同用',
              file=sys.stderr)
        raise SystemExit(2)

    items = leaf_items(plan)
    leaves = [{'leaf_id': f'L{i + 1}', 'question': it.get('question', '')}
              for i, it in enumerate(items)]
    leaf_questions = {leaf['leaf_id']: leaf['question'] for leaf in leaves}
    engines_by_name = {e.get_name(): e for e in chain}
    engines = [e.get_name() for e in chain]

    def _snapshot():
        """账本快照：claim 文本/状态 + 独立注册域 + 挂的来源 URL（判 A 类要用）。

        `auto` 标记 `--auto-claim` 自动落的 claim（note 以 'auto:' 开头）：
        B/C 两类缺口只看人写的论断，不看自动标题——否则每检索一次就多出一批
        "只有 1 个来源"的 claim，缺口永远补不完（真跑踩过：一轮后 B 从 10 涨到 20）。
        """
        claims = ledger.claims()
        doms = ledger.domains_by_claim([c.get('id') for c in claims])
        out = []
        for c in claims:
            cid = str(c.get('id') or '')
            urls = [str(s.get('url') or '') for s in ledger.sources_for_claim(cid)]
            out.append({'id': cid, 'text': str(c.get('text') or ''),
                        'status': str(c.get('status') or ''),
                        'auto': str(c.get('note') or '').startswith('auto:'),
                        'domains': list(doms.get(cid) or []), 'urls': urls})
        return out

    def _count_map(gaps):
        from drill import GAP_KINDS
        out = {k: 0 for k in GAP_KINDS}
        for g in gaps:
            out[g.kind] = out.get(g.kind, 0) + 1
        return out

    def _counts(gaps):
        return '/'.join(str(v) for v in _count_map(gaps).values())

    snap_before = _snapshot()
    auto_only = bool(snap_before) and all(c.get('auto') for c in snap_before)
    gaps_before = detect_gaps(leaves, snap_before, all_results)
    gaps_now = gaps_before
    print(f'[NOTE] 缺口清单（A 未探索 / B 单源 / C 矛盾）：{_counts(gaps_before)}'
          f'，共 {len(gaps_before)} 项；上限 {max_rounds} 轮', file=sys.stderr)
    if auto_only:
        print('   [INFO] 账本里只有 --auto-claim 自动落的 claim（搜索结果标题，每条天然'
              '一个来源）：B/C 两类判据对它不适用，本轮只补 A 类（叶子无证据落地）。'
              '要让 B/C 生效，得用 ledger.py add-claim 写真正的论断', file=sys.stderr)

    already = set()
    rounds = []
    stopped = ''
    seen_urls = {str(getattr(r, 'url', '') or '') for r in all_results}
    prev_counts = _count_map(gaps_before)

    for round_no in range(1, max_rounds + 1):
        if not gaps_now:
            stopped = 'gaps_closed'
            break
        steps = plan_round(gaps_now, engines, round_no, already=already,
                           leaf_questions=leaf_questions)
        if not steps:
            stopped = 'no_new_queries'
            break
        for s in steps:
            already.add((s.engine, s.query))
        todo = [s for s in steps
                if rs is None or rs.should_run(s.engine, s.query, s.facet, s.leaf_id)]
        if not todo:
            stopped = 'budget_stop'
            print('   [PAUSE] 运行状态判停：本轮定向查询一条都不许再打', file=sys.stderr)
            break
        print(f'   ▸ 轮 {round_no}：{len(todo)} 条定向查询（'
              + '；'.join(f'{s.gap["kind"].split("_")[0]}→{s.engine}：「{s.query[:28]}」'
                          for s in todo[:3])
              + (f' 等 {len(todo)} 条' if len(todo) > 3 else '') + '）', file=sys.stderr)

        bucket = {}

        def _search(step):
            eng = engines_by_name.get(step.engine)
            if eng is None:
                raise RuntimeError(f'引擎 {step.engine} 不在本次链里')
            # 断路器与记账函数由调用方注入：它们持有 `breaker_router`（cmd_search 的
            # 局部对象）。第一版这里直接调 `_breaker_ok`，而它是嵌套函数、模块级看不见，
            # 于是每一发定向查询都抛 NameError 被记成 unavailable——**表面上是"引擎
            # 没取到数据"，实际是我自己的名字错**。教训：失败原因必须打到 stderr，
            # 否则这种错会被当成环境问题读进调研结论。
            if breaker_ok is not None and not breaker_ok(step.engine):
                raise RuntimeError(f'断路器 OPEN：{step.engine}')
            got = eng.search(step.query, max_results=args.limit,
                             search_depth=getattr(args, 'search_depth', 'basic'),
                             time_range=getattr(args, 'time_range', '') or None,
                             **_domain_kwargs(eng, args, domain_unsupported))
            if breaker_record is not None:
                breaker_record(step.engine, bool(got))
            if got:
                _stamp_lead_query(got, step.query)
                for r in got:
                    try:
                        r.facet, r.leaf_id = step.facet, step.leaf_id or ''
                    except Exception:
                        pass
                bucket[(step.engine, step.query)] = got
            return got

        def _on_record(rec):
            # 与扇出同一套记账口径：unavailable（没查成）走 note_failure，
            # 空返回（查了没有）走 note_query(hits=0)。两者混记会让
            # --max-failures 把正常空结果当引擎坏了，也会让摘要读起来像"没资料"。
            if rs is None:
                return None
            ok = rec.state != 'unavailable'
            if ok:
                rs.note_query(rec.task.engine, rec.task.query, rec.hits,
                              facet=rec.task.facet)
            else:
                rs.note_failure(rec.task.engine, rec.task.query, facet=rec.task.facet)
            hit = rs.stop_check()
            return 'stop' if hit else None

        if rs is not None:
            rs.note_round()

        # 每一发查询的**终态**（按 (引擎, 查询) 记账，重试会覆盖旧状态）：
        # states 最后统一从它数出来，避免"重试成功但旧 unavailable 还留着"被数两遍。
        final_state = {}

        def _run_once(steps_to_run):
            recs_out = run_tasks(steps_to_run, _search,
                                 concurrency=getattr(args, 'concurrency', 4) or 1,
                                 on_record=_on_record) or []
            for rec in recs_out:
                final_state[(rec.task.engine, rec.task.query)] = rec.state
            return recs_out

        recs = _run_once(todo)
        ran = list(todo)

        # 退避重试（默认 1 次、退避 10s）：定向查询是在扇出之后紧接着打的，引擎
        # 偶发返 None（网络抖动、临时频控）的概率不低，而这一发恰好是"补缺口"的
        # 关键一发。退避后重打一次比把"这次没查成"直接写进调研结论便宜得多。
        # 次数与退避都可配，都为 0 时行为与不重试完全一致。
        # 注意：重试只治**偶发**，治不了系统性错误——第一次真跑里 4 发全失败，
        # 原因是本地 NameError（`_breaker_ok` 是嵌套函数），重试 10 次也一样失败。
        # 所以下面把失败原因原样打出来：重试有没有用，得看原因。
        tries_left = max(0, int(getattr(args, 'drill_retries', 1) or 0))
        backoff = max(0.0, float(getattr(args, 'drill_backoff', 10) or 0))
        while tries_left > 0:
            failed = [rec.task for rec in recs if rec.state == 'unavailable']
            if rs is not None:
                # 重试也要过预算门：退避重试不是绕过额度检查的后门
                failed = [s for s in failed
                          if rs.should_run(s.engine, s.query, s.facet, s.leaf_id)]
            if not failed:
                break
            tries_left -= 1
            if backoff:
                print(f'   [PENDING] 轮 {round_no}：{len(failed)} 条没取到数据，退避 {backoff:.0f}s 后'
                      f'重试（引擎频控冷却，不是"没资料"）', file=sys.stderr)
                time.sleep(backoff)
            recs = _run_once(failed)
            ran.extend(failed)

        states = {'done': 0, 'empty': 0, 'unavailable': 0, 'skipped': 0}
        for st in final_state.values():
            states[st] = states.get(st, 0) + 1
        # 失败原因必须打出来：只报"没查成"而不说是"引擎返 None"还是"抛了异常"，
        # 下一轮就只能靠猜。取前两条，多了刷屏。
        errs = [rec.error for rec in recs if rec.state == 'unavailable' and rec.error]
        for msg in errs[:2]:
            print(f'   [WARN] 定向查询失败原因：{msg}', file=sys.stderr)

        fresh = []
        for s in ran:
            for r in (bucket.get((s.engine, s.query)) or []):
                u = str(getattr(r, 'url', '') or '')
                if u and u in seen_urls:
                    continue
                if u:
                    seen_urls.add(u)
                fresh.append(r)
        if fresh:
            all_results.extend(fresh)
            from verify import CrossVerifier
            verifier = CrossVerifier()
            verification = verifier.verify(fresh, query=args.query)
            written = _write_ledger(ledger, fresh, verification, args.query,
                                    auto_claim=args.auto_claim)
            print(f'   [LEDGER] 增量落盘：{_ledger_summary(written)}', file=sys.stderr)
            new_units = int(written.get('claims', 0)) + int(written.get('evidence', 0))
        else:
            new_units = 0
            print('   ↳ 本轮没有新增可入账的证据', file=sys.stderr)

        gaps_now = detect_gaps(leaves, _snapshot(), all_results)
        now_counts = _count_map(gaps_now)
        regress = regressions(prev_counts, now_counts)
        prev_counts = now_counts
        if regress:
            print(f'   [WARN] 缺口变多了：{"/".join(regress)} 越补越多——判据多半把"补充动作本身"'
                  f'也算成了缺口，这份账要当心读（不是补成功了）', file=sys.stderr)
        stop_now, reason = round_decision(round_no, max_rounds, len(gaps_now),
                                          new_units, len(todo), states=states)
        rounds.append({'round': round_no, 'steps': [s.to_dict() for s in todo],
                       'new_units': new_units, 'gaps_after': _counts(gaps_now),
                       'states': states, 'regressed': regress, 'stop': reason})
        print(f'   ↳ 轮 {round_no} 完：{states["done"]} 有结果 / {states["empty"]} 空返回 / '
              f'{states["unavailable"]} 没查成；新增入账 {new_units}，'
              f'缺口 A/B/C {_counts(gaps_now)}'
              + (f'；停：{reason}' if stop_now else ''), file=sys.stderr)
        if stop_now:
            stopped = reason
            break
    else:
        stopped = 'rounds_exhausted'
    if not stopped:
        stopped = 'rounds_exhausted'

    res = payload(rounds, gaps_before, gaps_now, stopped, max_rounds,
                  auto_claims_only=auto_only)
    print(summary_line(res), file=sys.stderr)
    try:
        import json as _json
        target = os.path.join(str(args.ledger), 'gaps.json')
        tmp = target + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as fh:
            _json.dump(res, fh, ensure_ascii=False, indent=2, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
        print(f'   [NOTE] 缺口账已落盘：{target}', file=sys.stderr)
    except Exception as e:
        print(f'[WARN] gaps.json 写入失败: {e}', file=sys.stderr)
    return res


def cmd_search(args, registry):
    # v6.141：--sparse-tasks 隐含 --auto-facets（稀疏调度换的只是"任务表怎么造"）。
    # 归一必须发生在下面所有的门禁之前，否则 --sparse-tasks --no-plan 会漏检。
    if getattr(args, 'sparse_tasks', False):
        args.auto_facets = True

    # v6.151.0：standard 及以上**默认扇出**。
    #
    # 起因是实测：fanout 关着时，10 条结果 0 条能归到 5 个子问题里的任何一个，
    # 全部落进 topic_only，5 个叶子全缺证据、覆盖率 21%。那是真相，但也说明
    # **关着 fanout 时"分维度"这件事等于没做**——用户要的"任何调研都能全面搜索"，
    # 在默认配置下五个子问题一个都答不上。上一版把"要不要改默认"留给数据判，
    # 现在数据有了：不开就是不可用，不是权衡。
    #
    # 三个例外必须尊重：
    #   --no-fanout     显式关（且优先级最高）
    #   --export-commands 只导出命令清单，不该真发请求
    #   --no-plan        没有计划就没有 facet（下面本来就会报错退出）
    # quick 档保持关：它的语义是"快速摸底"，接受"分不出"的诚实话语。
    if getattr(args, 'no_fanout', False):
        args.auto_facets = False
    elif not getattr(args, 'auto_facets', False) \
            and not getattr(args, 'export_commands', False) \
            and not getattr(args, 'no_plan', False):
        _tier = str(getattr(args, 'effort', None) or getattr(args, 'depth', 'standard')
                    or 'standard')
        if _tier != 'quick':
            args.auto_facets = True
    # v6.141：--auto-facets 的 facet 来自计划，没有计划就没有 facet。
    # 这里必须**报错退出**而不是静默退化成"跑一次主题查询"：静默降级会让人
    # 以为扇出跑过了，实际只搜了一个词，比直接失败更坏。
    if getattr(args, 'auto_facets', False) and getattr(args, 'no_plan', False):
        print('[FAIL] --auto-facets / --sparse-tasks 需要计划（facet 来自计划的叶子问题），'
              '不能与 --no-plan 同用；要么去掉 --no-plan，要么直接跑一次主题查询',
              file=sys.stderr)
        sys.exit(2)
    if getattr(args, 'auto_facets', False) and getattr(args, 'export_commands', False):
        print('[WARN] --auto-facets 与 --export-commands 同开：前者会真的发请求，'
              '后者只是导出命令清单——两者都跑等于同一批查询花两次额度', file=sys.stderr)
    """v4 搜索模式"""
    from cache import LRUCache
    from score import CraapScorer
    from verify import CrossVerifier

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
        # v6.141 W5：域名限定进 key。不加就会串——"限定 arxiv.org 搜过一遍"的缓存
        # 被不限定的一次命中，结果是全网结果被当成站内结果用。
        include_domains=','.join(sorted(getattr(args, 'include_domain', None) or [])) or None,
        exclude_domains=','.join(sorted(getattr(args, 'exclude_domain', None) or [])) or None,
    )
    if not args.no_cache:
        cached = cache.get(cache_key)
        if cached:
            print(f"[OK] 缓存命中（key: {cache_key[:8]}...）", file=sys.stderr)
            # v6.3：缓存命中也落盘（此前直接 return 导致 --ledger 二跑账本为空）
            ledger = None
            if args.ledger:
                from ledger import ResearchLedger
                ledger = ResearchLedger(args.ledger).init()
                n = _write_ledger(ledger, cached.get('results', []),
                                  cached.get('verification'), args.query,
                                  auto_claim=args.auto_claim)
                print(f"[LEDGER] 落盘（缓存结果）：{_ledger_summary(n)}", file=sys.stderr)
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
        print(f"[PLAN] MECE 计划已生成（{len(plan.issue_tree)} 个子问题）",
              file=sys.stderr)

    # v6.141：运行状态（可选，--run-state）。建在账本**之前**：账本初始化失败属于
    # fatal_error，那种情况下 run_state 得留下墓碑，否则下次续跑看到的还是上一次
    # 干干净净的 completed。
    rs = _start_run_state(args, args.query)

    # v6.0：证据账本（可选，--ledger 指定目录）
    ledger = None
    if args.ledger:
        from ledger import ResearchLedger
        try:
            ledger = ResearchLedger(args.ledger).init()
        except Exception as e:
            if rs is not None:
                rs.finish('fatal_error', f'账本初始化失败：{e}')
            raise
        print(f"[LEDGER] 证据账本已初始化: {args.ledger}", file=sys.stderr)

    # 3. 执行搜索（按降级链）    #    候选集取"配置就绪"而不是"实时探测可用"：后者对每个引擎现发一次网络请求，
    #    探测一失败该源就从链里消失——实测 --sources openalex 两跑之间就这样变成
    #    "[FAIL] 未找到结果"，把"你的源此刻探测失败"说成了"这个主题没资料"。
    #    真出不出数据由下面那次 search() 如实报（None→没取到数据，[]→调通但 0 结果）
    chain = registry.get_configured_chain()
    if not chain:
        print("[FAIL] 没有配置就绪的引擎！请运行 --probe 检查配置", file=sys.stderr)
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
    domain_unsupported = set()   # v6.141 W5：给了域名限定但该源兑现不了，汇总报一次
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
                print("[WARN] v3 引擎名自动映射到 v4 Layer 4（建议配置 MCP）", file=sys.stderr)
                print("[HINT] 运行 setup-mcp.sh --core 配置免费 MCP（无 bash/Windows："
                  "scripts/mcp_config_writer.py 逐条注册，见 SKILL.md §13.1）", file=sys.stderr)
    elif getattr(args, 'auto_route', False):
        # v5.0 智能路由：自动根据查询意图选择引擎链
        try:
            from router import QueryRouter
            router = QueryRouter()
            decision = router.route(args.query, {})
            # 断路器过滤
            filtered_names = set(router.filter_engines_by_breaker(decision.engine_chain))
            type_labels = {
                'academic': '学术论文', 'opensource': '开源项目', 'community': '社区口碑',
                'docs': '技术文档', 'news': '时效新闻', 'general': '通用搜索',
                'definition': '定义解释', 'guide': '操作指南', 'comparison': '对比分析',
            }
            print(f"[ROUTE] 智能路由: {decision.query_type}（{type_labels.get(decision.query_type, '')}）"
                  f" 置信度={decision.confidence:.0%}", file=sys.stderr)
            print(f"   引擎链: {', '.join(decision.engine_chain)}", file=sys.stderr)
            # 过滤出可用引擎
            routed_chain = [e for e in chain if e.get_name() in filtered_names]
            if routed_chain:
                chain = routed_chain
            else:
                # 路由推荐的引擎都不可用，降级到默认链
                print("[WARN] 路由推荐引擎均不可用，降级到默认降级链", file=sys.stderr)
        except ImportError:
            print("[WARN] 智能路由模块未找到（router.py），使用默认降级链", file=sys.stderr)
        except Exception as e:
            print(f"[WARN] 智能路由失败: {e}，使用默认降级链", file=sys.stderr)

    # v6.158.32：免费月度额度分配——不限次数的源优先；限额免费源只做补充。
    # 用户显式 --sources 点名时尊重他指定的链（不重排、不剔除），但提前告知已耗尽；
    # 其余情况：①把本月额度已耗尽的限额引擎摘下并明说；②把限额引擎整体排到链尾。
    try:
        import quota_guard as _quota
    except Exception:
        _quota = None
    if _quota is not None:
        if args.sources:
            _exhausted = [e.get_name() for e in chain
                          if _quota.is_quota_limited(e.get_name())
                          and _quota.is_exhausted(e.get_name())]
            if _exhausted:
                print(f"[ERROR] 你点名的这些引擎本月免费额度已用尽，调用会被闸门拦截: "
                      f"{', '.join(_exhausted)}", file=sys.stderr)
        else:
            _skip_quota = {e.get_name() for e in chain
                           if _quota.is_quota_limited(e.get_name())
                           and _quota.is_exhausted(e.get_name())}
            if _skip_quota:
                chain = [e for e in chain if e.get_name() not in _skip_quota]
                print(f"[ERROR] 本月免费额度已用尽的引擎已跳过: {', '.join(sorted(_skip_quota))}"
                      f"（python quota_guard.py 查看台账）", file=sys.stderr)
            chain = _quota.prioritize_engines(chain)
            if not chain:
                print("[FAIL] 本月免费额度已用尽，且没有不限次数的可用引擎；"
                      "运行 python quota_guard.py 查看台账", file=sys.stderr)
                sys.exit(1)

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

    mid_stop = None      # 检索阶段撞到预算时记下的 (原因, 说明)

    def _rs_skip(name, q, facet: str = '') -> bool:
        """续跑时跳过已完成任务；返回 True 表示这条不用打。"""
        if rs is None or rs.should_run(name, q, facet):
            return False
        print(f'[SKIP] 跳过已完成任务: {name} · {q}', file=sys.stderr)
        return True

    def _rs_record(name, q, hits: int, ok: bool, facet: str = '') -> bool:
        """记账并判预算；返回 True 表示检索该收尾了。

        ok=False 只给"没取到数据"（None/异常）：空返回是"查了没有"，是结论；
        失败是"没查成"，是环境问题。两者混记会让 --max-failures 把正常空结果
        也算成引擎坏了，也会让 run_state 读起来像"这个主题没资料"。
        """
        nonlocal mid_stop
        if rs is None:
            return False
        if ok:
            rs.note_query(name, q, int(hits or 0), facet=facet)
        else:
            rs.note_failure(name, q, facet=facet)
        hit = rs.stop_check()
        if hit:
            from run_state import stop_reason_label
            mid_stop = hit
            rs.save()
            print(f'[STOP] 停止：{stop_reason_label(hit[0])} — {hit[1]}', file=sys.stderr)
            return True
        return False

    # 专用查询词点名了不在本次引擎链里的源＝写错了引擎名。不吭声的话，那个源照旧
    # 收主题查询，看上去"搜过了"，实际换词没生效
    chain_names = {e.get_name() for e in chain}
    for bogus in sorted(set(source_queries) - chain_names):
        print(f"[WARN] --source-query 点名的引擎 {bogus!r} 不在本次检索链里，"
              f"该查询词不会生效（引擎名对不对？有没有被 --sources 排除？）",
              file=sys.stderr)

    # v6.141：一次跑完「叶子 × facet × 引擎」的扇出（--auto-facets）。
    # 放在原来的逐引擎循环之前并且**替代**它：两条路都跑等于双倍烧额度。
    fanout_report = None
    # ------------------------------------------------------------------
    # 6.5 v6.144：盲区扫描（Discovery Pass）与查询扩展三轴
    #
    # 两件事都放在扇出之前，因为它们的产出必须**进任务表**才有意义——跑完再
    # 提"你好像没问供应链风险"属于马后炮。
    # 两件事都**默认只诊断**：盲区清单是行业无关的通用表，猜错就把预算花在
    # 没用的子问题上；扩出来的查询词同样要用户点头才发。`--discovery-apply N`
    # 与 `--expand-queries` 是那个点头动作。
    # ------------------------------------------------------------------
    discovery_payload = None
    expand_payload = None
    try:
        import discovery as _disc
        discovery_payload = _disc.discover(plan)
        _props = discovery_payload.get('proposals') or []
        if _props:
            _names = '、'.join(p['name'] for p in _props[:4]) + ('…' if len(_props) > 4 else '')
            print(f"[ROUTE] 盲区扫描：清单里还有 {len(_props)} 个面没问过（{_names}）；"
                  f"要真查它们用 --discovery-apply {len(_props)}", file=sys.stderr)
        else:
            print("[ROUTE] 盲区扫描：清单八项都有着落", file=sys.stderr)
        _n_apply = int(getattr(args, 'discovery_apply', 0) or 0)
        if _n_apply > 0 and _props:
            from plan import (SubQuestion, derive_requirements as _dr,
                              generate_query_facets as _gqf,
                              resolve_preset_key as _rpk)
            _added = []
            _pk = _rpk(getattr(args, 'effort', None),
                       getattr(args, 'depth', 'standard'))
            for _i, _p in enumerate(_props[:_n_apply], 1):
                # 注意：`add_root` 在 IssueTree 上，不在这条主流程用的 ResearchPlan 上
                # ——本版第一版照着 grep 结果写了 plan.add_root(...)，被自己的测试当场
                # 抓住（异常还会被外层 except 吞成一行 warning，看起来像"扫了但没加"）。
                _node = SubQuestion(id=f'q_disc{_i}', question=_p['question'], depth=0)
                # 只挂 question 不给 facet 等于加了个不会被扇出的空节点：
                # fanout 跳过没有 facet 的叶子，报告上看起来"加了 5 条"，
                # 实际一条都没查。三个字段必须一起给。
                _node.query_facets = _gqf(_p['question'], preset_key=_pk)
                _node.evidence_requirements = _dr(_node.id, _p['question'])
                plan.issue_tree.append(_node)
                _added.append(f"{_p['name']}")
            discovery_payload['applied'] = _added
            print(f"   [+] 已并入 {len(_added)} 条盲区子问题：{'、'.join(_added)}",
                  file=sys.stderr)
    except Exception as _exc:
        print(f"   [WARN] 盲区扫描跳过：{type(_exc).__name__}: {_exc}", file=sys.stderr)

    if getattr(args, 'expand_queries', False):
        try:
            import expand as _exp
            _cap = int(getattr(args, 'expand_max', 0) or _exp.MAX_VARIANTS)
            _by_axis: dict = {}
            _total = 0
            _touched = 0
            for _q in plan.get_all_questions():
                _one = _exp.expand(_q.question, ledger_dir=args.ledger or None,
                                   max_total=max(1, _cap))
                _variants = _one.get('variants') or []
                if not _variants:
                    continue
                _seen = {str(f.get('query') or '') for f in (_q.query_facets or [])}
                _n = 0
                for _v in _variants:
                    if _v['query'] in _seen:
                        continue
                    _q.query_facets.append({
                        'facet': f"x_{_v['axis']}", 'query': _v['query'],
                        'cures': f"扩展：{_v['why']}"})
                    _seen.add(_v['query'])
                    _by_axis[_v['axis']] = _by_axis.get(_v['axis'], 0) + 1
                    _n += 1
                if _n:
                    _touched += 1
                    _total += _n
            expand_payload = {'variants_added': _total, 'by_axis': _by_axis,
                              'leaves_touched': _touched}
            if _total:
                _detail = ' / '.join(f"{k} {v}" for k, v in sorted(_by_axis.items()))
                if not int(getattr(args, 'max_queries', 0) or 0):
                    _leaves = max(1, len(plan.get_all_questions()))
                    args.max_queries = _leaves * 4 + _total
                    print(f"[SEARCH] 查询扩展：+{_total} 条（{_detail}），额度随之上调到 "
                          f"{args.max_queries}（默认 {_leaves * 4} 已被原 facet 占满，"
                          f"不调则扩出来的永远打不到）", file=sys.stderr)
                else:
                    print(f"[SEARCH] 查询扩展：+{_total} 条（{_detail}）；"
                          f"--max-queries 已显式指定，额度不动", file=sys.stderr)
            else:
                print("[SEARCH] 查询扩展：没有可加的变体（词典未覆盖 / 账本无标识符 / "
                      "主题锚拦下）", file=sys.stderr)
        except Exception as _exc:
            print(f"   [WARN] 查询扩展跳过：{type(_exc).__name__}: {_exc}", file=sys.stderr)

    if getattr(args, 'auto_facets', False):
        from fanout import (build_tasks, coverage_matrix, dedupe, facet_insensitivity,
                            merge_leaf_ids, run_tasks, schedule_tasks, summarize_matrix)
        engine_names = [e.get_name() for e in chain]
        if getattr(args, 'sparse_tasks', False):
            tp = schedule_tasks(plan, engine_names,
                                max_queries=getattr(args, 'max_queries', 0),
                                explicit_engines=explicit_sources)
            print(f"[CALC] 稀疏任务表：{len(tp.tasks)} 条（保底 {len(tp.guarantee)} / "
                  f"补缺口 {len(tp.tasks) - len(tp.guarantee)}；"
                  f"叶子 {len(tp.leaves)} × facet × 引擎 全量本可有 {tp.available} 条）"
                  f"｜本次额度 {tp.limit}（默认 {tp.budget}，硬上限 {tp.hard_cap}）",
                  file=sys.stderr)
            if tp.exhausted:
                print(f"   [FIX] 已试满上限仍无进展：{len(tp.exhausted)} 项"
                      f"（例：{tp.exhausted[0]['leaf_id']} {tp.exhausted[0]['facet']} — "
                      f"{tp.exhausted[0]['reason']}）", file=sys.stderr)
        else:
            tp = build_tasks(plan, engine_names,
                             max_queries=getattr(args, 'max_queries', 0),
                             explicit_engines=explicit_sources)
            print(f"[ROUTE] 扇出任务表：{len(tp.tasks)} 条"
                  f"（叶子 {len(tp.leaves)} × 引擎 {len(engine_names)}）"
                  f"｜本次额度 {tp.limit}（默认 {tp.budget}＝叶子数×4，硬上限 {tp.hard_cap}）",
                  file=sys.stderr)
        fanout_report = tp.to_dict()
        if tp.skipped_language:
            print(f"   按查询词语言跳过 {len(tp.skipped_language)} 条跨语言组合"
                  f"（例：{tp.skipped_language[0]['why']}）", file=sys.stderr)
        if tp.cross_language_by_source:
            print(f"   [WARN] --sources 点名后仍派 {len(tp.cross_language_by_source)} 条"
                  f"跨语言组合，这些多半是白花额度"
                  f"（例：{tp.cross_language_by_source[0]['why']}）", file=sys.stderr)
        if tp.truncated:
            print(f"   [CUT] 额度截断：本计划可跑 {tp.available} 条，按额度 {tp.limit} 只执行前 "
                  f"{len(tp.tasks)} 条，剩 {tp.truncated} 条未执行"
                  f"（默认额度 {tp.budget}＝叶子数×4，硬上限 {tp.hard_cap}）",
                  file=sys.stderr)

        todo = [t for t in tp.tasks
                if rs is None or rs.should_run(t.engine, t.query, t.facet, t.leaf_id)]
        if len(todo) < len(tp.tasks):
            print(f"   [SKIP] 续跑：{len(tp.tasks) - len(todo)} 条已完成任务不再重打",
                  file=sys.stderr)

        engines_by_name = {e.get_name(): e for e in chain}
        bucket = {}

        def _fanout_search(task):
            eng = engines_by_name.get(task.engine)
            if eng is None:
                raise RuntimeError(f'引擎 {task.engine} 不在本次链里')
            if not _breaker_ok(task.engine):
                raise RuntimeError(f'断路器 OPEN：{task.engine}')
            got = eng.search(task.query, max_results=args.limit,
                             search_depth=getattr(args, 'search_depth', 'basic'),
                             time_range=getattr(args, 'time_range', '') or None,
                             **_domain_kwargs(eng, args, domain_unsupported))
            _breaker_record(task.engine, bool(got))
            if got:
                _stamp_lead_query(got, task.query)
                for r in got:
                    # facet / leaf 落在结果上：之后做归属与覆盖率时能按叶子复算
                    try:
                        r.facet, r.leaf_id = task.facet, task.leaf_id
                    except Exception:
                        pass
                bucket[(task.engine, task.query, task.facet, task.leaf_id)] = got
            return got

        def _fanout_on_record(rec):
            ok = rec.state != 'unavailable'
            # 引擎级结论要回填：0 结果时那段诊断靠 unavailable / empty_engines
            # 区分"引擎没取到数据"与"取到了但都是 0 条"。第一版漏了这步，
            # 真跑时 4 次全 None 却报成"全部查询 0 结果"，等于把环境坏了说成没资料。
            if rec.state == 'unavailable':
                if rec.task.engine not in unavailable:
                    unavailable.append(rec.task.engine)
            elif rec.state == 'empty':
                if rec.task.engine not in empty_engines:
                    empty_engines.append(rec.task.engine)
            hit = _rs_record(rec.task.engine, rec.task.query, rec.hits, ok=ok,
                             facet=rec.task.facet)
            return 'stop' if hit else None

        records = run_tasks(todo, _fanout_search,
                            concurrency=getattr(args, 'concurrency', 4) or 1,
                            on_record=_fanout_on_record)
        # 并发执行，但结果按**任务表顺序**拼回来：排序取决于任务序号，
        # 不取决于哪个线程先回来，否则同一份输入两次运行产出不同报告
        for t in todo:
            got = bucket.get((t.engine, t.query, t.facet, t.leaf_id)) or []
            if got:
                all_results.extend(got)
                score_queries.extend([t.query] * len(got))
                # 一个引擎会被多个任务打到：这里按引擎去重，否则摘要里"来自 N 个引擎"
                # 数出来的是任务数（实测 1 个引擎 6 个任务被报成"来自 6 个引擎"）
                if t.engine not in used_engines:
                    used_engines.append(t.engine)
        pairs = list(zip(all_results, score_queries))
        kept, dropped = dedupe(pairs, get_url=lambda p: getattr(p[0], 'url', '') or '',
                               get_title=lambda p: getattr(p[0], 'title', '') or '')
        if dropped:
            print(f"[CLEAN] 扇出去重：URL/标题指纹重复 {len(dropped)} 条已丢弃"
                  f"（同一份内容被多个查询词命中很正常，数成多条就成了假多源）",
                  file=sys.stderr)
        all_results = [p[0] for p in kept]
        score_queries = [p[1] for p in kept]
        # 去重丢的是重复副本，不是叶子归属：把副本带回的 leaf_id 合进保留项，
        # 否则"三个叶子命中同一批 URL"会被读成"两个叶子没有证据"（真跑踩过）
        merged_leaf_ids = merge_leaf_ids(all_results, [p[0] for p in dropped])
        if merged_leaf_ids:
            print(f"[PART] 叶子归属合并：{merged_leaf_ids} 个重复副本的叶子归属并入保留项"
                  f"（条数不变，只是别把'搜过但结果重复'读成'没搜'）", file=sys.stderr)
        matrix = coverage_matrix(records, leaves=tp.leaves)
        # facet 敏感性：哪个 (叶子, 引擎) 上不同 facet 拿回同一批 URL。
        # 实测 bing-html 在 fact / counter 两个面返回完全相同的 10 条 —— 这种时候
        # 矩阵"每个 facet 都有命中"是真的，但多打的那几发一条新信息也没换来。
        urls_by_leaf_engine = {}
        for t in todo:
            got = bucket.get((t.engine, t.query, t.facet, t.leaf_id)) or []
            if not got:
                continue
            urls = [getattr(r, 'url', '') or '' for r in got]
            urls_by_leaf_engine.setdefault((t.leaf_id, t.engine), {})[t.facet] = urls
        insensitive = facet_insensitivity(urls_by_leaf_engine)
        states = {'done': 0, 'empty': 0, 'unavailable': 0, 'skipped': 0}
        for r in records:
            states[r.state] = states.get(r.state, 0) + 1
        print("[MATRIX] 覆盖率矩阵（叶子 × facet 命中数，**去重前、按查询计**；空返回/无数据分列）：",
              file=sys.stderr)
        for line in summarize_matrix(matrix, questions=tp.leaf_questions):
            print(line, file=sys.stderr)
        print(f"   任务状态：{states['done']} 有结果 / {states['empty']} 空返回 / "
              f"{states['unavailable']} 没取到数据 / {states['skipped']} 未执行",
              file=sys.stderr)
        # 矩阵按查询计，同一份内容被 fact/data 两条查询词同时命中会记两次；
        # 去重后的唯一文档数才是"手上有多少条证据"。两个数都报，别拿一个当另一个。
        print(f"   ↳ 去重后唯一结果 {len(all_results)} 条"
              f"（矩阵按查询计，不等于唯一文档数）", file=sys.stderr)
        if insensitive:
            print(f"   [REFLECT] facet 不敏感：{len(insensitive)} 个(叶子, 引擎)组合上不同 facet 拿到"
                  f"同一批结果 —— 这些查询没换来新信息"
                  f"（例：{insensitive[0]['why']}）", file=sys.stderr)
        fanout_report.update({'matrix': matrix, 'states': states,
                              'facet_insensitivity': insensitive,
                              'records': [r.to_dict() for r in records]})

    elif args.all:
        # 搜索所有可用引擎
        for engine in chain:
            name = engine.get_name()
            if not engine.has_capability('search') and name not in explicit_sources:
                continue
            if not _breaker_ok(name):
                print(f"[BREAKER] 断路器 OPEN，跳过: {name}", file=sys.stderr)
                continue
            print(f"[SEARCH] 搜索中: {name}...", file=sys.stderr)
            q = source_queries.get(name) or args.query
            if _rs_skip(name, q, facet=getattr(args, 'facet', '') or ''):
                continue
            try:
                results = engine.search(q, max_results=args.limit,
                                search_depth=getattr(args, 'search_depth', 'basic'),
                                time_range=getattr(args, 'time_range', '') or None,
                                **_domain_kwargs(engine, args, domain_unsupported))
                if results is None:
                    # 基类契约：None = 引擎没取到数据（依赖/鉴权/契约变更）
                    _breaker_record(name, False)
                    unavailable.append(name)
                    stop_now = _rs_record(name, q, 0, ok=False, facet=getattr(args, 'facet', '') or '')
                elif results:
                    _breaker_record(name, True)
                    _stamp_lead_query(results, q)
                    all_results.extend(results)
                    score_queries.extend([q] * len(results))
                    used_engines.append(name)
                    stop_now = _rs_record(name, q, len(results), ok=True, facet=getattr(args, 'facet', '') or '')
                else:
                    _breaker_record(name, True)
                    empty_engines.append(name)
                    stop_now = _rs_record(name, q, 0, ok=True, facet=getattr(args, 'facet', '') or '')
            except Exception as e:
                _breaker_record(name, False)
                unavailable.append(name)
                print(f"[WARN] {name} 搜索失败: {e}", file=sys.stderr)
                stop_now = _rs_record(name, q, 0, ok=False, facet=getattr(args, 'facet', '') or '')
            if stop_now:
                break
    else:
        # 按降级链搜索，命中即停（或聚合前 N 个）
        for engine in chain:
            name = engine.get_name()
            if not engine.has_capability('search') and name not in explicit_sources:
                continue
            if not _breaker_ok(name):
                print(f"[BREAKER] 断路器 OPEN，跳过: {name}", file=sys.stderr)
                continue
            print(f"[SEARCH] 搜索中: {name}...", file=sys.stderr)
            q = source_queries.get(name) or args.query
            if _rs_skip(name, q, facet=getattr(args, 'facet', '') or ''):
                continue
            try:
                results = engine.search(q, max_results=args.limit,
                                search_depth=getattr(args, 'search_depth', 'basic'),
                                time_range=getattr(args, 'time_range', '') or None,
                                **_domain_kwargs(engine, args, domain_unsupported))
                if results is None:
                    _breaker_record(name, False)
                    unavailable.append(name)
                    if _rs_record(name, q, 0, ok=False, facet=getattr(args, 'facet', '') or ''):
                        break
                    continue
                _breaker_record(name, True)
                if results:
                    _stamp_lead_query(results, q)
                    all_results.extend(results)
                    score_queries.extend([q] * len(results))
                    used_engines.append(name)
                    if _rs_record(name, q, len(results), ok=True, facet=getattr(args, 'facet', '') or ''):
                        break
                    if len(all_results) >= args.limit and not args.sources:
                        # 没点名源时命中即停，省时间；但用户显式 --sources 点了多个源，
                        # 要的就是多源交叉验证——第一个源填满额度就走会把其余源全挤掉
                        # （实测：点名 6 个源只搜了 1 个，验证率 0%）
                        break
                else:
                    empty_engines.append(name)
                    if _rs_record(name, q, 0, ok=True, facet=getattr(args, 'facet', '') or ''):
                        break
            except Exception as e:
                _breaker_record(name, False)
                unavailable.append(name)
                print(f"[WARN] {name} 搜索失败: {e}", file=sys.stderr)
                if _rs_record(name, q, 0, ok=False, facet=getattr(args, 'facet', '') or ''):
                    break

    # v6.141 W5：域名限定只有声明 domain_filter 的源能兑现。**必须报一次**——
    # 用户给了 --include-domain 却什么也没发生，他会把全网结果当成站内结果读。
    if domain_unsupported:
        print(f"[WARN] 这些源不支持域名限定（参数对它们无效）: "
              f"{', '.join(sorted(domain_unsupported))}", file=sys.stderr)

    if not all_results:
        # v6.5：如实区分「调通了但 0 结果」与「引擎没取到数据」，
        # 不再把两者的失败统一甩锅成"所有引擎都不可用，请运行 --mcp-check"
        print("[FAIL] 未找到结果", file=sys.stderr)
        if empty_engines:
            print(f"[WARN] 已调通但 0 结果: {', '.join(empty_engines)}"
                  f"（查询词过窄 / 端点契约变更）", file=sys.stderr)
        if unavailable:
            print(f"[FAIL] 未取到数据: {', '.join(unavailable)}", file=sys.stderr)
        print("[HINT] 先跑 --probe 看哪些引擎今天真的出得来数据，再调整 --sources 或查询词",
              file=sys.stderr)
        if rs is not None:
            # 一条都没捞到时，别把上一条预算原因顶掉：预算停的就说预算；
            # 没撞预算的才轮到"都搜过了没有"，且要分开"引擎没取到数据"
            # 与"取到了但都是 0 条"——这两种情况的下一步动作完全不同。
            if mid_stop:
                reason, detail = mid_stop
            elif unavailable and not empty_engines:
                reason, detail = ('no_more_tasks',
                                  f'全部引擎没取到数据（尝试 {rs.attempts_total} 次，'
                                  f'涉及 {len(unavailable)} 个引擎）；这不是"没有资料"')
            else:
                reason, detail = ('no_more_tasks',
                                  f'全部查询 0 结果（尝试 {rs.attempts_total} 次）')
            rs.finish(reason, detail)
            print(rs.summary_line(), file=sys.stderr)
        sys.exit(1)

    print(f"[STATS] 找到 {len(all_results)} 条结果（来自 {len(used_engines)} 个引擎）", file=sys.stderr)

    # 3d. v6.148 正文补全：**判定之前**先把候选的正文抓回来。
    #     事故实测（2026-12-15「技术转移 政策 中试平台 补贴」）：20 条候选的 content
    #     平均只有 85 字符，10 条政策原文 10/10 都没取到正文——而其中 7 条用普通 HTTP
    #     就能抓 2537–4689 字。同一份 CraapScorer 拿正文重算，过 50 分线从 1 条变 7 条。
    #     所以旧结论「判定器不认公文体」是错的方向：它压根没看到公文体。
    #     抓不到就记 FETCH_FAILED 并说出来，不许把"没取到"混成"内容没问题"。
    _fetch_mode = str(getattr(args, 'fetch_bodies', 'auto') or 'auto')
    try:
        from body_fetch import enrich as _enrich_bodies, summary_line as _bf_line
        if _fetch_mode == 'off':
            print(_bf_line({'enabled': False}), file=sys.stderr)
        else:
            # v6.156.0：额度与预算按档位给。写死的 24 与结果条数、档位都无关——
            # 61 条结果时 37 条从没被尝试，而"没尝试"过去只会显示成"只有摘要"。
            _depth_key = str(getattr(args, 'depth', 'standard') or 'standard')
            _def_limit = {'quick': 12, 'standard': 40,
                          'deep': 60, 'extreme': 80}.get(_depth_key, 40)
            _def_budget = {'quick': 45, 'standard': 120,
                           'deep': 180, 'extreme': 240}.get(_depth_key, 120)
            _lim = int(getattr(args, 'fetch_limit', 0) or 0) or _def_limit
            _bud = float(getattr(args, 'fetch_budget', 0) or 0) or float(_def_budget)
            _bf = _enrich_bodies(
                all_results,
                limit=(len(all_results) if _fetch_mode == 'all' else _lim),
                budget_sec=_bud,
                timeout=int(getattr(args, 'fetch_timeout', 10) or 10),
                skip_academic=(_fetch_mode == 'auto'),
                enabled=True)
            print(_bf_line(_bf), file=sys.stderr)
    except Exception as _e:      # 补全失败不许拖垮整轮调研，但也必须说出来
        print(f"[WARN] 正文补全失败（判定将只用引擎摘要）: {_e}", file=sys.stderr)

    # 4. CRAAP 评分：按**各家自己的检索词**判相关性。相关性打分是字面词覆盖，
    #    用中文主题去判英文库的命中必然判成噪声（实测同一篇切题论文 28.0 vs 76.7）
    scorer = CraapScorer()
    for r, rq in zip(all_results, score_queries):
        try:
            r.craap_score = scorer.score(r, query=rq, enable_llm=args.llm_score)
        except Exception as e:
            print(f"[WARN] CRAAP 评分失败: {e}", file=sys.stderr)

    # 5. 过滤低分
    if args.min_score > 0:
        before = len(all_results)
        all_results = [r for r in all_results if r.craap_score and r.craap_score.get('total', 0) >= args.min_score]
        print(f"[TARGET] 过滤后: {len(all_results)}/{before} 条（min_score={args.min_score}）", file=sys.stderr)

    # 5b. 相关性过滤（v6.5）：无关结果不得静默混进报告
    #     （实测：中文查询 "向量数据库 开源" 曾带回土地覆盖/图像质量论文，
    #       总分 60-68 却无一条被拦，因为总分把"权威/时效"和"相关"混加权了）
    all_results, dropped, weak = filter_by_relevance(
        all_results, args.min_relevance, args.limit,
        strict_anchor=getattr(args, 'strict_anchor', False))
    if dropped:
        print(f"[TARGET] 相关性过滤：丢弃 {dropped} 条（relevance < {args.min_relevance}）",
              file=sys.stderr)
    elif weak:
        print(f"[WARN] {weak} 条与查询词几乎无重叠（relevance < {args.min_relevance}），"
              f"因高相关结果不足而保留 —— 结论不得只靠它们，建议换查询词或补 --sources",
              file=sys.stderr)

    # 5c. v6.81：把"留下来的这些到底有多切题"摊开给 Lead 看。两条路径都要调，
    #     所以抽成函数（缓存命中那条分支会直接 return）。
    _report_relevance_spread(all_results, args.min_relevance)

    # 5c-1. v6.145：检索保真 —— 这一发查询，通道到底搜了什么
    #
    # 为什么要在这里说：实测 bing-html 收到多词查询时只按第一个词出结果，而页面
    # 回显的仍是整条查询、结果条数也正常（10 条）。下游看到的现象是"10 条全 unrated"，
    # 于是把病因写成"查询词太窄，换个说法"——用户照做三次，三次还打在同一个通道上。
    # 这一段的职责就是把"通道削词"和"词写得不好"分开说。
    # 顺序有讲究：必须排在 5c-2 语言诊断之前——那条诊断要引用这里的判定。
    query_fidelity = None
    if all_results:
        try:
            import q_fidelity
            query_fidelity = q_fidelity.assess_run(all_results)
            line = q_fidelity.one_line(query_fidelity)
            if line:
                print(line, file=sys.stderr)
            elif query_fidelity.get('n_groups'):
                bv = query_fidelity.get('by_verdict') or {}
                print(f"[CHECK] 检索保真：{query_fidelity['n_groups']} 组（引擎×查询）判定 "
                      f"ok {bv.get('ok', 0)} / 部分 {bv.get('partial', 0)} / "
                      f"只搜首项 {bv.get('degenerate', 0)} / 判不了 {bv.get('untestable', 0)}",
                      file=sys.stderr)
        except Exception as _exc:
            print(f'   [WARN] 检索保真判定跳过：{type(_exc).__name__}: {_exc}', file=sys.stderr)

    # 5c-2. v6.105：语言不匹配的诊断（中文查询 × 英文语料 → 判定器判不了）。
    #     工具不自动翻词（playbooks §1.6 已实测否决三条自动取词的路子），
    #     但必须把「为什么这批证据没有先后」和「怎么给词」说清楚。
    language_note = _report_language_mismatch(all_results, args.query,
                                              fidelity=query_fidelity)

    # 5c-3. v6.146：自治补救 —— 病灶判出来了，就**自己换通道重打一发**。
    #
    # 只对前两种病灶动手：`degenerate`（这一发被削词）与 `source_choice`（库类型不对）。
    # 它们的补救动作是确定的——同一句查询换一条通道，不需要用户再提供任何信息，
    # 也不需要新的判断。第三种（词太窄）**不动手**：换词是判断，词由 Lead 定
    # （references/playbooks.md §1.6 已实测否决三条自动取词的路子）。
    # 候选池与预算的理由写在 rescue.py 的模块文档里，这里只负责接线。
    rescue_report = None
    _rescue_reason = ''
    if language_note.get('source_choice'):
        _rescue_reason = 'source_choice'
    elif (query_fidelity or {}).get('degenerate_engines'):
        _rescue_reason = 'degenerate'
    if _rescue_reason:
        try:
            import rescue as _rmod
            import q_fidelity as _qf
            _disabled = ''
            if getattr(args, 'no_rescue', False):
                _disabled = '--no-rescue：只报病灶，不自动换通道'
            elif explicit_sources:
                _disabled = '你点名了 --sources，不自动换通道（免得违背你的指定）'
            _plan = _rmod.plan(
                _rescue_reason,
                used_engines=used_engines,
                available_engines=[e.get_name() for e in registry.get_all()],
                academic_engines=ACADEMIC_CORPUS_ENGINES,
                budget=int(getattr(args, 'rescue', 1) or 0),
                disabled_reason=_disabled)
            _tried, _added = 0, []
            for _name in list(_plan['targets']):
                _eng = registry.get(_name)
                if _eng is None or not _eng.has_capability('search'):
                    _plan['skipped'].append({'engine': _name, 'why': '没有 search 能力'})
                    continue
                if not _breaker_ok(_name):
                    _plan['skipped'].append({'engine': _name, 'why': '断路器 OPEN'})
                    continue
                _tried += 1
                print(f'[FIX] 换通道重打：{_name} ← 原样查询「{args.query}」', file=sys.stderr)
                try:
                    _got = _eng.search(
                        args.query, max_results=args.limit,
                        search_depth=getattr(args, 'search_depth', 'basic'),
                        time_range=getattr(args, 'time_range', '') or None,
                        **_domain_kwargs(_eng, args, domain_unsupported))
                except Exception as _exc:
                    print(f'   [WARN] {_name} 重打失败: {type(_exc).__name__}: {_exc}',
                          file=sys.stderr)
                    _got = None
                if _got is None:
                    unavailable.append(_name)
                    _plan.setdefault('outcomes', []).append(
                        {'engine': _name, 'state': 'unavailable'})
                    continue
                if not _got:
                    empty_engines.append(_name)
                    _plan.setdefault('outcomes', []).append(
                        {'engine': _name, 'state': 'empty'})
                    continue
                _stamp_lead_query(_got, args.query)
                for _r in _got:
                    try:
                        _r.craap_score = scorer.score(_r, query=args.query,
                                                      enable_llm=args.llm_score)
                    except Exception:
                        pass
                _kept, _dropped, _weak = filter_by_relevance(
                    _got, args.min_relevance, args.limit,
                    strict_anchor=getattr(args, 'strict_anchor', False))
                _seen = set()
                for _r in all_results:
                    _seen.add((str(getattr(_r, 'url', '') or '').strip(),
                               str(getattr(_r, 'title', '') or '').strip()))
                _fresh = []
                for _r in _kept:
                    _key = (str(getattr(_r, 'url', '') or '').strip(),
                            str(getattr(_r, 'title', '') or '').strip())
                    if _key in _seen:
                        continue
                    _seen.add(_key)
                    _fresh.append(_r)
                _plan.setdefault('outcomes', []).append(
                    {'engine': _name, 'state': 'done', 'raw': len(_got),
                     'kept': len(_kept), 'dropped': _dropped, 'fresh': len(_fresh)})
                if _fresh:
                    all_results.extend(_fresh)
                    score_queries.extend([args.query] * len(_fresh))
                    if _name not in used_engines:
                        used_engines.append(_name)
                    _added.extend(_fresh)
            _judge = None
            if _added:
                _after = _qf.assess_run(all_results)
                # 按**救援组**判，不按全局 ok 计数：真跑两跑，一跑判 fixed、
                # 一跑判 no_gain 并劝人「别再换通道」——可那一次明明救回了 10 条
                # gov.cn 原文，只是保真判 partial。判定器的无能不能说成通道没用。
                _judge = _rmod.judge(query_fidelity, _after,
                                     engines=list(_plan['targets']))
                if _judge.get('verdict') != 'unknown':
                    query_fidelity = _after
            _line = _rmod.one_line(_plan, _judge, added=len(_added), tried=_tried)
            if _line:
                print(_line, file=sys.stderr)
            # 换来的是**另一种语料**，不是同一批证据的更全版本。真跑形态：救回后
            # 20 条 = openalex 10 条中日韩期刊论文 + bing-academic 10 条 gov.cn 原文。
            # 不说清，报告里就会出现「论文」和「政策原文」混排当同一类证据引用——
            # 那比没有这条通道更糟（源头真实，用法造假）。
            if _added:
                from collections import Counter as _Counter
                _mix = _Counter(str(getattr(_r, 'engine', '') or '?') for _r in all_results)
                _parts = []
                for _n, _c in _mix.most_common():
                    _kind = ('论文/期刊' if _n in ACADEMIC_CORPUS_ENGINES
                             else '网页原文')
                    _parts.append(f'{_n} {_c} 条（{_kind}）')
                print('   ↳ 现在这批证据按引擎：' + '、'.join(_parts) +
                      ' —— 引用时按语料类型分开说，别把论文当政策原文', file=sys.stderr)
            rescue_report = {
                'enabled': bool(_plan['targets']) and not _disabled,
                'reason': _rescue_reason, 'targets': list(_plan['targets']),
                'skipped': list(_plan['skipped']), 'note': _plan['note'],
                'outcomes': list(_plan.get('outcomes') or []),
                'tried': _tried, 'added': len(_added),
                'verdict': (_judge or {}).get('verdict'),
                'rescued': bool((_judge or {}).get('rescued')),
                'detail': (_judge or {}).get('detail', ''),
            }
        except Exception as _exc:
            print(f'   [WARN] 自动换通道跳过：{type(_exc).__name__}: {_exc}', file=sys.stderr)

    # 5d. v6.83：主题锚词命中情况——**默认只报数不过滤**。详见 _report_anchor_hits。
    _report_anchor_hits(all_results, getattr(args, 'strict_anchor', False))

    # 6. 交叉验证
    verifier = CrossVerifier()
    verification = verifier.verify(all_results, query=args.query)
    print(f"[OK] 交叉验证: {len(verification.verified_claims)} 已验证, "
          f"{len(verification.single_source_claims)} 单源, "
          f"{len(verification.contradictions)} 矛盾",
          file=sys.stderr)

    # 6.5 落盘证据账本（v6.3：前移到反思循环之前——
    #     此前落盘在反思之后导致 evidence_sufficient/marginal 恒读空账本）
    if ledger:
        written = _write_ledger(ledger, all_results, verification, args.query,
                                auto_claim=args.auto_claim)
        print(f"[LEDGER] 落盘：{_ledger_summary(written)}", file=sys.stderr)

    # 6.55 v6.142：缺口回填（--drill N，默认 0＝不启用）。
    #     放在归属与反思**之前**：补进来的证据要参与后面的归属计数与反思判据，
    #     否则"这一轮补到了什么"下一段读不到，反思还在读旧账本。
    drill_report = None
    if int(getattr(args, 'drill', 0) or 0) > 0:
        drill_report = _drill_rounds(args, plan, ledger, chain, all_results, rs,
                                     domain_unsupported,
                                     breaker_ok=_breaker_ok,
                                     breaker_record=_breaker_record)

    # 6.6 v6.139：结果归属与三档计数 —— B1 的修复点。
    #
    # B1 的实况：findings_count 在 plan.py 声明为 0，全仓没有赋值语句，
    # 而 reflect._identify_gaps 拿它判"证据是否不足" → 每个叶子恒报"0 条"。
    # 这里在反思循环**之前**把计数写上，缺口判据第一次有真值。
    # 放在反思之前而不是之后：反思循环每轮都读它，放后面第一轮读到的还是 0。
    attribution = None
    if plan:
        try:
            from attribution import attribute, apply_counts
            attribution = attribute(plan, all_results, args.min_relevance)
            gap_leaves = apply_counts(plan, attribution)
            print(f'[ROUTE] 归属：{attribution.summary_line()}', file=sys.stderr)
            if gap_leaves:
                print(f'  相关证据仍不足的叶子 {len(gap_leaves)} 个'
                      f'（共 {len(attribution.per_leaf)} 个）：'
                      f'{", ".join(gap_leaves[:5])}', file=sys.stderr)
        except Exception as e:
            # 归属失败不该让整次检索白跑：证据集照出，只是缺口信号退回未知
            print(f'[WARN] 结果归属失败（缺口信号将不可用）: {e}', file=sys.stderr)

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
            if rs is not None:
                rs.note_round()
            print(f"[RUNNING] 反思轮 {round_num}: 覆盖率 {reflection.coverage_score:.0%}, "
                  f"{'需 Drill-down' if reflection.should_drill_down else '停止: ' + (reflection.stop_reason or '')}",
                  file=sys.stderr)
            if not reflection.should_drill_down:
                break
            if ledger is not None:
                prev_claims = len(ledger.claims())

    # 7.5 v6.141：收尾记账。缺口数取最后一轮的真值（不是 findings_count），
    # 并区分"缺口关了所以停"与"没得搜了缺口还开着"——后者必须是 no_more_tasks。
    if rs is not None:
        gaps_open = 0
        reflect_gaps = 0
        if reflections:
            last = reflections[-1]
            reflect_gaps = len(last.insufficient_topics) + len(last.coverage_gaps)
            if last.should_drill_down and not reflect_gaps:
                reflect_gaps = 1
        gaps_open = reflect_gaps
        # v6.142：drill 开着时，收尾缺口数以**账本判据**为准（它在跑完之后重算过一次），
        # 反思的 coverage 缺口是另一把尺子（按覆盖率算，不看账本落没落地）。
        # 两把尺子读数不同时必须都说出来，否则同一份运行会出现
        # "缺口回填：0 项，停因 gaps_closed" 与 "仍有 9 个开放缺口未关" 并列的怪相。
        if drill_report and drill_report.get('enabled'):
            ledger_gaps = len(drill_report.get('still_open') or [])
            gaps_open = ledger_gaps
            if reflect_gaps and reflect_gaps != ledger_gaps:
                print(f'[INFO] 两个缺口口径不一致：账本缺口 {ledger_gaps} 项（drill 判据）、'
                      f'覆盖率缺口 {reflect_gaps} 项（reflect 判据）。收尾结论按账本口径记，'
                      f'两者量的是不同东西——账本问"有没有证据落地"，覆盖率问"够不够多"',
                      file=sys.stderr)
        reason, detail = mid_stop or rs.stop_check(gaps_open=gaps_open,
                                                   queue_empty=True)
        rs.finish(reason, detail)
        print(rs.summary_line(), file=sys.stderr)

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

    # 6.6 v6.143：交付前的证据诊断（--support-report）。**只诊断不拦截**：
    # 三色与"还缺什么证据"是给 Lead 与用户看的话，不是门禁判据。门禁仍由
    # validate_report 承担，两者的分工写进 support_report 的模块注释。
    support_payload = None
    if getattr(args, 'support_report', False) and ledger is not None:
        try:
            import support_report as _sr
            prof = None
            prof_name = str(getattr(args, 'profile', '') or '')
            if prof_name:
                from profile import load_profile
                prof = load_profile(prof_name)
            support_payload = _sr.build(str(getattr(ledger, 'root', '')), None, prof)
            md = _sr.render_md(support_payload)
            out_dir = Path(args.output).parent if args.output else Path('.')
            target = out_dir / 'support_report.md'
            target.write_text(md, encoding='utf-8')
            print(f'[HEALTH] 证据诊断：{support_payload["headline"]} → {target}', file=sys.stderr)
            for line in support_payload['missing_lines'][:3]:
                print(f'   · {line}', file=sys.stderr)
        except Exception as exc:              # 诊断失败不该拖垮调研
            print(f'[WARN] 证据诊断未生成：{type(exc).__name__}: {exc}', file=sys.stderr)

    output_data = {
        'query': args.query,
        'depth': args.depth,
        'plan': _to_dict_safe(plan) if plan else None,
        'results': [r.to_dict() if hasattr(r, 'to_dict') else _to_dict_safe(r) for r in all_results],
        'verification': _to_dict_safe(verification),
        'reflections': [_to_dict_safe(r) for r in reflections],
        'used_engines': used_engines,
        # v6.139：归属结果进产出——"哪条落到哪个叶子、哪些没归属"必须可查，
        # 否则覆盖率的变化无法复算
        'attribution': attribution.to_dict() if attribution else None,
        # v6.105：语言不匹配的诊断也进产出（账本/报告读者看到的和回执一样）
        'language_note': _to_dict_safe(language_note),
        # v6.141：这次为什么停、花了多少额度、哪些任务还没打——报告读者与续跑
        # 都要它，不能只留在 stderr
        'run_state': rs.summary() if rs is not None else None,
        # v6.141：扇出任务表、覆盖率矩阵、每个任务的命中数——覆盖率的变化要能复算
        'fanout': fanout_report,
        # v6.142：缺口回填的完整交代（补了哪几类、补到没有、还缺什么），
        # 与 gaps.json 同源——两处内容必须一致，读者不必二选一
        'drill': drill_report,
        # v6.143：证据三色与"还缺什么证据"（只在 --support-report 时非空）
        'support': support_payload,
        # v6.144：盲区扫描结果（清单里哪些面没问过、要不要并进计划）与查询扩展
        # 交代（扩了几条、分别来自哪条轴）——报告读者要能看出"这次铺面铺到哪"
        'discovery': discovery_payload,
        'expansion': expand_payload,
        # v6.145：检索保真——"这一发查询有没有被通道削成首项"进产出，
        # 否则读者看到的只是"10 条结果全都判不了相关"，病因不可复算
        'query_fidelity': query_fidelity,
        'rescue': rescue_report,
    }

    # 9. 缓存
    if not args.no_cache:
        cache.set(cache_key, output_data)
        print(f"[PACKAGE] 已缓存（key: {cache_key[:8]}...）", file=sys.stderr)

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


# 语料是「论文/期刊」的引擎（Layer 1 学术直连那一类）。
#
# 为什么需要这张表：中文政策/补贴/认定/中试这类问句要的是**政策原文与地方文件**，
# 学术库里天然没有；命中不了不是"词写窄了"。真跑实测（2026-12-15）：问句
# 「技术转移 政策 中试平台 补贴」默认只走 openalex，回来 10 条中文期刊论文
# （「中韩移动支付平台技术架构与用户体验对比」「电力技术中节能技术应用」），
# 一条政策原文都没有，而老诊断把它写成「查询词太窄，换更具体的说法」——
# 用户照此改词，改多少次都还是打在同一个库里。这是「把源的病记到词的账上」。
#
# **故意不含 `bing-academic`**：它虽叫 academic，实际是通用网页索引的学术视图，
# 真跑能直出 gov.cn / miit.gov.cn 的政策原文（v6.145 实测 10 条里 8 条相关），
# 把它算成"论文库"反而会指向错误结论。
ACADEMIC_CORPUS_ENGINES = frozenset({
    'openalex', 'semantic-scholar', 'pubmed', 'europepmc', 'crossref',
    'arxiv', 'paper-search', 's2-citation-graph', 'unpaywall',
})


def _report_language_mismatch(results, query: str, fidelity: dict = None) -> dict:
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
           'foreign_corpus': [], 'same_script_corpus': [],
           'source_choice': False}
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
        print(f"[WEB] 语言不匹配：{engines} 的语料是外文（标题是外文），"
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
        # v6.145：同一批 unrated 有两个完全不同的病因，别再一律说"换词"。
        # 真跑实测：bing-html 收到「技术转移 政策」回来的是「技术」的词条页，
        # 10 条全 unrated —— 那时候词写得再具体也没用，病在通道把查询削成了首项。
        # 削词可能发生在**别的**引擎上：这里必须先确认被判 degenerate 的引擎
        # 就在这批 unrated 里，否则指路会指反（v6.145 实测：openalex 的 unrated
        # 被告知"换 bing-academic"，而削词的是 bing-html）。
        _deg_engines = set((fidelity or {}).get('degenerate_engines') or [])
        _same_engines = {e for e, _ in out['same_script_corpus']}
        _degenerate_here = (bool(_deg_engines) and bool(_deg_engines & _same_engines))
        if _degenerate_here:
            print(f"[SEARCH] 相关性判不了：{engines} 的语料是中文，却一个查询词都没命中 —— "
                  f"但**这次不是词的问题**：检索保真那一段已经认定这一发只搜了首项。"
                  f"换通道（--sources bing-academic）重打，而不是换说法。",
                  file=sys.stderr)
        elif all(e in ACADEMIC_CORPUS_ENGINES
                 for e, _ in out['same_script_corpus']):
            # 第三个病因（v6.145）：库是论文/期刊，问句要的是政策原文与地方文件。
            out['source_choice'] = True
            print(f"[TARGET] 源选错了：{engines} 的语料是**论文/期刊**，"
                  f"而这类问句要的是政策原文与地方文件 —— 库里本来就没有，"
                  f"不是词的问题。换源重打：--sources bing-academic（直出 gov.cn 落地页）"
                  f"或 --sources baidu-serp；只有确实要论文时才留在学术库。",
                  file=sys.stderr)
        else:
            print(f"[SEARCH] 查询词太窄：{engines} 的语料是中文（或看不出语种），"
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
    return (f"[WARN] 本轮用的是**降级链**（Layer {min(known)}+：{names}）—— "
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
        print(f"[CALC] 相关性分布（留下的 {len(rels)} 条）：{rels[0]:.0f} ~ {rels[-1]:.0f}，"
              f"中位 {mid:.0f}", file=sys.stderr)
        below = sum(1 for v in rels if v < threshold)
        if below:
            print(f"[WARN] 其中 {below} 条仍低于 {threshold} —— 过滤只保证"
                  f"「高相关的够数」，不保证「留下的都切题」。读证据时优先看分布上半段。",
                  file=sys.stderr)
    capped = sum(1 for r in (results or []) if (_craap_of_any(r) or {}).get('relevance_capped'))
    if capped:
        print(f"[INFO] {capped} 条相关性判定失效（封顶 0、grade=unrated）："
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
    print(f"[ATTACH] 主题锚词：{hit}/{len(results)} 条标题命中锚词", file=sys.stderr)

    if ratio < 0.25 and miss:
        # 命中率这么低，几乎不是「结果都不切题」，而是「这张表不覆盖你这个主题」。
        # 这条**加在**原有的未命中说明之上，不是替换它 —— 两层意思都要在，
        # 原句说的是「个别条目会漏」，这条说的是「整批都可能判据不适用」。
        print(f"   [WARN] 命中率只有 {ratio * 100:.0f}%——**这张锚词表很可能不覆盖你这个"
              f"主题**。实测它在金融/医学/法律三个领域是 0/155（对照的 RAG 主题 "
              f"96%），所以低命中通常说明判据不适用，不是检索没跑出东西。"
              f"别把这当成「结果都不相关」，也别为此开 --strict-anchor："
              f"那会让这个主题全军覆没，一份报告都产不出。", file=sys.stderr)
    if miss:
        mode = "已过滤（--strict-anchor）" if strict else "仅提示，未过滤"
        print(f"   未命中的 {len(miss)} 条（{mode}）：泛词捞进来的跨领域结果最常见。"
              f"不命中不等于不相关——主题只在正文体现的条目也会落在这里。",
              file=sys.stderr)


BRIEF_RESULT_CONTENT_CAP = 800
BRIEF_DIAGNOSTIC_FIELD_CAP = 1500
BRIEF_DIAGNOSTICS_TOTAL_CAP = 2000


def _brief_payload(data: Dict) -> Dict:
    """把 --format json 的大包压成子 Agent 选择证据所需的紧凑 JSON（v6.169.0，v6.170.0 收紧）。

    为什么要有这一层：`--format json` 的 25-35KB 输出里，子 Agent 真用来挑证据的
    results 只占 ~4-7KB，其余是 plan/verification/reflections/discovery 这些给
    Lead 看的大块。--brief 只丢大块、不丢小体量诊断（language_note /
    query_fidelity / rescue / run_state 等），结果只留标题/URL/摘要/来源/日期/
    相关性/可信分级(tier,tier_label)/正文状态/自报出处；摘要超 800 字截断并标
    content_truncated。它是输出视图，不是新证据层，也不改任何检索/判定逻辑。

    诊断预算是**双闸**：单字段序列化 ≤1500 字符、所有诊断合计 ≤2000 字符；超闸
    或序列化失败的字段进 omitted_fields（只记名），不让诊断反向撑爆 brief。
    0/False 这类假值按缺失处理（日期缺失即不写该键）；results 里的非 dict 条数
    记进 diagnostics.skipped_records，不静默丢。
    """
    heavy = {'query', 'depth', 'results', 'plan', 'verification', 'reflections',
             'used_engines', 'attribution', 'discovery', 'fanout'}
    top_query = str(data.get('query') or '')
    top_query_key = top_query.strip().lower()
    results = []
    skipped_records = 0
    nonstring_content = 0
    for r in (data.get('results') or []):
        if not isinstance(r, dict):
            skipped_records += 1
            continue
        craap = r.get('craap_score') if isinstance(r.get('craap_score'), dict) else {}
        raw_content = r.get('content')
        if isinstance(raw_content, str):
            content = raw_content
        else:
            content = ''
            if raw_content and raw_content not in (None, ''):
                nonstring_content += 1       # 只在非字符串且有内容时计数；0/False/[] 按缺失处理
        truncated = len(content) > BRIEF_RESULT_CONTENT_CAP
        item = {
            'title': r.get('title') or '',
            'url': r.get('url') or '',
            'content': content[:BRIEF_RESULT_CONTENT_CAP] + ('…' if truncated else ''),
        }
        if truncated:
            item['content_truncated'] = True
            item['content_chars'] = len(content)
        for key in ('source', 'engine', 'published_date'):
            val = str(r.get(key) or '').strip()
            if val:
                item[key] = val
        for src, dst in (('relevance', 'relevance'), ('total', 'total'), ('grade', 'grade'),
                         ('tier', 'tier'), ('tier_label', 'tier_label')):
            if craap.get(src) not in (None, ''):
                item[dst] = craap.get(src)
        if craap.get('relevance_reliable') is False:
            item['relevance_reliable'] = False
        if craap.get('relevance_capped'):
            item['relevance_capped'] = True
        for key in ('body_status', 'body_chars', 'fetch_error', 'declared_origin'):
            val = r.get(key)
            if val not in (None, '', 0):
                item[key] = val
        rq = str(r.get('query') or '').strip()
        if rq and rq.lower() != top_query_key:
            item['query'] = rq
        results.append(item)
    diagnostics: Dict = {}
    omitted = [
        k for k in sorted(heavy)
        if k not in ('query', 'depth', 'results', 'used_engines')
        and k in data and data.get(k) not in (None, {}, [], '')
    ]
    diag_chars = 0
    for key, val in data.items():
        if key in heavy or val is None or val == {} or val == [] or val == '':
            continue
        try:
            encoded = json.dumps(val, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            omitted.append(key)       # 序列化不了就不进诊断，记名即可
            continue
        cost = len(encoded) + len(str(key)) + 4      # 键名 + 引号/冒号/逗号的包装开销也计入
        if len(encoded) > BRIEF_DIAGNOSTIC_FIELD_CAP \
                or diag_chars + cost > BRIEF_DIAGNOSTICS_TOTAL_CAP:
            omitted.append(key)
            continue
        diagnostics[key] = val
        diag_chars += cost
    if skipped_records:
        diagnostics['skipped_records'] = skipped_records
    if nonstring_content:
        diagnostics['nonstring_content'] = nonstring_content
    payload: Dict = {
        'brief': 1,
        'query': top_query,
        'depth': data.get('depth') or '',
        'used_engines': data.get('used_engines') or [],
        'result_count': len(results),
        'results': results,
    }
    if diagnostics:
        payload['diagnostics'] = diagnostics
    if omitted:
        payload['omitted_fields'] = sorted(set(omitted))
    return payload


def _output_results(data, args, plan=None, results=None, verification=None, reflections=None,
                    options=None, ledger=None):
    """输出结果（v6.0：options/ledger 透传到报告生成）"""
    format = args.format

    def emit(text: str):
        """文本产物一律认 -o：以前只有 html 认，`--format json -o x.json` 会静默不落盘。"""
        if args.output:
            _write_out(text, args.output)
            print(f'[PACKAGE] {format} 输出已保存: {args.output}', file=sys.stderr)
        else:
            print(text)

    if format == 'json':
        if getattr(args, 'brief', False):
            # 紧凑 JSON：省缩进空白，仍保持可 json.loads 的单份文档
            emit(json.dumps(_brief_payload(data), ensure_ascii=False,
                            separators=(',', ':'), default=str))
        else:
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
            print(f"[PACKAGE] HTML 报告已保存: {args.output}", file=sys.stderr)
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
        f"<h1>[SEARCH] {html_lib.escape(query)}</h1>",
        f"<div class='engines'>[STATS] 使用引擎: {', '.join(used_engines)} | 结果数: {len(results)}</div>",
    ]

    if verification:
        verified = len(getattr(verification, 'verified_claims', []) or [])
        single = len(getattr(verification, 'single_source_claims', []) or [])
        contra = len(getattr(verification, 'contradictions', []) or [])
        html_parts.append(
            f"<div class='engines'>[OK] 交叉验证: {verified} 已验证, {single} 单源, {contra} 矛盾</div>"
        )

    for i, r in enumerate(results, 1):
        title = getattr(r, 'title', '') or (r.get('title', '') if isinstance(r, dict) else '')
        url = getattr(r, 'url', '') or (r.get('url', '') if isinstance(r, dict) else '')
        source = getattr(r, 'source', '') or (r.get('source', '') if isinstance(r, dict) else '')
        content = getattr(r, 'content', '') or (r.get('content', '') if isinstance(r, dict) else '')
        craap = getattr(r, 'craap_score', None) or (r.get('craap_score', {}) if isinstance(r, dict) else {})
        craap_total = craap.get('total', 0) if isinstance(craap, dict) else 0
        craap_grade = craap.get('grade', '') if isinstance(craap, dict) else ''

        html_parts.append("<div class='result'>")
        html_parts.append(f"<h3>{i}. {html_lib.escape(title)}</h3>")
        html_parts.append("<div class='meta'>")
        html_parts.append(f"[LINK] <a href='{html_lib.escape(url)}' target='_blank'>{html_lib.escape(url)}</a><br>")
        html_parts.append(f"[NET] 来源: {html_lib.escape(source)}")
        if craap_total:
            html_parts.append(f" | <span class='craap'>CRAAP: {craap_total}/100 ({craap_grade})</span>")
        html_parts.append("</div>")
        if content:
            # 截取前 500 字符避免过长
            display_content = content[:500] + ('...' if len(content) > 500 else '')
            html_parts.append(f"<div class='content'>{html_lib.escape(display_content)}</div>")
        html_parts.append("</div>")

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

def _start_run_state(args, query: str):
    """按 --run-state 建/续一份运行账；没给就返回 None（默认路径零影响）。

    为什么要模块级持有 `_ACTIVE_RUN_STATE`：中断处理只能在进程边界做。把
    `cmd_search` 整段包进 try/except KeyboardInterrupt 需要重排一百多行缩进，
    那种 diff 没法评审也容易被下一次改动打回原形；而"中断时把已跑的账落盘"
    又恰恰是 interrupted 这一项存在的理由。折中是只在 main() 那一个入口兜底，
    账本对象由模块级变量交出去。
    """
    global _ACTIVE_RUN_STATE
    path = getattr(args, 'run_state', None)
    if not path:
        return None
    from run_state import Budget, RunState, is_resumable, stop_reason_label
    st = RunState(path, budget=Budget.from_args(args), query=query)
    resumed_id = st.run_id
    prev_reason = st.stop_reason
    st.start()
    st.save()
    _ACTIVE_RUN_STATE = st
    if resumed_id:
        tail = ''
        if prev_reason:
            tail = (f'；上一次停在「{stop_reason_label(prev_reason)}」'
                    f'（{"可续跑" if is_resumable(prev_reason) else "不可续跑"}）')
        print(f'[FILES] 续跑 run {resumed_id}（{st.path}）{tail}', file=sys.stderr)
        done = sum(1 for t in st.tasks if t.state in ('done', 'empty', 'skipped'))
        if done:
            print(f'   已完成任务 {done} 条将跳过；未取到数据的任务会重打', file=sys.stderr)
    else:
        print(f'[FILES] 新建 run {st.run_id}（{st.path}）', file=sys.stderr)
    limits = st.budget.limits()
    print(f'   预算：{limits or "未设（不限）"}', file=sys.stderr)
    return st


_HOST_FORM = re.compile(r'[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+')
_PRIVATE_SUFFIX = ('.local', '.internal', '.lan', '.localhost', '.home.arpa')


def _is_declarable_host(raw) -> bool:
    """--allow-host 只收「公网域名」形态。

    拒掉 IP 字面量与内网名不是洁癖：被提示注入骗一句 `--allow-host 10.0.0.5`，
    就等于把内网拉进可达范围，而 L1 白名单存在的意义正是拦住这一步。
    """
    h = str(raw or '').strip().lower().lstrip('.')
    if not h or ':' in h or '/' in h:
        return False
    if re.fullmatch(r'[0-9.]+', h):          # IP 字面量
        return False
    if h == 'localhost' or h.endswith(_PRIVATE_SUFFIX):
        return False
    return bool(_HOST_FORM.fullmatch(h))


def _apply_allow_hosts(raw_hosts) -> list:
    """把 --allow-host 折成 DRUX_EGRESS_ALLOW（必须在任何请求之前调用）。

    为什么不直接改 `_EGRESS_ALLOW`：那是启动时固定的静态集合（L1/I2 的确定性来源），
    动它等于把防线变成可变状态。环境变量这条路仓库里已有先例
    （CRAWL4AI_URL / SEARXNG_URL），且测试钉住了「撤掉后同一主机必须被拒」。
    """
    items = []
    for chunk in (raw_hosts or []):
        items.extend(str(chunk).replace('，', ',').split(','))
    good, bad = [], []
    for h in items:
        h = h.strip()
        if not h:
            continue
        (good if _is_declarable_host(h) else bad).append(h.lower().lstrip('.'))
    if bad:
        print(f"[WARN] 忽略这些 --allow-host（不是公网域名，或指向内网/IP 字面量）: "
              f"{', '.join(bad)}", file=sys.stderr)
    if good:
        cur = os.environ.get('DRUX_EGRESS_ALLOW', '')
        os.environ['DRUX_EGRESS_ALLOW'] = ','.join(
            [c for c in (cur, ','.join(good)) if c])
    return good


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
    # v6.141：运行状态与预算四项。四个 --max-* 的 0 一律表示"不限"：
    # 0 当零额度会让默认参数直接停跑，那等于给所有人加了一个默认熄火的开关。
    parser.add_argument('--run-state', default=None, metavar='PATH',
                        help='运行状态落盘路径（json 文件或目录）。写入预算、计数器、'
                             '每个任务的命中数与停止原因；同一路径再跑一次即续跑'
                             '（已完成的任务不再重打）。默认关闭，不改变现有输出')
    parser.add_argument('--max-queries', type=int, default=0, metavar='N',
                        help='查询数预算（0=不限）。用尽即停，原因记为 budget_queries')
    parser.add_argument('--max-rounds', type=int, default=0, metavar='N',
                        help='轮次预算（0=不限）。与 --reflect-rounds 是两种东西：'
                             '那是"打算跑几轮"，这是"最多允许跑几轮"')
    parser.add_argument('--max-seconds', type=float, default=0, metavar='S',
                        help='墙钟时间预算（秒，0=不限）')
    parser.add_argument('--max-failures', type=int, default=0, metavar='N',
                        help='连续"没取到数据"的次数上限（0=不限）。引擎被限流时'
                             '每次查询都成功返回空、queries 预算照烧却一条结果没有，'
                             '只有这条能叫停并说清是环境坏了而不是主题没料')
    # v6.141：一次跑完扇出。默认关闭——请求量是叶子×facet×引擎，开不开由人决定。
    parser.add_argument('--auto-facets', action='store_true',
                        help='一次跑完「叶子问题 × facet × 引擎」的全部查询，替代人工'
                             '抄 --export-commands 逐条执行。需要计划（不能与 --no-plan 同用）；'
                             '查询词语言与引擎不匹配的组合会跳过并报数')
    parser.add_argument('--concurrency', type=int, default=4, metavar='N',
                        help='扇出并发数（默认 4，硬上限 8）。结果顺序仍按任务表，'
                             '与哪个线程先回来无关')
    # v6.141 W5：域名黑白名单。只有声明了 domain_filter 能力的源能兑现，
    # 其余源必须明说"这条限定没生效"——静默忽略会让人以为已经限定在某站了。
    parser.add_argument('--no-fanout', action='store_true',
                        help='关掉默认扇出，退回只搜主题一次。'
                             'standard 及以上默认扇出（叶子×facet×引擎）；关掉后每个子问题'
                             '都拿不到自己的词面证据，结果会全部记成"主题相关但分不出属于'
                             '哪个子问题"——那是诚实的，但报告会很薄')
    parser.add_argument('--sparse-tasks', action='store_true',
                        help='规则驱动的稀疏调度：每个叶子先保底一条，剩余额度按缺口优先级'
                             '（critical > important > optional）补，同一 facet 最多换 3 个引擎'
                             '后标 exhausted。与 --auto-facets 的差别是"不铺满笛卡尔积再截断"；'
                             '隐含 --auto-facets')
    parser.add_argument('--include-domain', action='append', metavar='DOMAIN',
                        help='只在这些域名内检索（可重复）。目前仅 tavily 支持；'
                             '其它源会打一条"该源不支持域名限定"的提示，不会静默吞掉')
    parser.add_argument('--exclude-domain', action='append', metavar='DOMAIN',
                        help='排除这些域名（可重复）。同上，仅 tavily 支持')
    # v6.142：缺口回填。默认 0＝不启用（输出与改动前逐字节一致）；>0 是轮次上限。
    # 三条前置没满足就退出 2，不许降级成空跑：没有账本/没有 claim 时
    # "缺口"无从判断，硬跑等于把"我没判据"包装成"我补过了"。
    parser.add_argument('--drill', type=int, default=0, metavar='N',
                        help='缺口回填轮数上限（默认 0＝不启用）。按账本真值判三类缺口'
                             '（A 叶子无 claim / B claim 只有 1 个独立注册域 / C claim 为 '
                             'conflict），每类每项最多 2 条定向查询，补到的证据增量入账并'
                             '落 gaps.json。需要同时给 --ledger 与 --auto-claim，且不可与 '
                             '--no-plan 同用')
    # v6.142：退避重试。真跑实测：同一引擎连打 9 发后开始稳定返 None，而同一批
    # 查询隔十几秒单独跑就正常（各回 5 条）——那是频控冷却，不是"没资料"。
    parser.add_argument('--drill-retries', type=int, default=1, metavar='N',
                        help='一轮定向查询里"没取到数据"的那几条，退避后重试几次'
                             '（默认 1；0＝不重试，行为与无此参数一致）')
    parser.add_argument('--drill-backoff', type=float, default=10.0, metavar='SEC',
                        help='退避秒数（默认 10；0＝立刻重试，仅用于测试）')
    # v6.146：自治补救。病灶（通道削词 / 库类型不对）判出来后，自己换通道重打一发。
    # 默认开启、预算 1：补救动作是**确定的**（同一句查询换一条通道），不需要用户
    # 再给信息；而换一条仍不合格说明这题在本机通道上就是缺，继续换只是把同一次
    # 失败重演（耗时翻倍），所以不做自动重试。
    parser.add_argument('--rescue', type=int, default=1, metavar='N',
                        help='判出「通道削词 / 库类型不对」后自动换通道重打的条数上限'
                             '（默认 1；0＝只报病灶不动手）')
    parser.add_argument('--no-rescue', action='store_true',
                        help='只报病灶，不自动换通道重打（默认会换：补救动作是确定的）')
    # v6.143：交付前的证据诊断。只诊断不拦截——把"每条结论的底子有多硬"与
    # "还缺什么证据"写成一份 support_report.md，落到输出目录。不带此参数时
    # 产出与改动前逐字节一致（`support` 字段为 null）。
    parser.add_argument('--support-report', action='store_true',
                        help='生成证据诊断（三色 + 缺什么证据 + 正文越界提示），'
                             '写入输出目录的 support_report.md。需要 --ledger；'
                             '**这不是门禁**，门禁仍是 validate_report')
    parser.add_argument('--profile', default='', metavar='NAME',
                        help='套用领域研究协议（目前有 policy）。协议给必查项三态'
                             '与默认 claim 类型；与 --support-report 同用才出「协议必查项」段')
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
    # v6.144：两条腿——补盲区（问题树里根本没那条）与扩查询（一条子问题多打几个面）。
    # 都默认只诊断；下面两个参数才是"真动手"。
    parser.add_argument('--discovery-apply', type=int, default=0, metavar='N',
                        help='把 ≤N 条盲区候选子问题并入计划后再扇出（默认 0=只报告）。'
                             '清单是行业无关的通用表，所以要不要加由你定')
    parser.add_argument('--expand-queries', action='store_true',
                        help='按语义/语言/来源三轴给每个叶子扩查询词并一起扇出'
                             '（默认只跑原 facet）')
    parser.add_argument('--expand-max', type=int, default=0, metavar='K',
                        help='每个叶子最多扩 K 条（默认 6；0 取默认值）')
    parser.add_argument('--route', action='store_true',
                        help='仅展示路由分析结果（不执行搜索）')

    # 输出
    parser.add_argument('--format', '-f', default='html',
                        choices=['html', 'markdown', 'json', 'csv'],
                        help='输出格式（v4 默认 html，含 Mermaid 图表）')
    parser.add_argument('--brief', action='store_true',
                        help='仅与 --format json 同用：紧凑 JSON（只留结果与诊断摘要，'
                             '丢 plan/verification/reflections 等大块；子 Agent 派单用它省 token）')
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
    parser.add_argument('--fetch-bodies', choices=['auto', 'all', 'off'],
                        default='auto', metavar='MODE',
                        help='判定前补全候选正文：auto=只抓网页候选、学术库按摘要判（默认）；'
                             'all=连学术库落地页一起抓；off=不抓，判定只用引擎摘要')
    parser.add_argument('--fetch-limit', type=int, default=0, metavar='N',
                        help='最多补全多少条候选正文（0=按档位：quick 12 / standard 40 / '
                             'deep 60 / extreme 80；all 模式下不限）')
    parser.add_argument('--fetch-budget', type=int, default=0, metavar='SEC',
                        help='正文补全总预算秒数（0=按档位：quick 45 / standard 120 / '
                             'deep 180 / extreme 240），超了即停，剩余按原摘要判')
    parser.add_argument('--fetch-timeout', type=int, default=10, metavar='SEC',
                        help='单条正文抓取超时秒数（默认 10）')
    parser.add_argument('--allow-host', action='append', default=None, metavar='DOMAIN',
                        help='显式放行哪些域名可以抓正文（可多次/逗号分隔，后缀匹配）。'
                             'L1 出口白名单默认只放行检索端与学术库；政策站等正文站必须由用户'
                             '在启动时声明——绝不从候选 URL 反推。内网名与 IP 字面量会被忽略')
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
    # v6.161.0：可选计划确认记录（咨询性 artifact，不设硬门、默认不改变行为）
    parser.add_argument('--plan-confirm', default=None,
                        choices=['pending', 'confirmed', 'adjusted', 'rejected'],
                        help='可选：把计划确认状态写入 --output 的计划 JSON（不设门禁）')
    parser.add_argument('--plan-confirm-notes', default='',
                        help='可选：计划确认备注（与 --plan-confirm 一起落盘）')
    # v6.128（X-D18 派单命令自动化）：导出每个子问题的 facets 命令清单为 JSON
    parser.add_argument('--export-commands', action='store_true',
                        help='导出每个子问题的分类型查询命令清单为 JSON 文件（与 --plan-only 联用）')
    parser.add_argument('--proxy', help='HTTP 代理地址')

    args = parser.parse_args()
    if getattr(args, 'brief', False) and args.format != 'json':
        print('[ERROR] --brief 只能与 --format json 同用（当前 --format '
              f'{args.format}）；它是 JSON 输出视图，不改变其他格式', file=sys.stderr)
        sys.exit(2)
    if getattr(args, 'brief', False) and any(
            getattr(args, flag, False) for flag in
            ('plan_only', 'route', 'probe', 'list', 'export_commands')):
        # 这些路径不经过 _output_results，--brief 无从生效；明说比静默忽略好
        print('[WARN] --brief 仅作用于检索结果的 --format json 输出；'
              '当前是 --plan-only/--route/--probe/--list/--export-commands 旁路，本参数被忽略',
              file=sys.stderr)
    # v6.148：正文补全要抓的站点，只能由**用户在启动时**显式声明。
    # L1 出口白名单的红线是「不许由检索到的内容决定能访问谁」——所以这里
    # 只认命令行/环境变量给出的域名，绝不从候选 URL 反推。
    _grant = _apply_allow_hosts(getattr(args, 'allow_host', None))
    if _grant:
        print(f"[OPEN] 出口白名单：本轮显式放行 {', '.join(_grant)}"
              f"（--allow-host，启动时固定；只影响能不能抓正文，不改任何判定）",
              file=sys.stderr)
    # v6.57 P0：DRUX_RETRIEVER 环境变量作为 --sources 的回退默认值——
    # 子 Agent 不带 CLI 参数也能继承 Lead 的引擎选择（GPT-Researcher 的
    # RETRIEVER=tavily,arxiv 模式对齐，见对比报告 v6.54 P0 建议）
    if not args.sources:
        args.sources = os.environ.get('DRUX_RETRIEVER', '').strip() or None

    # 设置代理
    if args.proxy:
        os.environ['HTTP_PROXY'] = args.proxy
        os.environ['HTTPS_PROXY'] = args.proxy
        print(f"[WEB] 使用代理: {args.proxy}", file=sys.stderr)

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
            print("[FAIL] --route 需要指定查询", file=sys.stderr)
            sys.exit(1)
        cmd_route(args, registry)
        return

    if args.plan_only:
        if not args.query:
            print("[FAIL] --plan-only 需要指定调研主题", file=sys.stderr)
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
    try:
        main()
    except KeyboardInterrupt:
        # v6.141：中断也要留账，否则下次续跑看到的是上一次干干净净的 completed，
        # 把"被打断了"读成"跑完了"。这里不复位信号，也不吞掉 130 退出码语义。
        _st = globals().get('_ACTIVE_RUN_STATE')
        if _st is not None and not _st.stop_reason:
            try:
                _st.finish('interrupted', '收到中断信号（Ctrl-C）；已完成部分可续跑')
                print(_st.summary_line(), file=sys.stderr)
            except Exception:
                pass
        raise SystemExit(130)
