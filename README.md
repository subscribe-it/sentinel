# Sentinel

**Open-source agentic security harness for websites.** Deterministic security checks
(uptime, passive scans, file integrity, checkout script monitoring) run without any LLM;
specialised AI agents work **on top of their results**: they correlate, prioritise, explain
and propose fixes. Agents use tools through **MCP**, talk to each other through **A2A**,
and run on hosted models or **self-hosted** ones (Ollama / vLLM).

> Status: early development. License: **AGPL-3.0**. A hosted commercial edition is developed
> separately (open core).

## Principles

1. **Deterministic first, agent on top.** Everything code can do, code does. The system works
   with no model at all.
2. **One agent, one job.** Agents are declared in `agents/<name>/agent.yaml`
   (model, MCP tools, triggers, hand-offs, autonomy, budget).
3. **Agents never touch servers.** They read Sentinel's data through MCP tools; every tool
   call passes a policy; risky actions are proposals a human approves.
4. **Open standards, proven components.** We build the security tools; agent plumbing comes
   from established open-source projects.

## Architecture

```
 human (Angular panel) ── approvals, autonomy levels, audit log
        │
 agents (Google ADK, one container per agent.yaml) ◄──A2A──► customer's self-hosted agents
        │ MCP                         │ models
        ▼                             ▼
 agentgateway (MCP + A2A, JWT, CEL)   LiteLLM proxy (API models, Ollama/vLLM, budgets)
        │                             └─ decision layer: Jev adapter / local structured LLM
        ▼
 MCP servers (mcp/*)  ──►  sentinel-api (FastAPI) + worker ──► Postgres (RLS), Redis Streams
                                  ▲
                     deterministic tools: passive scan, uptime (VPS + AWS Lambda probe),
                     TLS, headers, exposed files, checkout scripts, notifications (Telegram)
```

| Layer | Component | Where |
|---|---|---|
| Security tools | FastAPI API, worker, probes | `services/api`, `services/worker`, `libs/probes`, `services/probe-lambda` |
| Tools for agents | MCP servers | `mcp/scan-server` |
| Agents | Google ADK runtime + declarative specs | `services/agent-runtime`, `agents/` |
| Agent traffic & policy | agentgateway (MCP, A2A, JWT, CEL) | `gateway/agentgateway` |
| Models & budgets | LiteLLM proxy (API + Ollama/vLLM) | `gateway/litellm` |
| Fast typed decisions | decision questions: Jev adapter or local LLM | `libs/decisions` |
| Proposal rules | Open Policy Agent | `policies/opa` |
| Identity | Keycloak (OIDC, client credentials for agents) | `deploy/compose/keycloak` |
| UI | Angular panel, React status page | `web/` |

Details: [docs/architecture.md](docs/architecture.md), decisions in [docs/adr](docs/adr),
[coverage map (OWASP / MITRE ATT&CK)](docs/coverage-map.md),
[threat model](docs/threat-model.md).

## Quick start (self-host)

```bash
cp deploy/compose/.env.example deploy/compose/.env
docker compose -f deploy/compose/docker-compose.yml up -d                       # core
docker compose -f deploy/compose/docker-compose.yml --profile agents up -d      # + agents
docker compose -f deploy/compose/docker-compose.yml --profile local-llm up -d   # + Ollama
```

## Development

```bash
uv sync --all-packages
uv run pytest
uv run ruff check . && uv run lint-imports
```

## Responsible use

Sentinel scans only **domains you have verified** (DNS TXT). Scans are passive and
rate-limited and identify themselves with `User-Agent: Sentinel/<version>`.

## License

AGPL-3.0.
