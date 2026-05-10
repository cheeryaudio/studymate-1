# 合并写入 .env：仅追加或替换涉及的 KEY，保留其他行。
from __future__ import annotations

from pathlib import Path


def merge_env_updates(env_path: Path, updates: dict[str, str]) -> None:
    """updates 中的每个 KEY 若在文件中存在则替换整行；否则追加到文件末尾。"""
    env_path.parent.mkdir(parents=True, exist_ok=True)
    seen_keys: set[str] = set()
    out_lines: list[str] = []

    if env_path.is_file():
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            stripped = raw.strip()
            if stripped and not stripped.startswith("#") and "=" in stripped:
                k = stripped.split("=", 1)[0].strip()
                if k in updates:
                    out_lines.append(f"{k}={updates[k]}")
                    seen_keys.add(k)
                    continue
            out_lines.append(raw)

    for k, v in updates.items():
        if k not in seen_keys:
            out_lines.append(f"{k}={v}")

    text = "\n".join(out_lines)
    if text and not text.endswith("\n"):
        text += "\n"
    env_path.write_text(text, encoding="utf-8")
