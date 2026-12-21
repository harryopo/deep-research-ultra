"""计划 A 探针：本地 Python 能否作为 stdio MCP server 被真握手。"""
import importlib.util
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills' / 'deep-research-ultra' / 'scripts'))

from engines.mcp_client import McpSession  # noqa: E402

# server.py 用 `from mcp.server.mcpserver import MCPServer`——2.x 把 FastMCP 改名
# MCPServer，1.x 没有这个模块（server.py:7-8 的原话）。所以这两条握手探针能不能跑，
# 取决于当前解释器里装的是哪一代 mcp，不是代码对不对。
# 本机为什么停在 1.30.0：同环境 strands-agents 1.53.0 硬钉 mcp<2.0.0，
# `pip install "mcp>=2.1"` 装得上但会拆掉它。为跑通两条探针去破坏另一件在用的
# 东西，划算不过来，于是这里按条件跳过——**跳过是记账，不是放行**：
# 装了 mcp>=2.1 的机器上 skipif 自动失效、这两条照常真握手。
_HAS_MCPSERVER = importlib.util.find_spec('mcp.server.mcpserver') is not None
_MCP_SKIP_REASON = (
    '需要 mcp>=2.1（server.py 用 mcp.server.mcpserver；2.x 把 FastMCP 改名 MCPServer）。'
    '当前解释器是 mcp 1.x：同环境 strands-agents 1.53.0 钉住 mcp<2.0.0，'
    '升级会拆掉它。装好 mcp>=2.1 后本跳过自动失效。'
)
_needs_mcpserver = pytest.mark.skipif(not _HAS_MCPSERVER, reason=_MCP_SKIP_REASON)


def _session(budget: float = 25.0) -> McpSession:
    # env 用「继承进程环境」而不是 {}：本仓库对 McpSession 的唯一生产用法
    # （scripts/engines/mcp_client.py:384 get_env）就是 os.environ.copy() + 配置项。
    # 实测传 {} 时 Windows 子进程连 `import asyncio` 都过不去
    # （_overlapped → OSError [WinError 10106] WSAStartup 起不来），
    # 那是 fixture 不真实，不是握手失败——不能让探针替操作系统背锅。
    # 只摘 PYTHON* 键：PYTHONPATH 会决定子进程 import 哪个 mcp，
    # 路径上随便一个 mcp.py/mcp/ 就能把本测试测的东西换掉。SYSTEMROOT/PATH 必须留着。
    env = {k: v for k, v in os.environ.items() if not k.startswith('PYTHON')}
    return McpSession([sys.executable, str(ROOT / 'server.py')], env, budget)


BUSINESS_TOOLS = ['drux_session_start', 'drux_claim_add', 'drux_claim_verify',
                  'drux_gate_check', 'drux_stamp_issue']


@_needs_mcpserver
def test_server_hands_shake_and_lists_business_tools():
    """真握手拿到 tools/list，且列表就是计划 B 的五个业务工具。

    判据从「有 drux_ping」换成「五个业务工具齐、探针已删」：探针只是 A 阶段证明
    server 能起来的脚手架，留着它会让宿主把"能连通"当成"有业务能力"。
    """
    with _session() as s:
        assert s.open(), f'stdio 握手失败：{getattr(s, "error", "未知原因")}'
        listed = s.request('tools/list')
        assert listed, f'tools/list 无响应：{getattr(s, "error", "")}'
        # JSON-RPC 的 error 信封在 mcp_client 里照样是真值，只判「非空」的话
        # 这条断言会放它过去，让失败落到 names 上、信息指不到真正的原因。
        err = listed.get('error')
        assert not err, f'tools/list 返回 JSON-RPC error：{err} / {getattr(s, "error", "")}'
        # `or []`：server 若回 "tools": null，.get('tools', []) 给的是 None 而不是 []，
        # 推导式会抛 TypeError 并把上面攒下的 error 上下文一起弄丢。
        tools = (listed.get('result') or {}).get('tools') or []
        names = [t.get('name') for t in tools]
        assert names == BUSINESS_TOOLS, f'注册表与 TOOLS 不一致：{names}'
        assert 'drux_ping' not in names, '探针未从协议层删除'


