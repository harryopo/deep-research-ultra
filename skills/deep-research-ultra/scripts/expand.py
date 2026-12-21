#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""查询扩展三轴（v6.144.0）—— 让"一次调研就把面铺开"，而不是挖完再问几轮。

## 为什么是本仓现在这个形态

用户的原话痛点是「不必每次挖掘都搜索不到、造成多次调研才可以知道」。这有两种
完全不同的坏法，v6.142 只治了后一半：

- **证据缺口**：问题问对了，但这一次没捞到 → `--drill` 负责回填补查。
- **认知盲区**：面根本没铺到（问题树里就没有那条）→ 本版负责。

`docs/plans/2026-12-14-方案定稿-v2-采纳与否决.md` 把后者定为 v6.144「查询扩展」，
三条轴：语言轴、语义轴、来源驱动扩展。设计前核过 2026 年的检索侧综述与实际系统：

- **生成式扩展（LLM 造句/造伪文档）会引入"看起来对但语料里没有"的词**——综述
  把它归为 zero-grounding generative QE：能救稀疏查询，代价是幻觉与词汇漂移；
  grounded/interactive 那一类更强，但要么多轮、要么带模型。
- **隐含（向量空间）扩展**要先有向量库与首轮结果——本仓已明确不加向量库。
- **PRF（伪相关反馈）**那一支的前提是"首轮 top-k 是相关的"，在真实网络搜索里
  并不成立（噪声会把改写带跑）。

所以本版只做**不依赖模型的、可复算的三件确定性事**，宁可窄，也不要"扩展出十条
查询、其中六条是猜的"：

1. **语义轴**：不是同义改写（那是白搜），而是**同一需求的三种表述形态**——
   宽化（去掉限定，先看宽面有没有资料）、精确短语（压掉同词不同义）、
   缩写（原文里已经给了英文缩写，单独打一遍能吃到英文库）。
2. **语言轴**：zh ↔ en 只走一份**人工维护的词典**（`glossary/term-pairs.json`），
   且**只有整条查询词的实词全部命中词典**才换语言；命中一半就明说未覆盖，绝不
   机翻——半中半英的查询词是最差的一档，两种语料都吃不到。
3. **来源驱动**：**只从已抓到的账本文本里抄**能唯一标识一份文件的东西（文号、
   标准号、DOI、arXiv 号、型号），按标识符精确检索原文。这条对应文献里讲
   grounded expansion 的核心好处：扩展词来自语料而非模型先验，所以不会幻觉。

## 一条硬规矩：扩展不许引入父查询里没有的主题词

扣分最狠的扩展不是"没扩出东西"，而是"扩到了别的主题上"——那条查询照样返回
结果，而且看起来有内容，报告于是拿别的话题的证据回答了这个问题。
所以每个变体都要过 `retains_topic()`：变体的主题锚必须**字面出现在父查询里**，
或与父查询字符三元组重合度够。过不了的变体不返回（不是标个 flag 就算了）。

CLI：
    python expand.py --question "储能电芯 循环寿命 数据"
    python expand.py --question "..." --ledger .research/ledger --json
    python expand.py --glossary glossary/term-pairs.json --check
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

SCRIPTS = Path(__file__).resolve().parent
SKILL = SCRIPTS.parent
DEFAULT_GLOSSARY = SKILL / "glossary" / "term-pairs.json"

SCHEMA_VERSION = 1
AXES = ("semantic", "language", "source")
AXIS_ZH = {"semantic": "语义轴", "language": "语言轴", "source": "来源轴"}

# 每条叶子最多出多少个变体。定 6 的理由：一个叶子已经按 facet 出 3~5 条，
# 再叠 6 条就把"扩展"变成"换一批查询重跑一遍"；而额度（叶子数×4）没变，
# 摊薄之后每个 facet 反而打得更少——扩展要的是补面，不是挤掉原有面。
MAX_VARIANTS = 6
# 主题锚重合度门槛：低于此值的变体一律丢弃（宁可少一条，不要跑题一条）。
TOPIC_ANCHOR_MIN = 0.30

CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")
CJK_RUN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+")
PAREN_RE = re.compile(r"[（(]([^）)]{1,24})[）)]")
YEAR_RE = re.compile(r"(?:19|20)\d{2}\s*年?")
QUOTE_CHARS = '"“”\'‘’'

# 宽化时要去掉的限定词：它们只在"判断"时有用，在"找资料"时最先收窄结果。
_BROADEN_WORDS = (
    "最新", "现状", "主要", "主流", "国内", "国外", "全球", "中国", "我国",
    "2024", "2025", "2026", "2027", "2028", "今年", "去年", "目前", "当前",
)
# 精确短语只在长查询上用：两三个词的短查询加引号等于原样再打一遍。
EXACT_MIN_TOKENS = 3
# 语言轴的"不算实词"清单：这些字翻了也不改变检索面向，留着会把一条本该发的
# 英文查询拦成 partial（"2026年"里的"年"就是这样，本版实测踩过）。
_NONCONTENT_CJK = ("年", "的", "与", "和", "及", "个", "些", "等", "中", "内", "上", "下")

# 能唯一标识一份文件的标识符。只收"抄下来还能再查到同一份"的形态，
# 抽到"2026"这种数字不算标识符（那不是文件名，是年份）。
IDENT_PATTERNS = (
    ("doc_no", re.compile(r"[\u4e00-\u9fff]{2,8}〔\d{4}〕\s*\d{1,4}\s*号")),
    ("standard", re.compile(
        r"(?:GB/T|GB|ISO|IEC|JJF|JB/T|DB\d{2}/T|SJ/T|YD/T)\s?\d{1,5}(?:\.\d{1,3})?"
        r"\s?[—\-–]\s?\d{4}")),
    ("doi", re.compile(r"10\.\d{4,9}/[^\s，。；、）)]{3,40}")),
    ("arxiv", re.compile(r"arXiv:\s?\d{4}\.\d{4,5}(?:v\d{1,2})?", re.I)),
    ("model", re.compile(r"(?<![A-Za-z0-9])[A-Z]{2,6}-?\d{2,5}[A-Z]{0,3}(?![A-Za-z0-9])")),
)
_IDENT_ZH = {
    "doc_no": "公文文号", "standard": "标准号", "doi": "DOI",
    "arxiv": "arXiv 号", "model": "型号/编号",
}


# ---------------------------------------------------------------------------
# 词典（语言轴的唯一依据）
# ---------------------------------------------------------------------------

class GlossaryError(ValueError):
    """词典不可用。宁可当场报错，也不要静默跳过语言轴。"""


def load_glossary(path: Optional[Path] = None) -> Dict[str, List[str]]:
    """读 zh → en 词表。文件缺失或结构不对时抛 GlossaryError。

    为什么要抛错而不是返回空表：返回空表会让语言轴"看起来跑过了、什么都没发现"，
    而那与"词典没配"是两件事——本仓反复出现的同一类错（没查成 ≠ 查了没有）。
    """
    p = Path(path) if path else DEFAULT_GLOSSARY
    if not p.exists():
        raise GlossaryError(f"词典不存在：{p}")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise GlossaryError(f"词典不是合法 JSON：{exc}") from exc
    pairs = data.get("pairs") if isinstance(data, dict) else None
    if not isinstance(pairs, dict) or not pairs:
        raise GlossaryError("词典缺少非空的 pairs 字段")
    out: Dict[str, List[str]] = {}
    for zh, ens in pairs.items():
        if not isinstance(zh, str) or not zh.strip():
            continue
        if isinstance(ens, str):
            ens = [ens]
        clean = [str(e).strip() for e in (ens or []) if str(e).strip()]
        if clean:
            out[zh.strip()] = clean
    if not out:
        raise GlossaryError("词典 pairs 里没有可用键值")
    return out


