"""Utilitários de tempo: UTC por dentro, BRT só para exibição, horário do servidor da corretora e horário
de mercado.

Horário de mercado do ouro (DECISÃO DE PROJETO, não é regra da corretora nem da Fimathe):
usamos o horário do CME Globex para metais, definido em America/New_York, porque assim o horário de verão
dos EUA
é tratado automaticamente:

- abre domingo 18:00 ET e fecha sexta 17:00 ET;
- pausa diária de segunda a quinta das 17:00 às 18:00 ET.

No inverno dos EUA isso dá exatamente "domingo 23:00 UTC → sexta 22:00 UTC, pausa 22:00–23:00 UTC"; no verão
tudo anda 1 h para trás em UTC. Feriados não são modelados (aparecem como lacunas/preço velho e o README
avisa).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Final
from zoneinfo import ZoneInfo

ET: Final = ZoneInfo("America/New_York")
BRT: Final = ZoneInfo("America/Sao_Paulo")
MARKET_HOURS_RULE: Final = "cme_globex_metals_et"
MARKET_HOURS_STATUS: Final = "decisao_de_projeto"

_STEP: Final = timedelta(minutes=15)

# weekday(): segunda=0 ... domingo=6
_SATURDAY: Final = 5
_SUNDAY: Final = 6
_FRIDAY: Final = 4
_PAUSE_HOUR_ET: Final = 17  # 17:00–18:00 ET fechado


def ensure_utc(dt: datetime) -> datetime:
    """Devolve `dt` em UTC; recusa datetime ingênuo (sem fuso)."""
    if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
        raise ValueError("naive datetime is not allowed; use timezone-aware UTC")
    return dt.astimezone(UTC)


MIN_UTC: Final = datetime(1970, 1, 1, tzinfo=UTC)
MAX_UTC: Final = datetime(2100, 1, 1, tzinfo=UTC)


def bounded_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None or dt.utcoffset() is None or not MIN_UTC <= dt <= MAX_UTC:
        raise ValueError("time outside supported UTC range")
    return ensure_utc(dt)


def utcnow() -> datetime:
    dt = datetime.now(UTC)
    return dt.replace(microsecond=(dt.microsecond // 1000) * 1000)


def utc_iso(dt: datetime) -> str:
    """ISO-8601 em UTC terminando em `Z` (segundos; milissegundos se houver fração)."""
    d = ensure_utc(dt)
    spec = "seconds" if d.microsecond // 1000 == 0 else "milliseconds"
    return d.replace(tzinfo=None).isoformat(timespec=spec) + "Z"


def brt_iso(dt: datetime) -> str:
    """ISO-8601 em America/Sao_Paulo (hoje sempre `-03:00`). Só para exibição."""
    d = ensure_utc(dt).astimezone(BRT)
    spec = "seconds" if d.microsecond // 1000 == 0 else "milliseconds"
    return d.isoformat(timespec=spec)


def server_to_utc(server_naive: datetime, server_utc_offset_min: int) -> datetime:
    """Converte o horário "de parede" do servidor da corretora para UTC aware usando o offset medido."""
    if server_naive.tzinfo is not None:
        raise ValueError("server time must be naive (wall clock of the broker server)")
    try:
        return bounded_utc((server_naive - timedelta(minutes=server_utc_offset_min)).replace(tzinfo=UTC))
    except OverflowError as exc:
        raise ValueError("invalid server time") from exc


def utc_to_server(dt: datetime, server_utc_offset_min: int) -> datetime:
    """Inverso de `server_to_utc` (devolve horário de parede ingênuo do servidor)."""
    return (ensure_utc(dt) + timedelta(minutes=server_utc_offset_min)).replace(tzinfo=None)


def is_market_open(dt: datetime) -> bool:
    """True se o ouro está em horário de negociação no instante `dt` (regra em ET, ver docstring do
    módulo)."""
    et = ensure_utc(dt).astimezone(ET)
    wd = et.weekday()
    if wd == _SATURDAY:
        return False
    if wd == _SUNDAY:
        return et.hour >= _PAUSE_HOUR_ET + 1
    if wd == _FRIDAY:
        return et.hour < _PAUSE_HOUR_ET
    return et.hour != _PAUSE_HOUR_ET


def _floor_step(dt: datetime) -> datetime:
    return dt.replace(minute=dt.minute - dt.minute % 15, second=0, microsecond=0)


def market_open_seconds_between(start: datetime, end: datetime, cap_s: float | None = None) -> float:
    """Segundos de mercado aberto em [start, end). Para de contar ao passar de `cap_s` (se informado).

    Os limites do horário de mercado caem sempre em múltiplos de 15 min em UTC, então andar em passos de 15
    min
    (com as pontas fracionárias tratadas à parte) é exato.
    """
    a, b = ensure_utc(start), ensure_utc(end)
    total = 0.0
    t = a
    while t < b:
        nxt = min(_floor_step(t) + _STEP, b)
        if is_market_open(t):
            total += (nxt - t).total_seconds()
            if cap_s is not None and total > cap_s:
                return total
        t = nxt
    return total


def slot_has_market(open_utc: datetime, length: timedelta) -> bool:
    """True se o mercado abre em algum momento dentro de [open_utc, open_utc + length)."""
    t = ensure_utc(open_utc)
    end = t + length
    while t < end:
        if is_market_open(t):
            return True
        t = _floor_step(t) + _STEP
    return False
