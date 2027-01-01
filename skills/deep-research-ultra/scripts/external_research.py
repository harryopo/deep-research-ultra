#!/usr/bin/env python3
"""external_research.py — 可选外部重型深研后端（Apodex / MiroMind Responses API）。

定位与硬边界：
- 不是搜索引擎：不接入 SearchEngine 路由、--sources、--probe 或自动正文补全；
- 默认关闭：未设对应 API Key 时明确报缺配置，常规调研完全不受影响；
- 输出一律标记为未核验线索（trust=unverified-lead）：answer.md 与 result.json
  均带标记，且用 ledger.scan_untrusted 扫描；不得绕过证据账本与发布前校验门；
- 只通过 engines.fallback 的公共传输层发请求（TLS 指纹、出口白名单、禁重定向）；
- meta.json / status.json / result.json 不保存 API Key；Bearer 令牌只在内存中的
  请求头里使用。

用法：
    python external_research.py list
    python external_research.py check [apodex|miromind]
    python external_research.py run --provider apodex --question "..." [--submit-only]
    python external_research.py status --session <dir>
    python external_research.py resume --session <dir> [--timeout 1800]
    python external_research.py cancel --session <dir>
"""
from __future__ import annotations

import argparse
import json
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlsplit

SCHEMA_VERSION = 1
TRUST_STATUS = "unverified-lead"
USE_POLICY = (
    "外部模型原始输出，未经证据账本核验；只能作为线索，不得直接作为报告交付"
    "或独立证据引用；须入账本并经 claim_support.py / validate_report.py 校验后才可用于结论。"
)
DEFAULT_POLL_INTERVAL = 10.0
DEFAULT_TIMEOUT = 1800.0
MAX_POLL_ERRORS = 5
TERMINAL_STATES = {"completed", "failed", "cancelled", "incomplete", "expired"}


@dataclass(frozen=True)
class ProviderSpec:
    name: str
    label: str
    base_url: str
    model: str
    api_key_env: str
    model_env: str
    base_url_env: str
    docs_url: str
    note: str


PROVIDERS: Dict[str, ProviderSpec] = {
    "apodex": ProviderSpec(
        name="apodex",
        label="Apodex 官方 Responses API",
        base_url="https://api.apodex.ai/v1",
        model="apodex-1-0-deepresearch",
        api_key_env="APODEX_API_KEY",
        model_env="APODEX_MODEL",
        base_url_env="APODEX_BASE_URL",
        docs_url="https://platform.apodex.ai/docs/responses-api",
        note=(
            "提交 POST /responses（background=true + stream=false），轮询 GET /responses/:id，"
            "取消 POST /responses/:id/cancel；模型名以平台文档为准，可用 --model 或 "
            "APODEX_MODEL 覆盖；费用与额度以平台为准。"
        ),
    ),
    "miromind": ProviderSpec(
        name="miromind",
        label="MiroMind 官方 Responses API",
        base_url="https://api.miromind.ai/v1",
        model="mirothinker-1-7-deepresearch-mini",
        api_key_env="MIROMIND_API_KEY",
        model_env="MIROMIND_MODEL",
        base_url_env="MIROMIND_BASE_URL",
        docs_url="https://platform.miromind.ai/docs",
        note=(
            "官方 OpenAI 兼容 API；平台文档称 Responses API 支持后台 submit/resume/cancel；"
            "部分地区访问受限，未在本机实测账号可用性；模型名以平台文档为准，"
            "可用 --model 或 MIROMIND_MODEL 覆盖；费用与额度以平台为准。"
        ),
    ),
}


class ExternalTransportError(Exception):
    """外部后端传输/协议层失败（错误文本不含任何凭据）。"""


# ---------------------------------------------------------------------------
# 通用工具：时间、原子写、JSON、配置解析
# ---------------------------------------------------------------------------

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _atomic_write_json(path: Path, obj: Any) -> None:
    _atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def _normalize_provider_status(raw: Any) -> str:
    status = str(raw or "unknown").strip().lower()
    if status == "canceled":
        return "cancelled"
    return status