def glossary_check(path: Optional[Path] = None) -> Dict[str, Any]:
    """词典体检：键必须含汉字，值必须是英文/数字形态。"""
    try:
        pairs = load_glossary(path)
    except GlossaryError as exc:
        return {"ok": False, "error": str(exc), "n_pairs": 0}
    bad: List[str] = []
    for zh, ens in pairs.items():
        if not CJK_RE.search(zh):
            bad.append(f"键不含汉字：{zh}")
        for en in ens:
            if CJK_RE.search(en):
                bad.append(f"译名含中文：{zh} → {en}")
    return {"ok": not bad, "n_pairs": len(pairs), "problems": bad[:20],
            "path": str(path or DEFAULT_GLOSSARY)}


# ---------------------------------------------------------------------------
# 主题锚：扩展不许跑到别的主题上
# ---------------------------------------------------------------------------

def _anchor(text: str) -> str:
    """主题锚：小写、去标点与算子、去 facet 后缀词、压空格。

    只做归一，不做语义加工——这一步要能被两个人算出同一个字符串，
    否则"这条变体有没有跑题"就成了口径之争。
    """
    t = str(text or "").lower()
    for ch in QUOTE_CHARS + "：:，,。.;；、!！?？()（）[]【】":
        t = t.replace(ch, " ")
    for w in ("filetype:pdf", "site:", "原文", "报告", "占比", "排名", "数据",
              "原理", "机制", "评测", "方法论", "对比", "发布", "更新", "最新",
              "失败", "缺陷", "批评", "反例"):
        t = t.replace(w, " ")
    return " ".join(t.split())


# 三条轴的"主题不变"各自由什么保证。这是本模块最容易写错的一处：
# 语言轴换了语言、来源轴抄来的标识符本来就不在问题里，拿字面重合去卡它们，
# 结果是把整条轴全判成跑题（第一版就是这么写的，实测语言轴一条都出不来）。
AXIS_TOPIC_BASIS = {
    "semantic": "lexical",    # 字面：变体必须能在父查询里找到或高度重合
    "language": "glossary",   # 逐词：全部实词命中人工词典才换语言
    "source": "ledger",       # 出处：标识符抄自本次调查的账本文本
}


def variant_topic_ok(axis: str, parent: str, query: str) -> Dict[str, Any]:
    """按轴各自的保证判"这条变体还在不在讲同一件事"。"""
    basis = AXIS_TOPIC_BASIS.get(axis, "lexical")
    if basis == "lexical":
        return retains_topic(parent, query)
    if basis == "glossary":
        return {"ok": True, "overlap": 1.0,
                "why": "换语言：逐词对应由词典保证（全部实词命中才放行）"}
    return {"ok": True, "overlap": 1.0,
            "why": "抄自本次调查的账本文本，不是模型臆造的词"}


def _ngrams(text: str, n: int = 3) -> set:
    s = _anchor(text).replace(" ", "")
    if not s:
        return set()
    if len(s) <= n:
        return {s}
    return {s[i:i + n] for i in range(len(s) - n + 1)}


def retains_topic(parent: str, child: str) -> Dict[str, Any]:
    """变体是否还在讲父查询那件事。

    判定顺序（先严后宽，任何一条成立即保留）：
    1. **字面包含**：子查询去算子后整体出现在父查询里（含缩写那种"原文里给了"）。
    2. **字符三元组重合 ≥ TOPIC_ANCHOR_MIN**。
    都不成立 = 跑题，直接丢弃。这是"扩展"与"换题"之间唯一的分界线。
    """
    pa, ca = _anchor(parent), _anchor(child)
    if not ca:
        return {"ok": False, "why": "变体为空"}
    if ca in pa:
        return {"ok": True, "why": "变体在父查询里字面可见", "overlap": 1.0}
    a, b = _ngrams(parent), _ngrams(child)
    overlap = (len(a & b) / len(b)) if b else 0.0
    if overlap >= TOPIC_ANCHOR_MIN:
        return {"ok": True, "why": f"主题锚重合 {overlap:.2f}", "overlap": overlap}
    return {"ok": False, "why": f"主题锚重合仅 {overlap:.2f}，判跑题", "overlap": overlap}


