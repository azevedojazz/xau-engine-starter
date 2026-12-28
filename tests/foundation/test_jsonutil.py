import json
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import Enum

import pytest
from pydantic import BaseModel

from xau.jsonutil import NullValueError, dumps, error_body, to_jsonable

T = datetime(2026, 12, 10, 20, 41, 7, tzinfo=UTC)


class Color(Enum):
    RED = "red"


@dataclass
class DC:
    when: datetime
    when_brt: datetime


class PM(BaseModel):
    x: int
    asof_utc: datetime


def test_datetimes_and_brt() -> None:
    out = to_jsonable({"a_utc": T, "asof_brt": T, "nested": [{"t_brt": T}]})
    assert out == {
        "a_utc": "2026-12-10T20:41:07Z",
        "asof_brt": "2026-12-10T17:41:07-03:00",
        "nested": [{"t_brt": "2026-12-10T17:41:07-03:00"}],
    }


def test_types() -> None:
    out = to_jsonable(
        {
            "e": Color.RED,
            "d": date(2026, 12, 1),
            "dec": Decimal("1.5"),
            "s": {3, 1},
            "t": (1, 2),
            "dc": DC(T, T),
        }
    )
    assert out["e"] == "red" and out["d"] == "2026-12-01" and out["dec"] == 1.5
    assert out["s"] == [1, 3] and out["t"] == [1, 2]
    assert out["dc"] == {"when": "2026-12-10T20:41:07Z", "when_brt": "2026-12-10T17:41:07-03:00"}
    assert to_jsonable(PM(x=1, asof_utc=T)) == {"x": 1, "asof_utc": "2026-12-10T20:41:07Z"}
    with pytest.raises(TypeError):
        to_jsonable({"x": object()})


def test_none_is_refused_in_strict_and_replaced_in_prod(caplog: pytest.LogCaptureFixture) -> None:
    with pytest.raises(NullValueError, match=r"\$\.a\.b"):
        to_jsonable({"a": {"b": None}})
    with pytest.raises(NullValueError):
        to_jsonable([float("nan")])
    assert to_jsonable({"a": None, "b": float("inf")}, strict=False) == {"a": "missing", "b": "missing"}
    assert "null_replaced_with_missing" in caplog.text


def test_naive_datetime_refused() -> None:
    with pytest.raises(ValueError):
        to_jsonable({"t": datetime(2026, 1, 1)})  # noqa: DTZ001


def test_dumps_is_deterministic_and_sorted() -> None:
    a = dumps({"b": 1, "a": {"z": 1, "y": "ç"}})
    b = dumps({"a": {"y": "ç", "z": 1}, "b": 1})
    assert a == b == '{"a":{"y":"ç","z":1},"b":1}'.encode()
    assert json.loads(dumps(error_body("x", "y"))) == {"error": {"code": "x", "message": "y"}}
