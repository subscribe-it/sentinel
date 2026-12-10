# Gateways

| Folder | Component | Role |
|---|---|---|
| `agentgateway/` | [agentgateway](https://agentgateway.dev) (Rust, AAIF / Linux Foundation) | MCP and A2A traffic: one entry point for all MCP servers, JWT from Keycloak, CEL authorization per agent |
| `litellm/` | [LiteLLM proxy](https://docs.litellm.ai) | one OpenAI-compatible API for hosted models and Ollama/vLLM, virtual keys and budgets per agent, fallbacks |

Pin image versions (digests in production). The configs follow the projects' docs as of
2026-12 but are **not yet validated end-to-end**: check them against the official references
before the first deploy (`docs/adr/0006`, `docs/adr/0007`).
