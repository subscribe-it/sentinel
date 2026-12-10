# LiteLLM proxy as the model gateway

- Status: accepted
- Date: 2026-12-10

## Decision

One OpenAI-compatible endpoint for hosted models and Ollama/vLLM, virtual keys and budgets per agent, fallbacks. Agents reference model aliases, never providers. Risk: malicious releases reached PyPI in 2026 - use pinned images/digests.
