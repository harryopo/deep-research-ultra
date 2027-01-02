# 命令速查（自 SKILL.md 迁出，v6.111；参数总表 v6.133 起由脚本生成）

> 本文件分两半：**参数总表**由 `scripts/gen_cli_reference.py` 从 `research.py --help`
> 生成、由 `tests/test_v6133_cli_reference_sync.py` 对账（勿手改）；**照抄用的命令组合**
> 仍是手写，Lead 每轮要用。账本签名表仍在 SKILL.md §14.3。
>
> 为什么要生成：v6.111 迁出时这文件 74 行、只写"常用组合"，之后每版加参数而文档只跟了
> 一半 —— 实测 42 个选项里 34 个一次都没出现在文档里（`--facet`、`--export-commands`
> 这些真写在派单命令里的也在其中）。手写清单没有机械判据拦着它腐烂，所以改成生成 + 对账。

<!-- CLI-OPTIONS:BEGIN -->
<!-- 本块由 scripts/gen_cli_reference.py 生成，勿手改；改了会被 tests/test_v6133_cli_reference_sync.py 判红 -->

### 参数总表（共 73 项，由 `research.py --help` 生成）

**位置参数**

| 参数 | 说明 |
| --- | --- |
| `query` | 调研主题或搜索关键词 |

**选项**

