"""profile.py — 领域研究协议的可插拔接口（v6.143.0）

## 这一版只做一套，但接口必须是真的

方案 §2 收紧②明写：五套领域 Profile 是一人项目的半年工程，且没有真实语料喂养，
写出来也是猜的。所以本版只落 `profiles/policy.json` 一套，用它证明**"协议可插拔"
这个接口成立**——换成 `profiles/xxx.json` 不改代码就能用。接口成立的最低判据有三条：

1. **加载即可校验**：字段缺失/枚举越界当场报错，不允许"读进来一半"；
2. **必查项能转成可执行判据**：`required_checks` 直接喂给 `support_report`，
   每项给出"正文里有没有"的明确三态（有/缺/未核）；
3. **能落到 claim 类型**：`default_claim_type` 给 `evidence_grade` 用，
   于是"政策类结论需要一手文件"这条不是口头纪律，而是分级判据的输入。

不做的：不给 profile 加查询策略、停止条件、模板正文。那些是每套协议各自的
猜测，加进来就变成"配置里藏着另一套逻辑"，比没有更难维护。

用法：
    python profile.py --list
    python profile.py --show policy
    python profile.py --validate policy            # 校验协议文件本身
    python profile.py --check policy --report 报告.md   # 必查项三态
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

SKILL = Path(__file__).resolve().parent.parent
PROFILES_DIR = SKILL / 'profiles'

REQUIRED_KEYS = ('name', 'fields', 'required_checks')
CHECK_KEYS = ('key', 'label')


class ProfileError(ValueError):
    """协议文件不合规。宁可加载时报错，也不要拿一个半残的协议去判报告。"""


def _resolve(name_or_path: str) -> Path:
    p = Path(name_or_path)
    if p.suffix == '.json' or p.exists():
        return p
    return PROFILES_DIR / f'{name_or_path}.json'


def validate_profile(data: Dict[str, Any]) -> Dict[str, Any]:
    """结构校验。返回同一份 dict（便于链式调用），不合规抛 ProfileError。"""
    if not isinstance(data, dict):
        raise ProfileError('协议必须是 JSON 对象')
    missing = [k for k in REQUIRED_KEYS if k not in data]
    if missing:
        raise ProfileError(f'协议缺必填键：{missing}')
    if not isinstance(data.get('fields'), list) or not data['fields']:
        raise ProfileError('fields 必须是非空列表')
    if not isinstance(data.get('required_checks'), list) or not data['required_checks']:
        raise ProfileError('required_checks 必须是非空列表')
    for i, f in enumerate(data['fields']):
        if not isinstance(f, dict) or 'key' not in f:
            raise ProfileError(f'fields[{i}] 缺 key')
        if 'required' in f and not isinstance(f['required'], bool):
            raise ProfileError(f'fields[{i}].required 必须是布尔')
    for i, c in enumerate(data['required_checks']):
        if not isinstance(c, dict):
            raise ProfileError(f'required_checks[{i}] 必须是对象')
        for k in CHECK_KEYS:
            if not str(c.get(k) or '').strip():
                raise ProfileError(f'required_checks[{i}] 缺 {k}')
        kws = c.get('report_keywords')
        if kws is not None and not isinstance(kws, list):
            raise ProfileError(f'required_checks[{i}].report_keywords 必须是列表')
    ctype = str(data.get('default_claim_type') or '')
    if ctype:
        from evidence_grade import CLAIM_TYPES
        if ctype not in CLAIM_TYPES:
            raise ProfileError(
                f'default_claim_type={ctype!r} 不在 {CLAIM_TYPES} 里——'
                f'写错的类型会让分级静默退化成 general')
    return data


def load_profile(name_or_path: str) -> Dict[str, Any]:
    path = _resolve(name_or_path)
    if not path.exists():
        raise ProfileError(f'协议不存在：{path}')
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except json.JSONDecodeError as e:
        raise ProfileError(f'协议不是合法 JSON（{path.name}）：{e}') from e
    data = validate_profile(data)
    data.setdefault('name', path.stem)
    data['_path'] = str(path)
    return data


def list_profiles() -> List[str]:
    if not PROFILES_DIR.exists():
        return []
    return sorted(p.stem for p in PROFILES_DIR.glob('*.json'))


def applies_to(topic: str, profile: Dict[str, Any]) -> bool:
    """主题是否落在协议适用范围。关键词命中数达到 min_hits 即算。

    刻意做成关键词而不是分类器：判错范围只会让报告多/少一组必查项，
    而"用户不知道它为什么套了这个协议"才是更难查的问题——所以理由可打印。
    """
    spec = profile.get('applies_when') or {}
    kws = [str(k) for k in (spec.get('topic_keywords') or []) if k]
    if not kws:
        return True                     # 没写适用条件＝默认适用
    need = int(spec.get('min_hits') or 1)
    return sum(1 for k in kws if k in str(topic)) >= need


def claim_type_for(profile: Dict[str, Any]) -> str:
    """该协议默认的断言类型（喂给 `ledger.add_claim(claim_type=...)`）。"""
    return str(profile.get('default_claim_type') or 'general')


def field_template(profile: Dict[str, Any]) -> List[Dict[str, Any]]:
    """协议字段的扁平清单，供报告模板/骨架调用（不推导逻辑，原样给出）。"""
    return [{'key': str(f.get('key') or ''), 'label': str(f.get('label') or ''),
             'required': bool(f.get('required'))}
            for f in profile.get('fields') or []]


def slot_keys(profile: Dict[str, Any]) -> List[str]:
    """协议六槽的键（v6.158.23：字段层；policy 是 doc_number/issuer/published_at/
    effective_at/effectiveness/region 六个）。外部评审：六槽是政策类研究协议的扩展，
    不污染通用证据账本。"""
    return [r['key'] for r in field_template(profile) if r['key']]


def required_slot_keys(profile: Dict[str, Any]) -> List[str]:
    """协议里必填的槽（policy 为 5 个；region 非必填）。"""
    return [r['key'] for r in field_template(profile) if r['key'] and r['required']]


def _main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description='领域研究协议（可插拔样板）')
    ap.add_argument('--list', action='store_true', help='列出已装协议')
    ap.add_argument('--show', default='', help='打印协议全文')
    ap.add_argument('--validate', default='', help='校验协议文件')
    ap.add_argument('--check', default='', help='按协议核报告必查项')
    ap.add_argument('--report', default='')
    args = ap.parse_args(argv)

    if args.list or not (args.show or args.validate or args.check):
        names = list_profiles()
        print(f'已装协议 {len(names)} 套：' + ('、'.join(names) if names else '（无）'))
        return 0
    if args.show:
        p = load_profile(args.show)
        p.pop('_path', None)
        print(json.dumps(p, ensure_ascii=False, indent=2))
        return 0
    if args.validate:
        p = load_profile(args.validate)
        print(f'[OK] 协议 {p["name"]} 结构合规：'
              f'{len(p["fields"])} 个字段 / {len(p["required_checks"])} 项必查')
        return 0
    if args.check:
        p = load_profile(args.check)
        from support_report import check_profile
        rows = check_profile(args.report or None, '', p)
        for r in rows:
            mark = {True: '有', False: '缺', None: '未核'}[r['present']]
            print(f'  [{mark}] {r["label"]}：{r["hint"]}')
        return 0
    return 0


if __name__ == '__main__':
    try:
        from console import force_utf8
        force_utf8()
    except Exception:
        pass
    sys.exit(_main())