def _validated_base_url(raw: str) -> str:
    value = (raw or "").strip().rstrip("/")
    parts = urlsplit(value)
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        raise ValueError(f"base_url 必须是 http(s) 绝对地址：{value!r}")
    if parts.username or parts.password:
        raise ValueError("base_url 不允许包含用户名或密码")
    if parts.query or parts.fragment:
        raise ValueError("base_url 不允许包含 query 或 fragment")
    return value


def resolve_settings(provider_name: str, model: Optional[str] = None,
                     base_url: Optional[str] = None) -> Dict[str, Any]:
    """解析 provider 配置；只记录变量是否已配置，绝不返回密钥值。"""
    spec = PROVIDERS.get(provider_name)
    if spec is None:
        raise ValueError(
            f"未知 provider: {provider_name}（可选: {', '.join(PROVIDERS)}）")
    raw_base = base_url or os.environ.get(spec.base_url_env) or spec.base_url
    resolved_base = _validated_base_url(raw_base)
    resolved_model = (model or os.environ.get(spec.model_env) or spec.model).strip()
    if not resolved_model:
        raise ValueError("model 不能为空（用 --model 或对应环境变量指定）")
    return {
        "provider": spec.name,
        "label": spec.label,
        "base_url": resolved_base,
        "model": resolved_model,
        "api_key_env": spec.api_key_env,
        "api_key_present": bool(os.environ.get(spec.api_key_env, "").strip()),
        "docs_url": spec.docs_url,
        "note": spec.note,
    }


def _settings_from_meta(meta: Dict[str, Any]) -> Dict[str, Any]:
    provider = str(meta.get("provider") or "")
    spec = PROVIDERS.get(provider)
    if spec is None:
        raise ValueError(f"meta.json 中的 provider 未知：{provider!r}")
    base_url = _validated_base_url(str(meta.get("base_url") or spec.base_url))
    model = str(meta.get("model") or spec.model)
    return {
        "provider": spec.name,
        "label": spec.label,
        "base_url": base_url,
        "model": model,
        "api_key_env": spec.api_key_env,
        "api_key_present": bool(os.environ.get(spec.api_key_env, "").strip()),
        "docs_url": spec.docs_url,
        "note": spec.note,
    }


def _missing_key_message(settings: Dict[str, Any]) -> str:
    return (
        f"缺少环境变量 {settings['api_key_env']}（{settings['label']} 为可选外部后端，"
        f"默认关闭；未配置不影响常规调研）。申请与接口说明：{settings['docs_url']}；"
        f"设为用户级环境变量后重试，切勿写进仓库、报告或聊天记录。"
    )


def _api_key(settings: Dict[str, Any]) -> str:
    key = os.environ.get(settings["api_key_env"], "").strip()
    if not key:
        raise ExternalTransportError(f"缺少环境变量 {settings['api_key_env']}")
    return key


def _egress_denied(settings: Dict[str, Any]) -> str:
    from engines import fallback
    return fallback.egress_denied_reason(f"{settings['base_url']}/responses")


# ---------------------------------------------------------------------------
# 公共传输层封装（禁止裸 urllib；出口白名单 + 禁止重定向）
# ---------------------------------------------------------------------------

def _request_json(method: str, url: str, api_key: str,
                  payload: Optional[Dict[str, Any]] = None,
                  timeout: int = 60) -> Dict[str, Any]:
    from engines import fallback

    denied = fallback.egress_denied_reason(url)
    if denied:
        raise ExternalTransportError(denied)
    fallback.LAST_HTTP_ERROR = ""
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    verb = method.upper()
    if verb == "GET":
        raw = fallback._http_get(
            url, headers=headers, timeout=timeout, max_retries=1,
            allow_redirects=False,
        )
    elif verb == "POST":
        raw = fallback._http_post(
            url, json_body=payload if payload is not None else {},
            headers=headers, timeout=timeout, max_retries=1,
            allow_redirects=False,
        )
    else:
        raise ValueError(f"不支持的 HTTP 方法：{method}")
    if raw is None:
        detail = (fallback.LAST_HTTP_ERROR or "").strip()
        if not detail:
            detail = "HTTP 非 200 或网络异常（重定向已禁止）"
        raise ExternalTransportError(f"{verb} {url} 失败：{detail}")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ExternalTransportError(f"{verb} {url} 响应不是合法 JSON：{exc}") from exc
    if not isinstance(data, dict):
        raise ExternalTransportError(f"{verb} {url} 响应不是 JSON 对象")
    return data


