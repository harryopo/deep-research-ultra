# -*- coding: utf-8 -*-
"""v6.165.0 回归：可选外部深研后端（默认关闭、可恢复、不绕过证据门）。

覆盖：
- list/check 不触网且提示完整（缺 Key 可行动、不显示密钥值）；
- run 提交 + 轮询 + 完成落盘（answer.md 未核验标记、result.json 信任标记、reasoning/tool_calls）；
- answer 命中注入特征会记录 untrusted_flags；
- 远端失败 / 轮询连续错误 / 超时取消都返回非零并保留可恢复会话；
- submit-only → resume 不重新提交；resume 缺 Key 明确拒绝且不触网；
- cancel 更新状态且不发散密钥；
- 出口白名单只放行两家 API 主机，传输层禁用重定向；
- 文档写清默认关闭、安装配置入口与证据门边界。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
SKILL_ROOT = SCRIPTS.parent
REPO_ROOT = SKILL_ROOT.parents[1]
sys.path.insert(0, str(SCRIPTS))

import external_research as er  # noqa: E402
from engines import fallback  # noqa: E402

EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF\u2300-\u23FF\u2B00-\u2BFF\u2139\uFE0F\u200D]"
)
SECRET = "unit-test-fake-key-0123456789"


def _clean_env(monkeypatch):
    for name in ("APODEX_API_KEY", "MIROMIND_API_KEY", "APODEX_MODEL",
                 "MIROMIND_MODEL", "APODEX_BASE_URL", "MIROMIND_BASE_URL",
                 "DRUX_EGRESS_ALLOW"):
        monkeypatch.delenv(name, raising=False)


def _b(obj):
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


class FakeTransport:
    """把公共传输层的 _http_post / _http_get 换成内存假实现。"""

    def __init__(self, submit_resp=None, poll_resps=None, cancel_resp=None):
        self.submit_resp = submit_resp or {"id": "resp_1", "status": "queued"}
        self.poll_resps = list(poll_resps or [])
        self.cancel_resp = cancel_resp or {"id": "resp_1", "status": "cancelled"}
        self.calls = []
        self.get_index = 0
        self.submit_error = None
        self.poll_error = None
        self.cancel_error = None

    def install(self, monkeypatch):
        monkeypatch.setattr(fallback, "_http_post", self.post)
        monkeypatch.setattr(fallback, "_http_get", self.get)

    def post(self, url, json_body=None, data=None, headers=None, timeout=30,
             max_retries=3, proxy=None, impersonate="chrome",
             allow_redirects=True):
        self.calls.append({"method": "POST", "url": url, "payload": json_body,
                           "headers": dict(headers or {}),
                           "allow_redirects": allow_redirects})
        if url.endswith("/cancel"):
            if self.cancel_error:
                fallback.LAST_HTTP_ERROR = self.cancel_error
                return None
            return _b(self.cancel_resp)
        if self.submit_error:
            fallback.LAST_HTTP_ERROR = self.submit_error
            return None
        return _b(self.submit_resp)

    def get(self, url, headers=None, timeout=15, max_retries=3, proxy=None,
            impersonate="chrome124", allow_redirects=True):
        self.calls.append({"method": "GET", "url": url, "payload": None,
                           "headers": dict(headers or {}),
                           "allow_redirects": allow_redirects})
        if self.poll_error:
            fallback.LAST_HTTP_ERROR = self.poll_error
            return None
        assert self.poll_resps, "测试没有配置轮询响应"
        item = self.poll_resps[min(self.get_index, len(self.poll_resps) - 1)]
        self.get_index += 1
        return _b(item)


def _install_clock(monkeypatch):
    clock = {"t": 0.0}
    monkeypatch.setattr(er.time, "monotonic", lambda: clock["t"])

    def _sleep(seconds):
        clock["t"] += max(float(seconds), 0.01)

    monkeypatch.setattr(er.time, "sleep", _sleep)
    return clock


def _completed(answer="研究结论：A 成立。\n参考 https://example.org/report"):
    return {
        "id": "resp_1",
        "status": "completed",
        "output": [
            {"type": "reasoning", "summary": [{"type": "summary_text", "text": "内部推理"}]},
            {"type": "tool_call", "name": "search", "arguments": "{\"q\": \"x\"}"},
            {"type": "message", "role": "assistant",
             "content": [{"type": "output_text", "text": answer}]},
        ],
        "usage": {"input_tokens": 3, "output_tokens": 5, "total_tokens": 8},
    }


def test_list_and_check_are_actionable_and_never_print_secret(monkeypatch, capsys):
    _clean_env(monkeypatch)

    assert er.main(["list"]) == 0
    out = capsys.readouterr().out
    assert "apodex" in out and "miromind" in out
    assert "APODEX_API_KEY" in out and "MIROMIND_API_KEY" in out
    assert "https://platform.apodex.ai/docs/responses-api" in out
    assert "https://platform.miromind.ai/docs" in out
    assert "默认关闭" in out and "trust=unverified-lead" in out
    assert "不进入路由" in out and "不得绕过证据账本" in out
    assert not EMOJI_RE.search(out)

    assert er.main(["check", "apodex"]) == 1
    out = capsys.readouterr().out
    assert "缺少环境变量 APODEX_API_KEY" in out
    assert "默认关闭" in out and "https://platform.apodex.ai/docs/responses-api" in out

    monkeypatch.setenv("APODEX_API_KEY", SECRET)
    assert er.main(["check", "apodex"]) == 0
    out = capsys.readouterr().out
    assert "[OK] apodex" in out and "API Key 已配置" in out
    assert SECRET not in out, "check 绝不能打印密钥值或前缀"

    # 不指定 provider 时检查全部：miromind 缺 Key 则整体未就绪
    assert er.main(["check"]) == 1
    out = capsys.readouterr().out
    assert "MIROMIND_API_KEY" in out


def test_run_submit_poll_complete_writes_unverified_artifacts(monkeypatch, tmp_path, capsys):
    _clean_env(monkeypatch)
    monkeypatch.setenv("APODEX_API_KEY", SECRET)
    _install_clock(monkeypatch)
    fake = FakeTransport(
        submit_resp={"id": "resp_1", "status": "queued"},
        poll_resps=[{"id": "resp_1", "status": "in_progress"}, _completed()],
    )
    fake.install(monkeypatch)
    session = tmp_path / "apodex-run"

    rc = er.main(["run", "--provider", "apodex", "--question", "测试外部深研",
                  "--out", str(session), "--poll-interval", "1", "--timeout", "20"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "[OK] 外部深研完成" in out and "未核验线索" in out and "[WARN]" in out
    assert not EMOJI_RE.search(out)

    for name in ("meta.json", "status.json", "response.json", "answer.md",
                 "reasoning.json", "tool_calls.json", "result.json"):
        assert (session / name).is_file(), f"缺少产物 {name}"

    answer = (session / "answer.md").read_text(encoding="utf-8")
    assert answer.startswith(
        "<!-- drux:external-unverified provider=apodex response_id=resp_1 -->")
    assert "不得直接作为报告交付" in answer
    assert "研究结论：A 成立。" in answer
    assert "\u200b" not in answer

    meta_text = (session / "meta.json").read_text(encoding="utf-8")
    assert SECRET not in meta_text and "Authorization" not in meta_text
    meta = json.loads(meta_text)
    assert meta["trust"] == "unverified-lead"
    assert meta["provider"] == "apodex"
    assert meta["model"] == "apodex-1-0-deepresearch"
    assert meta["response_id"] == "resp_1"

    result = json.loads((session / "result.json").read_text(encoding="utf-8"))
    assert result["status"] == "completed"
    assert result["trust"] == "unverified-lead"
    assert result["evidence_status"] == "unverified-lead"
    assert result["evidence_gate_bypass"] is False
    assert result["answer_file"] == "answer.md"
    assert result["untrusted_flags"] == []
    assert result["reasoning_count"] == 1 and result["tool_call_count"] == 1
    assert result["usage"]["total_tokens"] == 8
    assert "不得直接作为报告交付" in result["use_policy"]

    status = json.loads((session / "status.json").read_text(encoding="utf-8"))
    assert status["state"] == "completed"
    assert status["response_id"] == "resp_1"
    assert status["answer_file"] == "answer.md"

    assert json.loads((session / "reasoning.json").read_text(encoding="utf-8"))[0]["type"] == "reasoning"
    assert json.loads((session / "tool_calls.json").read_text(encoding="utf-8"))[0]["name"] == "search"

    submits = [c for c in fake.calls if c["method"] == "POST" and c["url"].endswith("/responses")]
    assert len(submits) == 1
    call = submits[0]
    assert call["url"] == "https://api.apodex.ai/v1/responses"
    assert call["payload"] == {
        "model": "apodex-1-0-deepresearch",
        "input": "测试外部深研",
        "background": True,
        "stream": False,
    }
    assert call["headers"]["Authorization"] == f"Bearer {SECRET}"
    assert call["allow_redirects"] is False
    gets = [c for c in fake.calls if c["method"] == "GET"]
    assert len(gets) == 2
    assert all(c["url"] == "https://api.apodex.ai/v1/responses/resp_1" for c in gets)
    assert all(c["allow_redirects"] is False for c in gets)
    assert all(c["headers"]["Authorization"] == f"Bearer {SECRET}" for c in gets)
    assert not any(c["url"].endswith("/cancel") for c in fake.calls)


def test_injection_marker_in_answer_is_flagged(monkeypatch, tmp_path, capsys):
    _clean_env(monkeypatch)
    monkeypatch.setenv("APODEX_API_KEY", SECRET)
    fake = FakeTransport(poll_resps=[_completed("结论\u200b带零宽字符")])
    fake.install(monkeypatch)
    session = tmp_path / "inject"

    rc = er.main(["run", "--question", "注入测试", "--out", str(session),
                  "--poll-interval", "1", "--timeout", "5"])
    assert rc == 0
    result = json.loads((session / "result.json").read_text(encoding="utf-8"))
    assert "zero_width" in result["untrusted_flags"]
    assert any("注入特征" in w for w in result["warnings"])
    out = capsys.readouterr().out
    assert "[WARN]" in out and "注入特征" in out


def test_remote_failure_returns_nonzero_without_answer_file(monkeypatch, tmp_path, capsys):
    _clean_env(monkeypatch)
    monkeypatch.setenv("APODEX_API_KEY", SECRET)
    fake = FakeTransport(poll_resps=[{
        "id": "resp_1", "status": "failed", "error": {"message": "quota exceeded"},
    }])
    fake.install(monkeypatch)
    session = tmp_path / "failed"

    rc = er.main(["run", "--question", "失败测试", "--out", str(session),
                  "--poll-interval", "1", "--timeout", "5"])
    assert rc == 1
    out = capsys.readouterr().out
    assert "[FAIL]" in out and "quota exceeded" in out
    status = json.loads((session / "status.json").read_text(encoding="utf-8"))
    result = json.loads((session / "result.json").read_text(encoding="utf-8"))
    assert status["state"] == "failed"
    assert result["status"] == "failed"
    assert result["trust"] == "unverified-lead"
    assert "quota exceeded" in result["error"]
    assert not (session / "answer.md").exists()


def test_submit_only_then_resume_never_resubmits(monkeypatch, tmp_path, capsys):
    _clean_env(monkeypatch)
    monkeypatch.setenv("MIROMIND_API_KEY", SECRET)
    fake = FakeTransport(submit_resp={"id": "resp_9", "status": "queued"})
    fake.install(monkeypatch)
    session = tmp_path / "resume"

    assert er.main(["run", "--provider", "miromind", "--question", "长任务",
                    "--out", str(session), "--submit-only"]) == 0
    out = capsys.readouterr().out
    assert "已提交外部深研任务" in out and "resume --session" in out
    assert raw_submit_count(fake) == 1
    meta = json.loads((session / "meta.json").read_text(encoding="utf-8"))
    assert meta["provider"] == "miromind"
    assert meta["model"] == "mirothinker-1-7-deepresearch-mini"
    assert SECRET not in json.dumps(meta, ensure_ascii=False)

    # 缺 Key 时 resume 必须明确失败且不触网
    monkeypatch.delenv("APODEX_API_KEY", raising=False)
    monkeypatch.delenv("MIROMIND_API_KEY", raising=False)
    calls_before = len(fake.calls)
    assert er.main(["resume", "--session", str(session), "--timeout", "5"]) == 2
    out = capsys.readouterr().out
    assert "MIROMIND_API_KEY" in out
    assert len(fake.calls) == calls_before

    # 补回 Key 后恢复：只 GET 轮询，不重新 POST 提交
    monkeypatch.setenv("MIROMIND_API_KEY", SECRET)
    completed = _completed("恢复后的最终答案")
    completed["id"] = "resp_9"
    fake.poll_resps = [completed]
    rc = er.main(["resume", "--session", str(session),
                  "--poll-interval", "1", "--timeout", "5"])
    assert rc == 0
    assert raw_submit_count(fake) == 1, "resume 绝不允许重新提交任务"
    assert [c for c in fake.calls if c["method"] == "GET"][-1]["url"] == \
        "https://api.miromind.ai/v1/responses/resp_9"
    result = json.loads((session / "result.json").read_text(encoding="utf-8"))
    assert result["status"] == "completed"
    assert "恢复后的最终答案" in (session / "answer.md").read_text(encoding="utf-8")

    # 已完成再 resume 直接返回 0，不再触网
    calls_after_done = len(fake.calls)
    assert er.main(["resume", "--session", str(session)]) == 0
    assert len(fake.calls) == calls_after_done
    assert "无需恢复" in capsys.readouterr().out


def raw_submit_count(fake):
    return sum(1 for c in fake.calls
               if c["method"] == "POST" and c["url"].endswith("/responses"))


def test_timeout_triggers_cancel_and_keeps_resumable_session(monkeypatch, tmp_path, capsys):
    _clean_env(monkeypatch)
    monkeypatch.setenv("APODEX_API_KEY", SECRET)
    _install_clock(monkeypatch)
    fake = FakeTransport(
        submit_resp={"id": "resp_t", "status": "queued"},
        poll_resps=[{"id": "resp_t", "status": "in_progress"}],
        cancel_resp={"id": "resp_t", "status": "cancelled"},
    )
    fake.install(monkeypatch)
    session = tmp_path / "timeout"

    rc = er.main(["run", "--question", "超时测试", "--out", str(session),
                  "--poll-interval", "1", "--timeout", "2"])
    assert rc == 1
    out = capsys.readouterr().out
    assert "[FAIL]" in out and "等待超时" in out and "resume" in out
    status = json.loads((session / "status.json").read_text(encoding="utf-8"))
    result = json.loads((session / "result.json").read_text(encoding="utf-8"))
    assert status["state"] == "timeout"
    assert result["status"] == "timeout"
    assert result["trust"] == "unverified-lead"
    cancel_calls = [c for c in fake.calls if c["url"].endswith("/cancel")]
    assert len(cancel_calls) == 1
    assert cancel_calls[0]["method"] == "POST"
    assert cancel_calls[0]["payload"] == {}
    assert cancel_calls[0]["allow_redirects"] is False
    assert cancel_calls[0]["url"] == "https://api.apodex.ai/v1/responses/resp_t/cancel"


def test_cancel_command_updates_state_and_does_not_leak_secret(monkeypatch, tmp_path, capsys):
    _clean_env(monkeypatch)
    monkeypatch.setenv("APODEX_API_KEY", SECRET)
    fake = FakeTransport(submit_resp={"id": "resp_c", "status": "queued"},
                         cancel_resp={"id": "resp_c", "status": "cancelled"})
    fake.install(monkeypatch)
    session = tmp_path / "cancel"

    assert er.main(["run", "--question", "取消测试", "--out", str(session),
                    "--submit-only"]) == 0
    capsys.readouterr()
    assert er.main(["cancel", "--session", str(session)]) == 0
    out = capsys.readouterr().out
    assert "[OK]" in out and "已请求取消" in out
    assert SECRET not in out
    status = json.loads((session / "status.json").read_text(encoding="utf-8"))
    result = json.loads((session / "result.json").read_text(encoding="utf-8"))
    assert status["state"] == "cancelled"
    assert result["status"] == "cancelled"
    assert result["error"] == "cancelled by user"
    cancel_calls = [c for c in fake.calls if c["url"].endswith("/cancel")]
    assert len(cancel_calls) == 1
    assert "Authorization" in cancel_calls[0]["headers"]
    meta_text = (session / "meta.json").read_text(encoding="utf-8")
    assert SECRET not in meta_text


def test_submit_error_and_repeated_poll_errors_are_bounded(monkeypatch, tmp_path, capsys):
    _clean_env(monkeypatch)
    monkeypatch.setenv("APODEX_API_KEY", SECRET)
    _install_clock(monkeypatch)

    fake = FakeTransport()
    fake.submit_error = "HTTP 402 insufficient balance"
    fake.install(monkeypatch)
    session = tmp_path / "submit_error"
    assert er.main(["run", "--question", "提交失败", "--out", str(session)]) == 1
    out = capsys.readouterr().out
    assert "HTTP 402" in out and "提交外部深研任务失败" in out
    assert not (session / "meta.json").exists()

    fake2 = FakeTransport(submit_resp={"id": "resp_e", "status": "queued"})
    fake2.poll_error = "HTTP 401 invalid api key"
    fake2.install(monkeypatch)
    session2 = tmp_path / "poll_error"
    rc = er.main(["run", "--question", "轮询失败", "--out", str(session2),
                  "--poll-interval", "1", "--timeout", "100"])
    assert rc == 1
    out = capsys.readouterr().out
    assert "连续 5 次轮询失败" in out and "HTTP 401" in out
    status = json.loads((session2 / "status.json").read_text(encoding="utf-8"))
    assert status["state"] == "poll_error"
    assert status["poll_errors"] == 5
    assert len([c for c in fake2.calls if c["method"] == "GET"]) == 5


def test_egress_allowlist_and_settings_validation(monkeypatch):
    assert fallback.egress_denied_reason("https://api.apodex.ai/v1/responses") == ""
    assert fallback.egress_denied_reason("https://api.miromind.ai/v1/responses") == ""
    for bad in ("https://api.apodex.ai.evil.io/v1/responses",
                "https://api.miromind.ai.evil.example/v1/responses",
                "https://platform.apodex.ai/v1/responses"):
        assert fallback.egress_denied_reason(bad), f"{bad} 不应被放行"

    _clean_env(monkeypatch)
    settings = er.resolve_settings("apodex")
    assert settings["base_url"] == "https://api.apodex.ai/v1"
    assert settings["model"] == "apodex-1-0-deepresearch"
    assert settings["api_key_env"] == "APODEX_API_KEY"
    assert settings["api_key_present"] is False

    monkeypatch.setenv("APODEX_MODEL", "custom-model")
    monkeypatch.setenv("APODEX_BASE_URL", "https://api.apodex.ai/v1/")
    settings = er.resolve_settings("apodex")
    assert settings["model"] == "custom-model"
    assert settings["base_url"] == "https://api.apodex.ai/v1"

    with pytest.raises(ValueError):
        er.resolve_settings("apodex", base_url="ftp://api.apodex.ai/v1")
    with pytest.raises(ValueError):
        er.resolve_settings("apodex", base_url="https://user:pass@api.apodex.ai/v1")
    with pytest.raises(ValueError):
        er.resolve_settings("apodex", base_url="https://api.apodex.ai/v1?key=x")
    with pytest.raises(ValueError):
        er.resolve_settings("no-such-provider")


def test_docs_say_default_off_installable_and_trust_bounded():
    cli_ref = (SKILL_ROOT / "references" / "cli-reference.md").read_text(encoding="utf-8")
    guide = (REPO_ROOT / "docs" / "新用户密钥与配置清单.md").read_text(encoding="utf-8")
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    skill = (SKILL_ROOT / "SKILL.md").read_text(encoding="utf-8")

    for text in (cli_ref, guide, readme, skill):
        assert "external_research.py" in text, "缺少外部后端脚本入口"
    assert "APODEX_API_KEY" in guide and "MIROMIND_API_KEY" in guide
    assert "https://platform.apodex.ai/" in guide
    assert "https://platform.miromind.ai/docs" in guide
    assert "https://platform.apodex.ai/docs/responses-api" in guide
    assert "默认关闭" in guide and "不绕过证据门" in guide
    assert "默认关闭" in readme and "unverified-lead" in readme
    assert "默认关闭" in cli_ref and "未核验" in cli_ref
    assert "默认关闭" in skill and "不绕过证据门" in skill
    assert len(skill.splitlines()) <= 850, "SKILL.md 行数超过 850 上限"