| 选项（含取值） | 说明 |
| --- | --- |
| `-h, --help` | show this help message and exit |
| `--depth, -d {quick,standard,deep,extreme}` | 调研深度（quick=2-3子问题, standard=4-6, deep=7-10, extreme=10+） |
| `--effort {quick,standard,deep,exhaustive}` | 努力程度（quick=1轮检索跳过专家团 ... exhaustive=red-team对抗评审） |
| `--breadth BREADTH` | 并行子主题数（0=随 effort 自动；供主 Agent 并行派发参考） |
| `--auto-claim` | 把每条搜索结果的标题自动写成一条 claim（默认关闭：标题是别人页面的标题而不是本调研的论断，会灌进 5 星空仓库与广告噪声并虚高覆盖率；只在需要旧版逐条落 claim 的行为时用） |
| `--ledger LEDGER` | 证据账本目录（.research/session/ledger），搜索结果落盘并用于反思/报告 |
| `--perspectives PERSPECTIVES` | 专家团视角，逗号分隔（如 domain_expert,skeptic,practitioner；"0" 关闭） |
| `--reflect-rounds REFLECT_ROUNDS` | 反思循环轮数（0=禁用, 1=默认, 3=深度模式） |
| `--run-state PATH` | 运行状态落盘路径（json 文件或目录）。写入预算、计数器、每个任务的命中数与停止原因；同一路径再跑一次即续跑（已完成的任务不再重打）。默认关闭，不改变现有输出 |
| `--max-queries N` | 查询数预算（0=不限）。用尽即停，原因记为 budget_queries |
| `--max-rounds N` | 轮次预算（0=不限）。与 --reflect-rounds 是两种东西：那是"打算跑几轮"，这是"最多允许跑几轮" |
| `--max-seconds S` | 墙钟时间预算（秒，0=不限） |
| `--max-failures N` | 连续"没取到数据"的次数上限（0=不限）。引擎被限流时每次查询都成功返回空、queries 预算照烧却一条结果没有，只有这条能叫停并说清是环境坏了而不是主题没料 |
| `--auto-facets` | 一次跑完「叶子问题 × facet × 引擎」的全部查询，替代人工抄 --export-commands 逐条执行。需要计划（不能与 --no- plan 同用）；查询词语言与引擎不匹配的组合会跳过并报数 |
| `--concurrency N` | 扇出并发数（默认 4，硬上限 8）。结果顺序仍按任务表，与哪个线程先回来无关 |
| `--no-fanout` | 关掉默认扇出，退回只搜主题一次。standard 及以上默认扇出（叶子×facet×引擎）；关掉后每个子问题都拿不到自己的词面证据，结果会全部记成" 主题相关但分不出属于哪个子问题"——那是诚实的，但报告会很薄 |
| `--sparse-tasks` | 规则驱动的稀疏调度：每个叶子先保底一条，剩余额度按缺口优先级（critical > important > optional）补，同一 facet 最多换 3 个引擎后标 exhausted。与 --auto-facets 的差别是"不铺满笛卡尔积再截断"；隐含 --auto-facets |
| `--include-domain DOMAIN` | 只在这些域名内检索（可重复）。目前仅 tavily 支持；其它源会打一条"该源不支持域名限定"的提示，不会静默吞掉 |
| `--exclude-domain DOMAIN` | 排除这些域名（可重复）。同上，仅 tavily 支持 |
| `--drill N` | 缺口回填轮数上限（默认 0＝不启用）。按账本真值判三类缺口（A 叶子无 claim / B claim 只有 1 个独立注册域 / C claim 为 conflict），每类每项最多 2 条定向查询，补到的证据增量入账并落 gaps.json。需要同时给 --ledger 与 --auto- claim，且不可与 --no-plan 同用 |
| `--drill-retries N` | 一轮定向查询里"没取到数据"的那几条，退避后重试几次（默认 1；0＝不重试，行为与无此参数一致） |
| `--drill-backoff SEC` | 退避秒数（默认 10；0＝立刻重试，仅用于测试） |
| `--rescue N` | 判出「通道削词 / 库类型不对」后自动换通道重打的条数上限（默认 1；0＝只报病灶不动手） |
| `--no-rescue` | 只报病灶，不自动换通道重打（默认会换：补救动作是确定的） |
| `--support-report` | 生成证据诊断（三色 + 缺什么证据 + 正文越界提示），写入输出目录的 support_report.md。需要 --ledger；**这不是门禁**，门禁仍是 validate_report |
| `--profile NAME` | 套用领域研究协议（目前有 policy）。协议给必查项三态与默认 claim 类型；与 --support-report 同用才出「协议必查项」段 |
| `--goal GOAL` | 用户的真实用途与期望结论形态（例：要在 2026 招生季前选定报志愿用的备考系统，读完能直接说出选哪个）。写不出具体用途说明意图没问清——先问用户，别编一个。 |
| `--dimensions DIMENSIONS` | 调研维度，逗号分隔（如：性能,生态,案例） |
| `--time-range TIME_RANGE` | 时间范围（如：2024-2025, 近1年） |
| `--language LANGUAGE` | 查询语言（auto/zh/en） |
| `--region REGION` | 查询区域（cn/global） |
| `--sources, -s SOURCES` | 指定数据源，逗号分隔（v3 引擎名自动映射到 Layer 4）；未指定时回退读环境变量 DRUX_RETRIEVER（逗号分隔，同格式）——子 Agent 不带 CLI 参数也能继承 Lead 的引擎选择 |
| `--source-query 引擎名=查询词` | 给指定引擎换检索词，可重复；未点名的引擎仍用主题查询。英文学术库（arxiv/openalex/semantic- scholar）给英文词，国内平台（baidu-xueshu/sogou-weixin）给中文词——相关性打分按字面词覆盖算，跨语言必然判成噪声 |
| `--facet FACET` | X-D18 分类型查询标记（fact/data/counter/evaluation/fresh/primary）——进缓存 key 使不同 facet 不串缓存，子 Agent 分片 scope 标注用 |
| `--all, -a` | 搜索所有可用引擎（聚合模式） |
| `--no-plan` | 跳过 MECE 计划生成（快速搜索模式） |
| `--auto-route` | 智能路由：自动根据查询意图选择引擎链（学术→论文引擎，开源→GitHub，理论+联网+实际） |
| `--discovery-apply N` | 把 ≤N 条盲区候选子问题并入计划后再扇出（默认 0=只报告）。清单是行业无关的通用表，所以要不要加由你定 |
| `--expand-queries` | 按语义/语言/来源三轴给每个叶子扩查询词并一起扇出（默认只跑原 facet） |
| `--expand-max K` | 每个叶子最多扩 K 条（默认 6；0 取默认值） |
| `--route` | 仅展示路由分析结果（不执行搜索） |
| `--format, -f {html,markdown,json,csv}` | 输出格式（v4 默认 html，含 Mermaid 图表） |
| `--brief` | 仅与 --format json 同用：紧凑 JSON（只留结果与诊断摘要，丢 plan/verification/reflections 等大块；子 Agent 派单用它省 token） |
| `--output, -o OUTPUT` | 输出文件路径（html 格式推荐） |
| `--limit, -n LIMIT` | 每个引擎最大结果数 |
| `--search-depth {basic,advanced}` | Tavily 类引擎检索深度（advanced 更深入，多消耗配额） |
| `--min-score MIN_SCORE` | 最低 CRAAP 总分（0-100），低于此分过滤 |
| `--min-relevance MIN_RELEVANCE` | 最低 CRAAP 相关性分（0-100），高相关结果够数时丢弃低相关结果；0=关闭 |
| `--fetch-bodies MODE` | 判定前补全候选正文：auto=只抓网页候选、学术库按摘要判（默认）；all=连学术库落地页一起抓；off=不抓，判定只用引擎摘要 |
| `--fetch-limit N` | 最多补全多少条候选正文（0=按档位：quick 12 / standard 40 / deep 60 / extreme 80；all 模式下不限） |
| `--fetch-budget SEC` | 正文补全总预算秒数（0=按档位：quick 45 / standard 120 / deep 180 / extreme 240），超了即停，剩余按原摘要判 |
| `--fetch-timeout SEC` | 单条正文抓取超时秒数（默认 10） |
| `--allow-host DOMAIN` | 显式放行哪些域名可以抓正文（可多次/逗号分隔，后缀匹配）。L1 出口白名单默认只放行检索端与学术库；政策站等正文站必须由用户在启动时声明——绝不从候选 URL 反推。内网名与 IP 字面量会被忽略 |
| `--strict-anchor` | 再加一道主题锚词过滤（标题须命中锚词表）。实测 211 条标注样本 precision 84%→95%、recall 只掉 2%；默认关闭，只报数——它有实测天花板（书评类标题三个锚词全中仍是噪声，而 alibaba/zvec 这种真·向量数据库标题里没有 vector 会被误杀） |
| `--llm-score` | 启用 LLM 语义评分（更准确，消耗 token） |
| `--no-cache` | 禁用缓存 |
| `--cache-ttl HOURS` | 缓存生存时间（小时），默认 1；同主题跨轮调研可设 168（7 天）省钱——搜索结果一周内通常不变（X-D18 同主题跨轮复用） |
| `--mcp-check` | MCP 健康检查 |
| `--probe` | 引擎功能自检：真实发探针查询，验证引擎今天是否出得来数据 |
| `--probe-gap PROBE_GAP` | 同族引擎（同上游）之间的间隔秒数，默认 3；设 0 关掉。共用一个上游时背靠背连发会互相限流（实测 S2 族双双 429） |
| `--probe-query PROBE_QUERY` | 覆盖探针查询词（默认按引擎定制，见 probe.py 的 PROBE_QUERIES） |
| `--theme-query 查询词` | 主题级预演：把 Lead 本维度真要派出去的查询词逐条打一次（可重复），须配 --sources；区分"引擎活着"与"对本主题到得到数据" |
| `--allow-degraded` | --probe 环境闸门不足时仍放行（默认退出码 3 停住，先配环境再调研） |
| `--env-check` | 环境分级验证（minimal/opensource/academic/full） |
| `--env-profile {minimal,opensource,academic,full}` | 环境验证 profile（默认 full） |
| `--no-net` | 跳过网络连通性探测（--env-check 用） |
| `--list, -l` | 列出所有引擎（四层架构） |
| `--plan-only` | 仅生成 MECE 计划，不执行搜索 |
| `--plan-confirm {pending,confirmed,adjusted,rejected}` | 可选：把计划确认状态写入 --output 的计划 JSON（不设门禁） |
| `--plan-confirm-notes PLAN_CONFIRM_NOTES` | 可选：计划确认备注（与 --plan-confirm 一起落盘） |
| `--export-commands` | 导出每个子问题的分类型查询命令清单为 JSON 文件（与 --plan-only 联用） |
| `--proxy PROXY` | HTTP 代理地址 |

