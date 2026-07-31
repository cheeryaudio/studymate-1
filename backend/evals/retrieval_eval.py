# RAG 检索质量评测台（论文级标注）。改检索/embedding/分块/融合后跑，用数字证明涨没涨。
#
# 跑法：./scripts/retrieval_eval.sh   （把本文件管道进 backend 容器用 app 内核执行）
#
# 设计：标注集内联（query → 应命中论文，用标题子串锚定到真实 paper_id，抗 id 漂移）。
# 指标全部论文级：retrieve 回的 chunk 去重成有序论文列表后算 recall@5/@10、MRR、nDCG@10、
# hit@1；负例算「假阳性率」(是否还回了片段)。输出含当前配置(rerank/min_score/hybrid)，
# 便于 A/B：换配置各跑一遍 diff。结尾打印 SNAPSHOT_JSON 供 .sh 落盘存快照。
from __future__ import annotations

import asyncio
import json
import logging
import math

logging.disable(logging.INFO)  # 静默 httpcore/httpx/asyncio 的 DEBUG/INFO 噪声

# ---- 标注集：relevant 为标题子串(小写包含即算命中该论文) ----
GOLD: list[dict] = [
    # 域内具体（单篇）
    {
        "id": "amp-amplyze",
        "kind": "specific",
        "lang": "en",
        "query": "deep learning model predicting hemolytic concentration HC50 of antimicrobial peptides",
        "relevant": ["amplyze"],
    },
    {
        "id": "transformer",
        "kind": "specific",
        "lang": "en",
        "query": "neural network architecture based solely on attention mechanism, no recurrence",
        "relevant": ["attention is all you need"],
    },
    {
        "id": "nmt-align",
        "kind": "specific",
        "lang": "en",
        "query": "neural machine translation jointly learning to align and translate",
        "relevant": ["neural machine translation by jointly learning"],
    },
    {
        "id": "entity-rel",
        "kind": "specific",
        "lang": "en",
        "query": "span-based joint entity and relation extraction with transformer pre-training",
        "relevant": ["span-based joint entity and relation extraction"],
    },
    {
        "id": "mol-rep-3d",
        "kind": "specific",
        "lang": "en",
        "query": "3D shape similarity contrastive approach to molecular representation learning",
        "relevant": ["3d-shape similarity"],
    },
    {
        "id": "protein-fold-cmp",
        "kind": "specific",
        "lang": "en",
        "query": "comparison of AlphaFold2 and ESMFold for protein folding speed and precision",
        "relevant": ["balancing speed and precision"],
    },
    {
        "id": "crispr-offtarget",
        "kind": "specific",
        "lang": "en",
        "query": "genome-wide profiling of base editor induced off-target activity",
        "relevant": ["genome-wide profiling of base-editor"],
    },
    # 跨语言（中文 query → 英文论文）
    {
        "id": "zh-amp",
        "kind": "crosslingual",
        "lang": "zh",
        "query": "预测抗菌肽溶血毒性的深度学习模型",
        "relevant": ["amplyze"],
    },
    {
        "id": "zh-transformer",
        "kind": "crosslingual",
        "lang": "zh",
        "query": "只依赖注意力机制、没有循环结构的神经网络架构",
        "relevant": ["attention is all you need"],
    },
    {
        "id": "zh-crispr",
        "kind": "crosslingual",
        "lang": "zh",
        "query": "碱基编辑器的全基因组脱靶效应检测",
        "relevant": ["genome-wide profiling of base-editor"],
    },
    {
        "id": "zh-entity",
        "kind": "crosslingual",
        "lang": "zh",
        "query": "基于片段的实体与关系联合抽取",
        "relevant": ["span-based joint entity and relation extraction"],
    },
    # 缩写
    {
        "id": "acr-amp",
        "kind": "acronym",
        "lang": "en",
        "query": "AMP activity prediction with machine learning",
        "relevant": [
            "amplyze",
            "antimicrobial peptide prediction",
            "transfer learning on protein language",
            "artificial intelligence-driven antimicrobial",
            "classifying antimicrobial",
        ],
    },
    {
        "id": "acr-rag",
        "kind": "acronym",
        "lang": "en",
        "query": "RAG evaluation benchmark and metrics",
        "relevant": [
            "ragas",
            "mirage",
            "msrs",
            "deepchecks",
            "evaluating retrieval quality",
            "evaluation of retrieval-augmented generation",
            "retrieval augmented generation evaluation",
            "unanswerability evaluation",
        ],
    },
    # 改写 / 问句
    {
        "id": "para-membrane",
        "kind": "paraphrase",
        "lang": "en",
        "query": "how do antimicrobial peptides porate or penetrate cell membranes?",
        "relevant": [
            "membrane poration",
            "concerted rolling",
            "β-barrel",
            "transmembrane and antimicrobial",
            "melp5",
        ],
    },
    {
        "id": "para-drug-llm",
        "kind": "paraphrase",
        "lang": "en",
        "query": "using large language models for drug target discovery",
        "relevant": [
            "large language models in drug target",
            "large language model agent for modular",
        ],
    },
    # 一对多（覆盖率）
    {
        "id": "multi-amp",
        "kind": "recall",
        "lang": "en",
        "query": "AI-driven antimicrobial peptide discovery and design",
        "relevant": [
            "amplyze",
            "artificial intelligence-driven antimicrobial",
            "transfer learning on protein language",
            "antimicrobial peptide prediction",
            "accelerating antimicrobial peptide",
            "generative artificial intelligence approach for peptide",
            "classifying antimicrobial",
        ],
    },
    {
        "id": "multi-rag",
        "kind": "recall",
        "lang": "en",
        "query": "evaluating retrieval augmented generation systems",
        "relevant": [
            "ragas",
            "mirage",
            "msrs",
            "deepchecks",
            "evaluating retrieval quality",
            "evaluation of retrieval-augmented generation",
            "retrieval augmented generation evaluation",
            "unanswerability evaluation",
            "corrective retrieval",
            "active retrieval",
        ],
    },
    {
        "id": "multi-gw",
        "kind": "recall",
        "lang": "en",
        "query": "gravitational wave standard sirens for cosmology",
        "relevant": [
            "gravitational-wave standard sirens",
            "forecast for cosmological",
            "joint cosmological inference",
        ],
    },
    {
        "id": "multi-protein",
        "kind": "recall",
        "lang": "en",
        "query": "protein structure prediction with artificial intelligence",
        "relevant": [
            "protein structure prediction powered by",
            "balancing speed and precision",
            "interpretable protein structure",
            "biolm-score",
        ],
    },
    # ── 新入库内容扩充（2026-06-07）──
    # 注意：仅锚定 status=vectorized 的论文。库内大量近期论文为 rejected（不在向量索引里，
    # 永远召回不到），把它们当 gold 会假性拉低指标——食品微生物/乳酸菌、GNN 分子、部分碱基
    # 编辑论文均为 rejected，故未纳入。
    # 肽表示学习 / 生成（2026-05-31 批，全部 vectorized）
    {
        "id": "peptide-rep",
        "kind": "recall",
        "lang": "en",
        "query": "deep learning representation and generation of therapeutic peptides",
        "relevant": [
            "general language model for peptide function",
            "multi-modal contrastive diffusion model for therapeutic peptide",
            "co-modeling the sequential and graphical routes for peptide",
            "color: a compositional linear operation",
            "peptrix",
        ],
    },
    {
        "id": "peptide-diffusion",
        "kind": "specific",
        "lang": "en",
        "query": "contrastive diffusion model for therapeutic peptide generation",
        "relevant": ["multi-modal contrastive diffusion model for therapeutic peptide"],
    },
    {
        "id": "zh-peptide-rep",
        "kind": "crosslingual",
        "lang": "zh",
        "query": "用于治疗性多肽表示与生成的深度学习方法",
        "relevant": [
            "general language model for peptide function",
            "multi-modal contrastive diffusion model for therapeutic peptide",
            "co-modeling the sequential and graphical routes for peptide",
        ],
    },
    # 碱基编辑（2026-05-29 批，仅取 vectorized 的 4 篇；扩充自单条 crispr-offtarget）
    {
        "id": "base-editor-multi",
        "kind": "recall",
        "lang": "en",
        "query": "CRISPR base editing toolbox, variant effects and off-target profiling",
        "relevant": [
            "expanding the crispr base editing toolbox in drosophila",
            "genome-wide profiling of base-editor",
            "side-by-side comparison of variant function",
            "harnessing nucleotide metabolism to control glycosylase",
        ],
    },
    # 负例（库里没有 → 应召回空 / 极少）
    {
        "id": "neg-quantum",
        "kind": "negative",
        "lang": "en",
        "query": "quantum cryptography BB84 quantum key distribution security proof",
        "relevant": [],
    },
    {
        "id": "neg-blockchain",
        "kind": "negative",
        "lang": "en",
        "query": "blockchain consensus proof of stake scalability sharding",
        "relevant": [],
    },
    {
        "id": "neg-rl-robot",
        "kind": "negative",
        "lang": "en",
        "query": "reinforcement learning for robotic manipulation and grasping",
        "relevant": [],
    },
    {
        "id": "zh-neg-fin",
        "kind": "negative",
        "lang": "zh",
        "query": "区块链智能合约的安全审计方法",
        "relevant": [],
    },
]

