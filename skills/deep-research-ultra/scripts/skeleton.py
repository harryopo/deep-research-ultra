"""报告骨架生成器（v6.14）——把报告的机械部分从 Lead 手里拿走。

X-D14 的实况：deep 档定义 6000-15000 字、2-3 轮反思，一轮根本写不完，
写不完又要过校验门，人就开始用占位内容糊一份"看起来完成"的报告。
所以分工改了：引用编号、来源登记表、按主题排好的 claim 清单由账本直接生成，
Lead 只写机器写不了的东西——摘要、判断、连接与落地建议。

骨架里 Lead 必须写掉的段落带【待写】标记，validate_report.py 把该标记判为硬失败，
因此骨架不可能被当成报告交付；要出门必须先把标记写没。未验证的 claim 不占标记——
它们渲染成"[WARN] 仅作线索"，几十条 pending 不至于逼出几十处待写。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    from ledger import ResearchLedger, _one_line
except ImportError:  # 作为包导入时
    from scripts.ledger import ResearchLedger, _one_line  # type: ignore

PLACEHOLDER = '【待写】'

# v6.55 报告类型学（references/report-types.md）：各类型在维度分节后追加的
# 类型专属骨架块。compare 有独立渲染路径（基线/候选/矩阵），不在此表。
_INTENT_EXTRA_SECTIONS = {
    'academic': [('## 研究空白与机会',
                  [PLACEHOLDER + ' 哪些问题尚无定论、哪些数据互相矛盾、哪里值得再挖——每条挂 [N]'])],
    'business': [('## 竞争格局速览',
                  ['', '| 玩家 | 定位 | 规模（口径与年份） | 商业模式 | 来源 |',
                   '|---|---|---|---|---|',
                   f'| {PLACEHOLDER} | | | | |', f'| {PLACEHOLDER} | | | | |',
                   f'| {PLACEHOLDER} | | | | |'])],
    'risk': [('## 风险登记表',
              ['', '| 风险 | 证据 [N] | 可能性 | 影响 | 缓解 |', '|---|---|---|---|---|',
               f'| {PLACEHOLDER} | | | | |', f'| {PLACEHOLDER} | | | | |',
               f'| {PLACEHOLDER} | | | | |'])],
    'opensource': [('## 引入成本与迁移建议',
                    [PLACEHOLDER + ' 改造点 / 依赖冲突 / 迁移步骤 / 回滚方案——每条四要素'
                     '（改什么 / 依据 [N] / 成本与风险 / 优先级）'])],
}


def _citations(sources_of_claim: List[Dict[str, Any]]) -> str:
    """按账本 primary_index 生成 [N] 引用，编号顺序稳定。"""
    return ''.join(f"[{s['primary_index']}]"
                   for s in sorted(sources_of_claim, key=lambda x: x['primary_index']))


def _sources_by_claim(sources: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for s in sources:
        grouped.setdefault(s.get('claim_id', ''), []).append(s)
    return grouped


def _host(url: str) -> str:
    """注册域近似值（只用于给 Lead 一句"独立域名有几个"的事实）。"""
    tail = str(url).split('://')[-1]
    return tail.split('/')[0].lower().removeprefix('www.')


def _split_lead_sections(md: str) -> Dict[str, str]:
    """按固定二级标题切旧报告：header/一页拍板/执行摘要/topics/调研方法/结论与建议/来源。

    给 --merge-from 用：重生成骨架时把 Lead 写完的段落原样搬回来，claim 行与
    登记表按新账本重新渲染。
    """
    buckets: Dict[str, List[str]] = {'header': []}
    cur = 'header'
    for ln in md.split('\n'):
        m = re.match(r'^##\s*(.+?)\s*$', ln)
        if m:
            name = m.group(1)
            if name.startswith('一页拍板'):
                cur = 'bluf'
            elif name.startswith('执行摘要'):
                cur = 'summary'
            elif name.startswith('调研方法'):
                cur = 'method'
            elif name.startswith('结论与建议'):
                cur = 'conclusion'
            elif name.startswith('来源'):
                cur = 'tail'
            else:
                cur = 'topics'
            buckets.setdefault(cur, [])
            continue
        buckets.setdefault(cur, []).append(ln)
    return {k: '\n'.join(v).strip('\n') for k, v in buckets.items()}


def _reusable(block: str) -> bool:
    """Lead 真写完了的段才可保留：空段与仍带【待写】的一律不保留（占位内容不出门）。"""
    return bool(block.strip()) and PLACEHOLDER not in block


def _build_human_skeleton(data: dict, title: str) -> str:
    """--audience human：直出人读版草稿（v6.113，2026-10-31 双版形态固化）。

    与审计版的分工：人读版给"结论与逻辑"，零审计噪音——无 [N] 编号、无登记表、
    无 scope/状态标记/[WARN]；每主题给要点短句（引文折叠）＋本章来源清单，叙事段
    留【待写】由 Lead 润色。润色纪律：不得引入账本没有的数字。
    """
    claims, sources = data['claims'], data['sources']
    grouped: Dict[str, list] = {}
    for s in sources:
        grouped.setdefault(s.get('claim_id'), []).append(s)
    by_topic: Dict[str, list] = {}
    for c in claims:
        by_topic.setdefault(c.get('topic') or '其他', []).append(c)
    verified_n = sum(1 for c in claims if c['status'] == 'verified')
    from urllib.parse import urlparse as _up
    n_domains = len({_up(s.get('url', '')).hostname or '' for s in sources})
    lines = [f'# {title or "调研结论"}（人读版草稿）', '',
             '> 由 `skeleton.py --audience human` 直出，供 Lead 润色为 report-human.md。',
             '> 全部事实出自同一账本的审计版（report.md）；润色时**不得引入账本没有的数字**。',
             f'> 账本规模：{len(claims)} 条证据（{verified_n} 条已验证），来源域名互斥度 {round(n_domains / len(sources) * 100) if sources else 0}%（{n_domains} 域名/{len(sources)} 源），润色后在本节写清可信度结构。',
             '', '## 30 秒结论', '【待写：不超过 3 条最重要判断，每条一句人话】', '']
    for topic, cs in by_topic.items():
        lines.append(f'## {topic}')
        lines.append('【待写：本维度叙事段——关键发现、矛盾与解读，读者视角】')
        lines.append('')
        lines.append('要点：')
        for c in sorted(cs, key=lambda x: 0 if x.get('status') == 'verified' else 1):
            text = re.sub(r'『[^』]*』', '（引文见审计版）', str(c.get('text', '')))
            text = re.sub(r'(（引文见审计版）[\s，、]*)+', '（引文见审计版）', text)   # 连续折叠合并，不堆叠
            text = re.sub(r'【原文】|【摘要】|【未复核】', '', text)
            text = re.sub(r'\s+', ' ', text).strip()
            if len(text) > 140:
                text = text[:140] + '…'
            st = c.get('status')
            if st == 'verified':
                mark = '〔已验证〕'
            elif st == 'conflict':
                mark = '〔来源冲突〕'
            else:
                # v6.115：pending 不再裸奔——审计发现人读版把单源线索写成确定事实
                mark = '〔单源待验证〕' if 'dual_source=true' not in (c.get('scope') or '') else '〔双源已挂载，待 Lead 交叉裁决〕'
            lines.append(f'- {mark}{text}')
        srcs: Dict[str, str] = {}
        for c in cs:
            for s in grouped.get(c['id'], []):
                srcs.setdefault(s.get('url', ''), s.get('title', '') or s.get('url', ''))
        if srcs:
            lines.append('')
            lines.append('本章来源：')
            for u, t in list(srcs.items())[:8]:
                lines.append(f'- {t}（{u}）')
        lines.append('')
    lines += ['## 结论与建议', '【待写：分层建议——按角色给行动清单；冲突裁决讲成"口径怎么理解"】', '']
    return '\n'.join(lines) + '\n'


def build_skeleton(ledger_dir: str, title: str = '', merge_from: str = '',
                   intent: str = '', audience: str = 'agent') -> str:
    """读账本 → 出报告骨架（章节齐、引用齐、来源登记表齐，正文留【待写】）。

    intent='compare'（v6.54 对比/优化类）：主题命名约定——`本项目*`=基线，
    `候选：X`=候选方案，其余主题=对比维度。渲染顺序：基线 → 候选逐个 →
    对比矩阵（行=维度，列=方案，格子【待写】）→ 维度证据。

    merge_from 给旧报告路径时（v6.52）：一页拍板/执行摘要/调研方法/结论与建议、
    文件头元数据、以及每条冲突 claim 下的「**裁决**」行，凡 Lead 已写完（不含
    【待写】）的原样保留；claim 行与来源登记表按**当前账本**重新渲染。这消掉了
    流程红线①的真实成本——改账本状态后重生成，Lead 不用再手贴六段。
    """
    led = ResearchLedger(ledger_dir)
    led.require()
    data = led.export_json()
    if audience == 'human':
        return _build_human_skeleton(data, title)
    claims, sources = data['claims'], data['sources']
    grouped = _sources_by_claim(sources)
    verified = sum(1 for c in claims if c['status'] == 'verified')
    conflicts = sum(1 for c in claims if c['status'] == 'conflict')
    hedged = len(claims) - verified - conflicts

    kept: Dict[str, str] = {}
    verdicts: Dict[str, str] = {}
    if merge_from:
        old_md = Path(merge_from).read_text(encoding='utf-8')
        kept = _split_lead_sections(old_md)
        # 裁决行归属：跟在哪个 claim 行后——claim 文本前 16 字在行内匹配，
        # 与 validate_report.cited_claim_ids 的前缀口径同一套。
        prefix16 = {str(c.get('text', ''))[:16]: c['id']
                    for c in claims if len(str(c.get('text', ''))) >= 16}
        last_claim_line = ''
        for ln in old_md.split('\n'):
            if ln.startswith('- '):
                last_claim_line = ln
                continue
            if re.match(r'^\s{2}\*\*裁决\*\*', ln) and last_claim_line:
                cid = next((pid for pref, pid in prefix16.items()
                            if pref in last_claim_line), '')
                if cid and cid not in verdicts:
                    verdicts[cid] = ln.strip()

    n_domains = len({_host(s.get("url", "")) for s in sources})
    breadth_pct = round(n_domains / len(sources) * 100) if sources else 0
    facts = (f'账本事实：claims {len(claims)} 条（verified {verified} / 仅作线索 {hedged}'
             f' / 来源冲突 {conflicts}），'
             f'来源 {len(sources)} 条，独立域名 {n_domains} 个，'
             f'来源域名互斥度 {breadth_pct}%（{n_domains} 域名/{len(sources)} 源）。')

    if _reusable(kept.get('header', '')):
        lines: List[str] = kept['header'].split('\n')
    else:
        lines = [f'# {title or "调研报告"}', '']
    lines += ['> **阅读指南**：只关心结论 → 「一页拍板」；'
              '需要溯源 → 对应维度的证据 claims（每条挂 [N] 可回源）；'
              '审计 → 来源登记表＋引文对账回执。', '']

    if _reusable(kept.get('bluf', '')):
        lines += ['## 一页拍板', kept['bluf'], '']
    else:
        lines += ['## 一页拍板',
                  f'{PLACEHOLDER} 给"要拍板的人"用：直接给结论/推荐（该选哪个、或这件事该怎么做）、'
                  '主要风险、以及下一步动作。每条判断挂 [N]。'
                  '决策类调研必须写出明确推荐——"各有优劣、看你需求"不算结论。', '']
    if _reusable(kept.get('summary', '')):
        lines += ['## 执行摘要', kept['summary'], '']
    else:
        lines += ['## 执行摘要',
                  f'{PLACEHOLDER} 3-5 句给出最关键结论、置信度与适用边界（上限 1200 字）', '']

    order: List[str] = []
    for c in claims:
        if c['topic'] not in order:
            order.append(c['topic'])

    def _render_claims(topic: str) -> List[str]:
        out: List[str] = []
        for c in [x for x in claims if x['topic'] == topic]:
            cite = _citations(grouped.get(c['id'], []))
            # 成立范围（样本/数据源/年份/是否同行评议）跟着结论走：缺了它，一个百分比
            # 就会被当成普适结论引用（2026-09-29 外部清单问题 3/4 的实形）
            scope = f"（成立范围：{_one_line(c.get('scope'))}）" if c.get('scope') else ''
            flag = '[FLAG] L3不可信：' if c.get('untrusted') else ''
            if c['status'] == 'verified':
                out.append(f"- {flag}{_one_line(c['text'])} {cite}{scope}")
            elif c['status'] == 'conflict':
                # 标签只说账本里查得到的事实：有没有留过取舍、留的是什么。
                # 过去一律印"待裁决"，第七轮把三组冲突裁完并写了 note 之后，
                # 这个标签就成了对过程状态的谎报——读者以为还没给结论，账本里每条都记着取舍。
                note = _one_line(c.get('note'))
                tag = f'（账本留痕：{note}）' if note else '（未裁决）'
                out.append(f"- [WARN] 来源冲突{tag}：{flag}{_one_line(c['text'])} {cite}{scope}")
                v = verdicts.get(c['id'])
                out.append(v if v else
                           f'  {PLACEHOLDER} 写清两方证据、分歧根源与本报告的取舍')
            else:
                # 未验证项渲染成"仅作线索"，不逐条留【待写】：标准档一次 60 条 claim
                # 会逼出几十处待写标记，逐条处置超出单轮产能，结果反而是拿模板句把标记
                # 刷没（2026-09-22 实跑撞上：骨架 40 处【待写】）。未验证的可见性由
                # [WARN] 承担，validate_report 的"引用未验证 claim 必须带 [WARN]"照旧把关。
                out.append(f"- [WARN] 仅作线索：{flag}{_one_line(c['text'])} {cite}{scope}"
                           f"（状态 {c['status']}，未达 verified 判据）")
        return out

    if intent == 'compare':
        # v6.54 对比/优化类：本项目基线 → 候选方案逐个 → 对比矩阵 → 维度证据。
        # 报告要回答的是"本项目和候选差在哪、怎么办"，不是维度流水账。
        baseline = [t for t in order if t.startswith('本项目')]
        cands = [t for t in order if t.startswith('候选：')]
        dims = [t for t in order if t not in baseline and t not in cands]
        _slots = not merge_from  # v6.58：merge_from 时 Lead 分析已在保留段落，不重复出插槽
        lines += ['## 本项目现状（基线）', '']
        if _slots:
            lines += [f'{PLACEHOLDER} 主体画像分析：技术栈、架构、部署形态、已知痛点——'
                      '用读者视角写分析性段落，引用下方证据的 [N]。']
        lines.append('')
        for t in baseline:
            lines += _render_claims(t)
        lines.append('')
        lines += ['## 候选方案', '']
        for t in cands:
            lines += [f'### {t}', '']
            if _slots:
                lines += [f'{PLACEHOLDER} 分析性段落：定位、架构、优劣——'
                          '引用下方证据的 [N]，逐维度写差异与优劣。']
            lines += _render_claims(t)
            lines.append('')
        lines += ['## 对比矩阵', '',
                  '> 每格写结论＋[N]；本项目列只写有据事实——对比缺基线就是空对空。', '']
        header = '| 对比维度 | 本项目 |' + ''.join(
            f' {t[len("候选："):]} |' for t in cands)
        lines.append(header)
        lines.append('|' + '---|' * (2 + len(cands)))
        for d in dims:
            lines.append(f'| {d} | {PLACEHOLDER} |' + f' {PLACEHOLDER} |' * len(cands))
        lines.append('')
        if not baseline:
            lines += ['> [WARN] 账本里没有「本项目现状」主题——对比缺基线。先做主体画像'
                      '（SKILL.md Phase 1.2b），否则矩阵的本项目列只能填空。', '']
        lines += ['## 对比维度证据', '']
        for d in dims:
            lines += [f'### {d}', '']
            lines += _render_claims(d)
            lines.append('')
    else:
        for topic in order:
            lines += [f'## {topic}', '']
            if not merge_from:
                lines += [f'{PLACEHOLDER} 分析性段落：本维度的关键发现、矛盾与解读——'
                          '用读者视角写分析性段落，引用下方证据的 [N]。']
            lines += _render_claims(topic)
            lines.append('')
        for heading, block_lines in _INTENT_EXTRA_SECTIONS.get(intent, []):
            lines += [heading] + block_lines + ['']

    if _reusable(kept.get('method', '')):
        # 账本事实行按新账本刷新；旧声明/判定注释不搬——按新状态重新出
        method_text = re.sub(r'^账本事实：.*$', lambda _m: facts,
                             kept['method'], flags=re.M)
        method_lines = [line for line in method_text.split('\n')
                        if not line.strip().startswith('选型调研')
                        and not line.strip().startswith('<!-- 选型调研')]
        lines += ['## 调研方法'] + method_lines
    else:
        lines += ['## 调研方法',
                  f'{PLACEHOLDER} 写检索窗口、数据源分层、子 Agent 分工与 verified 判据（档 A/档 B）',
                  facts]
    # 校验门见到仓库链接就要求六维（风险/许可证/维护/适配/落地/量化）。报告里只是
    # 引某个仓库当证据时，这六项不相关——v6.52 起发布门按"仓库是否出现在决策节"
    # 自动判定，这里只留指引注释；Lead 仍可写显式声明行覆盖自动判定。
    # （v6.15-v6.51 在这里无条件写"选型调研: 是"，把引证据的报告逼成手工改行。）
    if any('github.com' in str(s.get('url', '')) or 'gitee.com' in str(s.get('url', ''))
           for s in sources):
        lines.append('<!-- 选型调研判定：仓库链接只出现在证据节时，发布门自动豁免六维；'
                     '出现在一页拍板/执行摘要/结论与建议里则按选型走六维门。'
                     '要显式指定，可写一行以「选型调研」开头接是或否的声明 -->')
    lines.append('')

    concl_ph = f'{PLACEHOLDER} 结论、风险、落地步骤（这一节是机器给不了的）'
    if intent == 'compare':
        concl_ph += ('\n\n### 优化建议（对比类必填）\n'
                     '每条四要素：**改什么** / **依据 [N]** / **成本与风险** / '
                     '**优先级（P0-P2）**；"值得借鉴"必须落到可执行的改动上')
    if _reusable(kept.get('conclusion', '')):
        lines += ['## 结论与建议', kept['conclusion'], '']
    else:
        lines += ['## 结论与建议', concl_ph, '']

    lines += ['## 来源', '', '| 编号 | Tier | 标题 | URL |',
              '|------|------|------|-----|']
    # v6.116：同 URL 只渲染一行（ledger 已复用 primary_index，duplicate_of 为标记）
    seen_reg = set()
    for s in sorted(sources, key=lambda x: x['primary_index']):
        if s.get('duplicate_of') is not None:
            continue
        url = str(s.get('url', '')).strip()
        if url in seen_reg:
            continue
        seen_reg.add(url)
        head = str(s.get('title', '')).strip() or url
        lines.append(f"| [{s['primary_index']}] | {s.get('tier', '-')} "
                     f"| {head} | {url} |")
    lines += ['', '---',
              '> 本文件由 `skeleton.py` 从证据账本生成，引用编号与来源登记表不可手改。'
              '标了"待写"的段落（摘要 / 调研方法 / 结论建议 / 每条冲突的裁决）必须由 Lead 写掉——'
              '标记不删净就过不了校验门，骨架也就永远不会被当成报告交付。'
              '未验证的 claim 已就地渲染为 [WARN] 仅作线索，不必逐条改写；'
              '但正文引用它们时不得写成结论，校验门会查这处标注。']
    return '\n'.join(lines) + '\n'


# ---------------------------------------------------------------------------
# --intent auto（v6.143）：判型只做一次关键词计数，不接分类器
# ---------------------------------------------------------------------------
# 为什么要 auto：`references/report-types.md` 里六型的差别是**章节形态**（学术要
# "研究空白"、商业要"竞争格局表"、风险要"风险登记表"），而 Lead 拿到主题后
# 选型这一步最容易跳过——跳过就等于所有主题都出"知识调研"骨架，报告形态与
# 问题类型不匹配。规则计数不是要判得准，是要**把选型的默认值从"什么都不选"
# 改成"按主题给一个可解释的初值"**：判错时用户看到理由就能改，判对了省一步。
#
# 两条自我约束：
# 1. **compare 不参与自动判型**。它需要"本项目基线"，猜错会生成一整页空基线表，
#    比没有骨架更坏——必须显式 `--intent compare`。
# 2. 信号不够（最高分 <2 次命中或并列）时**退回 knowledge 并说明"没判出来"**，
#    不硬挑一个。硬挑的代价是用户以为自己选过。
_INTENT_SIGNALS = {
    'academic': ('论文', '文献', '综述', '研究', '前沿', 'sota', 'arxiv', '学术',
                 '预印本', '引用', '同行评议'),
    'opensource': ('开源', '选型', '依赖', '许可证', 'license', 'star', '框架',
                   '库', '仓库', 'github', '自造还是'),
    'business': ('市场', '竞品', '竞争格局', '商业模式', '融资', '营收', '份额',
                 '定价', '规模', '渗透率', '客户'),
    'risk': ('风险', '安全', '合规', '隐私', '漏洞', '事故', '隐患', '靠谱',
             '坑', 'cve'),
}
AUTO_EXCLUDED = {
    'compare': '对比/优化型需要"本项目基线"，猜错会生成一整页空基线表——'
               '必须显式 --intent compare',
}
INTENT_MIN_HITS = 2


def guess_intent(topic: str) -> Dict[str, Any]:
    """按主题判报告类型。返回 {intent, reason, scores}。

    判不出来就说判不出来（intent='knowledge' + `decided=False`），不硬挑。
    """
    t = str(topic or '').lower()
    scores = {k: sum(1 for w in ws if w in t) for k, ws in _INTENT_SIGNALS.items()}
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    top, top_score = ranked[0]
    second_score = ranked[1][1] if len(ranked) > 1 else 0
    hits = [w for w in _INTENT_SIGNALS.get(top, ()) if w in t]
    if top_score < INTENT_MIN_HITS:
        return {'intent': 'knowledge', 'decided': False, 'scores': scores,
                'reason': (f'没有类型信号（最高命中 {top_score} 次 < {INTENT_MIN_HITS}），'
                           f'按默认知识调研出骨架；若主题确属对比/选型，'
                           f'显式指定 --intent 更稳')}
    if top_score == second_score:
        return {'intent': 'knowledge', 'decided': False, 'scores': scores,
                'reason': (f'两类信号并列（{ranked[0][0]}/{ranked[1][0]} 各 '
                           f'{top_score} 次），不替你挑，按默认知识调研')}
    return {'intent': top, 'decided': True, 'scores': scores,
            'reason': f'命中 {top} 信号 {hits}（{top_score} 次，次高 {second_score} 次）'}


def _ledger_topic(ledger_dir: str) -> str:
    """账本里最常见的主题（`--intent auto` 且没给 --title 时的输入）。"""
    try:
        from ledger import ResearchLedger
        claims = ResearchLedger(ledger_dir).claims()
    except Exception:
        return ''
    counts: Dict[str, int] = {}
    for c in claims:
        t = str(c.get('topic') or '')
        if t and t != 'general':
            counts[t] = counts.get(t, 0) + 1
    if not counts:
        # 没有具名主题时退一步：把 claim 文本拼起来当判型输入（弱信号但比空好）
        return ' '.join(str(c.get('text') or '') for c in claims[:20])
    return max(counts.items(), key=lambda kv: kv[1])[0]


def _main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ('-h', '--help'):
        print(__doc__)
        print('用法:\n  python skeleton.py <ledger_dir> [-o report_skeleton.md] '
              '（或 --ledger <ledger_dir>，与其它脚本统一）'
              '[--title "报告标题"] [--merge-from 旧报告.md] [--intent compare|auto] [--audience agent|human]')
        return 0
    # v6.72：账本目录现在两种写法都收——位置参数（旧，照跑）与 --ledger（新）。
    # 收 --ledger 不是为了改约定，是因为只有位置参数时，"我明明按 --ledger 写了
    # 怎么报账本不存在"会把人引到完全错误的方向上去。
    if '--ledger' in args or '--session' in args:
        flag = '--ledger' if '--ledger' in args else '--session'
        i = args.index(flag)
        if i + 1 >= len(args) or (len(args[i + 1]) > 1 and args[i + 1].startswith('-')):
            print(f'用法错误：{flag} 后面要跟账本目录，例如 {flag} .research/session/ledger',
                  file=sys.stderr)
            return 2
        ledger_dir = args[i + 1]
        args = args[:i] + args[i + 2:]
    elif args[0].startswith('-') and args[0] not in ('-h', '--help'):
        # v6.72：旧版把 `--ledger` 当目录名拼进路径，报成
        # "账本不存在: --ledger\ledger.jsonl"，还建议去用 --session——
        # 而本脚本根本不收 --session，那条建议照做只会再错一次。
        print(f'用法错误：{args[0]} 不是本脚本的用法。账本目录用下面任一种写法：\n'
              f'  python skeleton.py <账本目录> -o report_skeleton.md       （旧写法，仍有效）\n'
              f'  python skeleton.py --ledger <账本目录> -o report_skeleton.md   （推荐，与\n'
              f'    research.py / validate_report.py / claim_support.py 统一）\n'
              f'注：--session 本脚本也收（旧名），但推荐上面两种。',
              file=sys.stderr)
        return 2
    else:
        ledger_dir = args[0]
        args = args[1:]
    out = args[args.index('-o') + 1] if '-o' in args and args.index('-o') + 1 < len(args) else ''
    title = args[args.index('--title') + 1] if '--title' in args else ''
    intent = ''
    if '--intent' in args:
        i = args.index('--intent')
        intent = args[i + 1] if i + 1 < len(args) else ''
    audience = 'agent'
    if '--audience' in args:
        i = args.index('--audience')
        audience = args[i + 1] if i + 1 < len(args) else 'agent'
    merge_from = ''
    if '--merge-from' in args:
        i = args.index('--merge-from')
        merge_from = args[i + 1] if i + 1 < len(args) else ''

    # v6.143：--intent auto 在这里就地解析成具体类型，并**把判定理由说出来**。
    # 不说理由的话，"骨架怎么变成商业形态了"会变成一个无人能答的问题。
    if intent == 'auto':
        seed = title or _ledger_topic(ledger_dir)
        picked = guess_intent(seed)
        for name, why in AUTO_EXCLUDED.items():
            if name in seed.lower():
                print(f'[INFO] 主题里出现「{name}」相关说法，但 {why}', file=sys.stderr)
        intent = picked['intent']
        print(f'[ROUTE] --intent auto → {intent}（{"判出来了" if picked["decided"] else "没判出来，走默认"}）：'
              f'{picked["reason"]}', file=sys.stderr)

    try:
        md = build_skeleton(ledger_dir, title, merge_from=merge_from, intent=intent,
                            audience=audience)
    except FileNotFoundError as exc:
        print(f'[FAIL] {exc}', file=sys.stderr)
        return 2
    if out:
        Path(out).write_text(md, encoding='utf-8')
        kept = sum(1 for ln in md.split('\n') if ln.strip().startswith('**裁决**'))
        print(f'[OK] 骨架已生成: {out}（{md.count(PLACEHOLDER)} 处 {PLACEHOLDER} 待 Lead 写完'
              + (f'；--merge-from 保留了裁决 {kept} 条' if merge_from else '') + '）')
    else:
        print(md)
    return 0


if __name__ == '__main__':
    from console import force_utf8
    force_utf8()
    sys.exit(_main())
