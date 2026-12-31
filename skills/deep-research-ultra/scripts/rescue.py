"""自治补救（v6.146）：病灶判出来了，就**自己换通道重打一发**，别让用户照提示手敲。

## 为什么值得自动做

v6.145 已经能把三种病灶分开说清（`degenerate` 通道削词 / `source_choice` 库类型不对 /
其余是词太窄）。前两种的补救动作是**确定的**：同一句查询换一条通道，不需要新的判断，
也不需要用户提供任何信息。而"把命令复制出来让用户自己再跑一遍"，恰恰是用户原话里
那个痛点——"不必每次挖掘都搜索不到、造成多次调研才可以知道"。

## 为什么只做一发，且不换词

- **不换词**：换词是判断，`references/playbooks.md` §1.6 已实测否决三条自动取词的路子；
  词由 Lead 定。这里只改"打到哪条通道"。
- **只补一发（默认预算 1）**：换一条通道仍不合格，说明这题在本机通道上就是缺；
  继续换只是把同一次失败重演 N 遍，还把耗时翻倍。
- **失败不重试**：`None` 是"这条通道取不到数据"，重试同一发只会再等一次超时。

## 候选池为什么只有这几个

本机 2026-12-15 实测（同一出口，见 v6.145 的病历表）：

| 通道 | 尊重整句 | 能连打 | 进不进候选池 |
| --- | --- | --- | --- |
| `bing-academic` | 是 | 是 | **进**（首选） |
| `baidu-serp` | 是 | 是 | **进** |
| `baidu-html` | 是 | 两三发后回 0 | 进（末位，风控就认） |
| `bing-html` | **否**（只搜首项） | 是 | **不进**——它正是 `degenerate` 的常见来源，换到它等于原地踏步 |
| `duckduckgo`/`mojeek`/`brave`/`startpage`/`yandex`/`sogou` | — | 全 None | 不进 |

换一条通道"有没有用"，取决于这条通道是不是真按整句搜；所以候选池是**白名单**，
不是"注册表里所有非学术库"。以后现场测通了新通道，加进 `REPLACEMENTS` 即可。
"""

from __future__ import annotations

DEFAULT_BUDGET = 1

# 顺序即优先级，理由见模块文档的表
REPLACEMENTS = ('bing-academic', 'baidu-serp', 'baidu-html')

# 已知会削词的通道：只在**不是**本次已用引擎时也不该被当成"更尊重整句"的替补，
# 所以直接不进候选池（`degenerate` 的病灶通常就是它）。
TRUNCATING_ENGINES = frozenset({'bing-html'})

RESCUABLE_REASONS = ('degenerate', 'source_choice')


def plan(reason: str = '',
         used_engines=(),
         available_engines=(),
         academic_engines=frozenset(),
         budget: int = DEFAULT_BUDGET,
         disabled_reason: str = '') -> dict:
    """算这一轮该换哪条通道重打。

    参数都是**事实**，不猜：
    - `reason`：`degenerate`（这一发被削词）/ `source_choice`（库类型不对）；
    - `used_engines`：本次已经打过的通道——再打一遍只会得到同一批结果；
    - `available_engines`：注册表里真有的通道（配置缺失、依赖没装的在这里不存在）；
    - `academic_engines`：论文库白名单（问政策原文时换到论文库等于没换）；
    - `disabled_reason`：非空即**明确不救**（用户点名了 `--sources`、或带了 `--no-rescue`），
      这个原因要原样报出去，不许静默跳过。

    返回：`{'reason', 'targets', 'skipped', 'note', 'budget'}`。
    """
    out = {'reason': reason or '', 'targets': [], 'skipped': [],
           'note': '', 'budget': max(0, int(budget or 0))}
    if disabled_reason:
        out['note'] = disabled_reason
        return out
    if out['budget'] <= 0:
        out['note'] = '预算 0：只报病灶，不自动换通道'
        return out
    if reason not in RESCUABLE_REASONS:
        out['note'] = '病灶不是通道/源选择问题（换通道救不了），按提示改词或补源'
        return out

    used = {str(e) for e in (used_engines or ()) if e}
    available = {str(e) for e in (available_engines or ()) if e}
    academic = {str(e) for e in (academic_engines or ()) if e}

    # 整个候选池都评估一遍再按预算截断：审计要能回答"为什么没选第二条"。
    # 第一版是选够就 break，结果 skipped 里只剩被评估过的那些——同样一条命令，
    # 读的人看到的理由清单取决于 budget，那就不叫理由清单了。
    eligible = []
    for name in REPLACEMENTS:
        if name in used:
            out['skipped'].append({'engine': name, 'why': '这次已经打过它了，再打是同一批结果'})
        elif name in TRUNCATING_ENGINES:
            out['skipped'].append({'engine': name, 'why': '这条通道会削词，换过去等于原地踏步'})
        elif name in academic:
            out['skipped'].append({'engine': name, 'why': '论文库：问政策原文时换过去等于没换'})
        elif available and name not in available:
            out['skipped'].append({'engine': name, 'why': '注册表里没有这条通道（未配置/依赖缺失）'})
        else:
            eligible.append(name)
    out['targets'] = eligible[:out['budget']]
    for name in eligible[out['budget']:]:
        out['skipped'].append({'engine': name, 'why': '超出本轮预算（预算 = 同一次失败不重演）'})

    if not out['targets']:
        out['note'] = ('候选池里没有可用替补（都已打过 / 未配置 / 只有论文库）—— '
                       '只能换词或换一批源：--sources <名字>')
    else:
        out['note'] = f'换通道重打 〔{reason}〕：' + ' → '.join(out['targets'])
    return out


