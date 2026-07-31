# 节点间相似度：文献耦合 + 共被引。纯函数，无网络调用。
#
# 为什么需要它：老版本的图只有 seed↔节点 的边，画出来必然是星爆，看不出任何聚类，
# 也就谈不上"关联清晰"。Connected Papers 的可读性来自于**节点之间**的相似度边：
#   - 文献耦合(bibliographic coupling)：A 和 B 引用了同一批文献 → 它们做的是同一件事
#   - 共被引(co-citation)：同一批后续论文同时引用 A 和 B → 领域内公认它们是一类
# 这两者所需的 referenced_works 我们抓每个节点时本来就带回来了，算相似度不花任何额外 API 调用。
from __future__ import annotations

import math
from itertools import combinations


def _salton(inter: int, size_a: int, size_b: int) -> float:
    """Salton 余弦：交集 / sqrt(|A|·|B|)。比 Jaccard 更不惩罚参考文献数差异大的一对。"""
    if inter <= 0 or size_a <= 0 or size_b <= 0:
        return 0.0
    return inter / math.sqrt(size_a * size_b)


def compute_similarity_edges(
    ref_map: dict[str, list[str]],
    *,
    top_k: int = 4,
    min_score: float = 0.05,
    max_edges: int = 500,
    cocite_weight: float = 0.6,
) -> list[dict]:
    """ref_map: 节点 id -> 它引用的文献 id 列表（全集，不必在图内）。

    返回 [{source, target, type: 'similar', weight, coupling, cocitation}]，
    weight 已归一到 (0, 1]。
    """
    ids = list(ref_map.keys())
    if len(ids) < 2:
        return []

    sets: dict[str, set[str]] = {k: set(v or []) for k, v in ref_map.items()}
    node_set = set(ids)

    # --- 共被引：图内每个工作 W，看它同时引用了图内哪些节点 ---
    cocite: dict[tuple[str, str], int] = {}
    cited_in_graph: dict[str, int] = {k: 0 for k in ids}
    for w in ids:
        targets = sorted(sets[w] & node_set)
        for t in targets:
            cited_in_graph[t] += 1
        if len(targets) < 2:
            continue
        # 一篇参考文献超长的工作会把所有东西连起来，限制一下贡献范围
        for a, b in combinations(targets[:40], 2):
            cocite[(a, b)] = cocite.get((a, b), 0) + 1

    # --- 文献耦合：只对有共同参考文献的对做，用倒排表避免 O(n²·|R|) ---
    inverted: dict[str, list[str]] = {}
    for nid in ids:
        for ref in sets[nid]:
            inverted.setdefault(ref, []).append(nid)

    shared: dict[tuple[str, str], int] = {}
    for holders in inverted.values():
        if len(holders) < 2 or len(holders) > 60:
            # 被图里绝大多数节点都引用的"综述式"参考文献没有区分度，跳过
            continue
        for a, b in combinations(sorted(holders), 2):
            shared[(a, b)] = shared.get((a, b), 0) + 1

    pairs = set(shared) | set(cocite)
    scored: list[dict] = []
    for a, b in pairs:
        coupling = _salton(shared.get((a, b), 0), len(sets[a]), len(sets[b]))
        cc_raw = cocite.get((a, b), 0)
        cc = _salton(cc_raw, cited_in_graph.get(a, 0), cited_in_graph.get(b, 0))
        score = coupling + cocite_weight * cc
        if score < min_score:
            continue
        scored.append(
            {
                "source": a,
                "target": b,
                "type": "similar",
                "weight": round(min(score, 1.0), 4),
                "coupling": round(coupling, 4),
                "cocitation": cc_raw,
            }
        )

    if not scored:
        return []

    # --- 稀疏化：每个节点只保留最强的 top_k 条，否则又是一团毛线 ---
    scored.sort(key=lambda e: e["weight"], reverse=True)
    kept_per_node: dict[str, int] = {}
    out: list[dict] = []
    for e in scored:
        a, b = e["source"], e["target"]
        if kept_per_node.get(a, 0) >= top_k and kept_per_node.get(b, 0) >= top_k:
            continue
        kept_per_node[a] = kept_per_node.get(a, 0) + 1
        kept_per_node[b] = kept_per_node.get(b, 0) + 1
        out.append(e)
        if len(out) >= max_edges:
            break
    return out
