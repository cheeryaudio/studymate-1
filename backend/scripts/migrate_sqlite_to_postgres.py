"""一次性 SQLite → Postgres 数据搬迁脚本。

安全设计：
- 默认 **dry-run**：只读源库（建议指向源库的副本），统计每表行数、用
  `PRAGMA foreign_key_check` 校验外键完整性、报告异常。**不写任何东西**，
  不连 Postgres，不动 app。
- `--apply` 才真正搬数据：按 FK 依赖顺序（Base.metadata.sorted_tables）把每表
  整表 select→insert 到目标 Postgres，包在一个事务里；JSON 列经类型化往返
  自动 TEXT↔jsonb。**目标库需已用 Alembic 建好 schema（upgrade head）。**

用法：
  # dry-run（默认），针对一个副本，绝不碰线上库
  python scripts/migrate_sqlite_to_postgres.py \
      --source "sqlite:////tmp/studymate.copy.db"

  # 真正搬迁（仅在 dry-run 报告确认后）
  python scripts/migrate_sqlite_to_postgres.py --apply \
      --source "sqlite:////app/storage/db/studymate.db" \
      --target "postgresql+psycopg://user:pw@host:5432/studymate"
"""

from __future__ import annotations

import argparse
import re
import sys

from sqlalchemy import create_engine, func, inspect, select, text

from app.database import Base
import app.models  # noqa: F401 — 注册全部 ORM 元数据


def _sync(url: str) -> str:
    return url.replace("sqlite+aiosqlite", "sqlite").replace(
        "postgresql+asyncpg", "postgresql+psycopg"
    )


def dry_run(source_url: str) -> int:
    """只读源库，报告行数 + FK 完整性。返回进程退出码（0 = 可迁移）。"""
    src = create_engine(_sync(source_url))
    problems = 0
    print(f"[dry-run] source = {source_url}")
    print("[dry-run] 不写入任何数据；不连接 Postgres。\n")

    expected = {t.name for t in Base.metadata.sorted_tables}
    with src.connect() as conn:
        actual = set(inspect(conn).get_table_names())

        # 表存在性
        missing = sorted(expected - actual)
        extra = sorted(actual - expected - {"alembic_version", "sqlite_sequence"})
        if missing:
            print(f"⚠ 模型中有但源库缺失的表（将为空）：{missing}")
        if extra:
            print(f"ℹ 源库有但模型未声明的表（不迁移）：{extra}")

        # 行数（按 FK 依赖顺序，便于核对）
        print("\n每表行数（迁移顺序）：")
        total = 0
        for t in Base.metadata.sorted_tables:
            if t.name not in actual:
                print(f"  {t.name:28s}  (源库无此表)")
                continue
            n = conn.execute(select(func.count()).select_from(t)).scalar() or 0
            total += n
            print(f"  {t.name:28s}  {n:>8d}")
        print(f"  {'—— 合计 ——':28s}  {total:>8d}")

        # 外键完整性（SQLite 原生检查，列出所有孤儿引用）
        print("\n外键完整性检查（PRAGMA foreign_key_check）：")
        is_sqlite = src.dialect.name == "sqlite"
        if is_sqlite:
            viol = conn.execute(text("PRAGMA foreign_key_check")).fetchall()
            if viol:
                problems += len(viol)
                print(
                    f"  ✗ 发现 {len(viol)} 处外键违例（迁到 Postgres 会因约束失败）："
                )
                for row in viol[:50]:
                    # (table, rowid, parent, fkid)
                    print(f"    - 表 {row[0]} rowid={row[1]} 指向缺失的 {row[2]}")
                if len(viol) > 50:
                    print(f"    …… 其余 {len(viol) - 50} 处省略")
            else:
                print("  ✓ 无外键违例，数据可安全迁移。")
        else:
            print("  (源库非 SQLite，跳过 PRAGMA 检查)")

    src.dispose()
    print(
        f"\n[dry-run] 结论：{'存在问题，需先修复' if problems else '通过，可执行 --apply'}（problems={problems}）"
    )
    return 1 if problems else 0


