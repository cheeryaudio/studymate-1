# 多媒体（图像）API：资产列表 + 图像生成 + 图像分析 + 版本历史 + 文件直读。
# 配置缺失时返回 503，提示用户在设置中配置多模态 provider。
from __future__ import annotations

import uuid
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db
from app.models.media_asset import MediaAsset, MediaAssetVersion
from app.models.workspace import Workspace
from app.providers.base import ProviderError
from app.providers.multimodal import (
    multimodal_is_ready,
    resolve_multimodal_provider,
)

router = APIRouter()


_ALLOWED_KIND = {"image"}

# magic bytes 校验：避免 PDF/HTML/任意文件伪装 image/png 进库
_IMAGE_MAGIC: list[tuple[bytes, str]] = [
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"RIFF", "image/webp"),  # 完整 RIFF...WEBP，需要看到 8 字节后的 "WEBP"
    (b"BM", "image/bmp"),
    (b"<svg", "image/svg+xml"),
    (b"<?xml", "image/svg+xml"),  # SVG 可能以 xml decl 开头
]

_MEDIA_UPLOAD_MAX_BYTES = 10 * 1024 * 1024  # 10MB；超过让用户先压缩


def _detect_image_mime(data: bytes) -> str | None:
    head = data[:32]
    for prefix, mime in _IMAGE_MAGIC:
        if head.startswith(prefix):
            if mime == "image/webp":
                # RIFF....WEBP 才是 WEBP，否则 RIFF 可能是 WAV 等
                if len(data) >= 12 and data[8:12] == b"WEBP":
                    return mime
                continue
            return mime
    return None


class MediaVersionOut(BaseModel):
    id: str
    asset_id: str
    version_index: int
    file_url: str
    mime_type: str
    source: str
    prompt: str = ""
    analysis_text: str = ""
    model_id: str = ""
    created_at: Optional[str] = None


class MediaAssetOut(BaseModel):
    id: str
    workspace_id: str
    kind: str
    title: str
    prompt: str
    latest_version_index: int = 0
    version_count: int = 0
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class MediaAssetDetail(MediaAssetOut):
    versions: list[MediaVersionOut] = Field(default_factory=list)


class MediaListResponse(BaseModel):
    items: list[MediaAssetOut]
    total: int


class GenerateImageBody(BaseModel):
    workspace_id: str
    prompt: str
    asset_id: Optional[str] = Field(
        default=None,
        description="若提供，则作为已有 asset 的新版本（编辑/重生成）",
    )
    title: Optional[str] = None
    size: str = "1024x1024"


class AnalyzeImageBody(BaseModel):
    asset_id: str
    version_index: Optional[int] = Field(
        default=None, description="默认分析最新版本"
    )
    prompt: str


def _media_root() -> Path:
    settings = get_settings()
    return Path(settings.STORAGE_BASE_PATH).resolve() / "media"


def _asset_dir(workspace_id: str, asset_id: str) -> Path:
    return _media_root() / workspace_id / asset_id


def _version_filename(idx: int, mime: str) -> str:
    ext = "png"
    if mime == "image/jpeg":
        ext = "jpg"
    elif mime == "image/webp":
        ext = "webp"
    return f"v{idx}.{ext}"


def _build_file_url(asset_id: str, version_index: int) -> str:
    return f"/api/media/assets/{asset_id}/versions/{version_index}/file"


def _to_version_out(v: MediaAssetVersion) -> MediaVersionOut:
    return MediaVersionOut(
        id=v.id,
        asset_id=v.asset_id,
        version_index=int(v.version_index),
        file_url=_build_file_url(v.asset_id, int(v.version_index)),
        mime_type=v.mime_type,
        source=v.source,
        prompt=v.prompt or "",
        analysis_text=v.analysis_text or "",
        model_id=v.model_id or "",
        created_at=v.created_at.isoformat() if v.created_at else None,
    )


