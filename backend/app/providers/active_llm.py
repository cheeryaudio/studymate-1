# 账户级「当前 LLM」运行时持有器。
#
# get_llm_provider() 全站被 20+ 个模块直接调用且无 DB 上下文，所以把「激活预设」
# 做成一个进程内的轻量配置，registry 优先读它、缺省回落 .env。这样切换模型只需
# 更新此 holder + 清 provider 缓存，全部调用点零改动即生效。
#
# 跨进程：API 与 worker 是两个进程，各自持有一份。两端都在启动时从 DB 载入；worker
# 另在每个 job 开始时刷新（on_job_start），保证 API 侧切换后 worker 下一个任务即跟随。
from __future__ import annotations

from typing import Optional, TypedDict

from app.utils.logger import get_logger

logger = get_logger(__name__)


class ActiveLLM(TypedDict):
    provider: str
    model: str
    base_url: Optional[str]
    api_key: Optional[str]
    connection_mode: str


_active: Optional[ActiveLLM] = None


def set_active_llm(cfg: Optional[ActiveLLM]) -> None:
    """设置/清空激活配置，并清 provider 缓存让下次 get_llm_provider() 重建。"""
    global _active
    _active = cfg
    # 延迟导入避免循环依赖（registry 也 import 本模块）。
    from app.providers.registry import get_llm_provider

    get_llm_provider.cache_clear()


def get_active_llm() -> Optional[ActiveLLM]:
    return _active


def resolve_active_base(cfg: ActiveLLM) -> Optional[str]:
    """与 config.resolve_llm_api_base 同语义，只是作用于预设 dict。"""
    from app.config import official_default_llm_base

    explicit = (cfg.get("base_url") or "").strip()
    if cfg.get("connection_mode") == "custom_gateway":
        return explicit or None
    if explicit:
        return explicit
    return official_default_llm_base(cfg.get("provider") or "")


def preset_to_active(preset) -> ActiveLLM:
    return ActiveLLM(
        provider=preset.provider,
        model=preset.model,
        base_url=preset.base_url,
        api_key=preset.api_key,
        connection_mode=preset.connection_mode or "official_api",
    )


async def load_active_llm_from_db(session=None) -> None:
    """从 DB 读取 owner 账户的激活预设并写入 holder；无激活则清空回落 .env。

    幂等、容错：任何异常只 warn，绝不抛（不能拖垮启动 / 任务）。
    """
    from sqlalchemy import select

    from app.models.llm_preset import LLMPreset
    from app.models.user import User

    async def _load(s) -> None:
        # 单用户应用：取第一个有 active_llm_preset_id 的账户。
        row = await s.execute(
            select(User).where(User.active_llm_preset_id.is_not(None)).limit(1)
        )
        user = row.scalar_one_or_none()
        if user is None or not user.active_llm_preset_id:
            set_active_llm(None)
            return
        prow = await s.execute(
            select(LLMPreset).where(LLMPreset.id == user.active_llm_preset_id)
        )
        preset = prow.scalar_one_or_none()
        if preset is None:
            # 指针悬空（预设被删）：清空指针 + 回落 .env。
            user.active_llm_preset_id = None
            await s.commit()
            set_active_llm(None)
            return
        set_active_llm(preset_to_active(preset))

    try:
        if session is not None:
            await _load(session)
        else:
            from app.database import AsyncSessionLocal

            async with AsyncSessionLocal() as s:
                await _load(s)
    except Exception as e:  # noqa: BLE001
        logger.warning("[active_llm] 载入激活预设失败（回落 .env 配置）：%s", e)
