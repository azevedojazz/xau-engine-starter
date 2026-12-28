"""Observações diárias do FRED, preservando a primeira leitura de cada data."""

from datetime import date
from math import isfinite
from time import perf_counter

from xau.collectors.cloud import Clock, Factory, record_failure
from xau.collectors.http import HttpFetcher
from xau.db import insert_ignore
from xau.models import MacroPoint
from xau.services.source_status import mark_ok
from xau.settings import Settings

SOURCE = "macro.fred"
URL = "https://api.stlouisfed.org/fred/series/observations"


def collect_fred(factory: Factory, fetcher: HttpFetcher, settings: Settings, clock: Clock) -> bool:
    key = settings.fred_api_key
    if not key or not settings.fred_series_list:
        return False
    started = perf_counter()
    try:
        points: dict[tuple[str, date], float] = {}
        for series in dict.fromkeys(settings.fred_series_list):
            response = fetcher.get(
                URL,
                params={
                    "api_key": key.get_secret_value(),
                    "series_id": series,
                    "file_type": "json",
                    "sort_order": "desc",
                    "limit": 5,
                },
            )
            observations = response.json()["observations"]
            before = len(points)
            for row in observations:
                if row["value"] == ".":
                    continue
                value = float(row["value"])
                if not isfinite(value):
                    raise ValueError("invalid observation")
                points[series, date.fromisoformat(row["date"])] = value
            if len(points) == before:
                raise ValueError("no observations")
        now = clock()
        with factory.begin() as session:
            rows = [
                {"series_id": name, "obs_date": day, "value": value, "fetched_at": now}
                for (name, day), value in points.items()
            ]
            session.execute(
                insert_ignore(session, MacroPoint)
                .values(rows)
                .on_conflict_do_nothing(index_elements=[MacroPoint.series_id, MacroPoint.obs_date])
            )
            mark_ok(session, SOURCE, now, len(rows), int((perf_counter() - started) * 1000))
        return True
    except Exception:
        record_failure(factory, SOURCE, clock())
        return False
