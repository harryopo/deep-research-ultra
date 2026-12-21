"""v6.156.1 的 slow 分线自检 —— 这个标记一旦被删，全量门禁会退回 40 分钟。

## 为什么这几条值一个测试文件

2026-12-16 之前十几轮"全量跑不完"的会话，主因不是 bug，是
`tests/test_v688_mutate_gen.py`：18 条测试，每条对 4 个模块全量变异并
逐个 compile，单条实测 135 秒，累计约 40 分钟。

它被当成"挂死"排查了整整一天。最后定性的判据是：
`--collect-only` 只要 0.12 秒（收集正常），单跑一条 135 秒**且通过**（不是挂）。

现在的分工是：默认门禁 `-m "not slow"` 跑 1946 项，这个文件单独 `-m slow` 跑。
这个分工**靠三处配置同时成立**，缺一处就静默失效：

- `tests/conftest.py` 注册 marker（不注册时 `-m` 会报 unknown marker 警告，但照样过滤
  —— 不过一旦升级 pytest 收紧策略就会直接 error，所以必须注册）
- `test_v688_mutate_gen.py` 模块级 `pytestmark`
- `run_all_tests.py` 的 pytest 参数里带 `-m "not slow"`

三处都是"删掉也不会报错、只会变慢"的配置。删 `pytestmark` → 门禁变 40 分钟；
删 `run_all_tests` 那条 → 门禁同样变 40 分钟；两处都删也照样"能跑"，
只是再也没人愿意等它跑完。**这种静默退化必须用测试钉住**。
"""
from __future__ import annotations

from pathlib import Path

S = Path(__file__).resolve().parents[1]
REPO = S.parents[2]
SLOW_FILE = S / 'tests' / 'test_v688_mutate_gen.py'


def _src(p: Path) -> str:
    return p.read_text(encoding='utf-8', errors='replace')


def test_mutate_gen_file_is_marked_slow():
    """重活文件必须模块级打标，否则默认门禁又会把它捡回来。"""
    src = _src(SLOW_FILE)
    assert 'pytestmark = pytest.mark.slow' in src, (
        'test_v688_mutate_gen.py 丢了 pytestmark = pytest.mark.slow：'
        '它 18 条约 40 分钟，回到默认门禁就等于把全量门禁废掉')


def test_run_all_tests_excludes_slow():
    """全量入口必须显式排除 slow —— 这是唯一让 1992 项跑得完的那一手。"""
    src = _src(REPO / 'run_all_tests.py')
    assert "'-m', 'not slow'" in src, (
        "run_all_tests.py 的 pytest 参数里没有 '-m', 'not slow'："
        '全量会重新包含 18 条 40 分钟的重活')
    # 排除标记的同时不能顺手把别的也排除掉
    assert "'not slow'" in src and "'not integration'" not in src, (
        '排除范围应只有 slow，别的标记不该被一起排除')


def test_conftest_registers_the_slow_marker():
    """marker 必须注册：未注册的 marker 现在只是警告，升级 pytest 后会直接 error。"""
    src = _src(S / 'tests' / 'conftest.py')
    assert 'addinivalue_line' in src and "'slow:" in src, (
        'conftest.py 没有注册 slow marker（addinivalue_line(..., \'slow: ...\')）')


def test_slow_file_is_not_selected_by_default_selection():
    """最后一道实证：不靠读源码，用 pytest 自己的收集器确认它被排除。

    读源码只能证明"配置写着"，这条证明"配置真的生效"——两者不是一回事。
    """
    import subprocess
    import sys

    r = subprocess.run(
        [sys.executable, '-m', 'pytest', str(SLOW_FILE), '-q',
         '-m', 'not slow', '--collect-only'],
        cwd=str(S), capture_output=True, text=True, encoding='utf-8',
        errors='replace', timeout=180,
    )
    out = (r.stdout or '') + (r.stderr or '')
    low = out.lower()
    assert 'no tests ran' in low or 'deselected' in low or '0 tests collected' in low, (
        f'默认选择竟然仍选中了 slow 文件，收集输出：{out[-400:]}')
