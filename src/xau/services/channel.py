"""Consulta as séries nativas e prepara os argumentos do módulo Fimathe."""

from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, cast

import yaml
from sqlalchemy.orm import Session

from xau.calc.atr import atr
from xau.calc.fimathe import (
    CRInput,
    FimatheParams,
    ReferenceEntry,
    SideRequest,
    StartNotAligned,
    TrendState,
    apply_overrides,
    compute_fimathe,
    load_fimathe_params,
)
from xau.calc.fimathe.params import GeometryMode
from xau.calc.fimathe.result import JsonObject
from xau.calc.flow import adx_state
from xau.calc.trend import double_ema_direction, trend_state
from xau.calc.types import MISSING, Bar, Missing, Timeframe
from xau.calc.volatility import atr_ratio_20, trigger_body_to_atr, volatility_regime
from xau.calc.volume import volume_state
from xau.jsonutil import ApiError
from xau.services.bars_repo import (
    QuoteSnapshot,
    latest_quote,
    load_closed_bar_rows,
    load_closed_bars,
    row_to_bar,
)
from xau.services.price_source import PriceSource
from xau.settings import Settings

M15 = Timeframe.M15
ATR_MEDIAN_WINDOW = timedelta(days=30)


@dataclass(frozen=True, slots=True)
class ChannelRules:
    params: FimatheParams
    manual_lookback: timedelta


def load_channel_rules(settings: Settings) -> ChannelRules:
    raw = yaml.safe_load(Path(settings.fimathe_config).read_text(encoding="utf-8"))
    hours = raw.get("manual_cr_lookback_hours", {"value": 24})["value"]
    if isinstance(hours, bool) or not isinstance(hours, (float, int)) or hours <= 0:
        raise ValueError("manual_cr_lookback_hours must be positive")
    overrides = {
        f"FIMATHE_{key.upper()}": str(value) for key, value in settings.fimathe_env_overrides().items()
    }
    for key in ("spread_warn_pct", "late_flag_atr", "touch_tolerance_atr"):
        if key in settings.model_fields_set:
            overrides[key.upper()] = str(getattr(settings, key))
    return ChannelRules(apply_overrides(load_fimathe_params(raw), overrides), timedelta(hours=hours))


def with_geometry(params: FimatheParams, geometry: GeometryMode | None) -> FimatheParams:
    if geometry is None or geometry == params.zn_side_mode:
        return params
    trigger = "close_beyond_cr_edge" if geometry == "opposite_to_breakout" else "close_beyond_zn_outer_edge"
    return apply_overrides(params, {"FIMATHE_ZN_SIDE_MODE": geometry, "FIMATHE_ENTRY_TRIGGER": trigger})


def snapshot_params(params: FimatheParams) -> dict[str, Any]:
    snapshot = {name: asdict(record) for name, record in params.parameters.items()}
    snapshot["entry_trigger"]["value"] = params.entry_trigger
    return {"rules_version": params.rules_version, **snapshot}


@dataclass(frozen=True, slots=True)
class ChannelRequest:
    cr: CRInput
    params: FimatheParams
    side: SideRequest = "auto"
    start: datetime | Missing = MISSING
    default_manual_start: bool = False
    stop: float | Missing = MISSING
    target: float | Missing = MISSING
    plan_source: str | Missing = MISSING
    plan_source_unpinned: bool = False


@dataclass(frozen=True, slots=True)
class Market:
    active: PriceSource
    bars_m15: list[Bar]
    atr_m15: dict[datetime, float]
    atr_h1: float | Missing
    trend: dict[str, dict[str, object]]
    offset: int | Missing
    quote: QuoteSnapshot | None
    trigger_spread_lookup: Callable[[datetime], float | Missing]

    @property
    def last_bar(self) -> Bar | None:
        return self.bars_m15[-1] if self.bars_m15 else None

    @property
    def last_atr(self) -> float | Missing:
        last = self.last_bar
        return self.atr_m15.get(last.close_time_utc, MISSING) if last else MISSING


