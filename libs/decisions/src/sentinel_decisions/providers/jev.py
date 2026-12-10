"""Adapter for Jev (TypeSafe AI, https://typesafe.ai/) - typed decisions with probabilities.

Disabled by default. Before enabling: confirm the request/response schema in
https://docs.typesafe.ai/, data retention and self-hosting options, and run the evaluation
set (docs/adr/0009). Sensitive data must be masked before it leaves the server.
"""

from sentinel_decisions.questions import Decision, Question


class JevProvider:
    name = "jev"

    def __init__(self, api_url: str, api_key: str) -> None:
        self._api_url, self._api_key = api_url, api_key

    async def decide(self, state: str, questions: list[Question]) -> list[Decision]:
        raise NotImplementedError(
            "Map Choice/Score/Noul to the Jev API once its schema is confirmed"
        )
