"""probe.py — 引擎功能自检。

可用性判定必须是"真拿到结果"，而不是"域名能连通/环境变量在"。

真实故障：gitee 匿名请求恒返回 []、modelscope 搜索端点已 404，但 is_available()
只看 socket 能否连上 443 —— --list 全绿、Phase 0 环境门放行死引擎，
调研跑到后半程才发现没数据。

反向故障（v6.16.3 修的那半）：闸门也不能让"连通性猜的 False"抢在功能探针前面。
实测 openalex 因 is_available() 超时被记成"依赖/服务未就绪"，真正的探针根本没跑，
环境于是少算一个源（7 而非 8）；semantic-scholar 同样超时，却因为 config_keys 里
挂着可选的 S2_API_KEY 而被报成"缺少配置"，把用户支去申请一个不需要的 key。
所以这里只按"必需配置齐不齐"拦人（missing_required_config），拦不住的统统真探一次，
失败原因取自实际 HTTP 状态。
"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Tuple

from engines.base import missing_required_config

STATUS_OK = 'ok'              # 探到结果
STATUS_EMPTY = 'empty'        # 可调通但 0 结果（契约变更/需授权）
STATUS_FAILED = 'failed'      # 引擎不可用或抛异常
STATUS_SKIPPED = 'skipped'    # 非搜索类引擎（lookup/详情）
STATUS_AGENT_ONLY = 'agent_only'  # 脚本层根本取不到数据，只有 Agent 调工具才有

# 探针查询：按引擎定制（学术/医学引擎用通用词会假阴性），同时充当"可探针注册表"
# —— 不在此表里的引擎（MCP/全局 skill 封装）由各自的 is_available() 负责。
#
# 登记范围＝"脚本层真能拿到结果"的引擎。MCP 类（下表末尾 5 个）自 v6.9 起也纳入：
# 它们不探就等于闸门看不见，实测有用户 5 个 MCP 一个没连还照样开跑。
# 但 skill 封装类（last30days/oss-finder/agent-reach/sciverse/context7/defuddle）
# 与内置类（websearch/webfetch）**不能登记**：它们的 search() 在脚本层恒返回 None
# （数据只有 Lead 调 Skill/内置工具才拿得到），探它们＝往闸门里灌假失败。
# 这类引擎由 agent_invoked() 单独认档（[AGENT]），--sources 点名它们也不判"坏了"——
# 实测未分档前，--probe --sources websearch,oss-finder 回的是 rc=1「不要开始调研」。
PROBE_QUERIES: Dict[str, str] = {
    # Layer 1 学术直连
    'openalex': 'retrieval augmented generation',
    'semantic-scholar': 'retrieval augmented generation',
    'pubmed': 'diabetes',
    'europepmc': 'diabetes',   # 与 pubmed 同词；该接口对常用医学词命中量级够（实测 'hallucination' hitCount 21499）
    'crossref': 'retrieval augmented generation',   # 实测本机直发 HTTP 200，total-results 259784
    'arxiv-fulltext': 'cat:cs.CL',   # 宽查询（如 transformer）实测被 arXiv 判 406，探针用分类查询
    's2-citation-graph': 'retrieval augmented generation',  # search() 委托 S2，实测匿名被 429 限流
    'epo-ops': 'ti=battery',   # v6.158.28：OPS 用 CQL，裸词会当全文查；ti= 是它认的字段写法
    'yuanbao': '人工智能 最新进展',   # v6.158.31：元宝搜索（腾讯云 WSA，需 TENCENTCLOUD_WSA_APIKEY）
    # Layer 1 MCP（要连 server；单次预算见 MCP_PROBE_BUDGET）
    'tavily': 'retrieval augmented generation production',
    'firecrawl': 'python web scraping framework',
    'bing-hasdata': '人工智能 最新进展',   # v6.158.33：Bing MCP（HasData，需 HASDATA_API_KEY）
    'open-websearch': 'python packaging',
    'arxiv': 'cat:cs.CL',   # 必须分类式：裸关键词查询实测单发也被 arXiv 判 406
    'paper-search': 'graph neural network',
    # Layer 2 平台 / GitHub / 国内源
    'gitee': 'vector database',
    'github-deep-search': 'rag',
    'github-code-search': 'RetrievalQA',
    'baidu-serp': '向量数据库 开源',
    'sogou-weixin': '大模型微调实践',
    'sogou-zhihu': 'LangChain 怎么样',
    'baidu-xueshu': 'transformer 注意力机制',
    # Layer 2 市场/注册表（v6.101：skills.sh/smithery + npm/crates/GitLab）
    # 市场语义搜索吃自然语言短句；注册表关键词搜索用通用词即可
    'skill-market': 'deep research',
    'oss-registry': 'deep research',
    # Layer 4 降级
    'duckduckgo': 'python',
    'baidu-html': 'python',
    'bing-html': 'python',
    # v6.145：学术端点。它和 bing-html 不共用限流桶（同域不同端点），故不进 ENGINE_FAMILY
    # 必须给多词中文：这个端点在单词/英文泛词上回的是必应自己的实体卡（`/academic/profile?id=…`，已按站内页过滤），探针会误报 0 条
    'bing-academic': '技术转移 政策',
    'searxng': 'python',
}

# 同族 = **共用同一个限流桶**，不只是同一个域名。
#
# v6.68.0 第一版按域名配对（s2/arxiv/baidu/bing/github），并归因成"探针自己把上游打
# 限流"。**那个归因是错的，实测否掉了**：
#   · 单发 `semantic-scholar`（前面零调用）→ 429
#   · 30 秒后单发 `s2-citation-graph`      → [OK] 5 条
# 既不是同族连发，也不是"共享配额耗尽"（配额 30 秒后就恢复了）。真相是**端点不同、
# 限流桶不同**：`SemanticScholarEngine.SEARCH_URL` 打 `graph/v1/paper/search`
# （S2 官方限流最严的端点，匿名单发即拒），而 `CitationGraphEngine` 走
# `recommendations/v1`，宽松得多。同域 ≠ 同桶。
#
# 所以这里只保留**确实共享配额**的两对：GitHub 两个引擎吃同一个 GITHUB_TOKEN 的
# 5000/h 配额；百度两个直连解析打同一个 IP。arxiv 那对拆掉——MCP server 与
# HTTP 直连是两条通道，各有各的限流。
ENGINE_FAMILY: Dict[str, str] = {
    'github-deep-search': 'github-token-quota',
    'github-code-search': 'github-token-quota',
    'baidu-serp': 'baidu-ip',
    'baidu-html': 'baidu-ip',
}
FAMILY_GAP_SECONDS = 3.0

# 端点级的限流说明：这类不是"没配好"，也不是被同族连发打坏的，重试再多次都一样。
# 实测（2026-10-11）：`semantic-scholar` 匿名单发即 429，同域的 `s2-citation-graph`
# 却能正常出 5 条——差别只在端点（paper/search vs recommendations）。
S2_PAPER_SEARCH_NOTE = (
    'Semantic Scholar 的 graph/v1/paper/search 端点对匿名请求限流极严，'
    '**单发也会被拒**（实测 2026-10-11：前面零调用时直接探这一条，仍回 429）。'
    '所以"等 90 秒再重跑"对它无效——等的不是时间，是 key。'
    '同域的 s2-citation-graph 走的是 recommendations/v1（限流宽松），'
    '紧接着连发时也会被拖成 429、隔开 30 秒单发则正常出 5 条。'
    '要稳定用本条请配 Semantic Scholar API key，或改用 arxiv/openalex/crossref '
    '这类同层替代源')

# MCP 引擎走 npx/uvx 冷启动，不给预算就能把整轮自检拖死（实测旧实现单次调用 60s 起）
# 单个 MCP 源整场会话预算（握手 + 一次工具调用）。本机实测冷启动握手：
# open-websearch 19.2s、paper-search 10.1s、arxiv 1.3s；再加一次真实搜索的耗时，
# 25s 会把已经配好的 npx 源判成"超时"——这不是源坏了，是预算比真实启动还短。
# v6.160.0：可用 DRUX_MCP_PROBE_BUDGET 覆盖（默认 45s 不变；非正数/非数字回落 45）
def _env_probe_budget(default: float = 45):
    import os as _os
    raw = _os.environ.get('DRUX_MCP_PROBE_BUDGET', '').strip()
    if not raw:
        return default
    try:
        val = float(raw)
    except ValueError:
        return default
    if val <= 0:
        return default
    return int(val) if val.is_integer() else val


MCP_PROBE_BUDGET = _env_probe_budget()

# 查详情类引擎的功能探针：{引擎名: (方法名, 已知 id)}。
# 它们没有 search 能力，走上面那张表会被一律判 SKIPPED——实测 32 个源里真盲区就是这 2 个
# （另有 8 个是 agent_invoked() 认档的 [AGENT] 封装源，1 个要先配 key，都不算盲区）。
# 不登记就等于闸门对"这两个源今天出不导出数据"完全没有观测；登记了就得真发一次请求，
# 所以参数用的是查得到、且不会随时间失效的固定 id。
LOOKUP_PROBES: Dict[str, Tuple[str, str]] = {
    'unpaywall': ('search_by_doi', '10.1038/nature12373'),   # Nature 经典 DOI
    'modelscope': ('search', 'Qwen/Qwen2-7B-Instruct'),      # 模型卡详情（无关键词搜索端点）
}


def probe_lookup(engine) -> Dict[str, Any]:
    """对查详情类引擎发一次"给已知 id 应当回数据"的真实请求。"""
    name = engine.get_name()
    method_name, arg = LOOKUP_PROBES[name]
    call = getattr(engine, method_name, None)
    if call is None:
        return {'engine': name, 'status': STATUS_FAILED, 'count': 0,
                'note': f'登记表要求调 {method_name}()，引擎上没有这个方法',
                **_meta_fields(engine)}
    try:
        out = call(arg)
    except Exception as e:
        return {'engine': name, 'status': STATUS_FAILED, 'count': 0,
                'note': f'{method_name}() 抛异常: {e}', **_meta_fields(engine)}
    if out is None:
        return {'engine': name, 'status': STATUS_FAILED, 'count': 0,
                'note': f'{method_name}({arg!r}) 没取到数据（通道问题，不是"查无此项"）',
                **_meta_fields(engine)}
    count = len(out) if isinstance(out, (list, tuple)) else (1 if out else 0)
    first = ''
    if isinstance(out, (list, tuple)) and out:
        first = str(getattr(out[0], 'title', ''))[:60]
    elif isinstance(out, dict):
        first = str(out.get('title') or out.get('name') or '')[:60]
    status = STATUS_OK if count else STATUS_EMPTY
    return {'engine': name, 'status': status, 'count': count,
            'note': f'查详情探针 id={arg!r}' + (f'｜{first}' if first else ''),
            'probe_query': arg, **_meta_fields(engine)}

DEFAULT_PROBE_QUERY = 'python'


def resolve_probe_query(engine) -> str:
    """引擎自带 probe_query > PROBE_QUERIES 登记 > 通用兜底。"""
    explicit = getattr(engine.metadata, 'probe_query', '') or ''
    return explicit or PROBE_QUERIES.get(engine.get_name()) or DEFAULT_PROBE_QUERY


def probeable_engines(engines: List[Any]) -> List[Any]:
    """默认探针范围＝PROBE_QUERIES（关键词检索）+ LOOKUP_PROBES（查详情）登记过的引擎。"""
    covered = set(PROBE_QUERIES) | set(LOOKUP_PROBES)
    return [e for e in engines if e.get_name() in covered]


def classify_probe(results: Optional[list]) -> str:
    """None=失败/不可用；[]=可调通但 0 结果；非空=正常。"""
    if results is None:
        return STATUS_FAILED
    return STATUS_OK if results else STATUS_EMPTY


# 数据只有 Agent 亲自调工具才拿得到的引擎：skill 封装层 + 宿主内置层。按实现模块判
# （与 engine_kind 同一手法）——这两层的 search() 写死返回 None，探它们等于把
# "脚本看不见" 报成 "引擎坏了"。
AGENT_ONLY_MODULES = ('skill_engines', 'builtin')


def agent_invoked(engine) -> bool:
    return any(m in (type(engine).__module__ or '') for m in AGENT_ONLY_MODULES)


def agent_engine_inventory(engines: List[Any]) -> List[Dict[str, Any]]:
    """把「只有 Agent 亲自调才拿得到数据」的引擎逐个对盘：装了没有、装在哪。

    v6.158.25：旧行为里 --probe 只列 probeable_engines（脚本层能出数据那批），
    skill 引擎（context7/oss-finder/sciverse/agent-reach/defuddle/last30days）与
    内置 WebSearch/WebFetch 根本不出现；--plan-only 又把被摘掉的它们统称
    「配置没就绪」。实测 6 个 skill 全装在 ~/.agents/skills（其它 agent 的共享
    skill 目录），却被一句「配置没就绪」误报成没装。

    这里只做磁盘事实核查（skill_install_path 找到 SKILL.md 才算装），不猜、不断言：
      - skill 引擎：installed True/False + path
      - 宿主内置引擎：installed None（脚本层没有可查的安装物，取决于宿主）
    """
    rows: List[Dict[str, Any]] = []
    for engine in engines:
        if not agent_invoked(engine):
            continue
        name = engine.get_name()
        module = type(engine).__module__ or ''
        row: Dict[str, Any] = {'engine': name, 'kind': 'builtin', 'installed': None,
                               'path': '', 'note': ''}
        if 'skill_engines' in module:
            row['kind'] = 'skill'
            try:
                from engines.skill_engines import skill_install_path
                path = skill_install_path(name)
            except Exception:
                path = None
            row['installed'] = path is not None
            row['path'] = str(path) if path else ''
            row['note'] = (
                f'skill 已安装：{path}（脚本层探不到，需 Agent 亲自调用）' if path
                else 'skill 未安装（.agents/.claude/.trae-cn/.qoder 等 skill 目录都没找到）')
        else:
            row['note'] = ('宿主内置工具（如 WebSearch/WebFetch）：脚本层探不到，'
                           '是否有此工具取决于宿主')
        rows.append(row)
    return rows


def _reset_http_error() -> None:
    """每个引擎开探前清台：LAST_HTTP_ERROR 是模块全局，不清就会把上一个引擎的
    429/406 安到下一个（实测 oss-finder 被报成 HTTP 429 rate limited）。"""
    try:
        from engines import fallback as _fb
        _fb._clear_http_error()
    except Exception:
        pass


def _meta_fields(engine) -> Dict[str, Any]:
    """闸门要按层与能力判独立性、按通道说指引，报告里必须带上元数据。"""
    meta = engine.metadata
    return {'layer': meta.layer, 'config_keys': list(meta.config_keys),
            'requires_config': meta.requires_config,
            'caps': list(meta.capabilities), 'kind': engine_kind(engine)}


def probe_engine(engine, query: str = '', max_results: int = 3) -> Dict[str, Any]:
    """对单个引擎做功能探针。"""
    name = engine.get_name()
    meta = engine.metadata

    if not engine.has_capability('search'):
        if name in LOOKUP_PROBES:
            return probe_lookup(engine)
        return {'engine': name, 'status': STATUS_SKIPPED, 'count': 0,
                'note': '非搜索类引擎（lookup/详情），未登记查详情探针',
                **_meta_fields(engine)}

    if agent_invoked(engine):
        note = '脚本层取不到数据：只有 Agent 亲自调用对应工具才有结果'
        if 'skill_engines' in (type(engine).__module__ or ''):
            try:
                from engines.skill_engines import skill_install_path
                _p = skill_install_path(name)
            except Exception:
                _p = None
            note = (f'skill 已安装（{_p}）→ 只能由 Agent 亲自调用，脚本层不出数据' if _p
                    else 'skill 未安装（.agents/.claude 等 skill 目录未找到）→ 先装 skill')
        return {'engine': name, 'status': STATUS_AGENT_ONLY, 'count': 0,
                'note': note, **_meta_fields(engine)}

    missing = missing_required_config(meta)
    if missing:
        return {'engine': name, 'status': STATUS_FAILED, 'count': 0,
                'note': f'缺少配置: {", ".join(missing)}', **_meta_fields(engine)}

    q = query or resolve_probe_query(engine)
    kwargs: Dict[str, Any] = {}
    if engine_kind(engine) == 'mcp':
        # MCP 走 npx/uvx 冷启动，不给预算就能把整轮自检拖死
        kwargs['mcp_timeout'] = MCP_PROBE_BUDGET

    def _attempt() -> Tuple[str, str, List[Any]]:
        _reset_http_error()
        try:
            res = engine.search(q, max_results=max_results, **kwargs)
        except Exception as exc:          # 引擎异常不得当成"可用"
            return STATUS_FAILED, f'探针异常: {exc}', []
        st = classify_probe(res)
        if st == STATUS_OK:
            first = res[0]
            return st, (first.title or first.url or '')[:60] + _body_hint(res) \
                     + _unprobed_caps_hint(engine), res
        if st == STATUS_EMPTY:
            return st, '可调通但 0 结果（查询词无命中，或端点契约变更/需授权）', []
        return st, f'引擎返回 None（{_failure_reason(engine)}）', []

    status, note, results = _attempt()
    # npx/uvx 冷启动首轮在下包，45s 起不来是预期内的；只多给一发，两次都算不清就照实判坏
    if (status == STATUS_FAILED and engine_kind(engine) == 'mcp' and '超时' in note):
        status, note, results = _attempt()
        if status == STATUS_OK:
            note += '（首轮冷启动超时，重探才出数据＝包已下好，后面会快）'
        else:
            note += (f'（两次都在 {MCP_PROBE_BUDGET}s 预算内超时）'
                     '先跑 bash scripts/setup-mcp.sh --core 预热再重测（无 bash/Windows：'
                     '用 scripts/mcp_config_writer.py 逐条注册，见 SKILL.md §13.1）')
    return {'engine': name, 'status': status, 'count': len(results or []),
            'note': note, 'query': q, **_meta_fields(engine)}


# 探针只发 search() 一发；这些能力要靠另一次调用才验得到
UNPROBED_CAPS = ('fulltext', 'latex', 'extract', 'citation_graph')


def _unprobed_caps_hint(engine) -> str:
    """声明了"检索之外"的能力时，回执要点名本次没测它——[OK] 不等于全文通道今天可用。

    实测缺陷清单 A3：arxiv-fulltext 的 search() 只回元数据，正文要 download_pdf/fetch_latex
    另发；探针 [OK] 被读成"连正文都拿到了"，Lead 于是把逐字引用的活派给一条只出元数据的通道。
    """
    caps = [c for c in UNPROBED_CAPS if engine.has_capability(c)]
    if not caps:
        return ''
    return f'｜未测 {"、".join(caps)}（要另发一次调用才算验过）'


def _body_hint(results) -> str:
    """把"出得来条目"与"出得来正文"分开印——[OK] 不等于能取到逐字引文。

    实测缺陷清单 A1：open-websearch 探针 [OK] 而每条只有标题（content 全空），
    Lead 据此派下"取原文逐字引文"的活，一整轮白跑。
    闸门仍按"出得出数据"计数（只有标题的源确实出了数据），这里只补一句事实。
    """
    total = len(results)
    with_body = sum(1 for r in results if (getattr(r, 'content', '') or '').strip())
    if with_body == total:
        return ''
    if not with_body:
        return f'｜正文 0/{total}：只有标题和链接，逐字引文要另开抓取通道'
    return f'｜正文 {with_body}/{total}'


def _failure_reason(engine) -> str:
    """失败要报得出"为什么"：MCP 的原因在 client 手里（握手/超时/起不来），
    直连 HTTP 的原因在 fallback 里——拿错边就会把超时说成服务未就绪。"""
    return (str(getattr(getattr(engine, '_client', None), 'last_error', '') or '')
            or _last_http_error())


NO_REASON_NOTE = ('未记录失败原因（引擎自行返回 None 且没留下 HTTP 错误）'
                  '—— 别当成"缺依赖"去装包，先单跑一次看它报什么')


def _last_http_error() -> str:
    """取底层 HTTP 失败原因（HTTP 406 / URLError / …），让报告说得出"为什么不可用"。

    没有记录时照实说"未记录"。旧实现在这里回落到"依赖/服务未就绪"：那是猜的，
    而用户会照着去 pip install——实测 12 个不可用源里 5 个吃的是这句假原因。
    """
    try:
        from engines import fallback as _fb
        return getattr(_fb, 'LAST_HTTP_ERROR', '') or NO_REASON_NOTE
    except Exception:
        return NO_REASON_NOTE


def summarize(reports: List[Dict[str, Any]]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for r in reports:
        out[r['status']] = out.get(r['status'], 0) + 1
    return out


# ---------------------------------------------------------------------------
# 主题级预演：--probe 答的是"引擎今天活着吗"，本函数答的是"这个主题它到得到数据吗"
# ---------------------------------------------------------------------------

THEME_USABLE = 'usable'      # 至少一条真实查询词取到数据
THEME_NO_HIT = 'no_hit'      # 每条都调通了，全是 0 命中
THEME_BLOCKED = 'blocked'    # 每条都没取到数据（被拦 / 服务挂 / 异常）
THEME_SKIPPED = 'skipped'    # 非搜索类引擎，不进预演
THEME_AGENT_ONLY = 'agent_only'  # 脚本层取不到数据，预演判不了它

THEME_MARKS = {THEME_USABLE: '[OK]', THEME_NO_HIT: '[WARN]',
               THEME_BLOCKED: '[FAIL]', THEME_SKIPPED: '[SKIP] ',
               THEME_AGENT_ONLY: '[AGENT]'}

THEME_HEADLINES = {
    THEME_USABLE: '本主题到得了数据',
    THEME_NO_HIT: '引擎活着，本主题一条都没命中',
    THEME_BLOCKED: '本主题每条查询都没取到数据（通道问题，不是没资料）',
    THEME_SKIPPED: '非搜索类引擎，未进预演',
    THEME_AGENT_ONLY: '脚本层取不到数据（要 Agent 亲自调工具），预演判不了它',
}


def theme_probe(engines: List[Any], queries: List[str],
                max_results: int = 3) -> List[Dict[str, Any]]:
    """拿 Lead 派给子 Agent 的实际查询词逐条打一次。

    探针词是登记死的通用词（'cat:cs.CL' / 'python'），它 [OK] 不代表那条长英文查询
    打得进去——实测同一引擎探针通过、实跑每个查询都 HTTP 406，5 个子研究员里 4 个
    被迫改道。这里把两种"没数据"分开：调通但 0 命中（词的问题）／根本没取到（通道的问题）。
    """
    rows: List[Dict[str, Any]] = []
    for engine in engines:
        name = engine.get_name()
        if not engine.has_capability('search'):
            rows.append({'engine': name, 'verdict': THEME_SKIPPED, 'hit': 0,
                         'total': len(queries), 'matched': [], 'queries': [],
                         **_meta_fields(engine)})
            continue
        if agent_invoked(engine):
            rows.append({'engine': name, 'verdict': THEME_AGENT_ONLY, 'hit': 0,
                         'total': len(queries), 'matched': [], 'queries': [],
                         **_meta_fields(engine)})
            continue
        kwargs: Dict[str, Any] = {'max_results': max_results}
        if engine_kind(engine) == 'mcp':
            kwargs['mcp_timeout'] = MCP_PROBE_BUDGET
        per: List[Dict[str, Any]] = []
        matched: List[str] = []
        for q in queries:
            try:
                results = engine.search(q, **kwargs)
            except Exception as exc:
                per.append({'query': q, 'count': 0, 'status': STATUS_FAILED,
                            'note': f'异常: {exc}'})
                continue
            status = classify_probe(results)
            if status == STATUS_OK:
                matched.append(q)
                note = (results[0].title or results[0].url or '')[:60]
            elif status == STATUS_EMPTY:
                note = '调通了但 0 命中'
            else:
                note = f'未取到数据（{_failure_reason(engine)}）'
            per.append({'query': q, 'count': len(results or []),
                        'status': status, 'note': note})
        if matched:
            verdict = THEME_USABLE
        elif any(p['status'] == STATUS_EMPTY for p in per):
            verdict = THEME_NO_HIT
        else:
            verdict = THEME_BLOCKED
        rows.append({'engine': name, 'verdict': verdict, 'hit': len(matched),
                     'total': len(per), 'matched': matched, 'queries': per,
                     **_meta_fields(engine)})
    return rows


def theme_advice_for(row: Dict[str, Any]) -> List[str]:
    """一个预演结论 → Lead 下一步能做的动作。"""
    if row['verdict'] == THEME_USABLE:
        return [f"命中的查询词：{' ／ '.join(row['matched'])} —— 派单照这个形状写"]
    if row['verdict'] == THEME_SKIPPED:
        return ['非搜索类引擎，不能派检索任务']
    notes = ' '.join(q['note'] for q in row['queries'])
    lines: List[str] = []
    if row['verdict'] == THEME_NO_HIT:
        lines.append('引擎活着，只是这批词一条都没命中：把整句长查询拆成 2-3 个短词组'
                     '或换分类式查询再预演一次；0 命中不等于这个主题没资料')
    else:
        lines.append('每条查询都没取到数据：这是通道问题（被拦/服务挂/要授权），'
                     '不是主题没资料')
    if any(code in notes for code in HTTP_DENY_CODES) or _transport_degraded():
        # 裸 urllib 那轮常连状态码都留不下（实测回"依赖/服务未就绪"），
        # 只按 4xx 判就会在最该提示的时候一声不出
        lines.extend(_4xx_advice())
    return lines


def _transport_degraded() -> bool:
    """这一轮的失败该不该算在传输层头上：curl_cffi 没装时请求全是裸 urllib 出去的。"""
    try:
        from engines import fallback as _fb
        return bool(getattr(_fb, 'TRANSPORT_DEGRADED', False))
    except Exception:
        return False


def _4xx_advice() -> List[str]:
    """被拒有两种成因，指向的修复完全不同，不能一句话糊过去。"""
    if _transport_degraded():
        return ['本轮所有请求都没有 TLS 指纹（curl_cffi 未装）：406/403 很可能由此起，'
                '这不是源不行。补装一次即可，全部引擎共用：pip install curl_cffi，装好重跑预演']
    return ['已带 TLS 指纹仍被拒：这个源今天确实到不了，换同层替代源'
            '（--list --caps 看候选），别把它记成"本主题没资料"']


def format_theme_rows(rows: List[Dict[str, Any]]) -> List[str]:
    """预演结果 → 可打印行（逐条查询都要看得见，命中的是哪个词得能抄进派单）。"""
    lines: List[str] = []
    for row in rows:
        lines.append(f"{THEME_MARKS.get(row['verdict'], '?')} {row['engine']:<20} "
                     f"{row['hit']}/{row['total']} 条查询出数据  "
                     f"{THEME_HEADLINES.get(row['verdict'], row['verdict'])}")
        for q in row['queries']:
            lines.append(f"      · [{q['status']}] {q['query']} → "
                         f"{q['count']} 条 ｜ {q['note']}")
        for advice in theme_advice_for(row):
            lines.append(f"   → {advice}")
    return lines


# ---------------------------------------------------------------------------
# 启动前环境闸门（Phase 0 硬门）
# ---------------------------------------------------------------------------

# 缺配置时要给出「去哪拿 + 解锁什么 + 怎么设」，否则用户只能瞎猜或直接降级开跑
CONFIG_GUIDE: Dict[str, str] = {
    'S2_API_KEY': 'https://www.semanticscholar.org/product/api 申请'
                  '（解锁引用图谱与批量元数据检索；匿名常被限流）',
    'GITHUB_TOKEN': 'https://github.com/settings/tokens 生成 fine-grained 只读 token'
                    '（解锁 github-code-search，并把 github-deep-search 从 60 次/小时提上来）',
    'GITEE_TOKEN': 'https://gitee.com/profile/personal_access_tokens 生成'
                   '（v5 搜索端点匿名请求静默返回 []，不配等于没有这个源）',
    'NCBI_API_KEY': 'https://www.ncbi.nlm.nih.gov/account/settings/ 申请'
                    '（匿名可用但限 3 次/秒，多子 Agent 并发会掉结果）',
    'UNPAYWALL_EMAIL': '填任意常用邮箱即可（解锁 OA 全文定位）',
    'OPENALEX_MAILTO': '填邮箱进 polite pool；不配也能查，但并发时极易 429',
    'CROSSREF_MAILTO': '填邮箱进 Crossref polite pool（公共池 5 请求/秒并发 1，polite 10 请求/秒并发 3）',
    'TAVILY_API_KEY': 'https://app.tavily.com 申请（1000 次/月免费；注册前确认免绑卡——要绑银行卡就放弃这个源）',
    'FIRECRAWL_API_KEY': 'https://www.firecrawl.dev 申请（1,000 credits/月免费，无需绑卡）',
    'TENCENTCLOUD_WSA_APIKEY': 'https://console.cloud.tencent.com/wsapi/index?tab=apikey 开通元宝搜索并创建 API Key'
                              '（免费额度以 https://console.cloud.tencent.com/wsapi/activity 为准；注册前确认免绑卡——要绑卡就放弃这个源）',
    'HASDATA_API_KEY': 'https://app.hasdata.com/sign-up 注册（免费 1,000 credits/月=100 次 Bing 调用，无需绑卡；注册前确认免绑卡——要绑银行卡就放弃这个源）创建 API Key，设 HASDATA_API_KEY 后运行 setup-engines.ps1 -Apply 注册 Bing MCP（npx -y @hasdata/bing-mcp）',
    'EPO_OPS_KEY': 'developers.epo.org 免费注册 → 建 App 拿 Consumer Key'
                   '（EPO OPS 官方专利检索 API，非付费档 4GB/周免费；注册前确认无需绑卡；配套设 EPO_OPS_SECRET）',
    'EPO_OPS_SECRET': '同 EPO_OPS_KEY：developers.epo.org 建 App 时生成的 Consumer Secret',
    'CRAWL4AI_URL': '本地起服务后设为 http://localhost:11235',
    'CRAWL4AI_API_TOKEN': '仅当自建 Crawl4AI 服务设了鉴权时才需要（Docker 部署时自定义的 '
                          'Bearer token）；本地默认起的服务不配也能用',
    'SEARXNG_URL': '自建 SearXNG 实例地址（如 http://localhost:8888）；没有实例就排除该源',
}

# 不可用原因 → 该怎么办。指引必须跟着"这个引擎靠什么通道出数据"走：实测把
# duckduckgo/sogou-zhihu 这类直连 HTTP 源说成"去连 MCP server"是误导。
MCP_NOTE_KEYS = ('MCP', '未连接')
NETWORK_NOTE_KEYS = ('服务未就绪', '探针异常', 'HTTP', 'None', 'URLError')
HTTP_DENY_CODES = ('HTTP 406', 'HTTP 403', 'HTTP 429', 'HTTP 401')
# 上游按「查询形态 / 请求频率」拒答的这一类：实测 arXiv 对裸关键词查询（all:electron）
# 恒回 406，对分类式查询（cat:cs.CL）单发能通；连发 4 发以上时连能通的查询也一起打成 406。
# 既不是源没配好，也不是「这个主题没资料」——所以先重跑/改形态，再谈换源。
UPSTREAM_REFUSAL_CODES = ('HTTP 406', 'HTTP 429')
UPSTREAM_REFUSAL_ADVICE = (
    '上游 API 拒了这一发查询（406/429）：多半是请求频率，不是这个源没配好，'
    '也不是「该主题无资料」。先单发重跑，两次之间间隔 ≥90 秒'
    '（连发会把本来能通的查询也打成 406）；重跑照拒，再换同层替代源')
ARXIV_REFUSAL_STEP = ('arXiv 另有一条：search_query 要用分类式（如 cat:cs.CL）——'
                      '实测裸关键词与多词 AND 单发也被恒判 406，改查询形态才通')
# 上游自己回了"暂时不供服、稍后重试"：实测 2026-09-27 OpenAlex 匿名搜索 HTTP 503，
# 正文是 "Anonymous search is paused while the search cluster recovers from heavy load"。
# 它不是端点契约变更，也不是本机到不了那个域名——加 --proxy 无用，先等一会儿重跑。
UPSTREAM_PAUSE_CODES = ('HTTP 503',)
UPSTREAM_PAUSE_ADVICE = (
    '上游回了 503「暂时不供服 / 稍后重试」：是它自己的搜索集群在扛负载，'
    '不是这个源没配好，也不是端点契约变更（加 --proxy 没用）。等几分钟单发重跑 --probe；'
    '连着两次都 503 再按「这个源今天没有」排除，别去改代码')
SUBSTITUTE_ADVICE = ('改用同层替代源：arXiv 全文 → arxiv.org/abs 页；国内学术 → '
                     'openalex/pubmed；HTML 降级搜索 → MCP/直连层，别把降级链当兜底')

# 能读到原始制品（论文原文 / 仓库代码）的能力标签：只有二手网页时归属型 claim 无法溯源
PRIMARY_CAPS = {'academic', 'fulltext', 'oa', 'opensource', 'code_search',
                'citation_graph', 'latex'}


def engine_kind(engine) -> str:
    """mcp＝要连 server 才有数据，其余是直连 HTTP。按实现模块判，不靠猜。"""
    return 'mcp' if 'mcp' in type(engine).__module__ else 'direct'


def _advice_for(rep: Dict[str, Any]) -> List[str]:
    """单条不可用报告 → 可执行动作（可能多条：既缺 key 又要连服务时会同时给）。"""
    note = str(rep.get('note') or '')
    lines: List[str] = []
    # 可选 key（requires_config=False）不参与"去申请"清单：缺它不是这个源用不了的原因。
    # 字段缺失时按"必需"处理，兼容手工构造的报告。
    if rep.get('requires_config', True):
        for key in rep.get('config_keys') or []:
            if os.environ.get(key):
                continue
            guide = CONFIG_GUIDE.get(key)
            lines.append(f'缺 {key}：{guide} → export {key}="<值>" 后重跑 --probe'
                         if guide else f'缺 {key}：export {key}="<值>" 后重跑 --probe')
    if '缺少配置' in note and lines:
        return lines
    # note 里的具体原因上面那张表已经逐行打过，这里只说"该怎么办"，才能按动作合并同源
    if rep.get('status') == STATUS_EMPTY:
        lines.append('可调通但 0 结果：查询词无命中或端点契约变更/需授权 —— 不得当可用源用')
    elif '超时' in note:
        lines.append(f'MCP server 在 {MCP_PROBE_BUDGET}s 内没答完（上一行 note 里说的是真正'
                     '卡住的那一段：握手还是工具调用）。npx/uvx 首次要下载包，'
                     '先 `bash scripts/setup-mcp.sh --core` 配好、再跑一次 `--mcp-check` 让它把包下完'
                     '（等于预热）；无 bash/Windows 用 `scripts/mcp_config_writer.py` 逐条注册。'
                     '照旧超就是这台机器到不了该源，改用已连上的 MCP 工具 / 直连引擎')
    elif any(code in note for code in UPSTREAM_REFUSAL_CODES):
        lines.append(UPSTREAM_REFUSAL_ADVICE)
        _eng = str(rep.get('engine') or '').lower()
        if 'arxiv' in _eng:
            lines.append(ARXIV_REFUSAL_STEP)
        # S2 的通用"等 90 秒重跑"建议在这里只对一半成立：graph/v1/paper/search
        # 匿名单发即拒（等多久都一样），而 recommendations/v1 只是怕连发。
        # 只挂 semantic-scholar——挂两个会让 guidance 把它们并成一行，
        # 出现"同域能通"和"它也 429"自相矛盾的两句话。
        if 'semantic-scholar' in _eng:
            lines.append(S2_PAPER_SEARCH_NOTE)
    elif any(code in note for code in UPSTREAM_PAUSE_CODES):
        lines.append(UPSTREAM_PAUSE_ADVICE)
    elif any(k in note for k in MCP_NOTE_KEYS) or rep.get('kind') == 'mcp':
        lines.append('需在当前会话连上对应 MCP server（`research.py --mcp-check` 看连接态，'
                     '缺的用 `scripts/setup-mcp.sh --core` 配，无 bash/Windows 用 '
                     '`scripts/mcp_config_writer.py` 逐条注册），没连上就等于没有这个源')
    elif any(k in note for k in NETWORK_NOTE_KEYS):
        lines.append('直连端点今天出不来数据（网络被拦/反爬/契约变更）：'
                     '可加 --proxy、换同层替代源，或在规划里排除它')
    if any(code in note for code in HTTP_DENY_CODES) and \
            not any(code in note for code in UPSTREAM_REFUSAL_CODES):
        # 406/429 上面已经给了"先重跑、再改查询形态"的动作，这里再催换源会把顺序颠倒
        lines.append(SUBSTITUTE_ADVICE)
    return lines or [f'未通过功能自检（{note or "原因未知"}）—— 规划时排除该源']


def source_gate(reports: List[Dict[str, Any]], min_sources: int = 3,
                min_layers: int = 2) -> Dict[str, Any]:
    """探针报告 → 环境够不够开工。不够就 blockers，够但有缺口就 guidance。

    判据只认"真的返回了结果"的引擎：实测一次调研 5 个源可用却全挤在同一层、
    且代码/全文通道全缺（GITEE_TOKEN、arXiv 被 406、MCP 没连）——数量够，
    独立性和一手溯源都不够，最后 110 条归属型 claim 全卡在 pending。
    """
    ok = [r for r in reports if r.get('status') == STATUS_OK]
    layers = {r.get('layer') for r in ok if r.get('layer') is not None}
    primary = sorted({r['engine'] for r in ok
                      if set(r.get('caps') or []) & PRIMARY_CAPS})

    blockers: List[str] = []
    if len(ok) < min_sources:
        blockers.append(f'真出数据的引擎只有 {len(ok)} 个（< {min_sources}），'
                        f'证据链无法交叉验证')
    if len(layers) < min_layers:
        blockers.append(f'可用引擎只覆盖 {len(layers)} 层（< {min_layers} 层），'
                        f'多个源很可能只是同一批网页的不同入口')
    if not primary:
        blockers.append('可用源里没有任何一手制品通道（论文库/代码仓库），'
                        '"某仓库/某论文原文说 X"这类归属型 claim 将无法验证')

    unavailable = []
    for r in reports:
        if r.get('status') in (STATUS_OK, STATUS_SKIPPED, STATUS_AGENT_ONLY):
            continue
        unavailable.append({'engine': r['engine'], 'status': r['status'],
                            'note': r.get('note', ''),
                            'advice': '；'.join(_advice_for(r))})
    # 同一条动作常被多个源共用（如都缺 GITHUB_TOKEN），并成一行才不会刷屏
    grouped: Dict[str, List[str]] = {}
    for u in unavailable:
        grouped.setdefault(u['advice'], []).append(u['engine'])
    guidance = [f"{', '.join(names)}: {advice}" for advice, names in grouped.items()]

    return {'ok': not blockers, 'blockers': blockers, 'guidance': guidance,
            'unavailable': unavailable, 'available': [r['engine'] for r in ok],
            'layers': sorted(layers), 'primary_channels': primary}
