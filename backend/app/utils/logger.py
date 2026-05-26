# 应用级 logging：统一格式与级别（随 APP_ENV 切换），同时写文件副本供自省工具读取。
from __future__ import annotations

import logging
import logging.handlers
import sys
from pathlib import Path
from typing import Optional

_CONFIGURED = False
_LOG_FILE_PATH: Path | None = None


def get_log_file_path() -> Path | None:
    """返回当前文件副本日志路径（供 tail_backend_logs 工具使用）。"""
    return _LOG_FILE_PATH


def setup_logging(force: bool = False, level: Optional[int] = None) -> None:
    """初始化根 logger（仅一次，除非 force）。stdout + 滚动文件副本。"""
    global _CONFIGURED, _LOG_FILE_PATH
    if _CONFIGURED and not force:
        return

    storage_root = "./storage"
    if level is None:
        try:
            from app.config import get_settings

            settings = get_settings()
            lvl = (
                logging.DEBUG
                if settings.APP_ENV == "development"
                else logging.INFO
            )
            storage_root = settings.STORAGE_BASE_PATH or storage_root
        except Exception:
            lvl = logging.INFO
    else:
        lvl = level

    root = logging.getLogger()
    if force and root.handlers:
        for h in root.handlers[:]:
            root.removeHandler(h)

    fmt = logging.Formatter(
        "%(asctime)s [%(name)s] %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )
    if not root.handlers:
        stream = logging.StreamHandler(sys.stdout)
        stream.setFormatter(fmt)
        root.addHandler(stream)

        # 文件副本：滚动 5MB × 3，供自省工具 tail。失败不阻断启动。
        try:
            log_dir = Path(storage_root) / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            log_path = log_dir / "backend.log"
            file_handler = logging.handlers.RotatingFileHandler(
                log_path,
                maxBytes=5 * 1024 * 1024,
                backupCount=3,
                encoding="utf-8",
            )
            file_handler.setFormatter(fmt)
            root.addHandler(file_handler)
            _LOG_FILE_PATH = log_path.resolve()
        except Exception:
            _LOG_FILE_PATH = None

    root.setLevel(lvl)
    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    """返回带上述格式的命名 logger（一般传 __name__ 或业务名）。"""
    setup_logging()
    return logging.getLogger(name)