async def _asset_summary(session: AsyncSession, asset: MediaAsset) -> MediaAssetOut:
    cnt = await session.scalar(
        select(func.count(MediaAssetVersion.id)).where(
            MediaAssetVersion.asset_id == asset.id
        )
    )
    latest = await session.scalar(
        select(func.max(MediaAssetVersion.version_index)).where(
            MediaAssetVersion.asset_id == asset.id
        )
    )
    return MediaAssetOut(
        id=asset.id,
        workspace_id=asset.workspace_id,
        kind=asset.kind,
        title=asset.title or "",
        prompt=asset.prompt or "",
        latest_version_index=int(latest or 0),
        version_count=int(cnt or 0),
        created_at=asset.created_at.isoformat() if asset.created_at else None,
        updated_at=asset.updated_at.isoformat() if asset.updated_at else None,
    )


async def _asset_detail(session: AsyncSession, asset: MediaAsset) -> MediaAssetDetail:
    rs = await session.execute(
        select(MediaAssetVersion)
        .where(MediaAssetVersion.asset_id == asset.id)
        .order_by(MediaAssetVersion.version_index.asc())
    )
    versions = [_to_version_out(v) for v in rs.scalars().all()]
    base = await _asset_summary(session, asset)
    return MediaAssetDetail(**base.model_dump(), versions=versions)


async def _next_version_index(session: AsyncSession, asset_id: str) -> int:
    latest = await session.scalar(
        select(func.max(MediaAssetVersion.version_index)).where(
            MediaAssetVersion.asset_id == asset_id
        )
    )
    return int(latest or 0) + 1


@router.get("/status")
async def status() -> dict:
    s = get_settings()
    ready = multimodal_is_ready(s)
    has_llm_fallback = bool(
        (s.LLM_API_KEY or "").strip() or (s.LLM_BASE_URL or "").strip()
    )
    return {
        "ready": ready,
        "provider": s.MULTIMODAL_PROVIDER or "none",
        "image_model": s.MULTIMODAL_IMAGE_MODEL,
        "vision_model": s.MULTIMODAL_VISION_MODEL,
        "key_configured": bool((s.MULTIMODAL_API_KEY or "").strip()),
        "base_url": (s.MULTIMODAL_BASE_URL or "") or None,
        # 即便 multimodal 未配置，若 LLM 有 key/base 也会被当作 fallback 试一次
        "llm_fallback_available": has_llm_fallback,
        "using_fallback": (not ready) and has_llm_fallback,
    }


@router.get("/assets", response_model=MediaListResponse)
async def list_assets(
    workspace_id: str,
    session: AsyncSession = Depends(get_db),
) -> MediaListResponse:
    rs = await session.execute(
        select(MediaAsset)
        .where(MediaAsset.workspace_id == workspace_id)
        .order_by(MediaAsset.updated_at.desc())
    )
    items = [await _asset_summary(session, a) for a in rs.scalars().all()]
    return MediaListResponse(items=items, total=len(items))


@router.get("/assets/{asset_id}", response_model=MediaAssetDetail)
async def get_asset(
    asset_id: str,
    session: AsyncSession = Depends(get_db),
) -> MediaAssetDetail:
    asset = await session.get(MediaAsset, asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="资产不存在")
    return await _asset_detail(session, asset)


@router.delete("/assets/{asset_id}", status_code=204)
async def delete_asset(
    asset_id: str,
    session: AsyncSession = Depends(get_db),
) -> None:
    asset = await session.get(MediaAsset, asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="资产不存在")
    # 删除磁盘文件
    dir_ = _asset_dir(asset.workspace_id, asset.id)
    if dir_.is_dir():
        for f in dir_.iterdir():
            try:
                f.unlink()
            except Exception:
                pass
        try:
            dir_.rmdir()
        except Exception:
            pass
    await session.delete(asset)
    await session.commit()
    return None


@router.get("/assets/{asset_id}/versions/{version_index}/file")
async def get_version_file(
    asset_id: str,
    version_index: int,
    session: AsyncSession = Depends(get_db),
) -> FileResponse:
    rs = await session.execute(
        select(MediaAssetVersion).where(
            (MediaAssetVersion.asset_id == asset_id)
            & (MediaAssetVersion.version_index == version_index)
        )
    )
    v = rs.scalar_one_or_none()
    if v is None:
        raise HTTPException(status_code=404, detail="版本不存在")
    asset = await session.get(MediaAsset, asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="资产不存在")
    full = _asset_dir(asset.workspace_id, asset_id) / Path(v.file_path).name
    if not full.is_file():
        raise HTTPException(status_code=404, detail="文件已丢失")
    return FileResponse(str(full), media_type=v.mime_type)


