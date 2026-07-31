#!/usr/bin/env python3
"""改 owner 账号密码 / 补建账号。

背景：app.auth.seed_owner 只在 users 表为空时播种，所以改 backend/.env 里的
ADMIN_PASSWORD 对已存在的账号毫无作用 —— 之前没有任何改密路径，忘记密码就只能手改库。

用法（在 backend 容器里跑）：

    docker exec -it studymate-backend-1 python scripts/set_password.py nik
    docker exec studymate-backend-1 python scripts/set_password.py nik --password 'xxx'
    docker exec studymate-backend-1 python scripts/set_password.py nik --from-env

--from-env 用 .env 里当前的 ADMIN_PASSWORD，便于「改 .env 后同步到库」。
账号不存在时会追问是否新建。
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys

sys.path.insert(0, "/app")

from sqlalchemy import select  # noqa: E402

from app.auth import hash_password  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.database import AsyncSessionLocal  # noqa: E402
from app.models.user import User  # noqa: E402

MIN_LEN = 8


async def run(username: str, password: str, create_missing: bool) -> int:
    async with AsyncSessionLocal() as session:
        row = await session.execute(select(User).where(User.username == username))
        user = row.scalar_one_or_none()
        if user is None:
            if not create_missing:
                print(f"账号 {username} 不存在；加 --create 可新建。", file=sys.stderr)
                return 2
            session.add(User(username=username, password_hash=hash_password(password)))
            await session.commit()
            print(f"已新建账号 {username} 并设置密码。")
            return 0
        user.password_hash = hash_password(password)
        await session.commit()
        print(f"已更新 {username} 的密码。已签发的 JWT 仍然有效直到过期。")
        return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="设置 StudyMate 登录密码")
    ap.add_argument("username", nargs="?", help="用户名，缺省取 .env 的 ADMIN_USERNAME")
    ap.add_argument("--password", help="新密码（不传则交互输入）")
    ap.add_argument(
        "--from-env", action="store_true", help="用 .env 里的 ADMIN_PASSWORD"
    )
    ap.add_argument("--create", action="store_true", help="账号不存在时新建")
    args = ap.parse_args()

    s = get_settings()
    username = (args.username or s.ADMIN_USERNAME or "").strip()
    if not username:
        print("没有用户名：传参数或在 .env 配 ADMIN_USERNAME。", file=sys.stderr)
        return 2

    if args.from_env:
        password = s.ADMIN_PASSWORD or ""
        if not password:
            print(".env 里 ADMIN_PASSWORD 为空。", file=sys.stderr)
            return 2
    elif args.password:
        password = args.password
    else:
        password = getpass.getpass("新密码：")
        if password != getpass.getpass("再输一次："):
            print("两次输入不一致。", file=sys.stderr)
            return 2

    if len(password) < MIN_LEN:
        print(f"密码至少 {MIN_LEN} 位。", file=sys.stderr)
        return 2

    return asyncio.run(run(username, password, args.create))


if __name__ == "__main__":
    raise SystemExit(main())
