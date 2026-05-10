# 应用级 logging：统一格式与级别（随 APP_ENV 切换）。
from __future__ import annotations

import logging
import sys
from typing import Optional

_CONFIGURED = False


def setup_logging(force: bool = False, level: Optional[int] = None) -> None:
    """初始化根 logger（仅一次，除非 force）。"""
    global _CONFIGURED
    if _CONFIGURED and not force:
        return

    if level is None:
        try:
            from app.config import get_settings

            lvl = (
                logging.DEBUG
                if get_settings().APP_ENV == "development"
                else logging.INFO
            )
        except Exception:
            lvl = logging.INFO
    else:
        lvl = level

    root = logging.getLogger()
    if force and root.handlers:
        for h in root.handlers[:]:
            root.removeHandler(h)
    if not root.handlers:
        handler = logging.StreamHandler(sys.stdout)
        fmt = logging.Formatter(
            "%(asctime)s [%(name)s] %(levelname)s %(message)s",
            datefmt="%H:%M:%S",
        )
        handler.setFormatter(fmt)
        root.addHandler(handler)
    root.setLevel(lvl)
    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    """返回带上述格式的命名 logger（一般传 __name__ 或业务名）。"""
    setup_logging()
    return logging.getLogger(name)
