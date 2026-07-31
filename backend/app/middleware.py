# HTTP 中间件：请求日志与全局异常包装。

from __future__ import annotations

import time
from collections.abc import Callable

from fastapi import HTTPException
from fastapi.exceptions import RequestValidationError
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.auth import AUTH_COOKIE_NAME, auth_enabled, decode_token
from app.config import get_settings
from app.scope import (
    reset_current_user_id,
    set_current_user_id,
    user_id_for,
)
from app.utils.logger import get_logger

_access = get_logger("http.access")
_err = get_logger("http.error")


class AuthMiddleware(BaseHTTPMiddleware):
    """应用级登录守卫：/api/* 需带有效 JWT；放行 /api/auth/* 与 OPTIONS。

    - 普通接口：只认 X-Auth-Token 头（不认 cookie → 天然免疫 CSRF）。
    - 浏览器原生加载的 PDF/媒体 GET：<img>/<iframe> 带不了自定义头，改用 HttpOnly
      cookie（或头）鉴权。此前这两个 GET 靠 nginx Basic Auth 外层兜底，外层拆除后由此闭合。
    AUTH_SECRET 未配置时整体放行（兼容未启用鉴权的环境）。
    """

    _EXEMPT_PREFIXES = ("/api/auth/",)

    def _is_file_get(self, request: Request, path: str) -> bool:
        return request.method == "GET" and (
            (path.startswith("/api/papers/") and path.endswith("/pdf"))
            or (path.startswith("/api/media/") and path.endswith("/file"))
        )

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        path = request.url.path
        if not auth_enabled():
            return await call_next(request)
        if request.method == "OPTIONS" or not path.startswith("/api/"):
            return await call_next(request)
        if path.startswith(self._EXEMPT_PREFIXES):
            return await call_next(request)

        # PDF/媒体文件：接受 cookie 或头（浏览器 <img>/<iframe> 只能带 cookie）。
        if self._is_file_get(request, path):
            tok = (
                request.cookies.get(AUTH_COOKIE_NAME, "")
                or request.headers.get("X-Auth-Token", "")
            ).strip()
            if decode_token(tok):
                return await call_next(request)
            return JSONResponse(
                status_code=401, content={"detail": "未登录或登录已过期"}
            )

        # 其余接口：仅认 X-Auth-Token 头。
        token = request.headers.get("X-Auth-Token", "").strip()
        username = decode_token(token)
        if not username:
            return JSONResponse(
                status_code=401, content={"detail": "未登录或登录已过期"}
            )
        request.state.username = username
        # 数据归属作用域：把 user_id 挂到 contextvar，供 app/scope.py 的 ORM 钩子用。
        # 缓存里没有（比如刚重启还没人走过 get_current_user）就先留空——
        # 此时不过滤，与改动前行为一致，随后第一个带 Depends(get_current_user)
        # 的请求会把缓存填上。
        token_scope = set_current_user_id(user_id_for(username))
        try:
            return await call_next(request)
        finally:
            reset_current_user_id(token_scope)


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
