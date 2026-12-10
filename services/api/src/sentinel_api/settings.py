"""API service settings."""

from sentinel_platform.settings import ServiceSettings


class ApiSettings(ServiceSettings):
    SERVICE_NAME: str = "sentinel-api"
