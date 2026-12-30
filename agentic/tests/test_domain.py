from dataclasses import replace
import json
from unittest.mock import AsyncMock

import httpx
import pytest

from agentic.config import AppConfig
from agentic.domain import BadInput, EmbeddingFailure, digest, normalize, split_chunks, text, take_utf16, utf16len
from agentic.embeddings import Embeddings
from agentic.mcp import SCHEMAS, TOOLS, call_tool
from agentic.services import Services


def test_config_defaults_aliases_and_validation():
    assert AppConfig.load({}).dimensions == 1536
    assert AppConfig.load({}).db_url == "postgresql://192.168.6.162:30433/agentic"
    assert AppConfig.load({"TUAI_API_KEY": "a"}).api_key == "a"
    assert AppConfig.load({"TUAI_API_KEY": "a", "SELFAWARE_API_KEY": "b"}).api_key == "b"
    assert AppConfig.load({"SELFAWARE_API_KEY": "b", "AGENTIC_API_KEY": ""}).api_key == ""
    for key, value in (("EMBEDDING_DIMENSIONS", "0"), ("SERVER_PORT", "abc"), ("DB_POOL_SIZE", "0"),
                       ("EMBEDDING_SEND_DIMENSIONS", "maybe"), ("DB_URL", "jdbc:mysql://host/db"),
                       ("SERVER_ADDRESS", "!!!"), ("EMBEDDING_BASE_URL", "file:///secret")):
        with pytest.raises(ValueError):
            AppConfig.load({key: value})
    assert "password" not in repr(AppConfig.load({})).lower()


def test_chunks_cover_unicode_without_splitting_emoji():
    value = "abc😀中文" * 200
    chunks = split_chunks(value, 129, 0)
    assert "".join(chunk.content for chunk in chunks) == value
    assert all(utf16len(chunk.content) <= 129 for chunk in chunks)
    assert all(chunk.start_line == chunk.end_line == 1 for chunk in chunks)
    assert take_utf16("abc😀", 4) == "abc"


def test_chunk_overlap_and_line_numbers():
    value = normalize("\r\n".join(f"line {i}: " + "x" * 30 for i in range(40)))
    end = 0
    for chunk in split_chunks(value, 160, 30):
        start = value.index(chunk.content, max(0, end - 30))
        assert start <= end
        assert chunk.start_line == value[:start].count("\n") + 1
        end = start + len(chunk.content)
        last = end - (2 if chunk.content.endswith("\n") else 1)
        assert chunk.end_line == value[:last].count("\n") + 1
    assert end == len(value)
    assert split_chunks(" \n\t") == []
    with pytest.raises(BadInput):
        split_chunks("hello", 128, 128)
    for value in ("bad\0text", " ", "\ud800"):
        with pytest.raises(BadInput):
            text(value, 128, "field")


async def test_embedding_batches_auth_profile_and_order(config):
    requests = []

    def provider(request):
        requests.append(request)
        body = json.loads(request.content)
        assert body["dimensions"] == 3
        return httpx.Response(200, json={"data": [{"index": i, "embedding": [1, 2, 3]}
                                                 for i in reversed(range(len(body["input"])))]})
    config = replace(config, embedding_url="https://example.test/v1/", embedding_key="key", batch_size=2)
    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as client:
        embeddings = Embeddings(client, config)
        assert await embeddings.embed(["a", "b", "c"]) == [[1, 2, 3]] * 3
        assert len(requests) == 2
        assert requests[0].headers["authorization"] == "Bearer key"
        assert embeddings.profile == digest("https://example.test/v1\ntext-embedding-3-small\n3")
        moved = replace(config, embedding_url="http://localhost:8000/v1", profile_url=config.embedding_url)
        assert Embeddings(client, moved).profile == embeddings.profile


@pytest.mark.parametrize("data", [[], [{"index": 1, "embedding": [1, 2, 3]}],
    [{"index": 0, "embedding": [1, 2]}], [{"index": 0, "embedding": [0, 0, 0]}],
    [{"index": 0, "embedding": [1, float("inf"), 0]}], [{"index": 0, "embedding": [1, True, 0]}],
    [{"index": True, "embedding": [1, 2, 3]}]])
def test_embedding_rejects_invalid_response(config, data):
    with pytest.raises(EmbeddingFailure):
        Embeddings(None, config).decode({"data": data}, 1)


async def test_tool_contract_and_type_errors(config, embeddings):
    assert len(TOOLS) == 24
    services = Services(AsyncMock(), embeddings, config)
    for tool in TOOLS:
        name = tool["name"]
        assert "namespace" not in SCHEMAS[name]["required"]
        mutates = name in ("kb_upsert_document", "kb_delete_document", "memory_upsert", "memory_delete",
                           "keycenter_upsert", "keycenter_delete", "profile_upsert", "profile_forget",
                           "profile_distill", "profile_unsuppress")
        assert tool["annotations"]["destructiveHint"] == mutates
        assert tool["annotations"]["readOnlyHint"] != mutates
    for name, args in (("kb_search", {"query": "hello", "namespace": 42}), ("kb_list_documents", {"limit": True}),
                       ("kb_upsert_document", {}), ("missing", {})):
        with pytest.raises(ValueError):
            await call_tool(services, name, args)
    for args in ({"query": "q", "namespace": " "}, {"query": "q", "topK": 31},
                 {"query": "q", "mode": "bad"}, {"query": "q", "mode": "keyword", "minScore": 0.2}):
        with pytest.raises(BadInput):
            await call_tool(services, "kb_search", args)
    assert embeddings.calls == 0


async def test_upsert_validates_before_network_and_skips_identical(config, embeddings):
    store = AsyncMock()
    store.resolve.return_value = None
    store.existing_document.return_value = None
    store.replace_document.return_value = "doc"
    services = Services(store, embeddings, config)
    args = {"source": "a.md", "title": "A", "content": "original\r\ncontent", "metadata": {"b": 2, "a": 1}}
    result = await services.upsert_document(args, "alpha")
    assert result == {"documentId": "doc", "chunks": 1, "unchanged": False}
    request, content_hash, _, profile, _, _ = store.replace_document.call_args.args
    assert request["content"] == "original\ncontent"
    assert content_hash == digest('128:20\0original\ncontent\0A\0{"a":1,"b":2}')
    store.existing_document.return_value = {"id": "doc", "content_hash": content_hash, "embedding_profile": profile, "chunks": 1}
    result = await services.upsert_document(args, "alpha")
    assert result["unchanged"]
    assert embeddings.calls == 1
    with pytest.raises(BadInput):
        await services.upsert_document(dict(args, content="bad\0content"), "alpha")
    assert embeddings.calls == 1
