"""运行状态与停止原因：一次调研"为什么停"必须能被第三方按数字复算。

设计判据来自两处成熟实现，不是自己想的：

1. **OpenAI Responses 把"结束"拆成两轴**——`status`（completed / incomplete /
   failed / cancelled …）＋ `incomplete_details.reason`（max_output_tokens /
   content_filter …）。关键在"incomplete 不是错误"：它表示"用完了某个预算"，
   并且**用完了哪一个是有名字的**。我们的 stop_reason 照此办理：先分
   status（running / stopped / failed），再用 reason 说清是哪一条判据触发的。
2. **AutoGen 的终止条件是"可组合且有名字"的**（MaxMessageTermination /
   TokenUsageTermination / TimeoutTermination …，可用 `|` 组成
   OrTerminationCondition），并且官方建议**至少同时挂两条**做防御纵深。
   所以这里的预算不是"一个总开关"，而是四项各自可设、按固定优先级求值。

**为什么优先级必须写死**：同一份状态在两个人手里必须读出同一个原因。若"查询数用尽"
和"时间用尽"同时成立时结果取决于字典顺序，那这份 run_state 就不能用来复算了——
这正是 v6.140 定下的规矩："戳里的字段必须能被验戳重算"，run_state 也一样。

**为什么 no_more_tasks 必须与 completed 分开**（本模块最重要的一条）：
队列空且缺口仍开，意思是"能搜的都搜了，还是缺"。把它并进 completed，等于把
"搜不到"说成"答案齐了"——和 v6.139 把"恒 0"换成"恒够"、v6.140 把"转载"
算成"多源"是同一个病：**把不知道伪装成知道**。
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCHEMA_VERSION = 1

STATE_FILENAME = 'run_state.json'

# status 是"这次跑成了什么样"，与 stop_reason（"为什么停"）分开。
# 合并成一轴会出现两种错：把 incomplete 当 failed（明明只是省钱停的），
# 或把 failed 当 completed（明明引擎全挂了却说不缺证据）。
STATUSES = ('running', 'stopped', 'failed')

# 预算四项。为什么是这四项而不是"token 预算"：
# 本 skill 自己不调 LLM（推理发生在宿主 Agent 里），能在这儿被原子记账、且能被
# 第三方按 CLI 参数复算的只有这四件。**failures 是最容易被漏掉的一条**：
# 各家引擎被限流时，每次查询都"成功"返回空，queries 预算照烧、结果一条没有，
# 只看前三条预算会得到"跑完了、没资料"的假结论。
BUDGET_ITEMS = ('queries', 'rounds', 'seconds', 'failures')

# 八种停止原因。七种来自预算与目标轴，"interrupted" 是单独的控制轴：
# 人按了停（Ctrl-C / 外部 stop）。把它并进 fatal_error，会让"随时能接着跑"
# 看起来像"坏了"——这两种情况下一步动作完全不同。
STOP_REASONS: Dict[str, Dict[str, Any]] = {
    'completed': {
        'label': '目标达成',
        'status': 'stopped',
        'resumable': False,
        'why': '任务队列空且没有开放缺口：该搜的都搜过、缺口都关上了。',
    },
    'no_more_tasks': {
        'label': '能搜的都搜了，缺口仍开',
        'status': 'stopped',
        'resumable': True,
        'why': '队列已空但仍有开放缺口——这不是"完成"，是"没查到"。'
               '要么换引擎/换查询词，要么如实把缺口写进报告。',
    },
    'budget_queries': {
        'label': '查询数预算用尽',
        'status': 'stopped',
        'resumable': True,
        'why': '发出的查询数达到上限；剩余任务未执行。',
    },
    'budget_rounds': {
        'label': '轮数预算用尽',
        'status': 'stopped',
        'resumable': True,
        'why': '反思/扩查轮数达到上限，最后一轮仍要求继续深入。',
    },
    'budget_seconds': {
        'label': '时间预算用尽',
        'status': 'stopped',
        'resumable': True,
        'why': '墙钟时间达到上限；结果只覆盖已完成的部分。',
    },
    'budget_failures': {
        'label': '连续取不到数据达上限',
        'status': 'stopped',
        'resumable': True,
        'why': '连续多次引擎没取到数据（None/异常，通常是限流或鉴权）。'
               '空返回不计入此项：空返回是"查了没有"，失败是"没查成"，两者结论不同。',
    },
    'fatal_error': {
        'label': '不可恢复错误',
        'status': 'failed',
        'resumable': False,
        'why': '账本/磁盘/配置级错误，重跑同样的参数还会坏。',
    },
    'interrupted': {
        'label': '被中断',
        'status': 'stopped',
        'resumable': True,
        'why': '收到中断信号（Ctrl-C 或外部 stop）。已落盘的部分可续跑，不必重花额度。',
    },
}


def stop_reason_label(reason: str) -> str:
    """给一行给人看的中文标签；未知原因原样返回，不编一个像样的名字。"""
    meta = STOP_REASONS.get(reason)
    return meta['label'] if meta else reason


def is_resumable(reason: str) -> bool:
    meta = STOP_REASONS.get(reason)
    return bool(meta and meta.get('resumable'))


@dataclass
class Budget:
    """预算四项。0 一律表示"不限"——0 当"零额度"会让默认参数直接停跑。"""

    queries: int = 0
    rounds: int = 0
    seconds: float = 0.0
    failures: int = 0

    @classmethod
    def from_args(cls, args: Any) -> 'Budget':
        return cls(
            queries=int(getattr(args, 'max_queries', 0) or 0),
            rounds=int(getattr(args, 'max_rounds', 0) or 0),
            seconds=float(getattr(args, 'max_seconds', 0) or 0),
            failures=int(getattr(args, 'max_failures', 0) or 0),
        )

    def limits(self) -> Dict[str, Any]:
        """只列出真正设过的项。没设过的项出现在 detail 里会让人以为它在起作用。"""
        return {k: getattr(self, k) for k in BUDGET_ITEMS if getattr(self, k)}

    def to_dict(self) -> Dict[str, Any]:
        return {k: getattr(self, k) for k in BUDGET_ITEMS}


def _now_iso(ts: float) -> str:
    """时间戳转本地 ISO 字符串。

    Windows 上 `astimezone()` 对 1970 年附近的早期时间会抛 OSError [Errno 22]
    （实测 ts=1000.0），而 run_state 里的时间戳是可以被调用方注入的——测试、
    或续跑时读到一份被人手工改过的老状态，都可能给出这种值。落盘时间戳不该
    因为"这个时区换算不了 1970 年"就整份写不出去，所以退回 UTC 不炸。
    """
    try:
        return datetime.fromtimestamp(ts).astimezone().isoformat(timespec='seconds')
    except (OSError, OverflowError, ValueError):
        return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec='seconds')


def task_key(engine: str, query: str, facet: str = '', leaf_id: str = '') -> str:
    """任务去重键：同一 (引擎, 查询词, facet, 叶子) 只打一次。

    facet 进键是必须的——X-D18 的分类型查询（fact/data/counter…）本来就会用
    同一个查询词打不同 facet，把它们并成一条等于砍掉分面检索。
    leaf_id 进键的理由相反：同一查询词服务两个叶子时，两次结果要各自记账，
    否则第二个叶子的命中数会凭空变成 0。
    """
    raw = '\x1f'.join([engine.strip().lower(), ' '.join(query.split()),
                       (facet or '').strip().lower(), (leaf_id or '').strip()])
    return hashlib.sha1(raw.encode('utf-8')).hexdigest()[:12]


@dataclass
class TaskRecord:
    key: str
    engine: str
    query: str
    facet: str = ''
    leaf_id: str = ''
    hits: int = 0
    state: str = 'pending'   # pending / done / empty / unavailable / skipped
    at: str = ''

    def to_dict(self) -> Dict[str, Any]:
        return {'key': self.key, 'engine': self.engine, 'query': self.query,
                'facet': self.facet, 'leaf_id': self.leaf_id, 'hits': self.hits,
                'state': self.state, 'at': self.at}


class RunState:
    """一次调研的运行账：预算、计数器、任务表、停止原因，全部落盘。

    落盘文件是**续跑的唯一依据**，所以写盘必须是原子的（tmp + os.replace）：
    中断恰好落在写盘中间时，半截 JSON 会让下一次启动直接崩，而"可续跑"正是
    interrupted 这一项存在的理由。
    """

    def __init__(self, path: Any, budget: Optional[Budget] = None, query: str = '',
                 clock: Any = None, resume: bool = True):
        p = Path(path)
        # 传目录就用默认文件名：调用方通常只给一个 --run-state 目录
        self.path = p if p.suffix == '.json' else p / STATE_FILENAME
        self._clock = clock or time.time
        self.query = query
        self.budget = budget or Budget()
        self.schema_version = SCHEMA_VERSION
        self.run_id = ''
        self.created_at = ''
        self.updated_at = ''
        self.status = 'running'
        self.stop_reason = ''
        self.stop_detail = ''
        self.stopped_at = ''
        self.queries_issued = 0
        self.attempts_total = 0
        self.results_collected = 0
        self.rounds_done = 0
        self.consecutive_failures = 0
        self.failures_total = 0
        self.tasks: List[TaskRecord] = []
        self._by_key: Dict[str, TaskRecord] = {}
        self._started_ts = 0.0
        self._resumed_from = ''
        self._elapsed_frozen: Optional[float] = None
        if resume and self.path.exists():
            self._absorb(self._read(self.path))

    # ---------- 读 ----------

    @staticmethod
    def _read(path: Path) -> Dict[str, Any]:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)

    def _absorb(self, data: Dict[str, Any]) -> None:
        """吃进一份旧 state。

        schema 比本代码新就拒绝：新版可能改了字段语义，硬读会把"未知"读成"没有"。
        比本代码旧则补默认——老 run_state 只有计数器没有任务表，补空表即可。
        """
        ver = int(data.get('schema_version', 0) or 0)
        if ver > SCHEMA_VERSION:
            raise ValueError(
                f'run_state schema {ver} 比本代码（{SCHEMA_VERSION}）新，'
                f'拒绝读取以免把未知字段当成缺省：{self.path}')
        self._resumed_from = str(data.get('run_id') or '')
        self.run_id = self._resumed_from or self.run_id
        self.created_at = data.get('created_at') or self.created_at
        self.query = data.get('query') or self.query
        self.status = data.get('status') or 'running'
        self.stop_reason = data.get('stop_reason') or ''
        self.stop_detail = data.get('stop_detail') or ''
        self.stopped_at = data.get('stopped_at') or ''
        self.queries_issued = int(data.get('queries_issued') or 0)
        # 老账没有 attempts_total：退回 queries + failures，并**注明是推算的**
        if data.get('attempts_total') is not None:
            self.attempts_total = int(data.get('attempts_total') or 0)
        else:
            self.attempts_total = (int(data.get('queries_issued') or 0)
                                   + int(data.get('failures_total') or 0))
        self.results_collected = int(data.get('results_collected') or 0)
        self.rounds_done = int(data.get('rounds_done') or 0)
        self.consecutive_failures = int(data.get('consecutive_failures') or 0)
        self.failures_total = int(data.get('failures_total') or 0)
        self._started_ts = float(data.get('started_ts') or 0.0)
        # 已收尾的旧账把用时读回来冻结：读一份上周的 run_state 不该"用时"暴涨
        if self.status in ('stopped', 'failed') and data.get('elapsed_seconds') is not None:
            try:
                self._elapsed_frozen = float(data.get('elapsed_seconds') or 0.0)
            except (TypeError, ValueError):
                self._elapsed_frozen = None
        # 预算：调用方没设任何一项时，沿用账里记的。看账的 CLI 本来就没有 CLI 参数，
        # 若不沿用，`--state` 查看会永远显示"未设"，而这份账明明是被限过的。
        # 反之调用方显式设了就听调用方的——续跑时放宽预算是常见诉求。
        if not self.budget.limits():
            saved = data.get('budget') or {}
            if isinstance(saved, dict) and any(saved.get(k) for k in BUDGET_ITEMS):
                self.budget = Budget(**{k: saved.get(k) or 0 for k in BUDGET_ITEMS})
        for rec in data.get('tasks') or []:
            try:
                t = TaskRecord(**{k: rec[k] for k in
                                  ('key', 'engine', 'query', 'facet', 'leaf_id',
                                   'hits', 'state', 'at') if k in rec})
            except TypeError:
                continue
            self.tasks.append(t)
            self._by_key[t.key] = t

    # ---------- 生命周期 ----------

    def start(self) -> 'RunState':
        ts = self._clock()
        if not self.run_id:
            seed = f'{self.query}\x1f{ts}'
            self.run_id = hashlib.sha1(seed.encode('utf-8')).hexdigest()[:12]
        if not self.created_at:
            self.created_at = _now_iso(ts)
        if not self._started_ts:
            self._started_ts = ts
        # 续跑时把上一轮的"停"清掉：否则刚起来就带着上个 reason
        self.status = 'running'
        self.stop_reason = ''
        self.stop_detail = ''
        self.stopped_at = ''
        return self

    def elapsed(self) -> float:
        """已用时（秒）。

        已收尾的运行取**收尾那一刻冻结的值**：否则同一份 run_state 今天读是 30 秒、
        明天读是 8 万秒，而"这次跑了多久"是个不该随时间漂移的事实。
        """
        if self._elapsed_frozen is not None:
            return self._elapsed_frozen
        if not self._started_ts:
            return 0.0
        return max(0.0, self._clock() - self._started_ts)

    # ---------- 任务与计数 ----------

    def should_run(self, engine: str, query: str, facet: str = '',
                   leaf_id: str = '') -> bool:
        """这条任务还要不要打。

        已完成（done / empty）的跳过：续跑时重打一遍等于把额度花在已知答案上。
        unavailable（引擎没取到数据）**不跳过**——那是当时的环境问题，
        重跑一次可能就有了；把它当"查过了"会静默丢证据。
        """
        key = task_key(engine, query, facet, leaf_id)
        rec = self._by_key.get(key)
        return not (rec and rec.state in ('done', 'empty', 'skipped'))

    def note_query(self, engine: str, query: str, hits: int, facet: str = '',
                   leaf_id: str = '', state: str = '') -> TaskRecord:
        key = task_key(engine, query, facet, leaf_id)
        hits = int(hits or 0)
        if not state:
            state = 'done' if hits > 0 else 'empty'
        rec = self._by_key.get(key)
        if rec is None:
            rec = TaskRecord(key=key, engine=engine, query=query, facet=facet,
                             leaf_id=leaf_id)
            self.tasks.append(rec)
            self._by_key[key] = rec
        rec.hits = hits
        rec.state = state
        rec.at = _now_iso(self._clock())
        self.queries_issued += 1
        self.attempts_total += 1
        self.results_collected += hits
        self.consecutive_failures = 0
        return rec

    def note_failure(self, engine: str, query: str, facet: str = '',
                     leaf_id: str = '') -> TaskRecord:
        """记一次"没取到数据"。

        **失败不占查询预算**（实测逼出来的）：第一次真跑时 `--max-queries 1`，
        arxiv 超时 → 预算当场判满 → 停，reason 写成"查询数预算用尽"。可这一趟
        一条检索都没跑成，真实情况是"引擎没取到数据"。两件事分别有各自的预算
        （queries 管成本与限流，failures 管"环境坏了还硬跑"），混用一个计数器就会
        把"环境坏了"报成"额度用完了"——正是这一版要消灭的那种误读。
        尝试次数另记在 `attempts_total`，账面上不会丢。
        """
        key = task_key(engine, query, facet, leaf_id)
        rec = self._by_key.get(key)
        if rec is None:
            rec = TaskRecord(key=key, engine=engine, query=query, facet=facet,
                             leaf_id=leaf_id)
            self.tasks.append(rec)
            self._by_key[key] = rec
        rec.state = 'unavailable'
        rec.hits = 0
        rec.at = _now_iso(self._clock())
        self.attempts_total += 1
        self.failures_total += 1
        self.consecutive_failures += 1
        return rec

    def note_round(self) -> int:
        self.rounds_done += 1
        return self.rounds_done

    # ---------- 判停 ----------

    def stop_check(self, gaps_open: int = 0, queue_empty: bool = False,
                   fatal: str = '') -> Optional[Tuple[str, str]]:
        """返回 (原因, 说明)；不该停就返回 None。

        优先级写死：**队列空 → 致命 → 预算（queries/rounds/seconds/failures）**。
        队列空排在最前，因为队列空了预算再多也没有下一个动作可做；此时说
        "查询数预算用尽"是错的，真实情况是"没得搜了"。
        """
        if queue_empty:
            if gaps_open:
                return ('no_more_tasks',
                        f'队列空，仍有 {gaps_open} 个开放缺口未关')
            return ('completed', f'队列空且无开放缺口（查询 {self.queries_issued} 次、'
                                 f'结果 {self.results_collected} 条、'
                                 f'轮次 {self.rounds_done}）')
        if fatal:
            return ('fatal_error', str(fatal))
        b = self.budget
        if b.queries and self.queries_issued >= b.queries:
            return ('budget_queries',
                    f'已发查询 {self.queries_issued}/{b.queries}'
                    f'（尝试 {self.attempts_total} 次，其中没取到数据 '
                    f'{self.failures_total} 次）')
        if b.rounds and self.rounds_done >= b.rounds:
            return ('budget_rounds',
                    f'已跑轮次 {self.rounds_done}/{b.rounds}')
        if b.seconds and self.elapsed() >= float(b.seconds):
            return ('budget_seconds',
                    f'已用 {self.elapsed():.1f}s/{float(b.seconds):.1f}s')
        if b.failures and self.consecutive_failures >= b.failures:
            return ('budget_failures',
                    f'连续 {self.consecutive_failures} 次没取到数据'
                    f'（累计失败 {self.failures_total} 次，上限 {b.failures}）')
        return None

    # ---------- 落盘 ----------

    def to_dict(self) -> Dict[str, Any]:
        return {
            'schema_version': self.schema_version,
            'run_id': self.run_id,
            'query': self.query,
            'created_at': self.created_at,
            'updated_at': self.updated_at or _now_iso(self._clock()),
            'status': self.status,
            'stop_reason': self.stop_reason,
            'stop_reason_label': stop_reason_label(self.stop_reason) if self.stop_reason else '',
            'stop_detail': self.stop_detail,
            'resumable': is_resumable(self.stop_reason) if self.stop_reason else True,
            'stopped_at': self.stopped_at,
            'started_ts': round(self._started_ts, 3),
            'elapsed_seconds': round(self.elapsed(), 3),
            'budget': self.budget.to_dict(),
            'budget_limits': self.budget.limits(),
            'queries_issued': self.queries_issued,
            'attempts_total': self.attempts_total,
            'results_collected': self.results_collected,
            'rounds_done': self.rounds_done,
            'consecutive_failures': self.consecutive_failures,
            'failures_total': self.failures_total,
            'resumed_from': self._resumed_from,
            'tasks': [t.to_dict() for t in self.tasks],
        }

    def save(self) -> Path:
        self.updated_at = _now_iso(self._clock())
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + '.tmp')
        payload = json.dumps(self.to_dict(), ensure_ascii=False, indent=2)
        with open(tmp, 'w', encoding='utf-8') as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)
        return self.path

    def finish(self, reason: str, detail: str = '', status: str = '') -> Dict[str, Any]:
        """收尾并落盘。reason 必须是 STOP_REASONS 里的键——不认识的键当场炸。

        为什么不容忍自由文本：这份字段会被报告引用、被门禁读取。允许随手写字符串，
        半年后就没人能算出"哪几次是预算停的"。要补充信息就写进 detail。
        """
        if reason not in STOP_REASONS:
            raise ValueError(f'未知停止原因 {reason!r}；'
                             f'可用：{", ".join(STOP_REASONS)}')
        meta = STOP_REASONS[reason]
        self.stop_reason = reason
        self.stop_detail = detail
        self.status = status or meta['status']
        self.stopped_at = _now_iso(self._clock())
        self._elapsed_frozen = self.elapsed()
        self.save()
        return self.summary()

    def summary(self) -> Dict[str, Any]:
        return {
            'run_id': self.run_id,
            'status': self.status,
            'stop_reason': self.stop_reason,
            'stop_reason_label': stop_reason_label(self.stop_reason) if self.stop_reason else '',
            'stop_detail': self.stop_detail,
            'resumable': is_resumable(self.stop_reason) if self.stop_reason else True,
            'queries_issued': self.queries_issued,
            'attempts_total': self.attempts_total,
            'results_collected': self.results_collected,
            'rounds_done': self.rounds_done,
            'failures_total': self.failures_total,
            'elapsed_seconds': round(self.elapsed(), 3),
            'budget': self.budget.to_dict(),
            'tasks_total': len(self.tasks),
            'tasks_done': sum(1 for t in self.tasks if t.state == 'done'),
            'tasks_empty': sum(1 for t in self.tasks if t.state == 'empty'),
            'tasks_unavailable': sum(1 for t in self.tasks if t.state == 'unavailable'),
            'path': str(self.path),
        }

    def summary_line(self) -> str:
        s = self.summary()
        head = (f'[FILES] run {s["run_id"]} · {s["status"]}'
                f'{("｜" + s["stop_reason_label"] + "：" + s["stop_detail"]) if s["stop_reason"] else ""}')
        return (f'{head} · 查询 {s["queries_issued"]}（尝试 {s["attempts_total"]}）'
                f'｜结果 {s["results_collected"]}'
                f'｜轮次 {s["rounds_done"]}｜失败 {s["failures_total"]}'
                f'｜用时 {s["elapsed_seconds"]:.1f}s'
                f'｜任务 {s["tasks_done"]}成/{s["tasks_empty"]}空/{s["tasks_unavailable"]}无数据')


def _main(argv: Optional[List[str]] = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description='查看一份 run_state.json 的实况')
    ap.add_argument('--state', required=True, help='run_state.json 文件或所在目录')
    ap.add_argument('--json', action='store_true', help='输出完整 JSON')
    a = ap.parse_args(argv)
    p = Path(a.state)
    f = p if p.suffix == '.json' else p / STATE_FILENAME
    if not f.exists():
        print(f'没有找到 {f}')
        return 1
    data = RunState._read(f)
    if a.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    st = RunState(f, resume=True)
    print(st.summary_line())
    print(f'   预算：{st.budget.limits() or "未设（不限）"}')
    if st.stop_reason:
        print(f'   为什么停：{STOP_REASONS[st.stop_reason]["why"]}')
        print(f'   能续跑：{"是" if is_resumable(st.stop_reason) else "否"}')
    return 0


if __name__ == '__main__':
    raise SystemExit(_main())
