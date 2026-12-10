# Decision layer before LLM agents

- Status: accepted
- Date: 2026-12-10

## Decision

Typed questions (choice, score, true/false) answered with a confidence. Above a threshold the classification is automatic; below it escalates. Providers: Jev (TypeSafe AI, optional, hosted API) or a local model with strict JSON. Thresholds are set from an evaluation set of lab incidents (accuracy, calibration, cost, latency). Automatic decisions only classify and prioritise; they never act on servers.
