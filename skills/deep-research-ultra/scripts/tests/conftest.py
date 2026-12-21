"""测试运行器自身的输出编码。

scripts/*.py 各自强制了 UTF-8 输出，但 `python -m pytest tests/`（README 里那条命令）
在 Windows 上仍以 cp936 写 stdout——断言消息里的中文全变成乱码，红字读不出来就等于
没有失败信息。这里补齐最后一道未强制的输出通道。
"""

import sys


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
