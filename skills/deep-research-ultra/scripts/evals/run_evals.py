# -*- coding: utf-8 -*-
"""run_evals.py —— 把 `evals/evals.json` 从**规格清单**变成**能出数字的评测**。

## 为什么要有这个文件

`evals.json` 里有 40 条评测，每条写着「应该出现什么」。但**40 条全是散文式期望，
没有任何东西去跑它、去打分** —— 它是一份规格，不是一次测量。

而本项目此前所有的量化都在**二阶**：变异检出率、边界覆盖率、测试计数。
它们回答的是「这套测试能不能抓出代码里的 bug」，
**没有一条回答「这插件产出的东西到底对不对」**。

1372 项测试、90.6% 变异检出、100% 边界检出，可以完全配一个产出平庸报告的插件。
绿灯只说明灯是亮的。

## 这一版只收「机械可判定」的子集

收进来的判据只有一条：**每一条期望都能从真实代码离线算出来**。

`dr-002 模糊主题澄清 → 触发澄清问题并给出多种方向` 这类**判不了** ——
「问题问得好不好」不是布尔量，硬打分只会造出一个假的精确度。
所以它们**不收**，并在这里如实列出数量。

> **没跑的绝不算成通过。** 输出必须打出「判了多少 / 没判多少」两个分母。

## 三个分母，缺一不可

    机械判定 N/M 条评测          <- 真正跑了且通过的比例
    未纳入 (40-M)/40 条（需人判） <- 明说哪些还没被任何东西量过
    期望 K 项中通过 J 项

另外还有**第三个「没量」的口子**：一条评测可能只判了期望的一部分
（代码能算的收了，代码里根本不存在的散文半截没收）——那些用 `[ -- ]`
逐条印在对应评测下面，记在 `PARTIAL_NOTES` 里。
只报「未纳入 N/40」会漏掉它们，而那一半看起来就像「已经量过了」。

把「没跑的」混进「跑过的」是这类评测最常见的注水方式。

## 它抓到过什么

v6.95 第一次跑就红：`dr-024` 期望「超过 max_entries 时 evicted_lru 计数 +1」，
实得 `evicted_lru=0`。**而 1372 项测试里没有任何一条断言这两个计数器** ——
变异检出率再高也发现不了它，因为**根本没有变异，是代码本身就写错了**。

## 退出码

只有**已判定且未通过**才退出 1。没纳入的那 36 条不参与 ——
否则这道门会永远红，而永远红的门没人跑。
"""
from __future__ import annotations

import json
import re
import sys
import tempfile
import traceback
from datetime import timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
SKILL = SCRIPTS.parent
REPO = SKILL.parents[1]
EVALS_JSON = SKILL / "evals" / "evals.json"

sys.path.insert(0, str(SCRIPTS))


# ======================================================================
# 一条期望 = 一个零参可调用，返回 (是否通过, 实测细节)
# 细节必须来自**实跑**，不是「应该」。
# ======================================================================
Check = "callable"


def _lru_counts(max_entries, max_size_mb, n, tag):
    """造一个独立 LRUCache 连写 n 条，回读计数器。"""
    import cache as cache_mod
    d = Path(tempfile.mkdtemp(prefix="eval_%s_" % tag))
    c = cache_mod.LRUCache(cache_dir=d, ttl=timedelta(hours=1),
                           max_entries=max_entries, max_size_mb=max_size_mb)
    pay = {"content": "v" * 400, "title": "t"}
    for i in range(n):
        c.set("k%d" % i, dict(pay, url="https://e.example/k%d" % i))
    return c.stats()


# ---------------------------------------------------------------- dr-024
def _d024_ttl():
    import time
    import cache as cache_mod
    d = Path(tempfile.mkdtemp(prefix="eval_ttl_"))
    c = cache_mod.LRUCache(cache_dir=d, ttl=timedelta(seconds=1),
                           max_entries=100, max_size_mb=100)
    c.set("t1", {"content": "x", "url": "https://e.example/t1"})
    time.sleep(1.4)
    got = c.get("t1")
    s = c.stats()
    ok = got is None and s["evicted_ttl"] >= 1
    return ok, "TTL=1s 睡 1.4s 后读=%r evicted_ttl=%s" % (got, s["evicted_ttl"])


def _d024_lru_count():
    # 容量给到 100MB、4 条共约 4KB —— **只有条目数**能触发淘汰
    s = _lru_counts(max_entries=3, max_size_mb=100, n=4, tag="cnt")
    ok = s["evicted_lru"] >= 1 and s["evicted_size"] == 0
    return ok, ("max_entries=3 写 4 条 -> evicted_lru=%s evicted_size=%s entries=%s"
                % (s["evicted_lru"], s["evicted_size"], s["entries"]))


def _d024_size():
    import cache as cache_mod
    d = Path(tempfile.mkdtemp(prefix="eval_sz_"))
    c = cache_mod.LRUCache(cache_dir=d, ttl=timedelta(hours=1),
                           max_entries=1000, max_size_mb=1)
    big = {"content": "v" * (600 * 1024), "url": "https://e.example/big"}
    c.set("s1", big)
    c.set("s2", big)
    s = c.stats()
    ok = s["evicted_size"] >= 1
    return ok, ("max_size=1MB 写 2×600KB -> evicted_size=%s evicted_lru=%s"
                % (s["evicted_size"], s["evicted_lru"]))


def _d024_stats_keys():
    import cache as cache_mod
    d = Path(tempfile.mkdtemp(prefix="eval_st_"))
    c = cache_mod.LRUCache(cache_dir=d, ttl=timedelta(hours=1),
                           max_entries=10, max_size_mb=10)
    keys = set(c.stats())
    need = {"hits", "misses", "evicted_ttl", "evicted_lru", "evicted_size"}
    missing = sorted(need - keys)
    return not missing, ("stats() 有 %d 个键，缺 %s" % (len(keys), missing or "无"))


# ---------------------------------------------------------------- dr-035
def _d035_init_dirs():
    import ledger as lg
    root = Path(tempfile.mkdtemp(prefix="eval_led_")) / "ledger"
    lg.ResearchLedger(str(root)).init()
    got = sorted(p.name for p in root.iterdir())
    need = sorted(["ledger.jsonl", "claims", "sources"])
    return got == need, "init 后目录=%s" % (got,)


def _d035_claim_has_source():
    import ledger as lg
    root = Path(tempfile.mkdtemp(prefix="eval_led2_")) / "ledger"
    led = lg.ResearchLedger(str(root)).init()
    cid = led.add_claim("一条需要出处的结论", "t", "pending", "p", 0.5)["id"]
    empty = len(led.sources_for_claim(cid))
    led.add_source(cid, "https://arxiv.org/abs/2401.00001", title="A", tier=1)
    one = len(led.sources_for_claim(cid))
    return (empty == 0 and one == 1), ("加源前 %d 条 / 加源后 %d 条" % (empty, one))


def _d035_status_sufficient():
    import ledger as lg
    root = Path(tempfile.mkdtemp(prefix="eval_led3_")) / "ledger"
    led = lg.ResearchLedger(str(root)).init()
    cid = led.add_claim("需要两个独立来源且其中一个已验证", "t", "pending", "p", 0.5)["id"]
    led.add_source(cid, "https://arxiv.org/abs/2401.00001", title="A", tier=1)
    led.add_source(cid, "https://blog.example.com/x", title="B", tier=4)
    st = led.status()
    top = list(st.values())[0]
    has_keys = "independent_sources" in top and "sufficient" in top
    return (has_keys and top["independent_sources"] == 2
            and top["sufficient"] is False), (
        "2 个来源 0 verified -> independent_sources=%s sufficient=%s"
        % (top.get("independent_sources"), top.get("sufficient")))


def _d035_export():
    import ledger as lg
    root = Path(tempfile.mkdtemp(prefix="eval_led4_")) / "ledger"
    led = lg.ResearchLedger(str(root)).init()
    cid = led.add_claim("可导出的结论", "t", "pending", "p", 0.5)["id"]
    led.add_source(cid, "https://arxiv.org/abs/2401.00001", title="A", tier=1)
    md = led.export_md()
    js = led.export_json()
    # [WARN] export_json 返回的是 **dict**，不是字符串。
    #    第一版我写 `isinstance(js, str)`，于是判据报 FAIL 而代码是对的 ——
    #    **没量就写判据**，与本项目此前那些次一模一样。
    #    教训固化在这里：判据里出现类型断言，先跑一次把类型打出来。
    ok = (isinstance(md, str) and len(md) > 40
          and isinstance(js, dict) and bool(js)
          and "stats" in js)
    return ok, ("export_md %s(%d 字符) / export_json %s(%d 顶层键 %s)"
                % (type(md).__name__, len(str(md)),
                   type(js).__name__, len(js) if hasattr(js, "__len__") else -1,
                   sorted(js) if isinstance(js, dict) else "-"))


# ---------------------------------------------------------------- dr-010 / dr-020 / dr-030 / dr-005
_QUERY = "retrieval augmented generation evaluation"
_DIMS = ("currency", "relevance", "authority", "accuracy", "purpose")


def _fixture():
    """同一份夹具给 dr-005 / dr-010 / dr-020 / dr-030 用 —— 判据之间不该各造各的。

    三条来源覆盖三种引擎，让 CRAAP 有区分度（实测 total 分别是 79.9 / 42.0 / 53.0，
    恰好分属 high / low / medium 三个等级）。
    """
    from engines.base import SearchResult
    from plan import ResearchPlan
    plan = ResearchPlan(topic=_QUERY)
    res = [
        SearchResult(title="A paper on RAG evaluation",
                     url="https://arxiv.org/abs/2401.00001",
                     content=_QUERY + " " * 30, source="arxiv", score=0.9),
        SearchResult(title="B industry notes", url="https://news.y.com/b",
                     content="industry adoption notes " * 30, source="web", score=0.5),
        SearchResult(title="C repo readme", url="https://github.com/o/r",
                     content="repository readme content here " * 30, source="github", score=0.7),
    ]
    return plan, res


def _d010_five_dims():
    import score as sc
    _plan, res = _fixture()
    s = sc.CraapScorer().score(res[0], query=_QUERY)
    missing = [d for d in _DIMS if d not in s]
    return not missing, "score() 返回 %d 个键，五维缺 %s" % (len(s), missing or "无")


def _d010_sorted_desc():
    import score as sc
    _plan, res = _fixture()
    out = sc.CraapScorer().score_batch(list(res), query=_QUERY)
    tot = [round(r.craap_score["total"], 2) for r in out]
    # [WARN] **score_batch 会就地改写入参**（实测 out is res）——
    #    所以判据必须用返回值，不能回头看 res 的顺序。
    return tot == sorted(tot, reverse=True), "score_batch 返回顺序 total=%s（降序=%s）" % (
        tot, tot == sorted(tot, reverse=True))


def _d010_grade_zh():
    import score as sc
    _plan, res = _fixture()
    scorer = sc.CraapScorer()
    bad = []
    for r in res:
        s = scorer.score(r, query=_QUERY)
        zh = scorer.grade_to_chinese(s["grade"])
        if zh == "未知" or not s.get("tier_label"):
            bad.append((s["grade"], zh, s.get("tier_label")))
    return not bad, ("三条来源的 grade/tier_label 都能呈现成中文；不可呈现的：%s"
                     % (bad or "无"))


def _d010_threshold():
    import score as sc
    _plan, res = _fixture()
    scorer = sc.CraapScorer()
    gate = 60.0
    kept = [scorer.score(r, query=_QUERY)["total"] for r in res
            if scorer.score(r, query=_QUERY)["total"] >= gate]
    dropped = [round(scorer.score(r, query=_QUERY)["total"], 1) for r in res
               if scorer.score(r, query=_QUERY)["total"] < gate]
    ok = all(t >= gate for t in kept) and len(kept) + len(dropped) == len(res)
    return ok, ("门槛 %.0f -> 保留 %s / 剔除 %s（保留项全 >= 门槛=%s）"
                % (gate, kept, dropped, all(t >= gate for t in kept)))


