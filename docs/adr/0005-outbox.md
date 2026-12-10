# Transactional outbox

- Status: accepted
- Date: 2026-12-10

## Decision

Messages are written in the same transaction as state; a relay publishes them. Avoids orphan orders and stuck pending scans.
