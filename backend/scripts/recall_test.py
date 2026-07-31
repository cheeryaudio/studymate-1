# StudyMate 召回回归套件。改检索 / embedding / 去重 / 阈值后跑一遍，确认召回没退化。
#
# 跑法（容器内 app 内核，免 HTTP/token）：
#   ./scripts/recall_test.sh
# 或手动：
#   docker exec -i studymate-backend-1 python - < backend/scripts/recall_test.py
#
# 设计：断言「结构性属性」（top 分≥阈值、命中标题含期望词、域外=0、同题合并）而非
# 精确分数/条数，避免语料增删就误报。网络项（外部检索）失败计 SKIP 不计 FAIL，
# 不让 arXiv/OpenAlex 偶发抖动把回归搞红。退出码：有 FAIL 非 0。
from __future__ import annotations

import asyncio

PASS = 0
FAIL = 0
SKIP = 0


def ok(msg: str) -> None:
    global PASS
    PASS += 1
    print(f"  ✅ {msg}")


def bad(msg: str) -> None:
    global FAIL
    FAIL += 1
    print(f"  ❌ {msg}")


def skip(msg: str) -> None:
    global SKIP
    SKIP += 1
    print(f"  ⚠️  SKIP {msg}")


def hdr(msg: str) -> None:
    print(f"\n▶ {msg}")


async def test_rag() -> None:
    from sqlalchemy import select

    from app.config import get_settings
    from app.database import AsyncSessionLocal
    from app.models.paper import Paper
    from app.rag.retriever import Retriever

    floor = float(get_settings().RAG_MIN_SCORE)
    hdr(f"RAG 向量召回（RAG_MIN_SCORE={floor}）")
    r = Retriever()

    def topscore(rows: list[dict]) -> float:
        return max((float(x.get("score", 0.0)) for x in rows), default=0.0)

    async def hit_titles(session, query: str, top_k: int = 6) -> tuple[list[dict], str]:
        # retriever chunk 只有 text/paper_id/score；标题要按 paper_id 查 DB。
        rows = await r.retrieve(query, top_k=top_k)
        pids = {str(x.get("paper_id")) for x in rows if x.get("paper_id")}
        tmap: dict[str, str] = {}
        if pids:
            res = await session.execute(
                select(Paper.id, Paper.title).where(Paper.id.in_(pids))
            )
            tmap = {pid: (title or "").lower() for pid, title in res}
        # 把命中片段正文也并进来，关键词可能在正文而非标题里。
        body = " | ".join((x.get("text") or "").lower() for x in rows)
        joined = " | ".join(tmap.values()) + " || " + body
        return rows, joined

    async with AsyncSessionLocal() as session:
        # 1) 域内具体：应高分命中抗菌肽/溶血相关
        rows, t = await hit_titles(
            session, "antimicrobial peptide hemolytic concentration prediction"
        )
        if (
            rows
            and topscore(rows) >= 0.6
            and ("peptide" in t or "antimicrobial" in t or "hemolyt" in t)
        ):
            ok(f"域内具体：{len(rows)} 片段 top={topscore(rows):.2f} 命中肽相关")
        else:
            bad(
                f"域内具体召回异常：{len(rows)} 片段 top={topscore(rows):.2f} ctx=[{t[:90]}]"
            )

        # 2) 跨语言 zh→en：中文 query 命中英文肽论文
        rows, t = await hit_titles(session, "抗菌肽活性预测")
        if rows and ("peptide" in t or "antimicrobial" in t):
            ok(f"跨语言 zh→en：{len(rows)} 片段命中英文肽论文")
        else:
            bad(f"跨语言召回退化：{len(rows)} 片段 ctx=[{t[:90]}]")

        # 3) 跨域存在：Attention Is All You Need
        rows, t = await hit_titles(
            session, "transformer attention mechanism architecture"
        )
        if "attention is all you need" in t:
            ok("跨域命中：Attention Is All You Need 召回到")
        else:
            bad(f"跨域召回退化：未命中 Attention 论文 ctx=[{t[:90]}]")

        # 4) 缩写/同义：AMP = antimicrobial peptide
        rows, t = await hit_titles(session, "AMP discovery using machine learning")
        if rows and ("peptide" in t or "antimicrobial" in t):
            ok("缩写/同义：AMP 正确理解为 antimicrobial peptide")
        else:
            bad(f"缩写召回退化：ctx=[{t[:90]}]")

    # 5) 域外过滤：量子纠错应被门槛清空（或全低分）
    rows = await r.retrieve("surface code quantum error correction threshold", top_k=6)
    if len(rows) == 0:
        ok("域外过滤：量子纠错→0 片段（门槛生效）")
    elif topscore(rows) < 0.4:
        ok(f"域外过滤：量子纠错仅 {len(rows)} 片段且 top<0.4（可接受）")
    else:
        bad(f"域外未被过滤：{len(rows)} 片段 top={topscore(rows):.2f}")