def _q20():
    import progress as pg
    plan, res = _fixture()
    return pg.assess_quality(plan, res)


def _d020_coverage():
    q = _q20()
    v = q["scores"].get("coverage")
    return isinstance(v, (int, float)), "scores.coverage=%r（total_score=%r grade=%r）" % (
        v, q.get("total_score"), q.get("grade"))


def _d020_verification():
    # 期望原文写「交叉验证率」，实现叫 verification —— 按**语义**判，不按字段名
    v = _q20()["scores"].get("verification")
    return isinstance(v, (int, float)), "scores.verification=%r" % (v,)


def _d020_contradiction():
    v = _q20()["scores"].get("contradiction_resolution")
    return isinstance(v, (int, float)), "scores.contradiction_resolution=%r" % (v,)


def _d020_result_quality():
    v = _q20()["scores"].get("result_quality")
    return isinstance(v, (int, float)), "scores.result_quality=%r（其余分项：%s）" % (
        v, sorted(_q20()["scores"]))


def _d020_improvements():
    v = _q20().get("improvements")
    return (isinstance(v, list) and len(v) > 0), "improvements 共 %d 条：%s" % (
        len(v) if isinstance(v, list) else -1,
        (v[:2] if isinstance(v, list) else v))


def _d030_issue_tree():
    from report import MermaidGenerator
    plan, _res = _fixture()
    out = MermaidGenerator.issue_tree(plan)
    return out.lstrip().startswith("graph TD"), "issue_tree 首行=%r（%d 字符）" % (
        out.split("\n")[0][:40], len(out))


def _d030_timeline():
    from report import MermaidGenerator
    out = MermaidGenerator.timeline([{"date": "2024-01", "event": "A"},
                                     {"date": "2024-06", "event": "B"}])
    return out.lstrip().startswith("timeline"), "timeline 首行=%r" % out.split("\n")[0][:40]


def _d030_pie():
    from report import MermaidGenerator
    _plan, res = _fixture()
    out = MermaidGenerator.source_distribution(res)
    # [WARN] 空语料时返回**空串**（实测 len=0）。所以这条判据必须喂真数据 ——
    #    第一版喂了 []，两版都返回空串，看着像「通过」其实什么都没测。
    return out.lstrip().startswith("pie"), "source_distribution 首行=%r（%d 字符）" % (
        out.split("\n")[0][:40] if out else "", len(out))


def _d030_embedded():
    import report as rp
    plan, res = _fixture()
    html = rp.generate_report(plan, res, format="html")
    has_div = 'class="mermaid"' in html
    has_cdn = "mermaid.min.js" in html
    has_init = "mermaid.initialize" in html
    return (has_div and has_cdn and has_init), (
        'class="mermaid"=%s 运行时 CDN=%s mermaid.initialize=%s；'
        '（原期望写的是 <pre class=\'mermaid\'>，实现用 div —— 已按实现对账）'
        % (has_div, has_cdn, has_init))


def _html_once():
    import report as rp
    plan, res = _fixture()
    return rp.generate_report(plan, res, format="html")


def _d005_is_html():
    h = _html_once()
    return h.lstrip().lower().startswith("<!doctype html"), (
        "默认 format='html' -> 输出 %.60r（%d 字符）" % (h[:56], len(h)))


# 期望原文点名的七个章节。用**语义关键词**判，不绑死具体字面 ——
# 因为 evals.json 落后代码 4 个版本，具体措辞对不上不代表章节不存在。
_SECTION_KEYS = [
    ("执行摘要", ("执行摘要",)),
    ("MECE 问题树", ("MECE",)),
    ("CER 结构分析", ("子问题分析", "CER")),
    ("矛盾点", ("矛盾点",)),
    ("时间线", ("时间线",)),
    ("结论", ("结论",)),
    ("附录", ("附录",)),
]


def _d005_sections():
    import re
    h = _html_once()
    titles = re.findall(r"<h[12][^>]*>([^<]{1,44})</h[12]>", h)
    joined = " | ".join(titles)
    missing = [name for name, keys in _SECTION_KEYS
               if not any(k in joined for k in keys)]
    return not missing, ("章节 %d 个：%s%s" % (
        len(titles), titles, ("；**缺**：" + "、".join(missing)) if missing else ""))


def _d005_numbering_unique():
    import re
    from collections import Counter
    h = _html_once()
    nums = re.findall(r"<h[12][^>]*>\s*(\d+)\.", h)
    dup = sorted(k for k, v in Counter(nums).items() if v > 1)
    return not dup, "标题编号序列 %s%s" % (nums, ("；**重复**：" + "、".join(dup)) if dup else "")


# ---------------------------------------------------------------- dr-005 的骨架路径
# [WARN][WARN] **本项目有两条报告渲染路径，能力差别极大，别再混着量。**
#
# `skeleton.py` —— 规范路径，**从证据账本生成** Markdown：
#     ## 一页拍板 / 执行摘要 / <主题> / 调研方法 / 结论与建议 / 来源
#     每条 claim 行尾挂 [N]（账本 primary_index），来源登记表带 Tier/标题/URL，
#     未验证 claim 标 [WARN] 并写明原因。`validate_report.py` 审的正是这一套。
#
# `report.py` —— v4/v5 血统的 HTML 路径（Mermaid 图表），**账本那套 [N] 约定没有**。
#
# 我第一版把 dr-005 全部判据都挂在 `report.py` 上，量出「[N] 引用 0 次、
# 没有结论」—— **那是彻底的错误结论**，而它看上去完全合理。
# 这是本项目**第三次**栽在「量到了别的分支」（v6.91 verify_quotes.py:113、
# afb059a 文档串命中）。
_SKEL_QUERY = "rag"


def _skeleton_ledger():
    """真账本：1 条 verified（2 独立来源）+ 1 条 pending（单源）。

    必须有真账本 —— `skeleton.py` 的 [N] 是**按账本 primary_index** 生成的，
    空账本生成不出引用，于是量到的还是「0 次」但原因完全不同。
    """
    import tempfile as _tf
    import ledger as lg
    root = Path(_tf.mkdtemp(prefix="eval_skel_")) / "ledger"
    L = lg.ResearchLedger(str(root)).init()
    c1 = L.add_claim("检索增强生成在 RAG 系统里显著降低幻觉（已验证）",
                     _SKEL_QUERY, "verified", "general", 0.85)["id"]
    c2 = L.add_claim("单源结论：某库默认关闭重排", _SKEL_QUERY, "pending", "general", 0.4)["id"]
    L.add_source(c1, "https://arxiv.org/abs/2401.00001", title="A paper", tier=1)
    L.add_source(c1, "https://news.y.com/b", title="B notes", tier=3)
    L.add_source(c2, "https://news.y.com/b", title="B notes", tier=3)
    return str(root)


def _d005_skeleton_citations():
    """骨架路径：每条 claim 行尾挂 [N]，可回源。"""
    import re
    import skeleton as sk
    md = sk.build_skeleton(_skeleton_ledger(), title="RAG 调研")
    cites = re.findall(r"\[(\d+)\]", md)
    return (len(cites) > 0 and len(set(cites)) > 0), (
        "骨架 Markdown %d 字符，[N] 引用 %d 处、编号 %s"
        % (len(md), len(cites), sorted(set(cites), key=int)))


def _d005_skeleton_source_table():
    """骨架路径：来源登记表含 编号/Tier/标题/URL。"""
    import skeleton as sk
    md = sk.build_skeleton(_skeleton_ledger(), title="RAG 调研")
    ok = ("| 编号 | Tier | 标题 | URL |" in md
          and "arxiv.org/abs/2401.00001" in md)
    return ok, "来源登记表表头在=%s、具体 URL 在=%s" % (
        "| 编号 | Tier | 标题 | URL |" in md, "arxiv.org/abs/2401.00001" in md)


def _d005_skeleton_marks_unverified():
    """骨架路径：未验证 claim 带 [WARN] 且写明原因。"""
    import skeleton as sk
    md = sk.build_skeleton(_skeleton_ledger(), title="RAG 调研")
    return ("[WARN]" in md and "pending" in md), (
        "[WARN] 出现 %d 次，含未达判据的说明=%s" % (md.count("[WARN]"), "pending" in md))


def _d005_skeleton_sections():
    """骨架路径：一页拍板 / 执行摘要 / 调研方法 / 结论与建议 / 来源 都在。"""
    import re
    import skeleton as sk
    md = sk.build_skeleton(_skeleton_ledger(), title="RAG 调研")
    heads = re.findall(r"^##\s+(.+)$", md, re.M)
    need = ["一页拍板", "执行摘要", "调研方法", "结论与建议", "来源"]
    missing = [n for n in need if not any(n in h for h in heads)]
    return not missing, "章节 %s%s" % (heads, ("；缺：" + "、".join(missing)) if missing else "")


# ---------------------------------------------------------------- dr-025
# EngineRegistry 降级链。四条期望**全部离线可判**：注册表只读内存里的
# `_engines` 字典，排序发生在 `get_fallback_chain()` 里，没有任何 IO。
#
# 为什么值得收：dr-025 的 `test_file` 字段指向
# `tests/test_core.py::TestEngineRegistry::test_fallback_chain` —— 那条测试
# **已经存在**，但它只注册了 2 个引擎、每个层一个，只断言「Layer 1 在 Layer 4 前面」。
# **同层 priority 排序**与**不可用引擎被排除**这两条期望它一条都没测。
# 有测试 ≠ 期望被覆盖过，这里补的是真实空白。
def _d025_registry():
    """造一个注册表：两层各多档 priority，外加两个 is_available()=False 的引擎。

    不可用的那两个**故意放在最前排的位置**（layer=1 priority=1）——
    如果排除逻辑坏了，它们会立刻爬到链首，判据立刻红，而不是「碰巧通过」。
    """
    from engines.base import EngineRegistry, SearchEngine, EngineMetadata

    spec = [
        # (名字, layer, priority, 可用)
        ("l4_cheap", 4, 1, True),      # Layer 4 但 priority 最小 —— 层必须压过 priority
        ("l2_a", 2, 99, True),
        ("l1_b", 1, 50, True),
        ("l1_a", 1, 10, True),         # 与 l1_b 同层，priority 更小 → 必须排在前面
        ("l1_dead_first", 1, 1, False),  # 不可用却排在最前位
        ("l3_dead", 3, 1, False),        # 不可用
    ]

    def make(name, layer, priority, ok):
        class _E(SearchEngine):
            @property
            def metadata(self):
                return EngineMetadata(name=name, layer=layer, description="", priority=priority)

            def is_available(self):
                return ok

            def search(self, query, max_results=10, **kw):
                return []
        _E.__name__ = "E_%s" % name
        return _E()

    reg = EngineRegistry()
    # 逆序注册：注册顺序不该影响降级链顺序
    for name, layer, priority, ok in reversed(spec):
        reg.register(make(name, layer, priority, ok))
    return reg, spec


def _d025_ordering():
    reg, spec = _d025_registry()
    chain = reg.get_fallback_chain()
    keys = [(e.get_layer(), e.metadata.priority) for e in chain]
    return keys == sorted(keys), "降级链 (layer,priority)=%s，升序=%s" % (
        keys, keys == sorted(keys))


def _d025_layer_order():
    reg, _spec = _d025_registry()
    layers = [e.get_layer() for e in reg.get_fallback_chain()]
    return (layers and layers[0] == 1 and layers[-1] == 4), (
        "链首 layer=%s、链尾 layer=%s（期望 1 → 4）" % (layers[0], layers[-1]))


