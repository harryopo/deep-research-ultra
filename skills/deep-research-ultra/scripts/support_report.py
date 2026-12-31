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
    checked, findings = claim_support.check(md, claims, reg)
    return {'checked': True, 'numbers_checked': checked, 'findings': findings}


def build(ledger_dir: str, report_path: Optional[str] = None,
          profile: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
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
    if payload.get('profile_checks'):
        lines += ['', '## 四、协议必查项', '', '| 项 | 在正文里 | 提示 |', '|---|---|---|']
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
        payload = build(args.ledger, args.report or None, profile)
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
