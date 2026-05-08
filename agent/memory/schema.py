"""Structured memory schema helpers."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from enum import Enum
class ResolutionStatus(str, Enum):
    ONGOING = "ongoing"
    RESOLVED = "resolved"
    ESCALATED = "escalated"
    
DEFAULT_STRUCTURED_MEMORY: dict[str, Any] = {
    "user_profile": "",
    "device_info": {
        "model": "",
        "serial_number": "",
        "location": "",
        "other": "",
    },
    "current_issue": "",
    "attempted_steps": [],
    "confirmed_facts": [],
    "pending_questions": [],
    "resolution_status": "ongoing",
    "last_intent": "",
}

_LIST_FIELDS = {"attempted_steps", "confirmed_facts", "pending_questions"}
_DEVICE_FIELDS = {"model", "serial_number", "location", "other"}


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _normalize_list(values: Any) -> list[str]:
    if isinstance(values, list):
        items = [_clean_text(item) for item in values]
    elif values:
        items = [_clean_text(values)]
    else:
        items = []

    deduped: list[str] = []
    for item in items:
        if item and item not in deduped:
            deduped.append(item)
    return deduped


def normalize_structured_memory(memory: dict[str, Any] | None) -> dict[str, Any]:
    normalized = deepcopy(DEFAULT_STRUCTURED_MEMORY)
    if not isinstance(memory, dict):
        return normalized

    normalized["user_profile"] = _clean_text(memory.get("user_profile"))
    normalized["current_issue"] = _clean_text(memory.get("current_issue"))
    normalized["resolution_status"] = _clean_text(memory.get("resolution_status")) or "ongoing"
    normalized["last_intent"] = _clean_text(memory.get("last_intent"))

    device_info = memory.get("device_info", {})
    if isinstance(device_info, dict):
        for key in _DEVICE_FIELDS:
            normalized["device_info"][key] = _clean_text(device_info.get(key))

    for field in _LIST_FIELDS:
        normalized[field] = _normalize_list(memory.get(field))

    return normalized


def has_meaningful_memory(memory: dict[str, Any] | None) -> bool:
    normalized = normalize_structured_memory(memory)
    if normalized["user_profile"] or normalized["current_issue"]:
        return True
    if normalized["last_intent"] or normalized["resolution_status"] != "ongoing":
        return True
    if any(normalized["device_info"].values()):
        return True
    return any(normalized[field] for field in _LIST_FIELDS)


def render_structured_memory(memory: dict[str, Any] | None) -> str:
    normalized = normalize_structured_memory(memory)
    if not has_meaningful_memory(normalized):
        return "暂无已沉淀的结构化记忆。"

    device_info = normalized["device_info"]
    device_parts = [
        f"{label}: {value}"
        for label, value in (
            ("型号", device_info["model"]),
            ("序列号", device_info["serial_number"]),
            ("位置", device_info["location"]),
            ("补充", device_info["other"]),
        )
        if value
    ]

    sections = [
        ("用户画像", normalized["user_profile"]),
        ("设备信息", "；".join(device_parts)),
        ("当前问题", normalized["current_issue"]),
        ("已尝试步骤", "；".join(normalized["attempted_steps"])),
        ("已确认事实", "；".join(normalized["confirmed_facts"])),
        ("待确认问题", "；".join(normalized["pending_questions"])),
        ("最近意图", normalized["last_intent"]),
        ("解决状态", normalized["resolution_status"]),
    ]
    return "\n".join(f"- {title}: {content}" for title, content in sections if content)