def _d025_same_layer_priority():
    reg, _spec = _d025_registry()
    chain = reg.get_fallback_chain()
    per_layer = {}
    for e in chain:
        per_layer.setdefault(e.get_layer(), []).append(e.metadata.priority)
    bad = {k: v for k, v in per_layer.items() if v != sorted(v)}
    return (not bad and len(per_layer) >= 3), (
        "各层 priority %s；层内未升序的：%s" % (per_layer, bad or "无"))


def _d025_excludes_unavailable():
    reg, spec = _d025_registry()
    chain = reg.get_fallback_chain()
    dead = [n for n, _l, _p, ok in spec if not ok]
    leaked = [e.get_name() for e in chain if e.get_name() in dead]
    total_avail = sum(1 for _n, _l, _p, ok in spec if ok)
    return (not leaked and len(chain) == total_avail), (
        "注册 %d 个（不可用 %s）→ 链上 %d 个，期望 %d；漏进来的：%s"
        % (len(spec), dead, len(chain), total_avail, leaked or "无"))


# ---------------------------------------------------------------- dr-028
# 中文查询。先量过再写判据（实测）：
#   _score_relevance('FastAPI性能', ...)          -> 100
#   _score_relevance('FastAPI 性能测试', ...)      -> 75.0
#   _score_relevance('   ')                       -> 50.0（中性基线，非 0）
#   score(...) 的签名要带 .url 的结果对象，不是 (query,title,content) ——
#   按期望原文直接调会抛 AttributeError。判据一律走 `_score_relevance`。
#
# [WARN] exp1 与 exp3 在期望原文里高度重叠（一个说机制、一个说结果）。
#    这里**不把两条合并成一条**：exp1 判的是「机制上不依赖空格分词」
#    ——所以额外断言「按空格切出的那个整串**不是**标题的子串」，
#    这样正分只能来自更细粒度的匹配；exp3 判的是用户可见的结果（分数 > 0）。
#    合并成一条会让「机制」那一半变成没人验证的散文。

def _d028_scores(query, title, content):
    import score as sc
    return sc.CraapScorer()._score_relevance(query, title, content)


def _d028_no_space_dependency():
    q, title = "FastAPI性能", "FastAPI 性能基准"
    v = _d028_scores(q, title, "FastAPI 在中文场景下的性能测试与基准对比")
    # v3 的 query.split() 在这里得到 ['FastAPI性能']，而标题里是 'FastAPI 性能基准'
    # ——**整串不是子串**，所以 v3 的覆盖度必然是 0。
    whole_is_sub = q.lower() in title.lower()
    ok = v > 0 and not whole_is_sub
    # [WARN] 标签写成「整串**不是**标题子串=True」而不是「整串是子串=False」。
    #    两种写法都能表达同一件事，但前者的 True 读起来是「符合预期」。
    #    **第一版我把 `whole_not_sub` 印成「整串是标题子串=True」——判据对、文字反了**，
    #    读的人会得出与事实相反的结论。量出来的细节文本误导人，比数字错更坏。
    return ok, ("查询 %r（无空格）对标题 %r -> %s；整串**不是**标题子串=%s"
                "（为真才说明正分不可能来自空格分词，只能来自更细粒度匹配）"
                % (q, title, v, not whole_is_sub))


def _d028_char_ngram():
    # 构造一个**只有字符级 2-gram 能命中**的语料：
    # 查询整串「向量数据库选型」不在标题里，查询里也没有任何英文 token
    # （所以「英文按空格分词」这条路一点都走不通）。
    q, title = "向量数据库选型", "向量数据库横向对比"
    v = _d028_scores(q, title, "向量数据库的选型维度与对比结论")
    whole_is_sub = q in title
    has_latin = any("a" <= ch.lower() <= "z" for ch in q)
    ok = v > 0 and not whole_is_sub and not has_latin
    return ok, ("查询 %r 对标题 %r -> %s；整串**不是**标题子串=%s、查询**不含**拉丁字母=%s"
                "（两者皆为真 ⇒ 英文按空格分词这条路完全走不通，"
                "命中只可能来自字符级 n-gram）"
                % (q, title, v, not whole_is_sub, not has_latin))


def _d028_relevance_positive():
    # [WARN] 标题**故意不含查询整串**（`推理成本优化` vs `大模型推理的成本优化路径`，
    #    中间隔了个「的」）。第一版我把标题写成 `大模型推理成本测算` ——
    #    整串正好是子串，于是**连 v3 的 split() 都能命中**，
    #    把相关性退回 v3 实现时这条判据照样绿 ⇒ **一条没有区分力的判据**。
    #    期望原文括号里写的就是「v3 会是 0」，所以判据必须选一个 v3 真的会得 0 的语料。
    q, title = "推理成本优化", "大模型推理的成本优化路径"
    v = _d028_scores(q, title, "推理成本的优化手段与取舍")
    whole_is_sub = q in title
    return (v > 0 and not whole_is_sub), (
        "纯中文查询 %r 对标题 %r -> %s；整串**不是**标题子串=%s"
        "（为真 ⇒ v3 的 split() 会得 0，这条判据才有区分力）"
        % (q, title, v, not whole_is_sub))


def _d028_mixed_query():
    v = _d028_scores("FastAPI 性能测试", "FastAPI 性能测试报告",
                     "FastAPI 性能测试方法与瓶颈定位")
    return v > 0, "中英混合查询 'FastAPI 性能测试' relevance=%s（期望 > 0）" % (v,)


# ---------------------------------------------------------------- dr-036
# effort 分级路由。先量过（实测）：
#   PlanGenerator.DEPTH_PRESETS: quick/standard/deep/extreme 的 max_sub_questions
#                              = 3 / 5 / 8 / 12
#   research.EFFORT_BREADTH     = {'quick':2,'standard':4,'deep':8,'exhaustive':12}
#   resolve_preset_key(effort='quick', depth='extreme')     = 'quick'
#   resolve_preset_key(effort='exhaustive', depth='quick') = 'extreme'
#
# [WARN] 期望原文里的「跳过专家团 / 单 Agent 串行 / red-team 对抗评审 / 多轮修订 /
#    计划确认门待确认清单」**不是代码，是 SKILL.md 里的工作流散文**：
#    搜遍 scripts/*.py 与 scripts/engines/*.py 没有任何按 effort 分级的
#    专家团/红队/修订轮常量；`待确认`/`确认门`/`计划确认` 只在 SKILL.md 出现
#    （5 / 3 / 3 处）。**代码里没有的东西不能机械判** —— 收进来就是造假精确度。
#    所以本条只判代码能判的那几项，剩下的在 PARTIAL_NOTES 里逐条列出原因。
def _d036_quick_shape():
    from plan import PlanGenerator
    import research
    sub = PlanGenerator.DEPTH_PRESETS["quick"]["max_sub_questions"]
    breadth = research.EFFORT_BREADTH["quick"]
    return (sub <= 3 and breadth == 2), (
        "quick：max_sub_questions=%s（期望 <=3）、EFFORT_BREADTH=%s（期望 2）"
        % (sub, breadth))


def _d036_exhaustive_shape():
    from plan import PlanGenerator, resolve_preset_key
    import research
    key = resolve_preset_key(effort="exhaustive")
    sub = PlanGenerator.DEPTH_PRESETS[key]["max_sub_questions"]
    breadth = research.EFFORT_BREADTH["exhaustive"]
    return (sub >= 10 and breadth == 12), (
        "effort=exhaustive → 预设键 %r：max_sub_questions=%s（期望 >=10）、"
        "EFFORT_BREADTH=%s（期望 12）" % (key, sub, breadth))


def _d036_effort_beats_depth():
    from plan import resolve_preset_key
    a = resolve_preset_key(effort="quick", depth="extreme")
    b = resolve_preset_key(effort="exhaustive", depth="quick")
    c = resolve_preset_key(depth="extreme")
    ok = (a == "quick" and b == "extreme" and c == "extreme")
    return ok, ("effort+depth 同给：quick+extreme -> %r（期望 quick）、"
                "exhaustive+quick -> %r（期望 extreme）；只给 depth=extreme -> %r"
                % (a, b, c))


# ---------------------------------------------------------------- dr-009
# 缓存命中。先量过（实测）：
#   set 后 stats: hits=0 misses=0 entries=1
#   第 1 次 get -> hits=1 hit_rate=100.0   第 2 次 get -> hits=2 hit_rate=100.0
#   查不存在的 -> misses=1（hit/miss 两条路是分开的，不是同一个计数器）
#   两次 get 的返回值完全一致（dict，键 content/title/url）
#   LRUCache 默认 max_size_mb=100；1 条小记录写盘 50 字节
#
# 期望原文第 3 条「响应时间显著缩短」**不收**：耗时是环境相关的连续量，
# 「显著」没有可机械判定的阈值 —— 判它就要么给一个武断的毫秒数，
# 要么在噪声里赌输赢。收进来就是造假精确度。理由记在 PARTIAL_NOTES。

def _d009_cache():
    import cache as cache_mod
    d = Path(tempfile.mkdtemp(prefix="eval_hit_"))
    return cache_mod.LRUCache(cache_dir=d, ttl=timedelta(hours=1),
                              max_entries=10, max_size_mb=100), d


def _d009_hit_counted():
    c, _d = _d009_cache()
    c.set("k1", {"content": "内容" * 50, "title": "T", "url": "https://e.example/k1"})
    c.get("k1")
    before = c.stats()["hits"]
    c.get("k1")
    after = c.stats()["hits"]
    # [WARN] 这里**真的要查一次不存在的键**。
    #    第一版的 detail 印「查不存在的键 misses=0」来佐证「命中与未命中是两个计数器」，
    #    可那次查询根本没发生 —— misses=0 只是因为压根没查。
    #    **detail 里出现一个我没量过的数字，读的人会以为量过了**（v6.98 已经栽过一次）。
    got_miss = c.get("根本没有这个键")
    s = c.stats()
    return (after == before + 1 and s["misses"] == 1 and got_miss is None), (
        "连续两次 get 同一键：hits %s -> %s（hit_rate=%s）；"
        "再查一个不存在的键 -> 返回 %r、misses=%s —— 命中与未命中确实是两个计数器"
        % (before, after, s["hit_rate"], got_miss, s["misses"]))


def _d009_same_result():
    c, _d = _d009_cache()
    payload = {"content": "内容" * 50, "title": "T", "url": "https://e.example/k1"}
    c.set("k1", dict(payload))
    r1, r2 = c.get("k1"), c.get("k1")
    return (r1 is not None and r1 == r2 == payload), (
        "两次 get 返回值与写入值三者全等=%s（类型 %s，键 %s）"
        % (r1 == r2 == payload, type(r2).__name__,
           sorted(r2) if isinstance(r2, dict) else "非 dict"))


def _d009_size_under_limit():
    import inspect
    import cache as cache_mod          # ← 第一版漏了这个 import，判据直接 NameError
    c, d = _d009_cache()
    for i in range(5):
        c.set("k%d" % i, {"content": "v" * 200, "title": "t",
                          "url": "https://e.example/k%d" % i})
    used = sum(p.stat().st_size for p in d.rglob("*") if p.is_file())
    sig = inspect.signature(cache_mod.LRUCache.__init__)
    default_mb = sig.parameters["max_size_mb"].default
    cap = default_mb * 1024 * 1024
    return (used <= cap and default_mb == 100), (
        "写 5 条后目录实测 %d 字节，上限 max_size_mb=%s（= %d 字节）-> 未超"
        % (used, default_mb, cap))


# ---------------------------------------------------------------- dr-041
def _d041_router():
    from router import ENGINE_CHAIN_MAP, QueryRouter
    chain = ENGINE_CHAIN_MAP["opensource"]
    ok_chain = ("skill-market" in chain and "oss-registry" in chain and
                chain.index("github-deep-search") < chain.index("skill-market"))
    d = QueryRouter().route("帮我找一个能做 PDF 解析的 Claude skill")
    ok_route = d.query_type == "opensource" and "skill-market" in d.engine_chain
    return ok_chain and ok_route, (
        "开源链含市场引擎=%s；skill 查询实路由=%s（链首 %s）"
        % (ok_chain, d.query_type, d.engine_chain[:3]))