<!-- CLI-OPTIONS:END -->

## 只靠 `--help` 看不出来的四件事

1. **`--facet`（v6.122）**：`--help` 只写一句"分类型查询标记"，但它的真实用途在派单侧 ——
   它进缓存 key（不同 facet 不串缓存），并且 `--plan-only --export-commands` 生成的每条
   命令都带它。Lead 抄命令时看得见它，却未必知道它为什么在那里。
2. **`--export-commands`（v6.128）生成的是什么**：与 `plan.json` 同目录的
   `plan_commands.json`，每个子问题的各 facet 一条可直接执行的命令（含 `--facet`、`--no-cache`）。
   v6.131 起查询词 >28 字会在 stderr 告警（R6 实证：40+ 字被搜索引擎关键词稀释、整轮跑题），
   v6.132 起超长条目额外附一个机械精炼的替代词（**只是起点压缩，不是终点** ——
   38 字实测仍劣化，语义精炼仍归 Lead）。
3. **"来源域名互斥度"（v6.126，不是参数）**：报告 facts 行尾会写
   `来源域名互斥度 XX%（N 域名/M 源）`，口径是 `ledger._registered_domain`。
   它存在的理由是把"扇出到底换来了几个独立来源"变成正文里看得见的数字，
   而不是让 Lead 自己数 —— 它不是评分，别拿它当质量结论。
