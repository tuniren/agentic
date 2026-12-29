"""Integration tests create a random database and always drop it afterward."""
from dataclasses import replace
import os
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import httpx
import psycopg
from psycopg import sql
import pytest
import pytest_asyncio

from agentic.app import create_app
from agentic.config import AppConfig
from agentic.database import Database
from agentic.domain import EmbeddingFailure, digest
from agentic.services import Services
from agentic.store import Store
from agentic.auth import Auth, DEFAULT_PASSWORD
from agentic.identity import current_user


class FakeEmbeddings:
    model = "test-model"
    profile = digest("test-profile")

    def __init__(self):
        self.calls = 0
        self.fail = False

    async def embed(self, texts):
        self.calls += 1
        if self.fail:
            raise EmbeddingFailure("Test embedding unavailable")
        return [[1.0, 0.25, 0.1] for _ in texts]


@pytest.fixture
def config():
    return AppConfig.load({"EMBEDDING_DIMENSIONS": "3", "CHUNK_SIZE": "128", "CHUNK_OVERLAP": "20"})


@pytest.fixture
def embeddings():
    return FakeEmbeddings()


@pytest_asyncio.fixture
async def database(config):
    admin_url = os.environ.get("AGENTIC_TEST_POSTGRES_ADMIN_URL")
    if not admin_url:
        pytest.skip("Set AGENTIC_TEST_POSTGRES_ADMIN_URL for disposable PostgreSQL integration tests")
    admin_url = admin_url.removeprefix("jdbc:")
    username = os.environ.get("AGENTIC_TEST_POSTGRES_USERNAME", "postgres")
    password = os.environ["AGENTIC_TEST_POSTGRES_PASSWORD"]
    name = "agentic_python_it_" + uuid4().hex
    parsed = urlsplit(admin_url)
    config = replace(config, db_url=urlunsplit(parsed._replace(path="/" + name)),
                     db_username=username, db_password=password)
    async with await psycopg.AsyncConnection.connect(admin_url, user=username, password=password, autocommit=True) as admin:
        await admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        db = Database(config)
        try:
            await db.open()
            auth = Auth(db)
            user = await auth.authenticate('admin', DEFAULT_PASSWORD)
            token = current_user.set(user)
            try:
                yield db
            finally:
                current_user.reset(token)
        finally:
            await db.close()
            await admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest_asyncio.fixture
async def services(database, config, embeddings):
    return Services(Store(database), embeddings, config)


@pytest_asyncio.fixture
async def client(services, config):
    app = create_app(replace(config, api_key="test-token"), services)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                 auth=("admin", DEFAULT_PASSWORD), headers={"Accept": "application/json, text/event-stream"}) as client:
        yield client
