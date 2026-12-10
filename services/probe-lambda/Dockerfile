# syntax=docker/dockerfile:1
FROM python:3.12-slim AS base
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
WORKDIR /app
# Build context: repository root
COPY pyproject.toml uv.lock* ./
COPY libs ./libs
COPY services/probe-lambda ./services/probe-lambda
RUN uv sync --frozen --no-dev --package sentinel-probe-lambda || uv sync --no-dev --package sentinel-probe-lambda

FROM python:3.12-slim
RUN useradd --create-home --uid 10001 app
WORKDIR /app
COPY --from=base /app /app
ENV PATH="/app/.venv/bin:$PATH"
USER app
CMD ["python", "-c", "print('Lambda image: use deploy/terraform/aws-probe')"]
