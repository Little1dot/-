"""
utils/logger_handle.py —— 统一日志配置。
全项目 import logger 使用同一个实例。
"""
import logging
import sys

_fmt = logging.Formatter(
    fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

_handler = logging.StreamHandler(sys.stdout)
_handler.setFormatter(_fmt)

logger = logging.getLogger("agent")
logger.setLevel(logging.INFO)

if not logger.handlers:
    logger.addHandler(_handler)
    logger.propagate = False
