#!/usr/bin/env python3
"""
Deep Research Ultra v4.0 — CRAAP 质量评分系统

实现 CRAAP 五维评估标准（信息可信度评估）：
- C (Currency): 时效性 — 信息是否近期？是否有过时内容？
- R (Relevance): 相关性 — 是否回答了研究问题？受众是否合适？
- A (Authority): 权威性 — 作者是否 qualified？出版方是否可信？
- A (Accuracy): 准确性 — 是否可验证？是否有引用？是否经过同行评审？
- P (Purpose): 目的性 — 写作意图是什么？是否有偏见/商业目的？

同时支持：
- LLM 语义评分（可选，--llm-score 启用）
  解决纯关键词匹配的局限：识别"标题党"、低质量内容、AI 生成内容
- 综合可信度等级：high / medium / low

修复 v3.2.0 的问题：
- v3 评分维度过于简单（标题40+内容30+权威20+时效10）
  → v4 采用 CRAAP 五维标准
- v3 中文查询通常无空格，query_lower.split() 直接失效
  → v4 使用 jieba/字符级匹配 + LLM 语义评分
- v3 没有 LLM 语义评分
  → v4 新增 LLM 语义评分（可选）

输出：每条结果带 craap_score 字段
    {
        'currency': float,    # 0-100
        'relevance': float,   # 0-100
        'authority': float,   # 0-100
        'accuracy': float,    # 0-100
        'purpose': float,     # 0-100
        'total': float,       # 加权总分
        'grade': str,         # high/medium/low
        'llm_evaluated': bool # 是否经过 LLM 评分
    }
"""

import re
import time
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Any
from dataclasses import dataclass, field

# 延迟导入以避免循环依赖
try:
    from .engines.base import SearchResult
except ImportError:
    # 直接运行时的 fallback
    pass


# ============================================================
# 权威域名清单
# ============================================================

AUTHORITATIVE_DOMAINS = {
    # 学术
    'arxiv.org': 95, 'pubmed.ncbi.nlm.nih.gov': 95, 'scholar.google.com': 95,
    'semanticscholar.org': 90, 'openalex.org': 90, 'crossref.org': 90,
    'biorxiv.org': 85, 'medrxiv.org': 85, 'doi.org': 85,
    'nature.com': 95, 'science.org': 95, 'ieee.org': 90,
    'acm.org': 90, 'springer.com': 85, 'wiley.com': 80,
    # 官方文档
    'docs.python.org': 95, 'developer.mozilla.org': 90,
    'learn.microsoft.com': 90, 'developers.google.com': 90,
    'react.dev': 85, 'vuejs.org': 85, 'angular.io': 85,
    'nodejs.org': 85, 'go.dev': 85, 'rust-lang.org': 85,
    'typescriptlang.org': 85, 'java.com': 80,
    # 技术社区
    'github.com': 80, 'stackoverflow.com': 75, 'stackexchange.com': 75,
    'dev.to': 65, 'medium.com': 60, 'hashnode.dev': 60,
    # 中文技术
    'zhihu.com': 60, 'csdn.net': 50, 'juejin.cn': 55,
    'segmentfault.com': 55, 'infoq.cn': 65, 'cnblogs.com': 55,
    'ruanyifeng.com': 70, 'wiki.jikexueyuan.com': 50,
    # 百科
    'wikipedia.org': 70, 'baike.baidu.com': 55,
    # 标准/规范
    'w3.org': 95, 'ietf.org': 95, 'iso.org': 95,
    # 新闻/媒体
    'techcrunch.com': 60, 'ars technica.com': 65,
    'theverge.com': 55, 'wired.com': 55,
}

# 商业/低可信度域名
LOW_CREDIBILITY_DOMAINS = {
    'content farms': 30,
    'csdn.net': 50,  # 内容质量参差不齐
    'jianshu.com': 45,
    'baijiahao.baidu.com': 35,  # 自媒体平台
    'toutiao.com': 40,
    'sohu.com': 40,
    '360doc.com': 30,
}


# ============================================================
# 评分器
# ============================================================

# v6.0：来源 Tier 分级（可选依赖 tier.py，缺失时降级为无 Tier 逻辑）
try:
    from tier import domain_tier, tier_label, tier_penalty
