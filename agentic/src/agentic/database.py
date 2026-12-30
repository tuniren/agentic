"""Connection pool and transactional adoption of the existing agentic schema."""
from contextlib import asynccontextmanager
from importlib.resources import files
import hashlib

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from .config import AppConfig
from .domain import StorageFailure
from .identity import require_user


class Database:
    def __init__(self, config: AppConfig):
        self.config = config
        self.pool = AsyncConnectionPool(config.db_url, min_size=1, max_size=config.pool_size, open=False,
                                        timeout=10, kwargs={"user": config.db_username, "password": config.db_password,
                                                            "connect_timeout": 10, "row_factory": dict_row,
                                                            "options": "-c search_path=agentic,public -c statement_timeout=60000"})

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

    @asynccontextmanager
    async def data_connection(self, repeatable_read=False):
        user = require_user()
        async with self.connection() as conn:
            # SET ROLE is transaction-local; pool reuse cannot carry another user's role or ID.
            if repeatable_read:
                await conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
            await conn.execute('SET LOCAL ROLE agentic_data')
            await conn.execute("SELECT set_config('agentic.user_id',%s,true)", (user.id,))
            yield conn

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
        for table in ('rag_document', 'rag_chunk', 'codex_memory', 'keycenter_entry'):
            expected[table].add('owner_id')
        expected['profile_state'] = {'owner_id', 'generation', 'published_generation', 'status', 'lease_until'}
        expected['profile_source'] = {'owner_id', 'source_id', 'fingerprint', 'observations'}
        expected['profile_item'] = {'owner_id', 'id', 'topic', 'scope', 'statement', 'evidence', 'revision'}
        expected['profile_suppression'] = {'owner_id', 'id', 'topic', 'scope', 'statement', 'evidence_hashes'}
        expected['app_user'] = {'id', 'username', 'password_hash'}
        expected['app_session'] = {'token_hash', 'user_id', 'expires_at'}
        rows = await (await connection.execute("""SELECT table_name, column_name FROM information_schema.columns
                                                WHERE table_schema = 'agentic'""")).fetchall()
        for table, columns in expected.items():
            if not columns.issubset({r["column_name"] for r in rows if r["table_name"] == table}):
                raise RuntimeError("Incomplete database schema: " + table)
        rows = await (await connection.execute("""SELECT a.atttypmod AS dimensions
            FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'agentic' AND c.relname IN ('rag_chunk', 'codex_memory')
            AND a.attname = 'embedding' AND NOT a.attisdropped""")).fetchall()
        if len(rows) != 2 or any(r["dimensions"] != self.config.dimensions for r in rows):
            raise RuntimeError("EMBEDDING_DIMENSIONS differs from stored vector columns; explicit migration required")
        sequence = await (await connection.execute("SELECT to_regclass('agentic.codex_memory_revision') AS name")).fetchone()
        if not sequence["name"]:
            raise RuntimeError("Missing memory revision sequence")

    async def migrate(self) -> None:
        async with self.connection() as conn:
            await conn.execute("SELECT pg_advisory_xact_lock(17415812)")
            legacy = await (await conn.execute("SELECT to_regnamespace('tuai') AS legacy, to_regnamespace('agentic') AS current")).fetchone()
            if legacy['legacy'] and legacy['current']:
                raise RuntimeError('Both legacy and current schemas exist; resolve the data source explicitly')
            if legacy['legacy']:
                await conn.execute('ALTER SCHEMA tuai RENAME TO agentic')
            await conn.execute("CREATE SCHEMA IF NOT EXISTS agentic")
            await conn.execute("SET LOCAL search_path = agentic, public")
            await conn.execute("""CREATE TABLE IF NOT EXISTS agentic.agentic_schema_history (
                version integer PRIMARY KEY, checksum text NOT NULL, adopted boolean NOT NULL,
                installed_at timestamptz NOT NULL DEFAULT now())""")
            for version, name, tables in (
                (1, "V1__rag.sql", ("rag_document", "rag_chunk")),
                (2, "V2__codex_memory.sql", ("codex_memory",)),
                (3, "V3__keycenter.sql", ("keycenter_entry", "keycenter_audit")),
                (4, "V4__remove_keycenter_audit.sql", ()),
                (5, "V5__users_and_ownership.sql", ()),
                (6, "V6__user_profile.sql", ()),
            ):
                raw = files("agentic").joinpath("migrations", name).read_bytes()
                checksum = hashlib.sha256(raw).hexdigest()
                previous = await (await conn.execute("SELECT checksum FROM agentic.agentic_schema_history WHERE version=%s",
                                                     (version,))).fetchone()
                if previous:
                    if previous["checksum"] != checksum:
                        raise RuntimeError("Database migration checksum mismatch")
                    continue
                present = []
                for table in tables:
                    row = await (await conn.execute("SELECT to_regclass(%s) AS name", ("agentic." + table,))).fetchone()
                    present.append(bool(row["name"]))
                if any(present) and not all(present):
                    raise RuntimeError("Incomplete legacy migration; repair schema explicitly")
                adopted = bool(tables) and all(present)
                if adopted and version <= 2:
                    flyway = await (await conn.execute("SELECT to_regclass('agentic.flyway_schema_history') AS name")).fetchone()
                    if flyway["name"]:
                        old = await (await conn.execute("""SELECT success FROM agentic.flyway_schema_history
                                                           WHERE version = %s ORDER BY installed_rank DESC LIMIT 1""",
                                                        (str(version),))).fetchone()
                        if not old or not old["success"]:
                            raise RuntimeError("Legacy Flyway migration is not successful")
                if not adopted:
                    migration = raw.decode().replace("${embeddingDimensions}", str(self.config.dimensions)).replace("tuai.", "agentic.")
                    if version == 5:
                        from .auth import DEFAULT_PASSWORD, hash_password
                        migration = migration.replace('${initialPasswordHash}', hash_password(DEFAULT_PASSWORD))
                    await conn.execute(migration)
                await conn.execute("INSERT INTO agentic.agentic_schema_history(version, checksum, adopted) VALUES (%s,%s,%s)",
                                   (version, checksum, adopted))
            await self.validate(conn)
