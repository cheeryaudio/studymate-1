# 已保存的 LLM 模型预设：列表 / 新建 / 编辑 / 删除 / 激活 / 连通性测试。
# 「激活」= 把该预设设为账户级当前模型（users.active_llm_preset_id），并刷新进程内
# active_llm holder，使全站 get_llm_provider() 立即跟随。挂载于 /api/config/llm-presets。
from __future__ import annotations

import time
import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models.llm_preset import LLMPreset
from app.models.user import User
from app.provider_table import LLM_PROVIDERS
from app.providers.active_llm import (
    preset_to_active,
    resolve_active_base,
    set_active_llm,
)
from app.providers.base import ProviderError
from app.providers.openai_compat import OpenAICompatLLMProvider
from app.schemas.config import (
    ConfigTestResponse,
    LLMPresetCreateBody,
    LLMPresetListResponse,
    LLMPresetOut,
    LLMPresetUpdateBody,
)
from app.utils.logger import get_logger

logger = get_logger(__name__)
router = APIRouter()


def _mask_key(key: str | None) -> str | None:
    if not key or not str(key).strip():
        return None
    k = str(key).strip()
    return "****" if len(k) <= 4 else k[:4] + "****"


def _validate(provider: str, base_url: str, connection_mode: str) -> None:
    """与 config_api._validate_provider_update(llm) 同一套规则。"""
    p = (provider or "").strip().lower()
    if p not in LLM_PROVIDERS:
        raise HTTPException(
            400, detail=f"LLM 供应商须为: {', '.join(sorted(LLM_PROVIDERS))}"
        )
    base = (base_url or "").strip()
    if connection_mode == "custom_gateway" and not base:
        raise HTTPException(
            400, detail="「自定义网关 / Token 套餐」模式必须填写 Base URL"
        )
    if p == "ollama" and not base:
        raise HTTPException(
            400,
            detail="使用 Ollama 时必须填写 Base URL（Docker 访问宿主机请用 http://host.docker.internal:11434/v1）",
        )
    if p == "custom" and not base:
        raise HTTPException(400, detail="自定义 LLM 必须填写 Base URL")
    if p == "azure_openai" and not base:
        raise HTTPException(400, detail="Azure OpenAI 须填写资源部署的 Base URL")


def _to_out(p: LLMPreset, active_id: str | None) -> LLMPresetOut:
    return LLMPresetOut(
        id=p.id,
        name=p.name,
        provider=p.provider,
        model=p.model,
        base_url=p.base_url,
        connection_mode=p.connection_mode or "official_api",  # type: ignore[arg-type]
        key_configured=bool(p.api_key and str(p.api_key).strip()),
        api_key_preview=_mask_key(p.api_key),
        is_active=(p.id == active_id),
    )


async def _all_presets(session: AsyncSession) -> list[LLMPreset]:
    rows = await session.execute(
        select(LLMPreset).order_by(LLMPreset.sort_order, LLMPreset.created_at)
    )
    return list(rows.scalars().all())


