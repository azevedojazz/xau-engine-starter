"""Precedência de feeds no instante consultado, sem usar o estado atual dos coletores."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from xau.calc.types import Timeframe
from xau.services.bars_repo import latest_quote, load_closed_bars
from xau.settings import Settings
from xau.timeutil import is_market_open, market_open_seconds_between

XM = ("xm_mt5", "mt5_push")
CLOUD = ("oanda_practice", "twelvedata")


@dataclass(frozen=True)
class PriceSource:
    source: str
    is_fallback: bool = False
    xm_active: bool = False
    fallback_stale: bool = False


def xm_candidates(settings: Settings) -> tuple[str, ...]:
    primary = settings.price_source_primary
    return tuple(dict.fromkeys((primary, *XM))) if primary in XM else XM


def configured_cloud(settings: Settings) -> tuple[str, ...]:
    enabled = (settings.effective_oanda_token and settings.oanda_account_id, settings.twelvedata_api_key)
    return tuple(name for name, key in zip(CLOUD, enabled, strict=True) if key)


def latest_m15_close(session: Session, symbol: str, source: str, asof: datetime) -> datetime | None:
    bars = load_closed_bars(session, symbol, Timeframe.M15, asof, limit=1, source=source)
    return bars[0].close_time_utc if bars else None


def m15_is_stale(close: datetime | None, asof: datetime, settings: Settings) -> bool:
    threshold = settings.price_stale_minutes * 60
    return close is None or market_open_seconds_between(close, asof, cap_s=threshold) > threshold


def resolve_price_source(session: Session, settings: Settings, asof: datetime) -> PriceSource:
    symbol = settings.symbol_canonical
    opened = is_market_open(asof)
    max_age = timedelta(seconds=min(120, settings.quote_max_age_s))
    xm: dict[str, datetime] = {}
    previous: dict[str, datetime] = {}
    for source in xm_candidates(settings):
        close = latest_m15_close(session, symbol, source, asof)
        if close is not None:
            previous[source] = close
            if not m15_is_stale(close, asof, settings):
                xm[source] = close
        if opened and (quote := latest_quote(session, symbol, asof, max_age, source=source)):
            xm[source] = max(xm.get(source, quote.time_utc), quote.time_utc)
    if xm:
        return PriceSource(max(xm, key=xm.__getitem__), xm_active=True)

    stale: dict[str, datetime] = {}
    for source in CLOUD:
        close = latest_m15_close(session, symbol, source, asof)
        if close is None:
            continue
        if not m15_is_stale(close, asof, settings):
            return PriceSource(source, is_fallback=True)
        stale[source] = close
    if stale:
        return PriceSource(max(stale, key=stale.__getitem__), is_fallback=True, fallback_stale=True)
    primary = max(previous, key=previous.__getitem__, default=settings.price_source_primary)
    return PriceSource(primary, is_fallback=primary in CLOUD)
