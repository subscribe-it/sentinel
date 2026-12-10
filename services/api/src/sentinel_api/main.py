"""Entrypoint. Routers are added per module (sites, scans, uptime, reports)."""

from sentinel_platform.app_factory import create_app

app = create_app(title="Sentinel API", routers=[])
