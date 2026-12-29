"""Connection pool and transactional adoption of the existing tuai schema."""
from contextlib import asynccontextmanager
from importlib.resources import files
import hashlib

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from .config import AppConfig
from .domain import StorageFailure


class Database:
    def __init__(self, config: AppConfig):
        self.config = config
        self.pool = AsyncConnectionPool(config.db_url, min_size=1, max_size=config.pool_size, open=False,
                                        timeout=10, kwargs={"user": config.db_username, "password": config.db_password,
                                                            "connect_timeout": 10, "row_factory": dict_row,
                                                            "options": "-c search_path=tuai,public -c statement_timeout=60000"})

    async def open(self) -> None:
        await self.pool.open(wait=True, timeout=15)
        try:
            if self.config.migrate:
                await self.migrate()
            await self.validate()
        except BaseException:
            await self.close()
            raise

    async def close(self) -> None:
        await self.pool.close()

    @asynccontextmanager
    async def connection(self):
        try:
            async with self.pool.connection() as connection:
                yield connection
        except psycopg.Error:
            raise StorageFailure() from None

    async def healthy(self) -> bool:
        try:
            async with self.connection() as connection:
                return (await (await connection.execute("SELECT 1 AS value")).fetchone())["value"] == 1
        except Exception:
            return False

    async def validate(self, connection=None) -> None:
        if connection is None:
            async with self.connection() as conn:
                await self.validate(conn)
            return
        expected = {
            "rag_document": {"id", "namespace", "source", "title", "content", "content_hash", "embedding_model",
                             "embedding_profile", "metadata", "created_at", "updated_at"},
            "rag_chunk": {"id", "document_id", "ordinal", "content", "start_line", "end_line", "embedding"},
            "codex_memory": {"namespace", "key", "title", "content", "kind", "source", "revision",
                             "embedding_profile", "embedding", "created_at", "updated_at"},
            "keycenter_entry": {"id", "name", "kind", "host", "ip", "url", "port", "username", "tags",
                                "encrypted_secret", "revision", "created_at", "updated_at"},
        }
        rows = await (await connection.execute("""SELECT table_name, column_name FROM information_schema.columns
                                                WHERE table_schema = 'tuai'""")).fetchall()
        for table, columns in expected.items():
            if not columns.issubset({r["column_name"] for r in rows if r["table_name"] == table}):
                raise RuntimeError("Incomplete database schema: " + table)
        rows = await (await connection.execute("""SELECT a.atttypmod AS dimensions
            FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'tuai' AND c.relname IN ('rag_chunk', 'codex_memory')
            AND a.attname = 'embedding' AND NOT a.attisdropped""")).fetchall()
        if len(rows) != 2 or any(r["dimensions"] != self.config.dimensions for r in rows):
            raise RuntimeError("EMBEDDING_DIMENSIONS differs from stored vector columns; explicit migration required")
        sequence = await (await connection.execute("SELECT to_regclass('tuai.codex_memory_revision') AS name")).fetchone()
        if not sequence["name"]:
            raise RuntimeError("Missing memory revision sequence")

    async def migrate(self) -> None:
        async with self.connection() as conn:
            await conn.execute("SELECT pg_advisory_xact_lock(17415812)")
            await conn.execute("CREATE SCHEMA IF NOT EXISTS tuai")
            await conn.execute("SET LOCAL search_path = tuai, public")
            await conn.execute("""CREATE TABLE IF NOT EXISTS tuai.agentic_schema_history (
                version integer PRIMARY KEY, checksum text NOT NULL, adopted boolean NOT NULL,
                installed_at timestamptz NOT NULL DEFAULT now())""")
            for version, name, tables in (
                (1, "V1__rag.sql", ("rag_document", "rag_chunk")),
                (2, "V2__codex_memory.sql", ("codex_memory",)),
                (3, "V3__keycenter.sql", ("keycenter_entry", "keycenter_audit")),
                (4, "V4__remove_keycenter_audit.sql", ()),
            ):
                raw = files("agentic").joinpath("migrations", name).read_bytes()
                checksum = hashlib.sha256(raw).hexdigest()
                previous = await (await conn.execute("SELECT checksum FROM tuai.agentic_schema_history WHERE version=%s",
                                                     (version,))).fetchone()
                if previous:
                    if previous["checksum"] != checksum:
                        raise RuntimeError("Database migration checksum mismatch")
                    continue
                present = []
                for table in tables:
                    row = await (await conn.execute("SELECT to_regclass(%s) AS name", ("tuai." + table,))).fetchone()
                    present.append(bool(row["name"]))
                if any(present) and not all(present):
                    raise RuntimeError("Incomplete legacy migration; repair schema explicitly")
                adopted = bool(tables) and all(present)
                if adopted and version <= 2:
                    flyway = await (await conn.execute("SELECT to_regclass('tuai.flyway_schema_history') AS name")).fetchone()
                    if flyway["name"]:
                        old = await (await conn.execute("""SELECT success FROM tuai.flyway_schema_history
                                                           WHERE version = %s ORDER BY installed_rank DESC LIMIT 1""",
                                                        (str(version),))).fetchone()
                        if not old or not old["success"]:
                            raise RuntimeError("Legacy Flyway migration is not successful")
                if not adopted:
                    await conn.execute(raw.decode().replace("${embeddingDimensions}", str(self.config.dimensions)))
                await conn.execute("INSERT INTO tuai.agentic_schema_history(version, checksum, adopted) VALUES (%s,%s,%s)",
                                   (version, checksum, adopted))
            await self.validate(conn)