except ImportError:
    domain_tier = None  # type: ignore
    tier_label = lambda t: ''  # type: ignore
    tier_penalty = lambda t: 0.0  # type: ignore


# ===========================================================================
# v6.147：查询 → 词项（唯一入口）
# ===========================================================================
# 事故实证（2026-12-15，冻结夹具见 benchmarks/incidents/2026-12-15-policy-subsidy/）：
# 旧实现 `re.findall(r'[\u4e00-\u9fff]', query)` **先把全部汉字抽走再相邻拼 2-gram**，
# 空格、标点、数字、英文这些用户亲手打的边界全被抹掉，于是查询
#   「技术转移 政策 中试平台 补贴」
# 产出 11 个词项，其中 3 个是跨词边界拼出来的：移政 / 策中 / 台补。
# 它们是**人造词项**，不是用户表达的信息需求；在中文政策正文里几乎不出现，
# 于是覆盖率分母凭空多出 3 个恒不中的项 —— 标题覆盖率被系统性压低约 27%。
#
# 冻结夹具上的 2×2 双因素实测（n=7 条政策原文，配对样本）：
#   E00 摘要×旧切分 36.49 ｜ E01 摘要×新切分 42.69   → 切分主效应 +6.20
#   E10 正文×旧切分 45.45                           → 正文主效应 +8.96
#   E11 正文×新切分 54.44                           → 交互 +2.79
#   过「50 分」的条数：0 → 2 → 3 → 5（旧 → 只修切分 → 只抓正文 → 两项都修）
#
# 只修「词项怎么来」，**不动权重、不动阈值**：50/30/20 与 50 分线仍缺校准依据，
# 该不该拆是另一件事（见 docs/dev/2026-12-15-外部专家咨询-第三轮 回执 Q3）。
_CHINESE_RUN = re.compile(r'[\u4e00-\u9fff]+')
_LATIN_WORD = re.compile(r'[a-zA-Z]+')


def chinese_bigrams(text: str) -> List[str]:
    """连续汉字段内的 2-gram，不跨空格/标点/数字/英文边界。

    长度 1 的独立汉字段（前后都不是汉字）保留该单字，否则会被整段吞掉。
    """
    terms: List[str] = []
    for run in _CHINESE_RUN.findall(text or ''):
        if len(run) == 1:
            terms.append(run)
        else:
            terms.extend(run[i:i + 2] for i in range(len(run) - 1))
    return terms


def query_terms(query: str) -> List[str]:
    """查询 → 词项：中文按连续段取 2-gram，英文按词，保序去重。

    去重是刻意的：同一关键词重复输入不该无条件抬高覆盖率，
    否则「政策 政策 补贴」会比「政策 补贴」更容易过线。
    """
    cn = chinese_bigrams(query)
    en = _LATIN_WORD.findall((query or '').lower())
    return list(dict.fromkeys(cn + en))


