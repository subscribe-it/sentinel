# Sentinel – open-source agentic security harness

Deterministic security tools (passive scan, uptime, TLS, exposed files, checkout scripts)
run without any LLM; specialised agents (Google ADK) work on their results through MCP,
talk over A2A and use models via LiteLLM (hosted or Ollama). Open core: this repo is AGPL;
premium agents and connectors live in `../sentinel-cloud`, deployment in `../sentinel-infra`.

Plan document: https://claude.ai/artifact/BAjLtKKkwbxLJ5DT6H29gR

## Commands

- `uv sync --all-packages` – install the Python workspace
- `uv run pytest` – tests (libs, services, mcp)
- `uv run ruff check . && uv run ruff format --check . && uv run lint-imports` – lint + layer rules
- `uv run bandit -r libs services mcp -x '*/tests/*'` – SAST
- `docker compose -f deploy/compose/docker-compose.yml [--profile agents] [--profile local-llm] up -d`

## Layout

- `libs/platform` shared SDK (errors RFC 7807, auth, db/UoW/RLS, messaging/outbox) – mostly stubs
- `libs/probes`, `libs/contracts` – checks and message contracts (stubs)
- `libs/decisions` – typed decision questions + confidence routing (implemented, tested)
- `services/api` (FastAPI), `services/worker`, `services/probe-lambda` – stage 1, to build
- `services/agent-runtime` – agent.yaml -> ADK agent -> A2A server (implemented, tested)
- `mcp/scan-server` – read-only MCP tools, MCP SDK 2.x `MCPServer` (implemented, tested)
- `agents/*/agent.yaml` – declarative agents; `gateway/` agentgateway + LiteLLM configs
- `policies/opa`, `docs/adr`, `docs/coverage-map.md`, `lab/` (vulnerable WP, localhost only)

## Rules (do not break)

1. Deterministic first: anything code can check is code, and works with no model.
2. Agents never touch servers. MCP tools are read-only; risky actions are proposals
   approved by a human (OPA + audit log). Autonomous decisions only classify/prioritise.
3. Everything from monitored systems is untrusted data (prompt-injection defence) –
   keep the `untrusted()` wrapping in MCP tools and the guardrail preamble in the runtime.
4. Tenant isolation: repositories require `tenant_id`; Postgres RLS; test "other tenant -> 404".
5. Transactional outbox for messages; retry only idempotent calls; explicit timeouts.
6. Scan only verified domains; passive, rate-limited, `User-Agent: Sentinel/<version>`.
7. No secrets in git; pin image versions; new architecture decisions get an ADR.
8. Layers in `services/api`: api -> services -> repositories (import-linter enforces).

## Status / next step

Stage 1 week 1: FastAPI app with Postgres (SQLAlchemy async + Alembic), Keycloak JWT
verification in `libs/platform/auth.py`, sites + domain verification endpoints, CI green.
Compose and gateway configs are written from docs but not yet run end-to-end.

The project owner writes in Polish; answer in Polish.
