"""Helpers for loading and accessing config.yaml."""

from __future__ import annotations

import os
from typing import Any

import yaml

_CONFIG_PATH = os.path.join(os.path.dirname(__file__), "..", "config.yaml")


def _load() -> dict[str, Any]:
    with open(_CONFIG_PATH, "r", encoding="utf-8") as file:
        return yaml.safe_load(file) or {}


def get_agent_setting(path: str, default: Any = None) -> Any:
    """
    Read a nested setting from config.yaml using dot notation.

    Example:
        get_agent_setting("agent.memory.max_window_tokens", 1200)
    """
    current: Any = agent_config
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return default
        current = current[part]
    return current


agent_config: dict[str, Any] = _load()
