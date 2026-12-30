"""Exercise Streamable HTTP with the official MCP client over a real TCP socket."""
from dataclasses import replace
import asyncio
import json
import socket

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
import uvicorn

from agentic.app import create_app
from agentic.auth import DEFAULT_PASSWORD


async def test_official_client_calls_all_tools(services, config):
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    port = listener.getsockname()[1]
    app = create_app(replace(config, api_key="client-test"), services)
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="on", ws="none"))
    task = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        async with asyncio.timeout(5):
            while not server.started:
                if task.done():
                    await task
                await asyncio.sleep(0.01)
        async with streamablehttp_client(f"http://127.0.0.1:{port}/mcp", headers={"X-Agentic-Username": "admin", "X-Agentic-Password": DEFAULT_PASSWORD}) as streams:
            async with ClientSession(streams[0], streams[1]) as session:
                initialized = await session.initialize()
                assert initialized.serverInfo.name == "agentic-knowledge-base"
                await session.send_ping()
                assert len((await session.list_tools()).tools) == 24

                async def call(name, args):
                    result = await session.call_tool(name, args)
                    assert not result.isError, result
                    return json.loads(result.content[0].text)

                doc = await call("kb_upsert_document", {"source": "a.md", "title": "A", "content": "network 中文"})
                assert (await call("kb_search", {"query": "中文"}))["hits"]
                assert (await call("kb_list_documents", {}))["items"]
                assert (await call("kb_read_document", {"documentId": doc["documentId"]}))["content"] == "network 中文"
                memory = await call("memory_upsert", {"key": "a", "title": "A", "content": "中文", "kind": "fact",
                                                       "source": "test", "expectedRevision": 0})
                assert (await call("memory_search", {"query": "中文"}))["hits"]
                assert (await call("memory_list", {}))["items"]
                assert (await call("memory_read", {"key": "a"}))["content"] == "中文"
                assert (await call("kb_list_namespaces", {}))["items"]
                await call("memory_delete", {"key": "a", "expectedRevision": memory["summary"]["revision"]})
                await call("kb_delete_document", {"documentId": doc["documentId"]})
                credential = await call('keycenter_upsert', {'entry': {'name': 'Test SSH', 'kind': 'ssh',
                    'ip': '192.0.2.10', 'username': 'dev', 'port': 22, 'secrets': {'password': 'synthetic-sdk-password'}}})
                assert (await call('keycenter_search', {'query': '192.0.2.10'}))['items'][0]['id'] == credential['id']
                read = await call('keycenter_get', {'entryId': credential['id']})
                assert read['secrets']['password'] == 'synthetic-sdk-password'
                await call('keycenter_upsert', {'entryId': credential['id'],
                    'entry': {'secrets': {'password': 'synthetic-updated'}}})
                read = await call('keycenter_get', {'entryId': credential['id']})
                assert read['secrets']['password'] == 'synthetic-updated' and read['username'] == 'dev'
                await call('keycenter_delete', {'entryId': credential['id']})
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, timeout=10)
        listener.close()
