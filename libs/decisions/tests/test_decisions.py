import json
from types import SimpleNamespace

import pytest
from pydantic import TypeAdapter, ValidationError

from sentinel_decisions import Choice, Decision, Noul, Question, Route, Score, route
from sentinel_decisions.providers.local_llm import LocalLLMProvider


def test_route_threshold() -> None:
    d = Decision(question_id="severity", value="high", confidence=0.91, provider="t")
    assert route(d, 0.9) is Route.AUTO
    assert route(d, 0.95) is Route.ESCALATE


def test_question_union_parses_by_kind() -> None:
    q = TypeAdapter(Question).validate_python({"kind": "noul", "id": "attack", "statement": "x"})
    assert isinstance(q, Noul)


def test_score_range_validated() -> None:
    with pytest.raises(ValidationError):
        Score(id="risk", prompt="p", rubric="r", minimum=10, maximum=5)


async def test_local_llm_provider_drops_invalid_choice() -> None:
    answers = {
        "answers": [
            {"question_id": "severity", "value": "catastrophic", "confidence": 0.99},
            {"question_id": "attack", "value": 0.8, "confidence": 0.7},
        ]
    }

    async def fake_completion(**kwargs: object) -> SimpleNamespace:
        assert "untrusted" in kwargs["messages"][1]["content"]  # type: ignore[index]
        message = SimpleNamespace(content=json.dumps(answers))
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    provider = LocalLLMProvider("sentinel-decisions", "http://litellm:4000", "k", fake_completion)
    questions: list[Question] = [
        Choice(id="severity", prompt="Severity?", options=["low", "high"]),
        Noul(id="attack", statement="This traffic is an attack"),
    ]
    decisions = await provider.decide("GET /wp-login.php x500", questions)
    assert [d.question_id for d in decisions] == ["attack"]
