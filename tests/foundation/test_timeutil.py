from datetime import UTC, datetime, timedelta, timezone

import pytest

from xau.timeutil import (
    brt_iso,
    ensure_utc,
    is_market_open,
    market_open_seconds_between,
    server_to_utc,
    slot_has_market,
    utc_iso,
    utc_to_server,
    utcnow,
)


def u(*a: int) -> datetime:
    return datetime(*a, tzinfo=UTC)  # type: ignore[misc]


def test_iso_formats() -> None:
    assert utcnow().microsecond % 1000 == 0
    tiny = u(2026, 12, 10, 20, 41, 7, 523)
    assert utc_iso(tiny) == "2026-12-10T20:41:07Z"
    assert brt_iso(tiny) == "2026-12-10T17:41:07-03:00"
    assert utc_iso(u(2026, 12, 10, 20, 41, 7)) == "2026-12-10T20:41:07Z"
    assert utc_iso(datetime(2026, 12, 10, 20, 41, 7, 123456, tzinfo=UTC)) == "2026-12-10T20:41:07.123Z"
    other = datetime(2026, 12, 10, 17, 41, 7, tzinfo=timezone(timedelta(hours=-3)))
    assert utc_iso(other) == "2026-12-10T20:41:07Z"
    assert brt_iso(u(2026, 12, 10, 20, 41, 7)) == "2026-12-10T17:41:07-03:00"
    assert brt_iso(u(2026, 7, 1, 12)) == "2026-07-01T09:00:00-03:00"  # sem horário de verão no Brasil
    assert brt_iso(datetime(2026, 7, 1, 12, 0, 0, 5000, tzinfo=UTC)).endswith(".005-03:00")


def test_ensure_utc_rejects_naive() -> None:
    with pytest.raises(ValueError):
        ensure_utc(datetime(2026, 1, 1))  # noqa: DTZ001


def test_server_conversion_roundtrip() -> None:
    naive = datetime(2026, 12, 10, 22, 30)  # noqa: DTZ001
    assert server_to_utc(naive, 120) == u(2026, 12, 10, 20, 30)
    assert server_to_utc(naive, 180) == u(2026, 12, 10, 19, 30)
    assert utc_to_server(u(2026, 12, 10, 20, 30), 120) == naive
    with pytest.raises(ValueError):
        server_to_utc(u(2026, 12, 10), 120)


@pytest.mark.parametrize(
    ("when", "expected"),
    [
        # inverno nos EUA (EST): domingo 23:00 UTC abre, sexta 22:00 UTC fecha, pausa 22:00-23:00 UTC
        (u(2026, 12, 13, 22, 59), False),
        (u(2026, 12, 13, 23, 0), True),
        (u(2026, 12, 11, 21, 59), True),
        (u(2026, 12, 11, 22, 0), False),
        (u(2026, 12, 12, 12, 0), False),  # sábado
        (u(2026, 12, 9, 22, 30), False),  # pausa diária
        (u(2026, 12, 9, 23, 0), True),
        (u(2026, 12, 9, 21, 59), True),
        # verão nos EUA (EDT): tudo 1 h antes em UTC
        (u(2026, 7, 5, 22, 0), True),  # domingo
        (u(2026, 7, 5, 21, 59), False),
        (u(2026, 7, 8, 21, 30), False),  # pausa diária
        (u(2026, 7, 10, 20, 59), True),  # sexta
        (u(2026, 7, 10, 21, 0), False),
    ],
)
def test_market_hours(when: datetime, expected: bool) -> None:
    assert is_market_open(when) is expected


def test_market_open_seconds_between() -> None:
    # sexta 21:50 UTC -> domingo 23:10 UTC (inverno): 10 min + 10 min de mercado
    a, b = u(2026, 12, 11, 21, 50), u(2026, 12, 13, 23, 10)
    assert market_open_seconds_between(a, b) == 20 * 60
    # cap interrompe cedo
    assert market_open_seconds_between(u(2026, 12, 10, 0, 0), u(2026, 12, 10, 12, 0), cap_s=600) > 600
    # pontas fracionárias
    assert market_open_seconds_between(u(2026, 12, 10, 10, 7, 30), u(2026, 12, 10, 10, 8)) == 30
    assert market_open_seconds_between(b, a) == 0


def test_slot_has_market() -> None:
    assert slot_has_market(u(2026, 12, 10, 10), timedelta(minutes=15))
    assert not slot_has_market(u(2026, 12, 10, 22), timedelta(minutes=15))  # pausa
    assert slot_has_market(u(2026, 12, 13, 22), timedelta(hours=4))  # D1/H4 que contém a abertura
    assert not slot_has_market(u(2026, 12, 12, 0), timedelta(days=1))  # sábado