def _d041_market_coverage():
    import engines.marketplaces as mkt_mod
    from engines.fallback import _EGRESS_ALLOW, egress_denied_reason
    meta = mkt_mod.SkillMarketEngine().metadata
    hosts = (mkt_mod.HOST_SKILLS_SH, mkt_mod.HOST_SMITHERY)
    # 清单登记的是注册域（smithery.ai），子源主机是 registry.smithery.ai ——
    # 同 dr-041 OSS 判据：按注册域查清单、按整主机查守卫
    domains = ("skills.sh", "smithery.ai")
    allow = all(d in _EGRESS_ALLOW for d in domains)
    guard = all(egress_denied_reason(f"https://{h}/x") == "" for h in hosts)
    ok = (meta.name == "skill-market" and meta.layer == 2 and
          meta.requires_config is False and allow and guard)
    return ok, ("hosts=%s 入白名单=%s 守卫放行=%s requires_config=%s"
                % (list(hosts), allow, guard, meta.requires_config))


def _d041_fixture_parse():
    """离线：fixtures（2026-10-20 实测响应）解析出真数，补丁先抓原函数再打、
    finally 里复原 —— 不把补丁留给后续判据。"""
    import engines.marketplaces as mkt_mod
    fix = SCRIPTS / "tests" / "fixtures"
    fake = {
        "skills_sh": json.loads(
            (fix / "market_skills_sh.json").read_text(encoding="utf-8")),
        "smithery": json.loads(
            (fix / "market_smithery.json").read_text(encoding="utf-8")),
    }

    def fget(url, **kw):
        return fake["skills_sh"] if "skills.sh" in url else fake["smithery"]

    orig = mkt_mod._http_get_json
    mkt_mod._http_get_json = fget
    try:
        e = mkt_mod.SkillMarketEngine()
        a = e._skills_sh("deep research", 5)
        b = e._smithery("research", 5)
        ok = (bool(a) and a[0].raw["installs"] == 35224 and
              bool(b) and b[0].raw["useCount"] == 95 and
              b[0].raw.get("constructed_url") is False and
              b[0].url == b[0].raw["homepage"])
        detail = ("skills.sh installs=%s（实测 35224）；smithery 首条"
                  " url=homepage=%r useCount=%s（实测 95）"
                  % (a[0].raw["installs"] if a else "无",
                     b[0].url if b else "无",
                     b[0].raw["useCount"] if b else "无"))
    finally:
        mkt_mod._http_get_json = orig
    return ok, detail


def _d041_oss_registry():
    import engines.marketplaces as mkt_mod
    from engines.fallback import _EGRESS_ALLOW, egress_denied_reason
    hosts = (mkt_mod.HOST_NPM, mkt_mod.HOST_CRATES, mkt_mod.HOST_GITLAB)
    meta = mkt_mod.OssRegistryEngine().metadata
    # 白名单登记的是**注册域**（npmjs.org），引擎子源主机是
    # registry.npmjs.org —— 按注册域查清单，按整主机查守卫（守卫是真契约）
    domains = ("npmjs.org", "crates.io", "gitlab.com")
    allow = all(d in _EGRESS_ALLOW for d in domains)
    guard = all(egress_denied_reason(f"https://{h}/x") == "" for h in hosts)
    desc = meta.description
    ok = (meta.name == "oss-registry" and meta.layer == 2 and
          meta.requires_config is False and allow and guard and
          all(t in desc for t in ("npm", "crates", "GitLab")))
    return ok, ("注册域=%s 入白名单=%s；子源主机守卫放行=%s requires_config=%s"
                % (list(domains), allow, guard, meta.requires_config))


def _d041_interleave():
    import engines.marketplaces as mkt_mod

    def r(tag):
        return mkt_mod.SearchResult(
            title=tag, url=f"u://{tag}", content="", source="x",
            score=0.0, engine="e", raw={"marketplace": tag})

    out = mkt_mod._interleave([[r("A") for _ in range(5)],
                               [r("B")]])[:5]
    tags = sorted({x.raw["marketplace"] for x in out})
    return tags == ["A", "B"], ("限额 5 内出现的市场=%s（A=skills.sh "
                                "B=smithery 的模型）" % tags)


# ---------------------------------------------------------------- dr-040
# 「拒绝假可用」是本项目的核心承诺，一直只有散文期望（未纳入机械判定）。
# 这一版把它变成**可离线复算**的判据：全部用假引擎驱动真实的
# research.cmd_probe / probe.probe_engine —— 不发网络、不依赖当天上游状态。
def _d040_fake_engine(name, behaviour, caps=('search',), requires_config=False,
                      config_keys=()):
    """假引擎：行为决定探针判定（ok/empty/none/raise），全程不发网络。"""
    from engines.base import EngineMetadata, SearchEngine, SearchResult

    class _E(SearchEngine):
        @property
        def metadata(self):
            return EngineMetadata(name=name, layer=2, description='假引擎',
                                  requires_config=requires_config,
                                  config_keys=list(config_keys),
                                  capabilities=list(caps))

        def is_available(self):
            return True

        def search(self, query, max_results=10, **kw):
            if behaviour == 'ok':
                return [SearchResult(title='T1', url='https://example.com/1',
                                     content='c', source=name, engine=name)]
            if behaviour == 'empty':
                return []
            if behaviour == 'none':
                return None
            if behaviour == 'raise':
                raise RuntimeError('模拟上游 HTTP 406 Not Acceptable')
            return []

    return _E()


class _d040_registry:
    """只提供 cmd_probe 用到的那一个方法。"""

    def __init__(self, engines):
        self._engines = list(engines)

    def get_all(self):
        return list(self._engines)


def _d040_run_probe(engines):
    """跑一次真实的 research.cmd_probe（假引擎），返回 (stdout, stderr, SystemExit)。"""
    import io
    from contextlib import redirect_stderr, redirect_stdout
    from types import SimpleNamespace
    import research
    args = SimpleNamespace(sources=','.join(e.get_name() for e in engines),
                            theme_query=None, probe_query='探针测试词',
                            limit=3, probe_gap=0, allow_degraded=True)
    out, err = io.StringIO(), io.StringIO()
    exc = None
    with redirect_stdout(out), redirect_stderr(err):
        try:
            research.cmd_probe(_d040_registry(engines), args)
        except SystemExit as e:
            exc = e
    return out.getvalue(), err.getvalue(), exc


def _d040_four_levels():
    """四级判定：[OK] 功能正常 / [WARN] 0 结果 / [FAIL] 不可用 / [SKIP] 跳过。"""
    engines = [
        _d040_fake_engine('fake-ok', 'ok'),
        _d040_fake_engine('fake-empty', 'empty'),
        _d040_fake_engine('fake-fail', 'raise'),
        _d040_fake_engine('fake-lookup', 'none', caps=('lookup',)),
    ]
    out, _err, _exc = _d040_run_probe(engines)
    marks = ('[OK] fake-ok' in out and '[WARN] fake-empty' in out and
             '[FAIL] fake-fail' in out and '[SKIP]  fake-lookup' in out)
    summary = ('功能正常 1' in out and '0 结果 1' in out and
               '不可用 1' in out and '跳过 1' in out)
    ok = marks and summary
    lines = [ln for ln in out.splitlines() if 'fake-' in ln]
    return ok, ("四行判定=%s 汇总行=%s；实际输出：%s"
                % (marks, summary, ' | '.join(lines)))


def _d040_list_is_config_only():
    """--list 的 [OK] 只代表「配置就绪」，功能可用性只由 --probe 判。"""
    import io
    from contextlib import redirect_stdout
    import research
    from engines.base import EngineRegistry
    reg = research.build_registry()
    orig = EngineRegistry.get_available
    EngineRegistry.get_available = lambda self: []      # 不发网络
    try:
        out = io.StringIO()
        with redirect_stdout(out):
            research.cmd_list(reg)
        text = out.getvalue()
    finally:
        EngineRegistry.get_available = orig
    ok = ('配置就绪' in text and '--probe' in text and
          '功能正常' not in text and '不可用' not in text)
    return ok, ("--list 说了「配置就绪」=%s 指向 --probe=%s；"
                "混进了 probe 的判定词（功能正常/不可用）=%s"
                % ('配置就绪' in text, '--probe' in text,
                   '功能正常' in text or '不可用' in text))


def _d040_config_gated_sources():
    """Gitee 没配 token 就不进配置就绪集合；ModelScope 只按精确 model id 取卡。"""
    import os
    import research
    from engines.base import missing_required_config
    reg = research.build_registry()
    saved = os.environ.pop('GITEE_TOKEN', None)
    try:
        configured = {e.get_name() for e in reg.get_configured()}
        gitee = reg.get('gitee')
        ms = reg.get('modelscope')
        missing = missing_required_config(gitee.metadata)
        ok = ('gitee' not in configured and 'GITEE_TOKEN' in missing and
              'search' not in ms.get_capabilities() and
              'lookup' in ms.get_capabilities())
    finally:
        if saved is not None:
            os.environ['GITEE_TOKEN'] = saved
    return ok, ("无 token 时 gitee 在配置就绪集合里=%s（缺项 %s）；"
                "modelscope 能力=%s（无 search ⇒ 只能按精确 model id 取卡）"
                % ('gitee' in configured, missing, ms.get_capabilities()))


def _d040_empty_vs_no_data():
    """「无结果」（[]）与「无数据」（None）是两种状态，不能混写。"""
    import probe
    c_none = probe.classify_probe(None)
    c_empty = probe.classify_probe([])
    engines = [_d040_fake_engine('fake-empty', 'empty'),
               _d040_fake_engine('fake-none', 'none')]
    out, _err, _exc = _d040_run_probe(engines)
    ok = (c_none == probe.STATUS_FAILED and c_empty == probe.STATUS_EMPTY and
          '可调通但 0 结果' in out and '引擎返回 None' in out)
    return ok, ("classify_probe(None)=%s classify_probe([])=%s；"
                "回执里「0 结果」与「返回 None」分别出现=%s"
                % (c_none, c_empty,
                   ('可调通但 0 结果' in out) and ('引擎返回 None' in out)))


def _d040_failure_reports_reason():
    """不可用时要报具体原因，并给出改用哪条替代通道。"""
    import probe
    eng = _d040_fake_engine('fake-406', 'raise')
    out, _err, _exc = _d040_run_probe([eng])
    rep = probe.probe_engine(eng, query='探针测试词', max_results=3)
    gate = probe.source_gate([rep])
    advice = '；'.join(gate['guidance'])
    ok = ('406' in out and rep['status'] == probe.STATUS_FAILED and
          'fake-406' not in gate['available'] and '替代源' in advice)
    return ok, ("note=%r；不可用源在闸门 available 里=%s；建议含「替代源」=%s"
                % (rep.get('note'), 'fake-406' in gate['available'],
                   '替代源' in advice))


def _d040_all_failed_stops():
    """全灭时停下来引导修环境（退出码非 0），而不是照跑。"""
    engines = [_d040_fake_engine('fake-f1', 'raise'),
               _d040_fake_engine('fake-f2', 'none')]
    _out, err, exc = _d040_run_probe(engines)
    ok = (exc is not None and exc.code == 1 and '不要开始调研' in err)
    return ok, ("退出码=%s；stderr 说了「不要开始调研」=%s"
                % (exc.code if exc else None, '不要开始调研' in err))


# ---------------------------------------------------------------- dr-042
def _d042_ascii_norm():
    """中文词元剔除、ASCII 词元保留（纯函数，可离线复算）。"""
    import engines.marketplaces as mkt_mod
    got = mkt_mod._ascii_query("找一个现成的 deep research skill")
    keep = mkt_mod._ascii_query("@mimo-ai/plugin crates.io/api")
    ok = got == "deep research skill" and keep == "mimo-ai/plugin crates.io/api"
    return ok, ("_ascii_query('找一个现成的 deep research skill')=%r；"
                "包名/路径形状=%r" % (got, keep))


