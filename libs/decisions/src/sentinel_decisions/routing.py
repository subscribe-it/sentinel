"""Confidence-based routing: decide automatically or escalate to an LLM agent / human.

Automatic decisions only ever classify or prioritise. They never trigger actions on servers.
"""

from enum import StrEnum

from sentinel_decisions.questions import Decision


class Route(StrEnum):
    AUTO = "auto"
    ESCALATE = "escalate"


def route(decision: Decision, threshold: float) -> Route:
    if not 0 < threshold <= 1:
        raise ValueError("threshold must be in (0, 1]")
    return Route.AUTO if decision.confidence >= threshold else Route.ESCALATE
