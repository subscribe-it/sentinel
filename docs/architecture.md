# Architecture

See README diagram. Patterns: modular services with clear boundaries, async request-reply
(202 + status), transactional outbox, idempotent consumers with monotonic statuses, DLQ,
JWT verified locally in every service (JWKS cache), Row-Level Security per tenant.

## Open-core boundary

| Public (this repo, AGPL) | Commercial (separate, private) |
|---|---|
| passive scan, uptime, Telegram alerts | server collector, CrowdSec/Docker integration |
| read-only MCP server | AI agent with proposals, approvals, policies (OPA) |
| Angular panel, React status page | incident correlation, checkout tamper alerts |
| optional AWS probe module | WordPress connector plugin, backup verification |
| single-tenant self-host | multi-tenant SaaS, billing |