class CraapScorer:
    """
    CRAAP 五维评分器

    使用方式：
        scorer = CraapScorer()
        score = scorer.score(result, query="搜索关键词")
        # score = {'currency': 85, 'relevance': 90, ..., 'total': 87, 'grade': 'high'}
    """

    # 权重配置（总和=1.0）
    DEFAULT_WEIGHTS = {
        'currency': 0.15,   # 时效性
        'relevance': 0.35,  # 相关性（最重要）
        'authority': 0.20,  # 权威性
        'accuracy': 0.20,   # 准确性
        'purpose': 0.10,    # 目的性
    }

    # v6.62：相关性不可判定时的总分天花板。低于 medium 的 50，
    # 使 authority=95 这类高分域也托不上去——它回答的是"来源可不可信"，
    # 替代不了"这条讲的是不是这件事"。
    UNRATED_TOTAL_CAP = 45.0
    # 中文查询里 2-gram 切出的词几乎全是汉字，匹配英文语料必然零命中。
    # 覆盖率低于此值即视为"判定器没产生信号"。
    RELEVANCE_COVERAGE_FLOOR = 0.15

    # ----------------------------------------------------------------
    # v6.83：主题锚词（generic anchor）
    #
    # ## 为什么有这个东西
    #
    # 实测发现：`benchmark` / `dataset` / `evaluation` / `reliability` /
    # `production` 这类**泛词会把任何领域的 benchmark 论文捞进来**。
    # 2026-10-12 那一轮实跑，「开源 RAG 评测框架选型」的证据集里出现了
    # `L-FAME: Longitudinal Focused Attention Meditation EEG Dataset`（EEG 冥想数据集）
    # 与 `Bitstream-Corrupted Video Recovery`（视频恢复）——两条的相关性
    # 分别排第 4/29 与第 10/29，**高于真正切题的 MultiHop-RAG（第 5）**。
    # 不是阈值问题，是排序本身错了。
    #
    # ## 为什么不是"改权重"
    #
    # 建了 211 条带人工标注的样本（`tests/fixtures/relevance_samples.json`，
    # 五类查询跨学术/工程/中文）后实测：按分项算区分度（AUC），
    # `标题领域词命中数` 0.931，远高于 `relevance` 0.872、`total` 0.765，
    # 而 `authority` 0.42 / `accuracy` 0.43 **比抛硬币还差**——
    # 它们在当前语料上根本不携带切题信息。所以调权重是往没信号的分项上加权。
    #
    # ## 实测收益（211 条标注样本）
    #
    # | 规则 | precision | recall |
    # |---|---|---|
    # | 现状（relevance >= 50） | 78.8% | 92.0% |
    # | relevance >= 65（只调阈值） | 98.8% | 62.4% |
    # | relevance >= 50 + 锚词命中标题 | **95.3%** | **91.0%** |
    #
    # 调阈值能把 precision 顶上去，但**recall 崩一半**（92%→62%）——
    # 它杀掉的正是那些标题不含泛词的好论文。只加锚词这一道：
    # precision +16.5，recall 只掉 1.0。滤掉的 20 条里 17 条是真噪声，误杀 1 条。
    #
    # ## 它的天花板要说清
    #
    # 锚词是**字面命中**，所以有上限，且上限是实测出来的：
    # `Review of: "GeAR: Generation Augmented Retrieval"`（书评、无实质内容）
    # 标题含 retrieval/augmented/generation，三个锚词全中，仍是噪声。
    # 反过来 `alibaba/zvec`（真·向量数据库）标题里没有 "vector"，会被误杀。
    # 所以它是**提示不是门**——见 `topic_anchor_hits` 的用法：
    # 默认只报数不改行为，`--strict-anchor` 才升级为过滤。
    #
    # 只放**单词**，不放带空格/连字符的短语。
    #
    # 第一版放了 `'retrieval-augmented'` / `'retrieval augmented'` / `'vector database'`，
    # 实测两条失效：英文标题分词后短语就散了（`GeAR: Generation Augmented Retrieval`
    # 分词是 [..., 'augmented', 'retrieval]，不带空格的短语匹配不上），
    # 而带空格的又要求原样连续出现，绝大多数标题不满足。等于白写。
    ANCHOR_HINTS = (
        # 学术/检索 —— 长词优先，短词靠词边界兜住（见 topic_anchor_hits）
        #
        # [WARN] **`benchmark` / `dataset` / `evaluation` 刻意不在这里。**
        # 它们就是"泛词把跨领域结果捞进来"这个问题本身：把 `benchmark` 当锚词，
        # 等于给 `L-FAME: …EEG Meditation Dataset and Benchmark`、
        # `Bitstream-Corrupted Video Recovery: A Novel Benchmark Dataset`、
        # `CoralVOS: Dataset and Benchmark…` 这些条目**开绿灯**——实测它们全部
        # 标为噪声，而带 `benchmark` 的锚词表 precision 只有 89.6%（vs 去掉后更高）。
        # 锚词要是"区分领域的词"，不是"领域共有的词"。
        'retrieval', 'augmented', 'generation', 'rag', 'llm', 'grounding',
        'faithful', 'faithfulness', 'hallucination',
        'embedding', 'reranking', 'fine-tuning',
        # 中文词（中文不分词，直接子串即可）
        '检索增强', '大模型', '幻觉',
        # 工程/运维
        'kubernetes', 'k8s', 'cluster', 'operator', 'observability', 'sre',
        'prometheus', 'grafana', 'argocd', 'gitops', 'container', 'kubelet',
        'helm', 'istio', 'cilium',
        # 数据/存储
        'vector', 'milvus', 'qdrant', 'weaviate', 'pinecone', 'chroma',
        'chromadb', 'faiss', 'pgvector', 'vectordb', 'embedding',
    )

    # 这些词太短，裸子串匹配会让一堆无关标题命中，必须按**词边界**判。
    # 实测：`'rag' in 'Data Storage Engine'` 是 True（sto-RAG-e），
    # 同理 fragment / paragraph / gradient / average 全中。
    _SHORT_ANCHORS = frozenset(('rag', 'llm', 'k8s', 'sre', 'ann'))

    @classmethod
    def topic_anchor_hits(cls, title: str) -> List[str]:
        """标题里命中的主题锚词（v6.83）。

        只查标题是**实测选的**：标题+摘要一起查会让 precision 从 95.3% 掉到 90.4%
        （摘要里出现的锚词常常只是顺带一提）。只查标题的代价是漏掉那些主题在标题里
        体现不出来的条目——所以它只当辅助信号，不当门（默认 `--strict-anchor` 关闭）。

        短锚词（rag/llm/k8s/sre/ann）走词边界匹配，否则 `'rag' in 'Data Storage
        Engine'` 恒真，一半无关标题都会被算成命中。
        """
        t = (title or '').lower()
        if not t:
            return []
        hits = []
        for a in cls.ANCHOR_HINTS:
            if a in cls._SHORT_ANCHORS:
                if re.search(rf'\b{re.escape(a)}\b', t):
                    hits.append(a)
            elif a in t:
                hits.append(a)
        return sorted(set(hits))

    def __init__(self, weights: Optional[Dict[str, float]] = None):
        self.weights = weights or self.DEFAULT_WEIGHTS

    # ------------------------------------------------------------
    # 主评分入口
    # ------------------------------------------------------------

    def score(self, result: Any, query: str = '',
              enable_llm: bool = False) -> Dict[str, Any]:
        """
        对单条搜索结果进行 CRAAP 评分

        Args:
            result: SearchResult 对象或字典
            query: 原始搜索关键词（用于相关性评分）
            enable_llm: 是否启用 LLM 语义评分

        Returns:
            CRAAP 评分字典
        """
        # 提取字段
        if hasattr(result, 'title'):
            title = result.title
            url = result.url
            content = result.content
            published_date = getattr(result, 'published_date', '')
            author = getattr(result, 'author', '')
            source = getattr(result, 'source', '')
            relevance_text = getattr(result, 'body_text', '') or content
        else:
            title = result.get('title', '')
            url = result.get('url', '')
            content = result.get('content', '')
            published_date = result.get('published_date', '')
            author = result.get('author', '')
            source = result.get('source', '')
            relevance_text = result.get('body_text') or content

        # 五维评分
        # v6.148：**只有相关性**吃正文（`body_text`），其余四维仍吃摘要。
        # 理由：事故实测同一批候选换成正文后 relevance 平均抬 8.96 分，
        # 但那是「文本变长、命中概率变高」，不是"这条更权威/更新鲜"。
        # 让正文同时去抬时效/准确性，等于把一次抓取偷偷记成了四个维度的功劳。
        currency_score = self._score_currency(published_date, content)
        relevance_score = self._score_relevance(query, title, relevance_text)
        authority_score = self._score_authority(url, author, source)
        accuracy_score = self._score_accuracy(content, url)
        purpose_score = self._score_purpose(url, content)
        result_title_lower = (title or '').lower()
        result_content_lower = (relevance_text or '').lower()

        # LLM 语义评分（可选）
        llm_evaluated = False
        if enable_llm:
            llm_adjustment = self._llm_evaluate(query, title, content, url)
            if llm_adjustment:
                relevance_score = (relevance_score + llm_adjustment['relevance']) / 2
                accuracy_score = (accuracy_score + llm_adjustment['accuracy']) / 2
                purpose_score = (purpose_score + llm_adjustment['purpose']) / 2
                llm_evaluated = True

        # v6.62：相关性判定可信度体检。
        # 实测（体检报告 §P1-5 更正）：查「RAG 评测基准与检索质量度量」，
        # _score_relevance 对"切题"给 27.3、"跑题（法律 RAG）"给 21.3、
        # "完全无关（医学胰腺炎）"给 20.0——三者几乎不区分。根因是它拿中文
        # 2-gram 去匹配英文标题：中文查询「评测基准与检索质量度量」切出的
        # 评测/验基/基准/索质/量度… 在英文语料里恒为零命中，只有 RAG 这种
        # 拉丁词能碰上。判定器在这种情况下根本没有判别力，却照样吐一个数字。
        #
        # 假精确比不精确更坏：arxiv.org 的 authority=95 会把总分托到 61 medium，
        # 于是"完全无关的论文"和"切题的论文"在报告里长得一样。
        # 所以判定不出差异时，标出来、封顶，而不是给一个假装有意义的分数。
        relevance_reliable = self._relevance_is_reliable(
            query, title_lower=result_title_lower, content_lower=result_content_lower)
        if not relevance_reliable:
            relevance_score = 0.0

        # 加权总分
        total = (
            currency_score * self.weights['currency'] +
            relevance_score * self.weights['relevance'] +
            authority_score * self.weights['authority'] +
            accuracy_score * self.weights['accuracy'] +
            purpose_score * self.weights['purpose']
        )

        # v6.0：来源 Tier 分级与加权（Tier 1 +0.1 / Tier 4 -0.15，阈值内钳制）
        tier = domain_tier(url) if domain_tier and url else None
        adj = tier_penalty(tier) if tier is not None else 0.0
        total = max(0.0, min(100.0, total + adj * 100)) if adj else total

        # v6.62：相关性不可判定 → 总分封顶并降级为"线索"，不给 high/medium。
        # 必须放在 Tier 加权**之后**：先封顶再加权的话，Tier 1 域（arxiv.org 等）
        # 会把封顶值又抬上去——实测封顶 45 被抬到 54，封顶等于没做。
        # authority/accuracy 再高也不能替代"这条讲的是不是这件事"。
        relevance_capped = False
        if not relevance_reliable:
            total = min(total, self.UNRATED_TOTAL_CAP)
            relevance_capped = True

        return {
            'currency': round(currency_score, 1),
            'relevance': round(relevance_score, 1),
            'relevance_reliable': relevance_reliable,
            'relevance_capped': relevance_capped,
            'authority': round(authority_score, 1),
            'accuracy': round(accuracy_score, 1),
            'purpose': round(purpose_score, 1),
            'total': round(total, 1),
            'grade': 'unrated' if relevance_capped else self._get_grade(total),
            'llm_evaluated': llm_evaluated,
            # v6.0 新增
            'tier': tier,
            'tier_label': tier_label(tier) if tier is not None else '',
        }

    def score_batch(self, results: List[Any], query: str = '',
                    enable_llm: bool = False) -> List[Any]:
        """
        批量评分

        在原结果对象上填充 craap_score 字段，并按总分降序排列。
        """
        for result in results:
            score = self.score(result, query, enable_llm)
            if hasattr(result, 'craap_score'):
                result.craap_score = score
            else:
                result['craap_score'] = score
        # 按总分降序
        def _get_total(r):
            if hasattr(r, 'craap_score'):
                return r.craap_score['total']
            return r.get('craap_score', {}).get('total', 0)
        results.sort(key=_get_total, reverse=True)
        return results

    # ------------------------------------------------------------
    # 五维评分实现
    # ------------------------------------------------------------

    def _score_currency(self, published_date: str, content: str) -> float:
        """
        时效性评分（0-100）

        - 有明确日期且近期 → 高分
        - 有日期但较旧 → 中分
        - 无日期 → 低分
        """
        if not published_date:
            # 尝试从内容提取日期
            date_match = re.search(r'(\d{4})[-/年](\d{1,2})[-/月]?(\d{1,2})?', content)
            if date_match:
                published_date = date_match.group(0)
            else:
                return 40.0  # 无日期信息

        # 解析年份
        year_match = re.search(r'(20\d{2})', str(published_date))
        if not year_match:
            return 40.0

        try:
            year = int(year_match.group(1))
            current_year = datetime.now().year
            years_ago = current_year - year

            if years_ago <= 0:
                return 100.0  # 当年
            elif years_ago == 1:
                return 90.0
            elif years_ago == 2:
                return 75.0
            elif years_ago == 3:
                return 60.0
            elif years_ago <= 5:
                return 45.0
            else:
                return 25.0
        except (ValueError, IndexError):
            return 40.0

    # v6.62：这次相关性判定有没有真的产生信号？
    @staticmethod
    def _relevance_is_reliable(query: str, title_lower: str = '',
                               content_lower: str = '') -> bool:
        """判定「相关性分数」这次是否值得信。

        现有实现把查询切成词（英文按空格、中文按 2-gram），再算它们在标题/正文里的
        覆盖度。当查询是中文而语料是英文（或反之）时，覆盖度会趋近 0——但那是**判定器
        没听懂**，不是**它判定为不相关**。这两种 0 长得一样，含义差着一整个量级。

        判据：查询含中文，且标题/正文中该查询的词覆盖率低于地板值 → 不可信。
        纯英文查询不在本判据范围内（词法匹配在同语种下是有效的）。
        """
        if not query:
            return True                      # 没有查询就没有相关性可言，不算失效
        if not re.search(r'[\u4e00-\u9fff]', query):
            return True                      # 同语种：词法匹配有效

        words = query_terms(query)   # v6.147：与 _score_relevance 共用同一词项入口
        if not words:
            return True
        haystack = f'{title_lower} {content_lower}'
        hits = sum(1 for w in words if w in haystack)
        return (hits / len(words)) >= CraapScorer.RELEVANCE_COVERAGE_FLOOR

    def _score_relevance(self, query: str, title: str, content: str) -> float:
        """
        相关性评分（0-100）

        修复 v3 问题：v3 用 query_lower.split() 在中文查询下失效
        v4 改用字符级匹配 + 关键词覆盖度

        评分维度：
        - 查询词在标题中的覆盖度（50%）
        - 查询词在内容中的覆盖度（30%）
        - 标题长度合理性（20%，避免标题党）

        v6.147：词项改由 query_terms() 生成（不再跨空格/标点拼 2-gram），
        权重 50/30/20 与 50 分线**未动**。

        v6.62 注意：本方法在「中文查询 × 英文/其他语料」上没有判别力
        （中文 2-gram 对英文标题恒零命中）。调用方必须配合
        _relevance_is_reliable() 判断这次评分是否有效，别把这里的低分
        当成"系统判定为不相关"——两者含义完全不同。
        """
        if not query:
            return 60.0

        title_lower = title.lower()
        content_lower = content.lower() if content else ''

        # 提取查询词项（v6.147：唯一入口 —— 按连续汉字段切，不跨边界拼接）
        query_words = query_terms(query)

        if not query_words:
            return 50.0

        # 标题覆盖度
        title_matches = sum(1 for w in query_words if w in title_lower)
        title_coverage = title_matches / len(query_words)

        # 内容覆盖度
        content_matches = sum(1 for w in query_words if w in content_lower)
        content_coverage = content_matches / len(query_words)

        # 标题长度合理性（10-80 字符为佳）
        title_len = len(title)
        if 10 <= title_len <= 80:
            length_score = 1.0
        elif title_len < 10:
            length_score = 0.5
        else:
            length_score = 0.7  # 标题过长可能是标题党

        # 综合评分
        score = (
            title_coverage * 50 +
            content_coverage * 30 +
            length_score * 20
        )
        return min(100, score)

    def _score_authority(self, url: str, author: str, source: str) -> float:
        """
        权威性评分（0-100）

        基于域名权威度 + 作者可信度
        """
        url_lower = url.lower() if url else ''

        # 检查权威域名
        authority_score = 50.0  # 默认分
        for domain, score in AUTHORITATIVE_DOMAINS.items():
            if domain in url_lower:
                authority_score = max(authority_score, score)
                break

        # 检查低可信度域名
        for domain, score in LOW_CREDIBILITY_DOMAINS.items():
            if domain in url_lower:
                authority_score = min(authority_score, score)
                break

        # 作者加分
        if author:
            # 知名作者/机构
            if any(kw in author.lower() for kw in ['phd', 'dr', 'professor', '教授', '博士']):
                authority_score = min(100, authority_score + 10)

        # 数据源加分（来自可信 MCP/skill）
        if source in ['arxiv', 'paper-search', 'sciverse', 'tavily']:
            authority_score = min(100, authority_score + 5)
        elif source in ['baidu-html', 'bing-html']:
            authority_score = max(0, authority_score - 5)

        return authority_score

    def _score_accuracy(self, content: str, url: str) -> float:
        """
        准确性评分（0-100）

        启发式评估：
        - 内容长度（有足够细节）
        - 是否包含引用/参考链接
        - 是否包含数据/数字
        - 是否来自可验证来源
        """
        if not content:
            return 30.0

        score = 50.0

        # 内容长度
        content_len = len(content)
        if content_len > 1000:
            score += 20
        elif content_len > 500:
            score += 15
        elif content_len > 200:
            score += 10
        elif content_len > 50:
            score += 5
        else:
            score -= 10

        # 引用/参考
        if re.search(r'(参考文献|references|引用|cited|来源|source|according to)', content, re.IGNORECASE):
            score += 10
        if re.search(r'https?://', content):
            score += 5  # 包含链接

        # 数据/数字
        if re.search(r'\d+(\.\d+)?%', content):
            score += 5  # 包含百分比
        if re.search(r'\d{4}', content):
            score += 5  # 包含年份

        # 同行评审标识
        if re.search(r'(peer.?review|同行评审|arxiv|pubmed|doi)', content, re.IGNORECASE):
            score += 10

        return min(100, max(0, score))

    def _score_purpose(self, url: str, content: str) -> float:
        """
        目的性评分（0-100）

        评估信息的目的：
        - 教育/信息目的 → 高分
        - 商业/推广目的 → 低分
        - 偏见/立场明显 → 中分
        """
        url_lower = url.lower() if url else ''
        content_lower = content.lower() if content else ''
        score = 70.0  # 默认分

        # 商业/推广信号
        commercial_signals = ['buy', 'purchase', 'discount', '优惠', '购买', '立即购买',
                              '广告', 'ad', 'sponsored', '赞助', '推广']
        commercial_count = sum(1 for sig in commercial_signals if sig in content_lower)
        if commercial_count > 0:
            score -= min(30, commercial_count * 10)

        # 商业域名
        if any(d in url_lower for d in ['amazon.', 'taobao.', 'jd.com', 'ebay.']):
            score -= 20

        # 教育/信息信号
        educational_signals = ['tutorial', 'guide', '文档', '教程', '指南',
                               'how to', '如何', '原理', 'principle']
        educational_count = sum(1 for sig in educational_signals if sig in content_lower)
        if educational_count > 0:
            score += min(15, educational_count * 5)

        # 教育/政府域名
        if any(d in url_lower for d in ['.edu', '.gov', '.org']):
            score += 10

        # 偏见信号（过度绝对化表述）
        bias_signals = ['best ever', '绝对', '100%', '保证', 'guarantee', 'miracle']
        bias_count = sum(1 for sig in bias_signals if sig in content_lower)
        if bias_count > 0:
            score -= min(20, bias_count * 10)

        return min(100, max(0, score))

    # ------------------------------------------------------------
    # LLM 语义评分（可选）
    # ------------------------------------------------------------

    def _llm_evaluate(self, query: str, title: str, content: str,
                      url: str) -> Optional[Dict[str, float]]:
        """
        LLM 语义评分

        实际由 Claude 完成，本方法返回 None 表示需要 Claude 介入。
        Claude 读取以下提示后进行评分，并将结果填入 craap_score。

        提示模板（供 Claude 读取）：
        """
        # 本方法不直接调用 LLM，返回 None
        # 实际评分由 Claude 在 Execute 阶段完成
        return None

    @staticmethod
    def get_llm_eval_prompt(query: str, title: str, content: str,
                            url: str) -> str:
        """
        生成 LLM 评估提示词

        Claude 在执行语义评分时使用此提示词。
        """
        return f"""请对以下搜索结果进行 CRAAP 语义评分（0-100 分）：

查询关键词: {query}
标题: {title}
URL: {url}
内容摘要: {content[:500]}...

请评估以下三个维度（每项 0-100 分）：

1. **Relevance（相关性）**: 内容是否真正回答了查询？
   - 100: 完全相关，直接回答查询
   - 50: 部分相关，涉及主题但未深入
   - 0: 不相关或"标题党"

2. **Accuracy（准确性）**: 内容是否准确可信？
   - 100: 有引用、有数据、来自权威源
   - 50: 信息一般，无明显错误但缺乏引用
   - 0: 明显错误、虚假信息、AI 生成低质量内容

3. **Purpose（目的性）**: 信息目的是否客观？
   - 100: 教育性、信息性、客观
   - 50: 有一定商业目的但内容有价值
   - 0: 纯广告、偏见明显、误导性

请以 JSON 格式返回：
{{"relevance": <float>, "accuracy": <float>, "purpose": <float>}}
"""

    # ------------------------------------------------------------
    # 等级转换
    # ------------------------------------------------------------

    @staticmethod
    def _get_grade(total: float) -> str:
        """总分转可信度等级"""
        if total >= 75:
            return 'high'
        elif total >= 50:
            return 'medium'
        else:
            return 'low'

    @staticmethod
    def grade_to_chinese(grade: str) -> str:
        """等级转中文"""
        return {
            'high': '高可信度',
            'medium': '中可信度',
            'low': '低可信度',
            # v6.62：相关性判定失效时不给可信度等级，改说"未判定·仅作线索"
            'unrated': '相关性未判定·仅作线索',
        }.get(grade, '未知')


