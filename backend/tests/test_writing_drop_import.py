async def test_markdown_drop_persists_content_and_empty_drop_adds_nothing(api_client):
    workspace = await api_client.post("/api/workspaces", json={"name": "Drop test"})
    workspace.raise_for_status()
    params = {"workspace_id": workspace.json()["id"]}
    imported = await api_client.post(
        "/api/documents/upload",
        data=params,
        files={
            "file": (
                "Field notes.md",
                b"# Observations\n\nPlain Markdown.",
                "text/plain",
            )
        },
    )
    assert imported.status_code == 201, imported.text
    doc_id = imported.json()["id"]
    rejected = await api_client.post(
        "/api/documents/upload",
        data=params,
        files={"file": ("Empty.md", b"", "text/plain")},
    )
    assert rejected.status_code == 400
    listing = await api_client.get("/api/documents", params=params)
    listing.raise_for_status()
    assert [(row["id"], row["title"]) for row in listing.json()["items"]] == [
        (doc_id, "Field notes")
    ]
    saved = await api_client.get(f"/api/documents/{doc_id}")
    saved.raise_for_status()
    content = saved.json()["sections"][0]["content"]
    assert "<h1>Observations</h1>" in content and "<p>Plain Markdown.</p>" in content