def _responses_url(base_url: str, response_id: Optional[str] = None,
                   action: Optional[str] = None) -> str:
    root = base_url.rstrip("/")
    if not response_id:
        return f"{root}/responses"
    url = f"{root}/responses/{quote(str(response_id), safe='')}"
    if action:
        url = f"{url}/{action}"
    return url


def _unwrap_response(data: Dict[str, Any]) -> Dict[str, Any]:
    nested = data.get("response")
    return nested if isinstance(nested, dict) else data


def _submit(settings: Dict[str, Any], question: str) -> Tuple[Dict[str, Any], str]:
    payload = {
        "model": settings["model"],
        "input": question,
        "background": True,
        "stream": False,
    }
    data = _request_json(
        "POST", _responses_url(settings["base_url"]), _api_key(settings),
        payload=payload, timeout=120,
    )
    response = _unwrap_response(data)
    response_id = str(response.get("id") or "").strip()
    if not response_id:
        raise ExternalTransportError("提交响应缺少 id，无法轮询或恢复")
    return response, response_id


def _get_response(settings: Dict[str, Any], response_id: str) -> Dict[str, Any]:
    data = _request_json(
        "GET", _responses_url(settings["base_url"], response_id),
        _api_key(settings), timeout=60,
    )
    return _unwrap_response(data)


def _cancel_response(settings: Dict[str, Any], response_id: str) -> Dict[str, Any]:
    data = _request_json(
        "POST", _responses_url(settings["base_url"], response_id, action="cancel"),
        _api_key(settings), payload={}, timeout=60,
    )
    return _unwrap_response(data)


# ---------------------------------------------------------------------------
# 响应解析与未核验标记
# ---------------------------------------------------------------------------

def _text_from_content(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    parts: List[str] = []
    for block in content:
        if not isinstance(block, dict):
            continue
        if block.get("type") in ("output_text", "text") and block.get("text"):
            parts.append(str(block["text"]))
        elif block.get("text"):
            parts.append(str(block["text"]))
    return "\n".join(parts).strip()


def parse_output(response: Dict[str, Any]) -> Dict[str, Any]:
    reasoning_items: List[Dict[str, Any]] = []
    tool_calls: List[Dict[str, Any]] = []
    messages: List[str] = []
    output = response.get("output") or []
    if isinstance(output, list):
        for item in output:
            if not isinstance(item, dict):
                continue
            kind = str(item.get("type") or "")
            if kind in ("reasoning", "reasoning_summary"):
                reasoning_items.append(item)
            elif kind in ("tool_call", "function_call", "web_search_call", "mcp_call"):
                tool_calls.append(item)
            elif kind == "message":
                text = _text_from_content(item.get("content"))
                if text:
                    messages.append(text)
            elif kind == "output_text":
                text = str(item.get("text") or "").strip()
                if text:
                    messages.append(text)
    final_answer = messages[-1] if messages else ""
    if not final_answer and isinstance(response.get("output_text"), str):
        final_answer = response["output_text"].strip()
    usage = response.get("usage") if isinstance(response.get("usage"), dict) else {}
    return {
        "final_answer": final_answer,
        "reasoning_items": reasoning_items,
        "tool_calls": tool_calls,
        "usage": usage,
    }


def _untrusted_flags(text: str) -> List[str]:
    try:
        from ledger import scan_untrusted
        return list(scan_untrusted(text or ""))
    except Exception as exc:  # 扫描器不可用时不装作干净
        return [f"scan_unavailable:{type(exc).__name__}"]


def _safe_comment_value(value: Any, limit: int = 120) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.:-]", "_", str(value or ""))
    return cleaned[:limit] or "unknown"


def render_answer_markdown(provider: str, response_id: str, final_answer: str) -> str:
    marker = (f"<!-- drux:external-unverified provider={_safe_comment_value(provider)} "
              f"response_id={_safe_comment_value(response_id)} -->")
    warning = ("> [WARN] 外部深研原始输出，未经证据账本核验；仅作线索，"
               "不得直接作为报告交付或独立证据引用。")
    body = (final_answer or "").strip()
    return f"{marker}\n{warning}\n\n{body}\n" if body else f"{marker}\n{warning}\n\n"