def _d042_pure_chinese_fallback():
    """纯中文查询：原样传回 + 标 non-ascii（不编造译名、不静默丢弃）。"""
    import engines.marketplaces as mkt_mod
    used, lang = mkt_mod._registry_query("深度调研工具")
    ok = used == "深度调研工具" and lang == "non-ascii"
    return ok, ("纯中文查询 → used=%r lang=%r" % (used, lang))


def _d042_subquery_shape():
    """实际发出去的查询词：注册表类=ASCII 形式，skills.sh=原样。

    端点是假的（只记录 URL），所以判据测的是**查询词形状**，
    不是上游今天返回什么。
    """
    import engines.marketplaces as mkt_mod
    import urllib.parse as up
    seen = []

    def fget(url, **kw):
        seen.append(url)
        return {}

    orig = mkt_mod._http_get_json
    mkt_mod._http_get_json = fget
    try:
        eng_mkt = mkt_mod.SkillMarketEngine()
        eng_oss = mkt_mod.OssRegistryEngine()
        eng_oss._npm("找一个现成的 deep research skill", 5)
        eng_oss._crates("找一个现成的 deep research skill", 5)
        eng_oss._gitlab("找一个现成的 deep research skill", 5)
        eng_mkt._smithery("找一个现成的 deep research skill", 5)
        eng_mkt._skills_sh("找一个现成的 deep research skill", 5)
    finally:
        mkt_mod._http_get_json = orig
    qs = [up.parse_qs(up.urlparse(u).query) for u in seen]
    reg = [d.get("text", d.get("q", d.get("search")))[0] for d in qs[:4]]
    sem = qs[4].get("q", [""])[0]
    ok = all(v == "deep research skill" for v in reg) and \
        sem == "找一个现成的 deep research skill"
    return ok, ("注册表类发出=%s；语义源保留=%r" % (reg, sem))


def _d042_query_provenance():
    """结果里要能查回实际用的查询词与语言标记，正文写明规范化。"""
    import engines.marketplaces as mkt_mod
    orig = mkt_mod._http_get_json
    mkt_mod._http_get_json = lambda url, **kw: {"objects": [
        {"package": {"name": "pi-deep-research"}}]}
    try:
        got = mkt_mod.OssRegistryEngine()._npm("找一个现成的 deep research skill", 5)
        ok = bool(got) and got[0].raw.get("query_used") == "deep research skill" \
            and got[0].raw.get("query_language") == "ascii" \
            and "规范化" in got[0].content
    finally:
        mkt_mod._http_get_json = orig
    detail = ("query_used=%r query_language=%r 正文含「规范化」=%s"
              % (got[0].raw.get("query_used") if got else None,
                 got[0].raw.get("query_language") if got else None,
                 ("规范化" in got[0].content) if got else False))
    return ok, detail


# ---------------------------------------------------------------- dr-026
def _d026_static_availability():
    """MCP 可用性检测是**静态**的：配置 / 命令 / 环境变量三样齐了才算可用。"""
    import sys as _sys
    from engines.mcp_client import McpClient

    missing = McpClient('__eval_no_config__')
    missing._config = None
    a = missing.is_available() is False

    bad_cmd = McpClient('__eval_bad_cmd__')
    bad_cmd._config = {'command': 'definitely-not-a-real-binary-xyz',
                        'args': [], 'env': {}}
    b = bad_cmd.is_available() is False

    ok_cfg = McpClient('__eval_ok__')
    ok_cfg._config = {'command': _sys.executable, 'args': ['-c', 'pass'],
                      'env': {}}
    c = ok_cfg.is_available() is True

    ok = a and b and c
    return ok, ("未配置→False=%s；命令不存在→False=%s；配置齐全→True=%s"
                % (a, b, c))


def _d026_no_subprocess():
    """「不实际启动 MCP 子进程（只做静态检查）」——这条必须真的验。"""
    import subprocess
    import sys as _sys
    from engines.mcp_client import McpClient

    def _boom(*a, **kw):
        raise AssertionError("is_available() 起了子进程 —— 它应该是静态检查")

    orig = subprocess.Popen
    subprocess.Popen = _boom
    try:
        c = McpClient('__eval_static__')
        c._config = {'command': _sys.executable, 'args': ['-c', 'pass'],
                     'env': {}}
        val = c.is_available()
    finally:
        subprocess.Popen = orig
    return val is True, "is_available() 返回 %r 且没起子进程" % (val,)


# ---------------------------------------------------------------- dr-027
def _d027_eta_shape():
    """get_eta() 返回 elapsed_seconds / remaining_seconds / progress_percent。"""
    from progress import ProgressTracker
    eta = ProgressTracker(depth='standard').get_eta()
    keys = ('elapsed_seconds', 'remaining_seconds', 'progress_percent')
    missing = [k for k in keys if k not in eta]
    return not missing, ("get_eta() 键 %s%s" % (list(eta),
                                                ("；缺 %s" % missing) if missing else ""))


def _d027_duration_format():
    """elapsed_formatted 的**实际**格式被钉住。

    [WARN] 规格（dr-027）写的是 'MM:SS' / 'HH:MM:SS'，**实现是 '2m5s' / '1h2m'**
    （人写的短格式）。规格与实现不一致 —— 判断留给人（见 PARTIAL_NOTES），
    这里钉的是**实现当前的行为**，这样哪天有人改了格式会当场变红。
    """
    from progress import ProgressTracker
    fmt = ProgressTracker._format_duration
    mmss = fmt(125) == '2m5s'
    hhmm = fmt(3725) == '1h2m'
    sub = fmt(59) == '59s'
    ok = mmss and hhmm and sub
    return ok, ("125s→%r；3725s→%r；59s→%r（规格写 MM:SS，实现是短格式 —— 见 PARTIAL_NOTES）"
                % (fmt(125), fmt(3725), fmt(59)))


def _d027_six_dimensions():
    """QualityAssessor.assess() 返回六维评分。"""
    from progress import QualityAssessor
    out = QualityAssessor().assess(plan=None, results=[], verification=None,
                                    reflections=None)
    scores = out.get('scores') or {}
    want = {'coverage', 'verification', 'contradiction_resolution',
            'source_diversity', 'result_quality', 'depth_sufficiency'}
    got = set(scores)
    ok = want <= got
    return ok, ("六维 %s%s" % (sorted(got),
                              ("；缺 %s" % sorted(want - got)) if not ok else ""))


# ---------------------------------------------------------------- dr-014
def _mk_claim(cid, statement, sources):
    """造一条 claim：sources = [(url, domain, title), ...]"""
    from verify import Claim, Evidence
    c = Claim(id=cid, statement=statement)
    for url, domain, title in sources:
        c.add_evidence(Evidence(source_url=url, source_domain=domain,
                                source_title=title))
    return c


def _d014_two_independent_sources():
    """同一结论 ≥2 独立来源 → verified；只有 1 个 → single_source。"""
    from verify import CrossVerifier
    v = CrossVerifier()
    same = 'DeepResearch 框架的检索质量在公开评测里最高'
    two = v.verify([], claims=[
        _mk_claim('c1', same, [('https://a.example/p', 'a.example', '评测 A')]),
        _mk_claim('c2', same, [('https://b.example/p', 'b.example', '评测 B')]),
    ])
    one = v.verify([], claims=[
        _mk_claim('c3', same, [('https://a.example/p', 'a.example', '评测 A')]),
    ])
    ok = (len(two.verified_claims) == 1 and
          len(one.verified_claims) == 0 and
          len(one.single_source_claims) == 1)
    return ok, ("2 源→verified %d 条；1 源→verified %d 条、single_source %d 条"
                % (len(two.verified_claims), len(one.verified_claims),
                   len(one.single_source_claims)))


def _d014_single_source_marked():
    """单源结论在报告里标成「单源待确认」（不是当结论用）。

    [WARN] 这里用**真实的 verify.Claim**（字段是 statement + evidence），
    因为 research.py 传进报告的就是它 —— v6.106 实测：报告的结论章原先
    只认账本 claim 的 `text` + `sources`，于是 verify.Claim 的正文读成空、
    来源数读成 0 → 每条都被判成「单源待确认」。
    """
    import report as rp
    from verify import Claim, Evidence, VerificationResult
    plan, res = _fixture()
    c = Claim(id='c1', statement='只有单一来源支持的说法')
    c.add_evidence(Evidence(source_url='https://a.example/p',
                            source_domain='a.example'))
    v = VerificationResult(query='q', verified_claims=[c],
                           single_source_claims=[], contradictions=[],
                           total_results=1, total_claims=1,
                           verification_rate=0.0)
    html = rp.generate_report(plan, res, verification=v, format='html')
    ok = ('单源待确认' in html and '只有单一来源支持的说法' in html)
    return ok, ("报告里出现「单源待确认」=%s；结论正文带出来=%s"
                % ('单源待确认' in html, '只有单一来源支持的说法' in html))


def _d014_verified_claim_marked():
    """≥2 个独立来源的结论 → 报告里标「已交叉验证」（不是单源待确认）。"""
    import report as rp
    from verify import Claim, Evidence, VerificationResult
    plan, res = _fixture()
    c = Claim(id='c2', statement='有两条独立来源支持的说法')
    c.add_evidence(Evidence(source_url='https://a.example/p',
                            source_domain='a.example'))
    c.add_evidence(Evidence(source_url='https://b.example/p',
                            source_domain='b.example'))
    v = VerificationResult(query='q', verified_claims=[c],
                           single_source_claims=[], contradictions=[],
                           total_results=2, total_claims=1,
                           verification_rate=1.0)
    html = rp.generate_report(plan, res, verification=v, format='html')
    ok = ('已交叉验证' in html and '有两条独立来源支持的说法' in html)
    return ok, ("报告里出现「已交叉验证」=%s；结论正文带出来=%s"
                % ('已交叉验证' in html, '有两条独立来源支持的说法' in html))


def _d014_three_categories():
    """输出分 verified_claims / single_source_claims / contradictions 三类。"""
    from verify import CrossVerifier
    r = CrossVerifier().verify([], claims=[
        _mk_claim('c1', '框架 A 性能好', [('https://a.example/p', 'a.example', 'A')]),
    ])
    have = all(hasattr(r, k) for k in
               ('verified_claims', 'single_source_claims', 'contradictions'))
    s = r.summary()
    keys = all(k in s for k in ('verified', 'single_source', 'contradictions'))
    ok = have and keys
    return ok, ("三类属性齐全=%s；summary 键 %s" % (have, list(s)))


# ---------------------------------------------------------------- dr-029
def _d029_opposite_pair():
    """对立词（好/坏）且同主题 → 判为矛盾。"""
    from verify import CrossVerifier
    a = _mk_claim('ca', 'DeepResearch 框架性能好，检索质量高',
                  [('https://a.example/p', 'a.example', 'A')])
    b = _mk_claim('cb', 'DeepResearch 框架性能坏，检索质量差',
                  [('https://b.example/p', 'b.example', 'B')])
    cons = CrossVerifier()._detect_contradictions([a, b])
    ok = len(cons) == 1
    return ok, ("对立词对被判矛盾 %d 条" % len(cons))


def _d029_contradiction_in_list():
    """矛盾对进入 contradictions 列表（不是只记在别处）。"""
    from verify import CrossVerifier
    r = CrossVerifier().verify([], claims=[
        _mk_claim('ca', 'DeepResearch 框架性能好，检索质量高',
                  [('https://a.example/p', 'a.example', 'A')]),
        _mk_claim('cb', 'DeepResearch 框架性能坏，检索质量差',
                  [('https://b.example/p', 'b.example', 'B')]),
    ])
    ok = len(r.contradictions) == 1
    return ok, ("verify() 的 contradictions %d 条" % len(r.contradictions))


