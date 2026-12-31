"""月度免费额度闸门（v6.158.32）——按自然月严格记账，调用前预扣、超额硬拦截。

为什么需要这层：Tavily / Firecrawl / 元宝搜索的免费额度都是「每月限量、超额计费」。
只在文档里写一句「别用超」不是机制——真正能防扣费的是在**发网络请求之前**做一次
原子预扣：额度不足就直接返回，连请求都不发。

设计约束：
- 一个引擎一个自然月一行计数（SQLite `monthly_usage`，主键 (engine, month)），
  另记 `usage_events` 审计流水；跨进程/多 Agent 并发用 `BEGIN IMMEDIATE` 串行预扣。
- 预扣即在调用前把额度记上（无论这次网络成功还是失败都计入）——失败调用宁可多记
  一次，也不拿「可能不计费」去赌超限扣费；额度宁可保守，不能越线。
- 月度键用本地时间 `YYYY-MM`；跨月自动从 0 起算，不需要手工清零。
- 默认上限在官方免费额度上留 5% 安全垫（1900/2000、950/1000、950/1000）：
  用于覆盖本闸门上线前已发生的未记账调用、供应商口径差异与重试；
  可用环境变量 `TAVILY_MONTHLY_LIMIT` / `FIRECRAWL_MONTHLY_LIMIT` /
  `YUANBAO_MONTHLY_LIMIT` / `HASDATA_MONTHLY_LIMIT` 显式覆盖（填你确认过的可用余量）。
- 共享额度池：HasData 的 Bing MCP（10 credits/成功调用）与网页抓取 API（按渲染/代理
  1/5/10/15 credits/成功调用）共用同一个 1,000 credits/月 免费池；两者走同一 bucket
  预扣，总用量不会各自按 950 上限重复计算导致超支（v6.158.35）。
  `HASDATA_MONTHLY_LIMIT` 为首选覆盖变量，兼容旧名 `HASDATA_BING_MONTHLY_LIMIT`。
- 数据库路径默认 `~/.deep-research-ultra/quota_usage.sqlite3`；
  用 `DRUX_QUOTA_DB` 可改（测试用临时文件隔离，绝不碰真实额度账）。

CLI:
    python quota_guard.py                 # 本月用量总览
    python quota_guard.py --json          # 机器可读
    python quota_guard.py --history 20    # 最近 20 条调用流水
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

# 官方免费口径（2026-12 核查）：
#   yuanbao  腾讯云 WSA 搜索：约 2000 次/月（2026-12 口径；邀请/活动可能不同）
#   tavily   Researcher：1000 credits/月；search basic 1 / advanced 2 credit，
#            extract 1 credit / 5 URL（advanced 2），crawl = map + extract
#   firecrawl Free：1000 credits/月；search 2 credits / 10 results，
#            scrape/crawl 1 credit/页，map 1 credit/次
#   bing-hasdata  HasData Bing MCP：1000 credits/月（≈100 次，无需绑卡），
#            10 credits / 成功调用（见 github.com/HasData/bing-mcp）
#   hasdata-scrape HasData 网页抓取 API：与 bing-hasdata 共享同一个 1000 credits/月 池；
#            datacenter 代理：jsRendering=false 1 credit / true（API 默认）10 credits；
#            residential 代理：5 credits（no JS）/ 15 credits（JS）
SPECS: Dict[str, Dict[str, Any]] = {
    "yuanbao": {
        "label": "元宝搜索",
        "free_monthly": 2000,
        "default_limit": 1900,
        "unit": "次",
        "env": "YUANBAO_MONTHLY_LIMIT",
        "console": "腾讯云 WSA 控制台",
    },
    "tavily": {
        "label": "Tavily",
        "free_monthly": 1000,
        "default_limit": 950,
        "unit": "credits",
        "env": "TAVILY_MONTHLY_LIMIT",
        "console": "app.tavily.com",
    },
    "firecrawl": {
        "label": "Firecrawl",
        "free_monthly": 1000,
        "default_limit": 950,
        "unit": "credits",
        "env": "FIRECRAWL_MONTHLY_LIMIT",
        "console": "www.firecrawl.dev",
    },
    # HasData Bing MCP：10 credits/成功调用；免费 1,000 credits/月（≈100 次，无需绑卡）
    # 与 hasdata-scrape 共用同一个 bucket="bing-hasdata" 的月度池。
    "bing-hasdata": {
        "label": "Bing MCP",
        "free_monthly": 1000,
        "default_limit": 950,
        "unit": "credits",
        "env": "HASDATA_MONTHLY_LIMIT",
        "env_aliases": ["HASDATA_BING_MONTHLY_LIMIT"],
        "console": "app.hasdata.com",
        "bucket": "bing-hasdata",
    },
    # HasData 网页抓取 API（api.hasdata.com/scrape/web）：共享上条 1,000 credits/月 免费池
    "hasdata-scrape": {
        "label": "HasData 网页抓取",
        "free_monthly": 1000,
        "default_limit": 950,
        "unit": "credits",
        "env": "HASDATA_MONTHLY_LIMIT",
        "env_aliases": ["HASDATA_BING_MONTHLY_LIMIT"],
        "console": "app.hasdata.com",
        "bucket": "bing-hasdata",
    },
}


def _bucket(engine: str) -> str:
    """额度计数桶：共享池的引擎共用一个 bucket，避免各自计费导致总用量超限。"""
    return str(SPECS[engine].get("bucket") or engine)


def _env_candidates(engine: str) -> List[str]:
    spec = SPECS[engine]
    names = [spec.get("env", "")] + list(spec.get("env_aliases") or [])
    return [n for n in names if n]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS monthly_usage (
    engine TEXT NOT NULL,
    month TEXT NOT NULL,
    used INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (engine, month)
);
CREATE TABLE IF NOT EXISTS usage_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    engine TEXT NOT NULL,
    month TEXT NOT NULL,
    units INTEGER NOT NULL,
    action TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'reserved',
    note TEXT NOT NULL DEFAULT ''
);
"""


