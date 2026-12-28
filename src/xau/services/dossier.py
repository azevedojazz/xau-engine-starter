"""Dossiê canônico de fatos e consulta Fimathe no mesmo instante de replay."""

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from math import isfinite
from statistics import median
from typing import Any, cast

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from xau.calc.fimathe.result import JsonObject, JsonValue, missing_paths
from xau.calc.flow import adx_state, session_vwap
from xau.calc.management import evaluate_management, inactive_management
from xau.calc.sessions import session_state
from xau.calc.types import MISSING, Bar, Missing
from xau.calc.volatility import atr_ratio_20, trigger_body_to_atr, volatility_regime
from xau.calc.volume import volume_state
from xau.db import insert_ignore
from xau.jsonutil import ApiError, dumps, to_jsonable
from xau.models import DossierRow, FimathePlan, NewsItem
from xau.services.bars_repo import detect_gaps
from xau.services.channel import (
    ATR_MEDIAN_WINDOW,
    M15,
    ChannelRequest,
    ChannelRules,
    Market,
    calculate_channel,
    load_market,
    prepare_opening,
    snapshot_params,
)
from xau.services.fimathe_plans import channel_from_plan, get_plan, plan_is_active_at
from xau.services.observation import observation
from xau.services.price_source import CLOUD, PriceSource, m15_is_stale, resolve_price_source
from xau.services.source_status import stale_sources_at
from xau.settings import Settings
from xau.timeutil import ensure_utc, utc_iso

type CalendarProvider = Callable[[Session, datetime], dict[str, Any]]
type NewsProvider = Callable[[Session, datetime, int], dict[str, Any]]

NEWS_WINDOW_HOURS = 6


def missing_calendar(_session: Session, _asof: datetime) -> dict[str, Any]:
    return {
        "next_high_impact": dict.fromkeys(
            ("title", "currency", "time_utc", "minutes_until", "forecast", "previous", "actual"), MISSING
        ),
        "events_next_4h": MISSING,
        "events_last_2h": MISSING,
        "news_risk": dict.fromkeys(("score_1_5", "version", "reasons"), MISSING),
    }


def missing_news(_session: Session, _asof: datetime, _window_hours: int) -> dict[str, Any]:
    return {
        "window_hours": MISSING,
        "count": MISSING,
        "headlines": MISSING,
        "tag_counts": dict.fromkeys(("fed", "yields", "geopolitics", "usd"), MISSING),
        "sentiment_avg": MISSING,
    }


def resolve_channel(
    session: Session,
    settings: Settings,
    rules: ChannelRules,
    request: ChannelRequest,
    asof: datetime,
    *,
    dossier: bool = False,
) -> tuple[ChannelRequest, Market, JsonObject, list[str], FimathePlan | None]:
    plan = None
    cr = request.cr
    mode = request.params.cr_mode if cr.cr_mode == MISSING else cr.cr_mode
    if cr.plan_id != MISSING:
        plan = get_plan(session, cr.plan_id, asof)
        if plan.symbol != settings.symbol_canonical:
            raise ApiError(404, "plan_not_found", "plan was not found for this instrument")
        request = channel_from_plan(plan, request)
    elif mode == "opening_channel":
        start = request.params.cr_start if cr.cr_start == MISSING else cr.cr_start
        request = replace(request, start=start)
    elif request.start == MISSING:
        request = replace(request, default_manual_start=True)
    elif request.start > asof:
        raise ApiError(422, "validation_error", "cr_since must be at or before asof")

    if request.plan_source != MISSING:
        active = PriceSource(request.plan_source, is_fallback=request.plan_source in CLOUD)
    else:
        active = resolve_price_source(session, settings, asof)
    opening = prepare_opening(session, settings, request, asof, source=active.source)
    market = load_market(
        session,
        settings,
        request,
        asof,
        active=active,
        dossier=dossier,
        manual_lookback=rules.manual_lookback,
    )
    if request.default_manual_start:
        anchor = market.last_bar.close_time_utc if market.last_bar else asof
        request = replace(request, start=anchor - rules.manual_lookback)
    block, warnings = calculate_channel(request, opening, market, asof)
    if request.plan_source_unpinned:
        warnings.append("plan_source_unpinned")
    return request, market, block, warnings, plan


