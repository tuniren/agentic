"""HTTP application, resource lifespan, authentication and bounded request bodies."""
from contextlib import asynccontextmanager
import hmac
import logging
import httpx
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from .config import AppConfig
from .database import Database
from .domain import BadInput, EmbeddingFailure, MissingDocument
from .embeddings import Embeddings
from .mcp import handle
from .services import Services, document_id
from .store import Store

logger = logging.getLogger(__name__)


def problem(status: int, detail: str) -> JSONResponse:
    return JSONResponse({"status": status, "detail": detail, "type": "about:blank"}, status_code=status)


class RequestGuard:
    def __init__(self, app, api_key: str):
        self.app, self.api_key = app, api_key

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope["headers"])
        if (self.api_key.strip() and scope["path"] != "/health" and
                not hmac.compare_digest(headers.get(b"authorization", b""), ("Bearer " + self.api_key).encode())):
            return await problem(401, "Invalid or missing bearer token")(scope, receive, send)
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body.extend(message.get("body", b""))
            if len(body) > 2 * 1024 * 1024:
                return await problem(413, "Request body exceeds 2 MiB")(scope, receive, send)
            if not message.get("more_body", False):
                break
        consumed = False

        async def replay():
            nonlocal consumed
            if not consumed:
                consumed = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()
        await self.app(scope, replay, send)


def integer(request: Request, field: str, default: int) -> int:
    try:
        return int(request.query_params.get(field, str(default)))
    except ValueError:
        raise BadInput(field + " must be an integer") from None


async def respond(action, search: bool = False):
    try:
        return JSONResponse(jsonable_encoder(await action()))
    except BadInput as exc:
        detail = str(exc)
        if "Ambiguous document source" in detail:
            detail = "存在多个同路径文档，请从文档列表或搜索结果打开。"
        return JSONResponse({"message": detail}, status_code=400)
    except MissingDocument:
        return JSONResponse({"message": "文档不存在或已被删除。"}, status_code=404)
    except EmbeddingFailure:
        return JSONResponse({"message": "语义检索服务暂时不可用，请重试或切换关键词搜索。" if search else "Knowledge library unavailable"}, status_code=503)
    except Exception:
        logger.exception("Service request failed")
        return JSONResponse({"message": "检索服务暂时不可用，请稍后重试。" if search else "Knowledge library unavailable"}, status_code=503)


def create_app(config: AppConfig | None = None, services: Services | None = None) -> FastAPI:
    config = config or AppConfig.load()

    @asynccontextmanager
    async def lifespan(app):
        if services is not None:
            yield
            return
        db = Database(config)
        try:
            await db.open()
            async with httpx.AsyncClient(timeout=config.timeout + 5, trust_env=False) as client:
                app.state.services = Services(Store(db), Embeddings(client, config), config)
                yield
        finally:
            await db.close()

    app = FastAPI(title="agentic", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan,
                  redirect_slashes=False)
    @app.exception_handler(Exception)
    async def internal_error(request: Request, exc: Exception):
        logger.error("Unhandled request failure", exc_info=exc)
        return problem(500, "Internal server error")

    app.add_middleware(RequestGuard, api_key=config.api_key)
    app.state.services = services

    @app.get("/health")
    async def health(request: Request):
        try:
            up = await request.app.state.services.store.db.healthy()
        except Exception:
            up = False
        return JSONResponse({"status": "UP" if up else "DOWN"}, status_code=200 if up else 503)

    @app.api_route("/mcp", methods=["POST", "GET", "DELETE"])
    async def mcp(request: Request):
        return await handle(request, request.app.state.services)

    @app.get("/api/namespaces")
    async def namespaces(request: Request):
        return await respond(request.app.state.services.store.namespaces)

    @app.get("/api/documents")
    async def documents(request: Request):
        async def action():
            p = request.query_params
            return await request.app.state.services.browse(p.get("namespace") or None, p.get("query", ""),
                                                          integer(request, "limit", 20), integer(request, "offset", 0),
                                                          p.get("sort", "updatedAt"), p.get("order", "desc"), p.get("format", "all"))
        return await respond(action)

    @app.get("/api/documents/stats")
    async def document_stats(request: Request):
        return await respond(request.app.state.services.store.document_stats)

    @app.get("/api/documents/resolve")
    async def resolve(request: Request):
        async def action():
            p = request.query_params
            return await request.app.state.services.resolve(p.get("namespace") or None, p.get("source", ""), p.get("documentId"))
        return await respond(action)

    @app.get("/api/documents/{doc_id}")
    async def get_document(doc_id: str, request: Request):
        async def action():
            scope = request.query_params.get("namespace") or None
            result = await request.app.state.services.get_document(scope, document_id(doc_id))
            return result["summary"]
        return await respond(action)

    @app.get("/api/search/namespaces")
    async def search_namespaces(request: Request):
        async def action():
            return [row["namespace"] for row in await request.app.state.services.namespaces()]
        return await respond(action, search=True)

    @app.get("/api/search")
    async def search(request: Request):
        async def action():
            p = request.query_params
            try:
                score = float(p.get("minScore", "0"))
            except ValueError:
                raise BadInput("minScore must be a number") from None
            return await request.app.state.services.browser_search(
                p.get("namespace") or None, p.get("q", ""), p.get("type", "documents"), p.get("mode", "semantic"),
                p.get("kind") or None, integer(request, "limit", 10), score)
        return await respond(action, search=True)
    return app
