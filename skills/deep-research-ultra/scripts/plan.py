#!/usr/bin/env python3
"""
Deep Research Ultra v4.0 — Phase 1: Plan（MECE 问题树）

实现麦肯锡 MECE 原则的问题拆解：
- M (Mutually Exclusive): 子问题互不重叠
- C (Collectively Exhaustive): 子问题合起来覆盖全部

核心组件：
- SubQuestion: 子问题数据结构（含假设、数据源、子树）
- IssueTree: MECE 问题树（支持层级拆解、验证、可视化）
- ResearchPlan: 调研计划（含主题、目标、深度、维度、问题树）
- PlanGenerator: 计划生成器（澄清、拆解、假设、数据源匹配）

输出：research_plan.json（供 Execute 阶段使用）

使用方式：
    # Claude 读取 SKILL.md 后调用本模块
    from plan import PlanGenerator, ResearchPlan

    generator = PlanGenerator()
    plan = generator.generate_plan(
        topic="2025 年最值得学习的 Python Web 框架",
        goal="技术选型",
        depth="standard",
        dimensions=["性能", "生态", "学习曲线", "生产案例", "社区活跃度"],
        time_range="2024-2025",
    )
    plan.save("research_plan.json")
"""

import json
import re
import sys
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Any, Set, Tuple


# ============================================================
# 数据结构
# ============================================================

# ============================================================
# 问题链节点状态机（v5.1 新增，对齐秘塔问题链可视化 + Kimi 反思机制）
# ============================================================

# 状态流转：pending → searching → verified | conflict | supplementing → completed
STATUS_FLOW = {
    'pending':        ['searching'],
    'searching':      ['verified', 'conflict', 'supplementing', 'pending'],
    'verified':       ['completed', 'conflict'],   # 新证据可能推翻已验证结论
    'conflict':       ['supplementing', 'verified'],
    'supplementing':  ['verified', 'completed'],
    'completed':      [],
}

# 节点状态标注 emoji（对齐秘塔颜色：灰/蓝/绿/红/橙）
STATUS_EMOJI = {
    'pending':       '[PENDING]',  # 灰：待处理
    'searching':     '[RUNNING]',  # 蓝：搜索中
    'verified':      '[OK]',  # 绿：结论明确
    'conflict':      '[FAIL]',  # 红：矛盾
    'supplementing': '[WARN]',  # 橙：信息待补充
    'completed':     '[DONE]',  # 归档
}


# 模块级默认多视角（v6.0：深度调研专家团；--perspectives 0 可关闭注入）
DEFAULT_PERSPECTIVES = ['domain_expert', 'skeptic', 'practitioner']


# --effort 与 --depth 是同一档位的两套词表：effort 用 exhaustive，depth 用
# extreme。必须先归一到 PlanGenerator.DEPTH_PRESETS 的键，否则
# DEPTH_PRESETS.get('exhaustive', …['standard']) 会把极深档静默降为标准档。
EFFORT_TO_DEPTH = {
    'quick': 'quick',
    'standard': 'standard',
    'deep': 'deep',
    'exhaustive': 'extreme',
}
PRESET_KEYS = ('quick', 'standard', 'deep', 'extreme')
# 反查表：报告/计划打印时把预设键还原为 effort 词表，保持对外口径一致
DEPTH_TO_EFFORT = {v: k for k, v in EFFORT_TO_DEPTH.items()}


def resolve_preset_key(effort: Optional[str] = None,
                       depth: Optional[str] = None) -> str:
    """归一 effort/depth 为 DEPTH_PRESETS 键。effort 优先（SKILL 约定）。

    未知档位抛 ValueError 而非回落 standard：回落是本类缺陷的架构性成因，
    拼错的档位应当失败，不该悄悄换一套预设。
    """
    raw = effort or depth
    if raw is None:
        return 'standard'
    key = EFFORT_TO_DEPTH.get(raw, raw)
    if key not in PRESET_KEYS:
        raise ValueError(
            f'未知档位 {raw!r}；--effort 可用 '
            f'{"|".join(EFFORT_TO_DEPTH)}，--depth 可用 {"|".join(PRESET_KEYS)}')
    return key


# ---------------------------------------------------------------------------
# v6.119（X-D18+X-D20）：按信息需求类型扇出查询词——广度的第二维。
# 广度此前只有一维（子问题数）；单一表述只能命中一种信息需求：
# 「X 框架 对比」搜不出「X 的失败案例」，也搜不出官方架构文档。
# 类型化而非同义改写——同义改写等于白搜。条数按档位 3~5（LangChain 开源 DR
# 实证消融 Nquery=3 附近最优，超过是噪声）。
# X-D20：算子（site:/filetype:）只在 primary 类使用——一条查询最多 1 个算子，
# 其余类加了会过度收窄导致 0 结果。
# ---------------------------------------------------------------------------
_STOPWORDS = ('与', '的', '及', '和')


def _refine_query(text: str) -> str:
    """v6.132：查询词虚词压缩——连接词（与/的/及/和）替换为空格、连续空格合一。

    R6/R7 实证：查询词 >28 字会被搜索引擎关键词稀释跑题；虚词是唯一可确定性
    压缩的部分（实词删除会破坏语义与主题锚）。后缀另在 QUERY_FACETS 内精简。
    """
    out = text
    for w in _STOPWORDS:
        out = out.replace(w, ' ')
    return ' '.join(out.split())


# ---------------------------------------------------------------------------
# v6.159.0：语言感知 + 实体抽取（官方 DRB 6 题 plan-only 回归暴露）
#
# 修前实测：英文题（Obsidian/Notion 插件对比）规划出的查询词是
#   「Which Obsidian 龙头厂商 市场份额 定义」——英文题带中文维度词，且主题锚
#   被 compose_query 裁成前两词 "Which Obsidian"（问句开头的疑问词当成了实体）。
# 修法：先判语言，再从题面抽实体作主题锚：英文取专名/缩写 + 少量实词，
# 中文长题先去掉疑问/指令套话与虚词，再按高频双字词切出候选词。
# 短中文题保持旧锚（_refine_query 原文）不变——不破坏既有回归。
# ---------------------------------------------------------------------------

def detect_language(text: str) -> str:
    """粗判 zh / en。2 个及以上汉字（或 1 个汉字配极短英文）→ zh，否则 en。"""
    s = str(text or '')
    cjk = len(re.findall(r'[\u4e00-\u9fff]', s))
    latin = len(re.findall(r'[A-Za-z]', s))
    if cjk >= 2 or (cjk >= 1 and latin <= 8):
        return 'zh'
    return 'en'


def _refine_en_query(text: str) -> str:
    """英文查询轻精炼：压缩空白、去掉所有格 's 造成的噪声。"""
    s = re.sub(r"\s+", " ", str(text or '')).strip()
    s = re.sub(r"['\u2019]s\b", '', s)
    return ' '.join(s.split())


# 英文疑问词/指令词/虚词：不算实体
_EN_STOPWORDS = set("""
a an the of for in on at to from by with and or but if then than that this these those
it its their your our his her my we you they there here is are was were be been being am
do does did done can could should would will shall may might must have has had having
which what how why when where who whom whose
please provide provides analyze analyse analysis compare comparison compare explain discuss
describe give list include including included detailed detail report reports study studies
research overview best top good great strengths weaknesses weak strong issue issues
complex existing relevant proposed operating shared context systematically examine
integrate technical principles guidelines recommendations between boundaries responsibility
conclude proposed regarding toward towards via using used use ensure based also more most
effectively replicate
summarize summary summarizing acting act draft drafting crafting craft investigate
investigating investigation researching researched explore exploring explores cover
covers covering
objective objectives topic topics current currently recent
recently various explanation connections connection differences difference furthermore
elaborate examine examining analysis analyze analyzing assessment assess identify
identifying conduct conducting discussing develop developing design designing
world worlds wealthiest governments
""".split())


def _en_proper_phrases(text: str) -> List[str]:
    """英文专名短语：连续大写词（含 of/and/& 等连接词）合并为一个短语。

    旧实现逐词抽取，Duan Yongping / One Hundred Years of Solitude 被拆散；
    同时去掉句首祈使/模板词（Researching / Summarize / Topic / Objective 等）。
    """
    s = re.sub(r'[()\[\]]', ' ', str(text or ''))
    toks = list(re.finditer(r"[A-Za-z][A-Za-z0-9\.\-']*", s))
    out: List[str] = []
    seen = set()
    i = 0
    connectors = {'of', 'and', 'the', 'for', '&', 'de', 'la', 'von', 'van'}

    def clean(tok: str) -> str:
        return re.sub(r"['\u2019]s$", '', tok).strip('.-')

    while i < len(toks):
        t = clean(toks[i].group(0))
        low = t.lower()
        if len(t) < 2 or low in _EN_STOPWORDS or not t[0].isupper():
            i += 1
            continue
        parts = [t]
        j = i + 1
        while j < len(toks):
            gap = s[toks[j - 1].end():toks[j].start()]
            nxt = clean(toks[j].group(0))
            nlow = nxt.lower()
            if re.fullmatch(r'\s+', gap) and len(nxt) >= 2 and nxt[0].isupper() \
                    and nlow not in _EN_STOPWORDS:
                parts.append(nxt)
                j += 1
                continue
            if j + 1 < len(toks) and re.fullmatch(r'\s+', gap) \
                    and nlow in connectors:
                gap2 = s[toks[j].end():toks[j + 1].start()]
                nxt2 = clean(toks[j + 1].group(0))
                if re.fullmatch(r'\s+', gap2) and nxt2 and nxt2[0].isupper():
                    parts.extend([nxt, nxt2])
                    j += 2
                    continue
            break
        phrase = ' '.join(parts)
        key = phrase.lower()
        if key not in seen:
            seen.add(key)
            out.append(phrase)
        i = j
    return out


def _en_entities(text: str) -> List[str]:
    """英文主题实体：保留括号内缩写 → 专名短语优先 → 不足时补前 2~3 个实词。"""
    s = re.sub(r'[()\[\]]', ' ', str(text or ''))
    tokens = [m.group(0) for m in re.finditer(r"[A-Za-z][A-Za-z0-9\.\-']*", s)]
    proper = _en_proper_phrases(s)
    out = list(proper)
    seen = {p.lower() for p in out}
    # 专名够 2 个就不补实词；只有 1 个（如只有 ADAS 缩写）补 2 个；一个都没有补 3 个
    need = 2 if len(proper) == 1 else (3 if not proper else 0)
    for tok in tokens:
        if need <= 0 or len(out) >= len(proper) + need:
            break
        clean = re.sub(r"['\u2019]s$", '', tok).strip('.-')
        low = clean.lower()
        if len(clean) < 4 or low in _EN_STOPWORDS or low in seen:
            continue
        if not re.fullmatch(r'[A-Za-z][A-Za-z\-]*', clean):
            continue
        seen.add(low)
        out.append(clean)
    return out


_ZH_QUESTION_WORDS = (
    '能否给我提供一份详尽的报告', '能否', '请你', '请', '给我', '提供一份', '提供',
    '一份', '详尽的', '详尽', '报告', '详细分析', '详细', '分析', '收集整理', '整理',
    '目前', '评估', '包括', '结合', '进一步', '关于', '有哪些', '是什么', '如何',
    '怎么', '哪些', '哪个', '为什么', '是否', '最后', '可能', '具体', '还有多远',
    '什么时候', '这份', '相关资料', '最有可能', '实现', '进行', '通过', '基于',
    '彻底', '你', '我', '或者', '或', '以及', '并且', '并', '和', '与', '及', '的',
    '方面',
)


# v6.160.0：中文填充词（不承担检索实体，留在实体里会挤掉主题锚）
_ZH_FILLER = (
    '通常', '一般', '情况', '比如', '例如', '但是', '而且', '因此', '所以',
    '如果', '虽然', '通过', '对于', '关于', '目前', '现在', '当前', '这个',
    '那个', '这些', '那些', '一些', '一种', '一个', '各种', '不同', '可以',
    '能够', '需要', '应该', '主要', '重要', '我们', '你们', '他们', '它们',
    '自己', '以及', '并且', '或者', '还是', '就是', '只是', '非常', '比较',
    '特别', '这么', '那么', '怎样', '怎么样', '请问', '帮我', '为我', '什么',
    '有没有', '有何', '是否', '相关', '方面', '领域', '具体', '实际', '真正',
    '进一步', '同时', '此外', '另外', '然后', '最后', '首先', '其次', '由于',
    '因为', '从而', '进而', '并且', '以便', '用来', '用于', '进行', '开展',
)
_ZH_GENERIC = {
    '情况', '问题', '方案', '方式', '领域', '方面', '结果', '工作', '内容',
    '资料', '时候', '地方', '东西', '事情', '部分', '过程', '作用', '影响',
    '特点', '优势', '劣势', '挑战', '趋势', '现状', '未来', '发展', '应用',
    '系统', '方法', '技术', '研究', '分析', '总结', '调研', '请问', '什么',
    '热门', '最感兴趣', '认为', '采用', '使用', '常见', '最新发布', '基础上',
}


