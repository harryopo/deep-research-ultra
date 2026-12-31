#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""HasData Web Scraping API（v6.158.35）——显式调用的网页抓取工具。

边界与计费：
- 只走官方 HTTPS API：POST https://api.hasdata.com/scrape/web，x-api-key 仅从
  HASDATA_API_KEY 环境变量读取，只发送到该主机；经共享传输层 `_http_post` 发送并
  关闭重定向（allow_redirects=False），防止密钥被带到别的主机。
- 与 bing-hasdata（HasData Bing MCP）共享同一个 1,000 credits/月 免费池：
  调用前经 quota_guard 的 bucket="bing-hasdata" 原子预扣，额度不足不发网络请求。
- 官方计费（2026-12 核查）：datacenter 代理 jsRendering=false 1 credit，默认 true 10 credits；
  residential 代理 5 credits（no-JS）/ 15 credits（JS）。默认按 10 credits 保守预扣。
- 不接入自动正文补全链路（body_fetch），避免批量调研隐式消耗额度；只有显式调用才会扣费。

CLI:
    python hasdata_scrape.py --url https://example.com --no-js --format markdown,text
    python hasdata_scrape.py --url https://example.com --output result.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

import quota_guard
from engines.fallback import _http_post as _shared_http_post

HASDATA_SCRAPE_URL = "https://api.hasdata.com/scrape/web"
HASDATA_KEY_ENV = "HASDATA_API_KEY"
DEFAULT_TIMEOUT = 60


def validate_url(url: str) -> str:
    value = str(url or "").strip()
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("url 必须是 http:// 或 https:// 开头的完整地址")
    return value


def build_payload(url: str, *, output_formats: Optional[Sequence[str]] = None,
                  extract_rules: Optional[Dict[str, Any]] = None,
                  ai_extract_rules: Optional[Dict[str, Any]] = None,
                  js_rendering: bool = True,
                  wait_for: Optional[str] = None,
                  screenshot: bool = False) -> Dict[str, Any]:
    """构造 /scrape/web 请求体（纯函数，便于离线测试）。"""
    payload: Dict[str, Any] = {
        "url": validate_url(url),
        "jsRendering": bool(js_rendering),
    }
    if output_formats:
        if isinstance(output_formats, str):
            formats = [output_formats]
        else:
            formats = list(output_formats)
        cleaned = []
        for fmt in formats:
            name = str(fmt).strip().lower()
            if name and name not in cleaned:
                cleaned.append(name)
        if cleaned:
            payload["outputFormat"] = cleaned
    if extract_rules is not None:
        payload["extractRules"] = extract_rules
    if ai_extract_rules is not None:
        payload["aiExtractRules"] = ai_extract_rules
    if wait_for:
        payload["waitFor"] = str(wait_for)
    if screenshot:
        payload["screenshot"] = True
    return payload


def _post_json(url: str, payload: Dict[str, Any], key: str, timeout: int) -> Optional[bytes]:
    """经共享传输层发 POST（独立成函数便于测试注入；禁重定向、单次尝试）。"""
    return _shared_http_post(
        url,
        json_body=payload,
        headers={"x-api-key": key, "Accept": "application/json"},
        timeout=max(1, int(timeout or DEFAULT_TIMEOUT)),
        max_retries=1,
        allow_redirects=False,
    )


def scrape_url(url: str, *, output_formats: Optional[Sequence[str]] = None,
               extract_rules: Optional[Dict[str, Any]] = None,
               ai_extract_rules: Optional[Dict[str, Any]] = None,
               js_rendering: bool = True,
               wait_for: Optional[str] = None,
               screenshot: bool = False,
               timeout: int = DEFAULT_TIMEOUT) -> Optional[Dict[str, Any]]:
    """抓取单个 URL；返回响应 dict，失败/缺 key/额度不足返回 None。

    Returns:
        dict（HTTP 200 且 JSON 对象响应）；None＝未调用或请求失败（通道故障不冒充空结果）。
    """
    key = os.environ.get(HASDATA_KEY_ENV, "").strip()
    if not key:
        print(f"[WARN] 缺少配置: {HASDATA_KEY_ENV}，未发起 HasData 抓取", file=sys.stderr)
        return None
    try:
        payload = build_payload(
            url, output_formats=output_formats, extract_rules=extract_rules,
            ai_extract_rules=ai_extract_rules, js_rendering=js_rendering,
            wait_for=wait_for, screenshot=screenshot,
        )
    except ValueError as exc:
        print(f"[WARN] HasData scrape 参数错误: {exc}", file=sys.stderr)
        return None

    units = quota_guard.estimate_units("hasdata-scrape", "scrape", js_rendering=js_rendering)
    if not quota_guard.reserve_or_warn("hasdata-scrape", units, "scrape",
                                       note=str(url)[:80]):
        return None

    try:
        raw = _post_json(HASDATA_SCRAPE_URL, payload, key,
                         max(1, int(timeout or DEFAULT_TIMEOUT)))
    except Exception as exc:
        print(f"[WARN] HasData scrape 请求失败: {type(exc).__name__}: {str(exc)[:160]}",
              file=sys.stderr)
        return None
    if not raw:
        print("[WARN] HasData scrape 请求失败或非 200（共享传输层返回空）", file=sys.stderr)
        return None
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except (ValueError, TypeError, AttributeError):
        print("[WARN] HasData scrape 返回非 JSON 响应", file=sys.stderr)
        return None
    if not isinstance(data, dict):
        print("[WARN] HasData scrape 返回 JSON 非对象", file=sys.stderr)
        return None
    return data


def _parse_json_object(raw: Optional[str], flag: str) -> Optional[Dict[str, Any]]:
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise ValueError(f"{flag} 不是合法 JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{flag} 必须是 JSON 对象")
    return data


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="HasData Web Scraping API（共享 Bing MCP 月度额度池）")
    parser.add_argument("--url", required=True, help="要抓取的 http(s) URL")
    parser.add_argument("--format", default="markdown",
                        help="outputFormat，逗号分隔：markdown,text,html（默认 markdown）")
    parser.add_argument("--extract-rules", default="",
                        help="CSS 提取规则 JSON 对象，如 '{\"title\":\"h1\"}'")
    parser.add_argument("--ai-extract-rules", default="",
                        help="AI 提取规则 JSON 对象（可能按接口另行计费）")
    parser.add_argument("--wait-for", default="", help="等待出现的 CSS 选择器")
    parser.add_argument("--no-js", action="store_true",
                        help="关闭 JS 渲染（datacenter 1 credit；默认开启 10 credits）")
    parser.add_argument("--screenshot", action="store_true", help="同时返回截图")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="超时秒数")
    parser.add_argument("--output", default="", help="把响应 JSON 写入文件")
    args = parser.parse_args(argv)

    try:
        formats = [part.strip() for part in str(args.format).split(",") if part.strip()]
        rules = _parse_json_object(args.extract_rules, "--extract-rules")
        ai_rules = _parse_json_object(args.ai_extract_rules, "--ai-extract-rules")
    except ValueError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2

    data = scrape_url(
        args.url, output_formats=formats, extract_rules=rules,
        ai_extract_rules=ai_rules, js_rendering=not args.no_js,
        wait_for=args.wait_for or None, screenshot=args.screenshot,
        timeout=args.timeout,
    )
    if data is None:
        return 1
    text = json.dumps(data, ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
        print(f"[OK] 已写入 {args.output}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
