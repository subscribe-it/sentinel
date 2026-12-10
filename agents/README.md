# Agents

One folder per agent, one `agent.yaml` per folder. The runtime (`services/agent-runtime`)
loads it, builds a Google ADK agent and serves it over A2A.

| Field | Meaning |
|---|---|
| `name` | slug, also the A2A agent name |
| `role`, `description` | shown in the panel and in the Agent Card |
| `model` | model **alias** from `gateway/litellm/config.yaml` (API model or Ollama) |
| `instructions` | the agent's job; guardrails are prepended by the runtime |
| `tools` | MCP tool names it may call (also enforced by agentgateway CEL rules) |
| `triggers` | `event:<stream>`, `schedule:"<cron>"`, `a2a` |
| `handoff` | agents it may delegate to over A2A (explicit graph, no loops) |
| `autonomy` | `read_only` / `propose_only` / `auto_safe` |
| `budget` | token and run limits (also enforced by LiteLLM virtual keys) |

Shipped in the open-source edition: `external-auditor`, `reporter`.
