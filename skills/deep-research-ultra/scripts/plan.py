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
    'pending':       '⏳',  # 灰：待处理
    'searching':     '🔄',  # 蓝：搜索中
    'verified':      '✅',  # 绿：结论明确
    'conflict':      '❌',  # 红：矛盾
    'supplementing': '⚠️',  # 橙：信息待补充
    'completed':     '📦',  # 归档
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


def generate_query_facets(question: str, preset_key: str = 'standard',
                          skip_facets: Optional[set] = None) -> list:
    """为子问题生成 3~5 条分类型查询词（X-D18），primary 类含检索算子（X-D20）。

    返回 [{'facet': 类型名, 'query': 完整查询词, 'cures': 治什么病}, ...]，
    按 QUERY_FACETS 声明顺序截断到档位数——fact 永远在（基础面），
    primary 收尾（算子收窄放最后）。
    v6.123：内置维度关键词裁剪——按 question 内容自动跳过不适用的 facet
    （趋势判断不需要 counter、论文盘点不需要 fresh、落地不需要 evaluation），
    调用方也可通过 skip_facets 显式追加。
    """
    q = _refine_query((question or '').strip())
    count = FACET_COUNT_BY_PRESET.get(preset_key, 4)
    skip = set(skip_facets or set())
    # v6.123 内置裁剪：按 question 内容自动判断不适用的 facet
    _q_lower = q.lower()
    if any(w in _q_lower for w in ('趋势', 'trend', '预测', 'future', '2027', '2028')):
        skip.add('counter')     # 趋势判断不需要反方
    if any(w in _q_lower for w in ('github', '开源', '论文', 'paper', 'benchmark',
                                    '盘点', '前沿', 'frontier')):
        skip.add('fresh')       # 论文/项目盘点不需要时效性
    if any(w in _q_lower for w in ('落地', 'adoption', '成本', 'cost', '中小企业', ' sme',
                                    '部署', 'deployment', '选型')):
        skip.add('evaluation')  # 落地路径不需要评测方法论
    facets = []
    for name, spec in QUERY_FACETS.items():
        if name in skip:
            continue
        if len(facets) >= count:
            break
        facets.append({'facet': name, 'query': f'{q} {spec["suffix"]}'.strip(),
                       'cures': spec['cures']})
    return facets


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
    findings_count: int = 0                    # 已发现证据数
    # v5.1 新增：问题链节点元数据（对齐秘塔 + Kimi）
    evidence: List[Dict] = field(default_factory=list)      # 关键证据 [{statement, source_url, source_domain, craap_grade}]
    confidence: float = 0.0                                  # 置信度 0-1
    search_queries: List[str] = field(default_factory=list)  # 已执行的搜索查询历史
    reflection_notes: List[str] = field(default_factory=list)  # 反思记录
    # v6.0 新增
    perspectives: List[str] = field(default_factory=list)    # 多视角角色（专家团注入）
    evidence_count: int = 0                                  # 独立来源数（证据充分性判据）

    def add_child(self, child: 'SubQuestion') -> None:
        """添加子问题"""
        child.parent_id = self.id
        child.depth = self.depth + 1
        self.children.append(child)

    def is_leaf(self) -> bool:
        """是否为叶子节点"""
        return len(self.children) == 0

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
            'children': [c.to_dict() for c in self.children],
        }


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

    def __post_init__(self):
        if not self.created_at:
            self.created_at = datetime.now().isoformat()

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
                'issues': List[str],       # 发现的问题
                'suggestions': List[str],  # 改进建议
            }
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
        '教程': ['context7', 'tavily', 'defuddle'],
        'tutorial': ['context7', 'tavily', 'defuddle'],
        # 时效性
        '最新': ['last30days', 'tavily'],
        'latest': ['last30days', 'tavily'],
        '最近': ['last30days', 'tavily'],
        'recent': ['last30days', 'tavily'],
        '趋势': ['last30days', 'tavily'],
        'trend': ['last30days', 'tavily'],
        '2025': ['last30days', 'tavily'],
        '2026': ['last30days', 'tavily'],
        # 对比
        '对比': ['tavily', 'firecrawl', 'websearch'],
        'compare': ['tavily', 'firecrawl', 'websearch'],
        'vs': ['tavily', 'firecrawl', 'websearch'],
        # 性能
        '性能': ['tavily', 'websearch', 'oss-finder'],
        'performance': ['tavily', 'websearch', 'oss-finder'],
        '基准': ['tavily', 'websearch'],
        'benchmark': ['tavily', 'websearch'],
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
        """获取默认数据源（综合搜索）"""
        return ['tavily', 'open-websearch', 'websearch']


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
    DIMENSION_TEMPLATES = {
        'tech_select': ['性能', '生态', '学习曲线', '生产案例', '社区活跃度', '文档质量'],
        'comparison': ['特性对比', '性能基准', '适用场景', '生态成熟度', '迁移成本'],
        'trend': ['当前状态', '技术演进', '社区动态', '未来方向', '潜在风险'],
        'best_practice': ['核心原则', '常见模式', '反模式', '工具链', '案例分析'],
        'academic': ['理论基础', '关键论文', '实验方法', '数据集', '评估指标', '开源实现'],
    }

    # 通用 MECE 骨架：主题未命中 DIMENSION_TEMPLATES 时的兜底。
    # 此前兜底是 ['综合']，导致 --effort deep 也只生成 1 个子问题，
    # breadth/并行子 Agent 编排整体落空。
    GENERIC_DIMENSIONS = [
        '现状与主要玩家', '技术路线与实现方式', '生态与成熟度',
        '风险与局限', '落地成本与路径',
    ]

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
            }
        """
        topic_lower = topic.lower()

        # 检测维度模板
        detected_dimension = ''
        if any(kw in topic_lower for kw in ['vs', '对比', 'compare', '比较']):
            detected_dimension = 'comparison'
        elif any(kw in topic_lower for kw in ['趋势', 'trend', '未来', 'future', '演进']):
            detected_dimension = 'trend'
        elif any(kw in topic_lower for kw in ['最佳实践', 'best practice', '实践', 'practice']):
            detected_dimension = 'best_practice'
        elif any(kw in topic_lower for kw in ['论文', 'paper', '学术', 'academic', '研究', 'research']):
            detected_dimension = 'academic'
        elif any(kw in topic_lower for kw in ['选型', '选择', '哪个', 'best', '推荐']):
            detected_dimension = 'tech_select'

        suggested_dimensions = self.DIMENSION_TEMPLATES.get(detected_dimension, [])

        # 判断是否需要澄清
        # 短主题、无明确方向 → 需要澄清
        ambiguity_points = []
        if len(topic) < 10:
            ambiguity_points.append('主题过短，建议明确具体方向')
        if not detected_dimension:
            ambiguity_points.append('未识别调研类型，建议选择维度')
        if not any(kw in topic_lower for kw in ['2024', '2025', '2026', '最新', 'recent']):
            ambiguity_points.append('未指定时间范围')

        needs_clarification = len(ambiguity_points) > 0 or not detected_dimension

        # 建议深度
        if detected_dimension == 'academic':
            suggested_depth = 'deep'
        elif detected_dimension in ['comparison', 'trend']:
            suggested_depth = 'standard'
        else:
            suggested_depth = 'standard'

        return {
            'needs_clarification': needs_clarification,
            'detected_dimension': detected_dimension,
            'suggested_dimensions': suggested_dimensions,
            'suggested_depth': suggested_depth,
            'ambiguity_points': ambiguity_points,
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

        # 如果未提供维度，先按主题类型套模板，再兜底通用 MECE 骨架
        if not dimensions:
            clarification = self.clarify_topic(topic)
            dimensions = (clarification['suggested_dimensions']
                          or self.GENERIC_DIMENSIONS)

        # 按档位上限截取维度数量（保持 dimensions 与 issue_tree 数量一致）
        max_questions = preset['max_sub_questions']
        dropped_dimensions = dimensions[max_questions:]
        dimensions = dimensions[:max_questions]
        if dropped_dimensions:
            print(f"⚠️ 档位 {preset_key} 上限 {max_questions} 个子问题，"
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
            for dim in dimensions:
                q = SubQuestion(
                    id=IssueTree._gen_id(),
                    question=f"{topic} — {dim}",
                    hypothesis=f"假设：{dim} 维度存在值得关注的发现",
                    data_sources=self.match_data_sources(dim),
                    depth=0,
                    keywords=[dim.lower()],
                    # v6.119（X-D18）：按信息需求类型扇出 3~5 条分类型查询
                    # v6.129（R5 基准缺陷修复）：查询词必须带主题锚——此前只传 dim
                    # （纯维度名），检索词丢主题词全跑题（"现状与主要玩家 原理"搜出
                    # 游戏 ELO/生态环境）；--export-commands 照抄执行即失焦。
                    query_facets=generate_query_facets(f'{topic} {dim}', preset_key),
                )
                issue_tree.append(q)

        # 估算数据源数
        leaf_count = sum(1 for q in issue_tree for _ in [q])  # 简化估算
        estimated_sources = leaf_count * preset['sources_per_question']

        # v6.0: 递归为全部子问题注入多视角
        for q in issue_tree:
            self._inject_perspectives(q, perspectives)

        plan = ResearchPlan(
            topic=topic,
            goal=goal,
            depth=preset_key,
            dimensions=dimensions,
            dropped_dimensions=dropped_dimensions,
            time_range=time_range,
            language=language,
            region=region,
            issue_tree=issue_tree,
            estimated_duration=preset['estimated_duration'],
            estimated_sources=estimated_sources,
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