def _ratio(value: float | Missing, divisor: JsonValue | None, scale: int = 1) -> float | Missing:
    if value == MISSING or not isinstance(divisor, (float, int)) or divisor <= 0:
        return MISSING
    return round(value * scale / divisor, 10)


def _price(
    market: Market,
    fimathe: JsonObject,
    asof: datetime,
    trigger_bar: Bar | None = None,
    point: Decimal | None = None,
) -> dict[str, object]:
    points = trigger_bar.spread_points if trigger_bar else None
    bar, quote = market.last_bar, market.quote
    spread: float | Missing = quote.spread if quote else MISSING
    return {
        "last_close_m15": bar.c if bar else MISSING,
        "last_bar_close_utc": bar.close_time_utc if bar else MISSING,
        "bid": quote.bid if quote else MISSING,
        "ask": quote.ask if quote else MISSING,
        "spread": spread,
        "quote_time_utc": quote.time_utc if quote else MISSING,
        "quote_age_s": int((asof - quote.time_utc).total_seconds()) if quote else MISSING,
        "trigger_bar_min_spread": round(points * float(point), 10)
        if points is not None and point is not None
        else MISSING,
        "trigger_bar_spread_source": (
            "trigger_bar_min_spread" if points is not None and point is not None else MISSING
        ),
        "spread_vs_cr_size_pct": _ratio(spread, cast(JsonObject, fimathe["cr"])["cr_size"], 100),
        "spread_vs_zn_size_pct": _ratio(spread, cast(JsonObject, fimathe["zn"])["zn_size"], 100),
        "data_age_s": int((asof - bar.close_time_utc).total_seconds()) if bar else MISSING,
        "basis_vs_reference": MISSING,
    }


def _execution(market: Market, fimathe: JsonObject) -> dict[str, object]:
    result: dict[str, object] = dict.fromkeys(
        ("estimated_r_t1", "estimated_r_t2", "spread_to_risk_pct", "cost_basis"), MISSING
    )
    quote, side = market.quote, fimathe.get("side_resolved")
    stop = fimathe.get("stop_suggestion")
    price = stop.get("price") if isinstance(stop, dict) else None
    if quote is None or side not in ("buy", "sell"):
        return result
    if not isinstance(price, int | float) or isinstance(price, bool) or not isfinite(price):
        return result
    direction, entry = (1, quote.ask) if side == "buy" else (-1, quote.bid)
    risk = direction * (entry - price)
    if risk <= 0:
        return result
    result["spread_to_risk_pct"] = round(quote.spread / risk * 100, 2)
    result["cost_basis"] = "live_quote_spread_only"
    targets = fimathe.get("targets")
    if isinstance(targets, list):
        for target in targets:
            if not isinstance(target, dict) or target.get("label") not in ("T1", "T2"):
                continue
            level = target.get("price")
            if (
                isinstance(level, int | float)
                and not isinstance(level, bool)
                and isfinite(level)
                and direction * (level - entry) > 0
            ):
                result[f"estimated_r_{str(target['label']).lower()}"] = round(
                    direction * (level - entry) / risk, 4
                )
    return result


def _volatility(
    market: Market, settings: Settings, asof: datetime, trigger_bar: Bar | None
) -> dict[str, object]:
    values = [value for close, value in market.atr_m15.items() if close >= asof - ATR_MEDIAN_WINDOW]
    bar = market.last_bar
    ratio = atr_ratio_20(list(market.atr_m15.values()))
    body_bar = trigger_bar or bar
    body_atr: float | Missing = market.atr_m15.get(body_bar.close_time_utc, MISSING) if body_bar else MISSING
    return {
        "atr_ratio_20": ratio,
        "volatility_regime": volatility_regime(ratio),
        "body_source": "trigger" if trigger_bar else "last" if bar else MISSING,
        "trigger_body_to_atr": trigger_body_to_atr(body_bar, body_atr),
        "atr_method": settings.atr_method,
        "atr_period": settings.atr_period,
        "atr14_m15": market.last_atr,
        "atr14_h1": market.atr_h1,
        "atr_vs_30d_median_m15": _ratio(market.last_atr, median(values) if values else MISSING),
        "current_bar_range_vs_atr": _ratio(bar.h - bar.l if bar else MISSING, market.last_atr),
    }


