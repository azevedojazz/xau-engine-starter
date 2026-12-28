"""Push de barras e cotações do MT5 (XM, símbolo GOLD) para a XAU Engine (brief §8).

Roda no Windows do Vision com o terminal MT5 aberto. O pacote `MetaTrader5` é importado só na hora de
rodar, então este módulo importa em qualquer sistema (CI/Linux) para os testes.

Segurança:
- Só lê dados de mercado: este script não tem nenhuma função de negociação (teste estático no CI).
- Recusa conta que não seja DEMO, salvo `ALLOW_REAL_ACCOUNT=true`.
- `MT5_LOGIN`/`MT5_PASSWORD`/`MT5_SERVER` (opcionais; sem eles usa o terminal já logado) e
  `XAU_INGEST_KEY` ficam só em variáveis de ambiente e nunca são logados nem enviados à API
  (a chave vai só no header `X-API-Key`).

Horário: o MT5 devolve horário do servidor. O offset do servidor (`server_utc_offset_min`) é **medido**
a cada lote pela hora do último tick vs. UTC, arredondado a 15 min. No backfill que cruza a troca de
horário de verão, o lote é dividido pelos offsets históricos de `BROKER_SERVER_TZ`, ancorados no offset
medido agora (DECISÃO DE PROJETO).

Uso: `uv run python scripts/mt5_push.py [--once] [--no-backfill]`
Variáveis: XAU_API_URL, XAU_INGEST_KEY, BROKER_SYMBOL (GOLD), SYMBOL_CANONICAL (XAUUSD),
BROKER_SERVER_TZ (Europe/Athens), ALLOW_REAL_ACCOUNT (false), PUSH_INTERVAL_S (60), PUSH_QUOTE (true),
MT5_LOGIN, MT5_PASSWORD, MT5_SERVER.
"""

from __future__ import annotations

import argparse
import logging
import math
import os
import re
import sys
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from xau.collectors.http import parse_retry_after
from xau.timeutil import is_market_open

log = logging.getLogger("mt5_push")
MAX_RETRY_AFTER_S = 300.0

TIMEFRAMES: tuple[str, ...] = ("M15", "H1", "H4", "D1")
BACKFILL_DAYS: dict[str, int] = {"M15": 30, "H1": 120, "H4": 365, "D1": 365}
BARS_PER_DAY: dict[str, int] = {"M15": 96, "H1": 24, "H4": 6, "D1": 1}
LIVE_BARS = 8
MAX_BATCH = 1000  # ~100 B por barra → bem abaixo do limite de 1 MB da API
SOURCE = "mt5_push"


class RefusedAccountError(RuntimeError):
    """Conta não demo sem `ALLOW_REAL_ACCOUNT=true`."""


class SetupError(RuntimeError):
    """Terminal/símbolo indisponível."""


class DisconnectedError(SetupError):
    """A conexão com o terminal pode ser restabelecida sem trocar a configuração."""


def _truthy(v: str | None) -> bool:
    return (v or "").strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Config:
    api_url: str
    ingest_key: str = field(repr=False)
    broker_symbol: str = "GOLD"
    symbol_canonical: str = "XAUUSD"
    server_tz: str = "Europe/Athens"
    allow_real: bool = False
    interval_s: float = 60.0
    push_quote: bool = True
    mt5_login: int | None = None
    mt5_password: str | None = field(default=None, repr=False)
    mt5_server: str | None = None
    source: str = SOURCE

    def __post_init__(self) -> None:
        if self.source in ("oanda_practice", "twelvedata") or not re.fullmatch(
            r"[a-z0-9_]{1,32}", self.source
        ):
            raise SetupError("invalid MT5_SOURCE")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Config:
        e = os.environ if env is None else env
        key = e.get("XAU_INGEST_KEY", "").strip()
        if not key:
            raise SetupError("XAU_INGEST_KEY is not set")
        login = e.get("MT5_LOGIN", "").strip()
        return cls(
            api_url=e.get("XAU_API_URL", "http://127.0.0.1:8000").rstrip("/"),
            ingest_key=key,
            source=e.get("MT5_SOURCE", SOURCE),
            broker_symbol=e.get("BROKER_SYMBOL", "GOLD"),
            symbol_canonical=e.get("SYMBOL_CANONICAL", "XAUUSD"),
            server_tz=e.get("BROKER_SERVER_TZ", "Europe/Athens"),
            allow_real=_truthy(e.get("ALLOW_REAL_ACCOUNT")),
            interval_s=float(e.get("PUSH_INTERVAL_S", "60")),
            push_quote=_truthy(e.get("PUSH_QUOTE", "true")),
            mt5_login=int(login) if login else None,
            mt5_password=e.get("MT5_PASSWORD") or None,
            mt5_server=e.get("MT5_SERVER") or None,
        )


