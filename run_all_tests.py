#!/usr/bin/env python3
"""全仓测试入口：内核（scripts/tests）与插件壳（tests）两套一起跑，汇总真实总数。

背景：v6.51 收口时 REQUIRED_SECTIONS 扩容只改了内核测试的 fixture，根 tests/
的盖戳测试挂了 3 项——单跑任一套都是绿的，"绿"被两个测试根瓜分了。
此后 CHANGELOG 写的「全量 N 项」一律以本脚本的输出为准：
它报的是**通过数**，不是收集数（test_landing_page_facts 钉的是收集数，两者互补）。

v6.156.1 三次返工才把这里修对，三次都是实测推翻推断：

1. 输出不再走管道，改写临时文件。`capture_output=True` 时 Windows 上只要有孙进程
   继承 stdout 句柄且不退出，read 就永不到 EOF —— 即使 pytest 主进程早就结束了。
   2026-12-16 那轮因此「看起来在跑」，日志 0 字节，挂了 1.5 小时，没有任何线索。

2. 加墙钟上限（默认 1500s，DRUX_TEST_WALL 可调）。但**这条上限并没有解释真相**：
   实测 `[100%]` 都打出来了，全部测试都跑完了，卡的是**进程退出**那一步。
   所以上限只是兜底，不是根因修复。

3. 真正管用的是：**只认摘要，不等进程优雅退出**。摘要行（`N passed ... in Xs`）
   是唯一要的东西；一旦它出现，就把进程收掉，采用这个摘要。pytest 跑完 100%
   却在退出时挂住，不会再让整轮验收白等。

这三条各自都必要：1 解决「读不到输出」，2 解决「无限等」，3 解决「跑完了却拿不到数」。
"""
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent
SUITES = [
    ('内核 scripts/', REPO / 'skills' / 'deep-research-ultra' / 'scripts'),
    ('插件壳 tests/', REPO / 'tests'),
]

# 正常一轮 13–16 分钟（780–960s）；给 25 分钟，慢机器也不误杀。
WALL_LIMIT = float(os.environ.get('DRUX_TEST_WALL', '1500'))

# 每套的完整输出与失败清单落盘目录（.research/ 已被 .gitignore 忽略）。
# 2027-01 自评实测：全量只打印了三行汇总，首跑 4 failed 里有两个连测试名都
# 没留下来，无法复盘。从这版起：每次运行都留日志，有失败时把 FAILED 行打出来。
FAILURE_LOG_DIR = REPO / '.research' / 'test-failures'

# v6.160.0：按行锚定摘要（行首数字、行尾 in Xs），避免测试 stdout 里碰巧出现
# "3 passed in 1s" 时提前收工或把计数算重。
_SUMMARY_RE = re.compile(
    r'(?m)^\s*\d+ (?:passed|failed|skipped)(?:[,\s].*?)? in [\d.]+s\s*$')


def failure_lines(out: str):
    """从 pytest 输出里取逐条失败测试名（需配合 -rf 才会打印 FAILED 行）。"""
    hits = []
    for line in (out or '').splitlines():
        s = line.strip()
        if s.startswith('FAILED ') or s.startswith('ERROR '):
            hits.append(s)
    return hits


def _slug(label: str) -> str:
    slug = re.sub(r'[^A-Za-z0-9\u4e00-\u9fff]+', '-', label).strip('-')
    return slug or 'suite'


def save_failure_log(label: str, out: str, log_dir: Path = None,
                     ts: str = None) -> Path:
    """把一套测试的完整输出落盘，返回日志路径。

    文件名带时间戳（保留历史），同时留一份 `<slug>-latest.log` 方便直接打开。
    """
    d = Path(log_dir) if log_dir is not None else FAILURE_LOG_DIR
    d.mkdir(parents=True, exist_ok=True)
    slug = _slug(label)
    stamp = ts or time.strftime('%Y%m%d-%H%M%S')
    path = d / f'{stamp}-{slug}.log'
    path.write_text(out or '', encoding='utf-8', errors='replace')
    try:
        (d / f'{slug}-latest.log').write_text(out or '', encoding='utf-8',
                                              errors='replace')
    except OSError:
        pass
    return path


def parse_summary(out: str):
    """从 pytest -q 末尾摘要行取 (passed, failed, skipped)。三种顺序都要认：
    '885 passed in 86.4s'、'3 failed, 47 passed in 7.1s'、'966 passed, 2 skipped in 80s'。
    findall 给的是 (数字, 词)，按词归位——直接 dict() 会建成 {数字: 词}。
    skipped 单列不计入 failed：环境缺件（如 Windows 无 bash）该照实报跳过，
    混进 failed 会把"这台机器跑不了"读成"回归了"。"""
    counts = {'passed': 0, 'failed': 0, 'skipped': 0}
    # v6.160.0：只认最后一条摘要行；测试正文里打印的 "3 passed" 不再污染合计
    summary_lines = [ln for ln in (out or '').splitlines()
                     if _SUMMARY_RE.match(ln)]
    target = summary_lines[-1] if summary_lines else (out or '')
    for num, word in re.findall(r'(\d+) (passed|failed|skipped)', target):
        counts[word] = int(num)
    return counts['passed'], counts['failed'], counts['skipped']


