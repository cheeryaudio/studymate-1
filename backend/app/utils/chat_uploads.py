# 把对话里用户附带的 base64 图片解码 + 存盘 + 生成可访问的 web URL。
from __future__ import annotations

import base64
import binascii
import re
import uuid
from pathlib import Path

from app.config import get_settings

_DATA_URL_RE = re.compile(
    r"^data:image/(?P<fmt>[a-zA-Z+]+);base64,(?P<b64>[A-Za-z0-9+/=\n\r]+)$"
)
_ALLOWED_EXT = {"png", "jpg", "jpeg", "webp", "gif"}
_MAX_BYTES = 5 * 1024 * 1024  # 5 MB per image


def _upload_root() -> Path:
    base = Path(get_settings().STORAGE_BASE_PATH or "./storage").resolve()
    return base / "conversation_uploads"


def chat_upload_dir(conversation_id: str) -> Path:
    """每个会话一个子目录，便于按会话清理。"""
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "", conversation_id)
    if not safe_id:
        raise ValueError("invalid conversation_id for upload dir")
    p = _upload_root() / safe_id
    p.mkdir(parents=True, exist_ok=True)
    return p


def save_chat_image(conversation_id: str, data_url: str) -> str:
    """解析单张 base64 data URL，存盘，返回前端可访问的 web URL（相对路径）。

    URL 形如 `/static/uploads/<conv_id>/<uuid>.<ext>`，前端拼上 host 即可加载。
    """
    m = _DATA_URL_RE.match(data_url.strip())
    if m is None:
        raise ValueError("data URL 格式非法（应为 data:image/<fmt>;base64,...）")
    fmt_raw = m.group("fmt").lower()
    fmt = "jpg" if fmt_raw == "jpeg" else fmt_raw
    if fmt not in _ALLOWED_EXT:
        raise ValueError(f"不支持的图片格式：{fmt_raw}（仅允许 png/jpg/webp/gif）")
    b64 = m.group("b64").replace("\n", "").replace("\r", "")
    try:
        raw = base64.b64decode(b64, validate=True)
    except binascii.Error as e:
        raise ValueError(f"base64 解码失败：{e}") from e
    if len(raw) > _MAX_BYTES:
        raise ValueError(
            f"图片大小 {len(raw)} 字节超过 {_MAX_BYTES} 字节上限（5MB）"
        )

    target_dir = chat_upload_dir(conversation_id)
    filename = f"{uuid.uuid4().hex}.{fmt}"
    (target_dir / filename).write_bytes(raw)

    safe_conv = re.sub(r"[^A-Za-z0-9_-]", "", conversation_id)
    return f"/static/uploads/{safe_conv}/{filename}"
