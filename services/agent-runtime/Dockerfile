# syntax=docker/dockerfile:1
FROM python:3.12-slim AS base
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
WORKDIR /app
COPY pyproject.toml uv.lock* ./
COPY libs ./libs
COPY services/agent-runtime ./services/agent-runtime
RUN uv sync --frozen --no-dev --package sentinel-agent-runtime

FROM python:3.12-slim
RUN useradd --create-home --uid 10001 app
WORKDIR /app
COPY --from=base /app /app
ENV PATH="/app/.venv/bin:$PATH"
USER app
# Mount the agent definition at /agent/agent.yaml
ENV AGENT_SPEC=/agent/agent.yaml
CMD ["python", "-m", "sentinel_agent_runtime"]
