# Sentinel

Open-source security & uptime monitor for websites (WordPress first), built with
**FastAPI**, **PostgreSQL**, **Redis Streams**, **Keycloak**, **Angular**, **React** and an
**MCP server** for AI agents. Self-hosted with one `docker compose up`.

> Status: early development (stage 1). Licensed under **AGPL-3.0**.

## What it does (stage 1)

- **Passive security scan** of a verified domain: TLS/certificate, security headers,
  exposed files (`.env`, `.git`, backups), WordPress fingerprint, checkout script baseline.
  Result: grade A–F, findings sorted by severity, each with a fix.
- **Uptime monitoring** every minute, alert after 3 failed checks, recovery alert with downtime.
- **Notifications**: Telegram (Discord / WhatsApp planned behind a common interface).
- **MCP server (read-only)**: ask an AI agent "what happened on my sites last night?".
- **Optional remote probes** on AWS Lambda (same probe library), reports in S3.
  Without AWS keys everything runs locally.

## Architecture

```
               Traefik (TLS, routing)
                 │
   ┌─────────────┼──────────────────────────┐
   │             │                          │
 panel-angular  status-react         Keycloak (OIDC)
   │                                         │ JWT (JWKS, verified in every service)
   ▼                                         ▼
 sentinel-api (FastAPI) ──outbox──▶ Redis Streams ──▶ sentinel-worker
   │   202 + status                                   ├─ scan orchestrator (state machine)
   ▼                                                  ├─ uptime scheduler
 PostgreSQL (schema per service, Row-Level Security)  ├─ outbox relay
   ▲                                                  └─ notifier (Telegram)
   └── sentinel-mcp (read-only tools for AI agents)
                         optional: probe-lambda (AWS) ─▶ reports to API
```

More: [docs/architecture.md](docs/architecture.md), decisions in [docs/adr](docs/adr),
threat model in [docs/threat-model.md](docs/threat-model.md).

## Repository layout

| Path | What |
|---|---|
| `libs/platform` | shared SDK: errors (RFC 7807), auth (Keycloak JWT), pagination, HTTP client, logging, DB (UoW, RLS), messaging (Redis Streams, outbox) |
| `libs/probes` | scan & uptime checks, runnable in the worker **and** in AWS Lambda |
| `libs/contracts` | Pydantic message & event contracts |
| `services/api` | FastAPI: sites, domain verification, scans, reports, uptime |
| `services/worker` | scan orchestrator, uptime scheduler, outbox relay, notifier |
| `services/mcp-server` | read-only MCP server for AI agents |
| `services/probe-lambda` | AWS Lambda entrypoint for `libs/probes` |
| `web/panel-angular` | admin panel (Angular) |
| `web/status-react` | public status page (React) |
| `deploy/compose` | Docker Compose for self-hosting |
| `deploy/terraform/aws-probe` | optional Terraform module for remote probes |
| `lab` | intentionally vulnerable WordPress for testing (never expose publicly) |
| `docs` | architecture, ADRs, threat model, roadmap |

## Quick start (self-host)

```bash
cp deploy/compose/.env.example deploy/compose/.env
docker compose -f deploy/compose/docker-compose.yml up -d
```

## Development

```bash
uv sync --all-packages       # Python workspace
uv run pytest                # tests
uv run ruff check . && uv run mypy .
```

## Responsible use

Sentinel scans only **domains you have verified** (DNS TXT record). Scans are passive and
rate-limited and send a `User-Agent: Sentinel/<version>` header.

## License

AGPL-3.0. A hosted commercial version is developed separately.
