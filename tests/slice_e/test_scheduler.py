"""Scheduler: lease no banco, jobs, intervalos/flags e ligação com o lifespan."""

from __future__ import annotations

from datetime import timedelta

import httpx
import respx
from fastapi.testclient import TestClient

from tests.slice_e.conftest import FF_URL, FXSTREET_URL, make_settings
from xau.main import create_app
from xau.scheduler import CollectorScheduler, Lease


def test_lease_acquire_renew_block_expire_release(factory, clock) -> None:
    a = Lease(factory, timedelta(minutes=15), clock, owner="a")
    b = Lease(factory, timedelta(minutes=15), clock, owner="b")
    assert a.acquire() is True
    assert b.acquire() is False
    clock.advance(minutes=10)
    assert a.acquire() is True  # renova
    clock.advance(minutes=14)
    assert b.acquire() is False  # renovação de "a" ainda vale
    clock.advance(minutes=2)
    assert b.acquire() is True  # "a" morreu: lease expirou
    assert a.acquire() is False
    b.release()
    assert a.acquire() is True


def test_settings_scheduler_flag(db_path) -> None:
    assert make_settings(db_path).scheduler_on is False  # APP_ENV=test
    assert make_settings(db_path, app_env="prod").scheduler_on is True
    assert make_settings(db_path, app_env="prod", scheduler_enabled="").scheduler_on is True
    assert make_settings(db_path, app_env="prod", scheduler_enabled=False).scheduler_on is False
    assert make_settings(db_path, scheduler_enabled=True).scheduler_on is True


@respx.mock
def test_jobs_run_only_with_lease(settings, factory, clock, fetcher, fixture_bytes) -> None:
    respx.get(FF_URL).mock(
        return_value=httpx.Response(200, content=fixture_bytes("ff_calendar_thisweek.json"))
    )
    respx.get(FXSTREET_URL).mock(
        return_value=httpx.Response(200, content=fixture_bytes("rss_fxstreet_sample.xml"))
    )
    s = settings.model_copy(update={"rss_feeds": FXSTREET_URL})
    leader = CollectorScheduler(s, factory, clock, fetcher=fetcher)
    other = CollectorScheduler(s, factory, clock, fetcher=fetcher)
    assert leader.run_ff().ok
    assert leader.run_rss().inserted == 1
    assert other.run_ff() is None and other.run_rss() is None
    leader.heartbeat()
    leader.shutdown()  # libera a lease (scheduler nunca iniciado)
    assert other.run_ff().ok


def test_configure_jobs(settings, factory, clock) -> None:
    s = settings.model_copy(update={"ff_refresh_minutes": 45, "rss_refresh_minutes": 7})
    sched = CollectorScheduler(s, factory, clock)
    sched.configure()
    jobs = {j.id: j for j in sched.scheduler.get_jobs()}
    assert set(jobs) == {"collect_ff", "collect_rss", "lease_heartbeat"}
    for j in jobs.values():
        assert j.max_instances == 1 and j.coalesce is True
    assert jobs["collect_ff"].trigger.interval == timedelta(minutes=45)
    assert jobs["collect_ff"].trigger.jitter == 60
    assert jobs["collect_rss"].trigger.interval == timedelta(minutes=7)
    assert jobs["lease_heartbeat"].trigger.interval == timedelta(minutes=1)


def test_lifespan_starts_and_stops_scheduler(db_path, clock) -> None:
    app = create_app(make_settings(db_path, scheduler_enabled=True), clock=clock)
    with TestClient(app):
        sched = app.state.scheduler
        assert isinstance(sched, CollectorScheduler) and sched.scheduler.running
    assert not sched.scheduler.running
    app.state.engine.dispose()

    app2 = create_app(make_settings(db_path), clock=clock)
    with TestClient(app2):
        assert app2.state.scheduler is None
    app2.state.engine.dispose()
