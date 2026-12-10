"""Entrypoint. Routers are discovered from ``sentinel_api.modules.<name>.api``."""

from sentinel_api.settings import ApiSettings
from sentinel_platform.app_factory import create_app

app = create_app(ApiSettings(), title="Sentinel API", modules_package="sentinel_api.modules")
