import asyncio
from dataclasses import replace
import json

import pytest

from agentic.database import Database
from agentic.domain import BadInput, EmbeddingFailure, MemoryConflict, MissingDocument, MissingMemory, StorageFailure
from agentic.mcp import call_tool

pytestmark = pytest.mark.integration


def doc(source="a.md", content="共同资料 first\r\nsecond", title="Readme", **extra):
    return dict(source=source, title=title, content=content, **extra)


def mem(key="preferences/language", content="共同资料 中文回答", revision=0, **extra):
    return dict(key=key, title="Language", content=content, kind="preference", source="user", expectedRevision=revision, **extra)


async def test_document_lifecycle_global_reads_search_paging_and_rollback(services, embeddings):
    a = await call_tool(services, "kb_upsert_document", doc(namespace="alpha"))
    b = await call_tool(services, "kb_upsert_document", doc("b.md", namespace="beta"))
    assert not a["unchanged"] and a["chunks"] == 1
    same = await call_tool(services, "kb_upsert_document", doc(namespace="alpha"))
    assert same == dict(a, unchanged=True)
    assert embeddings.calls == 2
    read = await call_tool(services, "kb_read_document", {"documentId": str(b["documentId"])})
    assert read["content"] == "共同资料 first\nsecond"
    assert read["startLine"] == 1 and read["endLine"] == read["totalLines"] == 2
    result = await call_tool(services, "kb_search", {"query": "共同资料"})
    assert {hit["namespace"] for hit in result["hits"]} == {"alpha", "beta"}
    assert all(hit["score"] > 0.99 for hit in result["hits"])
    p1 = await call_tool(services, "kb_list_documents", {"limit": 1})
    p2 = await call_tool(services, "kb_list_documents", {"limit": 1, "offset": 1})
    assert p1["items"][0]["id"] != p2["items"][0]["id"]
    replacement = await call_tool(services, "kb_upsert_document", doc("b.md", "updated"))
    assert replacement["documentId"] == b["documentId"]
    assert (await services.get_document("beta", str(b["documentId"])))["content"] == "updated"
    embeddings.fail = True
    before = embeddings.calls
    keyword = await call_tool(services, "kb_search", {"query": "共同资料", "mode": "keyword"})
    assert [hit["documentId"] for hit in keyword["hits"]] == [a["documentId"]]
    assert embeddings.calls == before
    with pytest.raises(EmbeddingFailure):
        await call_tool(services, "kb_upsert_document", doc("a.md", "bad replacement", namespace="alpha"))
    assert (await services.get_document("alpha", str(a["documentId"])))["content"] == "共同资料 first\nsecond"
    with pytest.raises(MissingDocument):
        await services.delete_document("wrong", str(a["documentId"]))
    await services.delete_document(None, str(a["documentId"]))
    assert not await services.store.rows("SELECT id FROM tuai.rag_chunk WHERE document_id=%s", (a["documentId"],))
    with pytest.raises(MissingDocument):
        await services.get_document(None, str(a["documentId"]))


async def test_library_browse_markdown_literal_query_counts_resolve_and_recent(services):
    for source in ("docs/z.MD", "README.md", "b.markdown", "code.py"):
        await services.upsert_document(doc(source, "literal %_ 中文"), "alpha")
    await services.upsert_document(doc("other.md", "other"), "beta")
    namespaces = await services.store.namespaces()
    assert namespaces[0] == {"namespace": "alpha", "documents": 4, "markdownDocuments": 3}
    page = await services.browse("alpha", " %_ ", 2, 0)
    assert page["total"] == 3
    assert page["items"][0]["source"] == "README.md"
    assert len(page["items"]) == 2
    assert (await services.browse("alpha", "does-not-exist", 20, 0))["total"] == 0
    resolved = await services.resolve("alpha", "docs/z.MD")
    assert resolved["source"] == "docs/z.MD"
    assert len(await services.store.recent_documents(None, 3)) == 3
    hits = await services.search_documents(None, "%_", "keyword")
    assert len(hits["hits"]) == 4
    assert not (await services.search_documents(None, "%not-wildcard", "keyword"))["hits"]


async def test_memory_lifecycle_cas_revision_monotonicity_and_keyword_offline(services, embeddings):
    first = await call_tool(services, "memory_upsert", mem(namespace="memory-only"))
    revision = first["summary"]["revision"]
    assert revision > 0
    assert (await call_tool(services, "memory_read", {"key": mem()["key"]})) == first
    assert (await call_tool(services, "memory_list", {"kind": "preference"}))["items"] == [first["summary"]]
    groups = (await call_tool(services, "kb_list_namespaces", {}))["items"]
    assert groups == [{"namespace": "memory-only", "documents": 0, "hasMemories": True}]
    hits = (await call_tool(services, "memory_search", {"query": "中文"}))["hits"]
    assert hits[0]["memory"] == first and hits[0]["score"] > 0.99
    with pytest.raises(MemoryConflict):
        await call_tool(services, "memory_upsert", mem(content="wrong", revision=0))
    updated = await call_tool(services, "memory_upsert", mem(content="updated 中文", revision=revision))
    latest = updated["summary"]["revision"]
    assert latest > revision and updated["summary"]["namespace"] == "memory-only"
    embeddings.fail = True
    calls = embeddings.calls
    recalled = (await call_tool(services, "memory_search", {"query": "中文", "mode": "keyword"}))["hits"]
    assert recalled[0]["score"] is None and recalled[0]["memory"]["content"] == "updated 中文"
    assert embeddings.calls == calls
    with pytest.raises(MemoryConflict):
        await call_tool(services, "memory_delete", {"key": mem()["key"], "expectedRevision": revision})
    await call_tool(services, "memory_delete", {"key": mem()["key"], "expectedRevision": latest})
    with pytest.raises(MissingMemory):
        await services.read_memory(None, mem()["key"])
    embeddings.fail = False
    recreated = await call_tool(services, "memory_upsert", mem(namespace="memory-only"))
    assert recreated["summary"]["revision"] > latest