def _read_all(fh) -> str:
    fh.seek(0)
    try:
        return fh.read().decode('utf-8', 'replace')
    finally:
        fh.seek(0, os.SEEK_END)


def run_suite(cwd: Path):
    """跑一套，返回 (退出码, 输出, 是否超时, 是否已拿到摘要就收工)。"""
    with tempfile.TemporaryFile() as fh:
        proc = subprocess.Popen(
            # -u：不缓冲。挂住那一刻要能从文件里读出已经跑到第几个测试。
            [sys.executable, '-u', '-m', 'pytest', '-q', '--tb=line', '-rf',
             '-m', 'not slow'],
            cwd=str(cwd), stdin=subprocess.DEVNULL, stdout=fh,
            stderr=subprocess.STDOUT)
        deadline = time.time() + WALL_LIMIT
        finished, timed_out = False, False
        try:
            while True:
                if proc.poll() is not None:
                    break
                if time.time() > deadline:
                    timed_out = True
                    break
                time.sleep(1.0)
                if _SUMMARY_RE.search(_read_all(fh)):
                    # 摘要到手：结论已经有了。再给最多 3 秒让它自己退干净——
                    # 退得掉就按正常退出算，退不掉才收工。没有这个宽限期，
                    # 正常跑完也会被贴上「退出有问题」，标记就没有判别力了。
                    grace = time.time() + 3.0
                    while time.time() < grace and proc.poll() is None:
                        time.sleep(0.2)
                    time.sleep(0.5)          # 让最后一点缓冲落盘
                    finished = proc.poll() is None
                    break
        finally:
            if proc.poll() is None:
                proc.kill()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    pass
        out = _read_all(fh)
    return proc.returncode, out, timed_out, finished


def main() -> int:
    total_passed = total_failed = total_skipped = 0
    parsed_all = True
    for label, cwd in SUITES:
        code, out, timed_out, finished = run_suite(cwd)
        log_path = save_failure_log(label, out)
        log_note = f'   日志：{log_path}'
        if timed_out:
            # 不计 passed/failed：pytest 没给出摘要，任何数字都是编的。
            # 但必须让整轮红 —— 挂住的验收等于没验收。
            total_failed += 1
            print(f'!! {label}: 超过 {WALL_LIMIT:.0f}s 仍未结束 —— 挂住了，'
                  f'这不是通过（也不是失败：没有摘要）')
            print(log_note)
            fails = failure_lines(out)
            if fails:
                print(f'   已出现的失败清单（{len(fails)} 条，可能不完整）：')
                for ln in fails[:30]:
                    print('   - ' + ln)
            tail = out[-2000:]
            if tail.strip():
                print('   已捕获输出的最后 2000 字：')
                print(tail)
            else:
                print('   （输出为空：连 pytest 启动都没回显）')
            print('   下一步：单独跑这套看卡在哪条，或用逐条日志定位——')
            print(f'     cd "{cwd}"')
            print('     python -u -m pytest -q --tb=line -v   '
                  '（-v 让最后开始的那条留在输出里）')
            print('   常见原因：某条测试里的 subprocess 调用没有 timeout，'
                  '在全量负载下卡在 CreateProcess；或有子进程继承了输出句柄不放。')
            continue
        passed, failed, skipped = parse_summary(out)
        if passed == 0 and failed == 0 and skipped == 0:
            parsed_all = False
            print(f'!! {label}: 解析不到 pytest 摘要（退出码 {code}）')
            print(log_note)
            print(out[-600:])
            continue
        total_passed += passed
        total_failed += failed
        total_skipped += skipped
        note = '（摘要到手后进程仍不退出，已收工）' if finished else ''
        mark = 'OK' if failed == 0 else '!!'
        tail = f', {skipped} skipped' if skipped else ''
        print(f'{mark} {label}: {passed} passed, {failed} failed{tail}{note}')
        print(log_note)
        if failed:
            fails = failure_lines(out)
            if fails:
                print(f'   失败清单（{len(fails)} 条）：')
                for ln in fails[:30]:
                    print('   - ' + ln)
                if len(fails) > 30:
                    print(f'   …… 其余 {len(fails) - 30} 条见日志')
            else:
                print('   （输出里没有 FAILED 行，见日志末尾）')
    tail = f', {total_skipped} skipped' if total_skipped else ''
    print(f'—— 全仓合计：{total_passed} passed, {total_failed} failed{tail} ——')
    return 0 if parsed_all and total_failed == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
