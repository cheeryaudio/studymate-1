#!/usr/bin/env python3
"""删掉「函数体内逐行插空行」留下的排版腐化。

背景：几个文件（main.py / schemas/config.py / api/config_api.py）里 40% 以上的行是空行——
是历史上模型逐行改写留下的残渣。black 不管这个（它只压 >2 的连续空行），所以要单独一遍。

安全性：空行在 Python 里无语义，**但多行字符串里的空行有**（本仓库有大量 prompt 长字符串）。
所以：① 用 tokenize 标出所有字符串 token 覆盖的行，绝不碰；② 改完对比改前改后的
`ast.dump()`，不一致就直接放弃该文件。跑完再过一遍 black。

用法：python scripts/dev/decompress_blanklines.py app/main.py [...]
"""

from __future__ import annotations

import ast
import io
import sys
import tokenize
from pathlib import Path

#: 这些开头的行前面允许保留空行（视觉分组有意义）
KEEP_BEFORE = (
    "#",
    "def ",
    "async def ",
    "class ",
    "@",
    "else",
    "elif",
    "except",
    "finally",
    "return",
    '"""',
    "'''",
)


def _string_lines(src: str) -> set[int]:
    """所有字符串字面量覆盖到的行号（1-based），含多行字符串内部。"""
    covered: set[int] = set()
    try:
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if tok.type in (tokenize.STRING, getattr(tokenize, "FSTRING_MIDDLE", -1)):
                covered.update(range(tok.start[0], tok.end[0] + 1))
    except tokenize.TokenError:
        # 词法都过不了的文件不该动
        return set(range(1, src.count("\n") + 2))
    return covered


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def squeeze(src: str) -> str:
    lines = src.splitlines(keepends=True)
    protected = _string_lines(src)
    out: list[str] = []

    for i, line in enumerate(lines, start=1):
        if line.strip() or i in protected:
            out.append(line)
            continue

        # 往前找最近的非空行，往后找最近的非空行
        prev = next(
            (lines[j] for j in range(i - 2, -1, -1) if lines[j].strip()),
            None,
        )
        nxt = next(
            (lines[j] for j in range(i, len(lines)) if lines[j].strip()),
            None,
        )
        if prev is None or nxt is None:
            out.append(line)
            continue

        # 只压缩「函数/类体内部、两侧都是普通语句」的空行
        if _indent(prev) < 4 or _indent(nxt) < 4:
            out.append(line)
            continue
        if nxt.lstrip().startswith(KEEP_BEFORE):
            out.append(line)
            continue
        if prev.rstrip().endswith((":", "(", "[", "{", ",", "\\")):
            out.append(line)
            continue
        # 缩进变浅 = 一个块刚结束，留个空行更好读
        if _indent(nxt) < _indent(prev):
            out.append(line)
            continue
        continue  # 丢掉这一行空行

    return "".join(out)


def process(path: Path) -> tuple[bool, str]:
    src = path.read_text(encoding="utf-8")
    try:
        before = ast.dump(ast.parse(src))
    except SyntaxError as e:
        return False, f"跳过（本来就语法错误）：{e}"

    new = squeeze(src)
    if new == src:
        return False, "无变化"

    try:
        after = ast.dump(ast.parse(new))
    except SyntaxError as e:
        return False, f"放弃（改后语法错误）：{e}"
    if before != after:
        return False, "放弃（AST 不一致，说明动到了语义）"

    removed = src.count("\n") - new.count("\n")
    path.write_text(new, encoding="utf-8")
    return True, f"删掉 {removed} 行空行"


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    changed = 0
    for arg in argv:
        p = Path(arg)
        ok, msg = process(p)
        changed += ok
        print(f"{'✓' if ok else '·'} {p}: {msg}")
    print(f"\n共修改 {changed} 个文件。记得再跑一次 black。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
