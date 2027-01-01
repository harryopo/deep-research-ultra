"""v6.164.0 回归：可移植路径 + 所有前置都要写明下载安装方式。

用户目标：这个 skill 不是只适配某台机器、某个宿主。
  - 仓库维护的产品文档与脚本里不得写死个人机器路径/用户名/固定盘符；
  - 所有前置（Python/Node/uv/CLI/MCP 包/6 个外部 skill）都必须写明下载或安装方式，
    并明确"不预装、可选、未装自动跳过"，不能默认用户已经配好；
  - 缺失提示要可直接行动（env_check 的命令/skill 缺失提示含 URL 或安装命令）；
  - README 与首页安装块不能把落点写死成单一宿主的固定目录。
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
SKILL_ROOT = SCRIPTS.parent
REPO_ROOT = SKILL_ROOT.parents[1]

BANNED_PERSONAL_PATTERNS = [
    "D:" + r"\\ai\\",
    "D:" + "/ai/",
    "C:" + r"\\Users\\" + "Admin" + "istrator",
    "C:" + "/Users/" + "Admin" + "istrator",
    "/c/Users/" + "Admin" + "istrator",
    "D:" + r"\\Miniconda3",
    "C:" + r"\\Program Files\\Git",
    "harryopo/oss-finder",
    "harryopo/agent-reach",
]


def _product_files():
    """产品文件范围：不含冻结归档 docs/dev、benchmarks、docs/plans、docs/specs 与 tests。"""
    files = [REPO_ROOT / "README.md", REPO_ROOT / "index.html",
             SKILL_ROOT / "SKILL.md", SKILL_ROOT / "requirements.txt"]
    files += sorted((SKILL_ROOT / "references").glob("*.md"))
    files += sorted((REPO_ROOT / "docs").glob("*.md"))
    files += sorted((REPO_ROOT / "docs").glob("*.txt"))
    for pattern in ("*.py", "*.sh", "*.ps1"):
        files += sorted(p for p in SCRIPTS.glob(pattern) if p.is_file())
        files += sorted(p for p in (SCRIPTS / "engines").glob(pattern) if p.is_file())
    hooks = REPO_ROOT / "hooks"
    if hooks.is_dir():
        files += sorted(p for p in hooks.rglob("*") if p.is_file())
    return [p for p in files if p.exists()]


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_product_files_have_no_personal_machine_paths():
    hits = []
    for path in _product_files():
        text = _read(path)
        for lineno, line in enumerate(text.splitlines(), 1):
            for pattern in BANNED_PERSONAL_PATTERNS:
                if re.search(pattern, line):
                    hits.append(f"{path.relative_to(REPO_ROOT)}:{lineno}: {pattern}")
    assert not hits, "产品文件仍写死个人机器路径或失效的个人仓库链接：\n" + "\n".join(hits)


def test_prerequisites_have_download_and_install_methods():
    readme = _read(REPO_ROOT / "README.md")
    skill = _read(SKILL_ROOT / "SKILL.md")
    mcp = _read(SKILL_ROOT / "references" / "mcp-config.md")
    cli_ref = _read(SKILL_ROOT / "references" / "cli-reference.md")
    guide = _read(REPO_ROOT / "docs" / "新用户密钥与配置清单.md")

    for text, label in ((readme, "README"), (skill, "SKILL"),
                        (mcp, "mcp-config"), (cli_ref, "cli-reference"),
                        (guide, "新用户清单")):
        assert "python.org" in text, f"{label} 没写 Python 下载方式"
        assert "nodejs.org" in text, f"{label} 没写 Node.js 下载方式"
        assert "python -m pip install" in text, f"{label} 没写 Python 依赖安装命令"

    assert "https://docs.astral.sh/uv" in readme and "python -m pip install uv" in readme
    assert "https://cli.github.com/" in readme and "https://docs.docker.com/get-docker/" in readme
    assert "python -m pip install -r skills/deep-research-ultra/requirements.txt" in readme
    assert "不随本包预装" in readme
    assert "3.4 节" in readme and "第 8 节" in readme

    assert "python -m pip install -r \"${SKILL_DIR}/requirements.txt\"" in skill
    assert "python -m pip install uv" in skill
    assert "可选前置" in skill and "不预装" in skill
    assert "未装自动跳过" in skill

    assert "SKILL_DIR" in mcp and "不预装" in mcp and "未安装时自动跳过" in mcp
    assert "python -m pip install -r \"${SKILL_DIR}/requirements.txt\"" in mcp
    assert "pip install uv" in mcp
    assert "https://cli.github.com/" in mcp and "https://docs.docker.com/get-docker/" in mcp

    assert "Panniantong/Agent-Reach" in guide
    assert "暂无公开可验证上游" in guide
    assert "npx skills add" in guide
    assert "python -m pip install -r skills/deep-research-ultra/requirements.txt" in guide


def test_mcp_config_lists_upstream_and_install_for_every_optional_skill():
    mcp = _read(SKILL_ROOT / "references" / "mcp-config.md")
    upstreams = [
        "https://github.com/Panniantong/Agent-Reach",
        "https://github.com/mvanhorn/last30days-skill",
        "https://github.com/opendatalab/Sciverse-Agent-Tools",
        "https://sciverse.opendatalab.com/docs/sciverse/skills",
        "https://github.com/kepano/defuddle",
        "https://github.com/obsidianmd/obsidian-skills",
        "https://github.com/upstash/Context7",
        "https://github.com/Aas-ee/open-webSearch",
        "https://github.com/tavily-ai/tavily-mcp",
        "https://github.com/blazickjp/arxiv-mcp-server",
        "https://github.com/openags/paper-search-mcp",
        "https://github.com/mendableai/firecrawl-mcp-server",
        "https://github.com/HasData/bing-mcp",
    ]
    missing = [url for url in upstreams if url not in mcp]
    assert not missing, f"mcp-config.md 缺上游/下载链接：{missing}"
    for skill in ("agent-reach", "last30days", "sciverse", "defuddle", "context7", "oss-finder"):
        assert skill in mcp, f"mcp-config.md 缺外部 skill 条目：{skill}"
    assert "暂无公开可验证上游" in mcp and "404" in mcp
    assert "paper-search-mcp-nodejs" in mcp
    assert "Sci-Hub" in mcp and "Google Scholar" in mcp and "maxResults" in mcp
    assert "14 学术平台聚合" not in mcp and "聚合 14 学术平台" not in mcp
    assert "npx -y paper-search-mcp@latest" not in mcp


def test_env_check_missing_hints_include_install_actions(monkeypatch, tmp_path):
    import env_check

    monkeypatch.setattr(env_check.shutil, "which", lambda name: None)
    expected_cmd = {
        "python": "python.org",
        "node": "nodejs.org",
        "npx": "nodejs.org",
        "npm": "nodejs.org",
        "uvx": "pip install uv",
        "gh": "cli.github.com",
        "git": "git-scm.com",
        "claude": "claude.ai/code",
        "docker": "docs.docker.com/get-docker",
    }
    for name, needle in expected_cmd.items():
        ok, detail = env_check._check_command(name)
        assert not ok, name
        assert "未找到命令" in detail and needle in detail, f"{name}: {detail}"
    for profile in env_check.PROFILES.values():
        for cmd in profile.get("commands", []):
            assert cmd in env_check.COMMAND_HINTS, f"profile 命令缺安装提示：{cmd}"
    for hint in env_check.COMMAND_HINTS.values():
        assert "http" in hint, f"安装提示缺少可访问的下载入口：{hint}"

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    expected_skill = {
        "agent-reach": "Panniantong/Agent-Reach",
        "last30days": "mvanhorn/last30days-skill",
        "sciverse": "sciverse.opendatalab.com/docs/sciverse/skills",
        "defuddle": "github.com/kepano/defuddle",
        "context7": "github.com/upstash/Context7",
        "oss-finder": "暂无公开可验证",
    }
    for name, needle in expected_skill.items():
        ok, detail = env_check._check_skill(name)
        assert not ok, name
        assert "不随本包预装" in detail and "安装方式" in detail, detail
        assert needle in detail, f"{name}: {detail}"
        assert ".qoder" in detail or "agents" in detail, detail
    for name in expected_skill:
        assert name in env_check.OPTIONAL_SKILLS
    assert "http" not in env_check.SKILL_INSTALL_HINTS["oss-finder"], \
        "oss-finder 没有公开可验证上游，不能编造链接"


def test_setup_engines_ps1_scans_host_roots_and_prints_install_links():
    ps1 = _read(SCRIPTS / "setup-engines.ps1")
    for root in (".agents\\skills", ".claude\\skills", ".config\\claude\\skills",
                 ".trae-cn\\skills", ".qoder\\skills", ".codex\\skills"):
        assert root in ps1, f"setup-engines.ps1 缺宿主 skill 根：{root}"
    assert "skill_agent_" in ps1 and "'SKILL.md'" in ps1 and "'skill.md'" in ps1
    assert "$ProjectDir = Split-Path $ScriptsDir -Parent" in ps1
    for needle in ("https://www.python.org/downloads/", "https://nodejs.org/",
                   "https://docs.astral.sh/uv/getting-started/installation/",
                   "https://cli.github.com/", "https://docs.docker.com/get-docker/",
                   "Panniantong/Agent-Reach", "sciverse.opendatalab.com/docs/sciverse/skills",
                   "github.com/upstash/Context7", "github.com/kepano/defuddle",
                   "暂无公开可验证的上游", "不随本包预装"):
        assert needle in ps1, f"setup-engines.ps1 缺安装提示：{needle}"


def test_setup_mcp_sh_mentions_prereq_installs_and_correct_package():
    sh = _read(SCRIPTS / "setup-mcp.sh")
    for needle in ("https://www.python.org/downloads/", "https://nodejs.org/",
                   "python -m pip install uv",
                   "https://docs.astral.sh/uv/getting-started/installation/",
                   "mcp_config_writer.py", "paper-search-mcp-nodejs"):
        assert needle in sh, f"setup-mcp.sh 缺安装/包名提示：{needle}"
    assert "paper-search-mcp@latest" not in sh
    assert "不预装" in sh and "首次运行" in sh


def test_readme_and_landing_install_blocks_are_host_agnostic():
    readme = _read(REPO_ROOT / "README.md")
    block = re.search(r"### 方式一.*?```bash(.*?)```", readme, re.S)
    assert block and "rm -rf" in block.group(1), "方式一安装块缺少替换式拷贝"
    assert "HOST_SKILLS_DIR" in block.group(1), "README 安装块仍写死单一宿主目录"
    assert "~/.qoder" not in block.group(1), "README 安装块还在硬编码 ~/.qoder"
    assert "https://github.com/Panniantong/Agent-Reach" in readme
    assert "暂无公开上游" in readme

    html = _read(REPO_ROOT / "index.html")
    assert "HOST_SKILLS_DIR" in html
    assert "~/.qoder/skills/deep-research-ultra" not in html
    assert "python -m pip install -r skills/deep-research-ultra/requirements.txt" in html
    assert "rm -rf" in html and "robocopy" in html and "/MIR" in html
    assert "xcopy" not in html
    assert "不随本包预装" in html or "未装自动跳过" in html
