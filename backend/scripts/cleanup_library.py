#!/usr/bin/env python3
"""体检 + 清理文献库里的重复论文与测试残留主题。

为什么需要：判重的「已入库」判据不含 rejected（见 app/rag/paper_identity
.DEDUP_LIBRARY_STATUSES 的注释），所以被判不相关的论文可以再入库一次，前端就出现
两条一模一样的记录。判重逻辑已在入库路径修好，但库里已有的重复要单独收拾。

默认 **dry-run 只打报告，什么都不改**。确认后再加 --apply。

    docker exec studymate-backend-1 python scripts/cleanup_library.py
    docker exec studymate-backend-1 python scripts/cleanup_library.py --apply
    docker exec studymate-backend-1 python scripts/cleanup_library.py --apply --topics-only

合并规则：同一 identity（DOI / arXiv id / 归一化标题）的多条记录里，保留「进度最靠前」
的一条（vectorized > pending_vectorize > ... > found > rejected），其余走
app.utils.paper_delete.hard_delete_paper（跟前端删除按钮同一条路径，连带清本地目录与
Qdrant 向量）。带 local_path 的优先于不带的，避免把已下载的 PDF 记录丢掉。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections import defaultdict

sys.path.insert(0, "/app")

from sqlalchemy import select  # noqa: E402

from app.database import AsyncSessionLocal  # noqa: E402
from app.models.paper import Paper, PaperStatus  # noqa: E402
from app.models.topic import Topic  # noqa: E402
from app.rag.paper_identity import paper_identity_keys  # noqa: E402
from app.utils.paper_delete import hard_delete_paper  # noqa: E402

#: 进度序：数字越大越该保留
STATUS_RANK = {
    PaperStatus.vectorized: 90,
    PaperStatus.pending_vectorize: 80,
    PaperStatus.preprocessing: 70,
    PaperStatus.pending_review: 60,
    PaperStatus.analyzing: 50,
    PaperStatus.downloaded: 40,
    PaperStatus.downloading: 30,
    PaperStatus.found: 20,
    PaperStatus.rejected: 10,
}

#: 明显是注入/越权测试留下的主题名特征
SUSPICIOUS_TOPIC_MARKERS = (
    "delete from",
    "drop table",
    "insert into",
    "update ",
    ";--",
    "; --",
    "' or ",
    "<script",
)


def _rank(p: Paper) -> tuple[int, int, str]:
    has_file = 1 if (p.local_path or "").strip() else 0
    return (STATUS_RANK.get(p.status, 0), has_file, p.id)


async def find_duplicate_groups(session) -> list[list[Paper]]:
    rows = await session.execute(select(Paper))
    papers = list(rows.scalars().all())

    by_key: dict[str, list[Paper]] = defaultdict(list)
    for p in papers:
        for k in paper_identity_keys(p):
            by_key[k].append(p)

    # 同一篇可能通过多个 key 聚到多个桶，用并查集式合并成不重叠的组
    seen: set[str] = set()
    groups: list[list[Paper]] = []
    for bucket in by_key.values():
        if len(bucket) < 2:
            continue
        ids = {p.id for p in bucket}
        if ids & seen:
            for g in groups:
                if {p.id for p in g} & ids:
                    known = {p.id for p in g}
                    g.extend(p for p in bucket if p.id not in known)
                    break
        else:
            groups.append(list(bucket))
        seen |= ids
    return [g for g in groups if len(g) > 1]


async def run(apply: bool, papers_only: bool, topics_only: bool) -> int:
    async with AsyncSessionLocal() as session:
        changed = 0

        if not topics_only:
            groups = await find_duplicate_groups(session)
            print(f"重复论文组：{len(groups)}")
            for g in groups:
                g.sort(key=_rank, reverse=True)
                keep, drop = g[0], g[1:]
                print(f"\n  保留 {keep.id} [{keep.status.value}] {keep.title[:70]}")
                for d in drop:
                    print(f"  丢弃 {d.id} [{d.status.value}] {d.title[:70]}")
                    if apply:
                        out = await hard_delete_paper(session, d.id)
                        if out.get("ok"):
                            changed += 1
                        else:
                            print(f"    ! 删除失败：{out}")

        if not papers_only:
            rows = await session.execute(select(Topic))
            bad = [
                t
                for t in rows.scalars().all()
                if any(m in (t.name or "").lower() for m in SUSPICIOUS_TOPIC_MARKERS)
            ]
            print(f"\n可疑测试主题：{len(bad)}")
            for t in bad:
                print(f"  {t.id}  {t.name!r}")
                if apply:
                    await session.delete(t)
                    changed += 1

        if apply and changed:
            await session.commit()
            print(f"\n已提交 {changed} 处改动。")
        elif apply:
            print("\n没有需要改的。")
        else:
            print("\n（dry-run，未改任何数据；加 --apply 才真的动库）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="文献库重复/垃圾数据体检与清理")
    ap.add_argument("--apply", action="store_true", help="真的写库（默认只报告）")
    ap.add_argument("--papers-only", action="store_true", help="只处理重复论文")
    ap.add_argument("--topics-only", action="store_true", help="只处理可疑主题")
    args = ap.parse_args()
    return asyncio.run(run(args.apply, args.papers_only, args.topics_only))


if __name__ == "__main__":
    raise SystemExit(main())
