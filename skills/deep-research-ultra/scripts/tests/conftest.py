"""测试运行器自身的输出编码。

scripts/*.py 各自强制了 UTF-8 输出，但 `python -m pytest tests/`（README 里那条命令）
在 Windows 上仍以 cp936 写 stdout——断言消息里的中文全变成乱码，红字读不出来就等于
没有失败信息。这里补齐最后一道未强制的输出通道。
"""

import os
import sys

import pytest


def pytest_configure(config):
    # slow：单条就要一两分钟的重活（如 test_v688_mutate_gen 的全量变异 compile）。
    # 默认全量门禁用 -m 'not slow' 排除它们，需要时 `-m slow` 单独跑。
    config.addinivalue_line(
        'markers', 'slow: 单条一两分钟的重活，默认全量不跑')
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8')
        except (AttributeError, ValueError):
            pass


@pytest.fixture(scope='session', autouse=True)
def _isolate_quota_ledger(tmp_path_factory):
    """v6.158.32：测试期间额度库一律指向临时文件，绝不消耗/污染真实月度额度账。

    引擎的额度闸门在 reserve 时读 DRUX_QUOTA_DB；子进程（subprocess 测试）继承同一
    环境变量。session 级临时目录 pytest 自动清理。
    """
    old = os.environ.get('DRUX_QUOTA_DB')
    qdir = tmp_path_factory.mktemp('quota_ledger')
    os.environ['DRUX_QUOTA_DB'] = str(qdir / 'quota_usage.sqlite3')
    try:
        yield
    finally:
        if old is None:
            os.environ.pop('DRUX_QUOTA_DB', None)
        else:
            os.environ['DRUX_QUOTA_DB'] = old