# ---------------------------------------------------------------------------
# 语义轴：同一需求的三种表述形态
# ---------------------------------------------------------------------------

def _dedupe_key(query: str) -> str:
    """去重键：**保留引号与算子**，只压空白。

    不能用 `_anchor()` 当去重键——它会把引号剥掉，于是"整条加引号的精确短语"
    与父查询归一成同一个字符串，被当成重复丢掉（本版实测踩过：exact 变体
    在 CLI 里凭空消失）。主题锚管"跑没跑题"，去重键管"是不是同一条"，
    两个问题不能共用一个函数。
    """
    return " ".join(str(query or "").split()).lower()


def _unique(items: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen, out = set(), []
    for it in items:
        key = _dedupe_key(it.get("query", ""))
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(it)
    return out


def _semantic_all(query: str) -> tuple:
    """语义轴的候选与拦截记录。两个公开函数共用它，免得"报了扩出 3 条"与
    "实际拦了 2 条"来自两套口径（那正是本仓打过脸的错法）。"""
    q = " ".join(str(query or "").split())
    if not q:
        return [], []
    if not q:
        return []
    out: List[Dict[str, Any]] = []

    # 1) 宽化：去括号、去年份、去限定词。目的不是"再搜一遍"，而是
    #    "先确认这个面到底有没有资料"——限定词是收窄最快的部件。
    broad = PAREN_RE.sub(" ", q)
    broad = YEAR_RE.sub(" ", broad)
    for w in _BROADEN_WORDS:
        broad = broad.replace(w, " ")
    broad = " ".join(broad.split())
    if broad and _anchor(broad) != _anchor(q):
        out.append({"axis": "semantic", "variant": "broaden", "query": broad,
                    "why": "去掉年份/括号/限定词，先确认这个面有没有资料"})

    # 2) 精确短语：整条查询加引号，压掉同词不同义（"电池 寿命"那种词对词命中）。
    #    只对长查询做——短查询加引号等于原样再打一遍，白占额度。
    if len(q.split()) >= EXACT_MIN_TOKENS:
        out.append({"axis": "semantic", "variant": "exact",
                    "query": f'"{q}"',
                    "why": "整条加引号做精确短语，压掉同词不同义的命中"})

    # 3) 缩写：括号里已经给了英文缩写，就单独打一遍——中文站吃不到英文库。
    for m in PAREN_RE.finditer(q):
        inner = m.group(1).strip()
        if not inner or CJK_RE.search(inner):
            continue
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9/&\-\s.]{0,23}", inner):
            out.append({"axis": "semantic", "variant": "acronym", "query": inner,
                        "why": "原文已给出英文缩写，单独打一遍能吃到英文语料"})

    kept, dropped = [], []
    for it in out:
        verdict = retains_topic(q, it["query"])
        if verdict["ok"]:
            it["topic_overlap"] = round(float(verdict.get("overlap") or 0), 3)
            kept.append(it)
        else:
            dropped.append({"axis": "semantic", "query": it["query"],
                            "why": verdict["why"]})
    return _unique(kept), dropped


def semantic_variants(query: str) -> List[Dict[str, Any]]:
    """语义轴：宽化 / 精确短语 / 缩写。返回的每条都过了主题锚。"""
    return _semantic_all(query)[0]


def dropped_variants(query: str) -> List[Dict[str, Any]]:
    """被主题锚拦下的语义变体（供 CLI 说明"扩展了什么、拦了什么"）。

    单独暴露是为了让"拦了几条"能上屏：只报"扩出 3 条"会让人以为扩展很保守，
    实际可能是扩出 5 条拦掉 2 条。
    """
    return _semantic_all(query)[1]


# ---------------------------------------------------------------------------
# 语言轴：只走人工词典，命中一半就明说未覆盖
# ---------------------------------------------------------------------------