4. **`relocate_anchors.py`（v6.127 入库，不在 `research.py` 里）**：改源码导致行号平移后，
   用它一次重写 `tests/verify_boundary_pins.py` 的 CLAIMED / EQUIVALENT / PIN_ANCHORS 三表。
   `--dry-run` 先看要动哪些锚点；指纹命中 0 行会打 `MISS` 且不动（锚点行内容变了，需人工核对）。
   v6.133 起支持 `--help`，且未知参数以退出码 2 拒绝 —— **此前 `--help` 会被静默忽略然后直接写入**。

## 其它脚本的入口（不属于 research.py）

| 脚本 | 用途 |
| --- | --- |
| `preflight.py --only {smoke,single,prov,evals,meta}` | 交付前的过程门；`meta` 含"版本号在 CHANGELOG 里查得到吗" |
| `run_all_tests.py` | 全量测试（内核 `scripts/tests` + 插件壳 `tests`），报的是"通过数"不是收集数 |
| `sync_test_counts.py` | 增删测试后同步 README / index.html 里的计数（有钉子测试会拦） |
| `gen_cli_reference.py [--check]` | 重生成 / 核对本文件的参数总表 |
| `skeleton.py <ledger_dir> [--audience agent\|human]` | 报告骨架；`human` 直出人读版草稿（v6.113） |
| `verify_quotes.py --demote` | 引文对账与降级；v6.130 起 `『』/「」/“”` 三形态同口径 |
| `support_report.py --ledger <dir> [--report report.md] [--plan plan.json]` | 交付前证据诊断（三色 + 缺什么证据）与报告质量审计（全正文带引用句数字/定性自查 + 计划叶子覆盖 + 无引用量化数字 + 重复段）；非官方、非门禁，永远 exit 0 |
| `external_research.py {list,check,run,status,resume,cancel}` | 可选外部重型深研后端（默认关闭；非搜索引擎，不绕过证据门） |
| `collab.py {plan,dispatch,receipt,check,digest}` | 多 Agent 协作状态层与上下文经济：归属契约 `collab.json`、自包含派单卡、磁盘真值复算状态、断点卡；非门禁 |

### 可选外部重型深研后端（`external_research.py`，默认关闭）

不是搜索引擎：不接入 `SearchEngine` 路由、`--sources`、`--probe` 或自动正文补全；只有显式调用才工作，未配置 API Key 时明确报缺配置，常规调研不受影响。前置需自行安装：Python 3.10+（https://www.python.org/downloads/）与 Python 依赖（`python -m pip install -r "${SKILL_DIR}/requirements.txt"`）；两家外部 API 账号与 Key 均为可选、不预装：

| provider | API Key 环境变量 | 默认 Base URL / 模型 | 申请与接口文档 |
| --- | --- | --- | --- |
| `apodex` | `APODEX_API_KEY`（可用 `APODEX_MODEL` / `APODEX_BASE_URL` 覆盖） | `https://api.apodex.ai/v1` / `apodex-1-0-deepresearch` | 控制台 https://platform.apodex.ai/ ；Responses API 文档 https://platform.apodex.ai/docs/responses-api |
| `miromind` | `MIROMIND_API_KEY`（可用 `MIROMIND_MODEL` / `MIROMIND_BASE_URL` 覆盖） | `https://api.miromind.ai/v1` / `mirothinker-1-7-deepresearch-mini` | 平台与文档 https://platform.miromind.ai/docs （部分地区可能访问受限） |

费用/额度与模型名以平台当期为准；出口白名单默认只放行 `api.apodex.ai` 与 `api.miromind.ai`，自定义 `--base-url` 主机须在启动前用 `DRUX_EGRESS_ALLOW=<域名>` 声明；所有请求关闭重定向，Bearer 令牌只在内存请求头里使用。