def _zh_entities(text: str) -> List[str]:
    """中文主题实体：保留拉丁专名/缩写 + 去疑问/指令套话 + 连续切片成词。

    v6.160.0：旧实现对 >6 字的整段做“高频双字滑动”，错位会切出 子催/化剂/
    在教/育领 这类碎片，还把 什么/通常/情况 当实体。改为：去掉虚词/填充词后
    先按标点/虚词切分，再对仍超长的片段按 4 字步长切片；过滤单字和泛词。
    """
    original = str(text or '')
    # 中文题里的拉丁专名/缩写先原样保留（Prometheus / Anthropic / Streamable）
    latin: List[str] = []
    for tok in re.findall(r'[A-Za-z][A-Za-z0-9+.#-]*', original):
        t = tok.strip('.-')
        if len(t) < 2 or t.lower() in ('vs', 'and', 'or', 'the', 'of', 'in', 'on', 'for'):
            continue
        if t.lower() not in {x.lower() for x in latin}:
            latin.append(t)
    s = original
    for w in sorted(set(_ZH_QUESTION_WORDS) | set(_ZH_FILLER), key=len, reverse=True):
        s = s.replace(w, ' ')
    # 去拉丁后再做中文切分，避免 Gaussian 等和中文粘成一个长片段
    s = re.sub(r'[A-Za-z][A-Za-z0-9+.#-]*', ' ', s)
    # 标点与高频虚词/单字助词做切分（不切 中/上/下，避免破坏 中国/市场 等词）
    s = re.split(r'[\s，,。；;：:、？！?!（）()\[\]“”"\'—\-/]+'
                 r'|(?:对于|关于|针对|通过|基于|利用|采用|进行|实现|提升|提高|降低|增加|减少|'
                 r'优化|解决|构建|覆盖|包括|涉及|围绕|按照|依据|结合|比较|分析|研究|评估|'
                 r'预测|了解|帮助|支持|用于|用来|以便|从而|进而|同时|但是|而且)'
                 r'|[的是了着过和与及或把被将而则就都也还又再却但其之此这那们你我他她它对使让]', s)
    tokens: List[str] = []
    for raw in s:
        t = raw.strip()
        t = re.sub(r'^(?:在|向|从|到|以|于|跟|同|比)+', '', t)
        t = re.sub(r'(?:在|中|上|下|里|时|后|前|内|外)$', '', t)
        if len(t) < 2 or t in _ZH_GENERIC or not re.search(r'[\u4e00-\u9fff]', t):
            continue
        # 整段保留（长短语比切成 4 字碎片更有检索价值）；>16 字才截断
        tokens.append(t if len(t) <= 16 else t[:12])
    out: List[str] = []
    for t in latin + tokens:
        if any(t in e or e in t for e in out):
            continue
        out.append(t)
    return out


def extract_entities(topic: str, language: Optional[str] = None) -> List[str]:
    """从主题/题面抽实体词（供主题锚、计划展示与回归测试用）。"""
    lang = language or detect_language(topic)
    if not str(topic or '').strip():
        return []
    return _en_entities(topic) if lang == 'en' else _zh_entities(topic)


def _topic_anchor(topic: str, language: str) -> str:
    """子问题查询用的主题锚：短中文题沿用 _refine_query 旧形态，长题/英文题用实体。"""
    refined = _refine_query(topic)
    if language == 'zh' and len(refined) <= QUERY_MAX_CHARS:
        return refined
    ents = extract_entities(topic, language)
    if not ents:
        return refined
    if language == 'zh':
        cap = 36
    else:
        cap = 56
    out: List[str] = []
    for e in ents:
        cand = ' '.join(out + [e])
        if out and len(cand) > cap:
            break
        out.append(e)
    return ' '.join(out) or refined


QUERY_FACETS = {
    'fact':    {'suffix': '原理 机制',                           'cures': '基础面'},   # v6.132："是什么"是口语填充（精炼实证）
    'data':    {'suffix': '占比 排名 数据',                     'cures': '缺量化'},   # v6.132："基准测试"与 evaluation 的"基准"重叠
    'counter': {'suffix': '失败 缺陷 批评 反例',                  'cures': '只搜到吹的'},
    # v6.121（研究范式更新）：评测方法论类——2026 最佳实践（task-specific rubrics/
    # trace-based eval），让调研不漏"怎么评"这个维度
    'evaluation': {'suffix': '评测 方法论 对比',               'cures': '缺评测方法论'},   # v6.132："最佳实践"是 v6.81 泛词禁令批评的形态
    'fresh':   {'suffix': '发布 更新 最新',                       'cures': '引用过期'},
    'primary': {'suffix': 'filetype:pdf 原文 报告',            'cures': '二手转述污染'},
}
# 档位 → 扇出条数（quick=3/standard=4/deep=5/extreme=5：extreme 多轮而非单轮加量）
FACET_COUNT_BY_PRESET = {'quick': 3, 'standard': 4, 'deep': 5, 'extreme': 5}


# ---------------------------------------------------------------------------
# v6.150.0：主题类型 → 查询口吻
#
# 上面那套 QUERY_FACETS 是**技术调研**的口吻（原理机制 / 失败缺陷反例 / 评测方法论）。
# 拿它去问政策，问出来的是噪音：实测「专精特新 … 适用对象 认定条件 原理 机制」
# 把 relevance 中位数从 79 拉到 55，还挤占额度。
#
# 同一种"信息需求"在不同领域有不同的问法，但**四种需求本身是通用的**：
#   基础面（这东西是什么/谁适用）、量化面（多少钱/占比）、反方面（什么情况不成立/被驳）、
#   时效面（最新一版）、原文面（一手文件）。
# 所以只换后缀，不换 facet 名字 —— 下游skip_facets、cures、覆盖矩阵都不用动。
# ---------------------------------------------------------------------------

QUERY_FACETS_BY_THEME = {
    'policy': {
        'fact':    {'suffix': '适用条件 门槛 认定标准',   'cures': '基础面'},
        'data':    {'suffix': '金额 比例 补贴标准',       'cures': '缺量化'},
        'counter': {'suffix': '未通过 驳回 常见问题',     'cures': '只搜到吹的'},
        'evaluation': {'suffix': '审核 评分 认定办法',    'cures': '缺评审口径'},
        'fresh':   {'suffix': '2026 最新 修订',           'cures': '引用过期'},
        'primary': {'suffix': 'filetype:pdf 通知 原文',   'cures': '二手转述污染'},
    },
    'market': {
        'fact':    {'suffix': '定义 分类 产业链',         'cures': '基础面'},
        'data':    {'suffix': '规模 增速 份额 数据',      'cures': '缺量化'},
        'counter': {'suffix': '下滑 亏损 产能过剩',       'cures': '只搜到吹的'},
        'evaluation': {'suffix': '口径 统计方法 测算',    'cures': '缺统计口径'},
        'fresh':   {'suffix': '2026 最新 数据',           'cures': '引用过期'},
        'primary': {'suffix': 'filetype:pdf 研报 白皮书', 'cures': '二手转述污染'},
    },
    'company': {
        'fact':    {'suffix': '业务 产品 客户',           'cures': '基础面'},
        'data':    {'suffix': '营收 毛利 现金流',         'cures': '缺量化'},
        'counter': {'suffix': '诉讼 处罚 风险',           'cures': '只搜到吹的'},
        'evaluation': {'suffix': '估值 可比公司 倍数',    'cures': '缺估值口径'},
        'fresh':   {'suffix': '2026 最新 公告',           'cures': '引用过期'},
        'primary': {'suffix': 'filetype:pdf 年报 招股书', 'cures': '二手转述污染'},
    },
    # v6.159.0：法律/刑罚/责任认定（官方 DRB 法律题套技术口吻搜回来的是产品文档）
    'legal': {
        'fact':    {'suffix': '法律依据 适用条件',       'cures': '基础面'},
        'data':    {'suffix': '数量 比例 统计数据',       'cures': '缺量化'},
        'counter': {'suffix': '争议 例外 抗辩',           'cures': '只搜到一面'},
        'evaluation': {'suffix': '判例 裁判规则 司法解释', 'cures': '缺裁判口径'},
        'fresh':   {'suffix': '2026 最新 修订',           'cures': '引用过期'},
        'primary': {'suffix': 'filetype:pdf 法条 判决书', 'cures': '二手转述污染'},
    },
    # v6.159.0：投资哲学/投资方法（DRB 英文投资题曾落通用技术骨架）
    'investment': {
        'fact':    {'suffix': '投资理念 核心原则',       'cures': '基础面'},
        'data':    {'suffix': '收益 业绩 数据',           'cures': '缺量化'},
        'counter': {'suffix': '批评 风险 局限',           'cures': '只搜到吹的'},
        'evaluation': {'suffix': '案例 复盘 估值框架',    'cures': '缺检验口径'},
        'fresh':   {'suffix': '2026 最新 观点',           'cures': '引用过期'},
        'primary': {'suffix': 'filetype:pdf 股东信 访谈', 'cures': '二手转述污染'},
    },
}

# v6.159.0：英文主题的 facet 后缀（英文题不许带中文后缀"原理 机制"）。
QUERY_FACETS_EN = {
    'fact':       {'suffix': 'how it works overview',        'cures': 'basics'},
    'data':       {'suffix': 'statistics market share',      'cures': 'missing numbers'},
    'counter':    {'suffix': 'limitations failures criticism', 'cures': 'one-sided results'},
    'evaluation': {'suffix': 'benchmark evaluation methodology', 'cures': 'missing evaluation'},
    'fresh':      {'suffix': 'latest release update',        'cures': 'stale sources'},
    'primary':    {'suffix': 'official documentation filetype:pdf', 'cures': 'second-hand distortion'},
}

QUERY_FACETS_BY_THEME_EN = {
    'legal': {
        'fact':       {'suffix': 'legal framework key provisions', 'cures': 'basics'},
        'data':       {'suffix': 'statistics enforcement data', 'cures': 'missing numbers'},
        'counter':    {'suffix': 'criticism exceptions defenses', 'cures': 'one-sided results'},
        'evaluation': {'suffix': 'case law court rulings', 'cures': 'missing precedent'},
        'fresh':      {'suffix': 'latest amendments update', 'cures': 'stale sources'},
        'primary':    {'suffix': 'statute case law filetype:pdf', 'cures': 'second-hand distortion'},
    },
    'investment': {
        'fact':       {'suffix': 'investment philosophy principles', 'cures': 'basics'},
        'data':       {'suffix': 'returns performance data', 'cures': 'missing numbers'},
        'counter':    {'suffix': 'criticism risks limitations', 'cures': 'one-sided results'},
        'evaluation': {'suffix': 'case studies examples', 'cures': 'missing evaluation'},
        'fresh':      {'suffix': 'latest views interviews', 'cures': 'stale sources'},
        'primary':    {'suffix': 'shareholder letters filetype:pdf', 'cures': 'second-hand distortion'},
    },
}

# 主题类型关键词。clarify_topic 与 generate_query_facets 共用同一张表，
# 免得"选维度用一套词、选查询口吻用另一套词"，两边判出不同主题。
THEME_KEYWORDS = {
    # v6.160.0：移除泛用比喻词“门槛”（低代码题“降低开发门槛”曾被误判政策）
    'policy': ('政策', '补贴', '补助', '奖补', '奖励', '资助', '申报', '认定',
               '资质', '税收', '优惠', '减免', '专项', '扶持', '办法', '条例',
               '通知', '文号', '备案', '入库', '条件', '标准'),
    # v6.159.0：法律/刑罚/责任题不再落通用技术骨架（DRB 死刑题、ADAS 责任题）
    'legal': ('法律', '法规', '刑罚', '死刑', '量刑', '罪名', '犯罪', '违法',
              '侵权', '判例', '裁判', '司法', '诉讼', '仲裁', '合规', '刑法',
              '民法', '法条', '责任认定', '归责', '法律框架',
              'legal', 'liability', 'case law', 'precedent', 'statute', 'court',
              'tort', 'criminal', 'litigation', 'jurisdiction', 'regulatory',
              'regulation', 'compliance'),
    # v6.159.0：投资哲学/投资方法题（DRB 段永平/巴菲特/芒格题）
    # v6.160.0：补 invest/invests 但不用 investments——避免把“企业 AI 投入”
    # 这类公司报道误当投资哲学题（id=57 复核）
    'investment': ('投资', '价值投资', '选股', '炒股', '持仓', '巴菲特', '芒格',
                   '段永平', '投资哲学', '资产配置',
                   'investment', 'investing', 'invest', 'invests', 'investor',
                   'portfolio', 'buffett', 'munger', 'value investing',
                   'stock picking'),
    'company': ('公司', '企业', '尽调', '财报', '营收', '毛利', '融资',
                '估值', '团队', '股权'),
    # v6.160.0：市场类补英文词，避免 market research 题被 academic 抢走
    'market': ('市场', '行业', '产业', '赛道', '规模', '份额', '格局',
               '竞争', '供应链', '上下游', '需求', '渗透率',
               'market', 'markets', 'industry', 'industries', 'market share',
               'market size', 'penetration rate', 'competitive landscape'),
}