@_needs_mcpserver
def test_cjk_argument_round_trips():
    """中文入参经 stdio 往返：出站参数与回程结果都不许乱码。

    计划 B 删了 echo 型的 drux_ping，改走 drux_claim_add 的失败路径——它会把
    session_id 原样拼进 error（`{session_id!r}` 和含该 id 的账本路径），
    于是同一次调用既验中文入参进得去、也验中文出站回得来，
    顺带确证「失败长得像失败」在真协议层仍成立（ok:false 而非 isError 伪装成功）。
    """
    probe = '边缘推理·调研 2026 年—含全角？'
    with _session() as s:
        assert s.open(), f'stdio 握手失败：{getattr(s, "error", "未知原因")}'
        got = s.request('tools/call', {'name': 'drux_claim_add',
                                       'arguments': {'session_id': probe,
                                                     'text': '中文正文也要回得来'}})
        assert got, f'tools/call 无响应：{getattr(s, "error", "")}'
        err = got.get('error')
        assert not err, f'tools/call 返回 JSON-RPC error：{err} / {getattr(s, "error", "")}'
        payload = got.get('result') or {}
        text = (payload.get('content') or [{}])[0].get('text') or ''
        # isError 是 MCP 的**工具执行层**状态，与上面的 JSON-RPC error 信封是两条正交通道：
        # 后者管协议，前者管工具自己失败。工具内部报错却把入参回显出来时
        # （mcp 2.1.1：ToolError → content=[text=str(exc)]、isError=True），
        # 只有本行能拦住这种「看起来成功的失败」——它不许靠下一条 in 断言蒙过去。
        assert not payload.get('isError'), f'工具层执行失败：收到 {text!r} / {getattr(s, "error", "")}'
        # 空 text 不是编码坏了，label 按 text 分流，别给「工具没返回内容」扣上损坏的帽子。
        damaged = '工具无返回内容' if text == '' else '中文往返损坏'
        assert probe in text, f'{damaged}：收到 {text!r} / {getattr(s, "error", "")}'
        back = json.loads(text)
        assert back['ok'] is False and back['hint'], f'不存在的 session 却回了成功形状：{back}'


import json


def test_plugin_shell_files_exist():
    for rel in ('.qoder-plugin/plugin.json', 'mcp.json', 'hooks/hooks.json'):
        assert (ROOT / rel).exists(), f'缺 {rel}'
    manifest = json.loads((ROOT / '.qoder-plugin' / 'plugin.json').read_text(encoding='utf-8'))
    assert manifest['name'] == 'deep-research-ultra'
    assert manifest['version'].startswith('7.')
    declared = json.loads((ROOT / 'mcp.json').read_text(encoding='utf-8'))
    assert 'deep-research-ultra' in declared['mcpServers']
    cfg = declared['mcpServers']['deep-research-ultra']
    # env 一旦出现就可能被宿主当成「完整替换」子进程环境：没有 SYSTEMROOT 时
    # server.py 会死在 import _overlapped（WinError 10106 Winsock 起不来），
    # 那副长相和「stdio 握手根本不可能」一模一样，会误杀整个插件方案。
    assert 'env' not in cfg, 'mcp.json 加了 env：宿主按完整替换处理会丢 SYSTEMROOT → WinError 10106'
    # args[0] 必须走插件根变量：裸 server.py 由宿主 cwd 决定，装到别处就找不到。
    assert cfg['args'][0].startswith('${QODER_PLUGIN_ROOT}'), \
        'mcp.json 的脚本路径退回相对/cwd 解析：换安装位置或宿主 cwd 就找不到 server.py'
    assert (ROOT / 'skills' / 'deep-research-ultra' / 'SKILL.md').exists(), 'skill 未下沉'


def test_stop_hook_declaration_matches_proven_form():
    """hook 声明只用宿主侧确证跑得通的写法。

    判据来自本机 6 个真实插件的 hooks.json，30 个 hook 组里：24 组**根本没有 matcher 键**，
    5 组是 'Edit|Write' 这类真正则，空串 "" 只 quality-guardian 的 Stop 一组用过
    （本仓库原来也写空串）。

    实测把这条的动机纠正了：2026-09-21 13:28 宿主带着空串 matcher 确实调起过本 hook
    （日志 raw_bytes=4473，见 docs/plans/plan-a-verification.md 的 U4），所以空串**不是**
    静默不触发，本机宿主把它当全匹配。保留本断言的理由换成两条：① 24/30 的主流写法是
    不写该键，跟多数派一致可减少宿主版本差异下的未知面；② 命令必须走
    ${QODER_PLUGIN_ROOT}——裸相对路径要靠宿主 cwd，换安装位置即失效，这条才会真咬人。
    """
    declared = json.loads((ROOT / 'hooks' / 'hooks.json').read_text(encoding='utf-8'))
    groups = declared['hooks']['Stop']
    assert groups, 'Stop 无 hook 组'
    for grp in groups:
        if 'matcher' in grp:
            assert grp['matcher'].strip(), (
                "hooks.json 写了空 matcher：实测宿主会当全匹配（13:28 那次就是它调起来的），"
                "但本机 24/30 组直接不写该键，跟多数派一致以免撞宿主版本差异"
            )
        for hook in grp['hooks']:
            cmd = hook['command']
            assert '${QODER_PLUGIN_ROOT}' in cmd, f'hook 命令未走插件根变量：{cmd}'
            # 相对路径写法（quality-guardian 的 'node hooks/x.js'）在本机没有「确实触发过」的证据，
            # 插件的 cwd 由宿主决定，一旦不是插件根就找不到脚本。
            assert not cmd.split()[-1].startswith('hooks/'), f'hook 命令用了裸相对路径：{cmd}'