@router.post("/generate", response_model=MediaAssetDetail)
async def generate_image(
    body: GenerateImageBody,
    session: AsyncSession = Depends(get_db),
) -> MediaAssetDetail:
    ws = await session.get(Workspace, body.workspace_id)
    if ws is None:
        raise HTTPException(status_code=404, detail="工作区不存在")
    settings = get_settings()
    prompt = (body.prompt or "").strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="prompt 不能为空")

    # 创建或复用 asset
    if body.asset_id:
        asset = await session.get(MediaAsset, body.asset_id)
        if asset is None:
            raise HTTPException(status_code=404, detail="目标资产不存在")
        if asset.workspace_id != body.workspace_id:
            raise HTTPException(status_code=400, detail="资产与工作区不匹配")
    else:
        asset = MediaAsset(
            id=str(uuid.uuid4()),
            workspace_id=body.workspace_id,
            kind="image",
            title=(body.title or prompt[:50]).strip(),
            prompt=prompt,
        )
        session.add(asset)
        await session.flush()

    try:
        provider, used_fallback = resolve_multimodal_provider(settings)
    except ProviderError as e:
        raise HTTPException(
            status_code=503,
            detail=(
                "未配置多模态 provider，且 LLM 也未配置：请在设置 → 多模态中"
                "至少填写 API Key 或在设置 → 模型供应商中配置 LLM。"
                f"\n（原始：{e}）"
            ),
        )
    try:
        images = await provider.generate_image(prompt, size=body.size, n=1)
    except ProviderError as e:
        msg = str(e)
        # 上游返 HTML（nginx 404 / 反爬页面）时不把 HTML 暴露给用户：截短 + 加提示。
        # 常见症状：mimo 不支持 /v1/images/generations 接口 → 网关 404 → HTML
        is_html_or_404 = "<html" in msg.lower() or "404 not found" in msg.lower()
        friendly = (
            "当前 provider 不支持图像生成接口"
            if is_html_or_404
            else None
        )
        if used_fallback or friendly:
            raise HTTPException(
                status_code=502,
                detail=(
                    f"{friendly or '图像生成未成功'}。"
                    "请在设置 → 多模态中配置专用图像生成 provider，例如 OpenAI 兼容的"
                    " gpt-image-1 / DALL-E。"
                    + (f"\n（错误片段：{msg[:120]}）" if not is_html_or_404 else "")
                ),
            )
        raise HTTPException(status_code=502, detail=msg[:300])

    img_bytes = images[0]
    version_index = await _next_version_index(session, asset.id)
    asset_dir = _asset_dir(asset.workspace_id, asset.id)
    asset_dir.mkdir(parents=True, exist_ok=True)
    mime = "image/png"
    file_name = _version_filename(version_index, mime)
    file_full = asset_dir / file_name
    file_full.write_bytes(img_bytes)

    source = "edited" if body.asset_id else "generated"
    version = MediaAssetVersion(
        id=str(uuid.uuid4()),
        asset_id=asset.id,
        version_index=version_index,
        file_path=file_name,
        mime_type=mime,
        source=source,
        prompt=prompt,
        model_id=(
            settings.LLM_MODEL if used_fallback else settings.MULTIMODAL_IMAGE_MODEL
        ),
    )
    session.add(version)
    await session.commit()
    await session.refresh(asset)
    return await _asset_detail(session, asset)


