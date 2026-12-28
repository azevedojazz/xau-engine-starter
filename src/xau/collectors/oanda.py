"""OANDA v20, somente leitura."""

from datetime import UTC, datetime

from xau.calc.types import Timeframe
from xau.collectors.cloud import Clock, Factory, collect_bars, record_failure
from xau.collectors.http import HttpFetcher
from xau.services.ingest import IncomingBar, ingest_quote
from xau.services.source_status import mark_ok
from xau.settings import Settings
from xau.timeutil import is_market_open

SOURCE = "oanda_practice"
INSTRUMENT = "XAU_USD"


def _utc(raw: str) -> str:
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        raise ValueError("missing timezone")
    return dt.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")


def collect_oanda(factory: Factory, fetcher: HttpFetcher, settings: Settings, clock: Clock) -> bool:
    token = settings.effective_oanda_token
    account = settings.oanda_account_id
    if not token or not account:
        return False
    host = "api-fxtrade" if settings.oanda_env == "live" else "api-fxpractice"
    base = f"https://{host}.oanda.com/v3"
    headers = {"Authorization": f"Bearer {token}"}

    def fetch(tf: Timeframe, now: datetime) -> list[IncomingBar]:
        data = fetcher.get(
            f"{base}/instruments/{INSTRUMENT}/candles",
            headers=headers,
            params={
                "granularity": "D" if tf == Timeframe.D1 else tf.value,
                "price": "M",
                "count": 300,
                "alignmentTimezone": "UTC",
                "dailyAlignment": 0,
            },
        ).json()
        bars = []
        for item in data["candles"]:
            if item["complete"] is True:
                mid = item["mid"]
                bars.append(
                    IncomingBar(
                        _utc(item["time"]),
                        float(mid["o"]),
                        float(mid["h"]),
                        float(mid["l"]),
                        float(mid["c"]),
                        int(item["volume"]),
                    )
                )
        return bars

    ok = collect_bars(factory, settings, clock, SOURCE, fetch)
    key = f"quote.{SOURCE}"
    req_at = clock()
    try:
        try:
            response = fetcher.get(
                f"{base}/accounts/{account}/pricing", headers=headers, params={"instruments": INSTRUMENT}
            )
        finally:
            received_at = clock()
        data = response.json()
        price = next((p for p in data["prices"] if p.get("instrument", INSTRUMENT) == INSTRUMENT), None)
        if not is_market_open(received_at) and (
            not price or not price.get("bids") or not price.get("asks") or price.get("tradeable") is False
        ):
            return ok
        if not price or not price.get("bids") or not price.get("asks"):
            raise ValueError("missing active quote")
        with factory.begin() as session:
            ingest_quote(
                session,
                symbol=settings.symbol_canonical,
                source=SOURCE,
                time_server=_utc(price["time"]),
                server_utc_offset_min=0,
                bid=float(price["bids"][0]["price"]),
                ask=float(price["asks"][0]["price"]),
                now=received_at,
            )
            latency = int((received_at - req_at).total_seconds() * 1000)
            mark_ok(session, key, received_at, 1, latency)
    except Exception:
        record_failure(factory, key, received_at)
    return ok