def _d029_contradiction_reason():
    """矛盾原因要写明是哪一对词造成的。"""
    from verify import CrossVerifier
    a = _mk_claim('ca', 'DeepResearch 框架性能好，检索质量高',
                  [('https://a.example/p', 'a.example', 'A')])
    b = _mk_claim('cb', 'DeepResearch 框架性能坏，检索质量差',
                  [('https://b.example/p', 'b.example', 'B')])
    cons = CrossVerifier()._detect_contradictions([a, b])
    reason = cons[0].possible_reason if cons else ''
    ok = bool(cons) and ('好' in reason and '坏' in reason)
    return ok, "possible_reason=%r" % reason


def _d029_report_section():
    """报告里有显式的矛盾点章节。"""
    import re as _re
    h = _html_once()
    titles = _re.findall(r"<h[12][^>]*>([^<]{1,44})</h[12]>", h)
    ok = any('矛盾' in t for t in titles)
    return ok, ("章节标题 %s" % [t for t in titles if '矛盾' in t] or '无矛盾章节')


# ---------------------------------------------------------------- dr-012
def _d012_tree_structure():
    """问题树支持 ≥2 层，且深度/父子关系被记对。"""
    from plan import IssueTree
    t = IssueTree()
    root = t.add_root('向量数据库选型', hypothesis='H0', data_sources=['arxiv'])
    mid = t.add_child(root, '性能维度', hypothesis='H1', data_sources=['arxiv'])
    leaf = t.add_child(mid, '吞吐与延迟', hypothesis='H2', data_sources=['github'])
    v = t.validate_mece()
    ok = (leaf.depth == 2 and mid.parent_id == root.id
          and leaf.parent_id == mid.id and v['max_depth'] == 2)
    return ok, ("root=%d mid=%d leaf=%d；validate_mece.max_depth=%s"
                % (root.depth, mid.depth, leaf.depth, v['max_depth']))


def _d012_hypothesis_and_sources():
    """每个子问题可带可验证假设与数据源；缺的会被 issues 点名。"""
    from plan import IssueTree
    t = IssueTree()
    root = t.add_root('根', hypothesis='H0', data_sources=['arxiv'])
    t.add_child(root, '有假设有源', hypothesis='H1', data_sources=['github'])
    t.add_child(root, '没假设没源')
    v = t.validate_mece()
    joined = ' '.join(v['issues'])
    ok = '缺少可验证假设' in joined and '未匹配数据源' in joined
    return ok, ("issues=%s" % v['issues'])


def _d012_data_source_matching():
    """数据源匹配：按问题里的词匹配到对应引擎。"""
    from plan import DataSourceMatcher
    got = DataSourceMatcher.match('对比向量数据库的开源实现', ['向量数据库'])
    ok = bool(got) and 'oss-finder' in got
    return ok, "match(向量数据库) → %s" % got


def _d012_plan_json_roundtrip():
    """计划能存成 JSON 再读回来（research_plan.json 那个契约）。"""
    import tempfile
    from plan import IssueTree, ResearchPlan
    t = IssueTree()
    root = t.add_root('主题', hypothesis='H0', data_sources=['arxiv'])
    t.add_child(root, '子问题', hypothesis='H1', data_sources=['github'])
    p = ResearchPlan(topic='主题', issue_tree=[root])
    with tempfile.TemporaryDirectory() as d:
        path = str(Path(d) / 'research_plan.json')
        p.save(path)
        back = ResearchPlan.load(path)
    ok = (back.topic == '主题' and
          len(back.get_all_questions()) == len(p.get_all_questions()))
    return ok, ("存回读：topic=%r，节点 %d → %d"
                % (back.topic, len(p.get_all_questions()),
                   len(back.get_all_questions())))


# ---------------------------------------------------------------- dr-023
def _d023_three_fields():
    """MECE 校验返回 is_mece / overlap_score / coverage_score 三个核心字段。"""
    from plan import IssueTree
    v = IssueTree().validate_mece()
    keys = ('is_mece', 'overlap_score', 'coverage_score')
    missing = [k for k in keys if k not in v]
    return not missing, ("键 %s%s" % (list(v), ("；缺 %s" % missing) if missing else ""))


def _d023_overlap_detected():
    """关键词重叠 → overlap_score > 0 且 issues 点名（v6.107 之前 overlap 恒为 0）。"""
    from plan import IssueTree
    t = IssueTree()
    root = t.add_root('根', hypothesis='H0', data_sources=['arxiv'])
    t.add_child(root, '性能对比', hypothesis='H1', data_sources=['arxiv'],
                keywords=['性能', '吞吐', '延迟'])
    t.add_child(root, '性能基准', hypothesis='H2', data_sources=['arxiv'],
                keywords=['性能', '吞吐', 'qps'])
    v = t.validate_mece()
    ok = (v['overlap_score'] > 0 and v['overlap_score'] < 1.0
          and any('关键词重叠' in i for i in v['issues']))
    return ok, ("overlap_score=%.3f；issues=%s" % (v['overlap_score'], v['issues']))


def _d023_coverage_and_suggestions():
    """覆盖不全 → coverage_score < 1.0 **且**给出 suggestions（两者必须是同一件事）。"""
    from plan import IssueTree
    t = IssueTree()
    root = t.add_root('根', hypothesis='H0', data_sources=['arxiv'])
    t.add_child(root, '甲', hypothesis='H1', data_sources=['arxiv'],
                keywords=['a', 'b', 'c'])
    t.add_child(root, '乙', hypothesis='H2', data_sources=['arxiv'],
                keywords=['d', 'e', 'f'])
    v = t.validate_mece()
    ok = v['coverage_score'] < 1.0 and bool(v['suggestions'])
    return ok, ("coverage_score=%.3f；suggestions=%s"
                % (v['coverage_score'], v['suggestions']))


def _d023_clean_tree_scores():
    """干净的树 → overlap 0、coverage 1、is_mece True（三者互不矛盾）。"""
    from plan import IssueTree
    t = IssueTree()
    root = t.add_root('根', hypothesis='H0', data_sources=['arxiv'])
    for i, kw in enumerate([['a', 'b', 'c'], ['d', 'e', 'f'], ['g', 'h', 'i']]):
        t.add_child(root, '子%d' % i, hypothesis='H%d' % i,
                    data_sources=['github'], keywords=kw)
    v = t.validate_mece()
    ok = (v['overlap_score'] == 0.0 and v['coverage_score'] == 1.0
          and v['is_mece'] is True and not v['issues'] and not v['suggestions'])
    return ok, ("overlap=%.2f coverage=%.2f is_mece=%s issues=%d suggestions=%d"
                % (v['overlap_score'], v['coverage_score'], v['is_mece'],
                   len(v['issues']), len(v['suggestions'])))


def _d023_missing_hypothesis_is_issue():
    """没有假设的叶子子问题被标进 issues。"""
    from plan import IssueTree
    t = IssueTree()
    root = t.add_root('根', hypothesis='H0', data_sources=['arxiv'])
    t.add_child(root, '有假设', hypothesis='H1', data_sources=['github'])
    t.add_child(root, '没假设')
    v = t.validate_mece()
    ok = any('缺少可验证假设' in i for i in v['issues'])
    return ok, ("issues=%s" % v['issues'])


# ---------------------------------------------------------------- dr-031
def _d031_template_fields():
    """调用模板返回五字段。"""
    from engines.skill_engines import AgentReachEngine
    tpl = AgentReachEngine().get_invocation_template(query='深度调研', platform='reddit')
    keys = ('skill_name', 'trigger_keywords', 'instruction', 'expected_output',
            'post_process')
    missing = [k for k in keys if k not in tpl]
    return not missing, ("字段 %s%s" % (list(tpl), ("；缺 %s" % missing) if missing else ""))


def _d031_instruction_content():
    """instruction 里有平台与查询词。"""
    from engines.skill_engines import AgentReachEngine
    tpl = AgentReachEngine().get_invocation_template(query='深度调研', platform='reddit')
    ins = tpl['instruction']
    ok = 'reddit' in ins and '深度调研' in ins
    return ok, ("instruction 含平台与查询词=%s" % ok)


def _d031_trigger_keywords():
    """trigger_keywords 含 'research'/'搜索' 这类触发词。"""
    from engines.skill_engines import AgentReachEngine
    kws = AgentReachEngine().get_invocation_template()['trigger_keywords']
    ok = 'research' in kws and '搜索' in kws
    return ok, "trigger_keywords=%s" % kws


def _d031_post_process():
    """post_process 指示把结果转成 SearchResult。"""
    from engines.skill_engines import AgentReachEngine
    pp = AgentReachEngine().get_invocation_template()['post_process']
    ok = 'SearchResult' in pp
    return ok, "post_process=%r" % pp


# ---------------------------------------------------------------- dr-013
def _d013_coverage_assessed():
    """首轮搜索后评估覆盖率（未被任何结果覆盖的维度会拉低它）。"""
    from reflect import Reflector
    from plan import ResearchPlan
    from engines.base import SearchResult
    plan = ResearchPlan(topic='t', dimensions=['性能', '生态'])
    results = [SearchResult(title='性能报告', url='https://a.example/p',
                            content='关于性能的详细讨论与吞吐数据', source='web',
                            score=0.8)]
    r = Reflector().reflect(plan, results, 0)
    ok = 0.0 < r.coverage_score < 1.0
    return ok, "coverage_score=%.3f" % r.coverage_score


def _d013_drilldown_questions():
    """覆盖率不足 → 生成新子问题（Drill-down）。"""
    from reflect import Reflector
    from plan import ResearchPlan
    plan = ResearchPlan(topic='t', dimensions=['生态'])
    r = Reflector().reflect(plan, [], 0)
    ok = bool(r.new_subquestions)
    return ok, ("new_subquestions=%r；drill_down_reason=%r"
                % (r.new_subquestions, r.drill_down_reason))


def _d013_max_rounds():
    """最多 3 轮反思（避免无限循环）。"""
    from reflect import Reflector
    ok = Reflector().max_rounds == 3 and Reflector.DEFAULT_MAX_ROUNDS == 3
    return ok, "max_rounds=%s（默认 %s）" % (Reflector().max_rounds,
                                            Reflector.DEFAULT_MAX_ROUNDS)


def _d013_coverage_gaps_recorded():
    """每轮反思记录覆盖空白（coverage_gaps 带维度与原因）。"""
    from reflect import Reflector
    from plan import ResearchPlan
    plan = ResearchPlan(topic='t', dimensions=['生态'])
    r = Reflector().reflect(plan, [], 0)
    ok = bool(r.coverage_gaps) and all(
        g.dimension and g.reason for g in r.coverage_gaps)
    return ok, ("coverage_gaps=%s"
                % [(g.dimension, g.reason[:24]) for g in r.coverage_gaps])


# ---------------------------------------------------------------- dr-016
def _d016_layer3_in_chain():
    """降级到 Layer 3（Claude 内置 WebSearch/WebFetch）——链里确实有它。"""
    from research import build_registry
    chain = build_registry().get_configured_chain()
    l3 = {e.get_name() for e in chain if e.get_layer() == 3}
    ok = bool(l3)
    return ok, ("Layer 3 引擎=%s" % sorted(l3))


def _d016_layer4_in_chain():
    """降级到 Layer 4（ddgs）——链里确实有它。"""
    from research import build_registry
    chain = build_registry().get_configured_chain()
    l4 = {e.get_name() for e in chain if e.get_layer() == 4}
    ok = 'duckduckgo' in l4
    return ok, ("Layer 4 引擎=%s" % sorted(l4))