```bash
python "${SKILL_DIR}/scripts/external_research.py" list
python "${SKILL_DIR}/scripts/external_research.py" check apodex
python "${SKILL_DIR}/scripts/external_research.py" run --provider apodex \
    --question "..." --out .research/external/run1 --submit-only
python "${SKILL_DIR}/scripts/external_research.py" status --session .research/external/run1
python "${SKILL_DIR}/scripts/external_research.py" resume --session .research/external/run1 --timeout 1800
python "${SKILL_DIR}/scripts/external_research.py" cancel --session .research/external/run1
```

产物在会话目录：`meta.json` / `status.json` / `response.json` / `result.json`，完成时另有 `answer.md` / `reasoning.json` / `tool_calls.json`；`meta/status/result` 不含 API Key。`answer.md` 首行带 `<!-- drux:external-unverified ... -->` 与警告，`result.json` 的 `trust=unverified-lead`、`evidence_gate_bypass=false`，并用 `ledger.scan_untrusted` 记录 `untrusted_flags`。**外部输出只是未核验线索，不得直接作为报告交付或独立证据引用；必须入账本并经 `claim_support.py` / `validate_report.py` 校验，不绕过证据门。** 超时/轮询失败会保留会话，可 `resume` 续轮询（不重新提交）；`cancel` 只发取消请求。

### 报告质量审计（`support_report.py --plan`，v6.166.0）

交付前诊断，**不是门禁、不是官方 DRB/RACE/FACT 分数**，有缺口也 exit 0。`--report` 提供报告后输出 `report_audit` 段：

- **全正文引用自查**：与 `claim_support.py` 同一套数字/定性规则，但覆盖所有正文带 `[N]` 的散文行（手写段之外的分析段落也查），结果去重；v6.168.0 起行内命中账本 URL 的内联 markdown 链接 `[文本](https://...)` 也算引用进对照池，数字对照用数值 token 边界相等或按报告小数位四舍五入（`20 亿` 不会被 `120 亿` 的子串假放过，`1,200 万元` 与 `41% ← 41.2%` 这类千分位/合法取整不误报）；
- **无引用量化数字**：正文带 `%`/金额/数量等单位但没挂 `[N]`（也没有命中账本的内联链接）的散文行（跳过方法/口径/审计等自指章节、表格、来源表与 `〔推算〕`）；
- **计划叶子覆盖**：`--plan` 接 `--plan-only -o` 保存的计划 JSON；按 claim 的 `leaf_id`（真实叶子 id 优先；顺序别名 `L1/L2` 须经主题佐证——claim topic 与计划 topic / 叶子 question / 叶子维度双向包含——才计入覆盖，未佐证的记入 `alias_unconfirmed` 并在优先动作里提示）或 `topic`（精确匹配叶子维度/问题）核对每个叶子是 covered / evidence_uncited / unverified_only / no_evidence / unknown，并列出优先动作；
- **重复段落**：规范化空白后完全相同的长段落。

```bash
python "${SKILL_DIR}/scripts/support_report.py" --ledger .research/<session>/ledger \
    --report report.md --plan .research/<session>/plan.json \
    --out .research/<session>/support_report.md --json .research/<session>/support_report.json
```

`--plan` 缺失或损坏只在审计里报告，不影响其它诊断；`research.py --support-report` 仍只生成证据诊断（不读报告/计划）。官方评分需另行按官方评测协议配置 judge 与数据集，本工具不预测分数。

v6.167.0 边界加固（仍是诊断，不是门）：来源登记表标题认 `来源 / 参考文献 / 引用清单 / 参考资料 / 参考来源 / 引用来源 / 参考书目 / 引用文献` 词表（`claim_support.REGISTRY_HEADS` 与 `support_report._REF_TITLES` 同一套，不收裸「参考」以免吞掉「参考方案」类正文），登记表行方括号编号优先、裸编号表格行兜底；同一来源 URL 下的多条 claim 全部进对照池（此前只取第一条，真实报告上造成成批「无支撑」误报）；`## 评估方法与结果` 这类方法+结论混合章节不再整节豁免无引用数字；引用编号全部未登记时没有对照对象，数字与定性一并跳过（编号合法性归 `validate_report.py`）。

