"""v6.114.0：基准实跑第二轮暴露问题的收口守卫。

1. `verify_quotes --demote`：R2 里 Lead 手写降级脚本两次翻车（游标错吞文本、
   账本被迫从分片重建）——把降级收进 skill 代码。本文件用微型账本+假 raw
   复演全流程：MISS→降级→留痕→复核归零。
2. guard/validate 白名单：`.mimosa/`（宿主钩子状态，工具自产物自指第二例）
   与 `report-human-draft.md`（--audience human 的骨架产物）不再报未申报。
3. 派单模板固化 B9（引文通道=存档通道）与 scratch/*.py 收尾清理——R2 的
   41 段通道错配与 9 个遗留脚本由此根治。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
SKILL_ROOT = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))


def _make_env(tmp_path: Path):
    """微型账本 + 假 raw：一条 claim 带一段命中引文与一段 MISS 引文。"""
    led = tmp_path / 'ledger'
    led.mkdir()
    text = ('事实甲『this quote exists in raw verbatim and is long enough to count.』'
            '事实乙『this fragment never existed in any raw archive at all.』')
    entry = json.dumps({'type': 'claim', 'id': 'c-t1', 'text': text,
                        'topic': 'T', 'status': 'pending'}, ensure_ascii=False)
    src = json.dumps({'type': 'source', 'claim_id': 'c-t1',
                      'url': 'https://good.example.com/a', 'title': 'A', 'tier': 1,
                      # v6.158.12：引文必须对到声明来源上——source 要带正文节选才绑得上 raw
                      'content': 'archive page: this quote exists in raw verbatim and is '
                                 'long enough to count.'}, ensure_ascii=False)
    (led / 'ledger.jsonl').write_text(entry + '\n' + src + '\n', encoding='utf-8')
    raw = tmp_path / 'raw'
    raw.mkdir()
    (raw / 'a.txt').write_text(
        'archive page: this quote exists in raw verbatim and is long enough to count.',
        encoding='utf-8')
    report = tmp_path / 'report.md'
    report.write_text('# t\n\n- 引用：事实甲『this quote exists in raw verbatim and is long enough to count.』'
                      '与事实乙『this fragment never existed in any raw archive at all.』\n',
                      encoding='utf-8')
    return led, raw, report


def test_demote_downgrades_only_misses_and_leaves_trace(tmp_path):
    led, raw, report = _make_env(tmp_path)
    r = subprocess.run(
        [sys.executable, str(SCRIPTS / 'verify_quotes.py'),
         '--ledger', str(led), '--raw', str(raw), '--report', str(report),
         '--demote'],
        capture_output=True, text=True, encoding='utf-8')
    assert r.returncode == 0, (r.stdout or '') + (r.stderr or '')
    # 账本：MISS 段降级、命中段原样
    e = json.loads((led / 'ledger.jsonl').read_text(encoding='utf-8').splitlines()[0])
    assert '〔this fragment never existed' in e['text'], 'MISS 段未降级'
    assert '存档通道错配' in e['text']
    assert '『this quote exists in raw verbatim' in e['text'], '命中段被误伤'
    # 报告同步
    rep = report.read_text(encoding='utf-8')
    assert '〔this fragment never existed' in rep and '『this quote exists' in rep
    # 留痕（v6.115：工程降级走 ops 留账，与注入留痕分 schema）
    trace = led / 'ops-regrade.jsonl'
    assert trace.exists() and '--demote' in trace.read_text(encoding='utf-8')
    # scope 注记
    assert '存档通道错配' in e.get('scope', '')


def test_demote_without_flag_keeps_misses_reported():
    """不带 --demote：行为与旧版一致——MISS 照报、文件不动。"""
    tmp = Path(__file__).parent / '_tmp_v6114_nodegrade'
    tmp.mkdir(exist_ok=True)
    led, raw, report = _make_env(tmp)
    before = led.joinpath('ledger.jsonl').read_text(encoding='utf-8')
    r = subprocess.run(
        [sys.executable, str(SCRIPTS / 'verify_quotes.py'),
         '--ledger', str(led), '--raw', str(raw), '--report', str(report)],
        capture_output=True, text=True, encoding='utf-8')
    assert r.returncode == 1, '有 MISS 应退 1'
    assert led.joinpath('ledger.jsonl').read_text(encoding='utf-8') == before, \
        '不带 --demote 不得改文件'
    assert 'MISS' in (r.stderr or '')
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)


def test_guard_allows_hook_state_and_human_draft():
    sys.path.insert(0, str(SCRIPTS))
    import guard
    assert '.mimosa' in guard.DEFAULT_ALLOW, '宿主钩子状态目录仍是未申报项（自指第二例）'
    assert 'report-human-draft.md' in guard.DEFAULT_ALLOW, \
        '--audience human 的骨架产物仍报未申报'


def test_dispatch_template_has_b9_and_scratch_cleanup():
    md = (SKILL_ROOT / 'SKILL.md').read_text(encoding='utf-8')
    assert '引文通道=存档通道' in md or '引文所用的通道' in md, \
        '派单模板丢了 B9（引文通道=存档通道）'
    assert '清空' in md and '*.py' in md, '派单模板丢了 scratch 收尾清理'
    lessons = (SKILL_ROOT / 'references' / 'subagent-lessons.md').read_text(encoding='utf-8')
    assert '引文通道' in lessons or '渲染通道' in lessons, '事故档案缺 R2 通道错配教训'
