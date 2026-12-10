"""Offset/limit with le=100 and allowlisted sort fields."""

from collections.abc import Mapping

from pydantic import BaseModel, Field

from sentinel_platform.errors import DomainError


class InvalidSort(DomainError):
    status = 400
    title = "Bad request"


class PageParams(BaseModel):
    offset: int = Field(0, ge=0)
    limit: int = Field(24, ge=1, le=100)


class PageInfo(BaseModel):
    offset: int
    limit: int
    total: int


class Page[T](BaseModel):
    data: list[T]
    pagination: PageInfo


def parse_sort(
    value: str | None,
    allowed: Mapping[str, str],
    default: str | None = None,
) -> list[tuple[str, bool]]:
    """Parse ``-field,field`` into (column, descending) pairs, rejecting unknown fields."""
    raw = value if value is not None else default
    if raw is None or not raw.strip():
        return []

    sort: list[tuple[str, bool]] = []
    for token in raw.split(","):
        field = token.strip()
        if not field:
            continue
        descending = field.startswith("-")
        name = field[1:] if descending else field
        if name not in allowed:
            names = ", ".join(sorted(allowed))
            raise InvalidSort(f"unknown sort field {name!r}; allowed: {names}")
        sort.append((allowed[name], descending))
    return sort
