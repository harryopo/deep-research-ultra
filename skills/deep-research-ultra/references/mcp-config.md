# Deep Research Ultra — MCP 与外部前置安装指南

> 本文档适用于所有支持读取 `SKILL.md` 的宿主（Claude Code、Qoder、TRAE、Codex CLI 等），
> 不假设你已装好任何 MCP、外部 skill 或命令行工具。
>
> **路径约定**：`SKILL_DIR` 指本 skill 根目录（包含 `SKILL.md` 的目录）。
> 仓库内为 `skills/deep-research-ultra`；从仓库根执行时先设：
> `export SKILL_DIR=skills/deep-research-ultra`（PowerShell：`$env:SKILL_DIR = "skills\deep-research-ultra"`）。
> 已安装到宿主时设为你的实际安装目录（如 `~/.agents/skills/deep-research-ultra`、
> `~/.claude/skills/deep-research-ultra` 等）。下文命令只使用 `${SKILL_DIR}`、当前目录和
> 用户主目录占位符，不依赖某个用户名、盘符或固定安装位置。

---

## 一、为什么需要 MCP

MCP（Model Context Protocol）是让 Agent 调用外部工具和数据源的开放协议。
深度调研优先使用 MCP + 学术直连获取结构化结果，失败时按第 5 节降级。

**重要：本仓库不内置、不预装、不预配置任何 MCP 服务器。**
`npx` / `uvx` 类服务器在首次真正启动时才由包管理器联网下载；没有对应的命令时，
配置脚本会跳过对应 server，不会把"配置就绪"当成"已经装上"。

---

## 二、服务器清单

### 2.1 核心 MCP（`--core` 可配置前三个；后三个按 key 可选）

| MCP 服务器 | 启动命令（由 npx/uvx 自动拉取） | 上游仓库 | 用途 |
|---|---|---|---|
| **open-websearch** | `npx -y open-websearch@latest` | https://github.com/Aas-ee/open-webSearch | 多引擎搜索（默认 Bing；无需 Key） |
| **arxiv-mcp-server** | `uvx arxiv-mcp-server`（依赖 uv/uvx） | https://github.com/blazickjp/arxiv-mcp-server | arXiv 论文搜索与读取 |
| **paper-search-mcp-nodejs** | `npx -y paper-search-mcp-nodejs` | https://github.com/openags/paper-search-mcp | 7 个公开学术源；禁用 Sci-Hub / Google Scholar |
| **Tavily MCP** | `npx -y tavily-mcp@latest` | https://github.com/tavily-ai/tavily-mcp | AI 搜索、extract、map、crawl（需 `TAVILY_API_KEY`） |
| **Firecrawl MCP** | `npx -y firecrawl-mcp` | https://github.com/mendableai/firecrawl-mcp-server | 搜索、抓取、爬取、map（需 `FIRECRAWL_API_KEY`） |
| **Bing MCP（HasData）** | `npx -y @hasdata/bing-mcp` | https://github.com/HasData/bing-mcp | 结构化 Bing SERP（需 `HASDATA_API_KEY`） |

`paper-search-mcp-nodejs` 口径（2026-12-30 对齐 Node 版 schema）：
- 工具参数是 `query` + `maxResults` + `year`（不是旧版的 `limit`/`source`/`year_from`）。
- 默认并查 arXiv + Semantic Scholar + Crossref，按 DOI/URL/标题去重后截到 `max_results`；
  单平台失败不影响其它源。
- 只接 7 个公开源：arXiv / PubMed / bioRxiv / medRxiv / Semantic Scholar / Crossref / IACR；
  **不接入** Sci-Hub（含镜像检查）与 Google Scholar，传入相关 `source` 会被拒绝。

### 2.2 可选增强 MCP（不在本包脚本自动配置范围，按各仓库 README 安装）

