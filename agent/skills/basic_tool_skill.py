"""Basic context tools exposed as a Skill."""

from __future__ import annotations

import random

from langchain_core.tools import tool


USER_IDS = [str(i) for i in range(1001, 1011)]
MONTHS = [f"2025-{m:02d}" for m in range(1, 13)]


@tool(description="获取指定城市的天气，以消息字符串的形式返回。当前实现为模拟数据。")
def get_weather(city: str) -> str:
    """获取指定城市的天气（模拟）。"""
    return (
        f"城市 {city} 天气为晴天，气温 26°C，"
        f"空气湿度 50%，南风 1 级，AQI 21，最近 6 小时降雨概率极低。"
    )


@tool(description="获取用户所在城市的名称，以纯字符串形式返回。当前实现为模拟数据。")
def get_user_location() -> str:
    """获取用户位置（模拟）。"""
    return random.choice(["深圳", "合肥", "杭州", "武汉", "上海"])


@tool(description="获取用户的 ID，以纯字符串形式返回。当前实现为模拟数据。")
def get_user_id() -> str:
    """获取用户 ID（模拟）。"""
    return random.choice(USER_IDS)


@tool(description="获取当前月份，以纯字符串形式返回，格式为 YYYY-MM。当前实现为模拟数据。")
def get_current_month() -> str:
    """获取当前月份（模拟）。"""
    return random.choice(MONTHS)


class BasicToolSkill:
    """Skill wrapper for lightweight context tools."""

    name = "basic_tool_skill"

    def build_tools(self) -> list:
        """Return LangChain tools provided by this skill."""
        return [
            get_weather,
            get_user_location,
            get_user_id,
            get_current_month,
        ]