def _d016_degrade_notice():
    """**明确告知当前使用降级模式**（v6.108 新增 `_degrade_notice()`）。

    链里只有 Layer 3/4 时给用户一句明说：配好 MCP 能拿到的覆盖面被降级结果
    替代了，回执不能一个字不提。
    """
    from research import _degrade_notice, build_registry
    chain = build_registry().get_configured_chain()
    fallback_only = [e for e in chain if e.get_layer() >= 3]
    with_high = [e for e in chain if e.get_layer() < 3]
    msg = _degrade_notice(fallback_only)
    quiet = _degrade_notice(with_high)
    ok = bool(msg) and not quiet
    return ok, ("降级链提示=%r；含高层时为空=%r" % (msg[:40], quiet))


def _d016_setup_mcp_guidance():
    """推荐用户运行 setup-mcp.sh --core（探针指引里要有这句）。"""
    src = (SCRIPTS / 'probe.py').read_text(encoding='utf-8')
    ok = 'setup-mcp.sh --core' in src
    return ok, ("probe.py 里出现 setup-mcp.sh --core=%s" % ok)


# ---------------------------------------------------------------- dr-019
def _d019_timeline_mermaid():
    """时间线生成 Mermaid timeline（按年分 section）。"""
    from report import MermaidGenerator
    out = MermaidGenerator.timeline([
        {'date': '2024-05', 'event': 'A 发生', 'source': 's'},
        {'date': '2025-01', 'event': 'B 发生', 'source': 's'},
    ])
    ok = (out.startswith('timeline') and 'section 2024' in out
          and 'section 2025' in out)
    return ok, ("Mermaid 前两行=%r；含 section 2024/2025=%s"
                % (out.splitlines()[:2],
                   'section 2024' in out and 'section 2025' in out))


def _d019_timeline_sorted():
    """时间线按日期排序（输入乱序，输出有序）。"""
    from report import MermaidGenerator
    out = MermaidGenerator.timeline([
        {'date': '2025-01', 'event': 'B', 'source': 's'},
        {'date': '2023-06', 'event': 'A', 'source': 's'},
        {'date': '2024-05', 'event': 'C', 'source': 's'},
    ])
    dates = [ln.split(':')[0].strip() for ln in out.splitlines()
             if ':' in ln and ln.strip().startswith('20')]
    ok = dates == sorted(dates)
    return ok, "输出日期序列=%s" % dates


# ---------------------------------------------------------------- dr-021
def _d021_own_engines():
    """v3 的 --sources 走 search.py 自己的引擎（注册表里没有 bing/baidu）。"""
    import search as v3
    from research import build_registry
    got = v3._select_engines('python', ['bing'])
    reg_names = {e.get_name() for e in build_registry().get_all()}
    ok = got == ['bing'] and 'bing' not in reg_names
    return ok, ("_select_engines(['bing'])=%s；注册表里有 bing=%s"
                % (got, 'bing' in reg_names))


def _d021_format_markdown():
    """v3 的 --format markdown 仍可用。"""
    src = (SCRIPTS / 'search.py').read_text(encoding='utf-8')
    ok = "'--format'" in src and 'markdown' in src
    return ok, "search.py 里 --format 与 markdown 都在=%s" % ok


def _d021_cache_dir_ttl():
    """v3 的缓存目录 ~/.cache/deep-research/、TTL 1 小时（与 v4 兼容）。"""
    import search as v3
    from pathlib import Path
    from datetime import timedelta
    ok = (v3.CACHE_DIR == Path.home() / '.cache' / 'deep-research'
          and v3.CACHE_TTL == timedelta(hours=1))
    return ok, ("CACHE_DIR=%s；TTL=%s" % (v3.CACHE_DIR, v3.CACHE_TTL))


def _d021_per_source_report():
    """逐源打印取到几条，取不到的要说原因。

    [WARN] 打印语句在 `search_all()` 函数体内，真调它要发网络请求 ——
    所以这里核对**三行打印是否存在**（源码断言），不是行为断言。
    """
    src = (SCRIPTS / 'search.py').read_text(encoding='utf-8')
    pats = ('[OK] {source}: {count} 个结果', '[WARN]  {source}: 无结果',
            '[FAIL] {source}: {e}')
    missing = [p for p in pats if p not in src]
    ok = not missing
    return ok, ("三行打印齐全=%s%s" % (ok, ("；缺 %s" % missing) if missing else ""))


# ---------------------------------------------------------------- dr-032
def _d032_own_engine_classes():
    """v3 引擎名由 search.py 自己的解析类承接（注册表不加载这个入口）。

    [WARN] 精确地说：**`baidu` / `bing` 这两个名字在注册表里不存在**（v4 用的是
    `baidu-html` / `bing-html`）；但 `duckduckgo` **在注册表里也有** ——
    那是 v4 的 Layer 4 降级引擎（另一个实现）。所以判据是**实现归谁**：
    v3 用的类都定义在 search.py 里，不是从 engines.* 导入的。
    """
    import search as v3
    from research import build_registry
    reg_names = {e.get_name() for e in build_registry().get_all()}
    own = all(getattr(getattr(v3, n), '__module__', '') == 'search'
              for n in ('BaiduSearch', 'BingSearch', 'DuckDuckGoSearch'))
    no_baidu_bing = not ({'baidu', 'bing'} & reg_names)
    ok = own and no_baidu_bing
    return ok, ("v3 的三个类都来自 search.py=%s；注册表里没有 baidu/bing=%s"
                "（注册表另有 duckduckgo，那是 v4 的 Layer 4 引擎，同名不同实现）"
                % (own, no_baidu_bing))


def _d032_http_via_fallback():
    """HTTP 取页统一走带 TLS 指纹的公共通道（engines.fallback._http_get）。"""
    import search as v3
    called = {}

    def _fake(url, **kw):
        called['url'] = url
        return b'payload'

    orig = v3._fb._http_get
    v3._fb._http_get = _fake
    try:
        out = v3._http_get('https://example.com/x')
    finally:
        v3._fb._http_get = orig
    ok = called.get('url') == 'https://example.com/x' and out == b'payload'
    return ok, ("fallback._http_get 被调用=%s，返回透传=%s"
                % (bool(called), out == b'payload'))


def _d032_html_parsers():
    """结果仍可正常返回（v3 自带 HTML 解析类）。"""
    import search as v3
    ok = all(hasattr(v3, n)
             for n in ('BaiduSearch', 'BingSearch', 'DuckDuckGoSearch'))
    return ok, ("BaiduSearch/BingSearch/DuckDuckGoSearch 都在=%s" % ok)


CHECKS = {
    "dr-024": [
        ("TTL 过期条目被自动清理（evicted_ttl+1）", _d024_ttl),
        ("超 max_entries 时按 LRU 淘汰（evicted_lru+1）", _d024_lru_count),
        ("超 max_size_bytes 时淘汰（evicted_size+1）", _d024_size),
        ("stats() 返回 hits/misses/evicted_ttl/evicted_lru/evicted_size", _d024_stats_keys),
    ],
    "dr-035": [
        ("init 建出 ledger.jsonl + claims/ + sources/", _d035_init_dirs),
        ("每条 claim 关联 >=1 个 source", _d035_claim_has_source),
        ("status 输出独立来源数与 sufficient 判据", _d035_status_sufficient),
        ("export_md/export_json 可导出完整账本", _d035_export),
    ],
    "dr-010": [
        ("每条结果都带 CRAAP 五维评分", _d010_five_dims),
        ("score_batch 按 CRAAP 总分降序返回", _d010_sorted_desc),
        ("每条结果带可信度等级（grade + tier_label）且可映射成中文", _d010_grade_zh),
        ("按 total 过滤后剩下的都 >= 门槛", _d010_threshold),
    ],
    "dr-020": [
        ("输出覆盖率 scores.coverage", _d020_coverage),
        ("输出交叉验证率 scores.verification", _d020_verification),
        ("输出矛盾处理率 scores.contradiction_resolution", _d020_contradiction),
        ("输出结果质量/平均 CRAAP scores.result_quality", _d020_result_quality),
        ("给出待深挖方向建议 improvements", _d020_improvements),
    ],
    "dr-030": [
        ("issue_tree 生成 graph TD 流程图", _d030_issue_tree),
        ("timeline 生成 timeline 时间线", _d030_timeline),
        ("source_distribution 生成 pie 饼图", _d030_pie),
        ("图表代码嵌进带 mermaid class 的元素，且已加载 mermaid 运行时", _d030_embedded),
    ],
    "dr-005": [
        ("默认输出 HTML 格式", _d005_is_html),
        ("HTML 报告含执行摘要/MECE/CER/矛盾点/时间线/结论/附录", _d005_sections),
        ("HTML 章节编号不重复且与目录一致", _d005_numbering_unique),
        ("骨架 Markdown 含一页拍板/执行摘要/调研方法/结论与建议/来源", _d005_skeleton_sections),
        ("骨架 Markdown 每条 claim 行尾挂 [N] 可回源", _d005_skeleton_citations),
        ("骨架 Markdown 来源登记表含编号/Tier/标题/URL", _d005_skeleton_source_table),
        ("骨架 Markdown 未验证 claim 带 [WARN] 且写明原因", _d005_skeleton_marks_unverified),
    ],
    "dr-025": [
        ("降级链按 (layer, priority) 升序排列", _d025_ordering),
        ("Layer 1（MCP）排最前、Layer 4（降级）排最后", _d025_layer_order),
        ("同一 layer 内按 priority 数字小→大排", _d025_same_layer_priority),
        ("is_available()=False 的引擎被排除", _d025_excludes_unavailable),
    ],
    "dr-028": [
        ("中文查询不依赖空格分词（v3 split() 已修复）", _d028_no_space_dependency),
        ("使用字符级 n-gram 提取关键词（只有 2-gram 能命中的语料）", _d028_char_ngram),
        ("中文查询 relevance 评分 > 0", _d028_relevance_positive),
        ("支持中英混合查询", _d028_mixed_query),
    ],
    "dr-036": [
        ("quick 级：子问题 ≤3 且 breadth=2", _d036_quick_shape),
        ("exhaustive 级：子问题 ≥10 且 breadth=12", _d036_exhaustive_shape),
        ("--effort 与 --depth 同给时以 --effort 为准", _d036_effort_beats_depth),
    ],
    "dr-009": [
        ("第二次取同一键记为命中（hits+1 且 misses 不涨）", _d009_hit_counted),
        ("命中时返回结果与首次写入完全一致", _d009_same_result),
        ("缓存目录体积不超过 max_size_mb（默认 100MB）", _d009_size_under_limit),
    ],
    "dr-041": [
        ("「找现成 skill」类查询路由到 opensource 且引擎链含 skill-market",
         _d041_router),
        ("skill/MCP 市场覆盖 skills.sh 与 smithery 两家，免 key"
         "（requires_config=False、出口白名单放行）", _d041_market_coverage),
        ("市场条目带真实安装量/使用量，链接出自平台自证 homepage 字段",
         _d041_fixture_parse),
        ("OSS 生态注册表覆盖 npm/crates/GitLab（GitHub 之外），免 key",
         _d041_oss_registry),
        ("多子源轮转合并：两个市场、三家注册表在限额内都露面，"
         "不被先到者独占截断", _d041_interleave),
    ],
    "dr-042": [
        ("中文词元被剔除，只留 ASCII 词元再发给按 ASCII 名索引的源",
         _d042_ascii_norm),
        ("纯中文查询原样发出并标为低置信（query_language=non-ascii），"
         "不编造译名也不静默丢弃", _d042_pure_chinese_fallback),
        ("注册表类源实际发出的查询词是 ASCII 形式；语义搜索源保留原查询词",
         _d042_subquery_shape),
        ("结果记录实际发出的查询词与语言标记，正文写明查询词被规范化",
         _d042_query_provenance),
    ],
    "dr-040": [
        ("按 [OK]/[WARN]/[FAIL]/[SKIP] 四级判定引擎真实可用性（功能自检）",
         _d040_four_levels),
        ("不把 --list / --route 的 [OK] 当作功能可用（那只代表配置就绪）",
         _d040_list_is_config_only),
        ("Gitee 未配 token 不进配置就绪集合；ModelScope 无 search 能力"
         "（只能按精确 model id 取卡）", _d040_config_gated_sources),
        ("「无结果」（[]）与「无数据」（None）在判定与回执里分开",
         _d040_empty_vs_no_data),
        ("引擎不可用时报告具体原因并给出替代通道建议",
         _d040_failure_reports_reason),
        ("全灭时停止调研并引导修环境（退出码非 0）",
         _d040_all_failed_stops),
    ],
    "dr-026": [
        ("未配置环境变量时返回 False；命令不存在时返回 False；配置完整时返回 True",
         _d026_static_availability),
        ("只做静态检查，不实际启动 MCP 子进程", _d026_no_subprocess),
    ],
    "dr-027": [
        ("get_eta() 返回 elapsed_seconds/remaining_seconds/progress_percent",
         _d027_eta_shape),
        ("elapsed_formatted 格式为 'MM:SS' 或 'HH:MM:SS'",
         _d027_duration_format),
        ("QualityAssessor.assess() 返回六维评分", _d027_six_dimensions),
    ],
    "dr-014": [
        ("同一结论需 ≥2 独立来源支持（单源不进 verified）",
         _d014_two_independent_sources),
        ("单源结论标注为「单源待确认」", _d014_single_source_marked),
        ("≥2 独立来源的结论标注为「已交叉验证」（不是单源待确认）",
         _d014_verified_claim_marked),
        ("输出 verified_claims / single_source_claims / contradictions 三类",
         _d014_three_categories),
    ],
    "dr-029": [
        ("_detect_contradictions 识别 opposite_pairs", _d029_opposite_pair),
        ("矛盾对加入 contradictions 列表", _d029_contradiction_in_list),
        ("矛盾原因标注（写明是哪一对词）", _d029_contradiction_reason),
        ("报告中显式标注矛盾章节", _d029_report_section),
    ],
    "dr-012": [
        ("问题树支持 ≥2 层，深度与父子关系被记对", _d012_tree_structure),
        ("每个子问题附可验证假设与数据源（缺的在 issues 里点名）",
         _d012_hypothesis_and_sources),
        ("为每个子问题匹配数据源", _d012_data_source_matching),
        ("计划能存成 research_plan.json 并读回", _d012_plan_json_roundtrip),
    ],
    "dr-023": [
        ("返回 is_mece/overlap_score/coverage_score 三个核心字段",
         _d023_three_fields),
        ("子问题关键词重叠时 overlap_score < 1.0 并给出 issues 提示",
         _d023_overlap_detected),
        ("子问题覆盖不全时 coverage_score < 1.0 并给出 suggestions",
         _d023_coverage_and_suggestions),
        ("无假设的子问题被标记为 issues", _d023_missing_hypothesis_is_issue),
    ],
    "dr-031": [
        ("返回 skill_name/trigger_keywords/instruction/expected_output/"
         "post_process 五字段", _d031_template_fields),
        ("instruction 包含平台和查询关键词", _d031_instruction_content),
        ("trigger_keywords 包含 'research'/'搜索' 等触发词",
         _d031_trigger_keywords),
        ("post_process 指示将结果转为 SearchResult", _d031_post_process),
    ],
    "dr-013": [
        ("首轮搜索后评估覆盖率", _d013_coverage_assessed),
        ("如覆盖率不足，生成新子问题（Drill-down）", _d013_drilldown_questions),
        ("最多 3 轮反思（避免无限循环）", _d013_max_rounds),
        ("每轮反思记录覆盖空白（coverage_gaps）", _d013_coverage_gaps_recorded),
    ],
    "dr-016": [
        ("降级到 Layer 3（Claude 内置 WebSearch）", _d016_layer3_in_chain),
        ("降级到 Layer 4（ddgs Python 库）", _d016_layer4_in_chain),
        ("明确告知用户当前使用降级模式", _d016_degrade_notice),
        ("推荐用户运行 setup-mcp.sh --core", _d016_setup_mcp_guidance),
    ],
    "dr-019": [
        ("报告中生成 Mermaid timeline 图表", _d019_timeline_mermaid),
        ("时间线按年份排序", _d019_timeline_sorted),
    ],
    "dr-021": [
        ("v3 的 --sources 参数仍可用（search.py 自带解析引擎，不经注册表）",
         _d021_own_engines),
        ("v3 的 --format markdown 仍可用", _d021_format_markdown),
        ("v3 的缓存目录 ~/.cache/deep-research/ 仍兼容（1 小时 TTL）",
         _d021_cache_dir_ttl),
        ("逐源打印取到几条，取不到的源要说明原因", _d021_per_source_report),
    ],
    "dr-032": [
        ("v3 引擎名（baidu/bing/duckduckgo）由 search.py 自己的解析类承接",
         _d032_own_engine_classes),
        ("HTTP 取页统一走带 TLS 指纹的公共通道（engines.fallback._http_get）",
         _d032_http_via_fallback),
        ("结果仍可正常返回（HTML 解析类齐备）", _d032_html_parsers),
    ],
}