class QuotaExceeded(RuntimeError):
    """本月额度不足：调用方必须放弃本次网络请求。"""

    def __init__(self, engine: str, used: int, requested: int, limit: int, month: str):
        self.engine = engine
        self.used = used
        self.requested = requested
        self.limit = limit
        self.month = month
        label = SPECS.get(engine, {}).get("label", engine)
        remaining = max(0, limit - used)
        super().__init__(
            f"{label}({engine}) 本月（{month}）免费额度不足：已用 {used}/{limit}，"
            f"本次需 {requested}，剩余 {remaining} —— 已拦截，未发网络请求"
        )


def db_path() -> Path:
    """额度库路径；测试用 DRUX_QUOTA_DB 指向临时文件。"""
    override = (os.environ.get("DRUX_QUOTA_DB") or "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".deep-research-ultra" / "quota_usage.sqlite3"


def current_month(now: Optional[datetime] = None) -> str:
    return (now or datetime.now()).strftime("%Y-%m")


def get_limit(engine: str) -> int:
    """当前生效的月度硬上限（环境变量覆盖 > 默认安全垫）。

    共享池的别名引擎读取同一组环境变量：首选 HASDATA_MONTHLY_LIMIT，
    兼容旧名 HASDATA_BING_MONTHLY_LIMIT。
    """
    if engine not in SPECS:
        raise KeyError(f"未配置月度额度的引擎：{engine}")
    for env_name in _env_candidates(engine):
        raw = (os.environ.get(env_name) or "").strip()
        if not raw:
            continue
        try:
            v = int(raw)
            if v >= 0:
                return v
        except ValueError:
            pass
    return int(SPECS[engine]["default_limit"])


def is_quota_limited(name: str) -> bool:
    """该引擎是否有「按月限量的免费额度」闸门。"""
    return (name or "").strip() in SPECS


def _connect() -> sqlite3.Connection:
    p = db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=15)
    conn.execute("PRAGMA busy_timeout=15000")
    conn.executescript(_SCHEMA)
    conn.commit()
    return conn


def reserve(engine: str, units: int = 1, action: str = "search",
            note: str = "", month: Optional[str] = None,
            now: Optional[datetime] = None) -> Dict[str, Any]:
    """原子预扣本月额度；不足时抛 QuotaExceeded（不写计数、不扣）。

    返回 {"engine","month","used","units","limit","remaining"}。
    """
    if engine not in SPECS:
        raise KeyError(f"未配置月度额度的引擎：{engine}")
    try:
        units = int(units)
    except (TypeError, ValueError):
        units = 1
    if units < 1:
        units = 1
    month = month or current_month(now)
    limit = get_limit(engine)
    bucket = _bucket(engine)
    ts = (now or datetime.now()).isoformat(timespec="seconds")
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT used FROM monthly_usage WHERE engine=? AND month=?",
            (bucket, month),
        ).fetchone()
        used = int(row[0]) if row else 0
        if used + units > limit:
            conn.execute("ROLLBACK")
            raise QuotaExceeded(engine, used, units, limit, month)
        new_used = used + units
        if row:
            conn.execute(
                "UPDATE monthly_usage SET used=?, updated_at=? WHERE engine=? AND month=?",
                (new_used, ts, bucket, month),
            )
        else:
            conn.execute(
                "INSERT INTO monthly_usage(engine, month, used, updated_at) VALUES(?,?,?,?)",
                (bucket, month, new_used, ts),
            )
        conn.execute(
            "INSERT INTO usage_events(ts, engine, month, units, action, status, note) "
            "VALUES(?,?,?,?,?,?,?)",
            (ts, engine, month, units, action[:40], "reserved", str(note or "")[:200]),
        )
        conn.execute("COMMIT")
        return {
            "engine": engine,
            "bucket": bucket,
            "month": month,
            "used": new_used,
            "units": units,
            "limit": limit,
            "remaining": limit - new_used,
        }
    except QuotaExceeded:
        raise
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise
    finally:
        conn.close()