def translate_query(query: str, glossary: Optional[Dict[str, List[str]]] = None,
                    path: Optional[Path] = None) -> Dict[str, Any]:
    """把中文查询词换成英文。三态：ok / partial / unavailable。

    `partial`（还有中文没覆盖）与 `unavailable`（一个词都没覆盖）都**不进任务表**：
    半中半英的查询词在中英文两套语料里都是噪声。区别只在于给人看的说明不同——
    前者可以去补词典，后者得先确认主题在词典覆盖范围内。
    """
    q = " ".join(str(query or "").split())
    pairs = glossary if glossary is not None else load_glossary(path)
    if not q:
        return {"status": "unavailable", "query": "", "mapped": [], "unmapped": [],
                "why": "空查询"}
    if not CJK_RE.search(q):
        return {"status": "unavailable", "query": "", "mapped": [], "unmapped": [],
                "why": "查询词本来就不是中文，语言轴无需动作"}

    # 换语言前只去掉"不是内容词"的部件：括号注释不参与语义；年份**保留数字**
    # （时效类查询丢了年份就不是同一个问题了），只把"年"这个量词去掉。
    base = PAREN_RE.sub(" ", q).replace("年", " ")
    out, mapped = base, []
    # 长键先替：避免"储能"先命中把"储能电芯"吃掉。
    for zh in sorted(pairs, key=len, reverse=True):
        if zh in out:
            out = out.replace(zh, f" {pairs[zh][0]} ")
            mapped.append({"zh": zh, "en": pairs[zh][0]})
    # 残留中文里，功能字不算"没覆盖"（"的/年/与"这种翻不翻都一样）。
    left = sorted({run for run in CJK_RUN_RE.findall(out) if run not in _NONCONTENT_CJK})
    en_q = " ".join(out.split())
    if not mapped:
        return {"status": "unavailable", "query": "", "mapped": [],
                "unmapped": left,
                "why": f"词典未覆盖任何实词（残留：{'、'.join(left[:6])}），不猜测翻译"}
    if left:
        return {"status": "partial", "query": en_q, "mapped": mapped,
                "unmapped": left,
                "why": f"仍缺 {len(left)} 个中文词（{'、'.join(left[:6])}），"
                       f"半中半英不发任务"}
    return {"status": "ok", "query": en_q, "mapped": mapped, "unmapped": [],
            "why": f"全部实词命中词典（{len(mapped)} 个）"}


# ---------------------------------------------------------------------------
# 来源轴：只从已抓到的文本里抄标识符
# ---------------------------------------------------------------------------

# 文号前面常粘着"文号为/见/据/依据"这类引导词，正则会一并吃进来（实测：
# "文号为国办发〔2017〕47号" 抽成了"文号为国办发〔2017〕47号"）。这些词不是
# 发文机关代字，留着会让"按文号精确检索"搜到一句句子而不是一个文号。
_DOC_NO_NOISE = ("文号为", "文号", "编号为", "编号", "详见", "参见", "见", "据",
                 "依据", "按照", "根据", "印发", "发布", "文", "的", "为")


def _trim_doc_prefix(value: str) -> str:
    """把文号前面粘上的引导词剥掉，至少保留 2 个字的机关代字。"""
    head, sep, tail = value.partition("〔")
    if not sep:
        return value
    changed = True
    while changed:
        changed = False
        for noise in _DOC_NO_NOISE:
            if head.startswith(noise) and len(head) - len(noise) >= 2:
                head = head[len(noise):]
                changed = True
                break
    return head + sep + tail


def extract_identifiers(text: str) -> List[Dict[str, str]]:
    """从任意文本里抽可再检索的标识符。按出现顺序去重。"""
    t = str(text or "")
    out, seen = [], set()
    hits: List[tuple] = []
    for kind, pat in IDENT_PATTERNS:
        for m in pat.finditer(t):
            val = m.group(0).strip()
            if kind == "doc_no":
                val = _trim_doc_prefix(val)
            hits.append((m.start(), kind, val))
    for _, kind, val in sorted(hits):
        key = val.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append({"kind": kind, "kind_zh": _IDENT_ZH.get(kind, kind), "value": val})
    return out


