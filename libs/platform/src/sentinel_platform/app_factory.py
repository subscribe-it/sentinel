"""create_app(): one place for middleware, error handlers, health and routers."""

from fastapi import APIRouter, FastAPI

from sentinel_platform.errors import setup_error_handlers


def create_app(title: str, routers: list[APIRouter], version: str = "0.1.0") -> FastAPI:
    app = FastAPI(title=title, version=version)
    setup_error_handlers(app)

    @app.get("/health", tags=["ops"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    for router in routers:
        app.include_router(router)
    return app
