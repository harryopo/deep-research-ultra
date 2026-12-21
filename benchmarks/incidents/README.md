# 事故冻结夹具（Incident Regression Set）

> 这里放的是**真实跑出来的失败现场**，不是造出来的测试数据。
> 目的只有一个：让"改完之后到底好没好"这件事可以离线复算，而不是靠印象。

## 2026-12-15-policy-subsidy

用户问句：`技术转移 政策 中试平台 补贴`（`--depth quick`，默认链只命中 `openalex`，
随后自动换通道到 `bing-academic`）。系统认定"相关"的只有 **1 条**，而召回里明显有
gov.cn 的政策原文。这就是"搜到了却消费不了证据"的那个现场。

### 文件

| 文件 | 内容 |
|---|---|
| `candidates.json` | 20 条候选（`openalex` 10 + `bing-academic` 10），逐条含：`order_in_run`（仓库当时**不记** `engine_rank`，这是替代物）、标题、原摘要、当初的 `craap_score` 快照、六态完整性标记、抓取失败原因、四组 relevance |
| `bodies/D*.txt` | 抓成功的 7 条正文（2537–4689 字），**普通 UA 直连 + 去标签的朴素抽取** |

### 六态完整性（GPT 第三轮 §3.3 提出的最小要求）

`METADATA_ONLY` / `SNIPPET_ONLY` / `ABSTRACT_ONLY` / `PARTIAL_TEXT` /
`BODY_EXTRACTED` / `FETCH_FAILED`

**`BODY_EXTRACTED` 只表示"抽到了看起来像正文的文本"**，不代表附件读过、表格解析过、
全文完整。`body_nav_words` 与 `body_zh_ratio` 就是留给后来者质疑这个数的体检字段。

### 当时的分布

- 10 条 `openalex` → `ABSTRACT_ONLY`（DOI 落地页，未抓）
- 7 条 → `BODY_EXTRACTED`
- 3 条 → `FETCH_FAILED`：`hunan.gov.cn`（URLError）、`blog.csdn.net`（HTTPError）、
  `3g.wuhan.gov.cn`（URLError）。**"打不开"从此与"没有证据"分开记。**

### 怎么复算（不用联网）

```powershell
D:\Miniconda3\python.exe -c @"
import json, sys
sys.path.insert(0, 'skills/deep-research-ultra/scripts')
from score import CraapScorer
d = json.load(open('benchmarks/incidents/2026-12-15-policy-subsidy/candidates.json', encoding='utf-8'))
sc = CraapScorer(); q = d['manifest']['query']
for c in d['candidates']:
    rel = c['relevance']
    print(c['candidate_id'], c['body_status'],
          round(sc._score_relevance(q, c['title'], c['snippet']), 1),
          rel['E00_snippet_oldgrams'], rel['E11_body_newgrams'])
"@
```

`E00_snippet_oldgrams` 是**改前**的分数（冻结下来的历史值），其余三组是改后口径。
四组均值相减就是 CHANGELOG v6.147.0 里那张 2×2 表。

### 这一版从它身上量出了什么

| 组 | 输入 | 词项 | relevance 均值 | 过 50 分 |
|---|---|---|---|---|
| E00 | 标题+摘要 | 旧（跨边界） | 36.49 | 0/7 |
| E01 | 标题+摘要 | 新 | 42.69 | 2/7 |
| E10 | 抓回正文 | 旧 | 45.45 | 3/7 |
| E11 | 抓回正文 | 新 | 54.44 | 5/7 |

切分主效应 +6.20、正文主效应 +8.96、交互 +2.79。

**红线：过线数上升 ≠ 这 7 条都是有效证据。** 它们只是"过了系统的 50 分线"，
而那条线本身没有校准依据。

### 标注结果（第一轮，2026-12-15）

`annotations.json`：40 条标注（`ER-02`「补多少」把 20 条候选全标了，其余 ER 只标"可能涉及"的）。
规范先冻结在文件头；引文 **40/40 可机器回指**（`quote_match` 记了 exact / 仅去空白后命中）；
**标注者是开发 AI，不是独立标注者，也没有严格盲标**——这两条限制写在文件里，别当成正式黄金集用。

`ER-02` 的分布（复标裁决后）：`direct` 5（成都 / 贵州 / 北京×2 / 山东）、`partial` 1、
`background` 4、`uncertain` 2、`none` 8。**有支持的独立根源 5 个**
（北京两条是同一发文字号的转载，只算 1 个）。

**延迟复标**：从最模糊的 8 条里重判一遍，**一致 6/8（0.75）**，2 处分歧不掩饰——
`D10` background→none、`D16` partial→background，都出在「背景 vs 无 / 部分」这条缝上。
据此把 `background` 收紧为「只体现存在这类支持或讨论该议题，**不含任何金额、比例或计算方式**；
含申报门槛但无额度的仍算 background；全文无资金字样的算 none」，按新定义裁决取第二轮。
限制照实说：同一个标注者隔不久重标，只证明「规范可复现」，**不等于独立双标、也没有 κ**。

### 标注 × 分数对齐（`funnel.json`）

| 口径 | 过线条数 | 过线里「至少部分支持」 | 至少部分支持 7 条的召回 | `direct` 5 条认到几条 |
|---|---|---|---|---|
| 修前（摘要 × 旧切分） | **1**（D12） | 1/1 | 0.167 | **0/5** |
| 修后（正文 × 新切分） | 8 | 4/8（0.5） | 0.667 | **3/5** |

两个必须记住的事实：

1. **事故当时系统认的那 1 条（D12）是唯一没有正文的转载新闻稿**，标注只给 `partial`；
   而真正写清金额/比例的 5 条政策原文，`direct` 召回是 **0**。
2. 修完之后仍有一处结构性错位：**最完整的 D19（山东，唯一同时给出定义、金额、条件、有效期）
   只有 47.5 分，差 2.5 分被漏**；而只表明方向的 `background` 条目（D10/D15）却有 57.5 分过线。
   这说明「50 分线」与「能不能回答这个需求」不是同一个轴——正是下一步要拆的东西。

`D20` 是 `D18` 的转载（同一发文字号、另一站点），标注里 `duplicate_of: D18`：
**它不该被算成第二条独立证据**，这也是蜕变测试「转载不增独立根源」的现成样本。
