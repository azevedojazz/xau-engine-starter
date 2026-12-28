"""Coletor do calendário faireconomy/Forex Factory com persistência (brief §5 e §7).

Cada busca **válida** vira uma linha em `calendar_snapshots` (com o SHA-256 do payload bruto) e uma linha em
`calendar_events` por evento (append-only, histórico por snapshot para estudar revisões):
- `first_seen_at` = primeira vez que o `event_key` apareceu em qualquer snapshot anterior (ou agora);
- `last_seen_at` = instante desta busca.

Payload vazio, inválido ou sem nenhum evento aproveitável, ou erro HTTP/timeout/429 depois dos retries →
**nenhum snapshot novo** (o anterior continua valendo), `source_status` com erro.
Falhas transitórias preservam a validade até o TTL.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from xau.collectors.http import FetchError, HttpFetcher
from xau.collectors.parse_ff import parse_ff_calendar
from xau.db import CALENDAR_WRITE_ADVISORY_LOCK_KEY, acquire_write_lock
from xau.models import CalendarEvent, CalendarSnapshot, SourceStatus
from xau.services import source_status

log = logging.getLogger("xau.collectors.ff")

SOURCE_STATUS_NAME = "calendar.ff"
SNAPSHOT_SOURCE = "faireconomy_ff"


@dataclass(frozen=True, slots=True)
class CollectResult:
    ok: bool
    items: int
    error: str = ""
    snapshot_id: int | None = None


def _jsonable_raw(ev: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in ev.items() if k != "time_utc"}


def store_snapshot(session: Session, payload: bytes, events: list[dict[str, Any]], now: datetime) -> int:
    """Grava o snapshot e seus eventos (sem commit). Devolve o id do snapshot."""
    snap = CalendarSnapshot(
        fetched_at=now, source=SNAPSHOT_SOURCE, payload_hash=hashlib.sha256(payload).hexdigest()
    )
    session.add(snap)
    session.flush()
    keys = [str(ev["event_key"]) for ev in events]
    first_seen: dict[str, datetime] = {}
    if keys:
        rows = session.execute(
            select(CalendarEvent.event_key, func.min(CalendarEvent.first_seen_at))
            .where(CalendarEvent.event_key.in_(keys))
            .group_by(CalendarEvent.event_key)
        )
        first_seen = {k: v for k, v in rows if v is not None}
    for ev in events:
        key = str(ev["event_key"])
        session.add(
            CalendarEvent(
                event_key=key,
                snapshot_id=snap.id,
                title=ev["title"],
                currency=ev["currency"],
                impact=ev["impact"],
                time_utc=ev["time_utc"],
                forecast=ev["forecast"],
                previous=ev["previous"],
                actual=None,  # o feed não traz `actual` (has_actuals=false)
                first_seen_at=first_seen.get(key, now),
                last_seen_at=now,
                raw=_jsonable_raw(ev),
            )
        )
    return snap.id


def parse_payload(payload: bytes) -> list[dict[str, Any]]:
    """Valida e normaliza o payload. Levanta `ValueError` se vazio/inválido/sem eventos."""
    if not payload.strip():
        raise ValueError("empty payload")
    try:
        events = parse_ff_calendar(payload)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError("invalid JSON") from exc
    if not events:
        raise ValueError("no usable events")
    return events


def ingest_ff_payload(
    session: Session, payload: bytes, clock: Callable[[], datetime], latency_ms: int = 0
) -> tuple[int, int, datetime]:
    events = parse_payload(payload)
    acquire_write_lock(session, CALENDAR_WRITE_ADVISORY_LOCK_KEY)
    now = clock()
    snap_id = store_snapshot(session, payload, events, now)
    source_status.mark_ok(session, SOURCE_STATUS_NAME, now, items=len(events), latency_ms=latency_ms)
    return snap_id, len(events), now


def _has_fresh_snapshot(session: Session, now: datetime, ttl: timedelta) -> bool:
    st = session.get(SourceStatus, SOURCE_STATUS_NAME)
    if st is None or st.last_ok_at is None or st.stale or now - st.last_ok_at > ttl:
        return False
    return (
        session.scalar(
            select(CalendarSnapshot.id)
            .where(
                CalendarSnapshot.source == SNAPSHOT_SOURCE,
                CalendarSnapshot.fetched_at.between(now - ttl, now),
            )
            .limit(1)
        )
        is not None
    )


def collect_ff(
    factory: sessionmaker[Session],
    fetcher: HttpFetcher,
    url: str,
    clock: Callable[[], datetime],
    ttl: timedelta = timedelta(minutes=720),
) -> CollectResult:
    t0 = time.perf_counter()
    transient = False
    try:
        resp = fetcher.get(url, headers={"Accept": "application/json"})
        latency = int((time.perf_counter() - t0) * 1000)
        with factory() as session:
            snap_id, count, _ = ingest_ff_payload(session, resp.content, clock, latency)
            session.commit()
    except FetchError as exc:
        error = str(exc)
        transient = exc.transient
    except ValueError as exc:
        error = f"invalid payload: {exc}"
    else:
        log.info("ff_collected", extra={"items": count, "latency_ms": latency})
        return CollectResult(ok=True, items=count, snapshot_id=snap_id)

    with factory() as session:
        acquire_write_lock(session, CALENDAR_WRITE_ADVISORY_LOCK_KEY)
        now = clock()
        stale = not transient or not _has_fresh_snapshot(session, now, ttl)
        source_status.mark_error(session, SOURCE_STATUS_NAME, now, error, stale=stale)
        session.commit()
    log.warning("ff_collect_failed", extra={"error": error})
    return CollectResult(ok=False, items=0, error=error)
