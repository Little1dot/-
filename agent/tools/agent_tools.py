"""Backward-compatible imports for task tools.

The concrete tool implementations now live under ``agent.skills``. This
module keeps the previous ``AGENT_TOOLS`` import path available for callers
that have not yet migrated to ``agent.skills.registry``.
"""

from __future__ import annotations

from agent.skills.basic_tool_skill import (
    get_current_month,
    get_user_id,
    get_user_location,
    get_weather,
)
from agent.skills.external_data_skill import fetch_external_data
from agent.skills.registry import build_static_task_tools
from agent.skills.report_skill import fill_context_for_report


AGENT_TOOLS = build_static_task_tools()


__all__ = [
    "AGENT_TOOLS",
    "get_weather",
    "get_user_location",
    "get_user_id",
    "get_current_month",
    "fetch_external_data",
    "fill_context_for_report",
]
