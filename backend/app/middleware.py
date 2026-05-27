# HTTP 中间件：请求日志与全局异常包装。

from __future__ import annotations

import time
from typing import Callable

from fastapi import HTTPException
from fastapi.exceptions import RequestValidationError
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.config import get_settings
from app.utils.logger import get_logger

_access = get_logger("http.access")
_err = get_logger("http.error")


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        path = request.url.path
        method = request.method
        if "/stream" in path:
            _access.info("REQ_BEGIN %s %s (sse)", method, path)
            return await call_next(request)

        t0 = time.perf_counter()
        response = await call_next(request)
        ms = int((time.perf_counter() - t0) * 1000)
        _access.info(
            "REQ %s %s -> %s %dms",
            method,
            path,
            getattr(response, "status_code", "?"),
            ms,
        )
        return response


class ErrorHandlingMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        try:
            return await call_next(request)
        except HTTPException:
            raise
        except RequestValidationError:
            raise
        except Exception as exc:
            _err.exception(
                "Unhandled error: %s %s",
                request.method,
                request.url.path,
            )
            s = get_settings()
            # 任何 unhandled exception 都不再把完整 traceback 返回给客户端：
            # 1) traceback 在 backend 日志已记录
            # 2) 返回简短 class + 首行 message，避免前端展示一坨乱码与潜在敏感路径
            cls = type(exc).__name__
            raw = str(exc)
            first_line = raw.strip().splitlines()[0][:200] if raw else cls
            if "database is locked" in raw.lower():
                # SQLite 锁通常是瞬时拥塞——给前端一个明确的可重试信号
                return JSONResponse(
                    status_code=503,
                    content={
                        "detail": "数据库繁忙，请稍后重试",
                        "error_class": cls,
                        "retryable": True,
                    },
                )
            if s.APP_ENV == "production":
                return JSONResponse(
                    status_code=500,
                    content={"detail": "服务器内部错误"},
                )
            return JSONResponse(
                status_code=500,
                content={
                    "detail": f"{cls}: {first_line}",
                    "hint": "完整堆栈见后端容器日志",
                },
            )
