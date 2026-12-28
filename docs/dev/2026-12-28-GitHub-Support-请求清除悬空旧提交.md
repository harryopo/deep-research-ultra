# GitHub Support 请求：清除重写历史后的悬空旧提交（dangling old commits）

## 背景（已核实）

- 2026-12-21 对**公开仓库** `harryopo/deep-research-ultra` 做了全历史重写（隐私脱敏：本机路径 / 用户名）
  并 force-push 了全部四个分支（`main`、`master`、`plan-a/plugin-shell`、`plan-b/continued-optimization`），
  commit 身份统一为 `harryopo <harryopo@users.noreply.github.com>`。
- 重写后旧提交仍可按 SHA 直接访问（悬空对象 / 缓存视图）。今天用 `gh api` 实测仍返回 200 的旧 SHA：
  - `c2aceb63470b6e637abd31d70bd46718212760c0`
  - `9840e2361c75bdc2790d7480b71bf183af1b8b4c`
  （`61221d9…` 已 422，说明部分对象已被回收——但上述两个还在。）
- 这类对象只能由 GitHub 侧 GC；仓库所有者无法从本地清除。

## 怎么提

打开 https://support.github.com/contact （登录 `harryopo` 账号）→ 选择与 **Repository / Removing data**（或 Sensitive Data）相关的表单
→ 把下面的标题与正文贴进去，填上仓库 `harryopo/deep-research-ultra`。
（也可以顺带在工单里问一句 GitHub 侧是否能在 GC 后确认这些 SHA 不再可访问。）

## Ticket 正文（英文）

**Subject:** Request to purge cached unreachable commits after a history rewrite (privacy remediation) — harryopo/deep-research-ultra

Hello GitHub Support,

On 2026-12-21 I force-pushed rewritten history to the public repository harryopo/deep-research-ultra
(all four branches: main, master, plan-a/plugin-shell, plan-b/continued-optimization). The rewrite was
done to remove personal information (local filesystem paths and a local account name) from commit contents.
All commit identities were also replaced with a GitHub noreply address.

After the force-push, some pre-rewrite commits are still retrievable on github.com by direct SHA
(cached / unreachable "dangling" objects), for example:

- c2aceb63470b6e637abd31d70bd46718212760c0
- 9840e2361c75bdc2790d7480b71bf183af1b8b4c

(Verified today via the REST API: GET /repos/harryopo/deep-research-ultra/commits/<sha> still returns 200.)

Could you please run garbage collection / purge these unreachable commits and any cached views
(commit pages, API responses, caches) so that they are no longer accessible by SHA?

Please let me know if you need anything else from me (e.g. the old branch tips or a fuller list of
affected SHAs).

Thank you,
harryopo

## 相关但不同的问题

- `harryopo/ai-dev-workflow`（本地主仓库，分支 master）里 `deep-research-ultra`
  的 gitlink（mode 160000）仍指向重写前的旧提交 `61221d9234fd…`，与重写后的仓库对不上——
  这个在本地更新 gitlink 指到 `c7f265a` 即可（未改，等确认）。