"""Question and decision types, modelled on typed-decision APIs (choice, score, true/false)."""

from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator


class _Base(BaseModel):
    id: str = Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")


class Choice(_Base):
    kind: Literal["choice"] = "choice"
    prompt: str
    options: list[str] = Field(min_length=2)


class Score(_Base):
    kind: Literal["score"] = "score"
    prompt: str
    rubric: str
    minimum: int = 0
    maximum: int = 100

    @model_validator(mode="after")
    def _range(self) -> "Score":
        if self.minimum >= self.maximum:
            raise ValueError("minimum must be lower than maximum")
        return self


class Noul(_Base):
    """Is the statement true? Answer is a probability 0-1."""

    kind: Literal["noul"] = "noul"
    statement: str


Question = Annotated[Choice | Score | Noul, Field(discriminator="kind")]


class Decision(BaseModel):
    question_id: str
    value: str | float
    confidence: float = Field(ge=0, le=1)
    probabilities: dict[str, float] | None = None
    provider: str