def load_market(
    session: Session,
    settings: Settings,
    request: ChannelRequest,
    asof: datetime,
    *,
    active: PriceSource,
    dossier: bool = False,
    manual_lookback: timedelta = timedelta(),
) -> Market:
    symbol, source = settings.symbol_canonical, active.source
    period, method = settings.atr_period, settings.atr_method
    last = load_closed_bar_rows(session, symbol, M15, asof, limit=1, source=source)
    offset: int | Missing = last[0].server_offset_min if last else MISSING
    m15 = []
    if last:
        # Inclui a última barra mesmo quando o feed está parado há mais tempo que a janela.
        window = max(ATR_MEDIAN_WINDOW, timedelta(days=request.params.touch_lookback_days))
        first = min(asof - window - M15.delta, last[0].open_time_utc)
        if request.default_manual_start:
            first = min(first, last[0].open_time_utc - manual_lookback)
        if request.start != MISSING:
            first = min(first, request.start - M15.delta)
        warmup = period if method == "sma" else 10 * period
        m15 = load_closed_bars(
            session, symbol, M15, first + M15.delta - timedelta(microseconds=1), limit=warmup, source=source
        ) + load_closed_bars(session, symbol, M15, asof, since=first, source=source)
    atr_m15 = {
        bar.close_time_utc: value
        for bar, value in zip(m15, atr(m15, period, method), strict=True)
        if value is not None
    }

    trend = {}
    atr_h1: float | Missing = MISSING
    for tf in (Timeframe.H1, Timeframe.H4, Timeframe.D1) if dossier else (Timeframe.H1,):
        bars = load_closed_bars(session, symbol, tf, asof, limit=max(300, 10 * period), source=source)
        values = atr(bars, period, method)
        trend[tf.value.lower()] = trend_state(bars, values)
        if dossier and tf in (Timeframe.H1, Timeframe.H4):
            # Each comparison uses its own closed candles and the configured ATR method.
            ratio = atr_ratio_20(values)
            volume = volume_state(bars)
            last_atr = values[-1] if values else None
            trend[tf.value.lower()].update(
                adx=adx_state(bars),
                rvol_20=volume["rvol_20"],
                volume_regime=volume["volume_regime"],
                atr_ratio_20=ratio,
                volatility_regime=volatility_regime(ratio),
                body_atr=(
                    trigger_body_to_atr(bars[-1], last_atr) if bars and last_atr is not None else MISSING
                ),
            )
        if dossier and tf == Timeframe.H1:
            trend["h1"]["double_ema_direction"] = double_ema_direction(bars)
        if tf == Timeframe.H1 and values and values[-1] is not None:
            atr_h1 = values[-1]
    max_age = timedelta(seconds=min(120, settings.quote_max_age_s))
    quote = latest_quote(session, symbol, asof, max_age, source=source)

    def trigger_spread_lookup(trigger_close: datetime) -> float | Missing:
        snapshot = latest_quote(session, symbol, trigger_close, max_age, source=active.source)
        return snapshot.spread if snapshot else MISSING

    return Market(active, m15, atr_m15, atr_h1, trend, offset, quote, trigger_spread_lookup)


def prepare_opening(
    session: Session, settings: Settings, request: ChannelRequest, asof: datetime, *, source: str
) -> CRInput:
    cr, params = request.cr, request.params
    mode = params.cr_mode if cr.cr_mode == MISSING else cr.cr_mode
    start = params.cr_start if cr.cr_start == MISSING else cr.cr_start
    if mode == "opening_channel" and cr.cr_price_basis == "manual":
        raise ApiError(422, "validation_error", "opening_channel requires wick or body price basis")
    if mode != "opening_channel" or start == MISSING or cr.bars != MISSING:
        return cr
    tf = params.cr_tf if cr.cr_tf == MISSING else cr.cr_tf
    count = params.cr_candles if cr.cr_candles == MISSING else cr.cr_candles
    rows = load_closed_bar_rows(
        session,
        settings.symbol_canonical,
        tf,
        min(asof, start + count * tf.delta),
        since=start,
        source=source,
    )
    offsets = {row.open_time_utc: row.server_offset_min for row in rows}
    if start not in offsets and tf != M15:
        prior = load_closed_bar_rows(
            session,
            settings.symbol_canonical,
            tf,
            min(asof, start),
            limit=1,
            source=source,
        )
        nearby = (
            prior
            or rows
            or load_closed_bar_rows(session, settings.symbol_canonical, tf, asof, limit=1, source=source)
        )
        if not nearby:
            nearby = load_closed_bar_rows(
                session,
                settings.symbol_canonical,
                M15,
                min(asof, start),
                limit=1,
                source=source,
            )
        if nearby:
            offsets[start] = nearby[0].server_offset_min
    return replace(cr, bars=[row_to_bar(row) for row in rows], server_utc_offsets=offsets)