# ---------------------------------------------------------------------------
# 会话读写
# ---------------------------------------------------------------------------

def _default_session_dir(provider: str) -> Path:
    root = Path(".research") / "external"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    candidate = root / f"{provider}-{stamp}"
    n = 1
    while candidate.exists():
        candidate = root / f"{provider}-{stamp}-{n}"
        n += 1
    return candidate


def _load_session(session: str) -> Tuple[Path, Optional[Dict[str, Any]], str]:
    session_dir = Path(session)
    meta_path = session_dir / "meta.json"
    if not meta_path.is_file():
        return session_dir, None, f"未找到会话 meta.json：{meta_path}"
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return session_dir, None, f"读取 meta.json 失败：{exc}"
    if not isinstance(meta, dict):
        return session_dir, None, "meta.json 不是 JSON 对象"
    if not str(meta.get("response_id") or "").strip():
        return session_dir, None, "meta.json 缺少 response_id，无法恢复或取消"
    if str(meta.get("provider") or "") not in PROVIDERS:
        return session_dir, None, f"meta.json 中的 provider 未知：{meta.get('provider')!r}"
    return session_dir, meta, ""


def _load_status(session_dir: Path) -> Dict[str, Any]:
    path = session_dir / "status.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_meta(session_dir: Path, meta: Dict[str, Any]) -> None:
    meta["updated_at"] = _now_iso()
    _atomic_write_json(session_dir / "meta.json", meta)


def _write_status(session_dir: Path, status: Dict[str, Any]) -> None:
    status["updated_at"] = _now_iso()
    _atomic_write_json(session_dir / "status.json", status)


def _base_result(meta: Dict[str, Any], state: str, error: Optional[str] = None) -> Dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "provider": meta.get("provider"),
        "model": meta.get("model"),
        "base_url": meta.get("base_url"),
        "question": meta.get("question"),
        "response_id": meta.get("response_id"),
        "status": state,
        "trust": TRUST_STATUS,
        "evidence_status": "unverified-lead",
        "evidence_gate_bypass": False,
        "use_policy": USE_POLICY,
        "untrusted_flags": [],
        "warnings": [],
        "error": error,
        "completed_at": _now_iso(),
        "docs_url": meta.get("docs_url"),
    }


def _finish_terminal(session_dir: Path, meta: Dict[str, Any],
                     status: Dict[str, Any], snapshot: Dict[str, Any],
                     raw_status: str, elapsed: float) -> int:
    state = _normalize_provider_status(raw_status)
    parsed = parse_output(snapshot)
    flags: List[str] = []
    warnings: List[str] = []
    error_msg: Optional[str] = None

    if state in ("failed", "error"):
        state = "failed"
        err_obj = snapshot.get("error")
        if isinstance(err_obj, dict) and err_obj.get("message"):
            error_msg = str(err_obj["message"])
        elif err_obj:
            error_msg = json.dumps(err_obj, ensure_ascii=False)
        else:
            error_msg = f"provider status={raw_status}"
    elif state == "cancelled":
        error_msg = "response cancelled"
    elif state in ("incomplete", "expired"):
        error_msg = f"provider status={raw_status}"

    if state == "completed":
        final_answer = parsed["final_answer"]
        flags = _untrusted_flags(final_answer)
        _atomic_write_text(
            session_dir / "answer.md",
            render_answer_markdown(str(meta.get("provider")), str(meta.get("response_id")),
                                   final_answer),
        )
        _atomic_write_json(session_dir / "reasoning.json", parsed["reasoning_items"])
        _atomic_write_json(session_dir / "tool_calls.json", parsed["tool_calls"])
        if not final_answer:
            warnings.append("completed 但未解析到 message/output_text 文本，原始响应见 response.json")
        if flags:
            warnings.append("answer 命中注入特征，已记入 result.json；使用前必须人工审查")

    result = _base_result(meta, state, error_msg)
    result.update({
        "provider_status": raw_status,
        "answer_file": "answer.md" if state == "completed" else None,
        "untrusted_flags": flags,
        "warnings": warnings,
        "reasoning_count": len(parsed["reasoning_items"]),
        "tool_call_count": len(parsed["tool_calls"]),
        "usage": parsed["usage"],
        "elapsed_s": round(elapsed, 2),
    })
    _atomic_write_json(session_dir / "result.json", result)

    status.update({
        "state": state,
        "provider_status": raw_status,
        "elapsed_s": round(elapsed, 2),
        "untrusted_flags": flags,
        "error": error_msg,
        "answer_file": "answer.md" if state == "completed" else None,
    })
    status.pop("last_error", None)
    _write_status(session_dir, status)
    _write_meta(session_dir, meta)

    if state == "completed":
        print(f"[OK] 外部深研完成（provider={meta.get('provider')}，"
              f"response_id={meta.get('response_id')}，耗时 {elapsed:.1f}s）")
        print(f"[INFO] 原始答案：{session_dir / 'answer.md'}")
        print("[WARN] 该输出为未核验线索（trust=unverified-lead），不得直接作为报告交付；"
              "须经 ledger.py / claim_support.py / validate_report.py 校验。")
        for warn in warnings:
            print(f"[WARN] {warn}")
        return 0
    print(f"[FAIL] 外部深研任务未完成：state={state} error={error_msg}")
    return 1


