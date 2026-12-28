"""Twelve Data, séries em UTC."""

from datetime import UTC, datetime

from xau.calc.types import Timeframe
from xau.collectors.cloud import Clock, Factory, collect_bars
from xau.collectors.http import HttpFetcher
from xau.services.bars_repo import drop_synthetic_flat_runs
from xau.services.ingest import IncomingBar
from xau.settings import Settings
from xau.timeutil import slot_has_market

INTERVALS = {Timeframe.M15: "15min", Timeframe.H1: "1h", Timeframe.H4: "4h", Timeframe.D1: "1day"}


def collect_twelvedata(factory: Factory, fetcher: HttpFetcher, settings: Settings, clock: Clock) -> bool:
    if not settings.twelvedata_api_key:
        return False
    key = settings.twelvedata_api_key.get_secret_value()

    def fetch(tf: Timeframe, now: datetime) -> list[IncomingBar]:
        data = fetcher.get(
            "https://api.twelvedata.com/time_series",
            params={
                "symbol": "XAU/USD",
                "interval": INTERVALS[tf],
                "timezone": "UTC",
                "apikey": key,
                "outputsize": 300,
            },
        ).json()
        if data.get("status") == "error":
            raise ValueError("provider error")
        bars = []
        for item in data["values"]:
            opened = datetime.fromisoformat(item["datetime"])
            opened = opened.replace(tzinfo=UTC) if opened.tzinfo is None else opened.astimezone(UTC)
            if opened + tf.delta <= now and slot_has_market(opened, tf.delta):
                bars.append(
                    IncomingBar(
                        opened.strftime("%Y-%m-%d %H:%M:%S"),
                        float(item["open"]),
                        float(item["high"]),
                        float(item["low"]),
                        float(item["close"]),
                        int(item.get("volume") or 0),
                    )
                )
        return list(drop_synthetic_flat_runs(bars))

    return collect_bars(factory, settings, clock, "twelvedata", fetch)
