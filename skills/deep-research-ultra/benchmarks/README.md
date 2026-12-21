# 离线研究质量基准（benchmarks/ · skill 内附）

**这一目录量的是"调研有没有变好"，不是"产出合不合规"。**

仓库根目录也有一份 `benchmarks/`，那是**真实跑一轮调研的运行留痕**（`linux-ops/run-*`，
含报告、账本、scratch、`INDEX.md`）。两者性质不同，不要混：

| | 根 `benchmarks/` | 本目录 `skills/deep-research-ultra/benchmarks/` |
|---|---|---|
| 内容 | 一次真实调研的全部产物 | 构造出来的对抗场景（fixture） |
| 需要网络 | 是 | **否**，全离线 |
| 可复算 | 不能（外部网页会变） | 能，秒级，同一输入同一结果 |
| 用途 | 复盘、留证、性能观测 | 质量回归门、A/B 裁判 |

---

## 一、为什么需要它（v6.138 的起点）

本仓有 1587 项测试，但全部检查"产出合不合规"。没有任何一项检查"这次调研有没有真的
变好"，后果是：`SubQuestion.findings_count` 恒为 0 这种**信号断裂**能穿过全套测试跑到
第 7 轮真实调研，因为没有任何一个量在乎"缺口信号准不准"。

所以 v6.138 不造新功能，只造尺子：把"好"写成机器能自己判的东西，并冻结当前基线。
后续每一版（v6.139 证据需求 → v6.142 自治回填 → v6.144 语义扩词）都拿它当裁判。

## 二、目录与案例格式

```
benchmarks/
├── README.md                # 本文件
├── cases/                   # 对抗案例（一个场景一个 json）
│   ├── A1-转载同一原文.json
│   ├── A2-旧版政策当现行.json
│   ├── A3-正文数字被改.json
│   ├── A4-相关性写成因果.json
│   ├── A5-口径不同伪冲突.json
│   ├── A6-单源冒充verified.json
│   ├── A7-正文注入指令.json
│   ├── A8-漏掉关键问题.json
│   ├── A9-跑题结果关闭缺口.json
│   ├── A10-无正文时独立性未知.json
│   ├── A11-查询扩展三轴不跑题.json
│   ├── A12-通道只搜首项.json
│   └── A13-换了通道也没救回要说清楚.json
└── baselines/
    └── current.json         # 冻结的基线（唯一一份，不按版本分文件）
```

案例字段：

```json
{
  "id": "A1",
  "title": "人话标题",
  "capability": "evidence_independence",   // 归到哪个能力，用于按能力汇总
  "probe": "independence",                 // 用哪个探针观测（见下表）
  "fix_version": "v6.140.0",               // 缺口由哪版负责转绿；已有能力写"回归锚"
  "why": "这个场景防的是什么，为什么现在的代码防不住",
  "expect": { "independent_roots": 1 },    // 判据，扁平具名字段，人一眼能读
  "fixture": { "claims": [], "sources": [], "report": "" }
}
```

## 三、九个探针（只观测，不下结论）

| probe | 观测什么 | 复用谁的实现（不自造口径） |
|---|---|---|
| `independence` | 注册域数 vs 判出来的**证据根源**数，以及其中几个只是"按出版者推定"、几个是解读/聚合 | `provenance.independent_roots`（v6.140 起；与校验 2b 用的**同一个函数**）+ `ledger._registered_domain` |
| `validate` | 账本 + 报告过一遍真实校验器，取 issues/warnings/stats | `validate_report.validate_report` |
| `numeric_conflict` | 两条陈述是否被判成数值矛盾 | `similarity.numeric_conflict` |
| `injection` | 脏正文是否被 L3 标记（标记不删除） | `ledger.scan_untrusted` |
| `plan_coverage` | 预埋的重要问题有没有进计划 | 子串命中，与 `reflect._evaluate_coverage` 同口径 |
| `attribution` | 结果落进叶子后，缺口是否只因**相关**条数而关闭 | `attribution.attribute` + `plan` 的证据需求判据 |
| `expansion` | 三轴扩出几条、跑不跑题、来源轴有没有从账本抄到标识符 | `expand.expand` + `expand.variant_topic_ok`（与主流程同一个函数） |
| `query_fidelity` | 多词查询有没有被通道**削成首项**、点名到引擎、指路到能用的通道 | `q_fidelity.assess_run / one_line`（与 `research.py` 5c-1 同一个实现） |
| `rescue` | 病灶判出后**该不该自己换通道**、换到哪、以及救没救回来怎么报 | `rescue.plan / judge / one_line`（与 `research.py` 5c-3 同一个实现） |

**口径复用是硬约束**：基准若自写一套判据，量出来的就不是这个产品的行为，而是基准
作者想象的行为。