def calculate_channel(
    request: ChannelRequest, cr: CRInput, market: Market, asof: datetime
) -> tuple[JsonObject, list[str]]:
    # O ATR tem seu próprio aquecimento. A máquina de estados só precisa da janela do CR.
    first_close = asof - timedelta(days=request.params.touch_lookback_days)
    if request.start != MISSING:
        first_close = min(first_close, request.start)
    bars = [bar for bar in market.bars_m15 if bar.close_time_utc >= first_close]
    if not bars and market.last_bar is not None:
        bars = [market.last_bar]

    def evaluate(reference_side: SideRequest) -> tuple[JsonObject, list[str]]:
        reference: ReferenceEntry | Missing = MISSING
        if market.quote is not None and reference_side != "auto":
            reference = (
                ReferenceEntry(market.quote.ask, "ask_at_asof")
                if reference_side == "buy"
                else ReferenceEntry(market.quote.bid, "bid_at_asof")
            )
        elif reference_side != "auto" and market.last_bar is not None:
            reference = ReferenceEntry(market.last_bar.c, "last_close_m15_fallback")
        try:
            result = compute_fimathe(
                bars_m15=bars,
                params=request.params,
                asof_utc=asof,
                cr_input=cr,
                side=request.side,
                plan_start_utc=request.start,
                spread=market.quote.spread if market.quote else MISSING,
                atr_m15=market.last_atr,
                h1_trend_state=cast(TrendState | Missing, market.trend["h1"]["state"]),
                user_stop=request.stop,
                user_target=request.target,
                reference_entry=reference,
                atr_m15_by_close=market.atr_m15,
                trigger_spread_lookup=market.trigger_spread_lookup,
            )
        except StartNotAligned as exc:
            raise ApiError(
                422, "start_not_aligned", "cr_start must align with the opening timeframe"
            ) from exc
        return result.to_dict(), result.warnings

    block, warnings = evaluate(request.side)
    resolved = block["side_resolved"]
    if request.side == "auto" and resolved in ("buy", "sell"):
        block, warnings = evaluate(cast(SideRequest, resolved))

    marking = cast(JsonObject, block["marking"])
    if marking["mode"] == "manual" and request.start != MISSING:
        marking["start_utc"] = request.start.isoformat().replace("+00:00", "Z")
        if market.offset != MISSING:
            tz = timezone(timedelta(minutes=market.offset))
            marking["start_server_time"] = request.start.astimezone(tz).isoformat()
    if request.default_manual_start:
        cast(JsonObject, block["param_status"])["manual_cr_lookback_hours"] = "decisao_de_projeto"
    return block, warnings


def opening_from_snapshot(cr: CRInput, marking: Mapping[str, Any]) -> CRInput:
    tf = cast(Timeframe, cr.cr_tf)
    candles, offsets = [], {}
    for candle in marking["candles_used"]:
        opened = datetime.fromisoformat(candle["open_utc"])
        candles.append(Bar(opened, candle["o"], candle["h"], candle["l"], candle["c"], tf=tf))
        if candle["open_server_time"] != MISSING:
            offset = datetime.fromisoformat(candle["open_server_time"]).utcoffset()
            offsets[opened] = int(cast(timedelta, offset).total_seconds() // 60)
    return replace(cr, bars=candles, server_utc_offsets=offsets)
