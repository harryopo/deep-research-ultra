"""v6.141.0：运行状态与停止原因（预算四项 + 任务去重 + 可续跑）。

这一版解决的不是"搜不到"，是"说不清为什么停"。改前的实况：一次调研结束时
唯一的记录是 stdout 上那几行 `[SEARCH] 搜索中`，既没有"发了多少次查询"，也没有
"剩下的为什么没打"。于是出现两种无法反驳的误读：
  · 跑完 = 查全了（其实查询数早已用尽，后面的叶子一条没打）；
  · 没资料 = 主题太窄（其实是引擎全被限流，每次"成功"返回空）。
所以判据要能被第三方按数字复算，而不是靠人回忆。
"""

import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from run_state import (BUDGET_ITEMS, SCHEMA_VERSION, STOP_REASONS, Budget,  # noqa: E402
                       RunState, is_resumable, stop_reason_label, task_key)


class FakeClock:
    """可推进的时钟。预算里的 seconds 若读真实时间，测试就只能靠 sleep 撑着。"""

    def __init__(self, t=1000.0):
        self.t = float(t)

    def __call__(self):
        return self.t

    def tick(self, dt):
        self.t += float(dt)


class Args:
    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)


def _mk(tmp_path, **budget):
    return RunState(tmp_path / 'run_state.json', budget=Budget(**budget),
                    query='测试主题', clock=FakeClock()).start()


# ---------- 预算四项 ----------

def test_budget_zero_means_unlimited_not_zero_quota():
    """0 必须表示"不限"。若 0 当零额度，任何默认参数都会让一次调研立刻停跑。"""
    b = Budget()
    assert b.limits() == {}
    assert set(b.to_dict()) == set(BUDGET_ITEMS)


def test_budget_from_args_reads_the_four_items():
    b = Budget.from_args(Args(max_queries=12, max_rounds=3, max_seconds=90.5,
                              max_failures=2))
    assert b.to_dict() == {'queries': 12, 'rounds': 3, 'seconds': 90.5, 'failures': 2}
    # 缺字段（老调用方/子命令）不许抛，视作不限
    assert Budget.from_args(Args()).limits() == {}


def test_budget_limits_omits_unset_items():
    """detail 里出现没设过的项，会让人以为它在起作用。"""
    assert Budget(queries=5).limits() == {'queries': 5}


# ---------- 任务键与去重 ----------

def test_task_key_is_stable_and_order_independent_of_whitespace():
    a = task_key('OpenAlex', '  transformer   pruning ', 'fact', 'L1')
    b = task_key('openalex', 'transformer pruning', 'FACT', 'L1')
    assert a == b


def test_task_key_separates_facets_and_leaves():
    """facet 并键会砍掉分面检索；leaf 并键会让第二个叶子命中数凭空变 0。"""
    base = task_key('s', 'q')
    assert base != task_key('s', 'q', 'counter')
    assert base != task_key('s', 'q', '', 'L2')


def test_should_run_skips_done_but_retries_unavailable(tmp_path):
    st = _mk(tmp_path)
    st.note_query('s', 'q1', 3)
    st.note_query('s', 'q2', 0)
    st.note_failure('s', 'q3')
    assert not st.should_run('s', 'q1')          # 有结果，不重打
    assert not st.should_run('s', 'q2')          # 查了没有，也是结论
    assert st.should_run('s', 'q3')              # 没查成 ≠ 查过了


# ---------- 计数 ----------

def test_counters_separate_results_from_queries(tmp_path):
    st = _mk(tmp_path)
    st.note_query('s', 'q1', 4)
    st.note_query('s', 'q2', 0)
    assert (st.queries_issued, st.results_collected) == (2, 4)


def test_failure_counter_resets_on_success_but_total_accumulates(tmp_path):
    """consecutive 判"现在是不是一直取不到"，total 记"这一趟坏了多少次"。"""
    st = _mk(tmp_path)
    st.note_failure('s', 'q1')
    st.note_failure('s', 'q2')
    assert (st.consecutive_failures, st.failures_total) == (2, 2)
    st.note_query('s', 'q3', 1)
    assert (st.consecutive_failures, st.failures_total) == (0, 2)


def test_empty_result_is_not_a_failure(tmp_path):
    """空返回 = 查了没有（结论）；失败 = 没查成（环境）。混记会让限流看着像没资料。"""
    st = _mk(tmp_path)
    st.note_query('s', 'q', 0)
    assert st.consecutive_failures == 0 and st.failures_total == 0
    assert st.tasks[0].state == 'empty'


