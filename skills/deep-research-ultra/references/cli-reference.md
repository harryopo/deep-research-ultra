# 命令速查（自 SKILL.md 迁出，v6.111）

> 全部子命令与常用参数组合。每轮要抄的账本签名表仍在 SKILL.md §14.3。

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

> **建议 `--sources` 已经剔掉配置没就绪的引擎**（回执用 ⛔ 单独点名，不会不吭声少一个源）。
> 所以可以直接照抄那条命令——但"此刻出不出数据"仍然只有 `--probe` 说得准：
> 路由链是静态表，tavily 配了 key 也可能当天 429。实测过一版自相矛盾的回执：
> 上面刚给 `tavily` 打 ❌（没配 key），下面就把 tavily 写进建议 `--sources`。

---

### 13.1 首次使用必做

```bash
# 1. 配置 MCP（推荐 --core 免费模式）
#    ⚠️ 这一步在有 bash 的机器上才是一条命令；Windows / 无 bash 环境走下面的
#       Python 等价路径——它直接写 .mcp.json，不依赖任何宿主 CLI，
#       这也是 mcp_config_writer.py 存在的理由（本机实测：Windows 上没有
#       Claude Code CLI，setup-mcp.sh 那条指引是死路）。
bash "${SKILL_DIR}/scripts/setup-mcp.sh" --core
# 无 bash 时（Windows / 精简容器）——逐条注册，等价于 --core 的三个 server：
#   python "${SKILL_DIR}/scripts/mcp_config_writer.py" --out ./.mcp.json \
#       --server open-websearch --env DEFAULT_SEARCH_ENGINE=bing --env MODE=stdio \
#       -- npx -y open-websearch@latest
#   python "${SKILL_DIR}/scripts/mcp_config_writer.py" --out ./.mcp.json \
#       --server arxiv -- uvx arxiv-mcp-server      # 需要 uv（pip install uv），没有就跳过这条
#   python "${SKILL_DIR}/scripts/mcp_config_writer.py" --out ./.mcp.json \
#       --server paper-search -- npx -y paper-search-mcp@latest
#   python "${SKILL_DIR}/scripts/mcp_config_writer.py" --out ./.mcp.json --list  # 核对
# 注意 --out 写的是**当前目录**的 .mcp.json：换个目录要重新跑，或用 --out 指到
# 那个目录（research.py 只读它自己工作目录下的配置）。

# 2. 检查数据源可用性
python "${SKILL_DIR}/scripts/research.py" --mcp-check

# 3. 列出所有可用引擎（共 34 个）
python "${SKILL_DIR}/scripts/research.py" --list

# 4. 必装 curl_cffi（全引擎共用的 TLS 指纹伪装，--env-check 会判它硬缺失）
pip install curl_cffi

# 5.（可选）配置 GITHUB_TOKEN 增强 GitHub 深度搜索
export GITHUB_TOKEN=your_token
```