| MCP 服务器 | 上游/下载地址 | 用途 |
|---|---|---|
| Brave Search MCP | https://github.com/brave/brave-search-mcp | 独立索引（需代理时可选） |
| Exa MCP | https://github.com/exa-labs/exa-mcp-server | 神经网络搜索 |
| Context7 MCP | https://github.com/upstash/Context7 | 库文档检索（也可用 `npx ctx7 setup` 或外部 context7 skill） |
| Semantic Scholar MCP | https://github.com/JackKuo666/semanticscholar-MCP-Server | 论文与引用上下文 |
| Scientific-Papers-MCP | https://github.com/benedict2310/Scientific-Papers-MCP | 多学科论文检索与引用分析 |
| Sequential Thinking MCP | https://github.com/modelcontextprotocol/servers | 分步推理 |

以上均为第三方生态项目，本仓库不打包它们；下载与安装命令以各上游仓库 README 为准。

---

## 三、首次配置（前置全部需要自己安装）

### 3.1 前置工具与 Python 依赖

| 组件 | 是否必需 | 下载/安装方式 | 验证 |
|---|---|---|---|
| Python 3.10+ | 必需 | https://www.python.org/downloads/ ；Windows 安装勾选 **Add python.exe to PATH**；Linux/macOS 可用系统包管理器或官方安装包 | `python --version` |
| Python 依赖（ddgs / curl_cffi / mcp） | 必需 | 在仓库根或设好 `SKILL_DIR` 后执行：`python -m pip install -r "${SKILL_DIR}/requirements.txt"`（Windows 可把 `python` 换成 `py -3`） | `python -c "import curl_cffi, ddgs, mcp"` |
| Node.js LTS + npm/npx | 运行 npx 类 MCP 必需 | https://nodejs.org/ （安装包自带 npm/npx）；装完重开终端 | `node --version`、`npx --version` |
| uv / uvx | arxiv MCP 必需 | `python -m pip install uv`，或 https://docs.astral.sh/uv/getting-started/installation/ | `uvx --version` |
| Git | 克隆/更新仓库、通用安装方式时可选 | https://git-scm.com/downloads | `git --version` |
| GitHub CLI（gh） | 可选 | https://cli.github.com/ | `gh --version` |
| Docker | 可选（自建 Crawl4AI / SearXNG） | https://docs.docker.com/get-docker/ | `docker --version` |
| Claude Code CLI | 可选 | https://claude.ai/code ；仅 `setup-mcp.sh --via-claude` 路线需要 | `claude --version` |

补充说明：
- `curl_cffi` 是所有引擎共用的 TLS 指纹传输层，缺它时 arXiv 等源容易返回 HTTP 406；
  `--env-check` 会把它列为硬缺失。必须安装 `requirements.txt`，不要只装 `ddgs`。
- 不需要 Claude Code CLI：默认配置直接写当前目录的 `.mcp.json`，任何能运行 Python 的宿主都能用。

### 3.2 一键配置 MCP（有 bash）

在仓库根（或设好 `SKILL_DIR` 的任意目录）执行：

```bash
python -m pip install -r "${SKILL_DIR}/requirements.txt"

# 仅配置基础 MCP（open-websearch + arxiv + paper-search），写当前目录的 .mcp.json
bash "${SKILL_DIR}/scripts/setup-mcp.sh" --core --out ./.mcp.json

# 可选：按 key 配置 Tavily / Firecrawl；或 --check / --uninstall
bash "${SKILL_DIR}/scripts/setup-mcp.sh" --tavily "$TAVILY_API_KEY" --out ./.mcp.json
bash "${SKILL_DIR}/scripts/setup-mcp.sh" --firecrawl "$FIRECRAWL_API_KEY" --out ./.mcp.json
bash "${SKILL_DIR}/scripts/setup-mcp.sh" --check --out ./.mcp.json
```

- 不传 `--out` 时默认写**当前工作目录**的 `.mcp.json`；`research.py` 读取它自己工作目录下的配置，
  换个目录运行前要么重跑，要么 `--out` 指到那个目录。
