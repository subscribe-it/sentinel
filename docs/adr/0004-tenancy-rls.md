# Tenant isolation with Row-Level Security

- Status: accepted
- Date: 2026-12-10

## Decision

Repositories require tenant_id in their signatures and Postgres RLS enforces it; contract test: object of another tenant -> 404 (OWASP API1 / BOLA).