TOPK = 20  # 取前 20 chunk 去重成论文列表后算指标


def dcg(rels: list[int]) -> float:
    return sum(r / math.log2(i + 2) for i, r in enumerate(rels))


def ndcg_at(ranked_rel: list[int], n: int, n_relevant: int) -> float:
    if n_relevant <= 0:
        return 0.0
    d = dcg(ranked_rel[:n])
    ideal = dcg([1] * min(n_relevant, n))
    return d / ideal if ideal > 0 else 0.0


async def main() -> None:
    from sqlalchemy import select

    from app.config import get_settings
    from app.database import AsyncSessionLocal
    from app.models.paper import Paper
    from app.rag.retriever import Retriever

    s = get_settings()
    cfg = {
        "rerank": bool(s.RAG_USE_RERANK),
        "min_score": float(s.RAG_MIN_SCORE),
        "recall_mult": int(getattr(s, "RAG_RECALL_MULTIPLIER", 3)),
        "cap_per_paper": int(getattr(s, "RAG_MAX_CHUNKS_PER_PAPER", 0)),
        "embed_model": s.EMBED_MODEL,
    }
    print("==== RAG 检索评测台 ====")
    print(
        f"配置: rerank={cfg['rerank']} min_score={cfg['min_score']} "
        f"recall_mult={cfg['recall_mult']} cap/paper={cfg['cap_per_paper']} embed={cfg['embed_model']}"
    )

    r = Retriever()

    async def retrieve_resilient(query: str, top_k: int) -> list[dict]:
        # query 嵌入遇网关 QPM 429 时退避重试，避免把限流误记成「召回 0」。
        for attempt in range(6):
            report = await r.retrieve_report(query, top_k=top_k)
            if report.embed_ok:
                return report.chunks
            await asyncio.sleep(min(2.0 * (attempt + 1), 12.0))
        return []

    async with AsyncSessionLocal() as session:
        rows = await session.execute(select(Paper.id, Paper.title))
        papers = [(pid, (title or "").lower()) for pid, title in rows]

        def resolve(subs: list[str]) -> set[str]:
            ids: set[str] = set()
            for sub in subs:
                sl = sub.lower()
                for pid, title in papers:
                    if sl in title:
                        ids.add(pid)
            return ids

        pos_metrics: list[dict] = []
        neg_metrics: list[dict] = []
        print(
            "\n  case                  kind         r@5   r@10  mrr   ndcg  rank  found"
        )
        print("  " + "-" * 72)
        for case in GOLD:
            relevant = resolve(case["relevant"])
            chunks = await retrieve_resilient(case["query"], TOPK)
            # 去重成有序论文列表
            seen: set[str] = set()
            ranked: list[str] = []
            for c in chunks:
                pid = str(c.get("paper_id") or "")
                if pid and pid not in seen:
                    seen.add(pid)
                    ranked.append(pid)

            if case["kind"] == "negative":
                fp = 1 if chunks else 0
                neg_metrics.append({"id": case["id"], "fp": fp, "n": len(chunks)})
                print(
                    f"  {case['id']:<22}{case['kind']:<11}  返回片段={len(chunks):<3} "
                    f"{'⚠ 假阳性' if fp else '✓ 空'}"
                )
                continue

            rel_flags = [1 if pid in relevant else 0 for pid in ranked]
            n_rel = len(relevant) or 1
            first_rank = next((i + 1 for i, f in enumerate(rel_flags) if f), 0)
            r5 = sum(rel_flags[:5]) / n_rel
            r10 = sum(rel_flags[:10]) / n_rel
            rr = 1.0 / first_rank if first_rank else 0.0
            nd = ndcg_at(rel_flags, 10, len(relevant))
            pos_metrics.append(
                {
                    "id": case["id"],
                    "kind": case["kind"],
                    "r5": r5,
                    "r10": r10,
                    "rr": rr,
                    "ndcg": nd,
                    "hit1": rel_flags[:1] == [1],
                }
            )
            print(
                f"  {case['id']:<22}{case['kind']:<11}{r5:.2f}  {r10:.2f}  {rr:.2f}  "
                f"{nd:.2f}  {first_rank or '-':<4}  {sum(rel_flags)}/{len(relevant)}"
            )

        def avg(key: str) -> float:
            return (
                sum(m[key] for m in pos_metrics) / len(pos_metrics)
                if pos_metrics
                else 0.0
            )

        agg = {
            "n_pos": len(pos_metrics),
            "recall@5": round(avg("r5"), 4),
            "recall@10": round(avg("r10"), 4),
            "MRR": round(avg("rr"), 4),
            "nDCG@10": round(avg("ndcg"), 4),
            "hit@1": (
                round(sum(1 for m in pos_metrics if m["hit1"]) / len(pos_metrics), 4)
                if pos_metrics
                else 0
            ),
            "neg_fp_rate": (
                round(sum(m["fp"] for m in neg_metrics) / len(neg_metrics), 4)
                if neg_metrics
                else 0
            ),
            "n_neg": len(neg_metrics),
        }
        print(
            "\n  —— 汇总（正例 {} 条 / 负例 {} 条）——".format(
                agg["n_pos"], agg["n_neg"]
            )
        )
        print(
            f"  recall@5={agg['recall@5']}  recall@10={agg['recall@10']}  "
            f"MRR={agg['MRR']}  nDCG@10={agg['nDCG@10']}  hit@1={agg['hit@1']}"
        )
        print(f"  负例假阳性率={agg['neg_fp_rate']}（越低越好；门槛/精度信号）")
        print(
            "\nSNAPSHOT_JSON: "
            + json.dumps({"config": cfg, "agg": agg}, ensure_ascii=False)
        )


if __name__ == "__main__":
    asyncio.run(main())