def ledger_texts(ledger_dir: Path, limit: int = 200) -> List[str]:
    """取账本里能抄的东西：claim 正文、来源标题、来源正文头。"""
    from ledger import ResearchLedger       # 延迟导入：CLI --check 时不该付这份代价

    led = ResearchLedger(Path(ledger_dir))
    texts: List[str] = []
    for c in led.claims()[:limit]:
        if c.get("text"):
            texts.append(str(c["text"]))
    for s in led.sources()[:limit]:
        for key in ("title", "content_head"):
            if s.get(key):
                texts.append(str(s[key]))
    return texts


def source_variants(texts: Sequence[str], limit: int = 4) -> List[Dict[str, Any]]:
    """来源轴：把抄到的标识符变成"按标识符精确检索"的查询词。

    为什么值得单独一条轴：抓到一份二手的政策解读，正文里往往写着文号却没有原文；
    用文号再搜一次几乎一定命中一手文件。这比"再多搜几条形容词"有用得多。
    """
    out, seen = [], set()
    for text in texts:
        for ident in extract_identifiers(text):
            key = ident["value"].lower()
            if key in seen:
                continue
            seen.add(key)
            out.append({"axis": "source", "variant": "identifier",
                        "query": f'"{ident["value"]}"',
                        "ident_kind": ident["kind"],
                        "why": f"账本里已出现{ident['kind_zh']}，按标识符精确检索可"
                               f"直接落回一手文件"})
            if len(out) >= limit:
                return out
    return out


# ---------------------------------------------------------------------------
# 组合
# ---------------------------------------------------------------------------

def expand(question: str, ledger_dir: Optional[Path] = None,
           glossary: Optional[Dict[str, List[str]]] = None,
           glossary_path: Optional[Path] = None,
           max_total: int = MAX_VARIANTS,
           axes: Sequence[str] = AXES) -> Dict[str, Any]:
    """给一个子问题出扩展查询词，按语义 → 语言 → 来源的顺序取到上限。

    顺序不是随意的：语义轴的变体最便宜也最稳（就是同一句话换个形态），
    语言轴要词典命中，来源轴要账本里真有标识符。额度紧张时先保稳的。
    """
    q = " ".join(str(question or "").split())
    payload: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION, "question": q,
        "variants": [], "skipped": [], "axes_used": [],
    }
    if not q:
        payload["skipped"].append({"axis": "*", "why": "空问题"})
        return payload

    cands: List[Dict[str, Any]] = []
    if "semantic" in axes:
        sem = semantic_variants(q)
        cands.extend(sem)
        payload["skipped"].extend(
            {"axis": "semantic", **d} for d in dropped_variants(q))
        if not sem:
            payload["skipped"].append(
                {"axis": "semantic", "why": "没有能通过主题锚的变体（短查询本就无需扩展）"})

    if "language" in axes:
        try:
            lang = translate_query(q, glossary=glossary, path=glossary_path)
        except GlossaryError as exc:
            lang = {"status": "unavailable", "query": "", "mapped": [],
                    "unmapped": [], "why": f"词典不可用：{exc}"}
        payload["language"] = lang
        if lang["status"] == "ok":
            cands.append({"axis": "language", "variant": "translate",
                          "query": lang["query"],
                          "why": f"语言轴：全部实词命中词典（{len(lang['mapped'])} 个）"})
        else:
            payload["skipped"].append({"axis": "language", "why": lang["why"]})

    if "source" in axes:
        if ledger_dir is None:
            payload["skipped"].append(
                {"axis": "source", "why": "未提供账本目录，来源轴无从取材"})
        else:
            try:
                src = source_variants(ledger_texts(Path(ledger_dir)))
            except Exception as exc:  # 账本坏了不该拖垮扩展
                src = []
                payload["skipped"].append(
                    {"axis": "source", "why": f"读账本失败：{type(exc).__name__}: {exc}"})
            if src:
                cands.extend(src)
            else:
                payload["skipped"].append(
                    {"axis": "source", "why": "账本里没有可抄的标识符（文号/标准号/DOI/型号）"})

    kept: List[Dict[str, Any]] = []
    parents = {_dedupe_key(q)}
    for cand in cands:
        key = _dedupe_key(cand["query"])
        if not key or key in parents:
            continue
        # 主题闸按轴分开判（见 AXIS_TOPIC_BASIS）：只有语义轴是字面比对，
        # 语言轴与来源轴各有等价凭据，拿字面重合去卡它们会整轴清零。
        verdict = variant_topic_ok(cand["axis"], q, cand["query"])
        if not verdict["ok"]:
            payload["skipped"].append({"axis": cand["axis"], "query": cand["query"],
                                       "why": verdict["why"]})
            continue
        cad = dict(cand)
        cad["topic_overlap"] = round(float(verdict.get("overlap") or 0), 3)
        kept.append(cad)
        parents.add(key)
        if len(kept) >= max_total:
            break
    payload["variants"] = kept
    payload["axes_used"] = sorted({v["axis"] for v in kept},
                                  key=lambda a: AXES.index(a) if a in AXES else 9)
    return payload