# 企业类里“一个词就足够”的强财务词；泛用的“公司/企业/团队”需要 ≥2 个不同命中
_COMPANY_STRONG = ('尽调', '财报', '营收', '毛利', '融资', '估值', '股权')


def _kw_hit(text_lower: str, kw: str) -> bool:
    """关键词命中：纯英文/数字词按词边界匹配，中文按子串匹配。

    旧实现用 `kw in text`，investment 会命中 investments、company 会命中
    accompany、“vs” 会命中 vs.；英文词边界能去掉这类伪命中。
    """
    kw_l = kw.lower()
    if re.fullmatch(r'[a-z0-9 .\-]+', kw_l):
        pat = r'(?<![a-z0-9])' + re.escape(kw_l) + r'(?![a-z0-9])'
        return re.search(pat, text_lower) is not None
    return kw_l in text_lower

# 非主题型意图关键词（明确技术/软件意图时优先于通用 comparison）
INTENT_KEYWORDS = {
    'tech_compare': ('plugin', 'plugins', 'extension', 'extensions', 'add-on',
                     'add-ons', 'addon', 'addons', '插件', '扩展程序', 'sdk'),
}


# ---------------------------------------------------------------------------
# v6.153.0：结构标签 → 检索措辞
#
# 维度名是**结构标签**（给人看骨架：一份政策文件有"执行期限"这一节），
# 检索词必须是**网页真实用词**（政策原文写"有效期至2026年12月31日"）。
# 直接把标签拼进查询，实测让「执行期限与时间节点」这个叶子 0 命中 ——
# 而零命中的原因不是没有这类资料，是没人用这个词写标题。
#
# 每个标签给两个真实用词：单独一个"有效期"太泛（会捞回一堆无关证照页），
# 两个词并用能钉住语境，又不会像长句那样让搜索引擎丢掉后面的词。
# ---------------------------------------------------------------------------
LABEL_SEARCH_PHRASES = {
    # 政策 / 补贴 / 申报（照着真实政策原文的段落用语）
    '适用对象与认定条件': '认定条件 适用范围',
    '支持力度与奖补标准': '奖补标准 补贴金额',
    '申报流程与所需材料': '申报材料 申报流程',
    '执行期限与时间节点': '有效期 施行日期',
    '政策依据与发文机关': '发文机关 政策文号',
    # 市场 / 行业
    '市场规模与增速': '市场规模 增长率',
    '竞争格局与份额': '市场份额 竞争格局',
    '产业链与利润分配': '产业链 利润分配',
    '驱动因素与约束': '驱动因素 制约条件',
    '区域差异': '区域分布 地区差异',
    # 企业 / 项目
    '业务结构与收入构成': '主营业务 收入构成',
    '财务与经营质量': '营收 毛利率 现金流',
    '团队与治理': '管理层 股权结构',
    '风险与诉讼': '诉讼 行政处罚',
    '可比公司与估值': '可比公司 估值倍数',
    # 通用技术骨架（兜底那五维）
    '现状与主要玩家': '龙头厂商 市场份额',
    '技术路线与实现方式': '技术路线 实现方案',
    '生态与成熟度': '生态 集成 成熟度',
    '风险与局限': '风险 局限 挑战',
    '落地成本与路径': '实施成本 落地案例',
    # v6.159.0：法律 / 投资 / 软件插件对比（新模板的结构标签 → 检索措辞）
    '法律依据与适用范围': '法律依据 适用范围',
    '责任认定与归责原则': '责任认定 归责原则',
    '典型案例与裁判规则': '典型案例 裁判规则',
    '监管要求与合规义务': '监管要求 合规义务',
    '争议焦点与抗辩空间': '争议焦点 抗辩',
    '投资理念与原则': '投资理念 投资原则',
    '决策方法与估值框架': '决策方法 估值框架',
    '代表案例复盘': '代表案例 复盘',
    '能力圈与边界': '能力圈 边界',
    '批评与局限性': '批评 局限性',
    '功能与特性对比': '功能 特性 对比',
    '性能与稳定性': '性能 稳定性',
    '插件生态与扩展性': '插件生态 扩展',
    '使用体验与学习曲线': '使用体验 学习曲线',
    '局限与迁移成本': '局限 迁移成本',
}

# v6.159.0：英文维度模板标签 → 英文检索措辞（避免英文题里混入中文维度词）
LABEL_SEARCH_PHRASES_EN = {
    'Performance': 'performance benchmark',
    'Ecosystem': 'ecosystem integrations',
    'Learning curve': 'learning curve',
    'Production use cases': 'production use cases',
    'Community activity': 'community activity',
    'Documentation quality': 'documentation quality',
    'Feature comparison': 'features comparison',
    'Performance benchmarks': 'performance benchmarks',
    'Applicable scenarios': 'use cases scenarios',
    'Ecosystem maturity': 'ecosystem maturity',
    'Migration cost': 'migration cost',
    'Current state': 'current state adoption',
    'Technology evolution': 'technology evolution',
    'Future directions': 'future roadmap',
    'Potential risks': 'risks challenges',
    'Core principles': 'core principles',
    'Common patterns': 'common patterns',
    'Anti-patterns': 'anti-patterns pitfalls',
    'Toolchain': 'toolchain',
    'Case studies': 'case studies',
    'Theoretical foundations': 'theoretical foundations',
    'Key papers': 'key papers',
    'Experimental methods': 'experimental methods',
    'Datasets': 'datasets benchmarks',
    'Evaluation metrics': 'evaluation metrics',
    'Open-source implementations': 'open source implementations',
    'Applicability and eligibility': 'eligibility requirements',
    'Support amounts and standards': 'funding amounts standards',
    'Application process and materials': 'application process materials',
    'Deadlines and timelines': 'deadlines timeline',
    'Legal basis and issuing authority': 'legal basis issuing authority',
    'Market size and growth': 'market size growth',
    'Competitive landscape and share': 'competitive landscape market share',
    'Value chain and profit pools': 'value chain profit pools',
    'Drivers and constraints': 'drivers constraints',
    'Regional differences': 'regional differences',
    'Business mix and revenue': 'business mix revenue',
    'Financial quality': 'financial performance quality',
    'Management and governance': 'management governance',
    'Litigation and risks': 'litigation risks',
    'Comparable valuation': 'comparable valuation multiples',
    'Legal framework and scope': 'legal framework scope',
    'Liability allocation and standards': 'liability allocation standards',
    'Case law and precedents': 'case law precedents',
    'Regulatory requirements and compliance': 'regulatory compliance requirements',
    'Open disputes and defenses': 'disputes defenses arguments',
    'Investment philosophy and principles': 'investment philosophy principles',
    'Decision process and valuation framework': 'valuation framework decision process',
    'Representative case studies': 'case studies examples',
    'Circle of competence and boundaries': 'circle of competence limits',
    'Criticism and limitations': 'criticism limitations risks',
    'Performance and stability': 'performance stability',
    'Plugin ecosystem and extensibility': 'plugins ecosystem extensions',
    'Usability and learning curve': 'usability learning curve',
    'Limitations and switching costs': 'limitations switching cost',
    'Current state and key players': 'current state key players',
    'Technology approaches and implementation': 'approaches implementation',
    'Ecosystem and maturity': 'ecosystem maturity',
    'Risks and limitations': 'risks limitations',
    'Adoption cost and path': 'adoption cost use cases',
}


def search_phrases(label: str) -> list:
    """标签对应的真实用词（已拆成词，供 keywords 用；中英表都查）。"""
    key = str(label or '').strip()
    s = LABEL_SEARCH_PHRASES.get(key) or LABEL_SEARCH_PHRASES_EN.get(key, '')
    return [w for w in str(s).split() if len(w) >= 2]


def swap_label_for_phrase(text: str) -> str:
    """把文本里的结构标签换成检索措辞。长标签优先，避免短标签截胡。"""
    s = str(text or '')
    pairs = list(LABEL_SEARCH_PHRASES.items()) + list(LABEL_SEARCH_PHRASES_EN.items())
    for label, phrase in sorted(pairs, key=lambda kv: len(kv[0]), reverse=True):
        if label in s:
            s = s.replace(label, phrase)
    return s


def detect_theme(text: str) -> str:
    """按关键词判主题类型，命中不了返回 ''（表示沿用通用技术口吻）。

    顺序即优先级：政策最具体（"补贴标准对比"仍是政策问题，不是技术选型），
    法律/投资次之，企业再次（"某公司市场份额"是尽调，不是行业研究），市场最宽。
    "产业化/大规模"是过程/程度修饰词，先抹掉再判市场——否则材料研究题会被
    "产业化""大规模应用"误判成市场题（2026-12 DRB id=8 实测）。
    """
    low = str(text or '').lower()
    for mod in ('产业化', '大规模'):
        low = low.replace(mod, ' ')
    for theme in ('policy', 'legal', 'investment', 'company', 'market'):
        hits = [kw for kw in THEME_KEYWORDS[theme] if _kw_hit(low, kw)]
        if not hits:
            continue
        # v6.160.0：企业类只有“企业/公司/团队”这类泛词时不单独定罪，
        # 避免“水务企业技术创新成果”被套成财报估值模板；有强财务词或 ≥2 个命中才认
        if theme == 'company':
            if len(hits) < 2 and not any(h in _COMPANY_STRONG for h in hits):
                continue
        return theme
    return ''


def facets_for_theme(theme: str, language: str = 'zh') -> dict:
    """取该主题的 facet 后缀表；英文走英文表，没有专属表就退回同语言通用表。"""
    if language == 'en':
        return QUERY_FACETS_BY_THEME_EN.get(theme) or QUERY_FACETS_EN
    return QUERY_FACETS_BY_THEME.get(theme) or QUERY_FACETS


# v6.154.0：R6/R7 实证的 28 字上限。这条规则一直只写在 `_refine_query` 的
# 注释里，实现从未落地——真跑 20 条查询全在 37~38 字。
QUERY_MAX_CHARS = 28
# v6.159.0：英文按字符数算，28 字符连一个实体名都放不下（中文 1 字≈1 词，
# 英文 1 词≈5-10 字符）。80 字符≈英文 10~12 词，与中文 28 字信息量相当。
QUERY_MAX_CHARS_EN = 80


def _clip_query(q: str, limit: int) -> str:
    """硬字符上限兜底（v6.160.0）：中文无空格时词数截断压不住长度，必须按字符裁。

    英文优先在词边界回退，避免把最后一个英文单词切成半个；中文按字符截断。
    """
    q = str(q or '').strip()
    if len(q) <= limit:
        return q
    s = q[:limit].rstrip(' ,;，；')
    if limit < len(q) and re.match(r'[A-Za-z0-9]', q[limit]) \
            and re.search(r'[A-Za-z0-9]$', s):
        sp = s.rfind(' ')
        if sp > 0:
            s = s[:sp]
    return s.strip(' ,;，；')


def compose_query(topic_part: str, phrase_part: str, suffix: str,
                  limit: int = QUERY_MAX_CHARS,
                  topic_word_cap: int = 2,
                  topic_word_floor: int = 1) -> str:
    """三段拼一条查询，超长时按"后缀 → 主题 → 维度"的顺序裁，最后按字符兜底。

    裁的顺序就是破坏力从小到大的顺序：
    - facet 后缀是**类型区分符**（适用条件/金额/未通过/审核），4 词留 1 词仍能区分
    - 主题段是**实体锚**，v6.129 的教训是"查询丢了主题词就全跑题"，所以留 2 词起步
    - 维度措辞是**叶子的区分依据**，最后才动

    topic_word_cap / topic_word_floor 是主题段两次截断的词数上限（默认 2→1，
    中文既有行为）。英文调用传更大的值，让专名实体（2~3 词）留得住。
    """
    t = _refine_query(str(topic_part or '')).split()
    p = _refine_query(str(phrase_part or '')).split()
    s = _refine_query(str(suffix or '')).split()

    def build() -> str:
        return ' '.join(t + p + s).strip()

    if len(build()) > limit and len(s) > 1:
        s = s[:1]
    if len(build()) > limit and len(t) > topic_word_cap:
        t = t[:topic_word_cap]
    if len(build()) > limit and len(t) > topic_word_floor:
        t = t[:topic_word_floor]
    if len(build()) > limit and len(p) > 1:
        p = p[:1]
    # v6.160.0：仍超长时先按字符裁主题、把位置留给 facet 后缀——后缀是区分符，
    # 被硬截断成同一个字会让四类查询撞成一条（v6.150 政策后缀实测）
    if len(build()) > limit and s:
        s_join = ' '.join(s)
        budget = limit - len(s_join) - 1
        if budget > 0 and len(' '.join(t)) > budget:
            t_clip = _clip_query(' '.join(t), budget)
            t = t_clip.split() if t_clip else []
        elif budget <= 0:
            s = _clip_query(s_join, limit).split()
    return _clip_query(build(), limit)


