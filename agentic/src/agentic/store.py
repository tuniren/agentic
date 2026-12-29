"""Parameterized PostgreSQL queries; writes commit only complete document indexes."""
from uuid import uuid4
from psycopg.types.json import Jsonb
from .database import Database
from .domain import BadInput, MemoryConflict

DOC_COLUMNS = """d.id, d.namespace, d.source, d.title, d.metadata,
    (SELECT count(*)::int FROM agentic.rag_chunk c WHERE c.document_id=d.id) AS chunks, d.updated_at AS "updatedAt" """
MEM_COLUMNS = 'namespace, key, title, kind, source, revision, created_at AS "createdAt", updated_at AS "updatedAt"'


def memory(row: dict) -> dict:
    return {"summary": {key: value for key, value in row.items() if key not in ("content", "score")}, "content": row["content"]}


def document(row: dict) -> dict:
    return {"summary": {key: value for key, value in row.items() if key != "content"}, "content": row["content"]}


def vector_literal(vector: list[float]) -> str:
    return "[" + ",".join(str(number) for number in vector) + "]"


class Store:
    def __init__(self, db: Database):
        self.db = db

    async def rows(self, sql: str, params=()) -> list[dict]:
        async with self.db.data_connection() as conn:
            return await (await conn.execute(sql, params)).fetchall()

    @staticmethod
    def scope(namespace: str | None, column: str = "namespace") -> tuple[str, list]:
        return ("", []) if namespace is None else (f" AND {column} = %s", [namespace])

    async def namespaces(self) -> list[dict]:
        return await self.rows('''SELECT namespace, count(*) AS documents,
            count(*) FILTER (WHERE lower(source) LIKE '%%.md' OR lower(source) LIKE '%%.markdown') AS "markdownDocuments"
            FROM agentic.rag_document GROUP BY namespace ORDER BY namespace COLLATE "C"''')

    async def memory_namespaces(self) -> list[str]:
        return [r["namespace"] for r in await self.rows("SELECT DISTINCT namespace FROM agentic.codex_memory ORDER BY namespace")]

    async def existing_document(self, namespace: str, source: str) -> dict | None:
        rows = await self.rows("SELECT " + DOC_COLUMNS + ", d.content_hash, d.embedding_profile FROM agentic.rag_document d "
                               "WHERE d.namespace=%s AND d.source=%s", (namespace, source))
        return rows[0] if rows else None

    async def resolve(self, namespace: str | None, source: str) -> dict | None:
        clause, values = self.scope(namespace, "d.namespace")
        rows = await self.rows("SELECT " + DOC_COLUMNS + "FROM agentic.rag_document d WHERE d.source=%s" + clause + " LIMIT 2",
                               [source] + values)
        if len(rows) > 1:
            raise BadInput("Ambiguous document source; use a unique source or the legacy namespace filter")
        return rows[0] if rows else None

    async def get_document(self, namespace: str | None, document_id: str) -> dict | None:
        clause, values = self.scope(namespace, "d.namespace")
        rows = await self.rows("SELECT " + DOC_COLUMNS + ", d.content FROM agentic.rag_document d WHERE d.id=%s" + clause,
                               [document_id] + values)
        return document(rows[0]) if rows else None

    async def list_documents(self, namespace: str | None, limit: int, offset: int) -> list[dict]:
        clause, values = self.scope(namespace, "d.namespace")
        return await self.rows("SELECT " + DOC_COLUMNS + " FROM agentic.rag_document d WHERE TRUE" + clause +
                               " ORDER BY d.updated_at DESC, d.id LIMIT %s OFFSET %s", values + [limit, offset])

    async def recent_documents(self, namespace: str | None, limit: int) -> list[dict]:
        clause, values = self.scope(namespace, "d.namespace")
        return [document(row) for row in await self.rows("SELECT " + DOC_COLUMNS + ", left(d.content,4000) AS content "
            "FROM agentic.rag_document d WHERE TRUE" + clause + " ORDER BY d.updated_at DESC, d.id LIMIT %s", values + [limit])]

    async def document_stats(self) -> dict:
        rows = await self.rows("""SELECT count(*) AS total,
            count(*) FILTER (WHERE lower(source) LIKE '%%.md' OR lower(source) LIKE '%%.markdown') AS "markdownDocuments",
            count(*) FILTER (WHERE NOT (lower(source) LIKE '%%.md' OR lower(source) LIKE '%%.markdown')) AS "otherDocuments",
            (SELECT count(*) FROM agentic.rag_chunk) AS "totalChunks", max(updated_at) AS "lastUpdatedAt"
            FROM agentic.rag_document""")
        return rows[0]

    async def browse(self, namespace: str | None, query: str, limit: int, offset: int,
                     sort: str = "updatedAt", order: str = "desc", format: str = "all",
                     vector: list[float] | None = None, profile: str = "") -> dict:
        clause, scope_values = self.scope(namespace, "d.namespace")
        markdown = "(lower(d.source) LIKE '%%.md' OR lower(d.source) LIKE '%%.markdown')"
        format_clause = {"all": "", "markdown": " AND " + markdown, "other": " AND NOT " + markdown}[format]
        columns = DOC_COLUMNS
        if vector is not None:
            # Rank documents by their best matching chunk, then paginate unique documents.
            base = """ FROM agentic.rag_document d JOIN LATERAL (
                SELECT max(1-(c.embedding <=> %s::public.vector)) AS score
                FROM agentic.rag_chunk c WHERE c.document_id=d.id
            ) ranked ON ranked.score>=0 WHERE d.embedding_profile=%s""" + clause + format_clause
            values = [vector_literal(vector), profile] + scope_values
            columns += ", ranked.score AS score"
        else:
            base = " FROM agentic.rag_document d WHERE TRUE" + clause + format_clause + """
                AND (%s='' OR strpos(lower(d.title),lower(%s))>0 OR strpos(lower(d.source),lower(%s))>0
                     OR strpos(lower(d.content),lower(%s))>0)"""
            values = scope_values + [query, query, query, query]
        # Only fixed SQL expressions can enter the ORDER BY clause.
        column = {"updatedAt": "d.updated_at", "title": 'd.title COLLATE "C"',
                  "source": 'd.source COLLATE "C"', "chunks": "chunks",
                  "relevance": "ranked.score" if vector is not None else "d.updated_at"}[sort]
        direction = {"asc": "ASC", "desc": "DESC"}[order]
        async with self.db.data_connection(repeatable_read=True) as conn:
            total = (await (await conn.execute("SELECT count(*) AS total" + base, values)).fetchone())["total"]
            rows = await (await conn.execute("SELECT " + columns + base +
                f" ORDER BY {column} {direction}, d.id LIMIT %s OFFSET %s", values + [limit, offset])).fetchall()
        return {"items": rows, "total": total, "limit": limit, "offset": offset}

    async def replace_document(self, request: dict, content_hash: str, model: str, profile: str, chunks, vectors) -> str:
        async with self.db.data_connection() as conn:
            row = await (await conn.execute("""INSERT INTO agentic.rag_document
                (id,namespace,source,title,content,content_hash,embedding_model,embedding_profile,metadata)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(owner_id,namespace,source) DO UPDATE SET
                title=EXCLUDED.title, content=EXCLUDED.content, content_hash=EXCLUDED.content_hash,
                embedding_model=EXCLUDED.embedding_model, embedding_profile=EXCLUDED.embedding_profile,
                metadata=EXCLUDED.metadata, updated_at=now() RETURNING id""",
                [uuid4(), request["namespace"], request["source"], request["title"], request["content"], content_hash,
                 model, profile, Jsonb(request["metadata"])])).fetchone()
            document_id = row["id"]
            await conn.execute("DELETE FROM agentic.rag_chunk WHERE document_id=%s", (document_id,))
            async with conn.cursor() as cursor:
                await cursor.executemany("""INSERT INTO agentic.rag_chunk
                    (id,document_id,ordinal,content,start_line,end_line,embedding) VALUES (%s,%s,%s,%s,%s,%s,%s::public.vector)""",
                    [(uuid4(), document_id, chunk.ordinal, chunk.content, chunk.start_line, chunk.end_line,
                      vector_literal(vector)) for chunk, vector in zip(chunks, vectors, strict=True)])
        return document_id

    async def delete_document(self, namespace: str | None, document_id: str) -> bool:
        clause, values = self.scope(namespace, "d.namespace")
        async with self.db.data_connection() as conn:
            return (await conn.execute("DELETE FROM agentic.rag_document d WHERE d.id=%s" + clause,
                                       [document_id] + values)).rowcount > 0

    async def search_documents(self, namespace: str | None, query: str, limit: int, min_score: float,
                               vector: list[float] | None, profile: str) -> list[dict]:
        clause, values = self.scope(namespace, "d.namespace")
        columns = '''c.id AS "chunkId", d.id AS "documentId", d.source,d.title,c.start_line AS "startLine",
            c.end_line AS "endLine",c.content,d.metadata,d.namespace'''
        base = " FROM agentic.rag_chunk c JOIN agentic.rag_document d ON d.id=c.document_id WHERE TRUE" + clause
        if vector is None:
            rows = await self.rows("SELECT " + columns + ", 0::float AS score" + base + """ AND (
                strpos(lower(c.content),lower(%s))>0 OR strpos(lower(d.title),lower(%s))>0
                OR strpos(lower(d.source),lower(%s))>0)
                ORDER BY d.source COLLATE "C", d.namespace COLLATE "C", c.ordinal,c.id LIMIT %s""",
                values + [query, query, query, limit])
        else:
            literal = vector_literal(vector)
            rows = await self.rows("SELECT " + columns + ", 1-(c.embedding <=> %s::public.vector) AS score" + base +
                " AND d.embedding_profile=%s AND 1-(c.embedding <=> %s::public.vector)>=%s "
                "ORDER BY c.embedding <=> %s::public.vector,c.id LIMIT %s",
                [literal] + values + [profile, literal, min_score, literal, limit])
        for row in rows:
            row["score"] = max(-1, min(1, row["score"]))
        return rows

    async def get_memory(self, namespace: str | None, key: str) -> dict | None:
        clause, values = self.scope(namespace)
        rows = await self.rows("SELECT " + MEM_COLUMNS + ",content FROM agentic.codex_memory WHERE key=%s" + clause + " LIMIT 2",
                               [key] + values)
        if len(rows) > 1:
            raise BadInput("Ambiguous memory key; use the legacy namespace filter to select a result")
        return memory(rows[0]) if rows else None

    async def list_memories(self, namespace: str | None, kind: str | None, limit: int, offset: int,
                            recent: bool = False) -> list[dict]:
        clause, values = self.scope(namespace)
        if kind is not None:
            clause += " AND kind=%s"
            values.append(kind)
        rows = await self.rows("SELECT " + MEM_COLUMNS + (",content" if recent else "") +
            " FROM agentic.codex_memory WHERE TRUE" + clause +
            " ORDER BY updated_at DESC,namespace,key LIMIT %s OFFSET %s", values + [limit, offset])
        return [memory(row) for row in rows] if recent else rows

    async def save_memory(self, request: dict, vector: list[float], profile: str) -> dict:
        fields = [request[k] for k in ("title", "content", "kind", "source")] + [profile, vector_literal(vector)]
        if request["expectedRevision"] == 0:
            sql = """INSERT INTO agentic.codex_memory (title,content,kind,source,embedding_profile,embedding,namespace,key)
                VALUES (%s,%s,%s,%s,%s,%s::public.vector,%s,%s) ON CONFLICT(owner_id,namespace,key) DO NOTHING RETURNING """
            values = fields + [request["namespace"], request["key"]]
        else:
            sql = """UPDATE agentic.codex_memory SET title=%s,content=%s,kind=%s,source=%s,embedding_profile=%s,
                embedding=%s::public.vector,revision=nextval('agentic.codex_memory_revision'),updated_at=clock_timestamp()
                WHERE namespace=%s AND key=%s AND revision=%s RETURNING """
            values = fields + [request["namespace"], request["key"], request["expectedRevision"]]
        rows = await self.rows(sql + MEM_COLUMNS + ",content", values)
        if not rows:
            raise MemoryConflict()
        return memory(rows[0])

    async def delete_memory(self, namespace: str, key: str, revision: int) -> None:
        async with self.db.data_connection() as conn:
            result = await conn.execute("DELETE FROM agentic.codex_memory WHERE namespace=%s AND key=%s AND revision=%s",
                                        (namespace, key, revision))
            if result.rowcount != 1:
                raise MemoryConflict()

    async def search_memories(self, namespace: str | None, query: str, kind: str | None, limit: int,
                              min_score: float, vector: list[float] | None, profile: str) -> list[dict]:
        clause, values = self.scope(namespace)
        if kind is not None:
            clause += " AND kind=%s"
            values.append(kind)
        base = " FROM agentic.codex_memory WHERE TRUE" + clause
        if vector is None:
            rows = await self.rows("SELECT " + MEM_COLUMNS + ",content,NULL::float AS score" + base + """ AND (
                strpos(lower(key),lower(%s))>0 OR strpos(lower(title),lower(%s))>0
                OR strpos(lower(content),lower(%s))>0 OR strpos(lower(source),lower(%s))>0)
                ORDER BY updated_at DESC,namespace,key LIMIT %s""", values + [query] * 4 + [limit])
        else:
            literal = vector_literal(vector)
            rows = await self.rows("SELECT " + MEM_COLUMNS + ",content,1-(embedding <=> %s::public.vector) AS score" + base +
                " AND embedding_profile=%s AND 1-(embedding <=> %s::public.vector)>=%s "
                "ORDER BY embedding <=> %s::public.vector,namespace,key LIMIT %s",
                [literal] + values + [profile, literal, min_score, literal, limit])
        return [{"memory": memory(row), "score": None if row["score"] is None else max(-1, min(1, row["score"]))}
                for row in rows]