async def test_dedup() -> None:
    # 确定性单测：同题不同 DOI（预印本 vs 正式版）应合并，且 OA 信号补全（F2）。
    hdr("跨源去重（F2 同题不同 DOI 合并）")
    from app.agents.search_agent import SearchAgent
    from app.database import AsyncSessionLocal

    async with AsyncSessionLocal() as s:
        a = SearchAgent(db=s)

        async def fake_a(q, n):
            return [
                {
                    "title": "Graph Neural Networks for Drug Discovery",
                    "doi": "10.1/pre.v1",
                    "source": "openalex",
                },
                {"title": "Unique A", "doi": "10.1/a", "source": "openalex"},
            ]

        async def fake_b(q, n):
            return [
                {
                    "title": "Graph Neural Networks for Drug Discovery",
                    "doi": "10.2/final",
                    "source": "pubmed",
                    "oa_url": "http://x/pdf",
                    "oa_status": "open",
                },
                {"title": "Unique B", "doi": "10.2/b", "source": "pubmed"},
            ]

        a._search_openalex = fake_a  # type: ignore[assignment]
        a._search_pubmed = fake_b  # type: ignore[assignment]
        out = await a.run(
            {
                "query": "english seed",
                "sources": ["openalex", "pubmed"],
                "max_results": 10,
            }
        )
        rows = out["papers"]
        merged = next((r for r in rows if r["title"].startswith("Graph Neural")), {})
        if len(rows) == 3:
            ok("同题不同 DOI 合并为 1（总 3 条）")
        else:
            bad(f"去重异常：期望 3 条得 {len(rows)} 条 {[r['title'] for r in rows]}")
        if merged.get("oa_url") and merged.get("oa_status") == "open":
            ok("合并后 OA 信号从带 oa 的源补全")
        else:
            bad(f"OA 信号未补全：{merged.get('oa_url')} / {merged.get('oa_status')}")


async def test_english_extraction() -> None:
    # F1：非英文 query 应被抽成英文关键词（不含 CJK）。LLM 调用 → 失败计 SKIP。
    hdr("非英文 query 英文化（F1）")
    from app.agents.search_agent import SearchAgent
    from app.database import AsyncSessionLocal

    async with AsyncSessionLocal() as s:
        a = SearchAgent(db=s)
        try:
            kw = await a._ensure_english_query("图神经网络在药物发现中的应用")
        except Exception as e:  # noqa: BLE001
            skip(f"英文化失败（LLM 不可用？）：{e}")
            return
        if not a._has_cjk(kw) and kw.strip() and kw != "图神经网络在药物发现中的应用":
            ok(f"中文 query 转英文关键词：{kw!r}")
        else:
            bad(f"英文化未生效：{kw!r}")


async def test_search() -> None:
    # 外部检索（网络）：失败/超时计 SKIP，不计 FAIL。
    hdr("外部文献检索（网络，失败计 SKIP）")
    from app.agents.search_agent import SearchAgent
    from app.database import AsyncSessionLocal

    async with AsyncSessionLocal() as s:
        a = SearchAgent(db=s)

        # on-topic + 0 dup（不含 arXiv，避免 IP 限速拖慢/抖动）
        try:
            out = await a.run(
                {
                    "query": "CRISPR base editing efficiency",
                    "sources": ["openalex", "pubmed"],
                    "max_results": 6,
                }
            )
            rows = out["papers"]
        except Exception as e:  # noqa: BLE001
            skip(f"CRISPR 检索网络异常：{e}")
            rows = None
        if rows is not None:
            if not rows:
                skip("CRISPR 检索返回 0 条（外部源可能限速）")
            else:
                titles = [(r.get("title") or "").strip().lower() for r in rows]
                dup = len(titles) - len(set(titles))
                if dup == 0:
                    ok(f"CRISPR 检索 {len(rows)} 条且无重复标题")
                else:
                    bad(f"检索结果有 {dup} 条重复标题")
                if any("crispr" in t or "editing" in t or "cas9" in t for t in titles):
                    ok("CRISPR 检索结果 on-topic")
                else:
                    skip(
                        f"CRISPR 检索 on-topic 未命中（结果漂移）：[{titles[0][:60] if titles else ''}]"
                    )

        # 垃圾串应 0 条
        try:
            out = await a.run(
                {
                    "query": "asdfqwer zxcvbnm qwophyte",
                    "sources": ["openalex", "pubmed"],
                    "max_results": 6,
                }
            )
            if len(out["papers"]) == 0:
                ok("垃圾串 query → 0 条")
            else:
                bad(f"垃圾串返回了 {len(out['papers'])} 条")
        except Exception as e:  # noqa: BLE001
            skip(f"垃圾串检索网络异常：{e}")


async def test_config() -> None:
    hdr("配置健全性")
    from app.config import get_settings
    from app.rag.collection_names import current_chunks_collection

    s = get_settings()
    if 0.0 <= float(s.RAG_MIN_SCORE) <= 1.0:
        ok(f"RAG_MIN_SCORE 合法：{s.RAG_MIN_SCORE}")
    else:
        bad(f"RAG_MIN_SCORE 越界：{s.RAG_MIN_SCORE}")

    col = current_chunks_collection()
    try:
        from qdrant_client import AsyncQdrantClient

        client = AsyncQdrantClient(url=s.QDRANT_URL, timeout=5.0)
        try:
            info = await client.get_collection(collection_name=col)
            pts = int(getattr(info, "points_count", 0) or 0)
        finally:
            await client.close()
        if pts > 0:
            ok(f"向量库 {col} 有 {pts} 个点")
        else:
            bad(f"向量库 {col} 点数为 0（集合名错 / 未向量化？）")
    except Exception as e:  # noqa: BLE001
        skip(f"Qdrant 不可用：{e}")


async def main() -> None:
    print("==== StudyMate 召回回归套件 ====")
    await test_config()
    await test_rag()
    await test_dedup()
    await test_english_extraction()
    await test_search()
    print(f"\n════ 结果：通过 {PASS} / 失败 {FAIL} / 跳过 {SKIP} ════")


if __name__ == "__main__":
    asyncio.run(main())
    import sys

    sys.exit(1 if FAIL else 0)
