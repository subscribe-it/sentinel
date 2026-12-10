"""Serve one agent over A2A (Agent Card + task endpoints)."""

import uvicorn
from google.adk.a2a.utils.agent_to_a2a import to_a2a

from sentinel_agent_runtime.build import build_agent
from sentinel_agent_runtime.settings import RuntimeSettings
from sentinel_agent_runtime.spec import load_spec


def main() -> None:
    settings = RuntimeSettings()
    spec = load_spec(settings.agent_spec)
    app = to_a2a(build_agent(spec, settings), host=settings.host, port=settings.port)
    uvicorn.run(app, host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
