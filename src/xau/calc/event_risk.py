"""Score de risco de notícia 1–5 (brief §6.2.5) — funções puras.

Versão ``event_risk.v1``. Intervalos fechados/abertos importam:

- **5**: High USD com ``-15 ≤ minutos_até ≤ +30``
- **4**: High USD em ``(30, 120]`` à frente, **ou** High USD em ``[-60, -15)`` atrás,
  **ou** High de EUR/GBP/JPY/CNY na janela do 5 (``[-15, +30]``)
- **3**: High USD em ``(120, 240]``, **ou** Medium USD em ``[-15, +30]``
- **2**: Medium USD em ``(30, 240]``
- **1**: nenhuma das anteriores

``minutos_até`` > 0 = futuro; < 0 = passado. O maior score que disparar vence.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

EVENT_RISK_VERSION = "event_risk.v1"

_OTHER_HIGH_CURRENCIES = frozenset({"EUR", "GBP", "JPY", "CNY"})


@dataclass(frozen=True, slots=True)
class CalendarEventRef:
    """Evento mínimo para pontuação (já normalizado)."""

    currency: str
    impact: str  # High | Medium | Low | ...
    time_utc: datetime
    title: str = ""


@dataclass(frozen=True, slots=True)
class EventRiskParams:
    """Parâmetros versionados (espelho de config/event_risk.yaml)."""

    version: str = EVENT_RISK_VERSION
    other_high_currencies: tuple[str, ...] = ("EUR", "GBP", "JPY", "CNY")
    # Windows in minutes (documented for YAML round-trip).
    score5_usd_high: tuple[int, int] = (-15, 30)  # closed
    score4_usd_high_ahead: tuple[int, int] = (30, 120)  # (30, 120]
    score4_usd_high_behind: tuple[int, int] = (-60, -15)  # [-60, -15)
    score3_usd_high_ahead: tuple[int, int] = (120, 240)  # (120, 240]
    score3_usd_medium: tuple[int, int] = (-15, 30)  # closed
    score2_usd_medium_ahead: tuple[int, int] = (30, 240)  # (30, 240]


def load_event_risk_params(data: Mapping[str, Any]) -> EventRiskParams:
    """Carrega parâmetros a partir de um dict (YAML já parseado)."""
    version = str(data.get("version", EVENT_RISK_VERSION))
    others = data.get("other_high_currencies", ["EUR", "GBP", "JPY", "CNY"])
    windows = data.get("windows", {})

    def pair(key: str, default: tuple[int, int]) -> tuple[int, int]:
        raw = windows.get(key)
        if raw is None:
            return default
        return (int(raw[0]), int(raw[1]))

    return EventRiskParams(
        version=version,
        other_high_currencies=tuple(str(c).upper() for c in others),
        score5_usd_high=pair("score5_usd_high", (-15, 30)),
        score4_usd_high_ahead=pair("score4_usd_high_ahead", (30, 120)),
        score4_usd_high_behind=pair("score4_usd_high_behind", (-60, -15)),
        score3_usd_high_ahead=pair("score3_usd_high_ahead", (120, 240)),
        score3_usd_medium=pair("score3_usd_medium", (-15, 30)),
        score2_usd_medium_ahead=pair("score2_usd_medium_ahead", (30, 240)),
    )


def load_event_risk_params_from_yaml(path: str | Path) -> EventRiskParams:
    """Único I/O do módulo: lê ``config/event_risk.yaml`` (ou path dado)."""
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise ValueError(f"event_risk YAML must be a mapping, got {type(raw)!r}")
    return load_event_risk_params(raw)


def _minutes_until(event_time: datetime, asof: datetime) -> float:
    if event_time.tzinfo is None or asof.tzinfo is None:
        raise ValueError("event time and asof must be timezone-aware")
    return (event_time - asof).total_seconds() / 60.0


def _in_closed(m: float, lo: int, hi: int) -> bool:
    return lo <= m <= hi


def _in_open_left_closed_right(m: float, lo: int, hi: int) -> bool:
    """(lo, hi]"""
    return lo < m <= hi


def _in_closed_left_open_right(m: float, lo: int, hi: int) -> bool:
    """[lo, hi)"""
    return lo <= m < hi


def news_risk_score(
    events: Sequence[CalendarEventRef],
    asof: datetime,
    params: EventRiskParams | None = None,
) -> dict[str, object]:
    """Calcula ``score_1_5`` + ``reasons`` para o instante ``asof``."""
    p = params or EventRiskParams()
    other = frozenset(c.upper() for c in p.other_high_currencies) or _OTHER_HIGH_CURRENCIES

    fired: list[tuple[int, str]] = []

    for ev in events:
        cur = ev.currency.upper()
        impact = ev.impact.strip().capitalize()
        if impact not in {"High", "Medium", "Low"}:
            # Accept exact brief labels; ignore unknown.
            impact = ev.impact.strip()
            if impact not in {"High", "Medium", "Low"}:
                continue
        m = _minutes_until(ev.time_utc, asof)

        if cur == "USD" and impact == "High":
            lo5, hi5 = p.score5_usd_high
            if _in_closed(m, lo5, hi5):
                fired.append((5, f"High USD within [{lo5},{hi5}] min (m={m:.0f})"))
            lo4a, hi4a = p.score4_usd_high_ahead
            if _in_open_left_closed_right(m, lo4a, hi4a):
                fired.append((4, f"High USD ahead in ({lo4a},{hi4a}] min (m={m:.0f})"))
            lo4b, hi4b = p.score4_usd_high_behind
            if _in_closed_left_open_right(m, lo4b, hi4b):
                fired.append((4, f"High USD behind in [{lo4b},{hi4b}) min (m={m:.0f})"))
            lo3, hi3 = p.score3_usd_high_ahead
            if _in_open_left_closed_right(m, lo3, hi3):
                fired.append((3, f"High USD ahead in ({lo3},{hi3}] min (m={m:.0f})"))

        if cur in other and impact == "High":
            lo5, hi5 = p.score5_usd_high
            if _in_closed(m, lo5, hi5):
                fired.append(
                    (4, f"High {cur} within score-5 window [{lo5},{hi5}] min (m={m:.0f})")
                )

        if cur == "USD" and impact == "Medium":
            lo3m, hi3m = p.score3_usd_medium
            if _in_closed(m, lo3m, hi3m):
                fired.append((3, f"Medium USD within [{lo3m},{hi3m}] min (m={m:.0f})"))
            lo2, hi2 = p.score2_usd_medium_ahead
            if _in_open_left_closed_right(m, lo2, hi2):
                fired.append((2, f"Medium USD ahead in ({lo2},{hi2}] min (m={m:.0f})"))

    if not fired:
        return {
            "score_1_5": 1,
            "version": p.version,
            "reasons": ["no matching High/Medium USD/other-currency rule"],
        }

    best = max(score for score, _ in fired)
    reasons = [reason for score, reason in fired if score == best]
    return {"score_1_5": best, "version": p.version, "reasons": reasons}


def score_event_risk(
    events: Sequence[CalendarEventRef],
    asof: datetime,
    params: EventRiskParams | None = None,
) -> dict[str, object]:
    """Alias de ``news_risk_score``."""
    return news_risk_score(events, asof, params)
