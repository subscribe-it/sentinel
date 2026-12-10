# Threat model (STRIDE) - draft

| Threat | Example | Mitigation |
|---|---|---|
| Spoofing | fake probe reports, rogue self-hosted agent | client credentials per probe/agent (Keycloak), revocation |
| Tampering | modified scan results | auth on ingest, audit log |
| Repudiation | who approved an action | audit log: prompt, tool calls, decision, approver |
| Information disclosure | tenant A reads tenant B; data sent to hosted LLM | RLS + contract tests; masking in gateway; self-hosted models |
| Denial of service | scan abuse, runaway agent costs | verified domains, rate limits, LiteLLM budgets |
| Elevation of privilege | prompt injection via logs/pages; escalation through another agent | untrusted-data marking, read-only MCP tools, per-agent CEL rules, permissions not passed over A2A, OPA |