v6.168.0 口径收紧（仍是诊断，不是门）：数字对照由「报告数字是池文本的子串」改为「数值 token 边界相等，或按报告小数位做十进制半进位四舍五入后相等」（`Decimal(tok).quantize(1e-k, ROUND_HALF_UP) == 报告值`，k 为报告小数位；`40.5% → 41%`、`8.5% → 9%` 都算有支撑，禁用内置 `round()` 的半偶口径）——单位不敏感（`1.6x` 与 `1.6 倍` 仍算有支撑），`NUM_RE` 先吃千分位整数（`1,200 万元` 不再被截成 `200 万元`），全角数字归一为半角；报告比 claim 更精确（claim `41%` → 报告 `41.2%`）判无支撑。内联 markdown 链接 `[文本](https://...)` 的 URL 命中账本时才当引用（普通站外链接、锚点、裸 URL 不算）：计入 `cited_claims`、进全正文/手写段对照池、并豁免该行的无引用数字告警；findings 新增可选字段 `links`（本行命中并进池的 URL）。`plan_coverage` 的 `L1/L2` 顺序别名只在 claim topic 与计划 topic / 叶子 question / 叶子维度能对上（去空白、大小写不敏感、双向包含）时计入覆盖，空 topic 不算；未佐证别名不进覆盖、记 `alias_unconfirmed`（顶层列表 + `summary.alias_unconfirmed` 计数）并进优先动作与 Markdown 的 `[WARN]` 行。

### 多 Agent 协作状态层与上下文经济（`collab.py`，v6.169.0 起，v6.170.0 对抗加固）

按磁盘真值复算协作状态，**非门禁**（门禁仍是 `validate_report.py`）；不调用任何付费 API、不伪造官方分数。

| 子命令 | 作用 |
| --- | --- |
| `collab.py plan --session <dir> --plan <plan.json> [--wave-size 4] [--engines a,b] [--force]` | 从 plan 的 `issue_tree` 生成归属契约 `<session>/collab.json`：每个顶层分支一单（`d01,d02,…`，含该分支全部叶子；无子节点的顶层自成一单）；重复叶子 id 或空树退出 2；已存在 `collab.json` 默认拒绝覆盖，需 `--force` |
| `collab.py dispatch --session <dir> --slug d01 [--engines a,b] [--tool-budget 25] [-o card.md] [--json]` | 生成自包含派单卡：只含本单叶子/关键词/`query_facets`/四个带引号的绝对写入路径/canary/压缩后的 A1–A6+B1–B9（编号与 SKILL.md 模板一一对应）/单行回执命令；`-o` 时 stdout 只留一行 `[OK]`；stderr 报字符数与 token 上界粗估 |
| `collab.py receipt --session <dir> --slug d01` | 子 Agent 收尾自跑；按 `analyze()` 打印单行 `[OK]/[WARN]/[ERROR] slug status=… claims=… merged=…/… bytes=…`（不含 claim 正文）；分片缺失/解析失败/invalid 退 2 |
| `collab.py check --session <dir> [--json] [--strict] [--require-complete]` | 复算每单状态与问题；默认仅 error 退 1，`--strict` 任意 warn/error 退 1，`--require-complete` 有非 merged 或 error 退 1 |
| `collab.py digest --session <dir> [--max-chars 4000] [-o handoff.md]` | 断点卡：主题/目标/协作进度/确定性下一步（含 empty 空分片；超 4 条给「另有 N 条」提示）/派单状态/文件指针与上下文体积；严格遵守字符上界；`-o` 时 stdout 只留一行回执 |

**契约与真值分离**：`collab.json` 的 assignment 只有 `slug/title/wave/leaf_ids/leaves[{id,question,keywords,query_facets}]/shard/injection_log`，**没有 status**；即使手改进去也会被忽略。状态由 `analyze()` 从分片与 `ledger.jsonl` 复算（脏清单的 `wave`/`schema_version` 非整数按 `[ERROR]` 退 2，不抛堆栈）：

