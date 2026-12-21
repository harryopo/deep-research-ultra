#!/usr/bin/env python3
"""freshness.py — 时效与效力状态：这条来源说的还算不算数  [v6.140.0]

## 为什么要有这个

账本里的 source 结构原本没有**发布日期**、**生效日期**、**效力状态**任何一个字段，
校验器因此无从判断"引的是不是现行版本"（A2：已被取代的 2022 年修订版被当成
"现行有效"写进报告，全套校验 0 issue 放行）。政策、报名条件、补贴标准这类东西，
写错一条就让人白跑——后果比长篇技术综述里的措辞偏差重得多。

## 判据从哪来（不自己发明标记词）

中国政府和法规发布侧对这件事有**成文的标注义务**，所以"已废止"这类信息是
写在页面上的，不需要猜：

- 《政府网站发展指引》（国办发〔2017〕47 号）第四条（一）4：文件资料发生
  "修改、废止、失效"等情况，"应及时公开，并在已发布的原文件上作出明确标注"。
- 国办发〔2017〕24 号：及时公开政策性文件的废止、失效情况，并在政府网站
  已发布的原文件上作出明确标注。
- 国办函〔2021〕33 号：规章集中公开的题注应包含**公布时间及文号、修订时间及
  文号、施行时间**——所以这三个日期在权威页面上是结构化可读的。
- 《政府网站建设规范》（DB52/T 1258-2018）附录 A 规定内容页必须带
  `PubDate`（YYYY-MM-DD HH:MM）与 `ContentSource`（发布单位或转载来源）标签。
- 国家法律法规数据库（flk.npc.gov.cn）对每部法规标注**时效性**（有效 /
  已修改 / 已废止）。

## 三条不装懂的边界

1. **只认结构化标记**。"有效需求""有效载荷"里的"有效"不是效力状态；
   必须出现字段名（有效性/时效性/效力状态）或括注（（已废止））或明确的
   "现行有效"。宁可漏判成 unknown，也不要把无关文本判成"已废止"。
2. **"无标注" ≠ "有效"**。老政策的页面多半没有任何时效标注，那是**未知**，
   不是"现行有效"。本模块只会返回 `unknown`，让上层去要求补核，而不是替它断言。
3. **不推算**。"发布日期在 5 年前所以可能失效"是推测。5 年前的法规当然可能
   仍然有效（民法典就是）。本模块只报 `age_days`，不据此改状态。

## 用法

    python freshness.py --text page.txt            # 打印日期与效力状态
    python freshness.py --text page.txt --json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, datetime, timedelta
from typing import Any, Dict, Optional, Tuple

# 效力状态枚举。unknown 是一等公民：没标注就是没标注。
EFFECTIVE_STATUSES = ('current', 'repealed', 'superseded', 'not_yet_effective', 'unknown')

# ---------------------------------------------------------------------------
# 日期
# ---------------------------------------------------------------------------

_CN_NUM = {'〇': '0', '○': '0', '零': '0', '一': '1', '二': '2', '三': '3', '四': '4',
           '五': '5', '六': '6', '七': '7', '八': '8', '九': '9'}

_DATE_PAT = r'(\d{4})\s*[-年/.]\s*(\d{1,2})\s*[-月/.]\s*(\d{1,2})\s*日?'
_DATE_ONLY_YM = r'(\d{4})\s*[-年/.]\s*(\d{1,2})\s*月?'

# 字段名 → 归一化键。收录标准（不是"能想到的都收"）：这个词出现在页面上时，
# 后面那个日期就是**结构化元数据**，而不是正文叙述里的日期。
_DATE_FIELDS = (
    ('成文日期', 'written_at'),
    ('印发日期', 'issued_at'),
    ('发布日期', 'published_at'),
    ('发布时间', 'published_at'),
    ('公布日期', 'published_at'),
    ('公布时间', 'published_at'),
    ('施行日期', 'effective_from'),
    ('生效日期', 'effective_from'),
    ('实施日期', 'effective_from'),
    ('施行时间', 'effective_from'),
    ('废止日期', 'repealed_at'),
    ('废止时间', 'repealed_at'),
    ('失效日期', 'repealed_at'),
    ('修订日期', 'revised_at'),
    ('修订时间', 'revised_at'),
    ('更新时间', 'updated_at'),
    ('最后更新', 'updated_at'),
)


def _mk_date(y: str, m: str, d: str = '1') -> Optional[str]:
    try:
        return date(int(y), int(m), int(d or 1)).isoformat()
    except (ValueError, TypeError):
        return None


def extract_dates(text: str) -> Dict[str, str]:
    """从页面文本里抽结构化日期。返回 {键: 'YYYY-MM-DD'}，没抽到的键不出现。"""
    blob = str(text or '')
    found: Dict[str, str] = {}
    for label, key in _DATE_FIELDS:
        if key in found:
            continue
        m = re.search(label + r'\s*[:：]?\s*' + _DATE_PAT, blob)
        if not m:
            m2 = re.search(label + r'\s*[:：]?\s*' + _DATE_ONLY_YM, blob)
            if m2:
                iso = _mk_date(m2.group(1), m2.group(2))
                if iso:
                    found[key] = iso
            continue
        iso = _mk_date(m.group(1), m.group(2), m.group(3))
        if iso:
            found[key] = iso
    # 题注形态："（2016 年 7 月 2 日修正 2017 年 9 月 1 日起施行）"
    if 'effective_from' not in found:
        m = re.search(r'(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日\s*起?\s*施行', blob)
        if m:
            iso = _mk_date(m.group(1), m.group(2), m.group(3))
            if iso:
                found['effective_from'] = iso
    if 'published_at' not in found:
        m = re.search(r'(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日\s*(?:公布|发布)', blob)
        if m:
            iso = _mk_date(m.group(1), m.group(2), m.group(3))
            if iso:
                found['published_at'] = iso
    return found


# ---------------------------------------------------------------------------
# 效力状态
# ---------------------------------------------------------------------------

# 只收**结构化**标记：字段名 + 取值，或括注，或"现行有效"这种完整短语。
_REPEALED = [
    re.compile(r'(?:有效性|时效性|效力状态|状态)\s*[:：]?\s*(?:已)?(?:废止|失效|无效)'),
    re.compile(r'废止(?:日期|时间)\s*[:：]\s*' + _DATE_PAT),
    re.compile(r'[（(\[【]\s*已(?:废止|失效)\s*[)）\]】]'),
    re.compile(r'(?:此件|本件|该文件|本文)\s*已(?:废止|失效)'),
    re.compile(r'已(?:被)?(?:依法)?(?:废止|宣布废止|明令废止)'),
    re.compile(r'[（(]\s*已废止\s*[)）]'),
]

_SUPERSEDED = [
    re.compile(r'(?:有效性|时效性|效力状态|状态)\s*[:：]?\s*已(?:修改|修订|修正)'),
    re.compile(r'已被[^。；\n]{0,24}?(?:修订|修正|取代|代替|替代)'),
    re.compile(r'(?:被|由)[^。；\n]{0,20}?(?:取代|代替)'),
]

_NOT_YET = [
    re.compile(r'尚未(?:施行|生效|实施)'),
    re.compile(r'(?:公布|发布)[^。；\n]{0,20}?(?:尚未施行|未生效)'),
]

_CURRENT = [
    re.compile(r'(?:有效性|时效性|效力状态|状态)\s*[:：]?\s*(?:现行)?有效'),
    re.compile(r'现行有效'),
    re.compile(r'(?:截至|目前|当前)[^。；\n]{0,12}?(?:仍然?|尚)有效'),
]


def effective_status(text: str, today: Optional[str] = None) -> Tuple[str, str]:
    """返回 (状态, 依据片段)。顺序：废止 > 取代 > 尚未施行 > 有效 > 未知。

    废止优先是有意的：一份标着"（已废止）"的文件同时写着"自 2016 年起施行"，
    它的效力状态是废止，不是"有效"。
    """
    blob = str(text or '')
    if not blob.strip():
        return 'unknown', ''
    for pat in _REPEALED:
        m = pat.search(blob)
        if m:
            return 'repealed', m.group(0)[:60]
    for pat in _SUPERSEDED:
        m = pat.search(blob)
        if m:
            return 'superseded', m.group(0)[:60]
    for pat in _NOT_YET:
        m = pat.search(blob)
        if m:
            return 'not_yet_effective', m.group(0)[:60]
    for pat in _CURRENT:
        m = pat.search(blob)
        if m:
            return 'current', m.group(0)[:60]
    # 有未来生效日 = 尚未施行（结构性推导，不是猜）
    dates = extract_dates(blob)
    eff = dates.get('effective_from')
    if eff and today:
        try:
            if date.fromisoformat(eff) > date.fromisoformat(today):
                return 'not_yet_effective', f'生效日期 {eff} 晚于 {today}'
        except ValueError:
            pass
    return 'unknown', ''


def _age_days(iso: Optional[str], today: Optional[str]) -> Optional[int]:
    if not iso or not today:
        return None
    try:
        return (date.fromisoformat(today) - date.fromisoformat(iso)).days
    except ValueError:
        return None


def summarize(url: str, title: str = '', text: str = '',
              today: Optional[str] = None) -> Dict[str, Any]:
    """给一条来源算出时效字段。`today` 缺省用本机当天（只在 CLI 打印时用）。"""
    if today is None:
        today = date.today().isoformat()
    blob = f'{title or ""}\n{text or ""}'
    dates = extract_dates(blob)
    status, basis = effective_status(blob, today)
    published = dates.get('published_at') or dates.get('issued_at') \
        or dates.get('written_at') or dates.get('updated_at')
    return {
        'published_at': published or None,
        'effective_from': dates.get('effective_from') or None,
        'repealed_at': dates.get('repealed_at') or None,
        'effective_status': status,
        'effect_evidence': basis,
        'age_days': _age_days(published, today),
    }


# ---------------------------------------------------------------------------
# 政策类判定（给校验门的触发范围用）
# ---------------------------------------------------------------------------

_POLICY_WORDS = (
    '条例', '办法', '暂行', '规定', '决定', '通知', '意见', '细则', '公告',
    '法', '政策', '标准', '规范', '实施方案', '管理办法', '实施意见', '指导意见',
)

_POLICY_HOSTS = ('.gov.cn', 'gov.cn', '.gov', 'flk.npc.gov.cn', 'npc.gov.cn',
                 'court.gov.cn', 'spp.gov.cn', 'europa.eu')


def is_policy_like(text: str = '', url: str = '') -> bool:
    """这条东西是否"有版本、会失效"的规范性文件。

    判定刻意宽进（宁可多问一句"时效核过没有"），但**只在没有时效信息时才发问**，
    所以宽一点不会造成噪声。
    """
    from urllib.parse import urlparse
    host = (urlparse(str(url or '')).hostname or '').lower()
    if host and any(host == h.lstrip('.') or host.endswith(h) for h in _POLICY_HOSTS):
        return True
    blob = str(text or '')
    return any(w in blob for w in _POLICY_WORDS)


def _main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description='时效与效力状态：结构化日期 + 废止/取代/尚未施行/有效/未知')
    ap.add_argument('--text', required=True, help='页面正文或元数据文本文件（UTF-8）')
    ap.add_argument('--title', default='', help='标题（会一起参与判定）')
    ap.add_argument('--url', default='', help='来源地址（用于判断是否政策类）')
    ap.add_argument('--today', default=None, help='基准日 YYYY-MM-DD（默认今天）')
    ap.add_argument('--json', action='store_true', help='输出机器可读 JSON')
    args = ap.parse_args(argv)

    text = open(args.text, encoding='utf-8', errors='replace').read()
    info = summarize(args.url, args.title, text, args.today)
    info['policy_like'] = is_policy_like(f'{args.title}\n{text}', args.url)
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0
    for k, v in info.items():
        print(f'{k:18} {v}')
    return 0


if __name__ == '__main__':
    sys.exit(_main())