def generate_query_facets(question: str, preset_key: str = 'standard',
                          skip_facets: Optional[set] = None,
                          topic_part: Optional[str] = None,
                          phrase_part: Optional[str] = None) -> list:
    """为子问题生成 3~5 条分类型查询词（X-D18），primary 类含检索算子（X-D20）。

    返回 [{'facet': 类型名, 'query': 完整查询词, 'cures': 治什么病}, ...]，
    按 QUERY_FACETS 声明顺序截断到档位数——fact 永远在（基础面），
    primary 收尾（算子收窄放最后）。
    v6.123：内置维度关键词裁剪——按 question 内容自动跳过不适用的 facet
    （趋势判断不需要 counter、论文盘点不需要 fresh、落地不需要 evaluation），
    调用方也可通过 skip_facets 显式追加。
    v6.159.0：按问句语言选后缀表与长度上限（英文题不再拼中文后缀/中文维度）。
    """
    raw_q = (question or '').strip()
    q_lang = detect_language(raw_q)
    # v6.153.0：先换措辞再 refine —— 反过来会让 `_refine_query` 先把标签里的
    # 连接词（"与"）删掉，标签就匹配不上了。
    swapped = swap_label_for_phrase(raw_q)
    q = _refine_query(swapped) if q_lang == 'zh' else _refine_en_query(swapped)
    count = FACET_COUNT_BY_PRESET.get(preset_key, 4)
    skip = set(skip_facets or set())
    # v6.150.0：按主题换后缀。自己判，不让调用方传——两边判主题用同一张词表，
    # 才不会出现"维度按政策选、查询词按技术拼"的错位。
    _theme = detect_theme(q)
    _specs = facets_for_theme(_theme, q_lang)
    # v6.123 内置裁剪：按 question 内容自动判断不适用的 facet
    _q_lower = q.lower()
    if any(w in _q_lower for w in ('趋势', 'trend', '预测', 'future', '2027', '2028')):
        skip.add('counter')     # 趋势判断不需要反方
    if any(w in _q_lower for w in ('github', '开源', '论文', 'paper', 'benchmark',
                                    '盘点', '前沿', 'frontier')):
        skip.add('fresh')       # 论文/项目盘点不需要时效性
    # v6.150.0：把 '中小企业' / ' sme' 从这个词表里摘掉。
    # 它们是**主体规模词**，不是"落地路径"信号；而政策问句里"中小企业"几乎必然出现，
    # 于是每次都被静默砍掉 evaluation（审核/评分/认定办法）——那正是政策调研要的面。
    # 留下的四个词才是真的"落地路径"语义。
    if any(w in _q_lower for w in ('落地', 'adoption', '成本', 'cost',
                                   '部署', 'deployment', '选型')):
        skip.add('evaluation')  # 落地路径不需要评测方法论
    facets = []
    for name, spec in _specs.items():
        if name in skip:
            continue
        if len(facets) >= count:
            break
        if topic_part is not None or phrase_part is not None:
            # v6.154.0：知道分段就真按 28 字裁（旧行为是全 37~38 字）
            # v6.159.0：英文用 80 字符上限，主题段不按 2 词硬裁（保住专名实体）
            if q_lang == 'en':
                _q = compose_query(swap_label_for_phrase(topic_part or ''),
                                   swap_label_for_phrase(phrase_part or ''),
                                   spec['suffix'], limit=QUERY_MAX_CHARS_EN,
                                   topic_word_cap=99, topic_word_floor=99)
            else:
                _q = compose_query(swap_label_for_phrase(topic_part or ''),
                                   swap_label_for_phrase(phrase_part or ''),
                                   spec['suffix'])
        else:
            # v6.160.0：未知分段时也走 compose_query，避免硬截断把 facet 后缀切得彼此一样
            _q = compose_query(q, '', spec['suffix'],
                               limit=(QUERY_MAX_CHARS_EN if q_lang == 'en' else QUERY_MAX_CHARS),
                               topic_word_cap=99, topic_word_floor=99)
        facets.append({'facet': name, 'query': _q, 'cures': spec['cures']})
    return facets


@dataclass
class EvidenceRequirement:
    """证据需求单元（v6.139.0）——"这个问题需要什么才算被回答了"。

    在此之前，覆盖率的分母是**文档条数**：捞到 20 条就算够，20 条跑题的也算。
    有了 ER，分母换成"用户真正需要被回答的信息单元"，`findings_count` 那种
    "一条算一条"的口径才有东西可对。

    设计上的两条克制（对应 `docs/plans/2026-12-14-方案定稿-v2-采纳与否决.md` §3.1）：

    - **判据用枚举，不用 DSL**。`acceptance_rule` 那种可编程字符串会变成一座需要
      维护的小语言；七个枚举值覆盖现有场景，加规则就加枚举，配套一个测试。
    - **判不了就写 unknown**。`verified_claim*` / `primary_claim` 这几条要账本 claim 带
      `leaf_id`——v6.158.11 起 `add_claim(leaf_id=)` 落盘、reflect 按叶子汇总 claim 计数
      喂进来，四条 claim 判据（any_claim / verified_claim / verified_claim_with_number /
      primary_claim）由此**可判**；没给账本时仍返回 `unknown`，不冒充 `resolved`
      （v6.63「不可判定时不装懂」同一纪律）。
      `two_independent_roots` 自 v6.158.9 起**可判**：attribution 的 `root_count`
      （v6.158.0，与 provenance 同尺：派生根源不计）写回了叶子，`roots >= 2` 即满足。
    """
    requirement_id: str
    leaf_id: str = ''
    question: str = ''
    priority: str = 'important'          # critical / important / optional
    required_source_role: str = 'any'    # any / primary / official / academic
    time_window: str = ''
    fulfillment_rule: str = 'has_relevant_evidence'
    # v6.149.1：3 → 1。"几条相关"不是"够不够"的度量，见 DEFAULT_MIN_EVIDENCE 注释。
    min_evidence: int = 1
    status: str = 'unresolved'
    supporting_claim_ids: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict:
        return {
            'requirement_id': self.requirement_id,
            'leaf_id': self.leaf_id,
            'question': self.question,
            'priority': self.priority,
            'required_source_role': self.required_source_role,
            'time_window': self.time_window,
            'fulfillment_rule': self.fulfillment_rule,
            'min_evidence': self.min_evidence,
            'status': self.status,
            'supporting_claim_ids': self.supporting_claim_ids,
        }

    @classmethod
    def from_dict(cls, data: Dict) -> 'EvidenceRequirement':
        known = {f for f in cls.__dataclass_fields__}   # 忽略未来字段，旧文件仍可读
        return cls(**{k: v for k, v in (data or {}).items() if k in known})


# 优先级与判据的合法值：写在这里一处，plan/reflect/测试都从这里取
REQUIREMENT_PRIORITIES = ('critical', 'important', 'optional')
FULFILLMENT_RULES = (
    'has_relevant_evidence',      # 本版可判：相关结果够数
    'any_retrieved',              # 本版可判：至少捞到一条
    'any_claim',                  # v6.158.11 可判：叶子下 claim ≥1（账本 claim 带 leaf_id）
    'verified_claim',             # v6.158.11 可判：叶子下 status=verified 的 claim ≥1
    'verified_claim_with_number', # v6.158.11 可判：verified 且文本含数字（\d）的 claim ≥1
    'primary_claim',              # v6.158.11 可判：evidence_tier='B'（反查过一手）的 claim ≥1
    'two_independent_roots',      # v6.158.9 可判：叶子 root_count >= 2（与 provenance 同尺）
)

# claim 级判据 → reflect 按叶子汇总的 claim 计数里的键（v6.158.11）
_CLAIM_RULE_KEY = {
    'verified_claim': 'verified',
    'verified_claim_with_number': 'verified_with_number',
    'primary_claim': 'primary',
}
REQUIREMENT_STATUSES = ('unresolved', 'partially', 'resolved', 'unknown')

# 一条证据需求默认要几条相关证据才算满足。
#
# v6.149.1 从 3 改成 1。这道闸门是**真正生效的那道**：`derive_requirements` 用它给每个
# 叶子造一条 critical 需求，`reflect` 优先按需求判，所以前面 attribution 那个 3 改了而
# 这里不改，等于没改。
#
# 改的理由：条数不是"证据够不够"的度量。
#   - "有没有"  ← 1 条相关就是有。
#   - "够不够硬" ← 另一根轴，evidence_grade.py 管：cross_corroborated 要求 ≥2 个**独立
#     根源**，而 single_source **照样算证据**，只是标出来让读者知道。
#   - 而条数 ≠ 根源数：同一份文件被三个地区站转载，是 3 条、1 个根源（v6.149 读通 PDF 后
#     实测到的 T23/T25/T27 正是这种）。用 3 条去近似的"多源"，在这批数据上根本不成立。
#
# 实测依据（docs/dev/2026-12-15-判据错位实测-字段槽与关闭约束.md）：事故里 D19 **一条**
# 结果就把四个需求全答成 direct（山东政策原文写清了金额/条件/时限/机关），按 3 条判它
# "缺口"→ 补救轮白跑两轮，还可能补进噪音。那正是用户说的"要多次调研才知道"。
#
# 深度不靠这道闸门守：叶子覆盖（reflect.COVERAGE_THRESHOLD）、轮次上限、相关性 50 分线、
# Discovery Pass 都还在。这道闸门只管一件事——别再为同一件事凑条数。
DEFAULT_MIN_EVIDENCE = 1


def derive_requirements(leaf_id: str, question: str,
                        min_evidence: int = DEFAULT_MIN_EVIDENCE) -> List['EvidenceRequirement']:
    """为一个叶子生成默认证据需求：把"回答这个问题"写成一条 critical 需求。

    只生成一条，不按维度拆。理由：现在没有可靠的"这个叶子包含哪几个信息点"的
    结构化来源，硬拆出来的子需求全是猜的，而猜错的分母比没有分母更坏
    （覆盖率会一夜之间从 20% 变成 4%，没人说得清是真的差还是拆细了）。
    """
    return [EvidenceRequirement(
        requirement_id=f'ER-{leaf_id}-1',
        leaf_id=leaf_id,
        question=question,
        priority='critical',
        fulfillment_rule='has_relevant_evidence',
        min_evidence=min_evidence,
    )]


def fulfill_requirement(req: 'EvidenceRequirement', retrieved: int = 0,
                        relevant: int = 0,
                        supported: Optional[int] = None,
                        derivative: int = 0,
                        roots: Optional[int] = None,
                        claims: Optional[Dict[str, int]] = None) -> str:
    """按判据算需求状态。返回 REQUIREMENT_STATUSES 之一。

    `supported is None` 表示"账本还没有归属信息"——这时 claim 类判据只能给
    unknown。写 0 会把"没查"伪装成"查了没有"，那是本仓 v6.62 修过的同一类错。

    v6.158.5：`derivative` 是 relevant 里来自**派生根源**（转载/解读/聚合）的
    回声条次。全是回声（relevant - derivative <= 0）时相关数据再多也不算满足——
    同源复述不是独立证据。默认 0 = 不改变旧行为（判不了根源身份时不给它减分）。
    v6.158.9：`roots` 是叶子的独立证据根源数（`root_count`，与 provenance 同尺）。
    `two_independent_roots` 规则由此可判：≥2 resolved、1 partially、0 unresolved、
    None unknown（没 URL 判不了，不写成 unresolved）。
    v6.158.11：`claims` 是 reflect 从账本按叶子汇总的 claim 计数
    `{'total': n, 'verified': v, 'verified_with_number': vn, 'primary': p}`。
    四条 claim 级判据由此可判：any_claim（total≥1 即 resolved）与
    verified_claim / verified_claim_with_number / primary_claim
    （目标数≥1 resolved；有 claim 但没达标 partially；一条都没有 unresolved）。
    `claims is None`（没给账本）仍返回 unknown——不把"没查"写成"没有"。
    """
    rule = req.fulfillment_rule
    if rule == 'any_retrieved':
        return 'resolved' if retrieved >= 1 else 'unresolved'
    if rule == 'has_relevant_evidence':
        need = max(1, int(req.min_evidence or 1))
        if relevant >= need and relevant - derivative >= 1:
            return 'resolved'
        return 'partially' if relevant > 0 else 'unresolved'
    if rule == 'two_independent_roots':
        if roots is None:
            return 'unknown'            # 判不了（没有 URL）≠ 没有根源
        if roots >= 2:
            return 'resolved'
        return 'partially' if roots == 1 else 'unresolved'
    if rule == 'any_claim' or rule in _CLAIM_RULE_KEY:
        if claims is None:
            return 'unknown'            # 没给账本 = 没查，不是"没有 claim"
        total = int((claims or {}).get('total', 0) or 0)
        if rule == 'any_claim':
            return 'resolved' if total >= 1 else 'unresolved'
        n = int((claims or {}).get(_CLAIM_RULE_KEY[rule], 0) or 0)
        if n >= 1:
            return 'resolved'
        return 'partially' if total >= 1 else 'unresolved'
    # 其余枚举值（尚未落地的判据）如实返回 unknown
    return 'unknown'