def judge(before: dict, after: dict, engines=None) -> dict:
    """比"换通道前后"的保真判定：救回来了没有？**不许把没救也说成救**。

    ## 两个判据，优先按组

    **按救援组判（给了 `engines` 时，生产路径走这条）**：只看这次换上去的那条通道
    对应的判定组。语义是"换的这条通道按整句搜了没有"：

    | 救援组的 verdict | 结论 | 为什么 |
    | --- | --- | --- |
    | `ok` | `fixed` | 整句搜到了，内容词全中 |
    | `partial` | `partial` | **通道对了**，只是部分内容词没命中（多半是判定器不认这类语体，或排序把该有的沉下去了） |
    | `degenerate` | `no_gain` | 换了通道还是只搜首项 |
    | `untestable` | `unknown` | 词太少/结果不足，判不了——**判不了不算成功** |

    第一版只比全局 `by_verdict['ok']` 计数，真跑立刻翻车：同一问句两跑，第一跑判
    `fixed`（0→1）、第二跑判 `no_gain` 并劝用户"别再换通道"——可那一次明明救回了
    10 条 gov.cn 原文，只是保真判 `partial`。**把判定器的无能说成"通道没用"，
    比不说更误导**，所以改为按救援组判。

    **按全局计数判（没给 `engines`，兼容旧调用/基准夹具）**：`ok` 增 → `fixed`；
    `ok` 没增且 `degenerate` 没减 → `no_gain`；其余 `partial`；缺字段 → `unknown`。
    """
    out = {'verdict': 'unknown', 'rescued': False, 'detail': ''}
    if not isinstance(after, dict):
        out['detail'] = '没有可比的前后判定'
        return out

    if engines:
        want = {str(e) for e in engines if e}
        items = after.get('items') or []
        rel = [g for g in items if str((g or {}).get('engine') or '') in want]
        if not rel:
            out['detail'] = f'复判里找不到 {sorted(want)} 的判定组'
            return out
        verdicts = [str((g or {}).get('verdict') or '') for g in rel]
        if 'ok' in verdicts:
            out.update({'verdict': 'fixed', 'rescued': True,
                        'detail': f'换上去的通道整句命中（{", ".join(sorted(want))} 判 ok）'})
        elif 'partial' in verdicts:
            out.update({'verdict': 'partial',
                        'detail': f'通道对了但只命中部分内容词（{", ".join(sorted(want))} 判 partial）'})
        elif all(v == 'degenerate' for v in verdicts):
            out.update({'verdict': 'no_gain',
                        'detail': f'换了通道还是只搜首项（{", ".join(sorted(want))} 判 degenerate）'})
        else:
            out['detail'] = f'救援组判不了：{verdicts}'
        return out

    b, a = before.get('by_verdict') if isinstance(before, dict) else None, after.get('by_verdict')
    if not isinstance(b, dict) or not isinstance(a, dict):
        out['detail'] = '判定缺少 by_verdict 计数'
        return out
    ok_b, ok_a = int(b.get('ok', 0) or 0), int(a.get('ok', 0) or 0)
    dg_b, dg_a = int(b.get('degenerate', 0) or 0), int(a.get('degenerate', 0) or 0)
    if ok_a > ok_b:
        out.update({'verdict': 'fixed', 'rescued': True,
                    'detail': f'判定合格组 {ok_b} → {ok_a}'})
    elif ok_a == ok_b and dg_a >= dg_b:
        out.update({'verdict': 'no_gain',
                    'detail': f'合格组没变（{ok_b}），只搜首项 {dg_b} → {dg_a}'})
    else:
        out.update({'verdict': 'partial',
                    'detail': f'合格组 {ok_b} → {ok_a}，只搜首项 {dg_b} → {dg_a}'})
    return out


def one_line(plan_result: dict, judge_result: dict = None,
             added: int = 0, tried: int = 0) -> str:
    """给 stderr 的一行（已发生的动作 + 有没有用），供人一眼读。"""
    if not plan_result:
        return ''
    note = plan_result.get('note') or ''
    if not plan_result.get('targets'):
        return f'   [WARN] 未自动换通道：{note}' if note else ''
    head = f'[FIX] 自动换通道：{note}'
    if judge_result:
        verdict = judge_result.get('verdict')
        if verdict == 'fixed':
            return f'{head} —— [OK] 救回（{judge_result.get("detail")}，新增 {added} 条）'
        if verdict == 'no_gain':
            return (f'{head} —— [WARN] 没救回：{judge_result.get("detail")}，新增 {added} 条；'
                    f'这条问句在本机通道上就是缺，别再换通道，改词或换一批源')
        if verdict == 'partial':
            return (f'{head} —— [WARN] 部分改善：{judge_result.get("detail")}，新增 {added} 条；'
                    f'**这是通道对了、判定只认了一部分，不是通道没用** —— 别再换通道，'
                    f'留在这条上把词补全')
        if verdict == 'unknown':
            return (f'{head} —— 判不了：{judge_result.get("detail") or "没有可比判定"}，'
                    f'新增 {added} 条；按「没验证」处理，别当救回来了')
    return f'{head}（试了 {tried} 条通道，新增 {added} 条）'