- 缺 `npx` 或缺 `uvx` 时，脚本会说明安装方式并跳过对应 server，不伪造配置。
- 需要宿主 CLI 接管时（可选）：加 `--via-claude`，此时必须已安装 Claude Code CLI。

### 3.3 Windows / 无 bash 的等价方式

`mcp_config_writer.py` 直接写 `.mcp.json`，不依赖 bash，也不依赖 `claude` 命令：

```powershell
# 在仓库根（或先把 SKILL_DIR 设为 skill 根目录的路径）
$env:SKILL_DIR = "skills\deep-research-ultra"
python "${env:SKILL_DIR}\scripts\mcp_config_writer.py" --out .\.mcp.json --server open-websearch --env DEFAULT_SEARCH_ENGINE=bing --env MODE=stdio -- npx -y open-websearch@latest
python "${env:SKILL_DIR}\scripts\mcp_config_writer.py" --out .\.mcp.json --server arxiv -- uvx arxiv-mcp-server
python "${env:SKILL_DIR}\scripts\mcp_config_writer.py" --out .\.mcp.json --server paper-search -- npx -y paper-search-mcp-nodejs@latest
python "${env:SKILL_DIR}\scripts\mcp_config_writer.py" --out .\.mcp.json --list
```

Windows 还有体检/补齐脚本（相对路径执行）：

```powershell
# 只读体检
pwsh -File .\scripts\setup-engines.ps1
# 按已设置的 key 注册 tavily/firecrawl/bing-hasdata，修正 paper-search 包名，安装 defuddle CLI
pwsh -File .\scripts\setup-engines.ps1 -Apply
```

`setup-engines.ps1` 会在缺失外部 skill / CLI 时打印各自的下载安装方式；它不会自动安装第三方 skill。

### 3.4 外部 Skill 的下载与安装（全部可选，不随本包预装）

Layer 2 的六个 skill 是可选增强：**未安装时自动跳过，不影响内置引擎开工**。
它们的上游、下载与安装方式如下（本包不内置这些 skill，也不假设你已经装过）：

| Skill | 上游/下载地址 | 安装方式（任选其一） | 未装时 |
|---|---|---|---|
| `agent-reach` | https://github.com/Panniantong/Agent-Reach ；安装说明 https://raw.githubusercontent.com/Panniantong/Agent-Reach/main/docs/install.md | 按上游 install.md：`uv tool install https://github.com/Panniantong/Agent-Reach/releases/latest/download/agent-reach.zip` 后运行 `agent-reach setup`；或按文档接入你的宿主。**不要 `pip install agent-reach`：PyPI 同名包不是本项目** | 自动跳过 |
| `last30days` | https://github.com/mvanhorn/last30days-skill | Claude Code：`/plugin marketplace add mvanhorn/last30days-skill` 后 `/plugin install last30days`；通用：`npx skills add mvanhorn/last30days-skill -g`；更多平台按上游 setup wizard 配可选 key | 自动跳过 |
| `sciverse` | https://github.com/opendatalab/Sciverse-Agent-Tools ；官方文档 https://sciverse.opendatalab.com/docs/sciverse/skills | 按官方文档安装：`/plugin marketplace add https://github.com/opendatalab/Sciverse-Agent-Tools` + `/plugin install sciverse`，或 `npx skills add https://sciverse.space`；token 可用 `pip install sciverse` 后 `sciverse auth login` 获取，或设置 `SCIVERSE_API_TOKEN`（申请页 https://sciverse.space/tokens） | 自动跳过 |
| `defuddle` | CLI：https://github.com/kepano/defuddle ；skill：https://github.com/obsidianmd/obsidian-skills（`plugins/obsidian/skills/defuddle`） | CLI：`npm install -g defuddle`（或临时 `npx defuddle parse <url> --md`）；skill 可按仓库说明安装，或把含 `SKILL.md` 的目录放入下方任一 skill 安装根 | 自动跳过（正文抓取降级） |
| `context7` | https://github.com/upstash/Context7 | `npx ctx7 setup`（CLI + Skill 模式）；或仅用 MCP：`npx -y @upstash/context7-mcp` | 自动跳过 |
| `oss-finder` | 暂无公开可验证上游（原 README 中的旧链接已 404） | 不提供编造的下载地址；可跳过，内置 GitHub/Gitee/npm/PyPI 源会兜底。若你有私有版本，把含 `SKILL.md` 的目录放入下方任一 skill 安装根即可被识别 | 自动跳过 |

