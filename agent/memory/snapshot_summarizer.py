"""Generate versioned long-term memory snapshots from archived turns."""

from __future__ import annotations

import json
import re
from typing import Any

from utils.logger_handle import logger


DEFAULT_SNAPSHOT: dict[str, Any] = {
    "user_profile": {"facts": []},
    "devices": [],
    "open_issues": [],
    "resolved_issues": [],
    "preferences": [],
    "last_intent": "",
    "updated_at": "",
}


class SnapshotSummarizer:
    """LLM-backed session/user snapshot updater."""

    async def async_update(
        self,
        previous_snapshot: dict[str, Any] | None,
        turns: list[dict[str, Any]],
        trigger_type: str = "turn_count",
    ) -> dict[str, Any]:
        if not turns:
            return self.normalize_snapshot(previous_snapshot)

        prompt = self._build_prompt(previous_snapshot, turns, trigger_type)
        try:
            from model.factory import get_chat_model

            result = await get_chat_model().ainvoke(prompt)
            return self.normalize_snapshot(self._extract_json(result.content), turns)
        except Exception as exc:
            logger.error(f"[SnapshotSummarizer] snapshot update failed, fallback: {exc}")
            return self._fallback_snapshot(previous_snapshot, turns)

    @staticmethod
    def _build_prompt(
        previous_snapshot: dict[str, Any] | None,
        turns: list[dict[str, Any]],
        trigger_type: str,
    ) -> str:
        turns_text = "\n\n".join(
            "\n".join(
                [
                    f"turn_id: {turn.get('turn_id')}",
                    f"created_at: {turn.get('created_at')}",
                    f"intent: {turn.get('intent', '')}",
                    f"用户: {turn.get('query', '')}",
                    f"客服: {turn.get('answer', '')}",
                ]
            )
            for turn in turns
        )
        return (
            "你是长期记忆整理器。请基于【上一版快照】和【新增原始对话】更新快照。\n"
            "只记录对未来服务有帮助、相对稳定或明确未解决的信息。\n"
            "每条事实必须包含 source_turn_ids；不要编造；不要把一次性寒暄写入长期记忆。\n"
            "区分当前未解决问题和已解决问题；设备、地点、当前问题可能过期，要保留更新时间。\n"
            "输出严格 JSON，不要输出额外解释。\n\n"
            "JSON 结构必须包含：user_profile, devices, open_issues, resolved_issues, "
            "preferences, last_intent, updated_at。\n\n"
            f"触发原因：{trigger_type}\n\n"
            f"【上一版快照】\n{json.dumps(previous_snapshot or DEFAULT_SNAPSHOT, ensure_ascii=False, indent=2)}\n\n"
            f"【新增原始对话】\n{turns_text}\n"
        )

    @staticmethod
    def _extract_json(content: Any) -> dict[str, Any]:
        text = content if isinstance(content, str) else str(content)
        text = text.strip()
        fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
        if fenced:
            text = fenced.group(1)
        try:
            data = json.loads(text)
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass
        match = re.search(r"\{.*\}", text, re.S)
        if match:
            data = json.loads(match.group(0))
            if isinstance(data, dict):
                return data
        raise ValueError("model output does not contain valid JSON")

    @classmethod
    def normalize_snapshot(
        cls,
        snapshot: dict[str, Any] | None,
        source_turns: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        normalized = json.loads(json.dumps(DEFAULT_SNAPSHOT, ensure_ascii=False))
        if isinstance(snapshot, dict):
            normalized["user_profile"] = snapshot.get("user_profile") or {"facts": []}
            normalized["devices"] = cls._normalize_list(snapshot.get("devices"))
            normalized["open_issues"] = cls._normalize_list(snapshot.get("open_issues"))
            normalized["resolved_issues"] = cls._normalize_list(snapshot.get("resolved_issues"))
            normalized["preferences"] = cls._normalize_list(snapshot.get("preferences"))
            normalized["last_intent"] = str(snapshot.get("last_intent") or "")
            normalized["updated_at"] = str(snapshot.get("updated_at") or "")

        fallback_sources = [str(turn.get("turn_id")) for turn in source_turns or [] if turn.get("turn_id")]
        cls._ensure_sources(normalized, fallback_sources)
        return normalized

    @staticmethod
    def _normalize_list(value: Any) -> list[Any]:
        if isinstance(value, list):
            return value
        if value:
            return [value]
        return []

    @classmethod
    def _ensure_sources(cls, value: Any, fallback_sources: list[str]) -> None:
        if isinstance(value, dict):
            if "source_turn_ids" in value and not isinstance(value["source_turn_ids"], list):
                value["source_turn_ids"] = fallback_sources
            for child in value.values():
                cls._ensure_sources(child, fallback_sources)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict) and "source_turn_ids" not in item:
                    item["source_turn_ids"] = fallback_sources
                cls._ensure_sources(item, fallback_sources)

    @classmethod
    def _fallback_snapshot(
        cls,
        previous_snapshot: dict[str, Any] | None,
        turns: list[dict[str, Any]],
    ) -> dict[str, Any]:
        snapshot = cls.normalize_snapshot(previous_snapshot, turns)
        if turns:
            latest = turns[-1]
            snapshot["last_intent"] = latest.get("intent") or snapshot.get("last_intent", "")
            snapshot["updated_at"] = str(latest.get("created_at") or "")
            if latest.get("query"):
                snapshot["open_issues"].append(
                    {
                        "issue": latest.get("query", ""),
                        "attempted_steps": [],
                        "confirmed_facts": [],
                        "pending_questions": [],
                        "resolution_status": "ongoing",
                        "source_turn_ids": [latest.get("turn_id")],
                    }
                )
        return cls.normalize_snapshot(snapshot, turns)

    @staticmethod
    def render_summary_text(snapshot: dict[str, Any]) -> str:
        parts = []
        if snapshot.get("last_intent"):
            parts.append(f"last_intent: {snapshot['last_intent']}")
        for key in ("devices", "open_issues", "resolved_issues", "preferences"):
            items = snapshot.get(key) or []
            if items:
                parts.append(f"{key}: {json.dumps(items, ensure_ascii=False)}")
        return "\n".join(parts) or "empty snapshot"

    @staticmethod
    def collect_source_turn_ids(snapshot: dict[str, Any], fallback: list[str]) -> list[str]:
        found: list[str] = []

        def walk(value: Any) -> None:
            if isinstance(value, dict):
                ids = value.get("source_turn_ids")
                if isinstance(ids, list):
                    for item in ids:
                        item = str(item)
                        if item and item not in found:
                            found.append(item)
                for child in value.values():
                    walk(child)
            elif isinstance(value, list):
                for child in value:
                    walk(child)

        walk(snapshot)
        return found or fallback
