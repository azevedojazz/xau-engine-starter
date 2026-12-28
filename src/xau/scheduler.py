"""Scheduler dos coletores (brief §7): APScheduler `BackgroundScheduler`, um por processo.

- Jobs com `max_instances=1`, `coalesce=True` e jitter; FF a cada `FF_REFRESH_MINUTES` (mínimo 30), RSS a cada
  `RSS_REFRESH_MINUTES` (5–10). Os dois rodam também logo no startup.
- Ligado pelo lifespan da app só quando `Settings.scheduler_on` (padrão: fora de `APP_ENV=test`;
  `SCHEDULER_ENABLED` força).

Trava entre processos (lease no banco, tabela `scheduler_locks`):
cada processo pode ter seu scheduler, mas um job só coleta se o processo **detém a lease** `collectors`
(renovada a cada job e por um heartbeat de 1 min; expira em `SCHEDULER_LEASE_SECONDS`). Se o dono morrer,
outro processo assume depois da expiração.

Limitações conhecidas: a lease usa o relógio de cada processo (relógios muito fora de sincronia podem gerar
sobreposição curta); se um ciclo de coleta demorar mais que a lease, outro processo pode começar a coletar em
paralelo (inofensivo: snapshots extras e dedupe de RSS, nada é sobrescrito). Num único processo uvicorn, com
`--workers 1` (padrão do compose), há um só scheduler.
"""

from __future__ import annotations

import logging
import os
import socket
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler  # type: ignore[import-untyped]
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from xau.collectors.ff_calendar import collect_ff
from xau.collectors.http import HttpFetcher
from xau.collectors.rss_news import collect_rss
from xau.configfiles import load_yaml
from xau.models import SchedulerLock
from xau.settings import Settings

log = logging.getLogger("xau.scheduler")

LOCK_NAME = "collectors"


class Lease:
    """Lease simples com prazo numa linha de `scheduler_locks`."""

    def __init__(
        self,
        factory: sessionmaker[Session],
        ttl: timedelta,
        clock: Callable[[], datetime],
        name: str = LOCK_NAME,
        owner: str | None = None,
    ) -> None:
        self.factory = factory
        self.ttl = ttl
        self.clock = clock
        self.name = name
        self.owner = owner or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"

    def acquire(self) -> bool:
        """Adquire ou renova. Atômico: UPDATE condicional (expirada ou já minha) ou INSERT da linha nova."""
        now = self.clock()
        with self.factory() as s:
            res = s.execute(
                update(SchedulerLock)
                .where(
                    SchedulerLock.name == self.name,
                    (SchedulerLock.owner == self.owner) | (SchedulerLock.expires_at <= now),
                )
                .values(owner=self.owner, acquired_at=now, expires_at=now + self.ttl)
            )
            if getattr(res, "rowcount", 0) == 1:
                s.commit()
                return True
            if s.get(SchedulerLock, self.name) is not None:
                return False
            s.add(SchedulerLock(name=self.name, owner=self.owner, acquired_at=now, expires_at=now + self.ttl))
            try:
                s.commit()
            except IntegrityError:
                s.rollback()
                return False
            return True

    def release(self) -> None:
        with self.factory() as s:
            s.execute(
                update(SchedulerLock)
                .where(SchedulerLock.name == self.name, SchedulerLock.owner == self.owner)
                .values(expires_at=self.clock())
            )
            s.commit()


@contextmanager
def component_lease(
    factory: sessionmaker[Session], settings: Settings, clock: Callable[[], datetime], component: str
) -> Iterator[bool]:
    """O scheduler e as requisições HTTP compartilham a trava de cada coleta."""
    lease = Lease(
        factory, timedelta(seconds=settings.scheduler_lease_seconds), clock, name=f"sync.{component}"
    )
    if not lease.acquire():
        yield False
        return
    try:
        yield True
    finally:
        lease.release()


class CollectorScheduler:
    def __init__(
        self,
        settings: Settings,
        factory: sessionmaker[Session],
        clock: Callable[[], datetime],
        fetcher: HttpFetcher | None = None,
    ) -> None:
        self.settings = settings
        self.factory = factory
        self.clock = clock
        self.fetcher = fetcher or HttpFetcher.from_settings(settings)
        self.lease = Lease(factory, timedelta(seconds=settings.scheduler_lease_seconds), clock)
        self.scheduler = BackgroundScheduler(timezone=UTC)

    # --- jobs (públicos para teste) ---
    def run_ff(self) -> Any:
        if not self.lease.acquire():
            log.info("ff_skipped_not_leader")
            return None
        with component_lease(self.factory, self.settings, self.clock, "calendar") as acquired:
            if not acquired:
                return None
            return collect_ff(
                self.factory,
                self.fetcher,
                self.settings.ff_calendar_url,
                self.clock,
                ttl=3 * timedelta(minutes=self.settings.ff_refresh_minutes),
            )

    def run_rss(self) -> Any:
        if not self.lease.acquire():
            log.info("rss_skipped_not_leader")
            return None
        with component_lease(self.factory, self.settings, self.clock, "news") as acquired:
            if not acquired:
                return None
            keywords = load_yaml(self.settings.keywords_config)
            return collect_rss(self.factory, self.fetcher, self.settings.rss_feed_list, keywords, self.clock)

    def run_providers(self) -> None:
        from xau.services.sync import sync_components

        if self.lease.acquire():
            sync_components(self.factory, self.settings, self.clock,
                            components=("alphavantage", "fred"), fetcher=self.fetcher)

    def heartbeat(self) -> None:
        self.lease.acquire()

    def configure(self) -> None:
        start = datetime.now(UTC) + timedelta(seconds=5)
        common: dict[str, Any] = {"max_instances": 1, "coalesce": True, "replace_existing": True}
        self.scheduler.add_job(
            self.run_ff,
            "interval",
            minutes=max(30, self.settings.ff_refresh_minutes),
            jitter=60,
            id="collect_ff",
            next_run_time=start,
            **common,
        )
        self.scheduler.add_job(
            self.run_rss,
            "interval",
            minutes=min(10, max(5, self.settings.rss_refresh_minutes)),
            jitter=30,
            id="collect_rss",
            next_run_time=start + timedelta(seconds=10),
            **common,
        )
        if self.settings.fred_api_key or self.settings.alphavantage_api_key:
            self.scheduler.add_job(
                self.run_providers, "interval", minutes=10, jitter=30, id="collect_providers",
                next_run_time=start + timedelta(seconds=20), **common,
            )
        self.scheduler.add_job(self.heartbeat, "interval", minutes=1, id="lease_heartbeat", **common)

    def start(self) -> None:
        self.configure()
        self.scheduler.start()
        log.info("scheduler_started", extra={"owner": self.lease.owner})

    def shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)
        try:
            self.lease.release()
        except Exception:  # pragma: no cover - banco indisponível no desligamento
            log.warning("lease_release_failed")
        log.info("scheduler_stopped")
