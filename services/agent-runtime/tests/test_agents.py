from pathlib import Path

import pytest
from google.adk.a2a.utils.agent_to_a2a import to_a2a
from pydantic import ValidationError

from sentinel_agent_runtime.build import build_agent
from sentinel_agent_runtime.settings import RuntimeSettings
from sentinel_agent_runtime.spec import AgentSpec, load_spec

AGENTS = sorted((Path(__file__).parents[3] / "agents").glob("*/agent.yaml"))


@pytest.mark.parametrize("path", AGENTS, ids=lambda p: p.parent.name)
def test_shipped_agents_are_valid_and_build(path: Path) -> None:
    spec = load_spec(path)
    agent = build_agent(spec, RuntimeSettings(litellm_key="test", mcp_token="test"))
    assert agent.name == spec.name.replace("-", "_")
    assert to_a2a(agent) is not None  # A2A app (Agent Card + endpoints) builds


def test_shipped_agents_exist() -> None:
    assert {p.parent.name for p in AGENTS} >= {"reporter", "external-auditor"}


def test_self_handoff_rejected() -> None:
    with pytest.raises(ValidationError):
        AgentSpec.model_validate(
            {
                "name": "loop",
                "role": "r",
                "description": "d",
                "model": "m",
                "instructions": "i",
                "handoff": ["loop"],
                "budget": {"max_tokens_per_run": 1, "max_runs_per_day": 1},
            }
        )


def test_unknown_trigger_rejected() -> None:
    with pytest.raises(ValidationError):
        AgentSpec.model_validate(
            {
                "name": "x",
                "role": "r",
                "description": "d",
                "model": "m",
                "instructions": "i",
                "triggers": ["cron 5"],
                "budget": {"max_tokens_per_run": 1, "max_runs_per_day": 1},
            }
        )
