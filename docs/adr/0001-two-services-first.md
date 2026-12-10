# Start with two services (api, worker)

- Status: accepted
- Date: 2026-12-10

## Decision

Microservices from day one add distributed-systems cost before there is a reason. We start with api + worker connected by Redis Streams and a shared SDK; new services are extracted only with a concrete reason, recorded as a new ADR.
