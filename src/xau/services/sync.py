"""Sincronização sob demanda, coordenada pelo banco entre instâncias."""

from collections.abc import Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta
from threading import Lock
from time import monotonic
from typing import Literal

from sqlalchemy.orm import Session

from xau.collectors.alphavantage_news import collect_alphavantage
from xau.collectors.cloud import Clock, Factory
from xau.collectors.ff_calendar import collect_ff
from xau.collectors.fred_macro import collect_fred
from xau.collectors.http import HttpFetcher
from xau.collectors.oanda import collect_oanda
from xau.collectors.rss_news import collect_rss
from xau.collectors.twelvedata import collect_twelvedata
from xau.configfiles import load_yaml
from xau.models import SourceStatus
from xau.scheduler import component_lease
from xau.services import source_status
from xau.services.price_source import configured_cloud, resolve_price_source
from xau.settings import Settings

type Component = Literal["price", "calendar", "news", "fred", "alphavantage"]
COMPONENTS: tuple[Component, ...] = ("price", "calendar", "news", "alphavantage", "fred")
_LAZY_POOL = ThreadPoolExecutor(max_workers=len(COMPONENTS), thread_name_prefix="lazy-sync")
_LAZY_BUDGET_S = 6.0
_LAZY_LOCK = Lock()
_IN_FLIGHT: dict[tuple[Factory, Component], Future[dict[str, str]]] = {}


def _recent(session: Session, names: Sequence[str], cutoff: datetime) -> bool:
    return any(
        stamp is not None and stamp > cutoff
        for name in names
        if (row := session.get(SourceStatus, name)) is not None
        for stamp in (row.last_ok_at, row.last_error_at)
    )


def _skip_reason(
    component: Component,
    factory: Factory,
    settings: Settings,
    clock: Clock,
    force: bool,
    lazy: bool,
) -> str | None:
    cloud = configured_cloud(settings)
    now = clock()
    if component == "price":
        with factory() as session:
            if not force and resolve_price_source(session, settings, now).xm_active:
                return "skipped_xm_active"
        if not cloud:
            return "unconfigured"
        names = [f"price.{name}" for name in cloud]
        cooldown = timedelta(seconds=settings.sync_price_cooldown_s)
    elif component == "calendar":
        names = ["calendar.ff"]
        cooldown = timedelta(minutes=settings.sync_calendar_cooldown_minutes)
    elif component == "fred":
        if not settings.fred_api_key or not settings.fred_series_list:
            return "unconfigured"
        names = ["macro.fred"]
        cooldown = timedelta(hours=6)
    elif component == "alphavantage":
        if not settings.alphavantage_api_key:
            return "unconfigured"
        names = ["news.alphavantage"]
        cooldown = timedelta(minutes=90)
    else:
        if not settings.rss_feed_list:
            return "unconfigured"
        names = ["news.rss"]
        cooldown = timedelta(minutes=settings.sync_news_cooldown_minutes)
    with factory() as session:
        if component == "calendar" and lazy and not force:
            row = session.get(SourceStatus, "calendar.ff")
            if not source_status.is_stale(row, source_status.source_rules(settings)["calendar.ff"], now):
                return "skipped_fresh"
        if (not force or component in ("fred", "alphavantage")) and _recent(session, names, now - cooldown):
            return "skipped_cooldown"
    return None


def _run(
    component: Component, factory: Factory, settings: Settings, clock: Clock, fetcher: HttpFetcher
) -> str:
    if component == "price":
        collectors = {"oanda_practice": collect_oanda, "twelvedata": collect_twelvedata}
        ok = any(
            collectors[source](factory, fetcher, settings, clock)
            for source in configured_cloud(settings)
            if fetcher.deadline is None or monotonic() < fetcher.deadline
        )
    elif component == "calendar":
        ok = collect_ff(
            factory,
            fetcher,
            settings.ff_calendar_url,
            clock,
            ttl=3 * timedelta(minutes=settings.ff_refresh_minutes),
        ).ok
    elif component == "fred":
        ok = collect_fred(factory, fetcher, settings, clock)
    elif component == "alphavantage":
        ok = collect_alphavantage(factory, fetcher, settings, clock)
    else:
        keywords = load_yaml(settings.keywords_config)
        ok = collect_rss(factory, fetcher, settings.rss_feed_list, keywords, clock).ok
    return "synced" if ok else "error"


def sync_components(
    factory: Factory,
    settings: Settings,
    clock: Clock,
    *,
    components: Sequence[Component] | None = None,
    force: bool = False,
    lazy: bool = False,
    fetcher: HttpFetcher | None = None,
) -> dict[str, str]:
    fetcher = fetcher or HttpFetcher.from_settings(settings)
    selected = tuple(dict.fromkeys(components)) if components is not None else tuple(
        part for part in COMPONENTS
        if (part != "fred" or settings.fred_api_key)
        and (part != "alphavantage" or settings.alphavantage_api_key)
    )
    if not lazy:
        return _sync_selected(factory, settings, clock, selected, force, fetcher, lazy)

    deadline = monotonic() + _LAZY_BUDGET_S
    bounded = replace(fetcher, deadline=deadline, timeout_s=min(fetcher.timeout_s, 3.0), max_attempts=1)
    # O timeout HTTP é por operação. Uma leitura lenta ou uma espera pela lease pode durar mais.
    results: dict[str, str] = {}
    for component in selected:
        if monotonic() >= deadline:
            break
        # Se o orçamento acabar, o worker termina as séries do FRED sob a mesma lease.
        client = fetcher if component in ("fred", "alphavantage") else bounded
        future = _lazy_component(factory, settings, clock, component, force, client)
        try:
            results.update(future.result(timeout=max(0.0, deadline - monotonic())))
        except TimeoutError:
            # Outros pedidos podem estar aguardando a mesma coleta.
            break
    return results


def _lazy_component(
    factory: Factory,
    settings: Settings,
    clock: Clock,
    component: Component,
    force: bool,
    fetcher: HttpFetcher,
) -> Future[dict[str, str]]:
    key = (factory, component)

    def release(done: Future[dict[str, str]]) -> None:
        with _LAZY_LOCK:
            if _IN_FLIGHT.get(key) is done:
                del _IN_FLIGHT[key]

    with _LAZY_LOCK:
        current = _IN_FLIGHT.get(key)
        if current is not None and not current.done():
            return current
        future = _LAZY_POOL.submit(
            _sync_selected, factory, settings, clock, (component,), force, fetcher, True
        )
        _IN_FLIGHT[key] = future
    # Se o trabalho já terminou, o callback roda imediatamente nesta thread.
    future.add_done_callback(release)
    return future


def _sync_selected(
    factory: Factory,
    settings: Settings,
    clock: Clock,
    components: Sequence[Component],
    force: bool,
    fetcher: HttpFetcher,
    lazy: bool = False,
) -> dict[str, str]:
    results: dict[str, str] = {}
    for component in components:
        if fetcher.deadline is not None and monotonic() >= fetcher.deadline:
            break
        try:
            reason = _skip_reason(component, factory, settings, clock, force, lazy)
            if reason:
                results[component] = reason
                continue
            with component_lease(factory, settings, clock, component) as acquired:
                if not acquired:
                    results[component] = "skipped_locked"
                    continue
                if fetcher.deadline is not None and monotonic() >= fetcher.deadline:
                    break
                # Outra instância pode ter atualizado a fonte antes da aquisição.
                reason = _skip_reason(component, factory, settings, clock, force, lazy)
                results[component] = reason or _run(component, factory, settings, clock, fetcher)
        except Exception:
            results[component] = "error"
    return results
