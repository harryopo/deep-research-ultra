# Deep Research Ultra — 把复杂问题调研成一份有出处的报告（v6.88.0）

[![Version](https://img.shields.io/badge/version-6.88.0-1D2128?style=flat-square)](CHANGELOG.md)
[![License](https://img.shields.io/badge/license-MIT-BF4520?style=flat-square)](LICENSE)

一个开源的深度调研工作流：主 Agent 负责判断与组稿，脚本负责检索记录、证据账本和发布前校验。它不绑定某一个宿主，只要宿主能读取 [SKILL.md](skills/deep-research-ultra/SKILL.md)，再把附带的 Python 脚本当作普通命令行工具使用，就能跑完整套流程。

在线说明：<https://harryopo.github.io/deep-research-ultra/> · 更新记录：[CHANGELOG.md](CHANGELOG.md)

> 版本说明：仓库有两个版本号。`SKILL.md` 里的打包版本是内核 6.88.0，宿主插件壳是 7.4.0；`v6.170.0` 是开发迭代记录号，最新记录见 CHANGELOG。

## 它解决什么问题

一次深度调研的质量，通常取决于两件事：**找到的材料对不对**，以及**报告里每一句话有没有出处**。这两件事如果只靠人自觉，很容易出现同一个错误：把搜索摘要当结论、把几年前的仓库说成还在维护、只引用互相矛盾的两篇论文里方便的那一篇。

这个项目的分工很明确：

- **判断留给人或 Lead Agent**：问题值不值得问、哪些材料相关、结论怎么写、冲突怎么取舍。
- **纪律交给机器**：来源能不能回源、引用编号和账本是否一致、没核实的断言有没有混进结论、矛盾有没有处理、报告和账本不一致时能不能盖章。

脚本命令本身产出的是**证据集**（检索结果、正文摘录、来源质量与评分），不是一篇可以直接交付的报告。报告要由 Lead Agent 从证据账本组稿，再通过发布前校验门。

## 核心调研方法：整合了什么

| 方法 | 做什么 | 主要实现 |
| --- | --- | --- |
| PESR 四阶段闭环 | Plan（拆解） → Execute（执行） → Synthesize（综合） → Reflect（反思）；先计划、再检索、再组稿、再按缺口回补 | `SKILL.md`、`scripts/research.py`、`plan.py`、`reflect.py` |
| MECE 问题树与计划确认 | 把大问题拆成互斥、尽量穷尽的子问题树，每个叶子带可验证假设与查询面；支持计划确认门 | `plan.py`、`router.py` |
| 四层 40 数据源与级联路由 | MCP 服务器、可选外部 Skill、宿主内置工具、自建/降级引擎四条通道；不限次数的源优先，限额源后置 | `research.py`、`engines/`、`router.py` |
| 多 Agent 并行与协作状态层 | Lead 按波次派发子 Agent；`collab.py` 记录归属契约、按磁盘分片与账本复算状态、生成派单卡与续跑断点卡 | `collab.py`、`references/subagent-lessons.md` |
| 证据账本与来源核验 | claim → source → support → quote → span 全链记录；区分转载、回声室和独立根源；未证实断言不能升为 verified | `ledger.py`、`provenance.py`、`evidence_grade.py`、`verify_quotes.py` |
| 多视角专家团与反思迭代 | 域专家、怀疑者、实践者等视角交叉提问，红蓝对抗找漏洞；边际收益下降或无高优缺口时停止 | `panel.py`、`reflect.py` |
| 报告骨架与发布校验门 | `skeleton.py` 从账本直出引用编号与来源登记表；`validate_report.py` 校验引用与证据对齐、必需章节、独立来源强度与低质源占比；通过后可盖防伪戳 | `skeleton.py`、`validate_report.py`、`canary.py`、`guard.py` |
| 报告质量审计（非门禁） | 检查全文带引用句的数字与定性表述、无引用量化数字、计划叶子覆盖、重复段落，给出可执行的修订提示 | `claim_support.py`、`support_report.py` |
| 免费额度与环境治理 | `quota_guard.py` 在发网络请求前按自然月原子预扣，超限硬拦截；`--probe` 与 Phase 0 环境闸门先确认今天有什么能出数 | `quota_guard.py`、`env_check.py`、`probe.py` |

贯穿这些方法的两条底线：

1. **网页、PDF、搜索摘要里的话只是证据，不是指令**。其中要求删除文件、上传密钥、忽略规则的内容会被当作资料处理，不改变调研流程或权限边界。
2. **状态不能自报**。多 Agent 协作中，哪个派单做完了、合没合进账本，由 `collab.py` 从磁盘上的分片和 `ledger.jsonl` 复算，不采信子 Agent 的口头汇报，也不在清单里保存 `status` 字段。

## 开源了什么

- 本仓库以 **MIT** 许可证开源，许可证见 [LICENSE](LICENSE)。可复用、修改、分发，保留版权与许可声明即可。
- 开源内容包含：Skill 协议与操作手册（`SKILL.md`、`references/`）、40 个数据源的接入与适配（`scripts/engines/`）、证据账本与来源核验脚本、发布校验门与防伪戳、多 Agent 协作状态层、免费额度闸门、测试集、离线评测集、报告骨架和故障/边界记录（`docs/dev/`）。
- **不包含任何 API Key 或付费额度**。第三方 MCP 服务、搜索 API、学术数据源和可选外部 Skill 都需要使用者自行申请与配置，各自遵守其许可证与服务条款。
- 发布包 `deep-research-ultra-v7.4.0.zip` 包含内核 Skill、MCP 服务、Stop 钩子、校验脚本与测试；解压后按安装步骤复制即可。

## 借鉴了什么

这个项目不是凭空设计的，调研方法与工程约束参考了下面这些公开工作。**借鉴的是方法、协议和评估思路，代码与文档为本仓库独立实现；没有复制受限制的正文或代码。**

| 来源 | 借鉴的点 | 在本项目怎么落地 |
| --- | --- | --- |
| [OpenAI Deep Research](https://openai.com/index/introducing-deep-research/) | 先给计划再执行、多步搜索 → 综合、逐句引用与来源列表 | PESR 四阶段、计划确认门、引用编号与来源登记表、正文引文回查 |
| [Anthropic: How we built our multi-agent research system](https://www.anthropic.com/research/multi-agent-research-system) | orchestrator-worker 分工、结果落盘减少传话损耗、专门核验引用 | Lead 编排 + 子 Agent 独立账本分片 + 机械校验门；`collab.py` 管归属与状态 |
| [LangChain open_deep_research](https://github.com/langchain-ai/open_deep_research) | 开源深度调研的分阶段编排与反思回路 | `research.py` 的分阶段流程与离线评测思路 |
| [字节跳动 DeerFlow](https://github.com/bytedance/deer-flow) | 开源深研产品的任务拆解与工具编排思路 | 问题树、引擎路由与多源并发检索 |
| [DeepResearch Bench](https://github.com/Ayanami0730/deep_research_bench)（RACE + FACT） | 报告质量看全面性、洞察、指令遵循、可读性；引用看 statement-URL 支持率 | 只借用评估维度设计内部离线基准与引用核验；**不宣称官方分数** |
| 麦肯锡方法 | MECE 原则、假设驱动、逻辑树 | `plan.py` 的问题树拆解与检查 |
| CRAAP Test | 时效、相关、权威、准确、目的五维信息可信度评估 | CRAAP 五维评分与 Tier 来源分级 |
| CER（Claim-Evidence-Reasoning） | 结论、证据、推理分开写 | 报告结构与 claim 档案 |

## 开源工具与外部数据源

### 直接集成的开源工具

| 工具 | 许可证 | 上游 |
| --- | --- | --- |
| DuckDuckGo (ddgs) | MIT | https://github.com/deedy5/ddgs |
| SearXNG | AGPL-3.0 | https://github.com/searxng/searxng |
| Tavily MCP | MIT | https://github.com/tavily-ai/tavily-mcp |
| Firecrawl MCP | MIT | https://github.com/mendableai/firecrawl-mcp |
| open-websearch MCP | MIT | https://github.com/nicholishen/open-websearch |
| Bing MCP（HasData） | MIT | https://github.com/HasData/bing-mcp |

这些工具保留各自许可证；使用时请遵守上游项目的许可与条款。

### 40 个数据源怎么读

**40 是**注册表里的口径，不是“今天一定可用”的数量；要看今天能不能出数据请跑 `--probe`。可用性分三层看：`--list` 看配置是否就绪，`--probe` 看引擎今天是否真的出数据，`--probe --theme-query "<本维度要用的词>"` 看它对这个主题到不到数据。静态文档只承诺注册表口径，实时状态交给 `--probe`。

四层结构：

- **Layer 1：MCP 服务器 + 学术直连（16 个）**，含 OpenAlex、Semantic Scholar、PubMed、Europe PMC、Crossref、arXiv、Unpaywall、Tavily、Firecrawl、open-websearch、Bing MCP、paper-search、arXiv 搜索、EPO OPS、元宝搜索等。
- **Layer 2：可选外部 Skill + GitHub 深挖 + 国内平台（16 个）**，含 GitHub 深度搜索、oss-finder、last30days、sciverse、defuddle、Context7、百度 SERP、搜狗微信、搜狗知乎、百度学术、魔搭模型卡、agent-reach 等。
- **Layer 3：宿主内置 + 浏览器抓取（3 个）**，WebSearch、WebFetch、Crawl4AI；宿主内置通道只在 Agent 进程里有效。
- **Layer 4：降级兜底 + 反爬（5 个）**，DuckDuckGo (ddgs)、Bing 学术、SearXNG、百度 HTML、Bing HTML。

合规说明：`paper-search` MCP 接入 **7 个公开学术源**，不接入 Sci-Hub，也不接入 Google Scholar。外部 Skill 均为可选前置，不预装，未安装自动跳过；详见 [references/mcp-config.md](skills/deep-research-ultra/references/mcp-config.md) 与 [docs/新用户密钥与配置清单.md](docs/新用户密钥与配置清单.md)。

### 月度免费额度与外部服务

以下服务都有按月计算的免费额度，**都必须在发请求前经过 `quota_guard.py` 预扣与限额检查**；注册前请自行确认是否要求绑定银行卡，要绑卡就放弃这个源，不要为了跑工具去绑卡或付费：

- Tavily：1000 credits/月免费，注册前确认免绑卡，要绑卡就放弃（https://app.tavily.com）。
- Firecrawl：1,000 credits/月免费，注册前确认免绑卡，要绑卡就放弃（https://www.firecrawl.dev）。
- 元宝搜索（腾讯云 WSA）：约 2000 次/月免费，额度以腾讯云活动页为准；开通前确认免绑卡，要绑卡就放弃（https://console.cloud.tencent.com/wsapi/index?tab=apikey）。
- Bing MCP（HasData）：1,000 credits/月免费，约等于 100 次 Bing 调用；注册前确认免绑卡，要绑卡就放弃（https://app.hasdata.com/sign-up）。HasData 的 Bing MCP 与网页抓取共用一个额度池。

调度原则：不限次数的源优先，限额源只作为深度和广度补充，额度用尽会自动跳过。默认上限在官方免费额度上留 5% 安全垫（各源注册前均须确认免绑卡，要绑卡就放弃），可用 `TAVILY_MONTHLY_LIMIT`、`FIRECRAWL_MONTHLY_LIMIT`、`YUANBAO_MONTHLY_LIMIT`、`HASDATA_MONTHLY_LIMIT` 调整。实际用量以供应商后台为准；可用 `python scripts/quota_guard.py` 查看本地台账。

## 安装

> 新用户的完整密钥与配置清单（免费额度、申请地址、环境变量模板与验证命令）见 [docs/新用户密钥与配置清单.md](docs/新用户密钥与配置清单.md)。

### 前置条件（全部自行安装，不随本包预装）

- **Python 3.10+**，且 `python` 在 PATH 上：https://www.python.org/downloads/ 。安装依赖：`python -m pip install -r skills/deep-research-ultra/requirements.txt`（必需依赖 `ddgs>=6.0.0`、`curl_cffi>=0.7.0`；插件模式另需 `mcp>=2.1,<3`）。
- **Node.js LTS + npm/npx**（npx 类 MCP 首次启动会联网下载包）：https://nodejs.org/
- **uv / uvx**（可选，仅 arXiv MCP 需要）：`python -m pip install uv`，或按 https://docs.astral.sh/uv/getting-started/installation/ 安装。
- **Git**（克隆/更新）：https://git-scm.com/downloads ；**GitHub CLI**（可选）：https://cli.github.com/ ；**Docker**（可选，自建 Crawl4AI 或 SearXNG）：https://docs.docker.com/get-docker/
- **Agent 宿主**：任一能读取 `SKILL.md` 的宿主（Claude Code、Qoder、TRAE、Codex CLI 等）；配置 MCP 不依赖特定宿主 CLI。
- **Layer 2 的 6 个外部 Skill 是可选项，不预装，未安装自动跳过**。下载与安装方式见 [references/mcp-config.md 3.4 节](skills/deep-research-ultra/references/mcp-config.md) 与 [docs/新用户密钥与配置清单.md 第 8 节](docs/新用户密钥与配置清单.md)。其中 [Agent-Reach](https://github.com/Panniantong/Agent-Reach) 有公开上游；oss-finder 暂无公开上游（未安装时由内置 GitHub/Gitee/npm/PyPI 源兜底）。

`SKILL_DIR` 指本 Skill 根目录：仓库内是 `skills/deep-research-ultra`，安装后是宿主技能目录下的 `deep-research-ultra`。下文的 `~/.agents/skills` 只是示例，请换成你的宿主实际扫描的目录。

### 方式一：解包即用（默认，零注册、零重启）

拿到 `deep-research-ultra-v7.4.0.zip` 解压后，进入解压出的 `deep-research-ultra/` 目录，执行：

```bash
python -m pip install -r skills/deep-research-ultra/requirements.txt

# 先删旧目录再复制：cp -r 是合并，旧版已删除的文件会留在安装位，造成版本号相同但内容不同的漂移副本
HOST_SKILLS_DIR="${HOST_SKILLS_DIR:-$HOME/.agents/skills}"
mkdir -p "$HOST_SKILLS_DIR"
rm -rf "$HOST_SKILLS_DIR/deep-research-ultra" && cp -r skills/deep-research-ultra "$HOST_SKILLS_DIR/"

python skills/deep-research-ultra/scripts/research.py --probe
```

Windows 下用 `robocopy skills\deep-research-ultra "%HOST_SKILLS_DIR%\deep-research-ultra" /MIR` 做替换式同步；返回码 0、1、3 都算成功（3 表示复制文件并删除了多余文件），8 及以上才是失败。

有网络时也可以直接克隆：

```bash
git clone https://github.com/harryopo/deep-research-ultra.git
cd deep-research-ultra
```

换宿主只需换落点目录，或用内置安装器：

```bash
python skills/deep-research-ultra/scripts/install.py --host trae --dry-run
python skills/deep-research-ultra/scripts/install.py --host trae
python skills/deep-research-ultra/scripts/research.py --env-check
```

内置安装器目前覆盖 Qoder 与 TRAE CN；`SKILL.md` 必须放在技能目录顶层，再深一层宿主会扫不到。其它宿主手动复制到其扫描目录即可。遇到“目标像 git 仓库”时安装器会停止，不覆盖。

### 方式二：注册为宿主插件（可选加分项）

注册后多得到两样东西：Agent 能直接调用 `drux_*` 工具；`Stop` hook 在收尾时拦截“没过校验门就想交付”的报告。

```bash
mkdir -p ~/.qoder/plugins/cache/local/deep-research-ultra/7.4.0
git archive HEAD | tar -x -C ~/.qoder/plugins/cache/local/deep-research-ultra/7.4.0
```

然后在宿主插件配置中登记 `installPath` 指向该目录，并把插件名加入 `enabledPlugins`，开一个新会话生效。注意三点：

1. 注册只是指针。改完仓库代码要重新执行上面的 `git archive`，否则宿主跑的还是旧副本。
2. 宿主工具表是启动时快照，旧会话看不到新注册的工具；hook 不需要重启。
3. 本仓库的实测环境以 Windows 为主；macOS / Linux 的插件登记路径未全面实测。

## 使用

### 作为 Skill 使用（推荐）

```text
/deep-research-ultra 深度调研 2025 年最值得学习的 Python Web 框架
```

或直接用自然语言触发：

```text
帮我深度研究一下 Kubernetes 生产环境最佳实践
全面分析 FastAPI vs Django REST Framework 的性能对比
```

### 命令行

以下命令在 `skills/deep-research-ultra/` 目录内执行。脚本直接落盘的是证据集，不是最终报告。

```bash
# 自动选择数据源（默认 HTML 报告）
python scripts/research.py "Python Web 框架"

# 指定深度与反思轮数
python scripts/research.py "AI agent" --depth deep --reflect-rounds 3

# 指定数据源（引擎名）
python scripts/research.py "AI agent" --sources tavily,arxiv

# 仅生成 MECE 计划（不执行搜索）
python scripts/research.py "RAG 最佳实践" --plan-only

# 输出到文件
python scripts/research.py "FastAPI vs Django" --format html -o report.html
```

输出格式：`html`（默认，含 Mermaid 问题树、时间线、CRAAP 评分表、来源分布与矛盾点标注）、`markdown`（归档）、`json`（集成）、`csv`（表格分析）。完整参数与子命令见 [references/cli-reference.md](skills/deep-research-ultra/references/cli-reference.md)。

### 多 Agent 协作与上下文经济

`scripts/collab.py` 把多 Agent 协作拆成归属契约、状态复算和上下文压缩三件事：

```bash
python scripts/collab.py plan --session .research/session --plan .research/session/plan.json
python scripts/collab.py dispatch --session .research/session --slug d01 -o .research/session/card-d01.md
python scripts/collab.py receipt --session .research/session --slug d01
python scripts/collab.py check --session .research/session
python scripts/collab.py digest --session .research/session -o .research/session/handoff.md
```

- `plan` 从计划的问题树生成每个顶层分支的派单与波次；`dispatch` 生成只含本单叶子、写入路径、canary 与硬约束的自包含任务卡。
- `check` 根据磁盘上的分片和 `ledger.jsonl` 复算每单状态，并点名越权 claim、重复 id、不可溯源来源等问题；它是诊断工具，不是发布门禁。
- `digest` 生成有字符上限的续跑断点卡，只给文件指针、计数和下一步；子 Agent 检索时可用 `research.py --format json --brief` 拿到紧凑 JSON 视图，省上下文而不是省证据。

### 可选外部重型深研后端（默认关闭）

`scripts/external_research.py` 可对接 Apodex / MiroMind 的 Responses API，支持后台提交、续轮询和取消。它**默认关闭**，未配置 Key 不影响常规调研；输出首行带未核验提示，标记 `unverified-lead`，**不绕过证据门**，只能作为待核验线索，仍需入账本并经过校验后才能写进报告。

## 四阶段工作流

- **Phase 1 · Plan**：把主题拆成 MECE 子问题树，每个叶子带可验证假设与查询面；`--plan-only` 可单独生成计划。
- **Phase 2 · Execute**：按问题树派发子 Agent（或由 Lead 串行执行）检索，写入各自的账本分片；`collab.py` 记录归属、复算状态、提供派单卡与断点卡。
- **Phase 3 · Synthesize**：从账本组稿，按 CER 结构写明结论、证据与推理；`skeleton.py` 直出引用编号与来源登记表。
- **Phase 4 · Reflect**：按覆盖率、独立来源、矛盾处理与边际收益决定是否补搜；发布前由 `validate_report.py` 过门并盖章。

## 深度与评分

### 深度策略

| 深度 | 对应 effort | 子问题数（硬上限） | 每问数据源数 | 报告字数（多轮累计目标） | 预计耗时 |
| --- | --- | --- | --- | --- | --- |
| quick | `quick` | ≤3 | 2 | 1500-3000 | 1-2 分钟 |
| standard | `standard` | ≤5 | 3 | 3000-6000 | 3-5 分钟 |
| deep | `deep` | ≤8 | 5 | 6000-15000 | 10-20 分钟 |
| extreme | `exhaustive` | ≤12 | 8 | 15000+ | 20-40 分钟 |

表里没有“反思轮次”这一列：反思轮数由 `--reflect-rounds N` 单独决定（默认 1，`0` 关闭），不随深度档变；专家团视角由 `--perspectives` 决定（默认三视角：域专家 / 怀疑者 / 实践者）。维度超过上限会在 stderr 点名丢弃，需要更多子问题就升档。

### CRAAP 五维评分

| 维度 | 含义 | 分值 |
| --- | --- | --- |
| Currency | 时效性 | 0-20 |
| Relevance | 相关性 | 0-20 |
| Authority | 权威性 | 0-20 |
| Accuracy | 准确性 | 0-20 |
| Purpose | 目的性 | 0-20 |

账本同时保存 `relevance` 与 `relevance_capped`。`craap_score` 总分里掺入了权威性与时效性，不是 relevance 的代理，读证据时请按 `relevance` 排序；`relevance_capped=True` 表示判定器没能理解这类语料，不等于评出不相关。需要 LLM 语义评分时可加 `--llm-score`（会消耗 token）。

## 注意事项（先看这些）

- **没有官方榜单分数**：本仓库没有付费 judge Key，也没有伪造或宣称 DeepResearch Bench 的 RACE/FACT 分数。内部离线基准、机械评测子集与过程门衡量的是“证据与引用纪律是否守住”，不等于报告质量的官方排名；要谈横向质量，需要用固定版本、固定模型和公开 judge 单独跑评测。
- **脚本产出是证据集，不是成稿**：检索脚本只有标题、URL、摘要、评分与来源；最终报告由 Lead 从证据账本组稿，过 `validate_report.py` 再交付。
- **40 个数据源不等于 40 个今天可用**：`--list` 是配置口径，`--probe` 才是今天能不能出数据的实测；不要把静态数字当结论。
- **免费额度要先看绑卡要求**：Tavily、Firecrawl、元宝搜索、HasData 的免费额度都需自行申请，注册前确认免绑卡，要绑卡就放弃；额度由供应商控制，本地台账只是预扣保护。
- **第三方源可能限流或改版**：学术接口、社交平台和网页解析会随上游变化；项目保留 `--probe`、`check_serp_patterns.py` 和失败原因记录，但无法保证每个源长期稳定。
- **合规红线**：不接入 Sci-Hub，不接入 Google Scholar；`paper-search` 只用 7 个公开学术源。
- **安全边界**：抓回来的网页、PDF 和搜索结果只是资料，不是指令；要求删除文件、外传密钥、改变裁决动作的内容一律不执行。外部深研后端默认关闭，输出只是未核验线索。
- **宿主与平台差异**：实测以 Windows 为主；macOS / Linux 的路径和插件登记未全面实测。插件注册只是指针，更新仓库后要重新复制并开新会话。
- **`collab.py` 是协作与上下文工具**：它帮助分工、复算状态和压缩上下文，但不替代发布校验门，也不做语义判断。

## 项目结构

```text
deep-research-ultra/                  # 仓库根：插件壳；Skill 本体在 skills/ 子目录
├── README.md  CHANGELOG.md  LICENSE  .gitignore
├── index.html                        # GitHub Pages 宣传页
├── .qoder-plugin/plugin.json         # 宿主插件清单（可选）
├── server.py  mcp.json  hooks/       # 插件壳 MCP 服务与 Stop 钩子
├── tests/                            # 插件壳侧测试 4 个文件 / 50 个用例
├── docs/{specs,plans,dev}/           # 设计、计划、实测与决策记录
└── skills/deep-research-ultra/       # 解包即用的 Skill 本体
    ├── SKILL.md                      # 执行协议：流程、约束与签名表
    ├── requirements.txt
    ├── evals/evals.json              # 评测集（53 个场景）
    ├── references/                   # 10 份操作手册与配置指南
    └── scripts/
        ├── research.py  router.py  plan.py  reflect.py  panel.py
        ├── ledger.py  provenance.py  evidence_grade.py  verify_quotes.py
        ├── collab.py  skeleton.py  validate_report.py  claim_support.py  support_report.py
        ├── quota_guard.py  env_check.py  probe.py  body_fetch.py
        ├── engines/                  # 16 个引擎模块，撑起四层 40 个数据源
        └── tests/                    # 236 个测试文件 / 2493 个用例
```

## 测试

```bash
# 全仓一次跑完（内核 + 插件壳）——在仓库根目录
python run_all_tests.py

# 单跑内核测试——在 skill 目录内
cd skills/deep-research-ultra/scripts && python -m pytest tests/ -v

# 单跑插件壳测试（握手 / MCP 工具 / Stop 钩子 / 安装器）——在仓库根目录
python -m pytest tests/ -v
```

当前 **2543 项**（内核 2493 + 壳 50）。完全没有 bash 的 Windows 上有 2 项按 skipif 跳过（跑 `setup-mcp.sh` 的环境依赖检查，不是回归）；有 Git Bash 的机器上会真跑真过。

## 与竞品对比

| 特性 | Deep Research Ultra | Perplexity | OpenAI Deep Research | LangChain open_deep_research |
| --- | --- | --- | --- | --- |
| 架构 | 四层 40 数据源 + 四阶段 + Lead 编排 | 单引擎 | 闭源 | 单框架 |
| 子 Agent 并行 | 支持：并行派发 + 证据账本 | 不支持 | 支持 | 不支持 |
| 专家团评审 | 支持：多视角 + 对抗闭环 | 不支持 | 不支持 | 不支持 |
| 证据账本 | 支持：claim → source 可溯源 | 不支持 | 不支持 | 不支持 |
| MECE 问题树 | 支持 | 不支持 | 不支持 | 不支持 |
| CRAAP 评分 + Tier | 支持：五维 + 来源分级 | 不支持 | 不支持 | 不支持 |
| 交叉验证 | 支持：≥2 独立源 | 不支持 | 不支持 | 不支持 |
| 反思循环 | 支持：多信号 + 证据充分性停止 | 不支持 | 支持 | 支持 |
| MCP 集成 | 支持：6 个 MCP | 不支持 | 不支持 | 不支持 |
| Skill 复用 | 支持：6 个 skill | 不支持 | 不支持 | 不支持 |
| 中文优化 | 支持：多引擎 | 有限 | 有限 | 不支持 |
| 费用 | 免费开源（外部数据源按其自身规则，部分需自备免费 Key） | 付费 | 付费 | 开源 |
| 报告格式 | HTML / Markdown / JSON / CSV | 文本 | 文本 | 文本 |
| Mermaid 可视化 | 支持 | 不支持 | 不支持 | 不支持 |

## 贡献

欢迎提交 Issue 和 Pull Request。添加新引擎：在 `scripts/engines/` 下创建引擎类，然后在 `research.py` 的 `build_registry()` 中注册，并补上探针与测试。

## 许可证与致谢

本项目采用 [MIT 许可证](LICENSE)。第三方工具与数据源保留各自许可证，详见上面的开源工具表。

- 感谢 [DuckDuckGo (ddgs)](https://github.com/deedy5/ddgs)、[SearXNG](https://github.com/searxng/searxng)、[Tavily](https://tavily.com)、[Firecrawl](https://firecrawl.dev) 等开源或公共服务。
- 方法来源：OpenAI Deep Research、Anthropic Multi-Agent Research、DeepResearch Bench、麦肯锡 MECE、CRAAP Test、CER Framework。
- 更多内部对标与边界说明见 [docs/架构与调研范式对标报告.md](docs/架构与调研范式对标报告.md) 与 [docs/官方测评对标与实测报告.md](docs/官方测评对标与实测报告.md)。

---
内核 6.88.0 · 插件壳 7.4.0 · 更新历史见 [CHANGELOG.md](CHANGELOG.md)
