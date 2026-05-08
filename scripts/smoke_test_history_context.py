"""Smoke test for history/context management improvements.

Usage:
    python -m scripts.smoke_test_history_context
    python -m scripts.smoke_test_history_context --api-base http://localhost:8000/v1
    python -m scripts.smoke_test_history_context --api-base http://localhost:8000/v1 --run-chat
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Iterable

import requests

from agent.memory.memory_manager import AdvancedMemoryManager
from agent.memory.schema import normalize_structured_memory, render_structured_memory
from utils.config_handler import get_agent_setting
from utils.id_generate import build_thread_id
from utils.token_counter import estimate_messages_tokens, estimate_text_tokens


def _ok(name: str, detail: str = "") -> None:
    suffix = f" | {detail}" if detail else ""
    print(f"[PASS] {name}{suffix}")


def _fail(name: str, detail: str = "") -> None:
    suffix = f" | {detail}" if detail else ""
    print(f"[FAIL] {name}{suffix}")


def run_local_checks() -> bool:
    passed = True

    thread_id = build_thread_id(1001, "abc123")
    if thread_id == "u1001:sabc123":
        _ok("thread_id builder", thread_id)
    else:
        _fail("thread_id builder", thread_id)
        passed = False

    token_count = estimate_text_tokens("扫地机 E12 error")
    if token_count > 0:
        _ok("token estimator", f"tokens={token_count}")
    else:
        _fail("token estimator", "expected tokens > 0")
        passed = False

    memory = normalize_structured_memory(
        {
            "current_issue": "扫地机报 E12",
            "attempted_steps": ["重启设备", "清理滚刷", "重启设备"],
        }
    )
    rendered = render_structured_memory(memory)
    if "扫地机报 E12" in rendered and rendered.count("重启设备") == 1:
        _ok("structured memory normalize/render")
    else:
        _fail("structured memory normalize/render", rendered)
        passed = False

    manager = AdvancedMemoryManager()
    messages = [
        {"role": "user", "content": "我的扫地机报 E12"},
        {"role": "assistant", "content": "请提供设备型号。"},
        {"role": "user", "content": "X20 Pro，还是不行"},
        {"role": "assistant", "content": "建议检查滚刷和左轮编码器。"},
        {"role": "user", "content": "现在还提示左轮卡住"},
        {"role": "assistant", "content": "请继续检查左轮周围是否有异物。"},
    ]

    snapshot, recent = manager.get_working_memory(messages, memory, max_tokens=40, min_recent_turns=1)
    if recent and recent[-1]["content"] == "请继续检查左轮周围是否有异物。":
        _ok("working memory window", f"recent_messages={len(recent)}")
    else:
        _fail("working memory window", json.dumps(recent, ensure_ascii=False))
        passed = False

    should_compress, _, remaining = manager.should_compress(
        messages, overflow_tokens=20, target_tokens=10, min_recent_turns=1
    )
    if should_compress and len(remaining) < len(messages):
        _ok(
            "token-based compression",
            f"before={estimate_messages_tokens(messages)}, after={estimate_messages_tokens(remaining)}",
        )
    else:
        _fail("token-based compression")
        passed = False

    cfg_checks: Iterable[tuple[str, object, object]] = (
        ("memory.max_window_tokens", get_agent_setting("agent.memory.max_window_tokens"), 1200),
        ("memory.overflow_tokens", get_agent_setting("agent.memory.overflow_tokens"), 2400),
        ("router.fast_route_threshold", get_agent_setting("agent.router.fast_route_threshold"), 0.86),
    )
    for name, value, expected in cfg_checks:
        if value == expected:
            _ok(f"config {name}", str(value))
        else:
            _fail(f"config {name}", f"value={value}, expected={expected}")
            passed = False

    return passed


def run_http_checks(api_base: str, run_chat: bool) -> bool:
    passed = True
    title = str(get_agent_setting("agent.smoke_test.default_session_title", "冒烟测试会话"))

    try:
        health = requests.get(f"{api_base}/health", timeout=5)
        health.raise_for_status()
        _ok("HTTP health", health.text)
    except Exception as exc:
        _fail("HTTP health", str(exc))
        return False

    try:
        create_resp = requests.post(
            f"{api_base}/sessions",
            json={"user_id": 1001, "title": title},
            timeout=5,
        )
        create_resp.raise_for_status()
        session_id = create_resp.json()["data"]["session_id"]
        _ok("HTTP create session", session_id)
    except Exception as exc:
        _fail("HTTP create session", str(exc))
        return False

    try:
        sessions_resp = requests.get(f"{api_base}/sessions", params={"user_id": 1001}, timeout=5)
        sessions_resp.raise_for_status()
        sessions = sessions_resp.json().get("data", [])
        if any(item.get("session_id") == session_id for item in sessions):
            _ok("HTTP list sessions", f"count={len(sessions)}")
        else:
            _fail("HTTP list sessions", "new session not found")
            passed = False
    except Exception as exc:
        _fail("HTTP list sessions", str(exc))
        passed = False

    try:
        messages_resp = requests.get(
            f"{api_base}/sessions/{session_id}/messages",
            params={"user_id": 1001},
            timeout=5,
        )
        messages_resp.raise_for_status()
        messages = messages_resp.json().get("data", [])
        _ok("HTTP session messages", f"count={len(messages)}")
    except Exception as exc:
        _fail("HTTP session messages", str(exc))
        passed = False

    if run_chat:
        try:
            with requests.post(
                f"{api_base}/chat/completions",
                json={"query": "你好", "session_id": session_id, "user_id": 1001},
                stream=True,
                timeout=60,
            ) as response:
                response.raise_for_status()
                got_data = False
                for line in response.iter_lines(decode_unicode=True):
                    if line and line.startswith("data:"):
                        got_data = True
                        break
                if got_data:
                    _ok("HTTP chat stream", "received SSE data")
                else:
                    _fail("HTTP chat stream", "no SSE data received")
                    passed = False
        except Exception as exc:
            _fail("HTTP chat stream", str(exc))
            passed = False

    return passed


def main() -> int:
    parser = argparse.ArgumentParser(description="Smoke test for history/context management changes.")
    parser.add_argument("--api-base", help="Optional running API base, e.g. http://localhost:8000/v1")
    parser.add_argument(
        "--run-chat",
        action="store_true",
        help="When --api-base is provided, also test the streaming chat endpoint.",
    )
    args = parser.parse_args()

    print("== Local checks ==")
    local_passed = run_local_checks()

    http_passed = True
    if args.api_base:
        print("\n== HTTP checks ==")
        http_passed = run_http_checks(args.api_base.rstrip("/"), args.run_chat)

    all_passed = local_passed and http_passed
    print(f"\nSmoke test result: {'PASS' if all_passed else 'FAIL'}")
    return 0 if all_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
