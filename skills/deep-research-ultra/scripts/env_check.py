"""
env_check.py — 调研环境分级清单 + 验证器

按调研场景（profile）声明所需环境，逐项验证（命令 / 环境变量 / 全局 skill / Python 模块 / 网络连通），
输出「就绪 / 缺失」报告与修复建议，作为调研启动前的原子门（exit 0=就绪，1=缺失）。

环境分级（profile）：
  minimal    — 任何调研的最小底子（Python + 内置引擎 + 网络）
  opensource — 开源项目调研（Gitee/ModelScope/arXiv 免费 API 直连，基本零配置；
               可选 GITHUB_TOKEN 提升 GitHub 深搜速率）
  academic   — 学术论文调研（arXiv 直连免费；可选 UNPAYWALL_EMAIL / Semantic Scholar key）
  full       — 全量深调研（在 academic 上加 MCP / Tavily / Firecrawl / Crawl4AI 反爬）

设计约束：
- 纯确定性检查（which / env / 目录存在 / import / TCP 连通），无 LLM
- 网络探测默认开启但可选禁用（--no-net），单项失败不中断、全部汇总
- 跨平台（Windows PowerShell 亦可用：命令探测走 shutil.which）
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import shutil
import socket
import sys
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# 环境分级定义
# ---------------------------------------------------------------------------

PROFILES: Dict[str, Dict[str, Any]] = {
    'minimal': {
        'desc': '任何调研的最小底子',
        'commands': ['python'],
        'modules': ['engines', 'curl_cffi'],
        'skills': [],
        'envs': [],
        'net': [],
    },
    'opensource': {
        'desc': '开源项目调研（Gitee/ModelScope/arXiv 免费直连，基本零配置）',
        'commands': ['python'],
        'modules': ['engines', 'curl_cffi'],
        'skills': ['oss-finder', 'agent-reach', 'sciverse'],
        # 引擎自己声明的必需项要在这里点名，否则"环境就绪"是假的：
        # gitee 无 token 时搜索端点静默返回 []，看起来像"国内没有这个仓库"
        'envs': ['GITHUB_TOKEN', 'GITEE_TOKEN'],  # 可选（提升 GitHub 深搜速率 / 解锁 Gitee）
        'net': ['github.com', 'gitee.com', 'modelscope.cn', 'arxiv.org'],
    },
    'academic': {
        'desc': '学术论文调研（arXiv 免费直连；可选 key 解锁增强）',
        'commands': ['python'],
        'modules': ['engines', 'curl_cffi'],
        'skills': ['sciverse', 'defuddle'],
        'envs': ['UNPAYWALL_EMAIL', 'GITHUB_TOKEN', 'OPENALEX_MAILTO',
                 'S2_API_KEY', 'CROSSREF_MAILTO'],
        'net': ['arxiv.org', 'api.semanticscholar.org', 'api.openalex.org', 'doi.org'],
    },
    'full': {
        'desc': '全量深度调研（MCP + Tavily/Firecrawl + Crawl4AI 反爬）',
        'commands': ['python', 'npx', 'claude'],
        'modules': ['engines', 'curl_cffi'],
        'skills': ['oss-finder', 'agent-reach', 'last30days', 'sciverse', 'defuddle', 'context7'],
        'envs': ['TAVILY_API_KEY', 'FIRECRAWL_API_KEY', 'GITHUB_TOKEN', 'UNPAYWALL_EMAIL',
                 'CRAWL4AI_URL', 'CRAWL4AI_API_TOKEN', 'OPENALEX_MAILTO',
                 'S2_API_KEY', 'CROSSREF_MAILTO', 'TENCENTCLOUD_WSA_APIKEY',
                 'HASDATA_API_KEY',
                 'GITEE_TOKEN', 'SEARXNG_URL', 'EPO_OPS_KEY', 'EPO_OPS_SECRET'],
        'net': ['github.com', 'gitee.com', 'modelscope.cn', 'arxiv.org', 'api.semanticscholar.org',
                'api.openalex.org', 'app.tavily.com', 'www.firecrawl.dev'],
    },
}

# 可选项目（缺失只警告，不阻断启动）
# GITEE_TOKEN / SEARXNG_URL 是"少一条源"而不是"开不了工"：缺它们时闸门仍能以
# 出数据的引擎数 ≥3 放行，所以列进可选，别让一次正常调研被单条国内源卡死。
OPTIONAL_ENVS = {'GITHUB_TOKEN', 'UNPAYWALL_EMAIL', 'CRAWL4AI_URL', 'CRAWL4AI_API_TOKEN',
                 'TAVILY_API_KEY', 'FIRECRAWL_API_KEY', 'OPENALEX_MAILTO',
                 'S2_API_KEY', 'CROSSREF_MAILTO', 'TENCENTCLOUD_WSA_APIKEY',
                 'HASDATA_API_KEY',
                 'GITEE_TOKEN', 'SEARXNG_URL', 'EPO_OPS_KEY', 'EPO_OPS_SECRET'}

# 缺失时要说清后果，否则用户只在并发撞限流后才知道有这档配置
ENV_HINTS = {
    'OPENALEX_MAILTO': ('OpenAlex 匿名请求不进 polite pool，多子 Agent 并发时极易 429；'
                        '设为你的邮箱即可显著提升配额'),
    'S2_API_KEY': ('Semantic Scholar 匿名共享限流常直接拒绝（实测工具报 429/失败）；'
                   '有免费 key 后更稳，设为 S2_API_KEY'),
    'CROSSREF_MAILTO': ('Crossref 公共池 5 请求/秒、并发 1；填邮箱进 Polite 池可到 '
                        '10 请求/秒、并发 3'),
    'TENCENTCLOUD_WSA_APIKEY': ('元宝搜索（腾讯云 WSA）API Key；缺则 yuanbao 引擎不可用，'
                                '免费额度以腾讯云活动页为准'),
    'HASDATA_API_KEY': ('Bing MCP（HasData）API Key；缺则 bing-hasdata 不可用。'
                        '免费 1,000 credits/月≈100 次 Bing 调用，无需绑卡；每成功调用 10 credits'),
}

# Python 模块同理：只报"import 失败"等于没报——Lead 看不出这会污染哪些源的判据
MODULE_HINTS = {
    'curl_cffi': ('所有引擎共用的 TLS/JA3 指纹伪装缺失，HTTP 全部裸走 urllib。实测同一批 '
                  'arXiv URL：urllib 一律 HTTP 406（连几十秒前刚返回过的查询也一样），'
                  '装上千篇一律放行；国内平台同理回 403。此时"指定引擎没结果"多半是传输层被拦，'
                  '不是主题没资料。修复：pip install curl_cffi，或统一执行 '
                  'python -m pip install -r requirements.txt'),
}

# 命令缺失时给可执行的下载安装入口（不再只说"请安装后重试"）
COMMAND_HINTS = {
    'python': ('安装 Python 3.10+：https://www.python.org/downloads/ '
               '（Windows 安装时勾选 Add python.exe to PATH；装完重开终端）'),
    'node': '安装 Node.js LTS：https://nodejs.org/（安装包自带 npm 与 npx）',
    'npx': '安装 Node.js LTS：https://nodejs.org/（自带 npm/npx；装完重开终端）',
    'npm': '安装 Node.js LTS：https://nodejs.org/（自带 npm 与 npx）',
    'uvx': ('安装 uv：python -m pip install uv，或参考 '
            'https://docs.astral.sh/uv/getting-started/installation/；验证 uvx --version'),
    'gh': '可选：GitHub CLI 安装说明 https://cli.github.com/',
    'git': '安装 Git：https://git-scm.com/downloads',
    'claude': '可选：Claude Code CLI 安装说明 https://claude.ai/code（仅 --via-claude 路线需要）',
    'docker': '可选：Docker 安装说明 https://docs.docker.com/get-docker/',
}

# 外部 skill 全是可选前置，不是随本 skill 预装；缺失时给出各自的下载与安装方式。
# oss-finder 暂无公开可验证上游（旧链接 404），明确标出并说明内置源兜底，不能编造地址。
SKILL_INSTALL_HINTS = {
    'agent-reach': ('上游 https://github.com/Panniantong/Agent-Reach ；'
                    '安装说明 https://raw.githubusercontent.com/Panniantong/Agent-Reach/main/docs/install.md '
                    '（需 uv；勿从 PyPI 安装同名包）'),
    'last30days': ('上游 https://github.com/mvanhorn/last30days-skill ；'
                   'Claude Code 可用 /plugin marketplace add mvanhorn/last30days-skill 后 '
                   '/plugin install last30days，通用方式 npx skills add mvanhorn/last30days-skill -g'),
    'sciverse': ('上游 https://github.com/opendatalab/Sciverse-Agent-Tools ；'
                 '按 https://sciverse.opendatalab.com/docs/sciverse/skills 安装 skill，'
                 '或 pip install sciverse 后运行 sciverse auth login 获取 token'),
    'defuddle': ('CLI 安装：npm install -g defuddle（或 npx defuddle parse <url> --md）；'
                 '上游 https://github.com/kepano/defuddle ；skill 可从 '
                 'https://github.com/obsidianmd/obsidian-skills 获取后放入任一 skill 根'),
    'context7': ('上游 https://github.com/upstash/Context7 ；'
                 '运行 npx ctx7 setup（CLI + Skill）或使用 MCP 包 npx -y @upstash/context7-mcp'),
    'oss-finder': ('暂无公开可验证的上游（仓库旧链接已 404）；跳过不影响基础检索，'
                   '内置 GitHub/Gitee/npm/PyPI 源兜底；如有私有版本，把含 SKILL.md 的目录放入任一 skill 根'),
}
OPTIONAL_SKILLS = {'agent-reach', 'last30days', 'sciverse', 'context7', 'defuddle',
                   'oss-finder'}
OPTIONAL_COMMANDS = {'claude', 'npx', 'uvx', 'node', 'docker'}
# 网络探测主机全部视为可选（单点不通只告警，不阻断——调研可走降级链）
OPTIONAL_NET_HOSTS = True


@dataclass
class CheckItem:
    """单项验证结果"""
    category: str            # command/env/skill/module/net
    name: str
    ok: bool
    detail: str = ''
    optional: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {'category': self.category, 'name': self.name,
                'ok': self.ok, 'detail': self.detail, 'optional': self.optional}


@dataclass
class EnvReport:
    """环境验证报告"""
    profile: str
    checks: List[CheckItem] = field(default_factory=list)
    net_skipped: bool = False

    @property
    def missing(self) -> List[CheckItem]:
        return [c for c in self.checks if not c.ok and not c.optional]

    @property
    def warnings(self) -> List[CheckItem]:
        return [c for c in self.checks if not c.ok and c.optional]

    @property
    def ready(self) -> bool:
        return len(self.missing) == 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            'profile': self.profile,
            'ready': self.ready,
            'missing': [c.to_dict() for c in self.missing],
            'warnings': [c.to_dict() for c in self.warnings],
            'checks': [c.to_dict() for c in self.checks],
            'net_skipped': self.net_skipped,
        }


# ---------------------------------------------------------------------------
# 单项探测
# ---------------------------------------------------------------------------

def _check_command(name: str) -> Tuple[bool, str]:
    exe = shutil.which(name)
    if exe:
        return True, exe
    hint = COMMAND_HINTS.get(name)
    return False, (f'未找到命令 {name}（{hint}）' if hint else f'未找到命令 {name}（请安装后重试）')


def _check_module(name: str) -> Tuple[bool, str]:
    try:
        importlib.import_module(name)
        return True, f'import {name} OK'
    except Exception as e:
        hint = MODULE_HINTS.get(name)
        if hint:
            return False, hint
        return False, f'import {name} 失败：{e}'


def _check_env(name: str) -> Tuple[bool, str]:
    v = os.environ.get(name, '').strip()
    if v:
        return True, f'{name} 已配置（{v[:12]}...）' if len(v) > 12 else f'{name} 已配置'
    hint = ENV_HINTS.get(name)
    return False, (f'缺少环境变量 {name} — {hint}' if hint else f'缺少环境变量 {name}')


def _check_skill(name: str) -> Tuple[bool, str]:
    """全局 skill 装没装——根清单只有一份（skill_engines），这里不再另写一遍。

    判"未找到"时要说清找过哪些根：用户会照着提示往某个目录里装，
    而那个目录如果不被扫描，装完还是"未找到"。
    """
    from engines.skill_engines import (
        _candidate_skill_directories,
        _get_skill_directories,
        skill_install_path,
    )

    found = skill_install_path(name)
    if found:
        return True, str(found)
    searched = '、'.join(str(p) for p in _get_skill_directories())
    if searched:
        roots_note = f'找过：{searched}'
    else:
        candidates = '、'.join(str(p) for p in _candidate_skill_directories())
        roots_note = f'当前没有已存在的 skill 安装根；可任选其一创建并放入含 SKILL.md 的目录：{candidates}'
    install_hint = SKILL_INSTALL_HINTS.get(
        name, '在宿主中安装该 skill，或把含 SKILL.md 的目录放入上面任一 skill 根')
    return False, (f'全局 skill 未找到 {name}；{roots_note}。'
                   f'这是可选前置、不随本包预装；没装不影响开工'
                   f'（[AGENT] 那一档改用宿主内置 WebSearch/WebFetch）。'
                   f'安装方式：{install_hint}')


def _check_net(host: str, timeout: float = 3.0) -> Tuple[bool, str]:
    """直连探测：只回答"这条探测路径通不通"，不回答"引擎取不取得到数据"。

    v6.66：失败时的措辞刻意不再断言引擎不可用。实测反例——env_check 报
    github.com:443 不可达的同时，--probe 里 github-deep-search 与
    github-code-search 各出 5 条。原因是引擎可以走 API / 代理 / 其他出口，
    而 3 秒 socket 超时对跨境链路也偏短，抖动一次就被记成"不通"。

    一条假阴性会让人直接放弃整条数据源主线（GitHub 深搜是招牌能力之一），
    **比不做预检更糟**。所以这里只陈述探测结果，结论交给 --probe。
    """
    try:
        with socket.create_connection((host, 443), timeout=timeout):
            return True, f'{host}:443 连通'
    except Exception as e:
        return False, (f'{host}:443 直连探测失败（{e.__class__.__name__}）'
                       f'——只说明这条探测路径不通，引擎可能走 API/代理等其他通道')


# ---------------------------------------------------------------------------
# 主验证入口
# ---------------------------------------------------------------------------

def run_env_check(profile: str = 'full', include_net: bool = True,
                  timeout: float = 3.0) -> EnvReport:
    """执行指定 profile 的环境验证。"""
    cfg = PROFILES.get(profile, PROFILES['full'])
    report = EnvReport(profile=profile)

    for cmd in cfg.get('commands', []):
        ok, detail = _check_command(cmd)
        report.checks.append(CheckItem('command', cmd, ok, detail,
                                       optional=cmd in OPTIONAL_COMMANDS))

    for mod in cfg.get('modules', []):
        ok, detail = _check_module(mod)
        report.checks.append(CheckItem('module', mod, ok, detail))

    for env in cfg.get('envs', []):
        optional = env in OPTIONAL_ENVS
        ok, detail = _check_env(env)
        report.checks.append(CheckItem('env', env, ok, detail, optional=optional))

    for skill in cfg.get('skills', []):
        ok, detail = _check_skill(skill)
        report.checks.append(CheckItem('skill', skill, ok, detail,
                                       optional=skill in OPTIONAL_SKILLS))

    if include_net:
        for host in cfg.get('net', []):
            ok, detail = _check_net(host, timeout)
            # v6.3：网络不通只告警（降级链兜底），不阻断启动
            report.checks.append(CheckItem('net', host, ok, detail, optional=True))
    else:
        report.net_skipped = True

    return report


def _env_guide(name: str) -> str:
    """缺的配置"去哪拿 + 解锁什么"。真值表在 probe.CONFIG_GUIDE，这里只借不抄。"""
    try:
        from probe import CONFIG_GUIDE
    except Exception:
        return ''
    return CONFIG_GUIDE.get(name, '')


def _degrade_lines(report: EnvReport) -> List[str]:
    """可选缺失分两类各说代价：主数据源不通 ≠ 没配增强项，揉成一个 N 就没法行动。"""
    dead = [c for c in report.warnings if c.category == 'net']
    rest = [c for c in report.warnings if c.category != 'net']
    lines: List[str] = []
    if dead:
        lines.append(f'  [WARN] 直连探测失败 {len(dead)} 个主机：'
                     + '、'.join(c.name for c in dead))
        lines.append('     → 这只是"直连 443 这条路径"不通，**不代表对应引擎取不到数据**'
                     '（实测反例：env_check 报 github.com 不通的同时，--probe 里 '
                     'github-deep-search 正常出 5 条）。引擎可走 API/代理/其他出口。')
        lines.append('     → **以 `research.py --probe` 为准**：它真发一次查询，'
                     '这才是"今天出不出得来数据"的唯一判据')
    if rest:
        lines.append(f'  [WARN] 缺增强 {len(rest)} 项（每少一项就少一块能力）：')
        for c in rest:
            detail = c.detail
            if c.category == 'env' and detail == f'缺少环境变量 {c.name}':
                guide = _env_guide(c.name)
                if guide:
                    detail = f'{detail}｜去哪拿：{guide}'
            lines.append(f'     - {c.name}：{detail}')
    return lines


def format_report(report: EnvReport, verbose: bool = False) -> str:
    """格式化报告（控制台友好）。"""
    lines = [f'== 环境验证报告（profile: {report.profile}）==']
    if report.profile in PROFILES:
        lines.append(f'   {PROFILES[report.profile]["desc"]}')
    lines.append('')
    for c in report.checks:
        mark = '[OK]' if c.ok else ('[WARN]' if c.optional else '[FAIL]')
        tag = {'command': '命令', 'env': '环境变量', 'skill': '全局skill',
               'module': '模块', 'net': '网络'}.get(c.category, c.category)
        line = f'  {mark} [{tag}] {c.name}'
        if verbose or (not c.ok):
            line += f' — {c.detail}'
        lines.append(line)
    lines.append('')
    if report.missing:
        lines.append(f'[FAIL] 缺失 {len(report.missing)} 项，尚未就绪：')
        for c in report.missing:
            lines.append(f'    - {c.name}: {c.detail}')
        lines.append('   修复：按上方提示安装对应命令/依赖或执行 python -m pip install -r requirements.txt；'
                     'MCP 未配置可跑 setup-mcp.sh --core（无 bash 用 mcp_config_writer.py），'
                     '装完重跑 --env-check')
    else:
        if report.net_skipped:
            lines.append('[INFO] 本次 --no-net 跳过了网络探测，数据源连通性未验证')
        degrade = _degrade_lines(report)
        if degrade:
            lines.append('[WARN] 就绪（核心项全过），但下面这些不是零代价：')
            lines.extend(degrade)
        elif report.net_skipped:
            lines.append('[OK] 就绪（核心项全过；连通性未验证）')
        else:
            lines.append('[OK] 环境完全就绪')
    return '\n'.join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _main(argv: Optional[List[str]] = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    parser = argparse.ArgumentParser(description='调研环境分级清单 + 验证器')
    parser.add_argument('--profile', choices=list(PROFILES.keys()), default='full',
                        help='调研场景（minimal/opensource/academic/full）')
    parser.add_argument('--no-net', action='store_true', help='跳过网络连通性探测')
    parser.add_argument('--json', action='store_true', help='输出 JSON')
    parser.add_argument('--verbose', action='store_true', help='显示全部项详情')
    opts = parser.parse_args(args)

    report = run_env_check(opts.profile, include_net=not opts.no_net)
    if opts.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(format_report(report, opts.verbose))
    return 0 if report.ready else 1


if __name__ == '__main__':
    from console import force_utf8
    force_utf8()
    sys.exit(_main())