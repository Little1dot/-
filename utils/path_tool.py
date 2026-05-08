"""
utils/path_tool.py —— 将配置中的相对路径转为绝对路径（相对于项目根目录）。
"""
import os

# 项目根目录 = 本文件的上两级
_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def get_abs_path(relative_path: str) -> str:
    """将相对路径转为以项目根目录为基准的绝对路径。"""
    if os.path.isabs(relative_path):
        return relative_path
    return os.path.join(_PROJECT_ROOT, relative_path)
