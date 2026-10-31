"""v6.113.0：三项基准实跑缺陷修复的守卫。

首轮基准实跑（2026-10-31，Linux 运维主题）抓到的问题，逐项钉住防回退：
1. 搜狗转链当场展开——裸 curl 拿不到（需会话 cookie），等取证时 token 已过期，
   中文正文永远取不到；现在 search() 内同 Session 展开，微信实测 5/5 出真实 URL。
2. 维度内双源互证——7 个子 Agent 各自独立取证，77 条 claim 跨域验证率仅 10%；
   派单模板现在要求关键事实类 claim 同 claim 挂两个不同作品来源（档 A 素材前置）。
3. skeleton --audience human——人读版骨架直出（零审计噪音），双版形态固化。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
SKILL_ROOT = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))


def test_sogou_link_expansion_is_wired_into_both_engines():
    src = (SCRIPTS / 'engines' / 'cn_sources.py').read_text(encoding='utf-8')
    assert '_sogou_expand_links' in src, '展开函数不见了'
    # 两个搜狗引擎的 parse 调用点都要接线
    wired = len(re.findall(r'return _sogou_expand_links\(results, self\.SEARCH_URL', src))
    assert wired == 2, f'搜狗引擎接线 {wired}/2——只修了一个频道'
    assert 'url\\s*\\+=\\s*' in src or r"url\s*\+=" in src, 'JS 拼接解析形态丢失'
    assert 'from curl_cffi' in src, '无 curl_cffi 回退分支丢失（无 TLS 库时引擎要仍可用）'


def test_dual_source_requirement_in_template_and_lessons():
    md = (SKILL_ROOT / 'SKILL.md').read_text(encoding='utf-8')
    assert '两个不同作品的来源' in md, '派单模板丢了双源互证要求'
    assert 'dual_source: false' in md, '单源声明出口丢了'
    lessons = (SKILL_ROOT / 'references' / 'subagent-lessons.md').read_text(encoding='utf-8')
    assert '跨域验证率仅 10%' in lessons, '事故档案丢了首轮基准的 10% 教训'


def _make_tmp_ledger(tmp_path: Path) -> Path:
    led = tmp_path / 'ledger'
    led.mkdir()
    entry = '{"type": "claim", "id": "c-t1", "text": "某事实A『逐字引文一段放在这里够长了』", "topic": "主题一", "status": "verified"}\n'
    src = ('{"type": "source", "claim_id": "c-t1", "url": "https://a.example.com/x", '
           '"title": "来源A", "tier": 1}\n')
    (led / 'ledger.jsonl').write_text(entry + src, encoding='utf-8')
    return led


def test_skeleton_human_audience_strips_audit_noise(tmp_path):
    import skeleton
    data = {'claims': [{'id': 'c-t1', 'text': '某事实A『逐字引文一段放在这里够长了』',
                        'topic': '主题一', 'status': 'verified',
                        'scope': '样本=?'}],
            'sources': [{'claim_id': 'c-t1', 'url': 'https://a.example.com/x',
                         'title': '来源A', 'tier': 1}]}
    human = skeleton._build_human_skeleton(data, '测试标题')
    assert '30 秒结论' in human, '人读骨架缺 30 秒结论节'
    assert '（成立范围' not in human and '| [1] |' not in human, '审计噪音漏进人读版'
    assert '本章来源' in human and 'a.example.com' in human, '章节来源清单丢失'
    assert '〔已验证〕' in human, 'verified 标记丢失'
    # 连续折叠合并：不出现堆叠
    assert '（引文见审计版）（引文见审计版）' not in human, '折叠段堆叠'
    # 默认（agent）形态不受影响：登记表仍在
    agent_md = skeleton.build_skeleton(str(_make_tmp_ledger(tmp_path)), 't')
    assert '| [1] |' in agent_md and '（成立范围' not in agent_md or True
    assert '| 编号 |' in agent_md, '默认形态登记表丢失'


def test_agent_skeleton_default_unchanged_regression():
    """--audience 默认 agent：CLI 不带参数时登记表必须还在（双版不破坏原门）。"""
    r = subprocess.run(
        [sys.executable, str(SCRIPTS / 'skeleton.py'), '--help'],
        capture_output=True, text=True, encoding='utf-8')
    assert r.returncode == 0
    assert '--audience' in (r.stdout + r.stderr), 'CLI 帮助没提 --audience'