async def test_ambiguous_legacy_identities_fail_before_effects(services, embeddings):
    for scope in ("alpha", "beta"):
        await services.upsert_document(doc("shared.md"), scope)
        await services.upsert_memory(mem("shared"), scope)
    calls = embeddings.calls
    with pytest.raises(BadInput, match="Ambiguous document"):
        await services.upsert_document(doc("shared.md", "wrong"), None)
    for name, args in (("memory_read", {"key": "shared"}),
                       ("memory_upsert", mem("shared")),
                       ("memory_delete", {"key": "shared", "expectedRevision": 1})):
        with pytest.raises(BadInput, match="Ambiguous memory"):
            await call_tool(services, name, args)
    assert embeddings.calls == calls
    assert (await services.read_memory("alpha", "shared"))["content"] == mem()["content"]


async def test_concurrent_memory_update_only_one_wins_and_old_revision_cannot_delete(services):
    first = await services.upsert_memory(mem(), "alpha")
    revision = first["summary"]["revision"]
    results = await asyncio.gather(*(services.upsert_memory(mem(content=f"version {i}", revision=revision), "alpha")
                                     for i in range(5)), return_exceptions=True)
    assert sum(isinstance(value, dict) for value in results) == 1
    assert sum(isinstance(value, MemoryConflict) for value in results) == 4
    with pytest.raises(MemoryConflict):
        await services.delete_memory("alpha", mem()["key"], revision)


async def test_chunk_failure_rolls_back_document_and_chunks(services):
    original = await services.upsert_document(doc(), "alpha")
    args = dict(doc(content="replacement"), namespace="alpha", metadata={})
    from agentic.domain import TextChunk
    with pytest.raises(StorageFailure):
        await services.store.replace_document(args, "x" * 64, "test-model", "y" * 64,
                                               [TextChunk(0, "replacement", 1, 1)], [[1, 2]])
    saved = await services.get_document("alpha", str(original["documentId"]))
    assert saved["content"] == "共同资料 first\nsecond"
    hits = await services.search_documents("alpha", "共同资料", "keyword")
    assert hits["hits"][0]["content"] == "共同资料 first\nsecond"


async def test_migration_is_idempotent_adopts_legacy_and_rejects_dimension_drift(database):
    await database.migrate()
    async with database.connection() as conn:
        await conn.execute("DELETE FROM tuai.agentic_schema_history")
        await conn.execute("""CREATE TABLE tuai.flyway_schema_history
            (installed_rank integer PRIMARY KEY, version varchar, success boolean)""")
        await conn.execute("INSERT INTO tuai.flyway_schema_history VALUES (1,'1',true),(2,'2',true)")
    await database.migrate()
    async with database.connection() as conn:
        rows = await (await conn.execute("SELECT adopted FROM tuai.agentic_schema_history")).fetchall()
    assert len(rows) == 2 and all(row["adopted"] for row in rows)
    wrong = Database(replace(database.config, dimensions=4, migrate=False))
    with pytest.raises(RuntimeError, match="EMBEDDING_DIMENSIONS"):
        await wrong.open()
    await wrong.close()
    async with database.connection() as conn:
        await conn.execute("UPDATE tuai.agentic_schema_history SET checksum='tampered' WHERE version=1")
    with pytest.raises(RuntimeError, match="checksum"):
        await database.migrate()


async def test_real_mcp_http_all_tools_and_browser_endpoints(client):
    async def rpc(name, args):
        response = await client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                      "params": {"name": name, "arguments": args}})
        assert response.status_code == 200
        value = response.json()["result"]
        assert not value["isError"], value
        return json.loads(value["content"][0]["text"])
    created = await rpc("kb_upsert_document", doc())
    assert (await rpc("kb_search", {"query": "共同资料"}))["hits"]
    assert (await rpc("kb_list_documents", {}))["items"]
    assert (await rpc("kb_read_document", {"documentId": created["documentId"]}))["totalLines"] == 2
    remembered = await rpc("memory_upsert", mem())
    assert (await rpc("memory_search", {"query": "中文"}))["hits"]
    assert (await rpc("memory_list", {}))["items"]
    assert (await rpc("memory_read", {"key": mem()["key"]}))["content"]
    assert (await rpc("kb_list_namespaces", {}))["items"]
    for path in ("/api/namespaces", "/api/search/namespaces", "/api/search", "/api/search?q=共同资料",
                 "/api/search?q=中文&type=memories&mode=keyword", "/api/documents?namespace=default",
                 "/api/documents/resolve?namespace=default&source=a.md",
                 "/api/documents/" + created["documentId"] + "?namespace=default"):
        response = await client.get(path)
        assert response.status_code == 200, response.text
    await rpc("memory_delete", {"key": mem()["key"], "expectedRevision": remembered["summary"]["revision"]})
    await rpc("kb_delete_document", {"documentId": created["documentId"]})


async def test_read_line_limits_and_truncation(services):
    created = await services.upsert_document(doc(content="😀" * 11000 + "\nsecond"), "alpha")
    value = await services.read_lines(None, str(created["documentId"]), 1, 200)
    assert value["truncated"] and value["content"] == "😀" * 10000
    for start, end in ((0, 1), (3, 4), (1, 201), (2, 1)):
        with pytest.raises(BadInput):
            await services.read_lines(None, str(created["documentId"]), start, end)
