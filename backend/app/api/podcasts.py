# 论文播客讲解 REST + 核心逻辑（P1-4，NotebookLM 式音频概览）。
# 双人对话脚本(LLM) → 逐句 TTS(双声音) → WAV 拼接(标准库 wave，无外部依赖)。
# 模式参考 translate.py：POST 入队返回 running，worker 跑完写库，前端轮询。
from __future__ import annotations

import io
import json
import re
import wave
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings, llm_is_ready
from app.database import AsyncSessionLocal, get_db
from app.models.paper import Paper
from app.models.paper_podcast import PaperPodcast, PodcastStatus
from app.providers import get_llm_provider
from app.providers.audio import TTSProvider
from app.providers.base import ProviderError
from app.schemas.podcasts import PodcastOut
from app.utils.logger import get_logger
from app.utils.pdf_text import read_body_cache

router = APIRouter()
logger = get_logger(__name__)

_HOST_A = "主持人"
_HOST_B = "研究员"
_BODY_CHARS = 8000  # 喂给脚本生成的正文上限
_MAX_TURN_CHARS = 480  # 单句上限（TTS 单次 ≤2000，且太长不自然）


def _podcasts_dir() -> Path:
    d = Path(get_settings().STORAGE_BASE_PATH) / "podcasts"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _audio_path(paper_id: str) -> Path:
    return _podcasts_dir() / f"{paper_id}.wav"


def _tts() -> TTSProvider:
    s = get_settings()
    return TTSProvider(
        provider=s.TTS_PROVIDER,
        base_url=s.TTS_BASE_URL,
        api_key=s.TTS_API_KEY,
        model=s.TTS_MODEL,
        voice=s.TTS_VOICE,
    )


def _voices() -> tuple[str, str]:
    s = get_settings()
    a = (s.TTS_VOICE or "alloy").strip()
    b = (getattr(s, "PODCAST_VOICE_B", "") or "").strip() or (
        "echo" if a != "echo" else "alloy"
    )
    return a, b


_SCRIPT_SYS = (
    "你是科普播客编剧。基于给定论文正文，写一段两位主持人的中文对话，"
    f"把这篇研究讲清楚：「{_HOST_A}」负责提问与串场、「{_HOST_B}」负责讲解要点"
    "（研究问题、方法、关键发现、意义与局限）。要求：口语化、自然、不堆术语；"
    "8-12 轮对话；每轮不超过 120 字；只依据正文、不要编造。"
    '只输出 JSON 数组，每项形如 {"speaker":"主持人"|"研究员","text":"..."}，不要额外说明。'
)


def _parse_script(raw: str) -> list[dict]:
    clean = re.sub(r"```json|```", "", raw or "").strip()
    m = re.search(r"\[[\s\S]*\]", clean)
    data = json.loads(m.group(0) if m else clean)
    out: list[dict] = []
    for it in data if isinstance(data, list) else []:
        if not isinstance(it, dict):
            continue
        spk = str(it.get("speaker") or "").strip()
        txt = str(it.get("text") or "").strip()
        if not txt:
            continue
        speaker = (
            _HOST_B if (_HOST_B in spk or "研究" in spk or "专家" in spk) else _HOST_A
        )
        out.append({"speaker": speaker, "text": txt[:_MAX_TURN_CHARS]})
    return out


def _concat_wav(segments: list[bytes]) -> bytes:
    """用标准库 wave 拼接同参数 WAV 片段。"""
    params = None
    frames: list[bytes] = []
    for seg in segments:
        try:
            w = wave.open(io.BytesIO(seg))  # noqa: SIM115  下一行就 `with w:` 接管了
        except Exception:
            continue
        with w:
            if params is None:
                params = (w.getnchannels(), w.getsampwidth(), w.getframerate())
            elif (w.getnchannels(), w.getsampwidth(), w.getframerate()) != params:
                continue  # 参数不一致的片段跳过（避免杂音）
            frames.append(w.readframes(w.getnframes()))
    if params is None or not frames:
        raise ProviderError("没有可用的音频片段")
    buf = io.BytesIO()
    out = wave.open(buf, "wb")  # noqa: SIM115  下面手动 close，改 with 会打乱写入顺序
    out.setnchannels(params[0])
    out.setsampwidth(params[1])
    out.setframerate(params[2])
    out.writeframes(b"".join(frames))
    out.close()
    return buf.getvalue()


