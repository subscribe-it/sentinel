# Architecture

Sentinel is an **agentic security harness**: deterministic security tools produce facts,
a fast decision layer triages them, and specialised LLM agents correlate, explain and
propose. Humans approve anything risky.

## Loop

1. **Collect** - tools and connectors gather data without AI (scans, uptime, checksums, logs).
2. **Assess** - rules + the decision layer (`libs/decisions`: Jev or a local model) classify
   severity with a confidence score. High confidence -> automatic classification; low ->
   escalation.
3. **Understand** - only escalated or important events wake LLM agents (Google ADK), which
   read data through MCP tools and hand work to each other over A2A.
4. **Act** - plain-language report and step-by-step fix; allowlisted reversible actions only
   after approval (OPA policies, audit log).
5. **Verify** - the next scan confirms the fix and closes the incident.

## Components

| Concern | Choice | ADR |
|---|---|---|
| Deterministic first | tools work with no model | 0010 |
| MCP + A2A traffic, auth, per-agent tool rules | agentgateway | 0006 |
| Models, budgets, self-hosted LLMs | LiteLLM proxy (+ Ollama/vLLM) | 0007 |
| Agent framework, A2A server | Google ADK | 0008 |
| Fast typed decisions | decision layer, Jev adapter optional | 0009 |
| Async messaging, outbox | Redis Streams | 0002, 0005 |
| Identity | Keycloak | 0003 |
| Tenant isolation | Postgres RLS | 0004 |

## Open-core boundary

| Public (this repo, AGPL) | Commercial (private) |
|---|---|
| agent runtime + `agent.yaml` format, 2 agents (external auditor, reporter) | premium agents: correlation, checkout guard, platform auditors |
| MCP scan server (read-only), gateway configs | MCP servers for collectors, CrowdSec, platform connectors |
| decision layer interface, local provider, Jev adapter | tuned prompts, evaluation sets, playbooks |
| OPA policies, audit log, autonomy levels | WordPress / PrestaShop / Shoper / Next.js connectors |
| Angular panel, React status page | multi-tenant SaaS, billing, managed models |