def _data_quality(
    session: Session, settings: Settings, market: Market, asof: datetime, fimathe_warnings: list[str]
) -> dict[str, object]:
    bars = [bar for bar in market.bars_m15 if bar.open_time_utc >= asof - timedelta(hours=24)]
    gaps = sum(gap.missing_bars for gap in detect_gaps(bars, M15))
    price_key = f"price.{market.active.source}"
    stale = {
        name
        for name in stale_sources_at(session, settings, asof)
        if not name.startswith("price.")
        and (not name.startswith("quote.") or name == f"quote.{market.active.source}")
    }
    warnings = set(fimathe_warnings)
    if market.active.is_fallback:
        warnings.add("price_source_cloud_fallback_not_xm")
    if market.quote is None:
        warnings.add("quote_missing_or_stale")
    if gaps:
        warnings.add("bar_gaps_m15")
    bar = market.last_bar
    if bar is None:
        warnings.add("m15_bars_missing")
    if m15_is_stale(bar.close_time_utc if bar else None, asof, settings):
        stale.add(price_key)
    warnings.update(f"stale_source:{source}" for source in stale)
    return {"warnings": sorted(warnings), "stale_sources": sorted(stale), "bar_gaps_m15_last_24h": gaps}


def _dossier_id(payload: dict[str, Any], asof: datetime, fimathe: JsonObject) -> str:
    cr = cast(JsonObject, fimathe["cr"])
    low = str(cr["cr_low"]).removesuffix(".0")
    high = str(cr["cr_high"]).removesuffix(".0")
    bounds = MISSING if low == MISSING else f"{low}-{high}"
    prefix = utc_iso(asof).replace("-", "").replace(":", "").replace(".", "")
    return f"dos_{prefix}_cr{bounds}_{fimathe['side_resolved']}_{sha256(dumps(payload)).hexdigest()[:6]}"


def _persist(
    session: Session,
    payload: dict[str, Any],
    request: ChannelRequest,
    asof: datetime,
    created_at: datetime,
    settings: Settings,
) -> None:
    marking = payload["fimathe"]["marking"]
    payload_hash = sha256(dumps(payload)).hexdigest()
    stmt = (
        insert_ignore(session, DossierRow)
        .values(
            dossier_id=payload["dossier_id"],
            payload_json=payload,
            payload_sha256=payload_hash,
            asof_utc=asof,
            created_at=created_at,
            params_json=to_jsonable(
                {
                    "asof_utc": asof,
                    "tf": M15,
                    "side": request.side,
                    "marking": marking,
                    "cr_high": request.cr.cr_high,
                    "cr_low": request.cr.cr_low,
                    "stop": request.stop,
                    "target": request.target,
                    "atr_period": settings.atr_period,
                    "atr_method": settings.atr_method,
                    "fimathe_rules": snapshot_params(request.params),
                }
            ),
        )
        .on_conflict_do_nothing(index_elements=[DossierRow.dossier_id])
        .returning(DossierRow.dossier_id)
    )
    if session.scalar(stmt) is None:
        row = session.get(DossierRow, payload["dossier_id"])
        if row is None or row.payload_sha256 != payload_hash:
            raise ApiError(409, "dossier_id_collision", "different payload already has this dossier ID")