**通用安装方式（适用于任何提供公开仓库的 Agent Skill）**：
- Vercel Skills CLI：`npx skills add <owner/repo> -g`（`<owner/repo>` 换成上游仓库，如 `mvanhorn/last30days-skill`）。
- GitHub CLI（需较新版本，支持 `gh skill` 时）：`gh skill install <owner/repo> <skill-name> --agent <host> --scope user`；
  旧版 gh 请用上一条或手动复制。
- 手动安装：克隆/下载上游后，把**直接包含 `SKILL.md` 的目录**拷到任一会被扫描的 skill 安装根（顶层必须是 `SKILL.md`）：
  - 项目级：`<当前工作目录>/.agents/skills`
  - 用户级：`~/.agents/skills`、`~/.claude/skills`、`~/.config/claude/skills`、`~/.trae-cn/skills`、`~/.qoder/skills`
  - 也识别 `skill_agent_<name>/SKILL.md`（部分安装器布局）与 `skill.md` 小写文件名。
- 安装后重开宿主会话，让宿主重新扫描 skill 目录。
- `--env-check` 找不到某个 skill 时会打印搜索过的目录与上面的安装提示，不会只说"缺"。

### 3.5 验证配置

```bash
# 1) 检查 MCP 配置是否存在（只回答配置态，不等于服务已连上）
python "${SKILL_DIR}/scripts/research.py" --mcp-check

# 2) 检查命令 / Python 模块 / 环境变量 / 可选 skill（缺项会带安装方式）
python "${SKILL_DIR}/scripts/research.py" --env-check

# 3) 列出全部引擎及配置就绪情况
python "${SKILL_DIR}/scripts/research.py" --list

# 4) 真实探测今天哪些引擎能出数据（MCP 首次启动会下载 npx/uvx 包，必要时先预热）
python "${SKILL_DIR}/scripts/research.py" --probe
```

如果走 `--via-claude` 路线，可再用 `claude mcp list` 查看；其它宿主直接看 `--mcp-check` 与 `--probe`。
`--list` 只是配置清单，**不要把它当"今天可用"的结论**。

---

## 四、手动配置（脚本失败或需要自定义时）

### 4.1 推荐：用 `mcp_config_writer.py` 写 `.mcp.json`

```bash
# 基础 MCP（等价于 setup-mcp.sh --core）
python "${SKILL_DIR}/scripts/mcp_config_writer.py" --out ./.mcp.json \
  --server open-websearch --env DEFAULT_SEARCH_ENGINE=bing --env MODE=stdio \
  -- npx -y open-websearch@latest
python "${SKILL_DIR}/scripts/mcp_config_writer.py" --out ./.mcp.json \
  --server arxiv -- uvx arxiv-mcp-server
python "${SKILL_DIR}/scripts/mcp_config_writer.py" --out ./.mcp.json \
  --server paper-search -- npx -y paper-search-mcp-nodejs@latest

# 查看 / 移除
python "${SKILL_DIR}/scripts/mcp_config_writer.py" --out ./.mcp.json --list
python "${SKILL_DIR}/scripts/mcp_config_writer.py" --out ./.mcp.json --remove arxiv
```

`--env KEY=value` 会把值写进配置文件；不要把真实密钥写入仓库跟踪文件。

### 4.2 直接编辑 `.mcp.json`

在项目根目录创建 `.mcp.json`（片段）：

