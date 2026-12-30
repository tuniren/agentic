"""HTTP application, resource lifespan, authentication and bounded request bodies."""
from contextlib import asynccontextmanager, suppress
import asyncio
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
from .keycenter import VaultError
from .auth import COOKIE, SESSION_SECONDS
from .identity import current_user
from .profile import ProfileConflict
from .profile_model import ProfileModel, ProfileError

logger = logging.getLogger(__name__)


def problem(status: int, detail: str) -> JSONResponse:
    return JSONResponse({"status": status, "detail": detail, "type": "about:blank"}, status_code=status)


class RequestGuard:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        from urllib.parse import urlsplit
        headers = {key.decode('latin1'): value.decode('latin1') for key, value in scope['headers']}
        path = scope['path']
        protected = path == '/mcp' or path.startswith('/api/')
        async def no_cache(message):
            if protected and message['type'] == 'http.response.start':
                message['headers'] = [(k, v) for k, v in message.get('headers', []) if k != b'cache-control'] + [
                    (b'cache-control', b'no-store')]
            await send(message)
        if protected and headers.get('origin'):
            try:
                origin = urlsplit(headers['origin'])
                same = origin.scheme in ('http', 'https') and origin.netloc == headers.get('host')
            except ValueError:
                same = False
            if not same:
                return await problem(403, 'Invalid origin')(scope, receive, no_cache)
        user = None
        if protected and path != '/api/auth/login':
            try:
                user = await scope['app'].state.services.auth.resolve(headers)
            except Exception:
                logger.error('Authentication unavailable')
                return await problem(503, 'Authentication unavailable')(scope, receive, no_cache)
            if user is None:
                response = problem(401, '请登录或提供有效的 Agentic 用户名和密码')
                return await response(scope, receive, no_cache)
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body.extend(message.get("body", b""))
            if len(body) > 2 * 1024 * 1024:
                return await problem(413, "Request body exceeds 2 MiB")(scope, receive, no_cache)
            if not message.get("more_body", False):
                break
        consumed = False

        async def replay():
            nonlocal consumed
            if not consumed:
                consumed = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()
        scope.setdefault('state', {})['user'] = user
        token = current_user.set(user)
        try:
            await self.app(scope, replay, no_cache)
        finally:
            current_user.reset(token)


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
        return JSONResponse({"message": "语义检索服务暂时不可用，请稍后重试。" if search else "Knowledge library unavailable"}, status_code=503)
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
                profile = app.state.services.profile
                profile.model = ProfileModel(client, config)
                worker = asyncio.create_task(profile.worker())
                try:
                    yield
                finally:
                    worker.cancel()
                    with suppress(asyncio.CancelledError):
                        await worker
        finally:
            await db.close()

    app = FastAPI(title="agentic", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan,
                  redirect_slashes=False)
    @app.exception_handler(Exception)
    async def internal_error(request: Request, exc: Exception):
        logger.error("Unhandled request failure", exc_info=exc)
        return problem(500, "Internal server error")

    app.add_middleware(RequestGuard)
    app.state.services = services

    @app.post('/api/auth/login')
    async def login(request: Request):
        try:
            body = await request.json()
            if not isinstance(body, dict) or set(body) != {'username', 'password'}:
                return problem(400, '请填写用户名和密码')
            result = await request.app.state.services.auth.login(body['username'], body['password'])
        except (ValueError, UnicodeError):
            return problem(400, '登录请求格式无效')
        except Exception:
            logger.error('Login unavailable')
            return problem(503, '登录服务暂时不可用')
        if result is None:
            return problem(401, '用户名或密码错误')
        user, token = result
        response = JSONResponse({'user': user.public()})
        response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, httponly=True, samesite='strict',
                            secure=request.url.scheme == 'https', path='/')
        return response

    @app.get('/api/auth/me')
    async def me(request: Request):
        return {'user': request.state.user.public()}

    @app.post('/api/auth/logout')
    async def logout(request: Request):
        await request.app.state.services.auth.logout(request.headers)
        response = JSONResponse({'loggedOut': True})
        response.delete_cookie(COOKIE, path='/')
        return response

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

    async def vault_response(request, operation):
        try:
            value = await operation(request.app.state.services.keycenter)
            return JSONResponse(jsonable_encoder(value), headers={'Cache-Control': 'no-store'})
        except BadInput as exc:
            return problem(400, str(exc))
        except VaultError as exc:
            return problem(exc.status, str(exc))
        except Exception:
            # Never log vault request bodies, SQL parameters, decrypted data or exception contents.
            logger.error('Keycenter operation failed')
            return problem(503, 'Keycenter unavailable')

    @app.get('/api/keycenter/entries')
    async def vault_entries(request: Request):
        async def action(vault):
            p = request.query_params
            return await vault.search(p.get('query', ''), p.get('kind') or None, p.get('tag') or None,
                                      integer(request, 'limit', 20), integer(request, 'offset', 0))
        return await vault_response(request, action)

    async def vault_body(request, allowed):
        try:
            body = await request.json()
        except (ValueError, UnicodeError):
            raise BadInput('Invalid JSON body') from None
        if not isinstance(body, dict) or set(body) - set(allowed):
            raise BadInput('Invalid credential request fields')
        return body

    @app.post('/api/keycenter/entries')
    async def vault_create(request: Request):
        async def action(vault):
            body = await vault_body(request, ('entry',))
            return await vault.upsert(body.get('entry'))
        return await vault_response(request, action)

    @app.get('/api/keycenter/entries/{identity}')
    async def vault_get(identity: str, request: Request):
        return await vault_response(request, lambda vault: vault.get(identity))

    @app.put('/api/keycenter/entries/{identity}')
    async def vault_update(identity: str, request: Request):
        async def action(vault):
            body = await vault_body(request, ('entry',))
            return await vault.upsert(body.get('entry'), identity)
        return await vault_response(request, action)

    @app.delete('/api/keycenter/entries/{identity}')
    async def vault_delete(identity: str, request: Request):
        async def action(vault):
            return await vault.delete(identity)
        return await vault_response(request, action)

    async def profile_response(request, action):
        try:
            return JSONResponse(jsonable_encoder(await action(request.app.state.services.profile)))
        except BadInput as exc:
            return problem(400, str(exc))
        except ProfileConflict as exc:
            return problem(409, str(exc))
        except ProfileError as exc:
            return problem(503, str(exc))
        except Exception:
            logger.error('Profile operation failed')
            return problem(503, '画像服务暂时不可用')

    async def profile_body(request, allowed):
        try:
            body = await request.json()
        except (ValueError, UnicodeError):
            raise BadInput('Invalid JSON body') from None
        if not isinstance(body, dict) or set(body) - set(allowed):
            raise BadInput('Invalid profile request fields')
        return body

    @app.get('/api/profile/state')
    async def profile_state(request: Request):
        return await profile_response(request, lambda p: p.state())

    @app.post('/api/profile/distill')
    async def profile_distill(request: Request):
        async def action(p):
            body = await profile_body(request, ('enabled',))
            return await p.enqueue(body.get('enabled'))
        return await profile_response(request, action)

    @app.get('/api/profile/items')
    async def profile_items(request: Request):
        async def action(p):
            q = request.query_params
            return await p.list(q.get('query', ''), q.get('category') or None, q.get('status') or None,
                                integer(request, 'limit', 20), integer(request, 'offset', 0))
        return await profile_response(request, action)

    @app.post('/api/profile/items')
    async def profile_create(request: Request):
        async def action(p):
            return await p.put(await profile_body(request, ('topic', 'scope', 'category', 'statement',
                                                           'certainty', 'status', 'core', 'expectedRevision')))
        return await profile_response(request, action)

    @app.get('/api/profile/items/{item_id}')
    async def profile_read(item_id: str, request: Request):
        return await profile_response(request, lambda p: p.read(item_id))

    @app.put('/api/profile/items/{item_id}')
    async def profile_update(item_id: str, request: Request):
        async def action(p):
            return await p.put(await profile_body(request, ('topic', 'scope', 'category', 'statement',
                                                           'certainty', 'status', 'core', 'expectedRevision')), item_id)
        return await profile_response(request, action)

    @app.delete('/api/profile/items/{item_id}')
    async def profile_forget(item_id: str, request: Request):
        async def action(p):
            body = await profile_body(request, ('expectedRevision', 'preventRelearning'))
            return await p.forget(item_id, body.get('expectedRevision'), body.get('preventRelearning', True))
        return await profile_response(request, action)

    @app.get('/api/profile/suppressions')
    async def profile_suppressions(request: Request):
        return await profile_response(request, lambda p: p.suppressions())

    @app.delete('/api/profile/suppressions/{suppression_id}')
    async def profile_unsuppress(suppression_id: str, request: Request):
        return await profile_response(request, lambda p: p.unsuppress(suppression_id))

    @app.post('/api/profile/context')
    async def profile_context(request: Request):
        async def action(p):
            body = await profile_body(request, ('task', 'project', 'maxChars'))
            return await p.bootstrap(body.get('task'), body.get('project'), body.get('maxChars', 6000))
        return await profile_response(request, action)

    @app.get("/api/namespaces")
    async def namespaces(request: Request):
        return await respond(request.app.state.services.store.namespaces)

    @app.get("/api/documents")
    async def documents(request: Request):
        async def action():
            p = request.query_params
            return await request.app.state.services.browse(p.get("namespace") or None, p.get("query", ""),
                                                          integer(request, "limit", 20), integer(request, "offset", 0),
                                                          p.get("sort"), p.get("order", "desc"), p.get("format", "all"),
                                                          p.get("mode", "semantic"))
        return await respond(action, search=True)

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