@dataclass
class SubQuestion:
    """
    子问题（MECE 问题树的节点）

    每个子问题包含：
    - 可验证的假设（Hypothesis-Driven）
    - 匹配的数据源（MCP/Skill/内置/降级）
    - 子问题（形成树结构）
    - v5.1 新增：问题链节点元数据（证据/置信度/查询历史/反思记录）
    - v6.0 新增：多视角（专家团角色）与证据充分性计数
    """
    id: str                                    # 唯一标识
    question: str                              # 子问题描述
    hypothesis: str = ''                       # 可验证假设
    data_sources: List[str] = field(default_factory=list)  # 匹配的数据源
    depth: int = 0                             # 在树中的深度（0=根）
    children: List['SubQuestion'] = field(default_factory=list)  # 子问题
    parent_id: Optional[str] = None            # 父节点 ID
    keywords: List[str] = field(default_factory=list)  # 搜索关键词
    # v6.119（X-D18）：按信息需求类型扇出的查询词集
    # [{'facet': 'fact', 'query': '...', 'cures': '基础面'}, ...]
    query_facets: List[Dict] = field(default_factory=list)
    status: str = 'pending'  # pending/searching/verified/conflict/supplementing/completed
    search_count: int = 0                      # 已搜索次数
    # v6.139：findings_count 的定义收窄为 relevant_count 的镜像。
    # 它唯一的读方（reflect._identify_gaps）拿它判"够不够"，所以必须是"相关的条数"
    # 而不是"捞到的条数"——否则 20 条跑题结果就能关掉缺口（把「恒 0」换成「恒够」）。
    findings_count: int = 0                    # 已发现的**相关**证据数
    # v5.1 新增：问题链节点元数据（对齐秘塔 + Kimi）
    evidence: List[Dict] = field(default_factory=list)      # 关键证据 [{statement, source_url, source_domain, craap_grade}]
    confidence: float = 0.0                                  # 置信度 0-1
    search_queries: List[str] = field(default_factory=list)  # 已执行的搜索查询历史
    reflection_notes: List[str] = field(default_factory=list)  # 反思记录
    # v6.0 新增
    perspectives: List[str] = field(default_factory=list)    # 多视角角色（专家团注入）
    evidence_count: int = 0                                  # 独立来源数（证据充分性判据）
    # v6.139 新增：三档计数分开记（归属是检索事实，支持是语义判断）
    retrieved_count: int = 0                   # 归属到本叶子的结果条数（含跑题）
    relevant_count: int = 0                    # 其中相关性达标的条数
    unjudgeable_count: int = 0                 # 相关性判不出来的条数（capped/未评分）
    supported_claim_count: Optional[int] = None  # 能被账本 claim 支撑的条数；None=未知
    # v6.158.0：相关结果覆盖的**独立证据根源**数（attribution.root_count 写回）
    root_count: Optional[int] = None             # None=判不了（没有 URL）
    # v6.158.5：相关条次里来自**派生根源**（转载/解读/聚合）的「回声」条次。
    # 全是回声（derivative_relevant_count >= relevant_count > 0）时需求不算满足——
    # 同源复述只抬高条次，不是独立证据。
    derivative_relevant_count: int = 0
    # v6.139 新增：这个叶子需要什么才算被回答
    evidence_requirements: List[EvidenceRequirement] = field(default_factory=list)

    def __post_init__(self):
        # 默认需求只在这里生成一次：手写的（从 JSON 读回的）优先，不被覆盖
        if not self.evidence_requirements:
            self.evidence_requirements = derive_requirements(self.id, self.question)

    def add_child(self, child: 'SubQuestion') -> None:
        """添加子问题"""
        child.parent_id = self.id
        child.depth = self.depth + 1
        self.children.append(child)

    def is_leaf(self) -> bool:
        """是否为叶子节点"""
        return len(self.children) == 0

    def requirement_statuses(self, claims: Optional[Dict[str, int]] = None) -> Dict[str, str]:
        """本节点全部需求的当前状态（供回执与校验器读）。

        `claims`（v6.158.11）：该叶子按账本汇总的 claim 计数
        `{'total':…,'verified':…,'verified_with_number':…,'primary':…}`；
        不传 → claim 级判据 unknown。
        """
        return {r.requirement_id: fulfill_requirement(
            r, self.retrieved_count, self.relevant_count,
            self.supported_claim_count,
            derivative=self.derivative_relevant_count,
            roots=self.root_count,
            claims=claims)
            for r in self.evidence_requirements}

    def to_dict(self) -> Dict:
        """转为字典"""
        return {
            'id': self.id,
            'question': self.question,
            'hypothesis': self.hypothesis,
            'data_sources': self.data_sources,
            'depth': self.depth,
            'parent_id': self.parent_id,
            'keywords': self.keywords,
            'query_facets': self.query_facets,
            'status': self.status,
            'search_count': self.search_count,
            'findings_count': self.findings_count,
            'evidence': self.evidence,
            'confidence': self.confidence,
            'search_queries': self.search_queries,
            'reflection_notes': self.reflection_notes,
            'perspectives': self.perspectives,
            'evidence_count': self.evidence_count,
            'retrieved_count': self.retrieved_count,
            'relevant_count': self.relevant_count,
            'unjudgeable_count': self.unjudgeable_count,
            'supported_claim_count': self.supported_claim_count,
            'root_count': self.root_count,
            'derivative_relevant_count': self.derivative_relevant_count,
            'evidence_requirements': [r.to_dict() for r in self.evidence_requirements],
            'children': [c.to_dict() for c in self.children],
        }


CONFIRM_STATUSES = ('pending', 'confirmed', 'adjusted', 'rejected')


@dataclass
class ResearchPlan:
    """
    调研计划

    Phase 1 (Plan) 的输出，Phase 2 (Execute) 的输入。
    """
    topic: str                                          # 调研主题
    goal: str = ''                                      # 调研目标
    depth: str = 'standard'                             # 调研深度：quick/standard/deep
    dimensions: List[str] = field(default_factory=list) # 调研维度
    time_range: str = ''                                # 时间范围
    language: str = ''                                  # 语言偏好（zh/en/auto）
    region: str = ''                                    # 区域（cn/global）
    issue_tree: List[SubQuestion] = field(default_factory=list)  # MECE 问题树
    created_at: str = ''                                # 创建时间
    estimated_duration: str = ''                        # 预估时长
    estimated_sources: int = 0                          # 预估数据源数
    # v6.0 新增：待确认/未答问题清单（计划确认门 + 停止条件的输入）
    unanswered_questions: List[str] = field(default_factory=list)
    # v6.6：因超出档位上限而被丢弃的维度（截断必须留痕，不得静默）
    dropped_dimensions: List[str] = field(default_factory=list)
    # v6.159.0：规划元信息（语言/识别模板/置信度/抽取实体/维度来源/是否要求 Lead 补维度）
    planning_meta: Dict[str, Any] = field(default_factory=dict)
    # v6.161.0：可选计划确认 artifact（咨询性记录，不设硬门、不改变默认行为）。
    # 默认 pending；只有显式调用 record_confirmation() 或 --plan-confirm 才写入状态。
    confirm_status: str = 'pending'
    confirmed_at: str = ''
    confirm_notes: str = ''

    def __post_init__(self):
        if not self.created_at:
            self.created_at = datetime.now().isoformat()

    def record_confirmation(self, status: str = 'confirmed',
                            notes: str = '') -> 'ResearchPlan':
        """可选：记录计划确认结论（pending/confirmed/adjusted/rejected）。

        只写三个咨询性字段，不参与 run_state、证据门禁、发布校验，也不阻止执行；
        旧计划没有这三个字段时 load 仍默认 pending。非法状态直接抛 ValueError。
        """
        st = str(status or '').strip().lower()
        if st not in CONFIRM_STATUSES:
            raise ValueError(f'confirm_status 必须是 {CONFIRM_STATUSES} 之一，收到 {status!r}')
        self.confirm_status = st
        self.confirm_notes = ' '.join(str(notes or '').split())
        self.confirmed_at = '' if st == 'pending' else datetime.now().isoformat()
        return self

    def to_dict(self) -> Dict:
        """转为字典"""
        return {
            'topic': self.topic,
            'goal': self.goal,
            'depth': self.depth,
            'dimensions': self.dimensions,
            'time_range': self.time_range,
            'language': self.language,
            'region': self.region,
            'issue_tree': [q.to_dict() for q in self.issue_tree],
            'created_at': self.created_at,
            'estimated_duration': self.estimated_duration,
            'estimated_sources': self.estimated_sources,
            'unanswered_questions': self.unanswered_questions,
            'dropped_dimensions': self.dropped_dimensions,
            'planning_meta': self.planning_meta,
            'confirm_status': self.confirm_status,
            'confirmed_at': self.confirmed_at,
            'confirm_notes': self.confirm_notes,
        }

    def save(self, path: str) -> None:
        """保存为 JSON 文件"""
        Path(path).write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding='utf-8'
        )

    @classmethod
    def load(cls, path: str) -> 'ResearchPlan':
        """从 JSON 文件加载"""
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        return cls.from_dict(data)

    @classmethod
    def _subquestion_from_dict(cls, q: Any) -> Any:
        """递归还原子问题（**children 也要还原**）。

        v6.107 实测的缺陷：旧的 `from_dict` 只还原**顶层**，
        于是读回来的计划里 `children` 仍然是 **dict** ——
        任何遍历（`get_all_questions` / `get_leaf_questions` /
        `validate_mece` / `to_mermaid`）都会 `AttributeError:
        'dict' object has no attribute 'children'`。
        旧测试只断言 `loaded.topic`，没碰树，所以一直没露头。
        """
        if not isinstance(q, dict):
            return q
        data = dict(q)
        data['children'] = [cls._subquestion_from_dict(c)
                            for c in (data.get('children') or [])]
        # v6.139：证据需求从 JSON 读回时要还原成对象。
        # 不还原的话 `requirement_statuses()` 会在 dict 上取 `.fulfillment_rule`
        # 直接 AttributeError —— 而它只在"有需求"的分支里被调用，
        # 空需求的老计划读回完全看不出来，问题会推迟到线上才发现。
        reqs = data.get('evidence_requirements')
        if reqs:
            data['evidence_requirements'] = [
                EvidenceRequirement.from_dict(r) if isinstance(r, dict) else r
                for r in reqs]
        return SubQuestion(**data)

    @classmethod
    def from_dict(cls, data: Dict) -> 'ResearchPlan':
        """从字典构建"""
        tree_data = data.get('issue_tree', [])
        issue_tree = [cls._subquestion_from_dict(q) for q in tree_data]
        return cls(
            topic=data.get('topic', ''),
            goal=data.get('goal', ''),
            depth=data.get('depth', 'standard'),
            dimensions=data.get('dimensions', []),
            time_range=data.get('time_range', ''),
            language=data.get('language', ''),
            region=data.get('region', ''),
            issue_tree=issue_tree,
            created_at=data.get('created_at', ''),
            estimated_duration=data.get('estimated_duration', ''),
            estimated_sources=data.get('estimated_sources', 0),
            unanswered_questions=data.get('unanswered_questions', []),
            dropped_dimensions=data.get('dropped_dimensions', []),
            planning_meta=data.get('planning_meta', {}) or {},
            confirm_status=str(data.get('confirm_status') or 'pending'),
            confirmed_at=str(data.get('confirmed_at') or ''),
            confirm_notes=str(data.get('confirm_notes') or ''),
        )

    def get_all_questions(self) -> List[SubQuestion]:
        """获取所有子问题（扁平化）"""
        result = []
        def _collect(q: SubQuestion):
            result.append(q)
            for child in q.children:
                _collect(child)
        for q in self.issue_tree:
            _collect(q)
        return result

    def get_leaf_questions(self) -> List[SubQuestion]:
        """获取所有叶子节点子问题"""
        return [q for q in self.get_all_questions() if q.is_leaf()]


# ============================================================
# MECE 问题树
# ============================================================