# ============================================================
# 便捷函数
# ============================================================

def score_result(result: Any, query: str = '', enable_llm: bool = False) -> Dict[str, Any]:
    """对单条结果评分"""
    scorer = CraapScorer()
    return scorer.score(result, query, enable_llm)


def score_results(results: List[Any], query: str = '',
                  enable_llm: bool = False, min_score: float = 0) -> List[Any]:
    """
    批量评分并过滤

    Args:
        results: 搜索结果列表
        query: 搜索关键词
        enable_llm: 是否启用 LLM 评分
        min_score: 最低总分过滤（0=不过滤）

    Returns:
        评分后的结果列表（按总分降序）
    """
    scorer = CraapScorer()
    scorer.score_batch(results, query, enable_llm)
    if min_score > 0:
        results = [r for r in results if (
            r.craap_score['total'] if hasattr(r, 'craap_score')
            else r.get('craap_score', {}).get('total', 0)
        ) >= min_score]
    return results


def get_score_summary(results: List[Any]) -> Dict[str, Any]:
    """获取评分汇总"""
    if not results:
        return {'avg_total': 0, 'grade_distribution': {'high': 0, 'medium': 0, 'low': 0}}

    totals = []
    grades = {'high': 0, 'medium': 0, 'low': 0}
    tier_count = {}  # v6.0
    for r in results:
        score = r.craap_score if hasattr(r, 'craap_score') else r.get('craap_score', {})
        total = score.get('total', 0)
        grade = score.get('grade', 'low')
        tier = score.get('tier')
        totals.append(total)
        grades[grade] = grades.get(grade, 0) + 1
        if tier is not None:
            tier_count[tier] = tier_count.get(tier, 0) + 1

    summary = {
        'avg_total': round(sum(totals) / len(totals), 1),
        'max_total': max(totals),
        'min_total': min(totals),
        'grade_distribution': grades,
        'total_results': len(results),
    }
    if tier_count:
        summary['tier_distribution'] = tier_count
        summary['low_quality_ratio'] = round(
            tier_count.get(4, 0) / len(results), 3)
    return summary


