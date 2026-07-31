"""分层约束测试：把「依赖方向」变成 CI 能拦住的东西。

改造前 agent 层有 16 处 `from app.api.xxx import _private_fn`——领域逻辑住在
HTTP 处理函数里，agent 反向依赖交付层。这类腐化没有任何工具会报警，只会越积越多。

这里钉两条：
1. `app/services/**` 绝对不许 import `app.api`（服务层是最底层，硬约束）。
2. `app/agents/**` 对 `app.api` 的依赖只能减少，不能增加（存量列白名单，
   每搬走一个就把白名单改小——白名单为空时把这条改成硬约束）。
"""

from __future__ import annotations

import ast
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "app"

#: agents 层残留的反向依赖。搬一个删一行，别往里加。
KNOWN_AGENT_API_IMPORTS = {
    "app.api.papers",
    "app.api.tasks",
    "app.api.translate",
}


def _imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            out.add(node.module)
        elif isinstance(node, ast.Import):
            out.update(a.name for a in node.names)
    return out


def _api_imports_in(subdir: str) -> dict[str, set[str]]:
    hits: dict[str, set[str]] = {}
    for py in (APP / subdir).rglob("*.py"):
        mods = {m for m in _imported_modules(py) if m.startswith("app.api")}
        if mods:
            hits[str(py.relative_to(APP.parent))] = mods
    return hits


def test_services_never_import_api() -> None:
    """服务层是领域层，import HTTP 层就是把依赖倒过来了。"""
    hits = _api_imports_in("services")
    assert hits == {}, f"service 层不许依赖 app.api：{hits}"


def test_agent_api_dependencies_do_not_grow() -> None:
    hits = _api_imports_in("agents")
    modules = {m for mods in hits.values() for m in mods}
    new = modules - KNOWN_AGENT_API_IMPORTS
    assert not new, (
        f"agent 层新增了对 HTTP 层的反向依赖：{sorted(new)}。"
        "请把逻辑放进 app/services/ 而不是 app/api/。"
    )


def test_known_list_is_not_stale() -> None:
    """搬完了却忘记更新白名单，也应该报出来——否则它会一直假装还有债。"""
    hits = _api_imports_in("agents")
    modules = {m for mods in hits.values() for m in mods}
    stale = KNOWN_AGENT_API_IMPORTS - modules
    assert (
        not stale
    ), f"这些反向依赖已经消失，请从 KNOWN_AGENT_API_IMPORTS 删掉：{sorted(stale)}"


def test_models_do_not_import_api_or_services() -> None:
    """模型层必须是最底层。"""
    bad: dict[str, set[str]] = {}
    for py in (APP / "models").rglob("*.py"):
        mods = {
            m
            for m in _imported_modules(py)
            if m.startswith(("app.api", "app.services", "app.agents"))
        }
        if mods:
            bad[py.name] = mods
    assert bad == {}, f"模型层不该依赖上层：{bad}"