def reserve_or_warn(engine: str, units: int = 1, action: str = "search",
                    note: str = "") -> bool:
    """引擎入口用：真预扣成功返 True；额度不足打印一行并返 False。"""
    try:
        reserve(engine, units=units, action=action, note=note)
        return True
    except QuotaExceeded as exc:
        print(f"[ERROR] 月度额度闸门拦截：{exc}", file=sys.stderr)
        return False


def estimate_units(engine: str, action: str = "search", **kwargs: Any) -> int:
    """按供应商计费口径估算一次调用要预扣多少额度（保守向上取整）。"""
    engine = (engine or "").strip()
    action = (action or "search").strip().lower()

    if engine == "yuanbao":
        return 1

    if engine == "tavily":
        if action == "search":
            depth = str(kwargs.get("search_depth", "basic")).lower()
            return 2 if depth == "advanced" else 1
        if action == "extract":
            urls = kwargs.get("urls") or []
            if isinstance(urls, (list, tuple, set)):
                n = max(1, len(urls))
            else:
                n = 1
            depth = str(kwargs.get("extract_depth", "basic")).lower()
            per = 2 if depth == "advanced" else 1
            return max(1, math.ceil(n / 5.0)) * per
        if action == "crawl":
            pages = max(1, int(kwargs.get("max_pages") or 10))
            depth = str(kwargs.get("extract_depth", "basic")).lower()
            per_extract = 2 if depth == "advanced" else 1
            mapping = max(1, math.ceil(pages / 10.0))
            extraction = max(1, math.ceil(pages / 5.0)) * per_extract
            return mapping + extraction
        return 1

    if engine == "firecrawl":
        if action == "search":
            limit = max(1, int(kwargs.get("max_results") or kwargs.get("limit") or 10))
            units = 2 * max(1, math.ceil(limit / 10.0))
            if kwargs.get("scrape_options"):
                units += limit          # 同调用抓全文按 scrape 另计，保守预扣
            return units
        if action in ("extract", "scrape"):
            formats = kwargs.get("formats") or ["markdown"]
            extra = 4 if any(str(f).lower() in {"json", "query", "highlights"} for f in formats) else 0
            return 1 + extra
        if action == "crawl":
            return max(1, int(kwargs.get("max_pages") or 1))
        if action == "map":
            return 1
        return 1

    if engine == "bing-hasdata":
        return 10           # HasData Bing MCP：10 credits / 成功调用

    if engine == "hasdata-scrape":
        # HasData Web Scraping API 官方计费口径（2026-12 核查）：
        #   datacenter: jsRendering=false 1 / true 10（API 默认渲染开）
        #   residential: no-JS 5 / JS 15
        js_raw = kwargs.get("js_rendering", kwargs.get("jsRendering", True))
        if isinstance(js_raw, str):
            js = js_raw.strip().lower() not in {"0", "false", "no", "off", ""}
        else:
            js = bool(js_raw)
        proxy = str(kwargs.get("proxy") or kwargs.get("proxy_type")
                    or kwargs.get("proxyType") or "").strip().lower()
        residential = bool(proxy) and proxy not in {
            "datacenter", "datacenter_proxy", "datacenter-proxy", "none", "false",
        }
        if residential:
            return 15 if js else 5
        return 10 if js else 1

    return 1