- `pending` 分片不存在；`returned` 分片合法但尚未入账；`partial` 部分 claim 已入账；`merged` 全部入账；`invalid` 分片解析/形状/编码不合格或存在 error；`empty` 合法但 0 条 claim。
- error（口径与 `ledger.merge` 的拒收一致）：跨分片或**同一分片内**重复 claim id（`merge` 会静默去重）、claim 的 `leaf_id` 不在本单叶子内（越权）、未知 `leaf_id`、空 claim id/text、source 缺 `claim_id`、source 的 URL 点不回原文（`untraceable_source`，不计入来源）、claim 自报 `status=verified`（`self_reported_verified`，verified 只由 Lead 升级）、留痕账/分片路径越界。
- warn：缺留痕账、未标 `leaf_id`、无可靠 source、孤儿 source（`claim_id` 指向本分片不存在的 claim）、分片 claim 数超 `SHARD_CLAIM_CAP`（12 条）、未登记顶层分片（`unexpected_shard`；`gate*`/`guard*`/`_*`/`.` 开头与护栏产物不算）、分片不存在但 `ledger.jsonl` 已有 `c-<slug>-*` 入账（`shard_missing_but_merged`）。
- 分片解析复用 `ledger._load_shard`（UTF-8 严格判定，容器/扁平两种形状都认）；账本读取复用 `ledger._iter_entries`；URL 可溯源判据复用 `ledger._is_traceable`。

**上下文经济（`research.py --brief`）**：仅与 `--format json` 同用（否则退出 2），输出单份紧凑 JSON：只留 `query/depth/used_engines/result_count/results` 与有预算的诊断（单字段 ≤1500 字符、**合计 ≤2000 字符**，超闸或不可序列化的字段登记在 `omitted_fields`），丢掉 `plan/verification/reflections/attribution/discovery/fanout` 等大块并登记在 `omitted_fields`；每条结果保留标题/URL/摘要（截断到 800 字符并标 `content_truncated`/`content_chars`）/来源/日期/相关性/可信分级 `tier`/`tier_label`/正文状态/自报出处；结果里非 dict 条数与非字符串 content 条数记进 `diagnostics.skipped_records`/`nonstring_content`；`result.query` 与顶层 `query` 比较时去空白、大小写不敏感（相同不重复写）；与 `--plan-only/--route/--probe/--list/--export-commands` 旁路同用时给 `[WARN]` 说明被忽略。被丢弃或未保留的诊断可在完整 `--format json` 或落盘文件里查；0 结果中止路径不产 JSON。用真实样例 `.research/v6162/e2e/search.json` 实测（v6.170.0 复算）：原文件 25,590 字符，完整紧凑 JSON 17,452 字符，`--brief` 3,122 字符（原文件 12.2%、紧凑完整 17.9%）——比 v6.169.0 的 2,984 多 138 字符，是保留 5 条结果的 `tier`/`tier_label` 可信分级换来的。

```bash
# 1. 计划落盘后立刻建契约（逐单派发，不靠 Lead 记忆对账）
python "${SKILL_DIR}/scripts/collab.py" plan --session .research/session --plan .research/session/plan.json --wave-size 4

# 2. 每单生成任务卡；把卡整张交给子 Agent（或 -o card.md 后转交）
python "${SKILL_DIR}/scripts/collab.py" dispatch --session .research/session --slug d01 -o .research/session/card-d01.md

# 3. 子 Agent 收尾跑回执（只回一行）；Lead 归并后复算
python "${SKILL_DIR}/scripts/collab.py" receipt --session .research/session --slug d01
python "${SKILL_DIR}/scripts/ledger.py" merge --session .research/session/ledger --dir .research/session/ledger
python "${SKILL_DIR}/scripts/collab.py" check --session .research/session

# 4. 续跑 / 上下文压缩：读断点卡，不整份喂账本或报告
python "${SKILL_DIR}/scripts/collab.py" digest --session .research/session -o .research/session/handoff.md

# 5. 子 Agent 检索命令用 --brief（模板已内置）
python "${SKILL_DIR}/scripts/research.py" "<叶子问题>" --format json --no-plan --brief --sources bing-academic
```

---

## 十四、命令速查

Lead 每轮会跑的命令都在 Phase 0 / 1 / 2.5 / 5 各节里，照抄即可。下面这张账本签名表
**留在本文件**（不随手册搬走）——它是执行时手边要抄的那一份，搬到 `references/` 就等于
让 Lead 每写一条 claim 都去翻手册。其他用法示例、环境配置、代码结构与测试命令见
`references/playbooks.md`。