def build_dossier(
    session: Session,
    *,
    settings: Settings,
    rules: ChannelRules,
    request: ChannelRequest,
    asof: datetime,
    persist: bool = True,
    created_at: datetime | None = None,
    calendar_provider: CalendarProvider = missing_calendar,
    news_provider: NewsProvider = missing_news,
) -> dict[str, Any]:
    asof = ensure_utc(asof)
    request, market, fimathe, warnings, plan = resolve_channel(
        session, settings, rules, request, asof, dossier=True
    )
    calendar = calendar_provider(session, asof)
    news = news_provider(session, asof, NEWS_WINDOW_HOURS)
    event = calendar.get("next_high_impact")
    minutes = event.get("minutes_until") if isinstance(event, dict) else None
    trigger = cast(JsonObject, fimathe["trigger"])
    opened = trigger["bar_open_utc"]
    trigger_bar = None
    headlines: int | Missing = MISSING
    if trigger["occurred"] is True and isinstance(opened, str) and opened != MISSING:
        start = datetime.fromisoformat(opened)
        trigger_bar = next((b for b in reversed(market.bars_m15) if b.open_time_utc == start), None)
        if isinstance(news.get("count"), int):
            # Count beyond the display window and headline limit, respecting replay visibility.
            headlines = (
                session.scalar(
                    select(func.count())
                    .select_from(NewsItem)
                    .where(
                        NewsItem.published_at_utc >= start + M15.delta,
                        NewsItem.published_at_utc <= asof,
                        NewsItem.first_seen_at <= asof,
                    )
                )
                or 0
            )
    volume = volume_state(market.bars_m15)
    volatility = _volatility(market, settings, asof, trigger_bar)
    if volume["volume_regime"] == "low" and fimathe["state"] in (
        "buy_armed",
        "sell_armed",
        "buy_triggered",
        "sell_triggered",
    ):
        warnings.append("low_relative_volume_on_breakout")
    if volatility["volatility_regime"] == "compressed":
        warnings.append("compressed_volatility_session")
    next_event: int | Missing = minutes if isinstance(minutes, int) else MISSING
    if plan is not None and not plan_is_active_at(session, plan, asof):
        management = inactive_management(next_event)
        management["reasons"] = ["plan_not_active"]
    else:
        management = evaluate_management(fimathe, market.last_bar, volume, volatility, headlines, next_event)
    payload: dict[str, Any] = to_jsonable(
        {
            "schema_version": "3.0",
            "asof_utc": asof,
            "asof_brt": asof,
            "price_source": market.active.source,
            "instrument": {
                "canonical": settings.symbol_canonical,
                "broker_symbol": settings.broker_symbol,
                "broker_server": settings.broker_server or MISSING,
                "account_type": settings.account_type or MISSING,
                "price_source": market.active.source,
                "server_utc_offset_min": market.offset,
                "server_tz_assumed": settings.broker_server_tz,
            },
            "price": _price(market, fimathe, asof, trigger_bar, request.params.point),
            "execution": _execution(market, fimathe),
            "fimathe": fimathe,
            "volatility": volatility,
            "volume": volume,
            "flow": {"vwap": session_vwap(market.bars_m15), "adx": adx_state(market.bars_m15)},
            "management": management,
            "trend": market.trend,
            "session": session_state(
                asof, server_utc_offset_min=MISSING if market.active.is_fallback else market.offset
            ),
            "calendar": calendar,
            "news": news,
            "macro": dict.fromkeys(
                (
                    "real_yield_10y_dfii10",
                    "us10y_dgs10",
                    "usd_broad_dtwexbgs",
                    "vix",
                    "cot_gold_managed_money",
                    "dxy_intraday",
                    "us10y_intraday",
                ),
                MISSING,
            ),
            "data_quality": _data_quality(session, settings, market, asof, warnings),
        },
        strict=settings.is_strict,
    )
    payload["observation"] = observation(payload)
    payload["missing"] = sorted(missing_paths(payload))
    payload["dossier_id"] = _dossier_id(payload, asof, fimathe)
    if persist:
        _persist(session, payload, request, asof, created_at or asof, settings)
    return payload
