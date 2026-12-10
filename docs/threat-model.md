# Threat model (STRIDE) - draft

| Threat | Example | Mitigation |
|---|---|---|
| Spoofing | fake probe reports | client credentials per probe, Keycloak |
| Tampering | modified scan results | auth on ingest, audit log |
| Repudiation | who triggered a scan | audit log with user/client id |
| Information disclosure | tenant A reads tenant B | RLS + contract tests |
| Denial of service | scan abuse | rate limits, verified domains only |
| Elevation of privilege | prompt injection via logs into MCP agent | read-only tools, untrusted-data marking |
