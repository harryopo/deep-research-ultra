"""evidence_grade.py — 一条 claim 的证据够不够（三色），以及"缺什么"（v6.143.0）

## 为什么需要它

v6.140 已经能判"这堆来源到底是几个根源"，但那只回答了**来源侧的独立性**，没回答
**证据侧够不够**。两者不是一回事：

    一份政策原文（1 个根源）       → 对"政策规定了什么"已经足够
    十篇解读（1 个根源，全是 commentary）→ 对"行业普遍如此"仍然不够

旧账本里 `status='verified'` 是布尔——它把上面两种情形抹成同一个"已验证"。
v6.140 的交接里写明这件事得等 claim 级断言类型，本版补上：**先问这是什么断言，
再问这类断言需要多少证据**。

四档判据（`docs/plans/2026-12-14-方案定稿-v2-采纳与否决.md` §3.2）：

| 标签 | 什么时候给 | 三色 |
|---|---|---|
| `PRIMARY_CONFIRMED`  | 一手文件即可成立的断言（政策规定/财报披露/标准条文），且有 origin 级来源、时效非废止 | 绿 |
| `CROSS_CORROBORATED` | 需要 ≥2 个独立证据根源的断言，且 ≥2 个根源有独立性依据（confirmed；v6.158.12 起，只按出版者推定的不算） | 绿 |
| `SINGLE_SOURCE`      | 只有 1 个独立根源；或 ≥2 个根源里有的只按出版者推定（独立性未确认） | 黄 |
| `CONFLICTED`         | 账本里这条 claim 处于 conflict（冲突未裁决） | 红 |

外加一档本仓认为必须有的：`UNSUPPORTED`（0 条来源）**判红**。方案原文没列它，
但"没有来源的 claim"被归进 `SINGLE_SOURCE` 会把"我什么都没有"说成"我有一份但弱"——
那是把最坏情况伪装成次坏情况，与"没查过 ≠ 查过了没问题"同一条纪律相悖。

## 三色为什么不是四色

四档标签是给人看的精确判据，三色是给报告顶栏与门禁看的聚合口径：**绿=可以引用
支撑结论，黄=可引用但必须标"单一来源"，红=不能用（补证据或降级）**。两种口径同一
份数据算出来，不允许各算一套。

## 只判"够不够"，不判"对不对"

这里不看正文有没有把相关写成因果（那是 `support_report` 的 L3 诊断），也不看数字
对不对（那是 `validate_report` 的 L2 硬门）。判据分开写，出错时才知道该修哪一层。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

SCHEMA_VERSION = 1

# 断言类型。刻意只有五个——每多一个都要有对应的"需要多少证据"规则，
# 没有规则的类型等于没标注。（枚举而不是自由文本：自由文本会被写成
# "policy"/"政策"/"法规"三种拼法，然后判据全部落空。）
CLAIM_TYPES = ('policy_rule', 'disclosure', 'standard_clause', 'measurement', 'general')
DEFAULT_CLAIM_TYPE = 'general'

# 一手文件即可成立的断言类型。判据不是"它很重要"，而是"原始文件本身就是
# 权威载体"：政策规定看文号原文，财报看披露原文，标准看条文原文——
# 这三类的第二份来源通常是解读，多一份解读不增加任何确定性。
PRIMARY_TYPES = ('policy_rule', 'disclosure', 'standard_clause')

GRADES = ('PRIMARY_CONFIRMED', 'CROSS_CORROBORATED', 'SINGLE_SOURCE',
          'CONFLICTED', 'UNSUPPORTED')
COLOR = {
    'PRIMARY_CONFIRMED': 'green',
    'CROSS_CORROBORATED': 'green',
    'SINGLE_SOURCE': 'yellow',
    'CONFLICTED': 'red',
    'UNSUPPORTED': 'red',
}
GRADE_ZH = {
    'PRIMARY_CONFIRMED': '一手确认',
    'CROSS_CORROBORATED': '交叉印证',
    'SINGLE_SOURCE': '单一来源',
    'CONFLICTED': '冲突未裁决',
    'UNSUPPORTED': '无来源',
}

# "缺什么证据"的枚举。报告顶栏要能一句话说清补什么，而不是让人去读账本。
MISSING = ('need_primary', 'need_second_root', 'need_arbitration', 'need_effectiveness',
           'independence_unknown', 'support_unverified', 'complementary_only',
           'no_independent_pair')
MISSING_ZH = {
    'need_primary': '缺一手来源（政策/财报/标准类结论必须落到原文）',
    'need_second_root': '缺第二个独立证据根源（同一原文的解读/转载不算）',
    'need_arbitration': '缺冲突裁决（两条结论方向相反，需第三方或一手文件定夺）',
    'need_effectiveness': '缺时效核验（政策/标准类必须核到发布或施行日期）',
    'independence_unknown': '独立性未确认（多个根源里有的只按出版者推定——'
                            '不同域名/不同措辞不等于独立证据，不能算交叉印证）',
    'support_unverified': '缺 quote→span 的逐字支持记录（support）：多源独立了，但还没有'
                          '任何来源锚定逐字支持这条结论的原文段（add-support 登记）',
    'complementary_only': '多源各自锚定的是 claim 的不同子句（互补证据）——不是对同一事实的'
                          '相互印证；应拆成原子事实各自判（外部评审 Q5 的另一类假绿）',
    'no_independent_pair': '没有一对「独立性有依据」的支持来源（四态逐对判定）：'
                           '同源 / 派生依赖 / 无法判定（UNKNOWN）都不能算交叉印证',
}

# 一手文件即可成立的类型，出现这些来源角色才认"一手"。
# `origin` 是 provenance 的判词；`syndicated` 只证明"这份文件确实流传"，
# 不是第二份独立证据，也不能单独把 policy_rule 抬成 PRIMARY_CONFIRMED。
PRIMARY_ROLES = ('origin',)

DEAD_STATUSES = ('repealed', 'superseded')


def tier_b_rechecked(claim: Dict[str, Any]) -> bool:
    """档 B 豁免的唯一判据（v6.161.0）：验证层级 B 且带真实反查方法。

    `verify_primary()` 写 `evidence_tier='B'` 与 `verify_method=<method>`；缺 method
    只是自称档 B，不能算反查过。发布门（`validate_report._weak_verified_ids`）
    与三色分级（`grade_claim`）共用本函数，避免一边豁免一边判黄。
    """
    return (str(claim.get('status') or '') == 'verified'
            and str(claim.get('evidence_tier') or '') == 'B'
            and bool(str(claim.get('verify_method') or '').strip()))


def normalize_claim_type(value: Any) -> str:
    """空/未知一律归 general。

    不抛错是刻意的：老账本没有这个字段，读回来必须还能判级
    （判成 general 会让"没有一手源的政策类断言"落进黄档，是保守方向）。
    """
    v = str(value or '').strip()
    return v if v in CLAIM_TYPES else DEFAULT_CLAIM_TYPE


def _group_sources(sources: Sequence[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    out: Dict[str, List[Dict[str, Any]]] = {}
    for s in sources:
        cid = str(s.get('claim_id') or '')
        if cid:
            out.setdefault(cid, []).append(s)
    return out


def _roots_stats(srcs: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """走 `provenance.independence_verdict`（v6.158.13）——与 validate_report 共用同一把尺。

    基准（`bench_metrics`）与校验器也走它——三处给出同一答案，才谈得上"可解释"。
    """
    try:
        from provenance import independence_verdict
    except Exception:                                   # pragma: no cover
        return {'roots': 0, 'confirmed_roots': 0, 'assumed_roots': 0,
                'derivative_roots': 0, 'sufficient': False}
    return independence_verdict(list(srcs), need=2)


def _anchored_urls(supports: Sequence[Dict[str, Any]]) -> set:
    """有「逐字支持」锚定的来源 URL（v6.158.16）。

    support 记录（claim→source→quote→span）里 `quote_verified=True` 的才算——
    quote 在 raw 原文里逐字找得到、span 落在冻结文本上。quote_verified=False 的
    只是登记了「想支持」，不是支持。
    """
    out = set()
    for sp in supports or []:
        if not isinstance(sp, dict):
            continue
        if not sp.get('quote_verified'):
            continue
        url = str(sp.get('source_url') or sp.get('url') or '').strip()
        if url:
            out.add(url)
    return out


def _claim_clauses(text: str) -> List[str]:
    """把 claim 拆成「原子事实片段」（按标点分句，去掉『』/「」引号标记）（v6.158.17）。

    外部评审 Q5：「符合申报条件的企业可以获得最高 500 万元补助，申报截止日期为 6 月 30 日」
    是两条原子事实（金额 + 截止日）——来源 A 证金额、来源 B 证截止日，是互补不是互证。
    切得糙一些没关系：这里只用来判「两份 support 锚的是不是同一条子句」。
    """
    t = re.sub(r'[『』「」“”"]', '', str(text or ''))
    parts = [p.strip() for p in re.split(r'[，,；;。！？!?\n]+', t) if len(p.strip()) >= 4]
    if parts:
        return parts
    return [t.strip()] if t.strip() else []


def _bigrams(s: str) -> set:
    s = re.sub(r'\s+', '', str(s or ''))
    return {s[i:i + 2] for i in range(len(s) - 1)} if len(s) > 1 else set()


def _support_clause_index(quote: str, clauses: Sequence[str]) -> Optional[int]:
    """support 的 quote 最像 claim 的哪一条原子片段（None = 看不出来，不当互补证据）。

    相似度用字符二元组重叠系数（`|q∩c| / min(|q|,|c|)`）：短的引文整段落在长子句里
    也能得高分，不用被长度差惩罚。
    """
    q = _bigrams(quote)
    if not q or not clauses:
        return None
    best_i, best = None, 0.0
    for i, c in enumerate(clauses):
        cg = _bigrams(c)
        if not cg:
            continue
        score = len(q & cg) / max(1, min(len(q), len(cg)))
        if score > best:
            best_i, best = i, score
    return best_i if best >= 0.15 else None


def _complementary_only(claim_text: str, supports: Sequence[Dict[str, Any]],
                        anchored: set) -> bool:
    """多源 support 是不是「各锚各的子句」（互补，不是对同一事实的互证）。（v6.158.17）

    只在 claim 能切成 ≥2 条原子片段时才有意义；单句 claim → False（不改变旧判）。
    判据：任意两条（不同来源）的 verified support，只要有一条 atomic 片段归属相同
    （或任一方归属不清）就算同事实互证；全都对不上 → 互补 → True。
    """
    clauses = _claim_clauses(claim_text)
    if len(clauses) < 2:
        return False
    picks = []
    for sp in supports or []:
        if not isinstance(sp, dict) or not sp.get('quote_verified'):
            continue
        url = str(sp.get('source_url') or sp.get('url') or '').strip()
        if url not in anchored:
            continue
        picks.append((url, _support_clause_index(str(sp.get('quote') or ''), clauses)))
    if len(picks) < 2:
        return False
    for i in range(len(picks)):
        for j in range(i + 1, len(picks)):
            ui, ci = picks[i]
            uj, cj = picks[j]
            if ui == uj:
                continue
            if ci is None or cj is None or ci == cj:
                return False        # 有同一子句的互证（或归属不清不否定）
    return True


def has_independent_pair(claim: Dict[str, Any],
                         srcs: Sequence[Dict[str, Any]],
                         supports: Optional[Sequence[Dict[str, Any]]] = None
                         ) -> Dict[str, Any]:
    """该 claim 是否存在一对「独立性有依据」的支持材料（v6.158.18，外部评审 §7.2）。

    对应外部评审给的伪代码：
        eligible = supports_claim(...) and traceable(...) 的 sources
        for a, b in combinations(eligible, 2):
            if assess_dependency(claim, a, b) == "INDEPENDENT_SUPPORTED": return True

    - `supports` 给了 → eligible 只取有 quote_verified=True support 锚定的来源；
      没给（None）→ eligible = 全部 sources。
    - 逐对走 `provenance.dependency_relation`（四态之一）；只有
      `INDEPENDENT_SUPPORTED` 才算独立证据对（SHARED_ORIGIN / LIKELY_DEPENDENT /
      UNKNOWN 都不算）。
    返回 `{'found': bool, 'pair': [url_a, url_b] | None, 'relation': str}`。
    """
    if supports is not None:
        anchored = _anchored_urls(supports)
        eligible = [s for s in srcs
                    if str(s.get('url') or '').strip() in anchored]
    else:
        eligible = list(srcs)
    try:
        from provenance import dependency_relation
    except Exception:                                   # pragma: no cover
        return {'found': False, 'pair': None, 'relation': 'UNKNOWN'}
    for i in range(len(eligible)):
        for j in range(i + 1, len(eligible)):
            rel = dependency_relation(eligible[i], eligible[j])
            if rel == 'INDEPENDENT_SUPPORTED':
                return {'found': True,
                        'pair': [str(eligible[i].get('url') or ''),
                                 str(eligible[j].get('url') or '')],
                        'relation': rel}
    return {'found': False, 'pair': None, 'relation': 'UNKNOWN'}


def grade_claim(claim: Dict[str, Any],
                srcs: Sequence[Dict[str, Any]],
                supports: Optional[Sequence[Dict[str, Any]]] = None
                ) -> Dict[str, Any]:
    """单条 claim 的证据分级。返回 {grade, color, roots, primary, missing, why}。

    v6.158.16：`supports` 给了（不是 None）就是「support 感知」模式：要给
    CROSS_CORROBORATED 绿，除了 confirmed 根源 ≥2，还要求其中 ≥2 个有
    `quote_verified=True` 的 support 锚定（「分别支持该事实」要有逐字原文段）。
    没给（None）→ 与旧行为一字不差（老测试/老调用不被误伤）。
    """
    cid = str(claim.get('id') or '')
    ctype = normalize_claim_type(claim.get('claim_type'))
    status = str(claim.get('status') or 'pending')
    missing: List[str] = []

    if status == 'conflict':
        return {'claim_id': cid, 'claim_type': ctype, 'grade': 'CONFLICTED',
                'color': COLOR['CONFLICTED'], 'roots': 0, 'primary': False,
                'missing': ['need_arbitration'],
                'why': '账本里这条结论标着 conflict（两条来源方向相反且未裁决）'}

    if not srcs:
        return {'claim_id': cid, 'claim_type': ctype, 'grade': 'UNSUPPORTED',
                'color': COLOR['UNSUPPORTED'], 'roots': 0, 'primary': False,
                'missing': ['need_primary' if ctype in PRIMARY_TYPES
                            else 'need_second_root'],
                'why': '这条 claim 没有任何来源——"零来源"不是"单一来源"，判红'}

    stats = _roots_stats(srcs)
    roots = int(stats.get('roots') or 0)
    confirmed = int(stats.get('confirmed_roots') or 0)
    roles = [str(s.get('source_role') or '') for s in srcs]
    has_primary = any(r in PRIMARY_ROLES for r in roles)
    dead = [s for s in srcs
            if str(s.get('effective_status') or '') in DEAD_STATUSES]
    # 政策/财报/标准类的"有原文"还不够——原文是哪一版、现在还有效吗。
    # 这一条与 v6.140 的时效门同口径（`unknown` 不等于"现行"）。
    primary_needs_dating = (
        ctype in PRIMARY_TYPES
        and all(str(s.get('effective_status') or 'unknown') in ('', 'unknown')
                and not s.get('published_at') for s in srcs))

    if dead:
        # 已废止/被取代的来源撑不起"现行"结论。这里不给第四档新标签，
        # 而是落进黄档并点名时效：结论本身可能成立，但表述必须改成"历史上曾如此"。
        return {'claim_id': cid, 'claim_type': ctype, 'grade': 'SINGLE_SOURCE',
                'color': COLOR['SINGLE_SOURCE'], 'roots': roots,
                'primary': has_primary,
                'missing': ['need_effectiveness'],
                'why': (f'引用的来源已废止/被取代'
                        f'（{dead[0].get("effective_status")}）——'
                        f'不能当作现行规定引用')}

    if tier_b_rechecked(claim):
        # 档 B（一手制品 + Lead 反查记录）的对象就是那一个制品，要求第二个注册域
        # 交叉验证属于判据错配。发布门原本已豁免；这里补上同一豁免，使三色分级与
        # 发布门口径一致（v6.161.0）。仍须有来源，零来源在前面已判红。
        return {'claim_id': cid, 'claim_type': ctype, 'grade': 'PRIMARY_CONFIRMED',
                'color': COLOR['PRIMARY_CONFIRMED'], 'roots': roots,
                'primary': True, 'missing': missing,
                'why': (f'档 B：一手制品已有 Lead 反查记录'
                        f'（method={str(claim.get("verify_method") or "").strip()}）——'
                        '归属型断言不要求第二个独立注册域')}

    if ctype in PRIMARY_TYPES and has_primary:
        if primary_needs_dating:
            missing.append('need_effectiveness')
        return {'claim_id': cid, 'claim_type': ctype, 'grade': 'PRIMARY_CONFIRMED',
                'color': COLOR['PRIMARY_CONFIRMED'], 'roots': roots,
                'primary': True, 'missing': missing,
                'why': ('一手文件即可成立的断言，且有 origin 级来源'
                        + ('；但还没核到发布/施行日期' if primary_needs_dating else ''))}

    if roots >= 2 and confirmed >= 2:
        if supports is not None:
            # v6.158.16：support 感知模式——「至少两份分别支持该事实」要有逐字锚定：
            # ≥2 个 confirmed 根源的来源各自带一条 quote_verified=True 的 support。
            anchored = _anchored_urls(supports)
            anchored_srcs = [s for s in srcs
                             if str(s.get('url') or '').strip() in anchored]
            anchored_confirmed = int(
                _roots_stats(anchored_srcs).get('confirmed_roots') or 0) \
                if anchored_srcs else 0
            if anchored_confirmed < 2:
                missing.append('support_unverified')
                return {'claim_id': cid, 'claim_type': ctype, 'grade': 'SINGLE_SOURCE',
                        'color': COLOR['SINGLE_SOURCE'], 'roots': roots,
                        'primary': has_primary, 'missing': missing,
                        'why': (f'{roots} 个 confirmed 根源里只有 {anchored_confirmed} 个有'
                                '逐字支持记录（support，quote_verified=True）——'
                                '「分别支持该事实」还没锚定到原文段，不能算交叉印证')}
            if _complementary_only(str(claim.get('text') or ''), supports, anchored):
                # v6.158.17：多源各自锚定的是 claim 的不同子句（互补证据）——
                # 「来源 A 证金额、来源 B 证截止日」不是对同一事实的交叉印证。
                missing.append('complementary_only')
                return {'claim_id': cid, 'claim_type': ctype, 'grade': 'SINGLE_SOURCE',
                        'color': COLOR['SINGLE_SOURCE'], 'roots': roots,
                        'primary': has_primary, 'missing': missing,
                        'why': ('多源 support 各自锚定的是 claim 的不同子句（互补）——'
                                '不是对同一事实的相互印证，不能算交叉印证')}
        # v6.158.21：四态接进判定路径——confirmed 根源 ≥2 还不够，要存在一对
        # 「独立性有依据」的支持来源（dependency_relation == INDEPENDENT_SUPPORTED）。
        # 同源 / 派生依赖（解读、聚合）/ 无法判定（UNKNOWN）都不能算交叉印证。
        pair = has_independent_pair(claim, srcs, supports=supports)
        if not pair.get('found'):
            missing.append('no_independent_pair')
            return {'claim_id': cid, 'claim_type': ctype, 'grade': 'SINGLE_SOURCE',
                    'color': COLOR['SINGLE_SOURCE'], 'roots': roots,
                    'primary': has_primary, 'missing': missing,
                    'why': (f'有 {confirmed} 个 confirmed 根源，但逐对四态判定里'
                            '没有任何一对达到 INDEPENDENT_SUPPORTED——'
                            '同源 / 派生依赖 / 无法判定都不能算交叉印证')}
        return {'claim_id': cid, 'claim_type': ctype, 'grade': 'CROSS_CORROBORATED',
                'color': COLOR['CROSS_CORROBORATED'], 'roots': roots,
                'primary': has_primary, 'missing': missing,
                'why': f'{roots} 个独立证据根源互相印证'}

    if roots >= 2:
        # v6.158.12（外部评审 P0-2）：光看 roots≥2 就升绿是错的——其中可能有
        # 只按出版者推出来的根源（publisher_only / assumed）。不同域名、不同措辞
        # 只是弱信号，不等于独立证据；要给「交叉印证」绿，必须是 confirmed 根源 ≥2。
        missing.append('independence_unknown')
        if ctype in PRIMARY_TYPES:
            missing.append('need_primary')
            if primary_needs_dating:
                missing.append('need_effectiveness')
        return {'claim_id': cid, 'claim_type': ctype, 'grade': 'SINGLE_SOURCE',
                'color': COLOR['SINGLE_SOURCE'], 'roots': roots,
                'primary': has_primary, 'missing': missing,
                'why': (f'有 {roots} 个根源，但其中 {roots - confirmed} 个只按出版者推定'
                        '（不同域名/不同措辞不等于独立证据）——独立性未确认，'
                        '还不能算交叉印证')}

    # 走到这里：≤1 个独立根源
    if ctype in PRIMARY_TYPES:
        missing.append('need_primary')
        if primary_needs_dating:
            missing.append('need_effectiveness')
        why = ('政策/财报/标准类断言，手上却没有一手来源——'
               '解读再多也只是同一份原文的回声')
    else:
        missing.append('need_second_root')
        why = ('这类断言至少要 2 个独立证据根源，现在只有 '
               f'{roots} 个' if roots else
               '来源全都源自同一份原文（解读/转载不算独立证据）')
    return {'claim_id': cid, 'claim_type': ctype, 'grade': 'SINGLE_SOURCE',
            'color': COLOR['SINGLE_SOURCE'], 'roots': roots,
            'primary': has_primary, 'missing': missing, 'why': why}


def grade_all(claims: Iterable[Dict[str, Any]],
              sources: Iterable[Dict[str, Any]],
              supports: Optional[Iterable[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """全账本分级。产出结构同时给三处用：报告顶栏、`--support-report`、基准。

    v6.158.16：`supports` 给了（不是 None）→ 逐 claim 传进 grade_claim 的 support
    感知模式（按 claim_id 归组）；没给 → 与旧行为一字不差。
    """
    claims = list(claims)
    by_claim = _group_sources(list(sources))
    sup_by_claim: Dict[str, List[Dict[str, Any]]] = {}
    if supports is not None:
        for sp in supports:
            if isinstance(sp, dict):
                cid = str(sp.get('claim_id') or '')
                if cid:
                    sup_by_claim.setdefault(cid, []).append(sp)
    rows = []
    for c in claims:
        cs = (sup_by_claim.get(str(c.get('id') or ''), [])
              if supports is not None else None)
        row = grade_claim(c, by_claim.get(str(c.get('id') or ''), []), supports=cs)
        row['text'] = str(c.get('text') or '')[:120]
        row['status'] = str(c.get('status') or '')
        rows.append(row)

    counts = {g: 0 for g in GRADES}
    colors = {'green': 0, 'yellow': 0, 'red': 0}
    missing: Dict[str, int] = {m: 0 for m in MISSING}
    for r in rows:
        counts[r['grade']] += 1
        colors[r['color']] += 1
        for m in r['missing']:
            missing[m] = missing.get(m, 0) + 1
    return {
        'schema_version': SCHEMA_VERSION,
        'claims': rows,
        'counts': counts,
        'colors': colors,
        'missing': {k: v for k, v in missing.items() if v},
        'usable': colors['green'] + colors['yellow'],   # 可引用（黄须标注单源）
        'blocked': colors['red'],
    }


def missing_lines(payload: Dict[str, Any], limit: int = 3) -> List[str]:
    """"缺什么证据"的人话清单。空列表 = 没有已知缺口（不是"证据充分"的证明）。"""
    out: List[str] = []
    by_missing: Dict[str, List[str]] = {}
    for row in payload.get('claims', []):
        for m in row.get('missing', []):
            by_missing.setdefault(m, []).append(row.get('claim_id', ''))
    for m in MISSING:
        ids = by_missing.get(m)
        if not ids:
            continue
        out.append(f'{MISSING_ZH[m]}：{len(ids)} 条'
                   + (f'（{", ".join(ids[:limit])}）' if ids[:1] != [''] else ''))
    return out


def headline(payload: Dict[str, Any]) -> str:
    """一句话口径。刻意不说"证据充分"——只报数得出来的东西。"""
    c = payload.get('colors', {})
    return (f'证据三色：绿 {c.get("green", 0)} / 黄 {c.get("yellow", 0)}'
            f' / 红 {c.get("red", 0)}（共 {len(payload.get("claims", []))} 条 claim）')


# ---------------------------------------------------------------------------
# CLI：单独跑一遍账本分级（离线、不联网）
# ---------------------------------------------------------------------------

def _load_ledger_dir(path: str):
    from ledger import ResearchLedger
    led = ResearchLedger(path)
    return led.claims(), led.sources(), led.supports()


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description='账本证据三色分级（离线，不联网）')
    ap.add_argument('--ledger', required=True, help='账本目录（含 ledger.jsonl）')
    ap.add_argument('--json', default='', help='把完整分级写到这个路径')
    args = ap.parse_args(argv)

    try:
        claims, sources, supports = _load_ledger_dir(args.ledger)
    except Exception as e:
        print(f'账本读取失败: {e}', file=sys.stderr)
        return 2
    payload = grade_all(claims, sources, supports=supports)
    print(headline(payload))
    for row in payload['claims']:
        mark = {'green': '[OK]', 'yellow': '[WARN]', 'red': '[HIGH]'}[row['color']]
        print(f'  {mark} {row["claim_id"]} [{GRADE_ZH[row["grade"]]}] '
              f'根源 {row["roots"]} · {row["text"][:50]}')
    for line in missing_lines(payload):
        print(f'  · {line}')
    if args.json:
        Path(args.json).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
        print(f'已写入 {args.json}')
    return 0


if __name__ == '__main__':
    try:
        from console import force_utf8
        force_utf8()
    except Exception:
        pass
    sys.exit(main())
