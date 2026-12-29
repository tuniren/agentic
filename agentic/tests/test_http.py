from dataclasses import replace
from unittest.mock import AsyncMock
import httpx
import pytest
from agentic.app import create_app
from agentic.services import Services
from agentic.identity import User


@pytest.fixture
def app(config, embeddings):
    store = AsyncMock()
    store.db.healthy.return_value = True
    services = Services(store, embeddings, config)
    services.auth.resolve = AsyncMock(side_effect=lambda h: User('00000000-0000-0000-0000-000000000001', 'test')
                                      if h.get('authorization') == 'Basic dGVzdDp0ZXN0' else None)
    return create_app(replace(config, api_key="test-token"), services)


@pytest.fixture
async def http(app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                 headers={"Authorization": "Basic dGVzdDp0ZXN0", "Accept": "application/json, text/event-stream"}) as client:
        yield client


async def test_auth_public_health_and_hidden_docs(http):
    assert (await http.get("/health", headers={"Authorization": ""})).json() == {"status": "UP"}
    assert (await http.get("/api/search", headers={"Authorization": ""})).status_code == 401
    for path in ("/docs", "/openapi.json", "/api/v1/rag/documents"):
        assert (await http.get(path)).status_code == 404
    assert (await http.get("/mcp")).status_code == 405


async def test_mcp_transport_validation(http):
    assert (await http.post("/mcp", content="x", headers={"Origin": "https://other.test"})).status_code == 403
    assert (await http.post("/mcp", content="x")).status_code == 415
    assert (await http.post("/mcp", json={}, headers={"Accept": "application/json"})).status_code == 406
    response = await http.post("/mcp", content="broken", headers={"Content-Type": "application/json"})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == -32700
    for message in ([], {}, {"jsonrpc": "2.0", "method": "ping", "id": None},
                    {"jsonrpc": "2.0", "method": "ping", "id": True}):
        response = await http.post("/mcp", json=message)
        assert response.status_code == 400
        assert response.json()["error"]["code"] == -32600
    assert (await http.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"})).status_code == 202
    response = await http.post("/mcp", content="x" * (2 * 1024 * 1024 + 1))
    assert response.status_code == 413
    response = await http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
                               headers={"MCP-Protocol-Version": "bad"})
    assert response.status_code == 400


async def test_protocol_negotiation_tools_errors_and_null_defaults(http, app):
    async def rpc(method, params):
        return (await http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})).json()
    result = (await rpc("initialize", {"protocolVersion": "future"}))["result"]
    assert result["protocolVersion"] == "2025-06-18"
    assert result["serverInfo"]["name"] == "agentic-knowledge-base"
    assert len((await rpc("tools/list", {}))["result"]["tools"]) == 15
    assert (await rpc("missing", {}))["error"]["code"] == -32601
    assert (await rpc("tools/call", {"name": "missing"}))["error"]["code"] == -32602
    assert (await rpc("tools/call", {"name": "kb_search", "arguments": {}}))["error"]["code"] == -32602
    value = await rpc("tools/call", {"name": "kb_search", "arguments": {"query": "q", "topK": 31}})
    assert value["result"]["isError"]
    app.state.services.store.list_documents.return_value = []
    value = await rpc("tools/call", {"name": "kb_list_documents", "arguments": {"limit": None, "offset": None}})
    assert not value["result"]["isError"]
    app.state.services.store.list_documents.assert_awaited_once_with(None, 20, 0)


async def test_health_failure_and_safe_errors(http, app):
    app.state.services.store.db.healthy.side_effect = RuntimeError("private DSN password")
    response = await http.get("/health")
    assert response.status_code == 503
    assert response.json() == {"status": "DOWN"}
    app.state.services.store.namespaces.side_effect = RuntimeError("private SQL password")
    response = await http.get("/api/namespaces")
    assert response.status_code == 503
    assert "private" not in response.text


@pytest.mark.parametrize("query", ["limit=0", "limit=abc", "minScore=NaN", "minScore=x", "type=bad", "mode=bad",
    "q=hello&mode=keyword&minScore=0.1", "kind=fact", "namespace=%20", "q=%00"])
async def test_invalid_browser_search(http, query):
    response = await http.get("/api/search?" + query)
    assert response.status_code == 400
    assert "message" in response.json()


async def test_recent_and_global_search_response_fields(http, app):
    app.state.services.store.recent_documents.return_value = [{"summary": {
        "id": "id", "namespace": "alpha", "title": "A", "source": "a.md", "updatedAt": "now"}, "content": "body"}]
    response = await http.get("/api/search")
    value = response.json()
    assert value["namespace"] is None
    item = value["items"][0]
    assert item["documentId"] == "id"
    assert item["score"] is None and item["key"] is None and item["namespace"] == "alpha"
    app.state.services.store.search_documents.return_value = [{"chunkId": "chunk", "documentId": "doc", "score": 0.7,
        "namespace": "beta", "title": "B", "source": "b.md", "content": "text", "startLine": 1, "endLine": 2}]
    response = await http.get("/api/search?q=text&mode=keyword")
    assert response.json()["items"][0]["id"] == "chunk"
    assert response.json()["items"][0]["score"] is None