# ---------- 判停优先级 ----------

def test_completed_needs_both_empty_queue_and_closed_gaps(tmp_path):
    st = _mk(tmp_path)
    assert st.stop_check(gaps_open=0, queue_empty=True)[0] == 'completed'


def test_queue_empty_with_gaps_is_no_more_tasks_not_completed(tmp_path):
    """本模块最重要的一条：把"搜不到"说成"答案齐了"是这一版要消灭的误读。"""
    st = _mk(tmp_path)
    reason, detail = st.stop_check(gaps_open=2, queue_empty=True)
    assert reason == 'no_more_tasks'
    assert '2' in detail


def test_empty_queue_outranks_budget(tmp_path):
    """队列空了，说"查询预算用尽"是错的：真实情况是没得搜了。"""
    st = _mk(tmp_path, queries=1)
    st.note_query('s', 'q', 1)
    assert st.stop_check(gaps_open=1, queue_empty=True)[0] == 'no_more_tasks'


def test_fatal_outranks_budget(tmp_path):
    st = _mk(tmp_path, queries=1)
    st.note_query('s', 'q', 1)
    assert st.stop_check(fatal='账本目录不可写')[0] == 'fatal_error'


def test_budget_precedence_is_fixed(tmp_path):
    """四项目标同时成立时顺序必须写死，否则同一份状态两人读出两种结论。"""
    clock = FakeClock()
    st = RunState(tmp_path / 'r.json', budget=Budget(queries=1, rounds=1, seconds=1),
                  query='t', clock=clock).start()
    st.note_query('s', 'q', 1)
    st.note_round()
    clock.tick(5)
    assert st.stop_check()[0] == 'budget_queries'

    st2 = RunState(tmp_path / 'r2.json', budget=Budget(rounds=1, seconds=1),
                   query='t', clock=FakeClock()).start()
    st2.note_round()
    assert st2.stop_check()[0] == 'budget_rounds'

    clock2 = FakeClock()
    st3 = RunState(tmp_path / 'r3.json', budget=Budget(seconds=2), query='t',
                   clock=clock2).start()
    clock2.tick(3)
    assert st3.stop_check()[0] == 'budget_seconds'


def test_failure_budget_fires_on_consecutive_only(tmp_path):
    st = _mk(tmp_path, failures=2)
    st.note_failure('s', 'q1')
    assert st.stop_check() is None
    st.note_failure('s', 'q2')
    reason, detail = st.stop_check()
    assert reason == 'budget_failures' and '连续 2' in detail


def test_no_stop_while_budget_has_room(tmp_path):
    st = _mk(tmp_path, queries=10)
    st.note_query('s', 'q', 1)
    assert st.stop_check(gaps_open=1, queue_empty=False) is None


# ---------- 落盘、续跑、schema ----------

def test_save_is_atomic_and_leaves_no_tmp(tmp_path):
    st = _mk(tmp_path, queries=5)
    st.note_query('s', 'q', 2)
    st.save()
    assert st.path.exists()
    assert not st.path.with_name(st.path.name + '.tmp').exists()
    data = json.loads(st.path.read_text(encoding='utf-8'))
    assert data['queries_issued'] == 1 and data['schema_version'] == SCHEMA_VERSION


def test_finish_writes_reason_and_is_read_back(tmp_path):
    st = _mk(tmp_path, queries=1)
    st.note_query('s', 'q', 1)
    st.finish('budget_queries', '已发查询 1/1')
    again = RunState(st.path, resume=True)
    assert again.stop_reason == 'budget_queries'
    assert again.status == 'stopped'
    assert again.summary()['resumable'] is True


def test_finish_rejects_free_text_reason(tmp_path):
    """这份字段会被报告和门禁读。允许随手写字符串，半年后没人能算出哪几次是预算停的。"""
    st = _mk(tmp_path)
    with pytest.raises(ValueError):
        st.finish('ran out of money')


def test_resume_clears_previous_stop_and_keeps_counters(tmp_path):
    st = _mk(tmp_path, queries=2)
    st.note_query('s', 'q', 1)
    st.finish('budget_queries', '已发查询 1/2')
    again = RunState(st.path, budget=Budget(queries=9), resume=True).start()
    assert again.stop_reason == '' and again.status == 'running'
    assert again.queries_issued == 1                  # 额度不因续跑清零
    assert again.to_dict()['resumed_from'] == st.run_id