def _handle_timeout(session_dir: Path, settings: Dict[str, Any], meta: Dict[str, Any],
                    status: Dict[str, Any], timeout: float, elapsed: float) -> int:
    cancel_note = ""
    provider_status = str(status.get("provider_status") or "")
    try:
        cancel_resp = _cancel_response(settings, str(meta.get("response_id")))
        _atomic_write_json(session_dir / "response.json", cancel_resp)
        provider_status = str(cancel_resp.get("status") or provider_status or "cancelled")
    except ExternalTransportError as exc:
        cancel_note = f"取消请求失败（非致命）：{exc}"
    error_text = f"等待超时（{timeout}s），已尝试取消远端任务"
    result = _base_result(meta, "timeout", error_text)
    result.update({
        "provider_status": provider_status,
        "answer_file": None,
        "elapsed_s": round(elapsed, 2),
        "warnings": [cancel_note] if cancel_note else [],
    })
    _atomic_write_json(session_dir / "result.json", result)
    status.update({
        "state": "timeout",
        "provider_status": provider_status,
        "elapsed_s": round(elapsed, 2),
        "error": error_text,
        "last_error": cancel_note,
    })
    _write_status(session_dir, status)
    _write_meta(session_dir, meta)
    print(f"[FAIL] {error_text}；会话保留，可稍后用 resume --timeout <更长秒数> 继续轮询")
    if cancel_note:
        print(f"[WARN] {cancel_note}")
    return 1


def _poll_session(session_dir: Path, settings: Dict[str, Any], meta: Dict[str, Any],
                  status: Dict[str, Any], poll_interval: float,
                  timeout: float, started: Optional[float] = None) -> int:
    started = time.monotonic() if started is None else started
    response_id = str(meta["response_id"])
    last_state = str(status.get("state") or "")
    consecutive_errors = 0

    while True:
        elapsed = time.monotonic() - started
        try:
            snapshot = _get_response(settings, response_id)
            consecutive_errors = 0
        except ExternalTransportError as exc:
            consecutive_errors += 1
            elapsed = time.monotonic() - started
            status.update({
                "state": "poll_error",
                "response_id": response_id,
                "poll_errors": consecutive_errors,
                "last_error": str(exc),
                "elapsed_s": round(elapsed, 1),
            })
            _write_status(session_dir, status)
            if consecutive_errors >= MAX_POLL_ERRORS:
                _write_meta(session_dir, meta)
                print(f"[FAIL] 连续 {MAX_POLL_ERRORS} 次轮询失败：{exc}；"
                      "会话保留，可稍后 resume")
                return 1
            if elapsed >= timeout:
                return _handle_timeout(session_dir, settings, meta, status,
                                       timeout, elapsed)
            time.sleep(min(poll_interval, max(0.0, timeout - elapsed)))
            continue

        raw_status = str(snapshot.get("status") or "unknown").strip().lower()
        state = _normalize_provider_status(raw_status)
        elapsed = time.monotonic() - started
        _atomic_write_json(session_dir / "response.json", snapshot)
        status.update({
            "state": state,
            "provider_status": raw_status,
            "elapsed_s": round(elapsed, 1),
        })
        status.pop("last_error", None)
        status.pop("poll_errors", None)

        if state in TERMINAL_STATES:
            return _finish_terminal(session_dir, meta, status, snapshot,
                                    raw_status, elapsed)

        _write_status(session_dir, status)
        if elapsed >= timeout:
            return _handle_timeout(session_dir, settings, meta, status,
                                   timeout, elapsed)
        if state != last_state:
            print(f"[INFO] 状态：{raw_status}（已等待 {elapsed:.1f}s）")
        last_state = state
        time.sleep(min(poll_interval, max(0.0, timeout - elapsed)))