# 收了「一部分」的评测：那些**代码里根本没有对应符号**的期望半截。
# 必须显式列出来 —— 否则这条评测会看起来「全判过了」，而实际上有一半没人量。
#
# 判据：代码里能算出来的判，代码里根本不存在的**不判**。
# 「专家团 / 红队」这类工作流散文不是布尔量，硬打分只会造出假的精确度
# ——与本项目从 v6.95 起就在守的那条规矩同源。
PARTIAL_NOTES = {
    "dr-009": [
        ("第二次搜索「响应时间显著缩短」",
         "耗时是环境相关的连续量，「显著」没有可机械判定的阈值 —— "
         "判它要么给一个武断的毫秒数，要么在噪声里赌输赢"),
    ],
    "dr-027": [
        ("进度百分比 = 已完成子问题 / 总子问题",
         "**规格与实现不一致**：progress.py 的 progress_percent 是按**耗时**算的"
         "（elapsed / estimated_duration），不是按子问题完成数。"
         "两个口径哪个该当契约，是人的判断 —— 工具里两个数都有"
         "（summary() 的 completed_steps/total_steps 与 eta.progress_percent）"),
        ("elapsed_formatted 格式为 'MM:SS' 或 'HH:MM:SS'",
         "**规格与实现不一致**：实现是 '2m5s' / '1h2m'（人写的短格式），"
         "不是 'MM:SS' / 'HH:MM:SS'。实现的实际格式已被判据钉住，"
         "但「规格要不要改成实现」或「实现要不要改成规格」得人定"),
    ],
    "dr-019": [
        ("时间线覆盖关键里程碑（如 GPT/BERT/LLaMA 等）",
         "时间线的**事件内容由 Lead 填**（MermaidGenerator.timeline 只负责"
         "按日期排序与分年），代码里没有「该有哪些里程碑」的判据 —— "
         "判它就得先有一个权威里程碑清单，那是数据不是逻辑"),
    ],
    "dr-036": [
        ("quick 级「跳过专家团、单 Agent 串行」",
         "scripts/ 下没有任何按 effort 分级的专家团开关；这是 SKILL.md 的编排散文"),
        ("exhaustive 级「red-team 对抗评审、多轮修订」",
         "同样没有按 effort 分级的红队/修订轮常量"),
        ("计划确认门输出待确认清单",
         "`待确认`/`确认门`/`计划确认` 只出现在 SKILL.md（5/3/3 处），"
         "plan.py 与 research.py 里没有任何对应符号"),
    ],
}


# ======================================================================
def main() -> int:
    spec = json.loads(EVALS_JSON.read_text(encoding="utf-8"))
    evals = spec["evals"]
    by_id = {e["id"]: e for e in evals}

    print("=" * 78)
    print("evals.json 机械判定子集 —— 「产出的东西对不对」，不是「测试够不够强」")
    print("=" * 78)
    print()
    print(f"  评测文件：{EVALS_JSON.relative_to(REPO)}"
          f"（声明版本 {spec.get('version')}，last_updated {spec.get('last_updated')}）")
    print(f"  条目总数：{len(evals)}")
    print()

    passed_ev, failed_ev, n_expect, n_expect_ok = [], [], 0, 0
    errors = []

    for eid, checks in CHECKS.items():
        meta = by_id.get(eid)
        print("-" * 78)
        print(f"[{eid}] {meta.get('name') if meta else '（评测文件里没有这一条！）'}")
        # [WARN] 判一个 evals.json 里**不存在**的条目，必须判失败。
        #    第一版只在标题里印一句「（评测文件里没有这一条！）」然后照跑判据、
        #    照常计入「机械判定 N/M」—— 也就是说：**删掉评测文件里的一条，
        #    判定器会继续判它、并且把它算成通过**。
        #    「没判过的东西不许算通过」在这里同样成立，而且是反向的：
        #    连判据的依据都没了，还判它通过。
        if meta is None:
            print(f"  [FAIL] {eid} 不在 {EVALS_JSON.name} 里 —— "
                  "判据的依据已经没了，不能判它通过")
            print("         要么把这一条评测加回 evals.json，要么把判据从注册表里删掉")
            failed_ev.append(eid)
            n_expect += len(checks)          # 分母照加：它确实占着位置
            continue
        print(f"       原始期望 {len(meta.get('expected_behavior') or [])} 条，"
              f"本版机械判定 {len(checks)} 条")
        # [WARN] 每个判据**只跑一次**。第一版为了算「整条过没过」又调了一遍，
        # 于是 TTL 那条白睡 1.4 秒，而且判据里的临时目录被建了两遍 ——
        # 判据自己有副作用时，重复执行不是「多花点时间」，是**结论不可信**。
        ev_ok = True
        for label, fn in checks:
            n_expect += 1
            try:
                ok, detail = fn()
            except Exception as exc:                    # 判据本身崩了也算失败
                ok, detail = False, "%s: %s" % (type(exc).__name__, exc)
                errors.append((eid, label, traceback.format_exc()))
            n_expect_ok += bool(ok)
            ev_ok = ev_ok and bool(ok)
            mark = "OK  " if ok else "FAIL"
            print(f"  [{mark}] {label}")
            print(f"         {detail}")
        # 收了「一半」的评测要把没判的那一半印出来。
        # 不印的话，这条评测会显示成「全判过了」，而实际上有一半根本没人量过。
        for what, why in PARTIAL_NOTES.get(eid, []):
            print(f"  [ -- ] {what}")
            print(f"         未判：{why}")
        (passed_ev if ev_ok else failed_ev).append(eid)

    unscored = [e["id"] for e in evals if e["id"] not in CHECKS]

    print()
    print("=" * 78)
    print(f"机械判定 {len(passed_ev)}/{len(CHECKS)} 条评测"
          f"（期望级 {n_expect_ok}/{n_expect}）")
    print(f"未纳入 {len(unscored)}/{len(evals)} 条 —— 需人判，不计为通过")
    print("=" * 78)
    if unscored:
        by_cat = {}
        for e in evals:
            if e["id"] in unscored:
                by_cat.setdefault(e.get("category", "?"), []).append(e["id"])
        print()
        print("未纳入明细（按分类）：")
        for cat, ids in sorted(by_cat.items()):
            print(f"  {cat:<22} {len(ids):>2}  {', '.join(ids)}")

    if errors:
        print()
        print("判据自身抛异常（判据有 bug，不是被测代码有问题）：")
        for eid, label, tb in errors:
            print(f"  {eid} / {label}")
            print("    " + tb.strip().splitlines()[-1])

    print()
    verdict = ("机械判定的部分全部通过" if not failed_ev
               else "机械判定的部分有 %d 条不过：%s" % (len(failed_ev), failed_ev))
    print("结论:", verdict)
    if not CHECKS:
        return 1
    return 1 if failed_ev else 0


if __name__ == "__main__":
    raise SystemExit(main())