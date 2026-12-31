# 方法论与路由策略（自 SKILL.md 迁出，v6.111）

> MECE 问题树/CRAAP/交叉验证/反思循环/CER/PICO/推荐度评分；> 与其他调研 skill 的分工边界。铁律在 SKILL.md §〇.6。

## 十、方法论

### 10.1 MECE 问题树 + 6 状态机（秘塔问题链）

- **M**utually **E**xclusive：子问题互不重叠
- **C**ollectively **E**xhaustive：子问题合起来覆盖全部
- **6 状态**：pending → searching → verified/conflict/supplementing → completed

实现：`scripts/plan.py` 的 `PlanGenerator.generate_plan()`（多视角注入 + unanswered_questions）

### 10.2 CRAAP 评分（五维可信度评估）

| 维度 | 含义 | 分值 |
|------|------|------|
| **C**urrency | 时效性 | 0-100 |
| **R**elevance | 相关性 | 0-100 |
| **A**uthority | 权威性（域名 + 作者 + Tier） | 0-100 |
| **A**ccuracy | 准确性（可验证性） | 0-100 |
| **P**urpose | 目的性（偏见检测） | 0-100 |

实现：`scripts/score.py` 的 `CraapScorer.score(result, query)`（五维各 0-100 加权总分，Tier 加权调节）

### 10.3 交叉验证

**硬性规则**：同一结论需要 **≥2 个独立来源**支持。

**独立来源定义（v6.4 语义级）**：按内容指纹去重——同一通稿跨站转载（标题归一化后相同/高相似）只算 **1** 个独立来源；`ledger.status` 的 `effective_sources` 为指纹去重后的有效独立数，sufficient/校验门均以此为准（防转载虚高）。

实现：`scripts/verify.py` 的 `CrossVerifier.verify(results)`（语义聚合→独立来源指纹去重计数→矛盾检测）+ `scripts/similarity.py`（`group_by_similarity` 近义聚类 / `numeric_conflict` 数值矛盾）

### 10.4 多信号反思循环（Kimi 式）

实现：`scripts/reflect.py` 的 `_should_continue()`

**停止信号**：
1. 覆盖率 ≥ 阈值（0.75）
2. 达到最大反思轮次
3. **边际收益递减**：Δ覆盖率 < 0.05 且覆盖率 ≥ 0.6 → 收敛
4. **无高优先级空白**且覆盖率 ≥ 0.6 → 停止

### 10.5 CER 结构（Claim-Evidence-Reasoning）

报告中每个关键结论都应有 CER 结构：
- **Claim**：结论
- **Evidence**：证据（带来源 URL）
- **Reasoning**：推理链

### 10.6 PICO 框架（对比类调研）

- **P**opulation：研究主体
- **I**ntervention：干预措施
- **C**omparison：对比对象
- **O**utcome：评估结果

### 10.7 推荐度评分

- **GitHub 项目**：8 维评分（人气/活跃/维护/社区/文档/依赖/相关/生态）+ 分组排序（旗舰/主流/小众）+ 4 级推荐（Adopt/Trial/Assess/Hold）
- **学术论文**：5 维评分（引用/时效/权威/h-index/相关）+ 4 级推荐（Must Read/Recommended/Optional/Skip）
- **意图识别**：根据查询意图调整权重（novel_approach 降低人气权重、提升相关性权重）

实现：`scripts/recommend.py` 的 `GitHubRecommender` / `PaperRecommender` / `detect_intent`

---

## 十一、与现有 skill 的路由策略

| 用户意图 | 推荐 skill | 备注 |
|---------|-----------|------|
| "深度调研 X" | **deep-research-ultra** | 本 skill，完整 Plan-Execute-Synthesize-Reflect |
| "搜一下 X" / "research first" | research-first | 轻量前置调研 |
| "近 30 天 X 怎么样" | last30days | 时效性调研 |
| "找 X 的学术论文" | sciverse / **本 skill 学术路由** | 学术深度 |
| "找 GitHub 上的 X 项目" | oss-finder / **本 skill 开源路由（含深搜）** | 开源项目（不漏低星） |
| "找个现成的 X skill / MCP 插件" | **本 skill 开源路由（skill-market 市场）** | skill/MCP 市场（skills.sh/smithery） |
| "类似 X 的开源方案（npm/Rust 包）" | **本 skill 开源路由（oss-registry）** | GitHub 外注册表（真实下载量） |
| "X 在 Reddit 上怎么样" | agent-reach / **本 skill 社区路由** | 社区口碑 |
| "国内 X 怎么样" | **本 skill 国内源路由** | 百度/搜狗/知乎/微信 |

**智能路由示例**：
- "最新 LLM 论文" → 自动路由到学术链（arxiv + paper-search + openalex + s2 + pubmed + **baidu-xueshu**）
- "RAG 开源实现" → 自动路由到开源链（**github-deep-search** + oss-finder + tavily + open-websearch）
- "国内 RAG 落地实践" → 自动路由到国内链（**baidu-serp + sogou-weixin + sogou-zhihu**）
- "什么是 RAG" → 自动路由到定义链（tavily + websearch + defuddle）

---

**（秘塔问题链）**：每个子问题拥有 6 状态状态机：

