"""External business data lookup tools exposed as a Skill."""

from __future__ import annotations

import os

from langchain_core.tools import tool

from utils.config_handler import agent_config
from utils.logger_handle import logger
from utils.path_tool import get_abs_path


_EXTERNAL_DATA: dict = {}
_EXTERNAL_DATA_LOADED = False


def _load_external_data() -> None:
    """Lazy-load external CSV data once."""
    global _EXTERNAL_DATA, _EXTERNAL_DATA_LOADED
    if _EXTERNAL_DATA_LOADED:
        return

    path = get_abs_path(agent_config["agent"]["external_data_path"])
    if not os.path.exists(path):
        logger.error(f"[external_data_skill] 外部数据文件不存在: {path}")
        _EXTERNAL_DATA_LOADED = True
        return

    with open(path, "r", encoding="utf-8") as f:
        for line in f.readlines()[1:]:
            arr = [col.replace('"', "").strip() for col in line.strip().split(",")]
            if len(arr) < 6:
                continue
            uid, feature, efficiency, consumables, comparison, time = arr[:6]
            _EXTERNAL_DATA.setdefault(uid, {})[time] = {
                "特征": feature,
                "效率": efficiency,
                "耗材": consumables,
                "对比": comparison,
            }

    _EXTERNAL_DATA_LOADED = True
    logger.info(f"[external_data_skill] 外部数据加载完成，共 {len(_EXTERNAL_DATA)} 个用户")


@tool(description="获取指定用户在指定月份的使用记录，未检索到返回空字符串。参数 user_id 为用户 ID，month 格式为 YYYY-MM。")
def fetch_external_data(user_id: str, month: str) -> str:
    """获取外部系统使用记录数据。"""
    _load_external_data()
    try:
        return str(_EXTERNAL_DATA[user_id][month])
    except KeyError:
        logger.warning(f"[fetch_external_data] 未找到 user={user_id} month={month} 的记录")
        return ""


class ExternalDataSkill:
    """Skill wrapper for external business-data lookup."""

    name = "external_data_skill"

    def build_tools(self) -> list:
        """Return LangChain tools provided by this skill."""
        return [fetch_external_data]
