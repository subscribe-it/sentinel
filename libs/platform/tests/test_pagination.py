import pytest
from pydantic import ValidationError

from sentinel_platform.pagination import InvalidSort, Page, PageInfo, PageParams, parse_sort

ALLOWED = {"createdAt": "created_at", "name": "name"}


def test_page_params_defaults_and_validation() -> None:
    assert PageParams() == PageParams(offset=0, limit=24)

    with pytest.raises(ValidationError):
        PageParams(limit=101)
    with pytest.raises(ValidationError):
        PageParams(offset=-1)
    with pytest.raises(ValidationError):
        PageParams(limit=0)


def test_parse_sort_maps_api_names_and_direction() -> None:
    assert parse_sort("-createdAt,name", ALLOWED) == [("created_at", True), ("name", False)]
    assert parse_sort(" name , -createdAt ", ALLOWED) == [("name", False), ("created_at", True)]


def test_parse_sort_uses_default_only_when_value_is_missing() -> None:
    assert parse_sort(None, ALLOWED) == []
    assert parse_sort(None, ALLOWED, default="-createdAt") == [("created_at", True)]
    assert parse_sort("", ALLOWED, default="-createdAt") == []


def test_parse_sort_rejects_unknown_field_with_allowed_names() -> None:
    with pytest.raises(InvalidSort) as excinfo:
        parse_sort("createdAt,password", ALLOWED)

    exc = excinfo.value
    assert exc.status == 400
    assert exc.title == "Bad request"
    assert "password" in str(exc)
    assert "createdAt" in str(exc)
    assert "name" in str(exc)


def test_page_serialises_data_with_pagination() -> None:
    page = Page[int](data=[1, 2], pagination=PageInfo(offset=0, limit=24, total=2))

    assert page.model_dump() == {
        "data": [1, 2],
        "pagination": {"offset": 0, "limit": 24, "total": 2},
    }