```json
{
  "mcpServers": {
    "open-websearch": {
      "command": "npx",
      "args": ["-y", "open-websearch@latest"],
      "env": {"DEFAULT_SEARCH_ENGINE": "bing", "MODE": "stdio"}
    },
    "arxiv": {"command": "uvx", "args": ["arxiv-mcp-server"]},
    "paper-search": {"command": "npx", "args": ["-y", "paper-search-mcp-nodejs"]},
    "tavily": {
      "command": "npx",
      "args": ["-y", "tavily-mcp@latest"],
      "env": {"TAVILY_API_KEY": "<你的 Tavily Key>"}
    }
  }
}
```

### 4.3 各 server 的 `claude mcp add` 等价命令（仅装 Claude Code CLI 时可选）

```bash
# open-websearch（无需 Key）
claude mcp add open-websearch -e DEFAULT_SEARCH_ENGINE=bing -e MODE=stdio -- npx -y open-websearch@latest

# arxiv（先装 uvx：python -m pip install uv）
claude mcp add arxiv -- uvx arxiv-mcp-server

# paper-search（7 个公开源；禁用 Sci-Hub / Google Scholar）
claude mcp add paper-search -- npx -y paper-search-mcp-nodejs

# Tavily（Key 申请：https://app.tavily.com）
claude mcp add tavily -e TAVILY_API_KEY=tvly-xxxxxxxxxxxx -- npx -y tavily-mcp@latest

# Firecrawl（Key 申请：https://www.firecrawl.dev）
claude mcp add firecrawl -e FIRECRAWL_API_KEY=fc-xxxxxxxxxxxx -- npx -y firecrawl-mcp

# Bing MCP（HasData，Key 申请：https://app.hasdata.com/sign-up）
claude mcp add bing-hasdata -e HASDATA_API_KEY=your-key -- npx -y @hasdata/bing-mcp
```

### 4.4 HasData 网页抓取（可选，消耗共享额度）

```bash
# 与 bing-hasdata 共用每月额度池，由 quota_guard.py 预扣与拦截
python "${SKILL_DIR}/scripts/hasdata_scrape.py" --url https://example.com --format markdown
python "${SKILL_DIR}/scripts/hasdata_scrape.py" --url https://example.com --no-js --format markdown
python "${SKILL_DIR}/scripts/hasdata_scrape.py" --url https://example.com --no-js \
  --extract-rules '{"title":"h1"}' --output result.json
```

鉴权只读 `HASDATA_API_KEY`，出口仅 `https://api.hasdata.com/scrape/web`，拒绝 3xx 重定向。

---

## 五、降级策略与配置场景

当 MCP 不可用时（优先不限次数的源，月度限额源放链尾，超限自动跳过）：

```
优先：open-websearch MCP（多引擎，默认 Bing，无 Key）
   ↓
学术直连 / 国内不限次数源（arXiv / OpenAlex / Crossref / PubMed / 百度 SERP 等）
   ↓
补充层（月度限额，调用前 quota_guard 预扣）：yuanbao -> tavily -> firecrawl -> bing-hasdata
   ↓
宿主内置 WebSearch（若宿主提供）
   ↓ 不可用
优先级 5：ddgs Python 库（最后手段）
```

| 场景 | 推荐配置 |
|---|---|
| 零配置快速开始 | `bash "${SKILL_DIR}/scripts/setup-mcp.sh" --core`（open-websearch + arxiv + paper-search） |
| 国内无 VPN | `--core` + 国内直连源；Tavily 等按需 |
| 有 VPN | `--core` + Tavily + Firecrawl + 可选 Brave Search MCP |
| 学术深度调研 | `--core` + `curl_cffi` + 配置 `UNPAYWALL_EMAIL` / 可选 Semantic Scholar |
| 开源项目深搜 | 配 `GITHUB_TOKEN`（提升速率）；可选 `oss-finder`（需自备，见 3.4） |
| 强反爬场景 | `curl_cffi` + 可选自建 Crawl4AI（Docker：`docker pull unclecode/crawl4ai:latest`） |
| 新闻/时事 | `--core` + 可选 `last30days` skill |
| 社区口碑 | `--core` + 可选 `agent-reach` skill |

