from typing import Protocol

from sentinel_decisions.questions import Decision, Question


class DecisionProvider(Protocol):
    name: str

    async def decide(self, state: str, questions: list[Question]) -> list[Decision]: ...