def test_newer_schema_is_refused(tmp_path):
    p = tmp_path / 'run_state.json'
    p.write_text(json.dumps({'schema_version': SCHEMA_VERSION + 1, 'run_id': 'x'}),
                 encoding='utf-8')
    with pytest.raises(ValueError):
        RunState(p)


def test_older_schema_gets_defaults(tmp_path):
    """老 state 没有任务表/计数器也要能读：续跑是这版的全部价值所在。"""
    p = tmp_path / 'run_state.json'
    p.write_text(json.dumps({'schema_version': 0, 'run_id': 'old1',
                             'queries_issued': 7, 'status': 'stopped',
                             'stop_reason': 'completed'}), encoding='utf-8')
    st = RunState(p)
    assert st.queries_issued == 7 and st.tasks == []
    assert st.rounds_done == 0 and st.failures_total == 0


def test_summary_counts_task_states(tmp_path):
    st = _mk(tmp_path)
    st.note_query('s', 'q1', 2)
    st.note_query('s', 'q2', 0)
    st.note_failure('s', 'q3')
    s = st.summary()
    assert (s['tasks_done'], s['tasks_empty'], s['tasks_unavailable']) == (1, 1, 1)
    line = st.summary_line()
    # 查询 2 次（都是真跑成的）· 尝试 3 次（含 1 次没取到数据）——两个数必须分开
    assert '查询 2（尝试 3）' in line and '1成/1空/1无数据' in line


def test_failure_does_not_eat_query_budget(tmp_path):
    """实测逼出来的：`--max-queries 1` + 引擎超时 → 判成"预算用尽"就停了，
    可这一趟一条检索都没跑成，真实原因是"引擎没取到数据"。"""
    st = _mk(tmp_path, queries=1)
    st.note_failure('s', 'q1')
    assert st.stop_check() is None          # 失败不占查询额度
    assert (st.queries_issued, st.attempts_total) == (0, 1)
    st.note_failure('s', 'q2')
    assert st.stop_check(gaps_open=1, queue_empty=True)[0] == 'no_more_tasks'


# ---------- 停止原因表本身 ----------

def test_every_reason_has_label_status_and_why():
    for code, meta in STOP_REASONS.items():
        assert meta['label'] and meta['why']
        assert meta['status'] in ('stopped', 'failed')
        assert isinstance(meta['resumable'], bool)


def test_interrupted_is_resumable_but_fatal_is_not():
    """把"人按了停"说成"坏了"，下一步动作会完全不同（重跑 vs 接着跑）。"""
    assert is_resumable('interrupted') and not is_resumable('fatal_error')
    assert stop_reason_label('no_more_tasks') == '能搜的都搜了，缺口仍开'
    assert stop_reason_label('unknown_reason') == 'unknown_reason'   # 不编名字


def test_cli_prints_summary(tmp_path, capsys):
    import run_state as mod
    st = _mk(tmp_path, queries=3)
    st.note_query('s', 'q', 1)
    st.finish('budget_queries', '已发查询 1/3')
    assert mod._main(['--state', str(st.path)]) == 0
    out = capsys.readouterr().out
    assert '查询数预算用尽' in out
    # 看账的 CLI 没有 CLI 参数，预算必须沿用账里记的，否则永远显示"未设"
    assert 'queries' in out
    assert mod._main(['--state', str(st.path), '--json']) == 0
    assert '"stop_reason": "budget_queries"' in capsys.readouterr().out
    assert mod._main(['--state', str(tmp_path / 'nope.json')]) == 1


def test_elapsed_is_frozen_once_finished(tmp_path):
    """收尾后"这次跑了多久"是既定事实，不该随你什么时候打开账本而变大。"""
    clock = FakeClock(1_800_000_000.0)
    st = RunState(tmp_path / 'r.json', budget=Budget(), query='t', clock=clock).start()
    clock.tick(5)
    st.finish('completed', 'done')
    clock.tick(10_000)
    assert st.elapsed() == pytest.approx(5.0, abs=0.01)
    again = RunState(st.path, resume=True)
    assert again.elapsed() == pytest.approx(5.0, abs=0.01)


def test_file_budget_wins_only_when_caller_sets_none(tmp_path):
    st = _mk(tmp_path, queries=4)
    st.finish('budget_queries', 'x')
    assert RunState(st.path).budget.queries == 4          # 调用方没设 → 沿用
    assert RunState(st.path, budget=Budget(queries=50)).budget.queries == 50   # 显式放宽
