"""Sessões FX (Ásia / Londres / NY + overlap) — funções puras.

decisao_de_projeto (abre em horário local IANA, convertidas a UTC via zoneinfo):
- Tóquio (Ásia): abre 09:00 Asia/Tokyo, fecha 18:00 Asia/Tokyo
- Londres: abre 08:00 Europe/London, fecha 16:30 Europe/London
- Nova York: abre 08:00 America/New_York, fecha 17:00 America/New_York

Sessões só existem **segunda–sexta** na data local de cada mercado. De sexta às 17h
até domingo às 18h em Nova York o nome é ``market_closed`` e ``minutes_to_next_session_open`` aponta para a
abertura de Tóquio na segunda-feira seguinte.

Nomes retornados (prioridade quando há overlap):
- ``london_ny_overlap`` — Londres e NY abertos
- ``asia`` — só Tóquio (antes de Londres)
- ``london`` — Londres aberto, NY ainda não
- ``ny_afternoon`` — NY aberto após o fechamento de Londres
- ``off_hours`` — dia útil fora das três sessões
- ``market_closed`` — fim de semana em Nova York

``daily_pause_in_minutes`` (confirmado na XMGlobal-MT5 10 em 26/12/2026,
pausa real de ``GOLD`` no inverno GMT+2: ``00:00`` → ``01:00`` horário do servidor;
última M15 abre ``23:45``, retoma ``01:00``; fim de semana sáb ``00:00`` → seg
``01:00``): minutos até o **próximo início** da pausa diária; ``0`` se ``now``
está dentro da pausa. Também suporta janelas que cruzam meia-noite (ex.:
``23:50`` → ``01:05``). Calculado em UTC via ``server_utc_offset_min``.
Quando o offset é ``MISSING``, o campo vale ``\"missing\"``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from xau.calc.types import MISSING, Missing
from xau.timeutil import ET, is_market_open

TOKYO = ZoneInfo("Asia/Tokyo")
LONDON = ZoneInfo("Europe/London")
NEW_YORK = ET

_TOKYO_OPEN = time(9, 0)
_TOKYO_CLOSE = time(18, 0)
_LONDON_OPEN = time(8, 0)
_LONDON_CLOSE = time(16, 30)
_NY_OPEN = time(8, 0)
_NY_CLOSE = time(17, 0)


@dataclass(frozen=True, slots=True)
class SessionParams:
    """Pausa diária do CFD ouro no corretor (confirmada na XM na Fase 0).

    Defaults reais de ``GOLD`` na ``XMGlobal-MT5 10`` (30 dias M15):
    ``00:00`` → ``01:00`` horário do servidor (fim de semana sáb ``00:00`` → seg ``01:00``).
    """

    daily_pause_start_server: str = "00:00"
    daily_pause_end_server: str = "01:00"
    status: str = "confirmado"
    source: str = "XMGlobal-MT5 10 GOLD 30d M15 (2026-12-26)"


def _ensure_utc(now: datetime) -> datetime:
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    return now.astimezone(UTC)


def _local_wall(d: date, t: time, tz: ZoneInfo) -> datetime:
    return datetime(d.year, d.month, d.day, t.hour, t.minute, tzinfo=tz)


def _is_weekday(d: date) -> bool:
    return d.weekday() < 5


def _session_bounds_utc(d: date) -> dict[str, tuple[datetime, datetime]]:
    """Bounds for a calendar date; callers must skip weekend *local* dates."""
    return {
        "tokyo": (
            _local_wall(d, _TOKYO_OPEN, TOKYO).astimezone(UTC),
            _local_wall(d, _TOKYO_CLOSE, TOKYO).astimezone(UTC),
        ),
        "london": (
            _local_wall(d, _LONDON_OPEN, LONDON).astimezone(UTC),
            _local_wall(d, _LONDON_CLOSE, LONDON).astimezone(UTC),
        ),
        "ny": (
            _local_wall(d, _NY_OPEN, NEW_YORK).astimezone(UTC),
            _local_wall(d, _NY_CLOSE, NEW_YORK).astimezone(UTC),
        ),
    }


def _is_open(now: datetime, open_utc: datetime, close_utc: datetime) -> bool:
    return open_utc <= now < close_utc


def _active_sessions(now_utc: datetime) -> dict[str, bool]:
    active = {"tokyo": False, "london": False, "ny": False}
    d = now_utc.date()
    for offset in (-1, 0, 1):
        day = d + timedelta(days=offset)
        # ``day`` is the market-local calendar date used to build the wall clock.
        if not _is_weekday(day):
            continue
        bounds = _session_bounds_utc(day)
        for key, (op, cl) in bounds.items():
            if _is_open(now_utc, op, cl):
                active[key] = True
    return active


def _session_name(active: dict[str, bool], *, weekend: bool) -> str:
    if weekend:
        return "market_closed"
    if active["london"] and active["ny"]:
        return "london_ny_overlap"
    if active["tokyo"] and not active["london"] and not active["ny"]:
        return "asia"
    if active["london"] and not active["ny"]:
        return "london"
    if active["ny"]:
        return "ny_afternoon"
    if active["tokyo"]:
        return "asia"
    return "off_hours"


def _next_opens_after(now: datetime, horizon_days: int = 10) -> list[datetime]:
    """Próximas aberturas (Tokyo/London/NY) estritamente após ``now`` (só dias úteis locais)."""
    base = now.astimezone(UTC).date()
    opens: list[datetime] = []
    for offset in range(-1, horizon_days + 1):
        d = base + timedelta(days=offset)
        if not _is_weekday(d):
            continue
        bounds = _session_bounds_utc(d)
        for key in ("tokyo", "london", "ny"):
            op, _ = bounds[key]
            if op > now:
                opens.append(op)
    opens.sort()
    return opens


def _parse_hhmm(value: str) -> time:
    parts = value.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"expected HH:MM, got {value!r}")
    hour, minute = int(parts[0]), int(parts[1])
    return time(hour, minute)


def _server_wall(now_utc: datetime, offset_min: int) -> datetime:
    """Wall-clock no servidor como datetime UTC-naive deslocado (offset fixo)."""
    return (now_utc + timedelta(minutes=offset_min)).replace(tzinfo=None)


def _combine_server_date(d: date, t: time, offset_min: int) -> datetime:
    """Converte data+hora de parede do servidor → UTC aware."""
    # Server wall clock is offset-based, not a real tz — keep naive then shift to UTC.
    server_naive = datetime(d.year, d.month, d.day, t.hour, t.minute)  # noqa: DTZ001
    return (server_naive - timedelta(minutes=offset_min)).replace(tzinfo=UTC)


def _daily_pause_in_minutes(
    now_utc: datetime,
    server_utc_offset_min: int | Missing,
    params: SessionParams,
) -> int | Missing:
    """Minutos até o próximo início da pausa diária do CFD; 0 se dentro da pausa."""
    if server_utc_offset_min == MISSING:
        return MISSING
    offset = int(server_utc_offset_min)
    start_t = _parse_hhmm(params.daily_pause_start_server)
    end_t = _parse_hhmm(params.daily_pause_end_server)

    server_now = _server_wall(now_utc, offset)
    server_date = server_now.date()

    # Candidate pause windows around "now" (weekday nightly + weekend close).
    for day_offset in range(-3, 8):
        start_day = server_date + timedelta(days=day_offset)
        wd = start_day.weekday()  # Mon=0 … Sun=6
        if end_t <= start_t:
            # Pausa cruza meia-noite (ex.: 23:50 → 01:05): inicia seg–sex; sexta vai até segunda.
            if wd > 4:
                continue
            end_day = start_day + timedelta(days=3 if wd == 4 else 1)
        else:
            # Pausa no mesmo dia (ex.: 00:00 → 01:00 XM real): ter–sex no mesmo dia;
            # fim de semana inicia sáb 00:00 e vai até seg 01:00.
            if wd in (0, 6):
                continue
            end_day = start_day + timedelta(days=2 if wd == 5 else 0)
        pause_start = _combine_server_date(start_day, start_t, offset)
        pause_end = _combine_server_date(end_day, end_t, offset)

        if pause_start <= now_utc < pause_end:
            return 0
        if now_utc < pause_start:
            return int((pause_start - now_utc).total_seconds() // 60)

    return MISSING


def _ny_daily_pause(now_utc: datetime) -> tuple[int, datetime]:
    local = now_utc.astimezone(ET)
    day = local.date()
    if local.time() >= _NY_CLOSE:
        day += timedelta(days=1)
    while not _is_weekday(day):
        day += timedelta(days=1)
    pause = _local_wall(day, _NY_CLOSE, ET).astimezone(UTC)
    minutes = int((pause - now_utc).total_seconds() // 60) if is_market_open(now_utc) else 0
    return minutes, pause


def session_state(
    now: datetime,
    *,
    server_utc_offset_min: int | Missing = MISSING,
    params: SessionParams | None = None,
) -> dict[str, object]:
    """Estado da sessão no instante ``now`` (aware; convertido a UTC)."""
    now_utc = _ensure_utc(now)
    p = params or SessionParams()
    ny_day = now_utc.astimezone(ET).weekday()
    weekend = ny_day >= 4 and not is_market_open(now_utc)

    active = _active_sessions(now_utc)
    name = _session_name(active, weekend=weekend)

    opens = _next_opens_after(now_utc)
    minutes_to_next: int | Missing = (
        int((opens[0] - now_utc).total_seconds() // 60) if opens else MISSING
    )

    ny_pause_min, next_pause_utc = _ny_daily_pause(now_utc)
    pause = _daily_pause_in_minutes(now_utc, server_utc_offset_min, p)

    return {
        "name": name,
        "liquidity_session": {
            "london_ny_overlap": "ny_overlap",
            "ny_afternoon": "ny_late",
            "off_hours": "ny_late" if ny_day != 6 and now_utc.hour >= 17 else "asia",
        }.get(name, name),
        "minutes_to_next_session_open": minutes_to_next,
        "daily_pause_in_minutes": pause,
        "ny_daily_pause_in_minutes": ny_pause_min,
        "next_daily_pause_utc": next_pause_utc,
        "daily_pause_basis": "ny_1700_estimated",
    }
