"""API 集成冒烟：真正打 HTTP 端点，验证路由/序列化/鉴权闭合。

这是本仓库第一批端到端跑过 FastAPI app 的测试。之前 `smoke_test.sh` 干类似的事，
但要求整套 docker 起着、连真库、还得手动跑；这里用内存 SQLite + ASGITransport，
CI 里一秒跑完，改坏路由立刻红。
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.asyncio


async def test_health_ok(api_client) -> None:
    r = await api_client.get("/health")
    assert r.status_code == 200
    assert r.json().get("status") in ("ok", "healthy", "up")


async def test_auth_blocks_anonymous(anon_client) -> None:
    """鉴权是外层 nginx 拆掉后唯一的门，回归了就是全站裸奔。"""
    r = await anon_client.get("/api/papers")
    assert r.status_code == 401


async def test_papers_list_empty(api_client) -> None:
    r = await api_client.get("/api/papers")
    assert r.status_code == 200
    body = r.json()
    assert isinstance(body, dict)
    assert body.get("papers") == [] or body.get("items") == []


async def test_conversation_crud_roundtrip(api_client) -> None:
    """建会话 → 列表里能看到 → 改名生效 → 删掉后消失。"""
    r = await api_client.post("/api/chat/conversations", json={"title": "集成测试会话"})
    assert r.status_code == 200, r.text
    conv_id = r.json()["conversation_id"]

    r = await api_client.get("/api/chat/conversations")
    assert r.status_code == 200
    ids = [c["id"] for c in r.json()["items"]]
    assert conv_id in ids

    r = await api_client.patch(
        f"/api/chat/conversations/{conv_id}", json={"title": "改过的标题"}
    )
    assert r.status_code == 200
    assert r.json()["title"] == "改过的标题"

    r = await api_client.delete(f"/api/chat/conversations/{conv_id}")
    assert r.status_code == 204

    r = await api_client.get("/api/chat/conversations")
    assert conv_id not in [c["id"] for c in r.json()["items"]]


async def test_messages_of_unknown_conversation_is_404_not_500(api_client) -> None:
    """错误响应规范：找不到就是 404，不能把 traceback 变成 500。"""
    r = await api_client.get("/api/chat/conversations/does-not-exist/messages")
    assert r.status_code in (404, 400), r.text
    assert "Traceback" not in r.text


async def test_topics_crud(api_client) -> None:
    r = await api_client.post("/api/topics", json={"name": "抗菌肽"})
    assert r.status_code in (200, 201), r.text
    topic_id = r.json()["id"]

    r = await api_client.get("/api/topics")
    assert r.status_code == 200
    assert topic_id in [t["id"] for t in r.json()["items"]]

    r = await api_client.delete(f"/api/topics/{topic_id}")
    assert r.status_code in (200, 204)


async def test_openapi_schema_builds(api_client) -> None:
    """FastAPI 生成 openapi 时会把所有 response_model 走一遍——
    schema 写错（比如引用了不存在的模型）在这里就会炸，而不是等线上 500。"""
    r = await api_client.get("/openapi.json")
    assert r.status_code == 200
    spec = r.json()
    assert len(spec["paths"]) > 30, "路由数量异常，可能有 router 没注册上"


async def test_unknown_route_is_404(api_client) -> None:
    r = await api_client.get("/api/definitely-not-a-route")
    assert r.status_code == 404