# ---------------------------------------------------------------------------
# 子命令
# ---------------------------------------------------------------------------

def _cmd_list(_args: argparse.Namespace) -> int:
    print("== 可选外部重型深研后端（不是搜索引擎；默认关闭，不进入路由/--sources/--probe）==")
    for name, spec in PROVIDERS.items():
        base = os.environ.get(spec.base_url_env) or spec.base_url
        model = os.environ.get(spec.model_env) or spec.model
        configured = bool(os.environ.get(spec.api_key_env, "").strip())
        mark = "[OK]" if configured else "[WARN]"
        state = "API Key 已配置" if configured else "API Key 未配置（可选，默认关闭）"
        print("")
        print(f"{mark} {name} — {spec.label}：{state}")
        print(f"  API Key 环境变量：{spec.api_key_env}")
        print(f"  Base URL：{base}；默认模型：{model}")
        print(f"  接口文档：{spec.docs_url}")
        print(f"  说明：{spec.note}")
    print("")
    print("边界：外部输出只作为未核验线索（trust=unverified-lead），不得绕过证据账本/校验门。")
    print("下一步：python external_research.py check apodex；"
          "python external_research.py run --provider apodex --question \"...\" --submit-only")
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    names = [args.provider] if args.provider else list(PROVIDERS)
    print("== 外部深研后端检查（可选、默认关闭；本命令不触网）==")
    all_ok = True
    for name in names:
        try:
            settings = resolve_settings(name)
        except ValueError as exc:
            print(f"[FAIL] {name}：{exc}")
            all_ok = False
            continue
        problems: List[str] = []
        if not settings["api_key_present"]:
            problems.append(_missing_key_message(settings))
        denied = _egress_denied(settings)
        if denied:
            problems.append(
                f"{denied}；自定义 base_url 需在启动前用 DRUX_EGRESS_ALLOW=<域名> "
                "声明白名单（或改回官方地址）")
        if problems:
            all_ok = False
            print(f"[FAIL] {name}：未就绪（base_url={settings['base_url']}，"
                  f"model={settings['model']}）")
            for problem in problems:
                print(f"  - {problem}")
        else:
            print(f"[OK] {name}：已就绪（base_url={settings['base_url']}，"
                  f"model={settings['model']}；API Key 已配置，未显示值）")
            print(f"  接口文档：{settings['docs_url']}")
    return 0 if all_ok else 1


def _validate_poll_args(poll_interval: float, timeout: float) -> Optional[str]:
    if poll_interval <= 0:
        return "--poll-interval 必须大于 0"
    if timeout <= 0:
        return "--timeout 必须大于 0"
    return None