class IssueTree:
    """
    MECE 问题树

    提供问题树的操作和验证：
    - 添加子问题
    - MECE 验证（重叠检查、覆盖检查）
    - 可视化（Mermaid 图表）
    - 遍历（DFS/BFS）
    """

    def __init__(self):
        self.roots: List[SubQuestion] = []

    def add_root(self, question: str, hypothesis: str = '',
                 data_sources: Optional[List[str]] = None,
                 keywords: Optional[List[str]] = None) -> SubQuestion:
        """添加根问题"""
        q = SubQuestion(
            id=self._gen_id(),
            question=question,
            hypothesis=hypothesis,
            data_sources=data_sources or [],
            depth=0,
            keywords=keywords or [],
        )
        self.roots.append(q)
        return q

    def add_child(self, parent: SubQuestion, question: str,
                  hypothesis: str = '',
                  data_sources: Optional[List[str]] = None,
                  keywords: Optional[List[str]] = None) -> SubQuestion:
        """添加子问题"""
        q = SubQuestion(
            id=self._gen_id(),
            question=question,
            hypothesis=hypothesis,
            data_sources=data_sources or [],
            depth=parent.depth + 1,
            parent_id=parent.id,
            keywords=keywords or [],
        )
        parent.add_child(q)
        return q

    @staticmethod
    def _gen_id() -> str:
        """生成唯一 ID"""
        return f"q_{uuid.uuid4().hex[:8]}"

    # ------------------------------------------------------------
    # MECE 验证
    # ------------------------------------------------------------

    def validate_mece(self) -> Dict[str, Any]:
        """
        验证 MECE 原则

        Returns:
            {
                'is_mece': bool,           # 是否满足 MECE
                'overlap_score': float,    # 重叠度（0=无重叠，越低越好）
                'coverage_score': float,   # 覆盖度（1=完全覆盖，越高越好）
                'coverage_basis': 'structural_proxy',  # 覆盖度只是结构代理（见下）
                'coverage_is_proxy': True,
                'coverage_meaningful': bool,  # 骨架无子节点时为 False（分数是平凡默认值）
                'coverage_definition': str,
                'issues': List[str],       # 发现的问题
                'suggestions': List[str],  # 改进建议
            }

        v6.159.0 边界声明：`coverage_score` 是**结构代理**——「子节点数落在 3–7 的
        父节点占比」。它**不是语义覆盖**：不检查子问题是否覆盖了主题的所有面向，
        叶子全写着无效内容也能拿 1.00。语义覆盖要靠证据账本（叶子有没有被证据
        回答，见 reflect/EvidenceRequirement），别拿这个数当"覆盖全了"的证明。
        """
        issues = []
        suggestions = []

        # 检查每层子问题是否有重叠
        all_questions = self._collect_all()
        for q in all_questions:
            if not q.children:
                continue
            # 检查子问题之间的关键词重叠
            child_keywords = [set(c.keywords) for c in q.children if c.keywords]
            for i in range(len(child_keywords)):
                for j in range(i + 1, len(child_keywords)):
                    overlap = child_keywords[i] & child_keywords[j]
                    if overlap:
                        issues.append(
                            f"子问题 '{q.children[i].question}' 和 '{q.children[j].question}' "
                            f"关键词重叠: {overlap}"
                        )

            # 检查子问题数量（MECE 通常 3-7 个）
            n = len(q.children)
            if n < 3:
                suggestions.append(f"'{q.question}' 的子问题只有 {n} 个，可能未穷尽（建议 3-7 个）")
            elif n > 7:
                suggestions.append(f"'{q.question}' 的子问题有 {n} 个，可能过于分散（建议 3-7 个）")

        # 检查是否有假设
        no_hypothesis = [q for q in all_questions if q.is_leaf() and not q.hypothesis]
        if no_hypothesis:
            issues.append(f"{len(no_hypothesis)} 个叶子子问题缺少可验证假设")

        # 检查是否匹配数据源
        no_sources = [q for q in all_questions if q.is_leaf() and not q.data_sources]
        if no_sources:
            issues.append(f"{len(no_sources)} 个叶子子问题未匹配数据源")

        # 计算 MECE 分数
        # v6.107：**两个分数之前都是「写死的/名不副实」的** ——
        #   ① overlap_score 恒为 0.0，也就是它**永远**说「无重叠」，
        #      而同一个输出里的 issues 却在报真实重叠
        #      （实测：issues 写着「'性能对比' 和 '性能基准' 关键词重叠: {'性能','吞吐'}」，
        #      overlap_score 同时是 0.00）—— **同一份输出自相矛盾**；
        #   ② coverage_score 说是「覆盖度」，算的却是「叶子有没有假设」，
        #      而 suggestions 说的又是另一件事（子问题数量 3-7）。
        #      规格（dr-023）写的是「覆盖不全时 coverage_score < 1.0 并给出 suggestions」
        #      —— 现在这两者**互不相干**。
        # 现在两个分数各归各的：overlap 按**实际关键词重叠**算（同父节点下
        # 任意两子问题的 Jaccard，取全树最大的一对）；coverage 按
        # **suggestions 说的那件事**算（子问题数量落在 3-7 的父节点占比）。
        overlap_score = 0.0
        for q in all_questions:
            if not q.children:
                continue
            kws = [set(c.keywords) for c in q.children if c.keywords]
            for i in range(len(kws)):
                for j in range(i + 1, len(kws)):
                    union = kws[i] | kws[j]
                    if not union:
                        continue
                    jac = len(kws[i] & kws[j]) / len(union)
                    if jac > overlap_score:
                        overlap_score = jac

        parents = [q for q in all_questions if q.children]
        if parents:
            in_band = sum(1 for q in parents if 3 <= len(q.children) <= 7)
            coverage_score = in_band / len(parents)
        else:
            coverage_score = 1.0

        is_mece = len(issues) == 0

        return {
            'is_mece': is_mece,
            'overlap_score': overlap_score,
            'coverage_score': coverage_score,
            # v6.159.0：明说这个分数是什么——结构代理，不是语义覆盖
            'coverage_basis': 'structural_proxy',
            'coverage_is_proxy': True,
            'coverage_meaningful': bool(parents),
            'coverage_definition': (
                'coverage_score = 子节点数在 3–7 的父节点占比（结构代理，'
                '不检查语义覆盖；无子节点的骨架计划默认为 1.00 但无意义；'
                '语义覆盖看证据账本/EvidenceRequirement）'),
            'issues': issues,
            'suggestions': suggestions,
            'total_questions': len(all_questions),
            'leaf_questions': len([q for q in all_questions if q.is_leaf()]),
            'max_depth': max((q.depth for q in all_questions), default=0),
        }

    def _collect_all(self) -> List[SubQuestion]:
        """收集所有节点"""
        result = []
        def _collect(q: SubQuestion):
            result.append(q)
            for child in q.children:
                _collect(child)
        for q in self.roots:
            _collect(q)
        return result

    # ------------------------------------------------------------
    # 可视化
    # ------------------------------------------------------------

    def to_mermaid(self) -> str:
        """
        生成 Mermaid 图表（mindmap 或 graph TD）

        Returns:
            Mermaid 语法字符串
        """
        lines = ["graph TD"]
        # 添加节点
        for root in self.roots:
            self._add_mermaid_node(root, lines)
        # 添加边
        for root in self.roots:
            self._add_mermaid_edges(root, lines)
        return '\n'.join(lines)

    def _add_mermaid_node(self, q: SubQuestion, lines: List[str]) -> None:
        """添加 Mermaid 节点"""
        # 节点 ID 用 q.id，文本截断
        # 优化：如果问题包含 " — " 分隔符（PlanGenerator 自动生成的格式），
        # 只显示分隔符后的维度部分，避免所有节点显示相同前缀
        text = q.question
        if ' — ' in text:
            # 取分隔符后的部分，更简洁
            text = text.split(' — ', 1)[1]
        text = text[:50].replace('"', "'").replace('\n', ' ')
        shape = f'["{text}"]'
        lines.append(f"    {q.id}{shape}")
        for child in q.children:
            self._add_mermaid_node(child, lines)

    def _add_mermaid_edges(self, q: SubQuestion, lines: List[str]) -> None:
        """添加 Mermaid 边"""
        for child in q.children:
            lines.append(f"    {q.id} --> {child.id}")
            self._add_mermaid_edges(child, lines)

    def to_markdown(self, indent: int = 2) -> str:
        """生成 Markdown 大纲"""
        lines = []
        for root in self.roots:
            self._add_markdown_node(root, lines, 0, indent)
        return '\n'.join(lines)

    def _add_markdown_node(self, q: SubQuestion, lines: List[str],
                           level: int, indent: int) -> None:
        prefix = ' ' * (level * indent)
        bullet = '-' if level == 0 else '*'
        line = f"{prefix}{bullet} {q.question}"
        if q.hypothesis:
            line += f"\n{prefix}  假设: {q.hypothesis}"
        if q.data_sources:
            line += f"\n{prefix}  数据源: {', '.join(q.data_sources)}"
        lines.append(line)
        for child in q.children:
            self._add_markdown_node(child, lines, level + 1, indent)


# ============================================================
# 数据源匹配器
# ============================================================

class DataSourceMatcher:
    """
    数据源匹配器

    根据子问题的特征匹配最合适的数据源：
    - 学术类问题 → arxiv / paper-search / sciverse
    - 社区类问题 → agent-reach / last30days
    - 开源类问题 → oss-finder
    - 技术文档类 → context7 / defuddle
    - 综合类 → tavily / firecrawl / open-websearch / websearch
    """

    # 关键词到数据源的映射
    KEYWORD_SOURCE_MAP = {
        # 学术
        '论文': ['arxiv', 'paper-search', 'sciverse'],
        'paper': ['arxiv', 'paper-search', 'sciverse'],
        '学术': ['arxiv', 'paper-search', 'sciverse'],
        'academic': ['arxiv', 'paper-search', 'sciverse'],
        '研究': ['arxiv', 'paper-search', 'sciverse', 'tavily'],
        'research': ['arxiv', 'paper-search', 'sciverse', 'tavily'],
        '引用': ['sciverse', 'paper-search'],
        'citation': ['sciverse', 'paper-search'],
        'arxiv': ['arxiv'],
        'pubmed': ['paper-search'],
        # 专利（v6.158.28：EPO OPS 官方免费 API；需 EPO_OPS_KEY/SECRET，缺则计划里标明缺配置）
        '专利': ['epo-ops'],
        'patent': ['epo-ops'],
        'patents': ['epo-ops'],
        '知识产权': ['epo-ops'],
        # 元宝搜索（v6.158.31：腾讯云 WSA 全网搜索；需 TENCENTCLOUD_WSA_APIKEY）
        '元宝': ['yuanbao'],
        'yuanbao': ['yuanbao'],
        # Bing 搜索（v6.158.33：open-websearch 免 key MCP 优先，Bing 学术免 key 兜底，
        # HasData Bing MCP 需 HASDATA_API_KEY 且月度限额，排最后做结构化补充）
        'bing': ['open-websearch', 'bing-academic', 'bing-hasdata'],
        '必应': ['open-websearch', 'bing-academic', 'bing-hasdata'],
        # 社区
        '社区': ['agent-reach', 'last30days'],
        'community': ['agent-reach', 'last30days'],
        '讨论': ['agent-reach', 'last30days'],
        'discussion': ['agent-reach', 'last30days'],
        'reddit': ['agent-reach', 'last30days'],
        '知乎': ['agent-reach'],
        '小红书': ['agent-reach'],
        'twitter': ['agent-reach', 'last30days'],
        '微博': ['agent-reach'],
        '哔哩哔哩': ['agent-reach'],
        'bilibili': ['agent-reach'],
        'youtube': ['agent-reach', 'last30days'],
        '播客': ['agent-reach'],
        'podcast': ['agent-reach'],
        # 开源
        '开源': ['oss-finder'],
        'open source': ['oss-finder'],
        'github': ['oss-finder'],
        'gitlab': ['oss-finder'],
        'gitee': ['oss-finder'],
        'npm': ['oss-finder'],
        'pypi': ['oss-finder'],
        '包': ['oss-finder', 'context7'],
        'package': ['oss-finder', 'context7'],
        '库': ['oss-finder', 'context7'],
        'library': ['oss-finder', 'context7'],
        '框架': ['oss-finder', 'context7', 'tavily'],
        'framework': ['oss-finder', 'context7', 'tavily'],
        # 技术文档
        '文档': ['context7', 'defuddle'],
        'docs': ['context7', 'defuddle'],
        'documentation': ['context7', 'defuddle'],
        'api': ['context7', 'defuddle', 'tavily'],
        '教程': ['context7', 'defuddle', 'tavily'],
        'tutorial': ['context7', 'defuddle', 'tavily'],
        # 时效性
        '最新': ['last30days', 'tavily'],
        'latest': ['last30days', 'tavily'],
        '最近': ['last30days', 'tavily'],
        'recent': ['last30days', 'tavily'],
        '趋势': ['last30days', 'tavily'],
        'trend': ['last30days', 'tavily'],
        '2025': ['last30days', 'tavily'],
        '2026': ['last30days', 'tavily'],
        # 对比（v6.158.32：不限次数的 websearch 优先；tavily/firecrawl 限额源只做补充）
        '对比': ['websearch', 'tavily', 'firecrawl'],
        'compare': ['websearch', 'tavily', 'firecrawl'],
        'vs': ['websearch', 'tavily', 'firecrawl'],
        # 性能
        '性能': ['websearch', 'oss-finder', 'tavily'],
        'performance': ['websearch', 'oss-finder', 'tavily'],
        '基准': ['websearch', 'tavily'],
        'benchmark': ['websearch', 'tavily'],
    }

    @classmethod
    def match(cls, question: str, keywords: Optional[List[str]] = None) -> List[str]:
        """
        匹配数据源

        Args:
            question: 子问题描述
            keywords: 关键词列表

        Returns:
            匹配的数据源列表（去重，按匹配次数排序）
        """
        text = (question + ' ' + ' '.join(keywords or [])).lower()
        source_scores: Dict[str, int] = {}

        for keyword, sources in cls.KEYWORD_SOURCE_MAP.items():
            if keyword.lower() in text:
                for source in sources:
                    source_scores[source] = source_scores.get(source, 0) + 1

        # 按匹配次数排序
        sorted_sources = sorted(source_scores.items(), key=lambda x: -x[1])
        return [source for source, _ in sorted_sources]

    @classmethod
    def get_default_sources(cls) -> List[str]:
        """获取默认数据源（综合搜索）；不限次数的源优先，限额免费源排最后做补充。

        保留 tavily 在默认列表里（调用方/计划可把它当补充源），但顺序必须排在
        open-websearch / websearch 之后——v6.158.32 免费额度策略。
        """
        return ['open-websearch', 'websearch', 'tavily']