async def perform_podcast(paper_id: str) -> None:
    """播客生成核心（worker / 后台调用）。自管 session，失败只标记不抛。"""
    async with AsyncSessionLocal() as session:
        paper = await session.get(Paper, paper_id)
        if paper is None:
            logger.warning("[podcast] 文献不存在：%s", paper_id)
            return
        row = await _get_or_create(session, paper_id)

        if not llm_is_ready(get_settings()):
            row.status = PodcastStatus.failed
            row.error_message = "LLM 未就绪，无法生成脚本"
            row.updated_at = datetime.now(UTC)
            await session.commit()
            return

        cached = read_body_cache(paper_id)
        body = (cached.content if cached else "") or ""
        if not body.strip():
            row.status = PodcastStatus.failed
            row.error_message = "无正文（请先下载并预处理该文献）"
            row.updated_at = datetime.now(UTC)
            await session.commit()
            return

        row.status = PodcastStatus.running
        row.error_message = None
        row.updated_at = datetime.now(UTC)
        await session.commit()

        try:
            llm = get_llm_provider()
            title = (paper.title or "").strip()
            user = f"论文标题：{title}\n\n正文（节选）：\n{body[:_BODY_CHARS]}"
            raw = await llm.chat(
                [
                    {"role": "system", "content": _SCRIPT_SYS},
                    {"role": "user", "content": user},
                ],
                temperature=0.6,
            )
            script = _parse_script(raw)
            if not script:
                raise ProviderError("脚本生成为空或解析失败")

            voice_a, voice_b = _voices()
            tts = _tts()
            segments: list[bytes] = []
            for turn in script:
                voice = voice_a if turn["speaker"] == _HOST_A else voice_b
                try:
                    seg = await tts.synthesize(turn["text"], voice=voice, format="wav")
                except ProviderError:
                    # 第二声音不被支持等情况 → 回退主声音，保证不整体失败
                    seg = await tts.synthesize(
                        turn["text"], voice=voice_a, format="wav"
                    )
                segments.append(seg)

            audio = _concat_wav(segments)
            out_path = _audio_path(paper_id)
            out_path.write_bytes(audio)

            row.script = script
            row.audio_path = str(out_path.resolve())
            row.status = PodcastStatus.done
            row.error_message = None
            row.updated_at = datetime.now(UTC)
            await session.commit()
            logger.info(
                "[podcast] paper=%s 完成（%d 轮，%d 字节）",
                paper_id,
                len(script),
                len(audio),
            )
        except Exception as e:
            row.status = PodcastStatus.failed
            row.error_message = str(e)
            row.updated_at = datetime.now(UTC)
            await session.commit()
            logger.warning("[podcast] paper=%s 失败：%s", paper_id, e)


async def _get_or_create(session: AsyncSession, paper_id: str) -> PaperPodcast:
    row = (
        await session.execute(
            select(PaperPodcast).where(PaperPodcast.paper_id == paper_id)
        )
    ).scalar_one_or_none()
    if row is None:
        row = PaperPodcast(paper_id=paper_id, status=PodcastStatus.pending)
        session.add(row)
        await session.flush()
    return row


def _out(row: PaperPodcast) -> PodcastOut:
    return PodcastOut(
        paper_id=row.paper_id,
        status=row.status.value,
        script=row.script or [],
        has_audio=bool(row.audio_path),
        error_message=row.error_message,
        updated_at=row.updated_at,
    )


@router.get("/papers/{paper_id}", response_model=PodcastOut)
async def get_podcast(paper_id: str, session: AsyncSession = Depends(get_db)):
    row = (
        await session.execute(
            select(PaperPodcast).where(PaperPodcast.paper_id == paper_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="尚未生成播客")
    return _out(row)


@router.post("/papers/{paper_id}", response_model=PodcastOut)
async def create_podcast(
    paper_id: str, force: bool = False, session: AsyncSession = Depends(get_db)
):
    paper = await session.get(Paper, paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="文献不存在")
    row = await _get_or_create(session, paper_id)
    if row.status == PodcastStatus.done and row.audio_path and not force:
        return _out(row)
    row.status = PodcastStatus.running
    row.error_message = None
    row.updated_at = datetime.now(UTC)
    await session.commit()

    from app.queue import enqueue_podcast

    await enqueue_podcast(paper_id)
    return _out(row)


@router.get("/papers/{paper_id}/audio")
async def get_podcast_audio(paper_id: str, session: AsyncSession = Depends(get_db)):
    row = (
        await session.execute(
            select(PaperPodcast).where(PaperPodcast.paper_id == paper_id)
        )
    ).scalar_one_or_none()
    if row is None or not row.audio_path or not Path(row.audio_path).is_file():
        raise HTTPException(status_code=404, detail="音频不存在")
    return FileResponse(
        row.audio_path, media_type="audio/wav", filename=f"podcast_{paper_id}.wav"
    )
