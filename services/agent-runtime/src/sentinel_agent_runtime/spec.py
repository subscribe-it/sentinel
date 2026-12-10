"""agent.yaml schema. One agent = one job; everything else is configuration."""

from enum import StrEnum
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, field_validator


class Autonomy(StrEnum):
    READ_ONLY = "read_only"  # reads data, writes reports
    PROPOSE_ONLY = "propose_only"  # may create proposals a human approves
    AUTO_SAFE = "auto_safe"  # may run allowlisted, reversible actions (policy-checked)


class Budget(BaseModel):
    max_tokens_per_run: int = Field(gt=0, le=200_000)
    max_runs_per_day: int = Field(gt=0, le=10_000)


class AgentSpec(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9-]{1,40}$")
    role: str
    description: str
    model: str  # alias defined in gateway/litellm/config.yaml
    instructions: str
    tools: list[str] = Field(default_factory=list)
    triggers: list[str] = Field(default_factory=list)
    handoff: list[str] = Field(default_factory=list)
    autonomy: Autonomy = Autonomy.READ_ONLY
    budget: Budget

    @field_validator("triggers")
    @classmethod
    def _triggers(cls, value: list[str]) -> list[str]:
        for trigger in value:
            if not trigger.startswith(("event:", "schedule:", "a2a")):
                raise ValueError(f"unknown trigger type: {trigger}")
        return value

    @field_validator("handoff")
    @classmethod
    def _no_self_handoff(cls, value: list[str], info: object) -> list[str]:
        name = getattr(info, "data", {}).get("name")
        if name in value:
            raise ValueError("an agent cannot hand off to itself")
        return value


def load_spec(path: str | Path) -> AgentSpec:
    return AgentSpec.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))