def import_mt5() -> Any:  # pragma: no cover - só existe no Windows
    import MetaTrader5 as mt5  # type: ignore[import-not-found]

    return mt5


# ---------------------------------------------------------------- horário do servidor


def measure_server_offset_min(server_epoch: float, now_utc: datetime) -> int:
    """Hora do servidor (epoch "de parede" do MT5) − UTC, arredondada a 15 min."""
    return round((server_epoch - now_utc.timestamp()) / 900) * 15


def expected_offset_min(tz_name: str, at_utc: datetime) -> int:
    off = at_utc.astimezone(ZoneInfo(tz_name)).utcoffset()
    return int(off.total_seconds() // 60) if off is not None else 0


def _server_wall_offset(tz_name: str, server_epoch: int) -> int:
    """Offset da zona para um horário de parede do servidor (para o backfill histórico)."""
    wall = datetime.fromtimestamp(server_epoch, UTC).replace(tzinfo=ZoneInfo(tz_name))
    off = wall.utcoffset()
    return int(off.total_seconds() // 60) if off is not None else 0


def resolve_offset(
    tick_time: int | None,
    cfg: Config,
    now_utc: datetime,
    *,
    tick_moved: bool = False,
    last_valid_offset: int | None = None,
) -> int:
    """Só aceita divergência de uma hora com avanço comprovado do tick."""
    expected = expected_offset_min(cfg.server_tz, now_utc)
    fallback = last_valid_offset if last_valid_offset is not None else expected
    if not tick_time:
        log.warning("no tick to measure server offset; using %s", fallback)
        return fallback
    measured = measure_server_offset_min(tick_time, now_utc)
    if measured == expected:
        return measured
    if abs(measured - expected) == 60:
        if tick_moved:
            log.warning("moving tick: using measured offset %s instead of %s", measured, expected)
            return measured
        log.warning("unconfirmed 1h offset difference (tick not moving); using %s", fallback)
        return fallback
    log.warning("implausible server offset %s; using %s", measured, fallback)
    return fallback


def split_by_offset(
    server_epochs: Sequence[int], tz_name: str, current_offset: int, now_utc: datetime
) -> list[tuple[int, int, int]]:
    """Divide barras (horário do servidor) em trechos de offset constante: `[(offset, start, end_exclusive)]`.

    O offset histórico vem de `tz_name`, deslocado pela diferença entre o offset medido agora e o da
    zona agora.
    """
    if not server_epochs:
        return []
    shift = current_offset - expected_offset_min(tz_name, now_utc)
    out: list[tuple[int, int, int]] = []
    start = 0
    cur = _server_wall_offset(tz_name, server_epochs[0]) + shift
    for i in range(1, len(server_epochs)):
        off = _server_wall_offset(tz_name, server_epochs[i]) + shift
        if off != cur:
            out.append((cur, start, i))
            start, cur = i, off
    out.append((cur, start, len(server_epochs)))
    return out


# ---------------------------------------------------------------- payloads


def server_time_str(server_epoch: int) -> str:
    return datetime.fromtimestamp(int(server_epoch), UTC).strftime("%Y-%m-%d %H:%M:%S")


def rates_to_bars(rates: Iterable[Any]) -> list[dict[str, Any]]:
    """Linhas de `copy_rates_*` (array estruturado do numpy ou dicts) → barras do contrato da API."""
    return [
        {
            "open_time_server": server_time_str(int(r["time"])),
            "o": float(r["open"]),
            "h": float(r["high"]),
            "l": float(r["low"]),
            "c": float(r["close"]),
            "tick_volume": int(r["tick_volume"]),
            "spread_points": int(r["spread"]),
        }
        for r in rates
    ]


def chunks(seq: Sequence[Any], size: int) -> Iterator[Sequence[Any]]:
    for i in range(0, len(seq), size):
        yield seq[i : i + size]


class TransientApiError(RuntimeError):
    """Falha de transporte ou indisponibilidade temporária após as tentativas."""


class ApiClient:
    def __init__(self, cfg: Config, client: httpx.Client | None = None, retries: int = 3) -> None:
        self._cfg = cfg
        self._client = client or httpx.Client(timeout=15.0)
        self._retries = retries

    def post(self, path: str, payload: dict[str, Any], sleep: Callable[[float], None] = time.sleep) -> Any:
        url = f"{self._cfg.api_url}{path}"
        headers = {"X-API-Key": self._cfg.ingest_key, "User-Agent": "xau-mt5-push/0.1"}
        last: Exception | None = None
        for attempt in range(self._retries):
            try:
                resp = self._client.post(url, json=payload, headers=headers)
            except (httpx.TransportError, httpx.DecodingError) as exc:
                last = exc
                log.warning("POST %s failed (%s); retry %d", path, type(exc).__name__, attempt + 1)
                sleep(2**attempt)
                continue
            if resp.status_code in (408, 429) or resp.status_code >= 500:
                try:
                    wait = parse_retry_after(resp.headers.get("Retry-After"))
                except (ValueError, OverflowError):
                    wait = None
                if wait is None or not math.isfinite(wait) or wait < 0:
                    wait = float(2**attempt)
                else:
                    wait = min(wait, MAX_RETRY_AFTER_S)
                log.warning("POST %s -> %d; retry in %.0fs", path, resp.status_code, wait)
                last = RuntimeError(f"HTTP {resp.status_code}")
                sleep(wait)
                continue
            if resp.status_code >= 400:
                code = _error_code(resp)
                log.error("POST %s -> %d (%s)", path, resp.status_code, code)
                raise RuntimeError(f"API rejected {path}: HTTP {resp.status_code} {code}")
            try:
                return resp.json()
            except (ValueError, httpx.DecodingError) as exc:
                raise TransientApiError(f"Invalid JSON for {path}") from exc
        raise TransientApiError(f"API unreachable for {path}") from last


def _error_code(resp: httpx.Response) -> str:
    try:
        return str(resp.json()["error"]["code"])
    except (ValueError, httpx.DecodingError, KeyError, TypeError):
        return "unknown"


# ---------------------------------------------------------------- MT5


def connect(mt5: Any, cfg: Config) -> None:
    if not mt5.initialize():
        raise DisconnectedError(f"mt5.initialize() failed: {mt5.last_error()}")
    if cfg.mt5_login and cfg.mt5_password and cfg.mt5_server:
        if not mt5.login(cfg.mt5_login, password=cfg.mt5_password, server=cfg.mt5_server):
            # nunca incluir login/senha na mensagem
            raise SetupError(f"mt5.login() failed (server {cfg.mt5_server}); check MT5_* variables")
        log.info("logged in to MT5 server %s", cfg.mt5_server)
    else:
        log.info("using the already logged-in MT5 terminal")


def connected_account(mt5: Any, cfg: Config) -> Any:
    term = mt5.terminal_info()
    if term is None or not term.connected:
        return None
    acc = mt5.account_info()
    if acc is None:
        raise RefusedAccountError("no account information; refusing to push")
    is_demo = acc.trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO
    if not is_demo and not cfg.allow_real:
        raise RefusedAccountError(
            "account is not DEMO; refusing to run (set ALLOW_REAL_ACCOUNT=true to override)"
        )
    return acc


def check_environment(mt5: Any, cfg: Config) -> None:
    acc = connected_account(mt5, cfg)
    if acc is None:
        raise DisconnectedError("MT5 terminal is not connected to the broker")
    is_demo = acc.trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO
    if not is_demo:
        log.warning("running on a NON-DEMO account because ALLOW_REAL_ACCOUNT=true (read-only data push)")
    if not mt5.symbol_select(cfg.broker_symbol, True):
        raise SetupError(f"symbol {cfg.broker_symbol} not available in Market Watch")
    info = mt5.symbol_info(cfg.broker_symbol)
    if info is None:
        raise SetupError(f"symbol_info({cfg.broker_symbol}) returned nothing")
    log.info(
        "account ok (demo=%s server=%s) symbol=%s digits=%s point=%s trade_mode=%s",
        is_demo,
        getattr(acc, "server", "?"),
        cfg.broker_symbol,
        info.digits,
        getattr(info, "point", "?"),
        info.trade_mode,
    )


def push_timeframe(
    mt5: Any, api: ApiClient, cfg: Config, tf: str, count: int, offset: int, now_utc: datetime
) -> dict[str, int]:
    """Lê `count` barras **fechadas** (posição 1 = última fechada) e envia em lotes de offset constante."""
    rates = mt5.copy_rates_from_pos(cfg.broker_symbol, getattr(mt5, f"TIMEFRAME_{tf}"), 1, count)
    totals = {"accepted": 0, "duplicates": 0, "updated": 0, "rejected": 0}
    if rates is None or len(rates) == 0:
        log.warning("no %s rates returned for %s: %s", tf, cfg.broker_symbol, mt5.last_error())
        return totals
    bars = rates_to_bars(rates)
    epochs = [int(r["time"]) for r in rates]
    for off, start, end in split_by_offset(epochs, cfg.server_tz, offset, now_utc):
        for batch in chunks(bars[start:end], MAX_BATCH):
            payload = {
                "symbol": cfg.symbol_canonical,
                "broker_symbol": cfg.broker_symbol,
                "source": cfg.source,
                "server_utc_offset_min": off,
                "tf": tf,
                "bars": list(batch),
            }
            res = api.post("/v1/ingest/bars", payload)
            for k in ("accepted", "duplicates", "updated"):
                totals[k] += int(res.get(k, 0))
            totals["rejected"] += len(res.get("rejected", []))
            if res.get("gaps_detected"):
                log.warning("%s gaps detected by the API: %d", tf, len(res["gaps_detected"]))
    log.info("%s pushed: %s", tf, totals)
    return totals


def push_quote(mt5: Any, api: ApiClient, cfg: Config, offset: int) -> None:
    tick = mt5.symbol_info_tick(cfg.broker_symbol)
    if tick is None or not tick.bid or not tick.ask:
        log.warning("no tick for %s; quote not sent", cfg.broker_symbol)
        return
    api.post(
        "/v1/ingest/quote",
        {
            "symbol": cfg.symbol_canonical,
            "source": cfg.source,
            "time_server": server_time_str(int(tick.time)),
            "server_utc_offset_min": offset,
            "bid": float(tick.bid),
            "ask": float(tick.ask),
        },
    )


@dataclass
class OffsetState:
    prev_tick_time: int | None = None
    last_valid_offset: int | None = None


def current_offset(
    mt5: Any,
    cfg: Config,
    now_utc: datetime,
    state: OffsetState,
    *,
    sample_sleep: Callable[[float], None] | None = None,
) -> int:
    tick = mt5.symbol_info_tick(cfg.broker_symbol)
    tick_time = int(tick.time) if tick is not None else None
    prev = state.prev_tick_time
    if (
        sample_sleep is not None
        and prev is None
        and tick_time is not None
        and is_market_open(now_utc)
        and abs(measure_server_offset_min(tick_time, now_utc) - expected_offset_min(cfg.server_tz, now_utc))
        == 60
    ):
        # O horário do tick tem resolução de um segundo.
        for _ in range(2):
            sample_sleep(0.6)
            sample = mt5.symbol_info_tick(cfg.broker_symbol)
            if sample is not None and int(sample.time) > tick_time:
                prev, tick_time = tick_time, int(sample.time)
                break
    moved = prev is not None and tick_time is not None and tick_time > prev
    offset = resolve_offset(
        tick_time, cfg, now_utc, tick_moved=moved, last_valid_offset=state.last_valid_offset
    )
    state.prev_tick_time = tick_time
    if tick_time and measure_server_offset_min(tick_time, now_utc) == offset:
        state.last_valid_offset = offset
    log.info("server_utc_offset_min=%s", offset)
    return offset


def _reconnect(mt5: Any, cfg: Config, sleep: Callable[[float], None]) -> None:
    delay = 1.0
    while True:
        log.warning("MT5 disconnected; reconnecting in %s s", delay)
        mt5.shutdown()
        sleep(delay)
        try:
            connect(mt5, cfg)
            check_environment(mt5, cfg)
            return
        except DisconnectedError:
            delay = min(delay * 2, 60.0)


def run(
    cfg: Config,
    mt5: Any,
    api: ApiClient,
    *,
    once: bool = False,
    backfill: bool = True,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    connect(mt5, cfg)
    try:
        try:
            check_environment(mt5, cfg)
        except DisconnectedError:
            if once:
                raise
            _reconnect(mt5, cfg, sleep)
        state = OffsetState()
        while True:
            if connected_account(mt5, cfg) is None:
                if once:
                    return
                _reconnect(mt5, cfg, sleep)
                state = OffsetState()
                continue
            try:
                if backfill:
                    now = clock()
                    offset = current_offset(mt5, cfg, now, state, sample_sleep=sleep)
                    for tf in TIMEFRAMES:
                        count = BACKFILL_DAYS[tf] * BARS_PER_DAY[tf]
                        push_timeframe(mt5, api, cfg, tf, count, offset, now)
                    backfill = False
                now = clock()
                offset = current_offset(mt5, cfg, now, state)
                for tf in TIMEFRAMES:
                    push_timeframe(mt5, api, cfg, tf, LIVE_BARS, offset, now)
                if cfg.push_quote:
                    push_quote(mt5, api, cfg, offset)
            except (TransientApiError, httpx.TransportError) as exc:
                if once:
                    raise
                log.warning("Push interrupted (%s); retrying next cycle", type(exc).__name__)
            if once:
                return
            sleep(cfg.interval_s)
    finally:
        mt5.shutdown()


def main(argv: Sequence[str] | None = None) -> int:  # pragma: no cover - ponto de entrada
    parser = argparse.ArgumentParser(description="Push MT5 bars/quotes to the XAU Engine (read-only).")
    parser.add_argument("--once", action="store_true", help="one cycle and exit")
    parser.add_argument("--no-backfill", action="store_true", help="skip the initial backfill")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        cfg = Config.from_env()
        run(cfg, import_mt5(), ApiClient(cfg), once=args.once, backfill=not args.no_backfill)
    except RefusedAccountError as exc:
        log.error("%s", exc)
        return 2
    except SetupError as exc:
        log.error("%s", exc)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