def expand_leaves(leaves: Sequence[Dict[str, Any]],
                  ledger_dir: Optional[Path] = None,
                  max_total: int = MAX_VARIANTS) -> List[Dict[str, Any]]:
    """批量：`leaves` 形如 [{'leaf_id': 'L1', 'question': '...'}, ...]。"""
    out = []
    for leaf in leaves:
        one = expand(leaf.get("question", ""), ledger_dir=ledger_dir,
                     max_total=max_total)
        one["leaf_id"] = str(leaf.get("leaf_id", ""))
        out.append(one)
    return out


def render_md(payload: Dict[str, Any]) -> str:
    rows = [f"### {payload.get('leaf_id', '')} {payload.get('question', '')}".strip()]
    if not payload.get("variants"):
        rows.append("- （本叶子没有可用的扩展查询，原因见下）")
    for v in payload.get("variants", []):
        rows.append(f"- `{v['query']}`（{AXIS_ZH.get(v['axis'], v['axis'])}/{v['variant']}"
                    f"，主题重合 {v.get('topic_overlap')}）：{v['why']}")
    skipped = payload.get("skipped") or []
    if skipped:
        rows.append("- 未生成：" + "；".join(
            f"{AXIS_ZH.get(s['axis'], s.get('axis', ''))} {s.get('why', '')}"
            for s in skipped[:6]))
    return "\n".join(rows)


def _main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="查询扩展三轴：语义 / 语言 / 来源（确定性，不依赖模型）")
    ap.add_argument("--question", default="", help="子问题文本")
    ap.add_argument("--ledger", default="", help="账本目录（来源轴取材）")
    ap.add_argument("--glossary", default="", help="zh→en 词典路径")
    ap.add_argument("--axes", default=",".join(AXES),
                    help="启用的轴，逗号分隔（默认三轴全开）")
    ap.add_argument("--max", type=int, default=MAX_VARIANTS, help="最多几条变体")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--check", action="store_true", help="只体检词典")
    args = ap.parse_args(argv)

    gpath = Path(args.glossary) if args.glossary else None
    if args.check:
        rep = glossary_check(gpath)
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0 if rep.get("ok") else 1
    if not args.question.strip():
        ap.error("需要 --question（或用 --check 体检词典）")

    axes = tuple(a.strip() for a in args.axes.split(",") if a.strip()) or AXES
    bad = [a for a in axes if a not in AXES]
    if bad:
        ap.error(f"未知轴：{bad}（可选：{', '.join(AXES)}）")
    payload = expand(args.question, ledger_dir=Path(args.ledger) if args.ledger else None,
                     glossary_path=gpath, max_total=max(1, args.max), axes=axes)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(render_md(payload))
    return 0


if __name__ == "__main__":
    sys.exit(_main())
