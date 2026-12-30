"""Validated knowledge and memory operations shared by HTTP and MCP."""
from uuid import UUID
from . import domain as rules
from .config import AppConfig
from .embeddings import Embeddings
from .store import Store
from .keycenter import Keycenter
from .auth import Auth
from .profile import Profile


class Services:
    def __init__(self, store: Store, embeddings: Embeddings, config: AppConfig):
        self.store = store
        self.embeddings = embeddings
        self.config = config
        self.keycenter = Keycenter(store.db)
        self.auth = Auth(store.db)
        self.profile = Profile(store.db, config)

    async def namespaces(self) -> list[dict]:
        documents = await self.store.namespaces()
        memories = await self.store.memory_namespaces()
        counts = {row["namespace"]: row["documents"] for row in documents}
        return [{"namespace": name, "documents": counts.get(name, 0), "hasMemories": name in memories}
                for name in sorted(set(counts) | set(memories))]

    async def upsert_document(self, args: dict, scope: str | None) -> dict:
        request = dict(args, namespace=scope or "default", metadata=args.get("metadata") or {})
        for field, maximum in (("source", 1024), ("title", 512), ("content", 400000)):
            rules.text(request[field], maximum, field)
        metadata = rules.metadata_json(request["metadata"])
        request["content"] = rules.normalize(request["content"])
        if scope is None:
            previous = await self.store.resolve(None, request["source"])
            if previous:
                request["namespace"] = previous["namespace"]
        content_hash = rules.digest(f"{self.config.chunk_size}:{self.config.chunk_overlap}\0" +
                                    request["content"] + "\0" + request["title"] + "\0" + metadata)
        previous = await self.store.existing_document(request["namespace"], request["source"])
        if previous and previous["content_hash"] == content_hash and previous["embedding_profile"] == self.embeddings.profile:
            return {"documentId": previous["id"], "chunks": previous["chunks"], "unchanged": True}
        chunks = rules.split_chunks(request["content"], self.config.chunk_size, self.config.chunk_overlap)
        if not chunks:
            raise rules.BadInput("content must contain non-whitespace text")
        vectors = await self.embeddings.embed([chunk.content for chunk in chunks])
        if len(vectors) != len(chunks):
            raise rules.EmbeddingFailure("Each chunk must have an embedding")
        document_id = await self.store.replace_document(request, content_hash, self.embeddings.model,
                                                        self.embeddings.profile, chunks, vectors)
        return {"documentId": document_id, "chunks": len(chunks), "unchanged": False}

    async def get_document(self, scope: str | None, document_id: str) -> dict:
        rules.namespace(scope)
        result = await self.store.get_document(scope, document_id)
        if result is None:
            raise rules.MissingDocument()
        return result

    async def read_lines(self, scope: str | None, document_id: str, start: int, end: int) -> dict:
        doc = await self.get_document(scope, document_id)
        if start < 1 or end < start or end - start >= 200:
            raise rules.BadInput("Request 1..200 lines starting at line 1 or later")
        lines = doc["content"].split("\n")
        if start > len(lines):
            raise rules.BadInput("startLine exceeds document length")
        last = min(end, len(lines))
        content = "\n".join(lines[start - 1:last])
        return {"documentId": doc["summary"]["id"], "source": doc["summary"]["source"], "startLine": start,
                "endLine": last, "totalLines": len(lines), "content": rules.take_utf16(content, 20000),
                "truncated": rules.utf16len(content) > 20000}

    async def delete_document(self, scope: str | None, document_id: str) -> dict:
        if not await self.store.delete_document(scope, document_id):
            raise rules.MissingDocument()
        return {"documentId": document_id, "deleted": True}

    async def list_documents(self, scope: str | None, limit: int, offset: int) -> dict:
        rules.pagination(scope, limit, offset)
        return {"items": await self.store.list_documents(scope, limit, offset), "limit": limit, "offset": offset}

    async def search_documents(self, scope: str | None, query: str, mode="semantic", top_k=8, min_score=0) -> dict:
        rules.search(scope, query, top_k, min_score, mode)
        vector = (await self.embeddings.embed([query]))[0] if mode == "semantic" else None
        hits = await self.store.search_documents(scope, query, top_k, min_score, vector, self.embeddings.profile)
        return {"namespace": scope or "", "query": query, "hits": hits}

    async def read_memory(self, scope: str | None, key: str) -> dict:
        rules.namespace(scope)
        rules.text(key, 256, "key")
        result = await self.store.get_memory(scope, key)
        if result is None:
            raise rules.MissingMemory()
        return result

    async def upsert_memory(self, args: dict, scope: str | None) -> dict:
        request = dict(args, namespace=scope or "default")
        for field, maximum in (("key", 256), ("title", 256), ("content", 8000), ("source", 1024)):
            rules.text(request[field], maximum, field)
        rules.kind(request["kind"])
        rules.revision(request["expectedRevision"])
        request["content"] = rules.normalize(request["content"])
        previous = await self.store.get_memory(scope, request["key"])
        if previous:
            request["namespace"] = previous["summary"]["namespace"]
        if request["expectedRevision"] != (previous["summary"]["revision"] if previous else 0):
            raise rules.MemoryConflict()
        vectors = await self.embeddings.embed([request["title"] + "\n" + request["content"]])
        if len(vectors) != 1:
            raise rules.EmbeddingFailure("Each memory or query must have exactly one embedding")
        return await self.store.save_memory(request, vectors[0], self.embeddings.profile)

    async def delete_memory(self, scope: str | None, key: str, expected: int) -> dict:
        rules.revision(expected, create=False)
        rules.text(key, 256, "key")
        target = (await self.read_memory(scope, key))["summary"]["namespace"] if scope is None else scope
        await self.store.delete_memory(target, key, expected)
        return {"namespace": target, "key": key, "deleted": True}

    async def list_memories(self, scope: str | None, kind: str | None, limit: int, offset: int) -> dict:
        rules.pagination(scope, limit, offset)
        rules.kind(kind)
        return {"items": await self.store.list_memories(scope, kind, limit, offset), "limit": limit, "offset": offset}

    async def search_memories(self, scope: str | None, query: str, mode="semantic", kind=None, top_k=5, min_score=0) -> dict:
        rules.search(scope, query, top_k, min_score, mode, 20)
        rules.kind(kind)
        vector = (await self.embeddings.embed([query]))[0] if mode == "semantic" else None
        hits = await self.store.search_memories(scope, query, kind, top_k, min_score, vector, self.embeddings.profile)
        return {"namespace": scope or "", "query": query, "mode": mode, "hits": hits}

    async def browse(self, scope: str | None, query: str, limit: int, offset: int,
                     sort: str | None = None, order: str = "desc", format: str = "all", mode: str = "semantic") -> dict:
        rules.pagination(scope, limit, offset)
        if rules.utf16len(query) > 1000 or "\0" in query:
            raise rules.BadInput("query must be at most 1000 characters and contain no NUL")
        if mode not in {"semantic", "keyword"}:
            raise rules.BadInput("mode must be semantic or keyword")
        query = query.strip()
        sort = sort or ("relevance" if query and mode == "semantic" else "updatedAt")
        if sort not in {"relevance", "updatedAt", "title", "source", "chunks"} or order not in {"asc", "desc"}:
            raise rules.BadInput("Unsupported document sort or order")
        if format not in {"all", "markdown", "other"}:
            raise rules.BadInput("Unsupported document format")
        vector = (await self.embeddings.embed([query]))[0] if query and mode == "semantic" else None
        result = await self.store.browse(scope, query, limit, offset, sort, order, format,
                                         vector, self.embeddings.profile)
        return dict(result, mode=mode)

    async def resolve(self, scope: str | None, source: str, current_id: str | None = None) -> dict:
        rules.namespace(scope)
        rules.text(source, 1024, "source")
        # Resolve relative links beside their document without exposing legacy grouping to the UI.
        if current_id is not None:
            current = await self.get_document(None, document_id(current_id))
            local = await self.store.resolve(current["summary"]["namespace"], source)
            if local is not None:
                return local
        result = await self.store.resolve(scope, source)
        if result is None:
            raise rules.MissingDocument()
        return result

    async def browser_search(self, scope: str | None, query: str, category: str, mode: str,
                              kind: str | None, limit: int, min_score: float) -> dict:
        import math
        if "\0" in query or rules.utf16len(query) > 8000:
            raise rules.BadInput("Invalid search query")
        if category not in ("documents", "memories"):
            raise rules.BadInput("type must be documents or memories")
        if mode not in ("semantic", "keyword"):
            raise rules.BadInput("mode must be semantic or keyword")
        if not 1 <= limit <= 20:
            raise rules.BadInput("limit must be 1..20")
        if not math.isfinite(min_score) or not 0 <= min_score <= 1:
            raise rules.BadInput("minScore must be 0..1")
        if category == "documents" and kind is not None:
            raise rules.BadInput("kind is only supported for memories")
        rules.namespace(scope)
        query = query.strip()
        if not query:
            if category == "documents":
                docs = await self.store.recent_documents(scope, limit)
                hits = [dict(doc["summary"], documentId=doc["summary"]["id"], content=doc["content"], score=None)
                        for doc in docs]
            else:
                rules.kind(kind)
                hits = [dict(row["summary"], content=row["content"], score=None)
                        for row in await self.store.list_memories(scope, kind, limit, 0, recent=True)]
        elif category == "documents":
            hits = (await self.search_documents(scope, query, mode, limit, min_score))["hits"]
            hits = [dict(hit, id=hit["chunkId"], score=hit["score"] if mode == "semantic" else None) for hit in hits]
        else:
            result = await self.search_memories(scope, query, mode, kind, limit, min_score)
            hits = [dict(hit["memory"]["summary"], content=hit["memory"]["content"], score=hit["score"])
                    for hit in result["hits"]]
        fields = ("id", "namespace", "title", "source", "content", "score", "documentId", "startLine", "endLine",
                  "key", "kind", "revision", "updatedAt")
        if category == "memories":
            hits = [dict(hit, id=hit["key"]) for hit in hits]
        return {"namespace": scope, "query": query, "type": category, "mode": mode, "limit": limit,
                "items": [{field: hit.get(field) for field in fields} for hit in hits]}


def document_id(value: str) -> str:
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError):
        raise rules.BadInput("Invalid document ID") from None