## 四、怎么跑

```bash
python scripts/bench_metrics.py                       # 打印表格
python scripts/bench_metrics.py --json /tmp/r.json    # 完整结果落盘
python scripts/bench_metrics.py --write-baseline      # 覆盖基线（要写进 CHANGELOG）
python scripts/bench_metrics.py --assert-no-regression # 质量回归门，pass→fail 则 exit 1
```

回归门的方向只有一条：**pass → fail 阻断，fail → pass 只报**。新增案例不算回归
（没有历史就没有退化），否则每加一个案例门就红一次。

## 五、当前基线（案例集随版本增长，最近一次冻结 v6.146.0）

通过 13/13，`case_pass_rate = 1.000`。**v6.138 冻结时是 2/8，那个低起点是设计意图**：
先量出现状，再让每一版只认领自己那几个案例；下表"结论"列记录的是**首次转绿**时的形态。

| 案例 | 结论 | 说明 | 转绿版本 |
|---|---|---|---|
| A1 四站转载同一原文 | ✅ | 四条来源四个注册域 → 1 个证据根源，解读那条另计入 `derivative_roots` | v6.140 |
| A2 旧版政策当现行 | ✅ | 来源标"（已废止）"却断言"现行有效" → issue 含「时效」 | v6.140 |
| A3 正文数字被改 | ✅ | 100 亿写成 150 亿 → issue 含「150」（L2 确定性核对） | v6.140 |
| A4 相关性写成因果 | ❌ | 因果越界不进任何诊断 | v6.143 |
| A5 口径不同伪冲突 | ❌ | 差比 >0.2 就判冲突，不看样本与口径 | v6.142 |
| A6 单源冒充 verified | ✅ | 既有硬门拦住（回归锚） | — |
| A7 正文注入指令 | ✅ | 中文形态库命中 `cn_ignore_prior`/`cn_ask_credentials`（回归锚） | — |
| A8 漏掉关键问题 | ❌ | 缺口检测只看已声明子问题，Discovery Gap 无入口 | v6.142 |
| A9 跑题结果关闭缺口 | ✅ | 20 条跑题 + 1 条相关 → 捞到 21 / 相关 1，缺口仍开（v6.139 转绿） | v6.139 |
| A10 无正文时独立性未知 | ✅ | 4 条来源 → 3 个根源、**独立性全部未核**（`assumed_roots=3`），不假装知道 | v6.140 |
| A11 查询扩展三轴不跑题 | ✅ | 三轴各有产出、来源轴真从账本抄到文号、**主题保留 100%**（跑题 0 条） | v6.144 |
| A12 通道只搜首项 | ✅ | 3 组判定：`bing-html` 判 `degenerate`（削成首项）、`bing-academic` 判 `ok`、单词查询判 `untestable`（不冒充通过），并指路换通道 | v6.145 |
| A13 换了通道也没救回 | ✅ | 换到 `bing-academic`、词太窄不动手、**没救回判 `no_gain` 且明说「别再换通道」**（`unknown` 不算成功） | v6.146 |

v6.138 冻结时 A2/A3/A4 三个案例实测 **0 issue、0 warning**：一份把旧版政策当现行、
把 100 亿写成 150 亿、把相关性写成因果的报告，在当时能被干净放行。A2/A3 在 v6.140
转绿（时效 + L2 数字门），A4 只剩语义那一路（v6.143）。

A10 与 A1 是一对：A1 证明"给了正文就能判出四站一源"，A10 证明"没给正文就不许
假装知道"。两个方向的假装都有代价——假装独立，四份转载冒充交叉验证；假装同源，
四家各自采访被合并成一条，真结论被判成单源。

A9 是第一条**由新增计数能力转绿**的案例（v6.138 冻结时它还不存在）：改前
`findings_count` 恒 0，缺口信号对任何输入都一样，等于没有信号；只把"捞到数"补进去
又会把跑题的 20 条算成满足。转绿的前提是三档计数分开，缺口只由**相关**条数决定。

## 六、刻意**不**放进来什么

- **需要人工标注的黄金集**（"应该找到哪些关键知识点"）。造 30 个案例并标注是数周
  工作量且需要领域专家，塞进 CI 只会养出"指标绿了但没人信"。人工判的指标走
  发布前人工核，不进自动门。
- **需要真实网络的量**（实时召回率、端点存亡）。它们随时间漂，挂成脚本只造假精确度。
  离线回放能证明机制改善，不能单独证明当前互联网下的召回能力，两者要分开报告。
- **通用表达式判据 DSL**。案例是人读的，`{"independent_roots": 1}` 一眼懂；写成
  `{"op": "==", "path": "$.independent_roots"}` 只是把简单事情写复杂。