@router.get("", response_model=LLMPresetListResponse)
async def list_presets(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> LLMPresetListResponse:
    presets = await _all_presets(session)
    return LLMPresetListResponse(
        items=[_to_out(p, user.active_llm_preset_id) for p in presets],
        active_id=user.active_llm_preset_id,
    )


@router.post("", response_model=LLMPresetOut)
async def create_preset(
    body: LLMPresetCreateBody,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> LLMPresetOut:
    name = (body.name or "").strip()
    model = (body.model or "").strip()
    if not name:
        raise HTTPException(400, detail="预设名称不能为空")
    if not model:
        raise HTTPException(400, detail="模型名（model）不能为空")
    _validate(body.provider, body.base_url, body.connection_mode)

    existing = await _all_presets(session)
    next_order = (max((p.sort_order for p in existing), default=-1)) + 1
    preset = LLMPreset(
        id=str(uuid.uuid4()),
        name=name,
        provider=body.provider.strip().lower(),
        model=model,
        base_url=(body.base_url or "").strip() or None,
        api_key=(body.api_key or "").strip() or None,
        connection_mode=body.connection_mode,
        sort_order=next_order,
    )
    session.add(preset)

    # 首个预设、或显式要求时，直接设为当前模型。
    if body.activate or not existing:
        user.active_llm_preset_id = preset.id
    await session.commit()
    await session.refresh(preset)

    if user.active_llm_preset_id == preset.id:
        set_active_llm(preset_to_active(preset))
    return _to_out(preset, user.active_llm_preset_id)


async def _get_or_404(session: AsyncSession, preset_id: str) -> LLMPreset:
    row = await session.execute(select(LLMPreset).where(LLMPreset.id == preset_id))
    preset = row.scalar_one_or_none()
    if preset is None:
        raise HTTPException(404, detail="预设不存在")
    return preset


@router.put("/{preset_id}", response_model=LLMPresetOut)
async def update_preset(
    preset_id: str,
    body: LLMPresetUpdateBody,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> LLMPresetOut:
    preset = await _get_or_404(session, preset_id)

    if body.name is not None:
        nm = body.name.strip()
        if not nm:
            raise HTTPException(400, detail="预设名称不能为空")
        preset.name = nm
    if body.provider is not None:
        preset.provider = body.provider.strip().lower()
    if body.model is not None:
        m = body.model.strip()
        if not m:
            raise HTTPException(400, detail="模型名（model）不能为空")
        preset.model = m
    if body.connection_mode is not None:
        preset.connection_mode = body.connection_mode
    if body.base_url is not None:
        preset.base_url = body.base_url.strip() or None
    # api_key：None=不动；空串=显式清空；非空=更新。
    if body.api_key is not None:
        preset.api_key = body.api_key.strip() or None

    _validate(
        preset.provider, preset.base_url or "", preset.connection_mode or "official_api"
    )
    await session.commit()
    await session.refresh(preset)

    # 改的是当前激活的预设 → 刷新 holder 让全站立即用上新配置。
    if user.active_llm_preset_id == preset.id:
        set_active_llm(preset_to_active(preset))
    return _to_out(preset, user.active_llm_preset_id)


@router.delete("/{preset_id}")
async def delete_preset(
    preset_id: str,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict:
    preset = await _get_or_404(session, preset_id)
    was_active = user.active_llm_preset_id == preset.id
    await session.delete(preset)
    if was_active:
        user.active_llm_preset_id = None
    await session.commit()
    if was_active:
        set_active_llm(None)  # 回落 .env 配置
    return {"success": True}


@router.post("/{preset_id}/activate", response_model=LLMPresetListResponse)
async def activate_preset(
    preset_id: str,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> LLMPresetListResponse:
    preset = await _get_or_404(session, preset_id)
    user.active_llm_preset_id = preset.id
    await session.commit()
    set_active_llm(preset_to_active(preset))

    presets = await _all_presets(session)
    return LLMPresetListResponse(
        items=[_to_out(p, user.active_llm_preset_id) for p in presets],
        active_id=user.active_llm_preset_id,
    )


@router.post("/{preset_id}/test", response_model=ConfigTestResponse)
async def test_preset(
    preset_id: str,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> ConfigTestResponse:
    preset = await _get_or_404(session, preset_id)
    t0 = time.perf_counter()

    def _latency() -> int:
        return int((time.perf_counter() - t0) * 1000)

    cfg = preset_to_active(preset)
    provider = OpenAICompatLLMProvider(
        base_url=resolve_active_base(cfg),
        api_key=cfg.get("api_key"),
        model=cfg.get("model"),
    )
    try:
        await provider.chat([{"role": "user", "content": "hi"}])
        return ConfigTestResponse(success=True, latency_ms=_latency())
    except ProviderError as e:
        return ConfigTestResponse(success=False, latency_ms=_latency(), error=str(e))
    except Exception as e:
        logger.warning("[llm-presets] 测试预设 %s 失败：%s", preset_id, e)
        return ConfigTestResponse(success=False, latency_ms=_latency(), error=str(e))
