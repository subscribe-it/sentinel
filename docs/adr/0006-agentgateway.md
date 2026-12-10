# agentgateway for MCP and A2A traffic

- Status: accepted
- Date: 2026-12-10

## Decision

Agents reach tools and each other through agentgateway (Rust, hosted by the Agentic AI Foundation under the Linux Foundation). It federates MCP servers behind one endpoint, verifies Keycloak JWTs and enforces per-agent CEL rules, so authorization is not re-implemented in every MCP server. Risk: young project (2025) - pin versions, test configs in the lab.
