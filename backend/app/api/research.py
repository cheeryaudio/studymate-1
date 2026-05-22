# Research 助手 API（已弃用）：请改用 /api/chat Agent 与对应 SKILL。
# 切入点 / 文献库概览 / 实验设计 请通过「AI 快捷」或对话触发。

from __future__ import annotations



import json

from typing import AsyncGenerator



from fastapi import APIRouter, Depends

from fastapi.responses import StreamingResponse

from sqlalchemy import select

from sqlalchemy.ext.asyncio import AsyncSession



from app.config import get_settings, llm_is_ready

from app.database import get_db

from app.models.paper import Paper, PaperStatus

from app.providers import get_llm_provider

from app.rag.retriever import Retriever

from app.schemas.research import (

    DesignExperimentBody,

    SuggestAnglesBody,

    SummarizeLibraryBody,

)



router = APIRouter()





def _llm_configured() -> bool:

    return llm_is_ready(get_settings())





def _sse_bytes(payload: dict) -> bytes:

    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")





_NO_LLM = (

    "请先配置 LLM：云厂商填写 API Key；Ollama 填写 Base URL（Key 可留空）。Docker 访问宿主机模型请用 host.docker.internal。"

)





async def _stream_llm(prompt: str) -> AsyncGenerator[bytes, None]:

    llm = get_llm_provider()

    async for token in llm.chat_stream([{"role": "user", "content": prompt}]):

        yield _sse_bytes({"type": "token", "content": token})





@router.post("/suggest-angles")

async def suggest_angles(body: SuggestAnglesBody) -> StreamingResponse:

    """基于向量检索 + LLM 流式给出研究切入点。"""



    async def gen() -> AsyncGenerator[bytes, None]:

        topic = (body.topic or "").strip()

        if not topic:

            yield _sse_bytes({"type": "token", "content": "请提供有效的研究主题。"})

            yield _sse_bytes({"type": "done", "content": ""})

            return



        ctx, _raw = await Retriever().retrieve_with_context(topic, top_k=8)

        ctx_block = (

            ctx if ctx.strip() else "（暂未从向量库检索到相关片段，请直接基于主题给建议。）"

        )

        extra = ""

        if body.context and str(body.context).strip():

            extra = f"\n\n使用者补充背景：\n{body.context.strip()}"



        prompt = (

            f'你是学术研究顾问。基于以下文献内容，为研究者提供"{topic}"方向的研究切入点建议。\n'

            f"\n文献内容：\n{ctx_block}{extra}\n\n"

            "请输出5个具体的研究切入点，每个包含：\n"

            "- 切入点标题\n"

            "- 背景（现有研究的不足）\n"

            "- 具体研究问题\n"

            "- 可行的实验设计思路\n\n"

            "用中文输出，格式清晰。"

        )



        if not _llm_configured():

            yield _sse_bytes({"type": "token", "content": _NO_LLM})

            yield _sse_bytes({"type": "done", "content": ""})

            return



        try:

            async for b in _stream_llm(prompt):

                yield b

        except Exception as e:

            yield _sse_bytes({"type": "error", "content": str(e)})

            return



        yield _sse_bytes({"type": "done", "content": ""})



    return StreamingResponse(

        gen(),

        media_type="text/event-stream",

        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},

    )





@router.post("/summarize-library")

async def summarize_library(

    body: SummarizeLibraryBody,

    session: AsyncSession = Depends(get_db),

) -> StreamingResponse:

    """对已 vectorized 的文献做库级总结（SSE）；在返回流前查询 DB，避免 session 生命周期问题。"""

    r = await session.execute(select(Paper).where(Paper.status == PaperStatus.vectorized))

    papers = list(r.scalars().all())



    async def gen() -> AsyncGenerator[bytes, None]:

        if not papers:

            yield _sse_bytes(

                {

                    "type": "token",

                    "content": "文献库暂无已入库文献，请先搜索并确认文献。",

                }

            )

            yield _sse_bytes({"type": "done", "content": ""})

            return



        lines: list[str] = []

        for i, p in enumerate(papers, start=1):

            summary = (p.analysis_summary or "").strip() or "（尚无分析摘要）"

            lines.append(

                f"{i}. 标题：{p.title or '（无标题）'}\n摘要/分析：{summary[:1200]}"

            )

        papers_list = "\n\n".join(lines)



        focus_prompt = ""

        if body.focus and str(body.focus).strip():

            focus_prompt = (

                "\n请在总结中特别关注以下方向：" + body.focus.strip() + "\n"

            )



        prompt = (

            "你是学术研究助手。以下是用户文献库中的论文列表：\n\n"

            f"{papers_list}\n\n"

            "请用中文总结：\n"

            "1. 当前文献库覆盖的主要研究方向\n"

            "2. 各方向的代表性工作\n"

            "3. 文献之间的关联与演进脉络\n"

            "4. 研究空白与潜在机会\n"

            f"{focus_prompt}"

        )



        if not _llm_configured():

            yield _sse_bytes({"type": "token", "content": _NO_LLM})

            yield _sse_bytes({"type": "done", "content": ""})

            return



        try:

            async for b in _stream_llm(prompt):

                yield b

        except Exception as e:

            yield _sse_bytes({"type": "error", "content": str(e)})

            return



        yield _sse_bytes({"type": "done", "content": ""})



    return StreamingResponse(

        gen(),

        media_type="text/event-stream",

        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},

    )





@router.post("/design-experiment")

async def design_experiment(body: DesignExperimentBody) -> StreamingResponse:

    """结合检索上下文流式给出实验设计方案。"""



    async def gen() -> AsyncGenerator[bytes, None]:

        hyp = (body.hypothesis or "").strip()

        if not hyp:

            yield _sse_bytes({"type": "token", "content": "请提供有效的研究假设。"})

            yield _sse_bytes({"type": "done", "content": ""})

            return



        constraints = (body.constraints or "").strip()

        constr_line = (

            constraints

            if constraints

            else "（未特别限定，可按常规深度学习实验资源假设）"

        )



        ctx, _raw = await Retriever().retrieve_with_context(hyp, top_k=6)

        if not ctx.strip():

            ctx = "（暂未从向量库检索到片段，以下为通用实验设计模板。）"



        prompt = (

            f'你是实验设计专家。研究假设："{hyp}"\n'

            f"约束条件：{constr_line}\n\n"

            f"参考文献：\n{ctx}\n\n"

            "请设计一套完整实验方案，包含：\n"

            "1. 实验目标与假设验证方式\n"

            "2. 数据集选择建议\n"

            "3. Baseline 对比方法\n"

            "4. 评估指标\n"

            "5. 预期结果与风险\n"

        )



        if not _llm_configured():

            yield _sse_bytes({"type": "token", "content": _NO_LLM})

            yield _sse_bytes({"type": "done", "content": ""})

            return



        try:

            async for b in _stream_llm(prompt):

                yield b

        except Exception as e:

            yield _sse_bytes({"type": "error", "content": str(e)})

            return



        yield _sse_bytes({"type": "done", "content": ""})



    return StreamingResponse(

        gen(),

        media_type="text/event-stream",

        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},

    )