# ============================================================
# 调研计划生成器
# ============================================================

class PlanGenerator:
    """
    调研计划生成器

    工作流程：
    1. clarify_topic(): 澄清模糊主题（如需要）
    2. generate_issue_tree(): 生成 MECE 问题树（由 Claude LLM 完成）
    3. generate_hypotheses(): 为每个子问题生成可验证假设
    4. match_data_sources(): 匹配数据源
    5. generate_plan(): 输出 ResearchPlan
    """

    # 深度模式预设
    DEPTH_PRESETS = {
        'quick': {
            'description': '快速调研（1-2 分钟）',
            'max_sub_questions': 3,
            'max_depth': 1,
            'sources_per_question': 2,
            'estimated_duration': '1-2 分钟',
            'estimated_sources': '5-10',
        },
        'standard': {
            'description': '标准调研（3-5 分钟）',
            'max_sub_questions': 5,
            'max_depth': 2,
            'sources_per_question': 3,
            'estimated_duration': '3-5 分钟',
            'estimated_sources': '15-25',
        },
        'deep': {
            'description': '深度调研（10-20 分钟）',
            'max_sub_questions': 8,
            'max_depth': 3,
            'sources_per_question': 5,
            'estimated_duration': '10-20 分钟',
            'estimated_sources': '30-50',
        },
        # v6.3 补齐：--depth extreme 此前无条目被静默按 standard 处理
        'extreme': {
            'description': '极深调研（20-40 分钟）',
            'max_sub_questions': 12,
            'max_depth': 3,
            'sources_per_question': 8,
            'estimated_duration': '20-40 分钟',
            'estimated_sources': '50-80',
        },
    }

    # 常见维度模板
    #
    # 每类维度都必须能回答"这个主题真正要问什么"。反面教材见 GENERIC_DIMENSIONS：
    # 拿技术骨架去套政策问题，五个叶子里四个天然不可能有证据。
    DIMENSION_TEMPLATES = {
        'tech_select': ['性能', '生态', '学习曲线', '生产案例', '社区活跃度', '文档质量'],
        'comparison': ['特性对比', '性能基准', '适用场景', '生态成熟度', '迁移成本'],
        'trend': ['当前状态', '技术演进', '社区动态', '未来方向', '潜在风险'],
        'best_practice': ['核心原则', '常见模式', '反模式', '工具链', '案例分析'],
        'academic': ['理论基础', '关键论文', '实验方法', '数据集', '评估指标', '开源实现'],
        # v6.150.0：政策/补贴/申报类。这五维直接照着一份真实政策原文的段落结构定的
        # （《专精特新中小企业认定标准》：认定条件写门槛、支持政策写金额比例、申报流程
        #  写材料时限、发文机关与文号写依据），不是凭空想的框架。
        'policy': ['适用对象与认定条件', '支持力度与奖补标准',
                   '申报流程与所需材料', '执行期限与时间节点', '政策依据与发文机关'],
        # v6.150.0：市场/行业/产业类。
        'market': ['市场规模与增速', '竞争格局与份额', '产业链与利润分配',
                   '驱动因素与约束', '区域差异'],
        # v6.150.0：企业/项目尽调类。
        'company': ['业务结构与收入构成', '财务与经营质量', '团队与治理',
                    '风险与诉讼', '可比公司与估值'],
        # v6.159.0：法律/刑罚/责任认定（官方 DRB 死刑题、ADAS 责任题）
        'legal': ['法律依据与适用范围', '责任认定与归责原则', '典型案例与裁判规则',
                  '监管要求与合规义务', '争议焦点与抗辩空间'],
        # v6.159.0：投资哲学/投资方法
        'investment': ['投资理念与原则', '决策方法与估值框架', '代表案例复盘',
                       '能力圈与边界', '批评与局限性'],
        # v6.159.0：软件插件/扩展对比（在通用 comparison 之前的更具体意图）
        'tech_compare': ['功能与特性对比', '性能与稳定性', '插件生态与扩展性',
                         '使用体验与学习曲线', '局限与迁移成本'],
    }

    # v6.159.0：英文主题的维度模板——英文题不允许出现中文维度词。
    DIMENSION_TEMPLATES_EN = {
        'tech_select': ['Performance', 'Ecosystem', 'Learning curve',
                        'Production use cases', 'Community activity',
                        'Documentation quality'],
        'comparison': ['Feature comparison', 'Performance benchmarks',
                       'Applicable scenarios', 'Ecosystem maturity',
                       'Migration cost'],
        'trend': ['Current state', 'Technology evolution', 'Community activity',
                  'Future directions', 'Potential risks'],
        'best_practice': ['Core principles', 'Common patterns', 'Anti-patterns',
                          'Toolchain', 'Case studies'],
        'academic': ['Theoretical foundations', 'Key papers',
                     'Experimental methods', 'Datasets', 'Evaluation metrics',
                     'Open-source implementations'],
        'policy': ['Applicability and eligibility', 'Support amounts and standards',
                   'Application process and materials', 'Deadlines and timelines',
                   'Legal basis and issuing authority'],
        'market': ['Market size and growth', 'Competitive landscape and share',
                   'Value chain and profit pools', 'Drivers and constraints',
                   'Regional differences'],
        'company': ['Business mix and revenue', 'Financial quality',
                    'Management and governance', 'Litigation and risks',
                    'Comparable valuation'],
        'legal': ['Legal framework and scope', 'Liability allocation and standards',
                  'Case law and precedents',
                  'Regulatory requirements and compliance',
                  'Open disputes and defenses'],
        'investment': ['Investment philosophy and principles',
                       'Decision process and valuation framework',
                       'Representative case studies',
                       'Circle of competence and boundaries',
                       'Criticism and limitations'],
        'tech_compare': ['Feature comparison', 'Performance and stability',
                         'Plugin ecosystem and extensibility',
                         'Usability and learning curve',
                         'Limitations and switching costs'],
    }

    # 通用 MECE 骨架：主题未命中 DIMENSION_TEMPLATES 时的兜底。
    # 此前兜底是 ['综合']，导致 --effort deep 也只生成 1 个子问题，
    # breadth/并行子 Agent 编排整体落空。
    #
    # 但它自身是**技术选型骨架**，套错主题的代价 v6.150.0 实测过：政策问句套上它，
    # 5 个叶子 4 个天然不可能有证据（"奖励标准"没有"技术路线"），覆盖率 23%，
    # 反思三轮不动、drill 补 26 条新结果仍是 4 个空叶子。
    # 所以命中不了任何模板时，宁可用**主题自己的词**拆维度，也别硬套这套骨架——
    # 见 `_topic_dims`。
    GENERIC_DIMENSIONS = [
        '现状与主要玩家', '技术路线与实现方式', '生态与成熟度',
        '风险与局限', '落地成本与路径',
    ]

    # v6.159.0：英文题的兜底骨架（英文题不许落中文维度词）
    GENERIC_DIMENSIONS_EN = [
        'Current state and key players', 'Technology approaches and implementation',
        'Ecosystem and maturity', 'Risks and limitations', 'Adoption cost and path',
    ]

    @staticmethod
    def _detect_intent(topic_lower: str, lang: str) -> tuple:
        """主题类型/意图检测，返回 (detected_dimension, template_confidence)。

        v6.160.0：词边界 + 去泛词（比较/选择/研究/research 不再单凭一个词套错模板）。
        命中的是明确信号才给 high；模糊题返回 '' / low，由调用方要求 Lead 补 --dimensions。
        - 主题型（政策/法律/投资/企业/市场）先判；
        - 软件插件对比（tech_compare）先于通用对比；
        - 学术模板只认论文/文献/研究方法等强信号，或中文题以“研究”作名词结尾。
        """
        low = str(topic_lower or '').lower()
        # v6.160.0：学术强信号先于主题——纯粹“文献综述/论文/研究进展”不因题面顺带
        # 出现 market/industry 就被套成市场模板（DRB id=72 literature review）
        acad_strong = ('论文', '文献', '综述', '学术', '研究方法', '研究进展',
                       '研究成果', '实验方法', '数据集', '评估指标', '关键论文',
                       'paper', 'papers', 'literature', 'academic',
                       'literature review', 'systematic review', 'bibliometric',
                       'peer-reviewed', 'research progress')
        if any(_kw_hit(low, kw) for kw in acad_strong):
            return 'academic', 'high'
        theme = detect_theme(low)
        if theme:
            return theme, 'high'
        if any(_kw_hit(low, kw) for kw in INTENT_KEYWORDS['tech_compare']):
            return 'tech_compare', 'high'
        comp = ('vs', 'versus', 'compare', 'comparison', 'difference', 'differences',
                'trade-off', 'tradeoffs', '对比', '对比分析', '比较分析', '横向比较',
                '区别', '差异', '异同')
        if any(_kw_hit(low, kw) for kw in comp):
            return 'comparison', 'high'
        trend = ('趋势', '演进', '未来方向', '未来发展', '未来会如何发展',
                 '未来如何发展', '未来走向', '发展前景', 'trend', 'trends',
                 'future', 'roadmap')
        if any(_kw_hit(low, kw) for kw in trend):
            return 'trend', 'high'
        bp = ('最佳实践', '最佳方案', 'best practice', 'best practices',
              '实践', 'practice')
        if any(_kw_hit(low, kw) for kw in bp):
            return 'best_practice', 'high'
        # 中文名词性结尾“...研究”（如“大语言模型微调技术研究”）；不匹配“研究下/研究得出”
        if re.search(r'[\u4e00-\u9fff]', low) and \
                re.search(r'(?:研究|技术研究)\s*[。.!！?？]*$', low):
            return 'academic', 'high'
        if _kw_hit(low, 'research'):
            co = ('methodology', 'experiment', 'experimental', 'dataset',
                  'benchmark', 'evaluation metrics', 'empirical', 'scientific method')
            if any(_kw_hit(low, kw) for kw in co):
                return 'academic', 'high'
        if any(_kw_hit(low, kw) for kw in ('选型', '技术选型', '框架选型', '方案选型',
                                           '怎么选', '如何选择', '选哪个', '选哪',
                                           '哪个更好', '工具推荐', '方案推荐',
                                           '最佳工具', '最佳框架')):
            return 'tech_select', 'high'
        if lang == 'en' and re.search(
                r'\bbest\b[^.!?\n]{0,40}\b(?:tool|software|library|framework|platform|app|product|package|option)s?\b',
                low):
            return 'tech_select', 'high'
        return '', 'low'

    def clarify_topic(self, topic: str) -> Dict[str, Any]:
        """
        分析主题，判断是否需要澄清

        Returns:
            {
                'needs_clarification': bool,
                'detected_dimension': str,  # 检测到的维度模板
                'suggested_dimensions': List[str],
                'suggested_depth': str,
                'ambiguity_points': List[str],  # 模糊点
                # v6.159.0：
                'language': 'zh' | 'en',
                'detected_entities': List[str],
                'template_confidence': 'high' | 'low',
                'needs_dimensions': bool,   # True=未识别意图，要求 Lead 补 --dimensions
            }
        """
        topic_text = str(topic or '')
        topic_lower = topic_text.lower()
        lang = detect_language(topic_text)
        entities = extract_entities(topic_text, lang)
        templates = (self.DIMENSION_TEMPLATES_EN if lang == 'en'
                     else self.DIMENSION_TEMPLATES)

        # v6.150.0：政策与市场两类必须**排在技术类之前**判。理由是同一条问句里
        # "标准""认定""奖励"这些词出现得更频繁，而技术类关键词（对比/趋势/选型）
        # 在政策问句里通常不出现；顺序只在两者同时命中时才起作用，这时政策语境
        # 更具体（"补贴标准对比"仍是政策问题，不是技术选型）。
        # v6.159.0：主题按语言选模板（英文题用英文维度），低置信不装懂。
        detected_dimension, confidence = self._detect_intent(topic_lower, lang)
        suggested_dimensions = list(templates.get(detected_dimension, []))
        needs_dimensions = not detected_dimension

        # 判断是否需要澄清
        # 短主题、无明确方向 → 需要澄清
        ambiguity_points = []
        if len(topic_text) < 10:
            ambiguity_points.append('主题过短，建议明确具体方向')
        if not detected_dimension:
            ambiguity_points.append(
                '未识别调研类型（低置信）：请由 Lead 显式传 --dimensions（英文逗号分隔）'
                '指定维度；当前计划只使用通用兜底骨架')
        if not any(kw in topic_lower for kw in ['2024', '2025', '2026', '2027',
                                                '最新', 'recent', 'latest']):
            ambiguity_points.append('未指定时间范围')

        needs_clarification = len(ambiguity_points) > 0 or not detected_dimension

        # 建议深度
        if detected_dimension == 'academic':
            suggested_depth = 'deep'
        elif detected_dimension in ['comparison', 'trend', 'policy', 'market',
                                    'company', 'legal', 'investment',
                                    'tech_compare']:
            suggested_depth = 'standard'
        else:
            suggested_depth = 'standard'

        return {
            'needs_clarification': needs_clarification,
            'detected_dimension': detected_dimension,
            'suggested_dimensions': suggested_dimensions,
            'suggested_depth': suggested_depth,
            'ambiguity_points': ambiguity_points,
            'language': lang,
            'detected_entities': entities,
            'template_confidence': confidence,
            'needs_dimensions': needs_dimensions,
        }

    def match_data_sources(self, question: str, keywords: Optional[List[str]] = None) -> List[str]:
        """为子问题匹配数据源"""
        sources = DataSourceMatcher.match(question, keywords)
        if not sources:
            sources = DataSourceMatcher.get_default_sources()
        return sources

    def generate_plan(
        self,
        topic: str,
        goal: str = '',
        depth: str = 'standard',
        dimensions: Optional[List[str]] = None,
        effort: Optional[str] = None,
        time_range: str = '',
        language: str = 'auto',
        region: str = '',
        issue_tree_data: Optional[List[Dict]] = None,
        perspectives: Optional[List[str]] = None,
    ) -> ResearchPlan:
        """
        生成调研计划

        注意：MECE 问题树的实际拆解由 Claude LLM 完成。
        本方法接收 Claude 拆解后的结构化数据，组装为 ResearchPlan。

        Args:
            topic: 调研主题
            goal: 调研目标
            depth: 调研深度（quick/standard/deep）
            dimensions: 调研维度
            time_range: 时间范围
            language: 语言（auto/zh/en）
            region: 区域
            issue_tree_data: Claude 拆解后的问题树数据
                [{
                    "question": "...",
                    "hypothesis": "...",
                    "keywords": ["..."],
                    "children": [...]
                }]

        Returns:
            ResearchPlan 对象
        """
        # v6.6：effort 与 depth 归一后再取预设。此前两条调用路径只传 depth，
        # --effort deep 被忽略、8 个维度静默截为 5。
        preset_key = resolve_preset_key(effort, depth)
        preset = self.DEPTH_PRESETS[preset_key]

        # v6.0: 多视角注入（深度调研专家团）。None=默认 3 视角；[]=关闭
        if perspectives is None:
            perspectives = DEFAULT_PERSPECTIVES

        # v6.159.0：无论是否显式给维度，都做一次意图/语言/实体识别：
        # 语言决定维度语言与查询口吻；实体决定查询主题锚。
        clarification = self.clarify_topic(topic)
        detected_lang = clarification['language']
        eff_lang = (detected_lang if str(language or 'auto') in ('', 'auto')
                    else str(language))

        # 如果未提供维度：按意图模板选；低置信时记 needs_lead_dimensions（不装懂），
        # 兜底骨架跟随语言（中文 GENERIC_DIMENSIONS / 英文 GENERIC_DIMENSIONS_EN）。
        if not dimensions:
            dimensions = list(clarification['suggested_dimensions'])
            if dimensions:
                dimension_source = 'template'
            else:
                dimension_source = 'fallback_generic'
                dimensions = list(self.GENERIC_DIMENSIONS if eff_lang == 'zh'
                                  else self.GENERIC_DIMENSIONS_EN)
        else:
            dimensions = list(dimensions)
            dimension_source = 'user'

        # 按档位上限截取维度数量（保持 dimensions 与 issue_tree 数量一致）
        max_questions = preset['max_sub_questions']
        dropped_dimensions = dimensions[max_questions:]
        dimensions = dimensions[:max_questions]
        if dropped_dimensions:
            print(f"[WARN] 档位 {preset_key} 上限 {max_questions} 个子问题，"
                  f"已丢弃 {len(dropped_dimensions)} 个维度：{'、'.join(dropped_dimensions)}"
                  f"（提高 --effort/--depth 或减少 --dimensions）", file=sys.stderr)

        # 构建问题树
        issue_tree = []
        if issue_tree_data:
            for q_data in issue_tree_data:
                q = self._build_sub_question(q_data, depth=0)
                # 自动匹配数据源
                if not q.data_sources:
                    q.data_sources = self.match_data_sources(q.question, q.keywords)
                issue_tree.append(q)
        else:
            # 如果未提供问题树数据，根据维度生成骨架
            # v6.159.0：主题锚改用 _topic_anchor（短中文题保持旧行为，长题/英文题用实体）
            topic_anchor = _topic_anchor(str(topic or ''), eff_lang)
            for dim in dimensions:
                if eff_lang == 'en':
                    hyp = f"Hypothesis: there are findings worth checking under '{dim}'"
                else:
                    hyp = f"假设：{dim} 维度存在值得关注的发现"
                q = SubQuestion(
                    id=IssueTree._gen_id(),
                    question=f"{topic} — {dim}",
                    hypothesis=hyp,
                    data_sources=self.match_data_sources(dim),
                    depth=0,
                    # v6.153.0：结构标签 + 检索措辞都要进锚词。检索已经换成人话，
                    # 若锚词还只有标签，结果正文里根本不会出现标签整串，归属全掉。
                    keywords=[dim.lower()] + search_phrases(dim),
                    # v6.119（X-D18）：按信息需求类型扇出 3~5 条分类型查询
                    # v6.129（R5 基准缺陷修复）：查询词必须带主题锚——此前只传 dim
                    # （纯维度名），检索词丢主题词全跑题（"现状与主要玩家 原理"搜出
                    # 游戏 ELO/生态环境）；--export-commands 照抄执行即失焦。
                    # v6.154.0：把主题段与维度段分开传，才能在超长时按优先级裁。
                    # v6.159.0：主题段用 topic_anchor（英文题不再被裁成 "Which X"）。
                    query_facets=generate_query_facets(f'{topic} {dim}', preset_key,
                                                       topic_part=topic_anchor,
                                                       phrase_part=dim),
                )
                issue_tree.append(q)

        # 估算数据源数
        leaf_count = sum(1 for q in issue_tree for _ in [q])  # 简化估算
        estimated_sources = leaf_count * preset['sources_per_question']

        # v6.0: 递归为全部子问题注入多视角
        for q in issue_tree:
            self._inject_perspectives(q, perspectives)

        needs_lead_dimensions = bool(
            clarification.get('needs_dimensions') and dimension_source != 'user')
        planning_meta = {
            'language': eff_lang,
            'detected_template': clarification.get('detected_dimension', ''),
            'template_confidence': clarification.get('template_confidence', 'low'),
            'detected_entities': clarification.get('detected_entities', []),
            'dimension_source': dimension_source,
            'needs_lead_dimensions': needs_lead_dimensions,
        }
        plan = ResearchPlan(
            topic=topic,
            goal=goal,
            depth=preset_key,
            dimensions=dimensions,
            dropped_dimensions=dropped_dimensions,
            time_range=time_range,
            language=eff_lang,
            region=region,
            issue_tree=issue_tree,
            estimated_duration=preset['estimated_duration'],
            estimated_sources=estimated_sources,
            planning_meta=planning_meta,
        )
        # 初始待确认清单 = 全部叶子子问题（计划确认门输入）
        plan.unanswered_questions = [q.question for q in plan.get_leaf_questions()]
        return plan

    @staticmethod
    def _inject_perspectives(q: SubQuestion, perspectives: List[str]) -> None:
        """递归为子问题节点注入多视角（已注入的跳过）。"""
        if not q.perspectives and perspectives:
            q.perspectives = list(perspectives)
        for child in q.children:
            PlanGenerator._inject_perspectives(child, perspectives)

    def _build_sub_question(self, data: Dict, depth: int = 0,
                            parent_id: Optional[str] = None) -> SubQuestion:
        """递归构建子问题"""
        q = SubQuestion(
            id=data.get('id', IssueTree._gen_id()),
            question=data.get('question', ''),
            hypothesis=data.get('hypothesis', ''),
            data_sources=data.get('data_sources', []),
            depth=depth,
            parent_id=parent_id,
            keywords=data.get('keywords', []),
        )
        for child_data in data.get('children', []):
            child = self._build_sub_question(child_data, depth + 1, q.id)
            q.children.append(child)
        return q


