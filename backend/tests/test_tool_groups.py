"""工具分组 / 渐进披露的约束测试。

这些断言存在的意义：新增一个工具却忘了归组时，CI 立刻红，而不是等到某天
发现"schema 又变回 15k token 了"或者"agent 说找不到那个工具"。
"""

from __future__ import annotations

import json

import pytest

from app.agents.agent_executor import TOOL_SPECS
from app.agents.tool_groups import (
    BASE_TOOLS,
    LOAD_TOOLSET_NAME,
    TOOL_GROUPS,
    build_tools_schema,
    group_of,
    preload_groups,
    resolve_requested_groups,
    verify_tool_groups,
)


def _static_specs() -> list[dict]:
    return [t for t in TOOL_SPECS if not str(t.get("name", "")).startswith("mcp__")]


def test_every_declared_tool_is_grouped() -> None:
    """每个工具要么是基础工具，要么恰好属于一个组。"""
    drift = verify_tool_groups(_static_specs())
    assert drift["ungrouped"] == [], f"这些工具没归组：{drift['ungrouped']}"
    assert (
        drift["grouped_but_undeclared"] == []
    ), f"分组里有 TOOL_SPECS 中不存在的工具：{drift['grouped_but_undeclared']}"


def test_no_tool_in_two_groups() -> None:
    seen: dict[str, str] = {}
    for g in TOOL_GROUPS:
        for name in g.tools:
            assert name not in seen, f"{name} 同时属于 {seen[name]} 和 {g.group_id}"
            seen[name] = g.group_id
    assert not (set(seen) & BASE_TOOLS), "基础工具不应再出现在某个组里"


def test_group_ids_unique() -> None:
    ids = [g.group_id for g in TOOL_GROUPS]
    assert len(ids) == len(set(ids))


def _schema_chars(schema: list[dict]) -> int:
    return len(json.dumps(schema, ensure_ascii=False))


def test_progressive_schema_is_much_smaller_than_full() -> None:
    """渐进披露的基础集必须显著小于全量——这是这套机制唯一的存在理由。"""
    full = build_tools_schema(_static_specs(), set(), progressive=False)
    base = build_tools_schema(_static_specs(), set(), progressive=True)
    assert (
        _schema_chars(base) < _schema_chars(full) * 0.35
    ), f"基础集 {_schema_chars(base)} 字符 vs 全量 {_schema_chars(full)}，省得不够多"
    names = {t["function"]["name"] for t in base}
    assert (
        LOAD_TOOLSET_NAME in names
    ), "基础集必须带 load_toolset，否则其余工具永远拿不到"
    assert names - {LOAD_TOOLSET_NAME} == set(BASE_TOOLS)


def test_loading_a_group_exposes_its_tools() -> None:
    specs = _static_specs()
    before = {t["function"]["name"] for t in build_tools_schema(specs, set())}
    after = {t["function"]["name"] for t in build_tools_schema(specs, {"translate"})}
    assert "translate_full_paper" not in before
    assert "translate_full_paper" in after
    assert set(BASE_TOOLS) <= after, "加载组不应挤掉基础工具"


def test_full_mode_matches_legacy_behaviour() -> None:
    specs = _static_specs()
    full = build_tools_schema(specs, set(), progressive=False)
    assert {t["function"]["name"] for t in full} == {t["name"] for t in specs}
    assert LOAD_TOOLSET_NAME not in {t["function"]["name"] for t in full}


@pytest.mark.parametrize(
    "message,expected",
    [
        ("帮我把这篇论文翻译成中文", "translate"),
        ("这批 PDF 下载完了吗", "acquire"),
        ("抽一下知识图谱里的实体", "graph"),
        ("给我的库做个主题聚类", "topics"),
    ],
)
def test_preload_hits_obvious_intent(message: str, expected: str) -> None:
    assert expected in preload_groups(message)


def test_preload_bails_out_when_too_broad() -> None:
    """关键词命中过多说明匹配没有信息量，应放弃预加载而不是全部塞进去。"""
    noisy = "翻译 下载 图谱 主题 配置 综述 任务"
    assert preload_groups(noisy) == set()


def test_resolve_requested_groups_tolerates_sloppy_input() -> None:
    specs = _static_specs()
    ok, bad = resolve_requested_groups("translate，graph, nope", specs)
    assert ok == {"translate", "graph"}
    assert bad == ["nope"]
    ok2, _ = resolve_requested_groups(["write"], specs)
    assert ok2 == {"write"}
    assert resolve_requested_groups(None, specs) == (set(), [])


def test_group_of_semantics() -> None:
    assert group_of("query_library_rag") is None  # 基础工具无需加载
    assert group_of("translate_full_paper") == "translate"
    assert group_of("mcp__foo__bar") == "mcp"
    assert group_of("no_such_tool") is None or group_of("no_such_tool") == "mcp"
