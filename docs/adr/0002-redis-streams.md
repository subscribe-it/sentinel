# Redis Streams as message bus

- Status: accepted
- Date: 2026-12-10

## Decision

Consumer groups, acknowledgements and pending-entry recovery are enough at this scale; Redis is also needed for cache and rate limiting. Kafka/NATS would be extra operations.