# ============================================================
# CLI 入口
# ============================================================

def prune_unconfigured_sources(plan: 'ResearchPlan',
                               configured: Set[str]) -> Tuple[List[str], List[str]]:
    """把子问题数据源里"配置没就绪"的引擎摘掉，返回 (摘掉的引擎名, 被打空的子问题 id)。

    为什么要有这一刀：`--plan-only` 的数据源是 DataSourceMatcher 按查询类型给的推荐链，
    它不看本机有没有配 key。实测一轮里同会话 `--probe` 已判 tavily 缺 TAVILY_API_KEY，
    计划仍有 6/8 个子问题的数据源写着 tavily——Lead 照计划派子 Agent，子 Agent 撞上去
    就回 0 条，看起来搜过了，实际一条请求都没打出去。

    被打空的子问题必须点名：留一行空数据源，Lead 会当成"这一路已经排好了"。
    """
    dropped: List[str] = []
    emptied: List[str] = []

    def walk(q: 'SubQuestion') -> None:
        kept = []
        for name in q.data_sources:
            if name in configured:
                kept.append(name)
            elif name not in dropped:
                dropped.append(name)
        if q.data_sources and not kept:
            emptied.append(q.id)
        q.data_sources = kept
        for child in q.children:
            walk(child)

    for root in plan.issue_tree:
        walk(root)
    return sorted(dropped), emptied


def _main():
    """命令行入口：python plan.py <topic> [--depth standard]"""
    import argparse
    parser = argparse.ArgumentParser(description='生成 MECE 调研计划')
    parser.add_argument('topic', help='调研主题')
    parser.add_argument('--depth', default='standard', choices=['quick', 'standard', 'deep'])
    parser.add_argument('--goal', default='')
    parser.add_argument('--time-range', default='')
    parser.add_argument('--output', default='research_plan.json')
    # v6.0: 多视角注入（--perspectives 0 关闭；--perspectives skeptic,practitioner 自定义）
    parser.add_argument('--perspectives', default='',
                        help='多视角角色，逗号分隔；"0" 关闭（默认: domain_expert,skeptic,practitioner）')
    args = parser.parse_args()

    generator = PlanGenerator()
    clarification = generator.clarify_topic(args.topic)
    print("主题分析：")
    print(json.dumps(clarification, indent=2, ensure_ascii=False))

    perspectives = None
    if args.perspectives == '0':
        perspectives = []
    elif args.perspectives:
        perspectives = [p.strip() for p in args.perspectives.split(',')]

    plan = generator.generate_plan(
        topic=args.topic,
        goal=args.goal,
        depth=args.depth,
        dimensions=clarification['suggested_dimensions'],
        time_range=args.time_range,
        perspectives=perspectives,
    )
    plan.save(args.output)
    print(f"\n调研计划已保存到 {args.output}")
    print(f"主题: {plan.topic}")
    print(f"深度: {plan.depth}")
    print(f"子问题数: {len(plan.issue_tree)}")
    print(f"预估时长: {plan.estimated_duration}")


if __name__ == "__main__":
    _main()