def get_status(engine: str, month: Optional[str] = None) -> Dict[str, Any]:
    """某引擎某月的额度快照（只读；库不存在会建空库；共享池引擎读同一个 bucket）。"""
    if engine not in SPECS:
        raise KeyError(f"未配置月度额度的引擎：{engine}")
    month = month or current_month()
    limit = get_limit(engine)
    bucket = _bucket(engine)
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT used FROM monthly_usage WHERE engine=? AND month=?",
            (bucket, month),
        ).fetchone()
    finally:
        conn.close()
    used = int(row[0]) if row else 0
    remaining = max(0, limit - used)
    spec = SPECS[engine]
    return {
        "engine": engine,
        "bucket": bucket,
        "label": spec["label"],
        "month": month,
        "used": used,
        "limit": limit,
        "remaining": remaining,
        "unit": spec["unit"],
        "free_monthly": spec["free_monthly"],
        "env": spec["env"],
        "percent": round((used / limit * 100.0), 1) if limit > 0 else 100.0,
    }


def remaining(engine: str, month: Optional[str] = None) -> int:
    return get_status(engine, month)["remaining"]


def is_exhausted(engine: str, month: Optional[str] = None, units: int = 1) -> bool:
    return remaining(engine, month) < max(1, int(units or 1))


def history(limit: int = 20, month: Optional[str] = None) -> List[Dict[str, Any]]:
    month = month or current_month()
    n = max(1, int(limit or 20))
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT ts, engine, month, units, action, status, note FROM usage_events "
            "WHERE month=? ORDER BY id DESC LIMIT ?",
            (month, n),
        ).fetchall()
    finally:
        conn.close()
    return [
        {"ts": r[0], "engine": r[1], "month": r[2], "units": r[3],
         "action": r[4], "status": r[5], "note": r[6]}
        for r in rows
    ]


def report(month: Optional[str] = None) -> List[Dict[str, Any]]:
    """按额度池汇总（共享池只出一行，避免把同一份已用量重复计数展示）。"""
    month = month or current_month()
    seen = set()
    out: List[Dict[str, Any]] = []
    for name in SPECS:
        bucket = _bucket(name)
        if bucket in seen:
            continue
        seen.add(bucket)
        out.append(get_status(name, month))
    return out


def format_report(month: Optional[str] = None) -> str:
    month = month or current_month()
    rows = report(month)
    lines = [
        f"[DATE] 月度免费额度台账（{month}）｜调用前预扣，超额硬拦截（不发网络请求）",
        f"  库：{db_path()}",
    ]
    for r in rows:
        shared = ""
        if r["bucket"] != r["engine"] or r["engine"] == "bing-hasdata":
            shared = "  ｜共享池：Bing MCP + HasData 网页抓取"
        lines.append(
            f"  {r['label']:<8} {r['engine']:<10} 已用 {r['used']:>4}/{r['limit']:<4} "
            f"（剩 {r['remaining']:>4} {r['unit']}）  官方免费 {r['free_monthly']} "
            f"｜覆盖上限：{r['env']}{shared}"
        )
    lines.append("  [INFO] 预扣=发请求前计入（失败的调用也保守计入）；默认留 5% 安全垫，")
    lines.append("         可用环境变量把上限改成你确认过的余量；跨月自动从 0 起算。")
    lines.append("  [INFO] --probe 也会发真实请求，同样消耗额度（每条 1 次起步；Bing MCP 10 credits/次）。")
    lines.append("  [INFO] HasData 共享池：Bing MCP 10 credits/次；网页抓取默认（JS 渲染）10、--no-js 1、residential 5/15。")
    return "\n".join(lines)


def prioritize_engines(engines: Sequence[Any]) -> List[Any]:
    """把不限次数的引擎排在前面，限额免费引擎作为补充放后面（各自保持原相对顺序）。"""
    unlimited: List[Any] = []
    limited: List[Any] = []
    for eng in engines:
        name = eng.get_name() if hasattr(eng, "get_name") else str(eng)
        (limited if is_quota_limited(name) else unlimited).append(eng)
    return unlimited + limited


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="深度调研月度免费额度台账与闸门")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--month", default="", help="指定月份 YYYY-MM（默认本月）")
    parser.add_argument("--history", type=int, default=0, help="附最近 N 条调用流水")
    args = parser.parse_args(argv)
    month = args.month.strip() or current_month()
    if args.json:
        payload: Dict[str, Any] = {
            "month": month,
            "db": str(db_path()),
            "engines": report(month),
        }
        if args.history:
            payload["history"] = history(args.history, month)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    print(format_report(month))
    if args.history:
        rows = history(args.history, month)
        print(f"\n最近 {len(rows)} 条调用流水：")
        for r in rows:
            print(f"  {r['ts']}  {r['engine']:<9} x{r['units']:<2} {r['action']:<8} {r['status']}"
                  + (f"  {r['note']}" if r['note'] else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