```
pending → searching → verified | conflict | supplementing → completed
```

| 状态 | 含义 |
|------|------|
| `pending` | 待搜索 |
| `searching` | 搜索中 |
| `verified` | 已验证（≥2 独立来源） |
| `conflict` | 矛盾（来源冲突）——骨架把这条印成 `[WARN] 来源冲突（账本留痕：<note>）`：留痕写过就显示取舍内容，没写过就显示 `（未裁决）`。**别把状态留着不改写而只在正文里说"已裁决"**，读者看的是标签；反过来给了取舍也不等于消解，缺跨域复现就继续留 `conflict` |

> **引用 `conflict` 时，正文必须如实并陈矛盾（v6.76 实测补的写法要求）**
>
> 校验门**不会**因为"引用了 conflict"就拦你——矛盾本身是结论，拦它等于禁止报告
> 矛盾（方向反了，这条由 `test_cited_conflict_claim_is_allowed` 立着）。但它也**不会**
> 提醒"你有没有把矛盾写成定论"，所以约束落在写法上：
>
> - [OK] 写「来源 A 说召回率高于 B、来源 B 说低于 B [N]，两者未裁决」
> - [FAIL] 写「采用框架 A，其召回率低于 B [N]」——对立面消失了，读者不查账本看不出来
>
> 校验门会给一条 **warning** 点名引用了哪些 conflict claim（不阻断），看到就检查
> 结论段有没有如实并陈两说。这是"提示不是门"的一例：机器管不了的语义问题，
> 靠文档约定 + 提醒，不靠阻断。
| `supplementing` | 补充中（Drill-down） |
| `completed` | 已完成 |

---

```
每轮搜索后评估：
  1. 覆盖率是否达标？（≥0.75）
  2. 是否有高优先级空白？ → 最高优先，先补
  3. 证据充分性：每个子主题独立来源 ≥2 且 ≥1 条 verified？不足 → supplementing（优先于覆盖率达标，Salesforce EDR 不提前停止）
  4. 新增 claim 边际收益：本轮新增 claim/上轮 < 0.15 且覆盖率 ≥0.6 → 收敛停止
  5. 边际收益是否递减？（Δ覆盖率 < 0.05 且覆盖率 ≥ 0.6 → 收敛）
  6. 无高优先级空白且覆盖率 ≥ 0.6 → 停止
```

```
Lead（主 Agent）
 ├─ 拆解子问题（Phase 1 的 MECE 树）
 ├─ 分波并行 spawn 子 Agent（Agent 工具，subagent_type=general-purpose，每个子问题一个；每波 ≤4）
 │    ├─ 子 Agent A: research.py 检索「子问题1」+ ledger 落盘
 │    ├─ 子 Agent B: research.py 检索「子问题2」+ ledger 落盘
 │    └─ ...
 ├─ 全部完成后：读 ledger.status → 冲突消解 → 生成 outline
 └─ 进入 Phase 3.5 专家团评审 → 组稿
```

```
章节草稿(draft)
  → panel.py 生成评审清单（按角色）
  → Lead 以「域专家/怀疑者/实践者」视角逐条消化清单
  → 缺口/疑点 → ledger 标 supplementing → 派补查（子 Agent 或 Lead 直接检索）
  → 修订 → 下一轮（最多 N 轮，N=effort 决定：standard=1 轮，deep=2 轮，exhaustive=red-team）
```

### 反思循环六信号判定表（自 SKILL.md Phase 4 迁入，v6.111）

| 信号 | 判定 | 动作 |
|------|------|------|
| 高优先级空白 | 有 high 空白 | 继续 Drill-down（最优先） |
| 证据不足 | 子主题独立来源 <2（EDR 不提前停止） | supplementing |
| 新增 claim 边际 | 新增/上轮 <0.15 且覆盖 ≥0.6 | 收敛停止 |
| 覆盖率达标 | ≥ 阈值（0.75） | 停止 |
| 边际收益递减 | Δ覆盖率 <0.05 且 ≥0.6 | 收敛停止 |
| 最大轮次 | 达到上限 | 停止 |

### 六状态状态机与 conflict 引用写法（自 SKILL.md Phase 1 迁入，v6.111）

每个子问题 6 状态：`pending`（待搜索）→ `searching`（搜索中）→ `verified`（≥2 独立来源）｜ `conflict`（来源冲突）｜ `supplementing`（补充中，Drill-down）→ `completed`。conflict 由骨架印成 `[WARN] 来源冲突（账本留痕：<note>）`——别把状态留着不改写而只在正文说"已裁决"，读者看的是标签；给了取舍也不等于消解，缺跨域复现就继续留 `conflict`。

**引用 `conflict` 时，正文必须如实并陈矛盾（v6.76）**：校验门不拦引用 conflict（矛盾本身是结论），但也不提醒"有没有把矛盾写成定论"，约束落在写法上——[OK] 写「来源 A 说 X 高于 Y、来源 B 说低于 Y [N]，两者未裁决」；[FAIL] 写「采用 A，其召回率低于 B [N]」（对立面消失）。校验门给 warning 点名引用了哪些 conflict claim（不阻断），看到就检查结论段。
