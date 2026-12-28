"""Rotulador de barras M15 fechadas, já recortadas pelo horizonte do veredito."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from xau.calc.types import MISSING, Bar, Missing, Timeframe
from xau.models import VerdictRow
from xau.timeutil import market_open_seconds_between


@dataclass(frozen=True, slots=True)
class Outcome:
    target_label: str
    hit_t1_first: bool | Missing
    hit_t2_first: bool | Missing
    hit_stop_first: bool
    mfe_atr: float | Missing
    mae_atr: float | Missing
    r_multiple: float

    @property
    def green(self) -> bool | Missing:
        return self.hit_t1_first

    @property
    def green_t2(self) -> bool | Missing:
        return self.hit_t2_first


def _price(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) and value > 0 else None


def _field(block: object, name: str) -> float | None:
    return _price(block.get(name)) if isinstance(block, dict) else None


def first_m15_open(start: datetime) -> datetime:
    """A primeira vela elegível não pode incluir preços anteriores à decisão."""
    floor = start.replace(minute=start.minute // 15 * 15, second=0, microsecond=0)
    return floor if start == floor else floor + Timeframe.M15.delta


def _trigger_or_edge(f: dict[str, Any]) -> float | None:
    trigger = f.get("trigger")
    close = None
    if isinstance(trigger, dict) and trigger.get("occurred") is True:
        close = _field(trigger.get("bar"), "c")
    if f.get("geometry_mode") == "zn_behind_cr":
        return close or _field(f.get("trigger_level"), "price")
    return close or _field(f.get("zn"), "zn_outer_edge")


def _targets(f: dict[str, Any]) -> dict[str, float | None]:
    items = f.get("targets")
    if not isinstance(items, list):
        return {}
    return {t["label"]: _field(t, "price") for t in items if isinstance(t, dict) and "label" in t}


def resolve_enter_levels(
    dossier: Mapping[str, Any],
    side: str,
    *,
    entry: float | None,
    stop: float | None,
    target: float | None,
    target_label: str,
) -> tuple[float | None, float | None, float | None, str]:
    f = dossier.get("fimathe")
    if not isinstance(f, dict):
        f = {}
    preferred = "T2" if f.get("preferred_target") == "T2" else "T1"
    label = target_label if target_label in ("T1", "T2", "other") else preferred
    return (
        _price(entry) or _field(f.get("reference_entry"), "price") or _trigger_or_edge(f),
        _price(stop) or _field(f.get("stop_suggestion"), "price"),
        _price(target) or _targets(f).get(label),
        label,
    )


def label_outcome(
    row: VerdictRow, dossier: dict[str, Any], bars: Sequence[Bar], cutoff: datetime | None = None
) -> Outcome | None:
    """T1 e T2 competem separadamente com o stop. R segue apenas o alvo escolhido."""
    f = dossier.get("fimathe")
    if not isinstance(f, dict) or not isinstance(f.get("targets"), list):
        return None
    side = row.side or f.get("side_resolved")
    if not bars or side not in ("buy", "sell"):
        return None
    direction = 1 if side == "buy" else -1
    targets = _targets(f)
    if row.action == "enter":
        entry, stop, target, label = resolve_enter_levels(
            dossier,
            side,
            entry=row.entry,
            stop=row.stop,
            target=row.target,
            target_label=row.target_label or MISSING,
        )
        targets[label] = target
    else:
        entry = _trigger_or_edge(f)
        stop = _field(f.get("stop_suggestion"), "price")
        label = "T2" if f.get("preferred_target") == "T2" else "T1"
    t1, t2, target = targets.get("T1"), targets.get("T2"), targets.get(label)
    if entry is None or stop is None or target is None:
        return None
    risk = direction * (entry - stop)
    if risk <= 0 or direction * (target - entry) <= 0:
        return None

    t1_valid = t1 is not None and direction * (t1 - entry) > 0
    t2_valid = t2 is not None and direction * (t2 - entry) > 0
    hit1: bool | Missing = False if t1_valid else MISSING
    hit2: bool | Missing = False if t2_valid else MISSING
    stopped = False
    exit_price: float | None = None
    mfe = mae = 0.0
    expected = first_m15_open(row.created_at) if row.created_at else bars[0].open_time_utc
    excursion_complete = True
    resolved = False
    for bar in bars:
        if market_open_seconds_between(expected, bar.open_time_utc, cap_s=0) > 0:
            if not resolved:
                return None
            excursion_complete = False
        expected = bar.close_time_utc
        best, worst = (bar.h, bar.l) if direction == 1 else (bar.l, bar.h)
        # Excursões sobre todo o horizonte, mesmo se a saída já foi determinada.
        mfe = max(mfe, direction * (best - entry))
        mae = max(mae, direction * (entry - worst))
        if stopped:
            continue
        if direction * (worst - stop) <= 0:
            stopped = resolved = True
            if exit_price is None:
                exit_price = stop
            continue
        if t1_valid and t1 is not None and direction * (best - t1) >= 0:
            hit1 = True
        if t2_valid and t2 is not None and direction * (best - t2) >= 0:
            hit2 = True
        if exit_price is None and direction * (best - target) >= 0:
            exit_price = target
        resolved = hit1 is not False and hit2 is not False and exit_price is not None
    if cutoff is not None and market_open_seconds_between(expected, cutoff, cap_s=15 * 60) >= 15 * 60:
        if not resolved:
            return None
        excursion_complete = False
    if exit_price is None:
        exit_price = bars[-1].c
    atr = _field(dossier.get("volatility"), "atr14_m15")
    return Outcome(
        target_label=label,
        hit_t1_first=hit1,
        hit_t2_first=hit2,
        hit_stop_first=stopped and hit1 is not True and hit2 is not True,
        mfe_atr=round(mfe / atr, 10) if atr and excursion_complete else MISSING,
        mae_atr=round(mae / atr, 10) if atr and excursion_complete else MISSING,
        r_multiple=round(direction * (exit_price - entry) / risk, 10),
    )