def clean_orphans(source_url: str, do_apply: bool = False) -> int:
    """删除外键孤儿行（父记录已不存在的子行）。

    - 默认只列出「将删除哪些行」，不写入。
    - do_apply=True 才真正按 rowid 删除，并循环复查直到 0 处违例。
    建议只对**副本**执行，确认后再决定是否对线上库执行同样清理。
    """
    eng = create_engine(_sync(source_url))
    if eng.dialect.name != "sqlite":
        print("clean-orphans 仅支持 SQLite 源库。")
        eng.dispose()
        return 1

    def _collect(conn):
        from collections import defaultdict

        rows = conn.execute(text("PRAGMA foreign_key_check")).fetchall()
        # 同一行可能违反多个外键 → 用 set 去重 rowid，按「不同的行」统计
        by_table: dict[str, set] = defaultdict(set)
        for r in rows:  # (table, rowid, parent, fkid)
            by_table[r[0]].add(r[1])
        return rows, by_table

    def _delete_loop(conn):
        """按 rowid 循环删孤儿，直到无违例。返回 (每表删除数, 总数, 剩余违例数)。
        循环是必要的：删一阶孤儿可能让其子行变成新孤儿（二阶级联）。"""
        from collections import Counter

        per_table: Counter = Counter()
        for _ in range(8):
            _, bt = _collect(conn)
            if not bt:
                break
            for tbl, rowids in bt.items():
                ids = ",".join(str(i) for i in rowids)
                conn.execute(text(f"DELETE FROM {tbl} WHERE rowid IN ({ids})"))
                per_table[tbl] += len(rowids)
        leftover, _ = _collect(conn)
        return per_table, sum(per_table.values()), len(leftover)

    print(
        f"[clean-orphans] source = {source_url}  mode = {'APPLY' if do_apply else 'dry-run'}"
    )
    with eng.connect() as conn:
        rows, _ = _collect(conn)
        if not rows:
            print("  ✓ 无孤儿行，无需清理。")
            eng.dispose()
            return 0
        # 连接已 autobegin 事务：模拟整套级联删除拿到真实总数，再决定提交或回滚
        per_table, total, leftover = _delete_loop(conn)
        print(f"  将删除 {total} 行孤儿数据（含级联）：")
        for tbl, n in per_table.most_common():
            print(f"    {tbl:24s}  {n} 行")
        if do_apply:
            conn.commit()
            print(f"  ✅ 已删除 {total} 行。复查剩余违例：{leftover}")
        else:
            conn.rollback()
            print(
                f"\n  [dry-run] 已回滚，未改动任何数据（剩余违例复查 = {leftover}）。"
                f"\n  加 --apply 才真正删除（建议只对副本，确认后再对线上库执行）。"
            )
    eng.dispose()
    return 0 if leftover == 0 else 1


def _strip_nul(v):
    """递归去掉字符串里的 NUL(0x00)。SQLite 容忍 NUL，Postgres 的 text/jsonb 不允许。"""
    if isinstance(v, str):
        return v.replace("\x00", "")
    if isinstance(v, dict):
        return {k: _strip_nul(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_strip_nul(x) for x in v]
    return v


def apply(source_url: str, target_url: str) -> int:
    """真正搬迁。目标 schema 须已 alembic upgrade head。"""
    src = create_engine(_sync(source_url))
    dst = create_engine(_sync(target_url))
    _masked = re.sub(r"://([^:]+):[^@]*@", r"://\1:****@", target_url)
    print(f"[apply] {source_url}  ->  {_masked}")
    copied = 0
    nul_hits = 0
    with src.connect() as sconn, dst.begin() as dconn:
        for t in Base.metadata.sorted_tables:  # FK 依赖顺序
            rows = []
            for r in sconn.execute(select(t)).mappings():
                clean = {k: _strip_nul(v) for k, v in dict(r).items()}
                if clean != dict(r):
                    nul_hits += 1
                rows.append(clean)
            if not rows:
                print(f"  {t.name:28s}  0 (skip)")
                continue
            dconn.execute(t.insert(), rows)
            copied += len(rows)
            print(f"  {t.name:28s}  {len(rows):>8d}")
    src.dispose()
    dst.dispose()
    print(
        f"[apply] 完成，共搬迁 {copied} 行（清理 NUL 字节的行数：{nul_hits}）。请校验后再切 DATABASE_URL。"
    )
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="SQLite → Postgres 搬迁（默认 dry-run）")
    ap.add_argument(
        "--source", required=True, help="源 SQLite URL（dry-run 建议用副本）"
    )
    ap.add_argument("--target", help="目标 Postgres URL（--apply 时必填）")
    ap.add_argument(
        "--apply", action="store_true", help="真正写入/删除（默认仅 dry-run）"
    )
    ap.add_argument(
        "--clean-orphans",
        action="store_true",
        help="清理外键孤儿行（配 --apply 才真删）",
    )
    args = ap.parse_args()

    if args.clean_orphans:
        return clean_orphans(args.source, do_apply=args.apply)
    if not args.apply:
        return dry_run(args.source)
    if not args.target:
        ap.error("--apply 需要 --target")
    return apply(args.source, args.target)


if __name__ == "__main__":
    sys.exit(main())