@router.post("/analyze", response_model=MediaAssetDetail)
async def analyze_image(
    body: AnalyzeImageBody,
    session: AsyncSession = Depends(get_db),
) -> MediaAssetDetail:
    asset = await session.get(MediaAsset, body.asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="资产不存在")
    settings = get_settings()
    prompt = (body.prompt or "").strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="prompt 不能为空")

    # 找目标版本
    if body.version_index is None:
        rs = await session.execute(
            select(MediaAssetVersion)
            .where(MediaAssetVersion.asset_id == asset.id)
            .order_by(MediaAssetVersion.version_index.desc())
            .limit(1)
        )
        target = rs.scalar_one_or_none()
    else:
        rs = await session.execute(
            select(MediaAssetVersion).where(
                (MediaAssetVersion.asset_id == asset.id)
                & (MediaAssetVersion.version_index == body.version_index)
            )
        )
        target = rs.scalar_one_or_none()
    if target is None:
        raise HTTPException(status_code=404, detail="目标版本不存在")
    file_full = _asset_dir(asset.workspace_id, asset.id) / Path(target.file_path).name
    if not file_full.is_file():
        raise HTTPException(status_code=404, detail="目标版本文件不存在")
    img_bytes = file_full.read_bytes()

    try:
        provider, used_fallback = resolve_multimodal_provider(settings)
    except ProviderError as e:
        raise HTTPException(
            status_code=503,
            detail=(
                "未配置多模态 provider，且 LLM 也未配置：请在设置中配置至少一项。"
                f"\n（原始：{e}）"
            ),
        )
    try:
        text = await provider.analyze_image(img_bytes, prompt, mime_type=target.mime_type)
    except ProviderError as e:
        if used_fallback:
            raise HTTPException(
                status_code=502,
                detail=(
                    "当前 LLM 不支持图像分析（vision），已尝试用 LLM 回退仍失败。"
                    "请在设置 → 多模态中配置支持 vision 的模型（例如 gpt-4o / gpt-4o-mini）。"
                    f"\n（原始：{e}）"
                ),
            )
        raise HTTPException(status_code=502, detail=str(e))

    # 分析结果作为新版本记录（不写新文件，复用源图）
    version_index = await _next_version_index(session, asset.id)
    version = MediaAssetVersion(
        id=str(uuid.uuid4()),
        asset_id=asset.id,
        version_index=version_index,
        file_path=target.file_path,  # 共享源图文件
        mime_type=target.mime_type,
        source="analyzed",
        prompt=prompt,
        analysis_text=text,
        model_id=(
            settings.LLM_MODEL if used_fallback else settings.MULTIMODAL_VISION_MODEL
        ),
    )
    session.add(version)
    await session.commit()
    await session.refresh(asset)
    return await _asset_detail(session, asset)


@router.post("/upload", response_model=MediaAssetDetail)
async def upload_image(
    workspace_id: str = Form(...),
    title: str = Form(""),
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_db),
) -> MediaAssetDetail:
    ws = await session.get(Workspace, workspace_id)
    if ws is None:
        raise HTTPException(status_code=404, detail="工作区不存在")
    declared_mime = file.content_type or "image/png"
    if not declared_mime.startswith("image/"):
        raise HTTPException(status_code=400, detail="仅支持上传图像文件")
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="上传文件为空")
    if len(data) > _MEDIA_UPLOAD_MAX_BYTES:
        raise HTTPException(
            status_code=400,
            detail=f"图片过大（{len(data)/1024/1024:.1f}MB），请压缩到 {_MEDIA_UPLOAD_MAX_BYTES/1024/1024:.0f}MB 以内",
        )
    # 用 magic bytes 校验真实类型，避免 PDF/HTML 伪装 image/png 进库
    detected = _detect_image_mime(data)
    if detected is None:
        raise HTTPException(
            status_code=400,
            detail="文件内容不是有效图片（不识别 PNG / JPEG / GIF / WEBP / BMP / SVG 文件头）",
        )
    mime = detected  # 用真实检测结果而非客户端 content-type
    asset = MediaAsset(
        id=str(uuid.uuid4()),
        workspace_id=workspace_id,
        kind="image",
        title=(title or (file.filename or "上传图像")).strip(),
        prompt="",
    )
    session.add(asset)
    await session.flush()
    asset_dir = _asset_dir(workspace_id, asset.id)
    asset_dir.mkdir(parents=True, exist_ok=True)
    version_index = 1
    file_name = _version_filename(version_index, mime)
    (asset_dir / file_name).write_bytes(data)
    v = MediaAssetVersion(
        id=str(uuid.uuid4()),
        asset_id=asset.id,
        version_index=version_index,
        file_path=file_name,
        mime_type=mime,
        source="uploaded",
        prompt="",
        model_id="",
    )
    session.add(v)
    await session.commit()
    await session.refresh(asset)
    return await _asset_detail(session, asset)