def has_low_quality_ratio(results: List[Any], threshold: float = 0.3) -> bool:
    """
    v6.0：判断结果集中低质源（Tier 4）占比是否 ≥ 阈值。

    被 validate_report / report 复用；结果无 Tier 标注时返回 False（不阻断）。
    """
    if not results:
        return False
    tier4 = 0
    for r in results:
        score = r.craap_score if hasattr(r, 'craap_score') else r.get('craap_score', {})
        if isinstance(score, dict) and score.get('tier') == 4:
            tier4 += 1
    return (tier4 / len(results)) >= threshold


# ============================================================
# CLI 入口
# ============================================================

def _main():
    """命令行入口"""
    import argparse
    parser = argparse.ArgumentParser(description='CRAAP 质量评分')
    parser.add_argument('query', help='搜索关键词')
    parser.add_argument('--title', required=True, help='结果标题')
    parser.add_argument('--url', default='', help='结果 URL')
    parser.add_argument('--content', default='', help='结果内容')
    parser.add_argument('--date', default='', help='发布日期')
    parser.add_argument('--llm', action='store_true', help='启用 LLM 评分')
    args = parser.parse_args()

    result = {
        'title': args.title,
        'url': args.url,
        'content': args.content,
        'published_date': args.date,
    }
    score = score_result(result, args.query, args.llm)
    import json
    print(json.dumps(score, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    _main()
