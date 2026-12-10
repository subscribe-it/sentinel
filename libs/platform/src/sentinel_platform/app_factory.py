"""create_app(): one place for logging, middleware, error handlers, health, routers and lifespan."""

import importlib
import importlib.util
import pkgutil
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from types import ModuleType

from fastapi import APIRouter, FastAPI
from starlette.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from sentinel_platform.errors import error_response, setup_error_handlers
from sentinel_platform.logging import RequestContextMiddleware, configure_logging
from sentinel_platform.settings import ServiceSettings

LifespanHook = Callable[[FastAPI], AbstractAsyncContextManager[None]]

_CORS_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"]
_CORS_HEADERS = ["Authorization", "Content-Type", "X-Request-ID"]


class _UnhandledErrorMiddleware:
    """Turns any escaped exception into a 500/503 problem response *inside* CORS.

    Starlette's own handler for ``Exception`` sits outside all user middleware, so responses it
    builds would miss the CORS headers and the browser would hide the real status from the client.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def tracking_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, tracking_send)
        except Exception as exc:
            if started:
                raise
            await error_response(scope["path"], exc)(scope, receive, send)


def _discover_routers(package_name: str) -> list[APIRouter]:
    """Include ``<package>.<module>.api.router`` for each sub-package, sorted by name."""
    package = importlib.import_module(package_name)
    routers: list[APIRouter] = []
    for info in sorted(pkgutil.iter_modules(package.__path__), key=lambda i: i.name):
        if not info.ispkg:
            continue
        api_name = f"{package_name}.{info.name}.api"
        if importlib.util.find_spec(api_name) is None:
            continue
        module: ModuleType = importlib.import_module(api_name)
        router = getattr(module, "router", None)
        if router is None:
            continue  # api.py stub without a router yet
        if not isinstance(router, APIRouter):
            raise TypeError(f"{api_name} 'router' must be an APIRouter")
        routers.append(router)
    return routers


def _make_lifespan(
    hooks: Sequence[LifespanHook],
) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with AsyncExitStack() as stack:  # exits in reverse order
            for hook in hooks:
                await stack.enter_async_context(hook(app))
            yield

    return lifespan


def create_app(
    settings: ServiceSettings,
    *,
    title: str,
    routers: Sequence[APIRouter] = (),
    modules_package: str | None = None,
    lifespan_hooks: Sequence[LifespanHook] = (),
) -> FastAPI:
    if settings.CORS_ENABLED and "*" in settings.CORS_ORIGINS:
        raise ValueError("CORS_ORIGINS must list explicit origins, not '*', when CORS is enabled")

    configure_logging(settings)
    docs_enabled = settings.ENV != "prod"
    app = FastAPI(
        title=title,
        version=settings.VERSION,
        debug=False,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
        lifespan=_make_lifespan(lifespan_hooks),
    )
    setup_error_handlers(app)

    # Starlette wraps in reverse order of add: the last one added is the outermost.
    app.add_middleware(_UnhandledErrorMiddleware)
    app.add_middleware(RequestContextMiddleware)
    if settings.CORS_ENABLED:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.CORS_ORIGINS,
            allow_credentials=True,
            allow_methods=_CORS_METHODS,
            allow_headers=_CORS_HEADERS,
            expose_headers=["X-Request-ID"],
        )

    @app.get("/health", tags=["ops"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    for router in routers:
        app.include_router(router)
    if modules_package is not None:
        for router in _discover_routers(modules_package):
            app.include_router(router)
    return app
