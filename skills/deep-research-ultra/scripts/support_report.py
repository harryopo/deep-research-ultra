"""support_report.py — 交付前的证据诊断（v6.143.0，L3）

## 它回答的问题

`validate_report` 回答"这份报告能不能发"（硬门）。它不回答三个更要紧的问题：

1. **每条结论的底子有多硬**——三色（绿/黄/红），黄的要标"单一来源"才能引用；
2. **还缺什么证据**——缺一手源、缺第二个独立根源、缺冲突裁决、缺时效核验；
3. **正文有没有超出它引用的证据**——数字错位（L2，已有硬门）、定性越界、因果越界。

第 3 条里只有"数字错位"和"因果越界且来源明文否认"能确定性判；其余是**提示**。
所以本工具**永远 exit 0**：它不是门，是把"我缺什么"写成人话交给 Lead 与用户。
把诊断做成门禁的后果是可预测的——误报一多，人就开始忽略它，等于把唯一的语义
护栏关掉（这条在 `claim_support.py` 的闸 4 里已经用一次实测代价换来过）。

## 与其它脚本的边界

| 脚本 | 判什么 | 是门吗 |
|---|---|---|
| `validate_report` | 结构/引用/时效/数字/因果越界/独立来源 | 是 |
| `evidence_grade` | 每条 claim 的证据够不够（三色） | 否（判据供他人调用） |
| `claim_support` | 作者手写段的数字与定性高危形态 | 否 |
| **本脚本** | 把上面三处合成一份可读诊断 | 否 |

用法：
    python support_report.py --ledger .research/<s>/ledger [--report 报告.md] [--out 诊断.md]
    python support_report.py --ledger ... --json 诊断.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

SCHEMA_VERSION = 1
_MARK = {'green': '[OK]', 'yellow': '[WARN]', 'red': '[HIGH]'}


def _grade_payload(ledger_dir: str) -> Dict[str, Any]:
    from ledger import ResearchLedger
    import evidence_grade
    led = ResearchLedger(ledger_dir)
    # v6.158.16：support 记录（claim→source→quote→span）进分级——「分别支持该事实」
    # 要看有没有 quote_verified=True 的逐字锚定（老账本没有 support → 全是空表）
    return evidence_grade.grade_all(led.claims(), led.sources(),
                                    supports=led.supports())


def _claim_diagnostics(report_path: Optional[str], ledger_dir: str) -> Dict[str, Any]:
    """作者手写段的数字/定性诊断。没有报告时返回空壳（不假装查过）。"""
    if not report_path:
        return {'checked': False, 'numbers_checked': 0, 'findings': []}
    path = Path(report_path)
    if not path.exists():
        return {'checked': False, 'numbers_checked': 0,
                'findings': [], 'error': f'报告不存在: {path}'}
    import claim_support
    claims, url_to_claims = claim_support._load_ledger(ledger_dir)
    md = path.read_text(encoding='utf-8', errors='ignore')
    reg = claim_support._registry_map(md, url_to_claims)
    # v6.168：把账本 URL 映射传下去，命中账本的内联 markdown 链接也算引用、进对照池
    checked, findings = claim_support.check(md, claims, reg,
                                            url_to_claims=url_to_claims)
    return {'checked': True, 'numbers_checked': checked, 'findings': findings}


_UNCITED_NUM_RE = re.compile(
    r'\d+(?:\.\d+)?[ \t]*(?:%|％|倍|万元|亿元|美元|元|万|亿|人|家|项|次|天|'
    r'小时|分钟|秒|毫秒|公里|km|kg|GB|MB|TB|ms)'
)
# 来源登记表标题词表：与 claim_support.REGISTRY_HEADS 保持同一套口径。
# 刻意不收裸「参考」，避免把「参考方案 / 参考案例」这类正文整节吞掉。
_REF_TITLES = ('来源', '参考文献', '引用清单', '参考资料', '参考来源',
                '引用来源', '参考书目', '引用文献')
_REF_HEADS = re.compile(r'^(?:' + '|'.join(_REF_TITLES) + r')')
# 来源区标题：任意层级标题、标题文本命中 _REF_TITLES 即算。
# v6.167：此前 _cited_claim_ids 只硬编码查找 '## 来源'/'## 参考资料' 两个字面量，
# 变体标题、三级标题及标题后带全角空格时全部漏判。
_SOURCE_HEADING_RE = re.compile(
    r'^#{1,6}[ \t　]*(?:' + '|'.join(_REF_TITLES) + r')[^\n]*$', re.M)
# 登记表裸编号行：`| 1 | 标题 | url |`（无方括号）的兜底解析。
_REGISTRY_ROW_PLAIN = re.compile(r'^\s*\|\s*(\d+)\s*\|')
# v6.168：顺序别名 leaf_id（L1 / l2 …），仅作候选，必须通过主题佐证才计入覆盖。
_ALIAS_REF_RE = re.compile(r'^[Ll](\d+)$')
# v6.168：正文内联 markdown 链接 `[文本](https://...)`；URL 末尾 `.,)` 需剥离后再比对。
_INLINE_LINK_RE = re.compile(r'\[[^\]]*\]\((https?://[^)\s]+)\)')

# 报告对自身过程的描述（账本统计、口径、自检）里的数字不是事实论据，不查无引用。
_META_PREFIX_RE = re.compile(
    r'^(调研方法|方法论|研究方法|分析方法|口径|审计|自检|质量|局限|附录|参考文献)')
_META_PURE_METHOD_RE = re.compile(
    r'^(调研|研究|分析|检验|评估|本报告|本文)?(方法论|方法)$')


def _is_meta_section(title: str) -> bool:
    """标题是否描述报告自身过程；其正文数字不算事实论据，免查无引用。

    v6.167：旧版用裸关键词子串匹配，'评估方法与结果' 这类「方法+结论」混合章节
    也被整节豁免，结论里的无引用数字被漏报。这里只豁免纯过程章节：标题以过程
    前缀开头，或整体就是方法名；带「与/和/：/结果/结论」并列成分的混合章节
    不再整节豁免（章节内具体事实行仍按规则判定）。
    """
    t = re.sub(r'^\d+[.、)）]\s*', '', (title or '').strip())
    if not t:
        return False
    return bool(_META_PREFIX_RE.match(t) or _META_PURE_METHOD_RE.match(t))


def _source_boundary(md: str) -> int:
    """正文/来源区切分点（md 字符下标）；找不到返回 -1。"""
    m = _SOURCE_HEADING_RE.search(md)
    return m.start() if m else -1


def _duplicate_paragraphs(md: str) -> List[Dict[str, Any]]:
    """正文里重复出现的段落（规范化空白后完全相同、长度 >= 40 字）。

    跳过来源区、标题、表格与待写占位。重复段落不是事实错误，但会拉低
    可读性评分，而且经常是复制粘贴造成的前后口径漂移入口。
    """
    blocks: List[str] = []
    buf: List[str] = []
    in_fence = False
    skip_section = False

    def flush() -> None:
        nonlocal buf
        if not buf:
            return
        text = re.sub(r'\s+', ' ', ' '.join(buf)).strip()
        buf = []
        if len(re.sub(r'\s+', '', text)) >= 40:
            blocks.append(text)

    for raw in md.splitlines():
        s = raw.strip()
        if s.startswith('```'):
            flush()
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if s.startswith('#'):
            flush()
            skip_section = bool(_REF_HEADS.match(re.sub(r'^#+\s*', '', s)))
            continue
        if skip_section:
            continue
        if not s:
            flush()
            continue
        if s.startswith('|') or '【待写】' in s:
            flush()
            continue
        buf.append(s)
    flush()
    seen = set()
    dups: List[Dict[str, Any]] = []
    for text in blocks:
        key = re.sub(r'\s+', '', text)
        if key in seen:
            dups.append({'text': text[:100]})
        else:
            seen.add(key)
    return dups


def _uncited_quantitative(md: str,
                           url_to_claims: Optional[Dict[str, List[str]]] = None
                           ) -> List[Dict[str, Any]]:
    """正文里带量化数字却没有引用的散文行（提示，不是门）。

    `validate_report` 的数字核对只覆盖“已经挂了引用”的行；没挂引用的数字行
    它刻意不判（因为设计/方法描述里也可能出现数字）。但结论性段落里的
    百分比/金额/数量不挂引用，是事实核查最容易漏掉的一类。

    v6.168：`url_to_claims` 可选。传入后，一行含命中账本 URL 的内联 markdown
    链接也视为已挂引用；不传（None）时行为与旧版完全一致，普通站外链接不豁免。
    """
    import claim_support
    out: List[Dict[str, Any]] = []
    for section, raw in claim_support._body_prose_lines(md):
        s = raw.strip()
        if not s or '【待写】' in s:
            continue
        if _is_meta_section(section or ''):
            continue
        if re.search(r'\[\d+\]', s):
            continue
        if url_to_claims and _line_has_hit_link(s, url_to_claims):
            continue
        if re.search(r'[〔（(]\s*推算', s):
            continue
        scan = re.sub(r'https?://\S+', ' ', s)
        scan = re.sub(r'^\s*\d+\s*[.、)）]\s*', ' ', scan)
        nums = [m.group(0).strip() for m in _UNCITED_NUM_RE.finditer(scan)]
        if nums:
            out.append({'section': section, 'numbers': nums, 'line': s[:100]})
    return out


def _line_has_hit_link(line: str,
                       url_to_claims: Dict[str, List[str]]) -> bool:
    """行内是否有内联 markdown 链接的 URL 命中账本（URL 末尾 `.,)` 剥离后比对）。"""
    for m in _INLINE_LINK_RE.finditer(line):
        if m.group(1).rstrip('.,)') in url_to_claims:
            return True
    return False


def _cited_claim_ids(md: str, url_to_claims: Dict[str, List[str]]) -> List[str]:
    """报告正文实际引用的 claim id（[N] 登记表映射 + 正文内联 markdown 链接）。

    v6.168：除登记表编号 [N] 外，正文内联链接 `[文本](https://...)` 的 URL
    命中账本时，对应 claim id 也计入。顺序保持先 [N] 后链接，整体去重；
    普通站外链接、锚点、未命中账本的链接不算。
    """
    idx = _source_boundary(md)
    body = md[:idx] if idx >= 0 else md
    tail = md[idx:] if idx >= 0 else ''
    by_num: Dict[str, List[str]] = {}
    for line in tail.splitlines():
        m = re.search(r'\[(\d+)\][^\n\[]*?(https?://[^\s|)\]]+)', line)
        if m:
            num, url = m.group(1), m.group(2).rstrip('.,')
        else:
            m_row = _REGISTRY_ROW_PLAIN.match(line)
            m_url = re.search(r'https?://[^\s|)\]]+', line)
            if not m_row or not m_url:
                continue
            num, url = m_row.group(1), m_url.group(0).rstrip('.,')
        ids = url_to_claims.get(url, [])
        if ids:
            by_num.setdefault(num, [])
            for cid in ids:
                if cid not in by_num[num]:
                    by_num[num].append(cid)
    nums = re.findall(r'\[(\d+)\]', body)
    ids: List[str] = []
    for n in nums:
        for cid in by_num.get(n, []):
            if cid not in ids:
                ids.append(cid)
    for m in _INLINE_LINK_RE.finditer(body):
        url = m.group(1).rstrip('.,)')
        for cid in url_to_claims.get(url, []):
            if cid not in ids:
                ids.append(cid)
    return ids


def _leaf_dimension(question: str) -> str:
    q = str(question or '').strip()
    for sep in (' — ', ' - '):
        if sep in q:
            return q.rsplit(sep, 1)[-1].strip()
    return ''


def _topic_supports_leaf(claim_topic: str, plan_topic: str,
                         leaf_question: str) -> bool:
    """claim 的 topic 能否佐证顺序别名（L1/L2…）命中该叶子。

    比对对象：计划总 topic、叶子 question、question 末尾维度；去首尾空白、
    大小写不敏感，任一方向包含即算佐证。空 topic 不能佐证：低误报优先，
    避免 topic 缺失的 claim 靠顺序别名虚挂到不相干计划上。
    """
    ct = str(claim_topic or '').strip().lower()
    if not ct:
        return False
    candidates = [plan_topic, leaf_question, _leaf_dimension(leaf_question)]
    for cand in candidates:
        c = str(cand or '').strip().lower()
        if not c:
            continue
        if ct in c or c in ct:
            return True
    return False


def plan_coverage(plan_path: str, claims_list: List[Dict[str, Any]],
                  cited_ids: List[str]) -> Dict[str, Any]:
    """按计划叶子问题核对账本与报告的覆盖情况（v6.166.0）。

    映射顺序：先认 claim 的 `leaf_id`（真实叶子 id 或顺序别名 L1/L2…）；
    若一条都对不上且账本有 claim，再退回按 `topic` 与叶子维度/问题精确匹配。
    两者都无结果 → mapping='none'，状态一律 unknown，不猜。
    """
    if not plan_path:
        return {'available': False, 'reason': '未提供 --plan'}
    try:
        from plan import ResearchPlan
        plan = ResearchPlan.load(plan_path)
    except Exception as exc:
        return {'available': False,
                'error': f'计划读取失败: {type(exc).__name__}: {exc}'}
    leaves = plan.get_leaf_questions()
    plan_topic = str(getattr(plan, 'topic', '') or '')
    if not leaves:
        return {'available': True, 'mapping': 'none', 'rows': [],
                'summary': {'total': 0, 'covered': 0, 'evidence_uncited': 0,
                            'unverified_only': 0, 'no_evidence': 0, 'unknown': 0}}
    real_id_map: Dict[str, int] = {}
    topic_map: Dict[str, int] = {}
    for i, leaf in enumerate(leaves):
        real_id = str(leaf.id or '').strip()
        if real_id:
            real_id_map[real_id] = i
        candidates = [str(leaf.question or '').strip()]
        dim = _leaf_dimension(leaf.question)
        if dim:
            candidates.append(dim)
        for cand in candidates:
            if cand:
                topic_map.setdefault(cand, i)
    cited_set = set(cited_ids)
    assigned: Dict[int, List[Dict[str, Any]]] = {i: [] for i in range(len(leaves))}
    alias_unconfirmed: List[Dict[str, Any]] = []
    used_id = 0
    used_topic = 0
    for c in claims_list:
        lid = str(c.get('leaf_id') or '').strip()
        topic = str(c.get('topic') or '').strip()
        idx: Optional[int] = None
        how = ''
        if lid in real_id_map:
            # 真实叶子 id 优先；即便与别名写法撞名（如 leaf.id 恰好是 L1）也走这里。
            idx = real_id_map[lid]
            how = 'leaf_id'
            used_id += 1
        else:
            m_alias = _ALIAS_REF_RE.match(lid)
            if m_alias:
                ai = int(m_alias.group(1)) - 1
                if 0 <= ai < len(leaves):
                    if _topic_supports_leaf(topic, plan_topic, leaves[ai].question):
                        idx = ai
                        how = 'leaf_id'
                        used_id += 1
                    else:
                        alias_unconfirmed.append({
                            'claim_id': str(c.get('id') or ''),
                            'alias': lid,
                            'topic': topic,
                            'leaf_index': ai,
                            'leaf_label': f'L{ai + 1}',
                        })
        if idx is None:
            idx = topic_map.get(topic)
            if idx is not None:
                used_topic += 1
                how = 'topic'
        if idx is not None:
            item = dict(c)
            item['_mapping'] = how
            assigned[idx].append(item)
    if not claims_list:
        mapping = 'empty'
    elif used_id:
        mapping = 'leaf_id'
    elif used_topic:
        mapping = 'topic'
    else:
        mapping = 'none'
    rows: List[Dict[str, Any]] = []
    summary = {'total': len(leaves), 'covered': 0, 'evidence_uncited': 0,
               'unverified_only': 0, 'no_evidence': 0, 'unknown': 0,
               'alias_unconfirmed': len(alias_unconfirmed)}
    for i, leaf in enumerate(leaves):
        matched = assigned[i]
        verified = [c for c in matched
                    if str(c.get('status') or '').lower() == 'verified']
        cited_ver = [c for c in verified
                     if str(c.get('id') or '') in cited_set]
        if mapping in ('none',):
            state = 'unknown'
        elif cited_ver:
            state = 'covered'
        elif verified:
            state = 'evidence_uncited'
        elif matched:
            state = 'unverified_only'
        else:
            state = 'no_evidence'
        summary[state] = summary.get(state, 0) + 1
        rows.append({
            'label': f'L{i + 1}',
            'leaf_id': str(leaf.id),
            'question': str(leaf.question),
            'claims': len(matched),
            'verified': len(verified),
            'cited_claims': len([c for c in matched
                                 if str(c.get('id') or '') in cited_set]),
            'cited_verified': len(cited_ver),
            'claim_ids': [str(c.get('id') or '') for c in matched][:20],
            'uncited_verified_ids': [str(c.get('id') or '') for c in verified
                                     if str(c.get('id') or '') not in cited_set][:20],
            'status': state,
        })
    return {'available': True, 'mapping': mapping, 'rows': rows,
            'summary': summary,
            'alias_unconfirmed': alias_unconfirmed}


def _report_audit(report_path: Optional[str], ledger_dir: str,
                  plan_path: Optional[str],
                  hand_findings: Optional[List[Dict[str, Any]]] = None
                  ) -> Dict[str, Any]:
    """报告质量审计（v6.166.0）：全正文引用自查 + 无引用数字 + 计划覆盖 + 重复段。

    定位是诊断不是门禁：不改变 exit code、不拦发布，也不产出任何“预测官方分数”。
    """
    empty: Dict[str, Any] = {
        'checked': False,
        'scope_note': '本地确定性报告质量审计，不是官方 DRB/RACE/FACT 分数，也不是门禁。',
    }
    if not report_path:
        return empty
    path = Path(report_path)
    if not path.exists():
        return {**empty, 'error': f'报告不存在: {path}'}
    try:
        import claim_support
        from ledger import ResearchLedger
        claims, url_to_claims = claim_support._load_ledger(ledger_dir)
        claims_list = ResearchLedger(ledger_dir).claims()
        md = path.read_text(encoding='utf-8', errors='ignore')
        reg = claim_support._registry_map(md, url_to_claims)
        body_checked, body_findings_all = claim_support.check_body(
            md, claims, reg, url_to_claims=url_to_claims)
        cited_ids = _cited_claim_ids(md, url_to_claims)
        coverage = plan_coverage(plan_path or '', claims_list, cited_ids)
        hand_keys = {(str(f.get('line', '')), str(f.get('number', '')))
                     for f in (hand_findings or [])}
        body_findings = [f for f in body_findings_all
                         if (str(f.get('line', '')), str(f.get('number', '')))
                         not in hand_keys]
        uncited = _uncited_quantitative(md, url_to_claims)
        dups = _duplicate_paragraphs(md)
        verified = [c for c in claims_list
                    if str(c.get('status') or '').lower() == 'verified']
        verified_cited = [c for c in verified
                          if str(c.get('id') or '') in set(cited_ids)]
        body_cites = re.findall(r'\[(\d+)\]', md)
        stats = {
            'citations_total': len(body_cites),
            'distinct_citations': len(set(body_cites)),
            'cited_claims': len(cited_ids),
            'verified_claims_total': len(verified),
            'verified_claims_cited': len(verified_cited),
            'uncited_verified_claims': len(verified) - len(verified_cited),
        }
        actions: List[str] = []
        if coverage.get('available'):
            mapping = coverage.get('mapping')
            rows = coverage.get('rows') or []
            if mapping == 'none':
                actions.append('账本 claim 未标 plan 叶子（leaf_id 或 topic），'
                               '无法按计划核对覆盖——补 leaf_id（如 L1）后复跑')
            elif mapping == 'empty':
                actions.append('账本尚无 claim——先补证据，再按计划核对覆盖')
            elif mapping in ('leaf_id', 'topic'):
                for row in rows:
                    q = str(row.get('question') or '')[:36]
                    if row['status'] == 'no_evidence':
                        actions.append(
                            f'{row["label"]}「{q}」没有任何 claim——补查，'
                            f'或在正文明确写出缺口与原因')
                    elif row['status'] == 'unverified_only':
                        actions.append(
                            f'{row["label"]}「{q}」只有未验证 claim——先验证，'
                            f'或降级措辞并标注未证实')
                    elif row['status'] == 'evidence_uncited':
                        ids = '、'.join(row.get('uncited_verified_ids') or [])
                        actions.append(
                            f'{row["label"]}「{q}」有 {row["verified"]} 条已验证证据'
                            f'未进正文引用（{ids}）——纳入或说明不用')
            unconfirmed = coverage.get('alias_unconfirmed') or []
            if unconfirmed:
                actions.append(
                    f'{len(unconfirmed)} 条 claim 用 L1/L2 顺序别名但与计划主题'
                    '对不上——确认账本与计划是否同一轮产物（别名未计入覆盖）')
        if body_findings:
            actions.append(
                f'全正文引用自查有 {len(body_findings)} 处可疑（数字/定性）——逐条核对')
        if uncited:
            actions.append(
                f'有 {len(uncited)} 行带量化数字但未挂 [N] 或命中账本的内联链接'
                '——补引用或标〔推算〕')
        if dups:
            actions.append(f'有 {len(dups)} 处重复段落——合并或改写，避免口径漂移')
        return {
            'checked': True,
            'scope_note': empty['scope_note'],
            'stats': stats,
            'plan_coverage': coverage,
            'claim_support_body': {
                'numbers_checked': body_checked,
                'findings': body_findings,
            },
            'uncited_quantitative': {
                'count': len(uncited),
                'findings': uncited[:30],
            },
            'duplicate_paragraphs': dups[:20],
            'priority_actions': actions[:20],
        }
    except Exception as exc:
        return {**empty, 'error': f'{type(exc).__name__}: {exc}'}


def build(ledger_dir: str, report_path: Optional[str] = None,
          profile: Optional[Dict[str, Any]] = None,
          plan_path: Optional[str] = None) -> Dict[str, Any]:
    """产出机器可读诊断。结构稳定，供 research.py 落盘与测试钉住。"""
    import evidence_grade
    grades = _grade_payload(ledger_dir)
    diag = _claim_diagnostics(report_path, ledger_dir)
    payload: Dict[str, Any] = {
        'schema_version': SCHEMA_VERSION,
        'ledger': str(ledger_dir),
        'report': str(report_path) if report_path else '',
        'headline': evidence_grade.headline(grades),
        'colors': grades['colors'],
        'counts': grades['counts'],
        'missing': grades['missing'],
        'missing_lines': evidence_grade.missing_lines(grades),
        'claims': grades['claims'],
        'diagnostics': diag,
        'profile': (profile or {}).get('name', ''),
    }
    if report_path:
        payload['report_audit'] = _report_audit(
            report_path, ledger_dir, plan_path,
            hand_findings=(diag.get('findings') if diag.get('checked') else []))
    if profile:
        payload['profile_checks'] = check_profile(report_path, ledger_dir, profile)
        # v6.158.23：政策六槽字段层（opt-in；只有填过 slots / 标过 slot 的 claim 才进表）
        try:
            import policy_slots
            from ledger import ResearchLedger
            led = ResearchLedger(ledger_dir)
            payload['slot_layer'] = policy_slots.slot_report(
                led.claims(), led.supports(), profile)
        except Exception:
            pass
    return payload


def check_profile(report_path: Optional[str], ledger_dir: str,
                  profile: Dict[str, Any]) -> List[Dict[str, Any]]:
    """按 profile 的必查项核一遍（只报告，不阻断）。"""
    items = profile.get('required_checks') or []
    md = ''
    if report_path and Path(report_path).exists():
        md = Path(report_path).read_text(encoding='utf-8', errors='ignore')
    out = []
    for item in items:
        key = str(item.get('key') or '')
        kws = [str(k) for k in (item.get('report_keywords') or []) if k]
        if not key:
            continue
        hit = any(k in md for k in kws) if kws else bool(md)
        out.append({'key': key, 'label': str(item.get('label') or key),
                    'present': bool(hit) if md else None,
                    'hint': str(item.get('hint') or '')})
    return out


def render_md(payload: Dict[str, Any]) -> str:
    """人读版诊断。刻意短：诊断越长越没人看。"""
    lines = ['# 证据诊断（support report）', '']
    lines.append(f'{payload["headline"]}。')
    if payload.get('profile'):
        lines.append(f'\n适用协议：`{payload["profile"]}`。')
    lines += ['', '## 一、每条结论的底子', '',
              '| 结论 | 类型 | 三色 | 独立根源 | 说明 |', '|---|---|---|---|---|']
    from evidence_grade import GRADE_ZH
    for row in payload['claims']:
        lines.append(
            f'| {row["claim_id"]} {row["text"][:36]} | {row["claim_type"]} | '
            f'{_MARK[row["color"]]} {GRADE_ZH[row["grade"]]} | {row["roots"]} | '
            f'{row["why"]} |')
    lines += ['', '## 二、还缺什么证据', '']
    if payload['missing_lines']:
        lines += [f'- {x}' for x in payload['missing_lines']]
    else:
        lines.append('- 没有已知缺口。**这不等于"证据充分"**：它只说明按现有判据'
                     '（来源数、根源数、时效、冲突状态）没查出缺口。')
    diag = payload['diagnostics']
    lines += ['', '## 三、正文是否超出它引用的证据', '']
    if not diag.get('checked'):
        lines.append('- 未提供报告，跳过。')
    elif not diag.get('findings'):
        lines.append(f'- 查了 {diag.get("numbers_checked", 0)} 个数字，'
                     f'没有发现越界。定性/语义偏移仍要靠人读。')
    else:
        for f in diag['findings'][:12]:
            lines.append(f'- [{f.get("section", "")}] {f.get("number")!r} '
                         f'引 {f.get("citations")}：{f.get("line", "")}')
    audit = payload.get('report_audit')
    num = '四'
    if audit:
        lines += ['', f'## {num}、报告质量审计（非官方、非门禁）', '',
                  f'> {audit.get("scope_note", "")}']
        if not audit.get('checked'):
            lines.append(f'- 未完成：{audit.get("error", "未提供报告，跳过")}')
        else:
            stats = audit.get('stats') or {}
            lines.append(
                f'- 引用：正文出现 {stats.get("citations_total", 0)} 处 [N]、'
                f'{stats.get("distinct_citations", 0)} 个编号；'
                f'账本 verified claim {stats.get("verified_claims_cited", 0)}/'
                f'{stats.get("verified_claims_total", 0)} 条被正文引用')
            cov = audit.get('plan_coverage') or {}
            if not cov.get('available'):
                lines.append(f'- 计划覆盖：跳过（{cov.get("reason") or cov.get("error", "")}）')
            elif cov.get('rows'):
                sm = cov.get('summary') or {}
                lines.append(
                    f'- 计划覆盖（映射 {cov.get("mapping")}）：共 {sm.get("total", 0)} 个叶子，'
                    f'已覆盖 {sm.get("covered", 0)}，有证据未引用 {sm.get("evidence_uncited", 0)}，'
                    f'仅未验证 {sm.get("unverified_only", 0)}，无证据 {sm.get("no_evidence", 0)}，'
                    f'无法映射 {sm.get("unknown", 0)}')
                if cov.get('alias_unconfirmed'):
                    lines.append(
                        f'- [WARN] {len(cov["alias_unconfirmed"])} 条 claim 的 L1/L2 顺序别名'
                        '未通过主题佐证，未计入覆盖——确认账本与计划是否同一轮产物')
                lines += ['', '| 叶子 | 子问题 | claim/verified/已引 verified | 状态 |',
                          '|---|---|---|---|']
                for row in cov['rows']:
                    lines.append(
                        f'| {row["label"]} | {str(row["question"])[:44]} | '
                        f'{row["claims"]}/{row["verified"]}/{row["cited_verified"]} | '
                        f'{row["status"]} |')
            bs = audit.get('claim_support_body') or {}
            bfind = bs.get('findings') or []
            if bfind:
                lines.append(
                    f'- 全正文引用自查：查 {bs.get("numbers_checked", 0)} 个数字，'
                    f'另有 {len(bfind)} 处可疑（不含上文手写段已列出的）')
                for f in bfind[:8]:
                    lines.append(
                        f'  - [{f.get("section", "")}] {f.get("number")!r} 引 '
                        f'{f.get("citations")}：{f.get("line", "")}')
            else:
                lines.append(
                    f'- 全正文引用自查：查 {bs.get("numbers_checked", 0)} 个数字，'
                    f'正文未发现超出其引用 claim 文本的数字/定性形态')
            unc = audit.get('uncited_quantitative') or {}
            if unc.get('count'):
                lines.append(f'- 无引用数字行：{unc["count"]} 行（列出前 5 行）')
                for f in (unc.get('findings') or [])[:5]:
                    lines.append(
                        f'  - [{f.get("section", "")}] 数字 {f.get("numbers")}：'
                        f'{f.get("line", "")}')
            else:
                lines.append('- 无引用数字行：0')
            dups = audit.get('duplicate_paragraphs') or []
            lines.append(f'- 重复段落：{len(dups)} 处')
            for d in dups[:3]:
                lines.append(f'  - {d.get("text", "")}')
            acts = audit.get('priority_actions') or []
            lines += ['', '**优先动作**：']
            if acts:
                lines += [f'{i}. {a}' for i, a in enumerate(acts, 1)]
            else:
                lines.append('- 本轮审计未发现需要立即处理的项（不等于官方评分高）。')
        num = '五'
    if payload.get('profile_checks'):
        lines += ['', f'## {num}、协议必查项', '', '| 项 | 在正文里 | 提示 |', '|---|---|---|']
        for c in payload['profile_checks']:
            present = {True: '有', False: '缺', None: '未核'}[c['present']]
            lines.append(f'| {c["label"]} | {present} | {c["hint"]} |')
    lines += ['', '> 本诊断不是门禁：通过的校验器才算数；这里指出的是"发出去之后'
                  '最可能被人打回来的地方"。']
    return '\n'.join(lines) + '\n'


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description='证据诊断（三色 + 缺什么证据 + 越界提示）')
    ap.add_argument('--ledger', required=True)
    ap.add_argument('--report', default='')
    ap.add_argument('--out', default='', help='把 Markdown 诊断写到这个路径')
    ap.add_argument('--json', default='', help='把完整诊断写到这个路径')
    ap.add_argument('--plan', default='',
                    help='计划 JSON（--plan-only -o 的产物）；提供后核对计划叶子覆盖')
    ap.add_argument('--profile', default='', help='profiles/<name>.json（可选）')
    args = ap.parse_args(argv)

    profile = None
    if args.profile:
        try:
            from profile import load_profile
            profile = load_profile(args.profile)
        except Exception as e:
            print(f'协议加载失败: {e}', file=sys.stderr)
            return 2
    try:
        payload = build(args.ledger, args.report or None, profile,
                        plan_path=args.plan or None)
    except Exception as e:
        print(f'诊断失败: {e}', file=sys.stderr)
        return 2
    md = render_md(payload)
    print(md)
    if args.out:
        Path(args.out).write_text(md, encoding='utf-8')
        print(f'已写入 {args.out}')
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
