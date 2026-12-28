from datetime import datetime

import pytest

from xau.calc.types import MISSING, Bar, Timeframe, utc


def test_bar_close_time() -> None:
    b = Bar(utc(2026, 12, 10, 20, 15), 1, 2, 0.5, 1.5)
    assert b.close_time_utc == utc(2026, 12, 10, 20, 30)
    assert Timeframe.H4.delta.total_seconds() == 4 * 3600
    assert MISSING == "missing"


def test_bar_rejects_naive() -> None:
    with pytest.raises(ValueError):
        Bar(datetime(2026, 12, 10), 1, 2, 0.5, 1.5)  # noqa: DTZ001