```bash
# 缺失 MCP → 一键配置（免费模式）；只测某几个引擎用 --sources a,b
# 配置写进**当前目录**的 .mcp.json（不需要宿主装 Claude Code CLI；要在当前目录跑 --probe 才看得见，
# 换个目录请加 --out <那个目录>/.mcp.json）
bash "${SKILL_DIR}/scripts/setup-mcp.sh" --core
python "${SKILL_DIR}/scripts/research.py" --list           # 配置态清单（不等于功能可用）
python "${SKILL_DIR}/scripts/research.py" --probe --sources openalex,baidu-serp
```

### 2.5 路由使用

```bash
# 查看路由分析（不执行搜索）
python "${SKILL_DIR}/scripts/research.py" "RAG 开源实现" --route

# 智能路由自动选择数据源
python "${SKILL_DIR}/scripts/research.py" "最新 LLM 论文" --auto-route

# 深度模式 + 智能路由
python "${SKILL_DIR}/scripts/research.py" "深度调研大语言模型微调" --depth deep --auto-route
```

> **建议 `--sources` 已经剔掉配置没就绪的引擎**（回执用 [ERROR] 单独点名，不会不吭声少一个源）。
> 所以可以直接照抄那条命令——但"此刻出不出数据"仍然只有 `--probe` 说得准：
> 路由链是静态表，tavily 配了 key 也可能当天 429。实测过一版自相矛盾的回执：
> 上面刚给 `tavily` 打 [FAIL]（没配 key），下面就把 tavily 写进建议 `--sources`。

---

### 13.1 首次使用必做

`${SKILL_DIR}` 指本 skill 根目录（含 `SKILL.md` 的目录；仓库内为 `skills/deep-research-ultra`）。
以下前置都不预装：Python 3.10+（https://www.python.org/downloads/）、Node.js/npx（https://nodejs.org/）、
Python 依赖（`python -m pip install -r "${SKILL_DIR}/requirements.txt"`，必含 curl_cffi），
可选 uv/uvx（`python -m pip install uv`，arxiv MCP 用）、gh（https://cli.github.com/）、Docker（https://docs.docker.com/get-docker/）。
外部 skill（agent-reach / last30days / sciverse / defuddle / context7 / oss-finder）全部可选、不预装，
下载与安装方式见 `references/mcp-config.md` 3.4 节。

```bash
# 1. 安装 Python 依赖（必需；缺 curl_cffi 时 arXiv 等源易 406）
python -m pip install -r "${SKILL_DIR}/requirements.txt"

# 2. 配置 MCP（推荐 --core：open-websearch + arxiv + paper-search；写当前目录 .mcp.json）
bash "${SKILL_DIR}/scripts/setup-mcp.sh" --core --out ./.mcp.json
#    [WARN] 这一条需要 bash；Windows / 无 bash 环境走下面的 Python 等价路径——
#       它直接写 .mcp.json，不依赖任何宿主 CLI（本机实测 Windows 默认没有 claude 命令）。
#   无 bash 时逐条注册，等价于 --core 的三个 server：
#   python "${SKILL_DIR}/scripts/mcp_config_writer.py" --out ./.mcp.json \
#       --server open-websearch --env DEFAULT_SEARCH_ENGINE=bing -- npx -y open-websearch@latest
#   python "${SKILL_DIR}/scripts/mcp_config_writer.py" --out ./.mcp.json \
#       --server arxiv -- uvx arxiv-mcp-server      # 需要 uvx（python -m pip install uv），没有就跳过这条
#   python "${SKILL_DIR}/scripts/mcp_config_writer.py" --out ./.mcp.json \
#       --server paper-search -- npx -y paper-search-mcp-nodejs@latest
#   python "${SKILL_DIR}/scripts/mcp_config_writer.py" --out ./.mcp.json --list  # 核对
# MCP 包由 npx/uvx 首次启动时联网下载，不在安装包内；缺 npx/uvx 时跳过对应 server。
# 注意 --out 写的是当前目录的 .mcp.json：换个目录要重新跑，或用 --out 指到那个目录。

# 3. 检查配置态与数据源可用性
python "${SKILL_DIR}/scripts/research.py" --mcp-check
python "${SKILL_DIR}/scripts/research.py" --env-check

# 4. 列出所有引擎（共 40 个；只是配置清单，不等于今天可用）
python "${SKILL_DIR}/scripts/research.py" --list
python "${SKILL_DIR}/scripts/research.py" --probe

# 5.（可选）配置 GITHUB_TOKEN 增强 GitHub 深度搜索
export GITHUB_TOKEN=your_token
```