def _cmd_run(args: argparse.Namespace) -> int:
    try:
        settings = resolve_settings(args.provider, args.model, args.base_url)
    except ValueError as exc:
        print(f"[FAIL] {exc}")
        return 2
    question = (args.question or "").strip()
    if not question:
        print("[FAIL] --question 不能为空")
        return 2
    bad_arg = _validate_poll_args(args.poll_interval, args.timeout)
    if bad_arg:
        print(f"[FAIL] {bad_arg}")
        return 2
    if not settings["api_key_present"]:
        print(f"[FAIL] {_missing_key_message(settings)}")
        return 2
    denied = _egress_denied(settings)
    if denied:
        print(f"[FAIL] {denied}")
        return 2

    session_dir = Path(args.out) if args.out else _default_session_dir(settings["provider"])
    if (session_dir / "meta.json").exists():
        print(f"[FAIL] 目录已有会话：{session_dir}；"
              "请用 resume --session 继续，或换一个 --out 目录")
        return 2
    session_dir.mkdir(parents=True, exist_ok=True)

    try:
        submit_resp, response_id = _submit(settings, question)
    except ExternalTransportError as exc:
        print(f"[FAIL] 提交外部深研任务失败：{exc}")
        return 1

    now = _now_iso()
    meta = {
        "schema_version": SCHEMA_VERSION,
        "provider": settings["provider"],
        "base_url": settings["base_url"],
        "model": settings["model"],
        "question": question,
        "response_id": response_id,
        "trust": TRUST_STATUS,
        "use_policy": USE_POLICY,
        "docs_url": settings["docs_url"],
        "created_at": now,
        "updated_at": now,
    }
    _atomic_write_json(session_dir / "meta.json", meta)
    _atomic_write_json(session_dir / "response.json", submit_resp)
    raw_status = str(submit_resp.get("status") or "submitted").strip().lower()
    status: Dict[str, Any] = {
        "state": _normalize_provider_status(raw_status),
        "provider_status": raw_status,
        "response_id": response_id,
        "elapsed_s": 0.0,
        "created_at": now,
    }
    _write_status(session_dir, status)
    print(f"[OK] 已提交外部深研任务（provider={settings['provider']}，"
          f"response_id={response_id}）")
    print(f"[INFO] 会话目录：{session_dir}")

    if args.submit_only:
        print("[INFO] 后台任务已提交，未轮询；稍后用 "
              f"external_research.py resume --session {session_dir} 继续")
        return 0
    return _poll_session(session_dir, settings, meta, status,
                         args.poll_interval, args.timeout)


def _cmd_status(args: argparse.Namespace) -> int:
    session_dir, meta, error = _load_session(args.session)
    if meta is None:
        print(f"[FAIL] {error}")
        return 2
    status = _load_status(session_dir)
    print(f"== 外部深研会话状态：{session_dir} ==")
    print(f"provider：{meta.get('provider')}；model：{meta.get('model')}")
    print(f"response_id：{meta.get('response_id')}")
    print(f"state：{status.get('state') or 'unknown'}；"
          f"provider_status：{status.get('provider_status') or 'unknown'}")
    print(f"trust：{meta.get('trust') or TRUST_STATUS}（未核验线索，不绕过证据门）")
    print(f"创建时间：{meta.get('created_at') or '未知'}；"
          f"更新时间：{status.get('updated_at') or meta.get('updated_at') or '未知'}")
    if (session_dir / "answer.md").is_file():
        print(f"原始答案：{session_dir / 'answer.md'}")
    if status.get("error"):
        print(f"error：{status.get('error')}")
    if status.get("last_error"):
        print(f"last_error：{status.get('last_error')}")
    return 0


def _cmd_resume(args: argparse.Namespace) -> int:
    bad_arg = _validate_poll_args(args.poll_interval, args.timeout)
    if bad_arg:
        print(f"[FAIL] {bad_arg}")
        return 2
    session_dir, meta, error = _load_session(args.session)
    if meta is None:
        print(f"[FAIL] {error}")
        return 2
    try:
        settings = _settings_from_meta(meta)
    except ValueError as exc:
        print(f"[FAIL] {exc}")
        return 2
    status = _load_status(session_dir)
    if status.get("state") == "completed" and (session_dir / "answer.md").is_file():
        print(f"[OK] 会话已完成，无需恢复：{session_dir / 'answer.md'}")
        print("[WARN] 该输出仍为未核验线索（trust=unverified-lead），使用前须过证据账本与校验门。")
        return 0
    if not settings["api_key_present"]:
        print(f"[FAIL] {_missing_key_message(settings)}")
        return 2
    denied = _egress_denied(settings)
    if denied:
        print(f"[FAIL] {denied}")
        return 2
    print(f"[INFO] 恢复轮询（provider={settings['provider']}，"
          f"response_id={meta.get('response_id')}）；不会重新提交任务")
    return _poll_session(session_dir, settings, meta, status,
                         args.poll_interval, args.timeout)