---

## 六、故障排查

### 6.1 MCP 工具没出现 / 握手失败

1. 确认配置写在运行 `research.py` 的同一目录（或同目录用了 `--out` 指过去）。
2. 重开宿主会话（多数宿主启动时缓存工具表）。
3. 先预热一次（首次 npx/uvx 要联网下包）：
   `python "${SKILL_DIR}/scripts/research.py" --mcp-check`，
   再跑 `python "${SKILL_DIR}/scripts/research.py" --probe --sources open-websearch`。
4. 配置写成了但命令不存在时不会假装成功：看 `--mcp-check` / `--env-check` 的缺项和安装提示。

### 6.2 npx 下载慢或超时

```bash
npm config set registry https://registry.npmmirror.com
# 然后手动预热对应 server，例如：
npx -y open-websearch@latest --help
```

### 6.3 uvx 未安装或 arxiv 被跳过

```bash
python -m pip install uv
# 或参考 https://docs.astral.sh/uv/getting-started/installation/
uvx --version
```

### 6.4 缺少 Python 依赖 / curl_cffi

```bash
python -m pip install -r "${SKILL_DIR}/requirements.txt"
python -c "import curl_cffi, ddgs, mcp; print('[OK]')"
```

### 6.5 Key / 额度问题

- 401/403：检查对应环境变量是否已设置、名称是否拼对（如 `TAVILY_API_KEY`）。
- 429 或额度超限：对应限额引擎会由 `quota_guard.py` 拦截并跳过，不改其它源的结果；
  查看台账：`python "${SKILL_DIR}/scripts/quota_guard.py"`。
- 注册页要求绑银行卡/信用卡的数据源直接放弃，不要为了免费额度绑卡。

### 6.6 外部 skill 未安装

`python "${SKILL_DIR}/scripts/research.py" --env-check` 会逐项列出未安装的 skill、搜索过的安装根和
下载安装方式；按 3.4 节安装后重开宿主会话即可。它们是可选增强，未装不影响基础检索。

---

## 七、与外部 Skill 的协作

MCP 服务器是数据源层，外部 skill 是数据增强层（全部可选、非预装）。两者协同工作：

| 数据源类型 | MCP 服务器 | 外部 Skill |
|---|---|---|
| 网页搜索 | Tavily / open-websearch / Firecrawl / HasData | — |
| 学术论文 | arxiv / paper-search / Semantic Scholar MCP | sciverse |
| 社交媒体 | — | agent-reach（登录态通道默认不配置） |
| 开源项目 | — | oss-finder（无公开上游，未装由内置源兜底） |
| 时效热点 | — | last30days |
| 网页内容提取 | Firecrawl / Tavily extract | defuddle |
| 库文档 | Context7 MCP | context7 |

调研主题示例：

```
Phase 1 Plan（MECE 问题树）
  Q1 性能对比 / Q2 生态 / Q3 生产案例
Phase 2 Execute（多源并行）
  Q1：Tavily 或 open-websearch + arxiv / paper-search
  Q2：open-websearch + last30days（若已安装）
  Q3：GitHub 深度搜索（内置）+ context7（若已安装）
Phase 3 Synthesize：CRAAP 评分 + 交叉验证 + CER 结构
Phase 4 Reflect：按多信号收敛，缺口回补
```

---

## 八、参考资源

- MCP 规范：https://modelcontextprotocol.io/
- Anthropic MCP 介绍：https://www.anthropic.com/news/model-context-protocol
- MCP 目录站：https://mcp.so 、https://smithery.ai 、https://www.pulsemcp.com
- 各 MCP 服务器源码：见 2.1 表内上游链接。

---

*Deep Research Ultra · MCP 与外部前置安装指南（通用宿主版）*