def _cmd_cancel(args: argparse.Namespace) -> int:
    session_dir, meta, error = _load_session(args.session)
    if meta is None:
        print(f"[FAIL] {error}")
        return 2
    status = _load_status(session_dir)
    if status.get("state") == "completed" and (session_dir / "answer.md").is_file():
        print(f"[INFO] 会话已完成，无需取消：{session_dir / 'answer.md'}")
        return 0
    try:
        settings = _settings_from_meta(meta)
    except ValueError as exc:
        print(f"[FAIL] {exc}")
        return 2
    if not settings["api_key_present"]:
        print(f"[FAIL] {_missing_key_message(settings)}")
        return 2
    denied = _egress_denied(settings)
    if denied:
        print(f"[FAIL] {denied}")
        return 2
    try:
        cancel_resp = _cancel_response(settings, str(meta.get("response_id")))
    except ExternalTransportError as exc:
        print(f"[FAIL] 取消远端任务失败：{exc}")
        return 1
    _atomic_write_json(session_dir / "response.json", cancel_resp)
    provider_status = str(cancel_resp.get("status") or "cancelled").strip().lower()
    state = _normalize_provider_status(provider_status)
    if state not in TERMINAL_STATES:
        state = "cancel_requested"
    error_text = "cancelled by user" if state == "cancelled" else f"cancel requested; provider_status={provider_status}"
    result = _base_result(meta, state, error_text)
    result.update({
        "provider_status": provider_status,
        "answer_file": None,
        "cancel_requested_at": _now_iso(),
    })
    _atomic_write_json(session_dir / "result.json", result)
    status.update({
        "state": state,
        "provider_status": provider_status,
        "error": error_text,
        "elapsed_s": status.get("elapsed_s", 0.0),
    })
    _write_status(session_dir, status)
    _write_meta(session_dir, meta)
    print(f"[OK] 已请求取消远端任务（response_id={meta.get('response_id')}，"
          f"provider_status={provider_status}）")
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="external_research.py",
        description="可选外部重型深研后端（默认关闭；不是搜索引擎，不绕过证据门）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("list", help="列出可选外部深研后端、环境变量与接口文档")
    sp.set_defaults(func=_cmd_list)

    sp = sub.add_parser("check", help="检查环境变量与出口白名单（不触网）")
    sp.add_argument("provider", nargs="?", choices=sorted(PROVIDERS),
                    help="provider 名称；省略则检查全部")
    sp.set_defaults(func=_cmd_check)

    sp = sub.add_parser("run", help="提交后台深研任务并按需轮询")
    sp.add_argument("--provider", choices=sorted(PROVIDERS), default="apodex")
    sp.add_argument("--question", required=True, help="给外部深研模型的完整问题")
    sp.add_argument("--out", help="会话输出目录（默认 .research/external/<provider>-<UTC时间>）")
    sp.add_argument("--model", help="覆盖默认模型（也可用对应 provider 的 model 环境变量）")
    sp.add_argument("--base-url", help="覆盖默认 Base URL（主机仍需在出口白名单内）")
    sp.add_argument("--poll-interval", type=float, default=DEFAULT_POLL_INTERVAL,
                    help=f"轮询间隔秒数（默认 {DEFAULT_POLL_INTERVAL:g}）")
    sp.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT,
                    help=f"本次等待上限秒数（默认 {DEFAULT_TIMEOUT:g}）")
    sp.add_argument("--submit-only", action="store_true",
                    help="只提交后台任务并保存 meta.json，不轮询；稍后用 resume 继续")
    sp.set_defaults(func=_cmd_run)

    sp = sub.add_parser("status", help="查看会话状态（不触网）")
    sp.add_argument("--session", required=True, help="run 创建的会话目录")
    sp.set_defaults(func=_cmd_status)

    sp = sub.add_parser("resume", help="恢复已有会话轮询（不会重新提交任务）")
    sp.add_argument("--session", required=True, help="run 创建的会话目录")
    sp.add_argument("--poll-interval", type=float, default=DEFAULT_POLL_INTERVAL,
                    help=f"轮询间隔秒数（默认 {DEFAULT_POLL_INTERVAL:g}）")
    sp.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT,
                    help=f"本次等待上限秒数（默认 {DEFAULT_TIMEOUT:g}）")
    sp.set_defaults(func=_cmd_resume)

    sp = sub.add_parser("cancel", help="取消远端任务")
    sp.add_argument("--session", required=True, help="run 创建的会话目录")
    sp.set_defaults(func=_cmd_cancel)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    from console import force_utf8
    force_utf8()
    raise SystemExit(main())
