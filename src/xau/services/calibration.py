"""Calibração semanal em UTC, sem gravar resultados ou alterar vereditos."""

from bisect import bisect_left, bisect_right
from collections import Counter
from datetime import datetime, timedelta
from math import isfinite
from statistics import fmean
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, aliased

from xau.calc.fimathe.result import missing_paths
from xau.calc.types import MISSING, Missing, Timeframe
from xau.models import DossierRow, VerdictRow
from xau.services.bars_repo import load_closed_bars
from xau.services.gate import load_gate_config
from xau.services.observation import observation
from xau.services.outcomes import Outcome, first_m15_open, label_outcome
from xau.settings import Settings

BUCKETS = (("0.70-0.79", 0.70), ("0.80-0.89", 0.80), ("0.90+", 0.90))


def _safe_mean(values: list[float]) -> float | Missing:
    if not values or not all(map(isfinite, values)):
        return MISSING
    try:
        mean = fmean(values)
    except OverflowError:
        mean = sum(v / len(values) for v in values)
    return round(mean, 10) if isfinite(mean) else MISSING


def _stats(group: list[Outcome], minimum: int) -> dict[str, Any]:
    n = len(group)
    t1 = [o.green for o in group if o.green != MISSING]
    t2 = [o.green_t2 for o in group if o.green_t2 != MISSING]
    mfe = [o.mfe_atr for o in group if o.mfe_atr != MISSING]
    mae = [o.mae_atr for o in group if o.mae_atr != MISSING]
    return {
        "n": n,
        "n_t1": len(t1),
        "n_t2": len(t2),
        "status_t1": "inconclusive" if len(t1) < minimum else "ok",
        "status_t2": "inconclusive" if len(t2) < minimum else "ok",
        "green": sum(t1) if t1 else (0 if n == 0 else MISSING),
        "green_rate": round(sum(t1) / len(t1), 10) if t1 else MISSING,
        "green_t2": sum(t2) if t2 else MISSING,
        "green_t2_rate": round(sum(t2) / len(t2), 10) if t2 else MISSING,
        "hit_stop_first": sum(o.hit_stop_first for o in group),
        "avg_mfe_atr": _safe_mean(mfe),
        "avg_mae_atr": _safe_mean(mae),
        "avg_r": _safe_mean([o.r_multiple for o in group]),
        "status": "inconclusive" if n < minimum else "ok",
    }


def _alignment(payload: dict[str, Any], side: str | None) -> str:
    trend = payload.get("trend", {})
    if not isinstance(trend, dict):
        return "unknown"
    directions = []
    for tf in ("d1", "h4"):
        block = trend.get(tf)
        if not isinstance(block, dict):
            return "unknown"
        fast, slow = block.get("ema50"), block.get("ema200")
        if fast == slow and all(isinstance(v, int | float) and not isinstance(v, bool) for v in (fast, slow)):
            return "unknown"
        directions.append(block.get("ema50_gt_ema200"))
    d1, h4 = directions
    if side not in ("buy", "sell") or not isinstance(d1, bool) or not isinstance(h4, bool):
        return "unknown"
    if d1 != (side == "buy"):
        return "d1_against"
    return "aligned_d1_h4" if h4 == d1 else "d1_aligned_h4_against"


def _paired(group: list[tuple[VerdictRow, Outcome]], minimum: int) -> dict[str, Any]:
    executed = [(row.manual_result_r, o.r_multiple) for row, o in group if row.executed is True]
    pairs = [(m, r) for m, r in executed if m is not None]
    manual = _safe_mean([m for m, _ in pairs])
    mechanical = _safe_mean([r for _, r in pairs])
    return {
        "n_executed": len(executed),
        "n_paired": len(pairs),
        "n_missing_manual": len(executed) - len(pairs),
        "avg_manual_r": manual,
        "avg_mechanical_r_paired": mechanical,
        "avg_delta_r": round(manual - mechanical, 10)
        if isinstance(manual, float) and isinstance(mechanical, float) and isfinite(manual - mechanical)
        else MISSING,
        "status": "inconclusive" if len(pairs) < minimum else "ok",
    }


FILTERS = {
    "atr": "ATR",
    "rvol": "RVOL",
    "atr_rvol": "ATR + RVOL",
    "h1": "H1 duplo",
    "di_m15": "DI M15",
    "di_h1": "DI H1",
    "di_h4": "DI H4",
    "di_h1_h4": "DI H1 + H4",
}


def _filters(samples: list[tuple[dict[str, Any], float]], minimum: int) -> dict[str, Any]:
    comparisons = {}
    for name in FILTERS:
        base = [r for flags, r in samples if isinstance(flags.get(name), bool)]
        kept = [r for flags, r in samples if flags.get(name) is True]
        excluded = len(base) - len(kept)
        comparisons[name] = {
            "n_eligible": len(base),
            "n_kept": len(kept),
            "n_excluded": excluded,
            "n_unknown": len(samples) - len(base),
            "base_avg_r": _safe_mean(base),
            "avg_r_per_entry": _safe_mean(kept),
            "avg_r_per_opportunity": _safe_mean(kept + [0.0] * excluded),
            "status": "ok" if len(kept) >= minimum else "inconclusive",
        }
    return comparisons


def weekly_report(
    session: Session, settings: Settings, now: datetime, start: datetime, horizon_h: int
) -> dict[str, Any]:
    minimum = max(1, settings.calib_min_sample)
    end = start + timedelta(weeks=1)
    horizon = timedelta(hours=horizon_h)
    correction = aliased(VerdictRow)
    # Uma correção pode ter sido criada fora da semana consultada.
    replaced = select(correction.verdict_id).where(correction.supersedes == VerdictRow.verdict_id)
    rows = session.execute(
        select(VerdictRow, DossierRow.payload_json)
        .join(DossierRow, DossierRow.dossier_id == VerdictRow.dossier_id)
        .where(
            VerdictRow.created_at >= start,
            VerdictRow.created_at < end,
            VerdictRow.created_at <= now,
            ~replaced.exists(),
        )
        .order_by(VerdictRow.created_at, VerdictRow.verdict_id)
    ).all()

    def price_source(payload: dict[str, Any]) -> str:
        return str(
            payload.get("price_source")
            or payload.get("instrument", {}).get("price_source")
            or settings.price_source_primary
        )

    feeds = {}
    for source in {price_source(payload) for _, payload in rows}:
        bars = load_closed_bars(
            session,
            settings.symbol_canonical,
            Timeframe.M15,
            min(now, rows[-1][0].created_at + horizon),
            since=first_m15_open(rows[0][0].created_at),
            source=source,
        )
        feeds[source] = (bars, [b.open_time_utc for b in bars], [b.close_time_utc for b in bars])
    counts = Counter(row.action for row, _ in rows)
    versions = {row.gate_version for row, _ in rows}
    warnings = []
    if len(versions) > 1:
        warnings.append("multiple gate versions")
    version = next(iter(versions)) if len(versions) == 1 else "mixed"
    if not versions:
        version = load_gate_config(settings.gate_config).version
    entries: list[Outcome] = []
    passes: list[Outcome] = []
    buckets: dict[str, list[Outcome]] = {name: [] for name, _ in BUCKETS}
    labels: dict[str, list[Outcome]] = {"T1": [], "T2": []}
    states: dict[str, list[Outcome]] = {}
    pass_states: dict[str, list[Outcome]] = {}
    volumes: dict[str, list[Outcome]] = {k: [] for k in ("low", "normal", "high")}
    volatilities: dict[str, list[Outcome]] = {k: [] for k in ("compressed", "normal", "expanding")}
    evaluated: list[tuple[VerdictRow, Outcome]] = []
    liquidity: dict[str, list[Outcome]] = {
        k: [] for k in ("asia", "london", "ny_overlap", "ny_late", "market_closed")
    }
    alignment: dict[str, list[Outcome]] = {
        k: [] for k in ("aligned_d1_h4", "d1_aligned_h4_against", "d1_against", "unknown")
    }
    samples: dict[str, list[tuple[dict[str, Any], float]]] = {}
    pending = unavailable = outside = 0
    for row, payload in rows:
        cutoff = row.created_at + horizon
        if cutoff > now:
            pending += 1
            continue
        # A vela que já estava em formação pode conter extremos anteriores à decisão.
        bars, opens, closes = feeds[price_source(payload)]
        first = bisect_left(opens, first_m15_open(row.created_at))
        last = bisect_right(closes, cutoff)
        outcome = label_outcome(row, payload, bars[first:last], cutoff)
        if outcome is None:
            unavailable += 1
            continue
        f = payload["fimathe"]
        state = f.get("state", MISSING)
        if row.action != "enter":
            passes.append(outcome)
            pass_states.setdefault(state, []).append(outcome)
            continue
        flags = observation(payload, row.side)["filters"]
        samples.setdefault(price_source(payload), []).append((flags, outcome.r_multiple))
        entries.append(outcome)
        evaluated.append((row, outcome))
        session_block = payload.get("session")
        session_name = session_block.get("liquidity_session") if isinstance(session_block, dict) else None
        if session_name in liquidity:
            liquidity[session_name].append(outcome)
        alignment[_alignment(payload, row.side or f.get("side_resolved"))].append(outcome)
        for key, groups in (("volume", volumes), ("volatility", volatilities)):
            block = payload.get(key)
            regime = block.get(f"{key}_regime") if isinstance(block, dict) else None
            if regime in groups:
                groups[regime].append(outcome)
        states.setdefault(state, []).append(outcome)
        labels.setdefault(outcome.target_label, []).append(outcome)
        p = row.answers_json.get("action", {}).get("p")
        for name, low in reversed(BUCKETS):
            if isinstance(p, int | float) and low <= p <= 1:
                buckets[name].append(outcome)
                break
        else:
            outside += 1

    by_probability = [{"bucket": k, **_stats(v, minimum)} for k, v in buckets.items()]
    by_state = {k: _stats(v, minimum) for k, v in states.items()}
    by_label = {k: _stats(v, minimum) for k, v in labels.items()}
    total = _stats(entries, minimum)
    hypothetical = _stats(passes, minimum)
    if any(sum(o.green != MISSING for o in group) < minimum for group in buckets.values()):
        monotonic = {"higher_buckets_win_more": "inconclusive", "note": f"n<{minimum} per bucket"}
        warnings.append("sample too small for any conclusion")
    else:
        rates = [group["green_rate"] for group in by_probability]
        monotonic = {"higher_buckets_win_more": rates[0] < rates[1] < rates[2], "note": "strict increase"}
    if pending:
        warnings.append(f"{pending} pending horizons")
    if unavailable:
        warnings.append(f"{unavailable} missing bars or invalid levels")
    if outside:
        warnings.append(f"{outside} entries outside probability buckets")
    opportunities = len(entries) + len(passes)
    report: dict[str, Any] = {
        "enter_filters": {
            "minimum": minimum,
            "by_source": {src: _filters(group, minimum) for src, group in samples.items()},
        },
        "manual_vs_mechanical": {
            **_paired(evaluated, minimum),
            "by_target_label": {
                label: _paired([(r, o) for r, o in evaluated if o.target_label == label], minimum)
                for label in ("T1", "T2")
            },
        },
        "enter_by_liquidity_session": {k: _stats(v, minimum) for k, v in liquidity.items()},
        "enter_by_htf_alignment": {k: _stats(v, minimum) for k, v in alignment.items()},
        "opportunity_summary": {
            "n_opportunities": opportunities,
            "n_enter": len(entries),
            "n_pass_or_wait": len(passes),
            "avg_r_per_opportunity": _safe_mean([o.r_multiple for o in entries] + [0.0] * len(passes)),
            "status": "inconclusive" if opportunities < minimum else "ok",
        },
        "week": start.strftime("%G-W%V"),
        "horizon_h": horizon_h,
        "gate_version": version,
        "totals": {"verdicts": len(rows), **{a: counts[a] for a in ("enter", "wait_retest", "pass")}},
        "excluded": {"pending": pending, "unavailable": unavailable},
        "enter_all": total,
        "enter_by_probability": by_probability,
        "enter_by_volume_regime": {k: _stats(v, minimum) for k, v in volumes.items()},
        "enter_by_volatility_regime": {k: _stats(v, minimum) for k, v in volatilities.items()},
        "enter_by_state": by_state,
        "enter_by_target_label": by_label,
        "passes": {
            **hypothetical,
            "would_be_green_after_horizon": hypothetical["green"],
            "rate": hypothetical["green_rate"],
            "definition": "pass + wait_retest at trigger close or ZN outer edge, dossier stop and targets",
            "by_state": {k: _stats(v, minimum) for k, v in pass_states.items()},
        },
        "expectancy_r": {
            "enter_all": total["avg_r"],
            "by_target_label": {k: v["avg_r"] for k, v in by_label.items()},
            "by_state": {k: v["avg_r"] for k, v in by_state.items()},
        },
        "monotonic_check": monotonic,
        "warnings": warnings,
    }
    report["missing"] = sorted(missing_paths(report))
    return report


def weekly_markdown(report: dict[str, Any]) -> str:
    totals = report["totals"]
    lines = [
        f"# Calibração {report['week']} · {report['horizon_h']} h · {report['gate_version']}",
        "",
        f"{totals['verdicts']} vereditos · enter {totals['enter']} · wait_retest {totals['wait_retest']} "
        f"· pass {totals['pass']}",
        "",
        "| Grupo | n | Green T1 | Taxa T1 | Taxa T2 | Média R | Status |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]

    denominators = []

    def add(name: str, group: dict[str, Any]) -> None:
        if any(
            group[f"{key}_{target}"] != group[key] for key in ("n", "status") for target in ("t1", "t2")
        ):
            denominators.append(
                f"- {name} · n_t1={group['n_t1']} ({group['status_t1']})"
                f" · n_t2={group['n_t2']} ({group['status_t2']})"
            )
        lines.append(
            f"| {name} | {group['n']} | {group['green']} | {group['green_rate']} | "
            f"{group['green_t2_rate']} | {group['avg_r']} | {group['status']} |"
        )

    add("enter", report["enter_all"])
    for group in report["enter_by_probability"]:
        add(group["bucket"], group)
    for key in ("enter_by_target_label", "enter_by_state"):
        for name, group in report[key].items():
            add(name, group)
    for key, title in (("enter_by_volume_regime", "Volume"), ("enter_by_volatility_regime", "Volatilidade")):
        for name, group in report[key].items():
            add(f"{title} - {name}", group)
    add("pass + wait_retest (hipotético)", report["passes"])
    for name, group in report["passes"]["by_state"].items():
        add(f"Hipotético · {name}", group)
    for key in ("enter_by_liquidity_session", "enter_by_htf_alignment"):
        for name, group in report[key].items():
            add(name, group)
    excluded = report["excluded"]
    lines.extend(
        ["", f"Excluídos · pendentes {excluded['pending']} · indisponíveis {excluded['unavailable']}"]
    )
    lines.extend(denominators)
    opp = report["opportunity_summary"]
    lines.extend(
        [
            "",
            f"{opp['n_opportunities']} oportunidades · pass/wait = 0R · "
            f"média {opp['avg_r_per_opportunity']}R ({opp['status']})",
            "",
        ]
    )
    paired = report["manual_vs_mechanical"]
    for name, item in {"Total": paired, **paired["by_target_label"]}.items():
        lines.append(
            f"- {name} · {item['n_paired']}/{item['n_executed']} pares · "
            f"manual {item['avg_manual_r']}R · mecânico {item['avg_mechanical_r_paired']}R · "
            f"diferença {item['avg_delta_r']}R ({item['status']})"
        )
    comparison = report.get("enter_filters", {})
    if comparison and not comparison["by_source"]:
        lines.extend(["", "Filtros experimentais · sem entradas registradas avaliáveis."])
    for source, groups in comparison.get("by_source", {}).items():
        lines.extend(
            [
                "",
                f"## Entradas registradas · simulação mecânica · {source}",
                f"Mínimo de {comparison['minimum']} mantidas. Excluídas valem 0 R por oportunidade. "
                "Desconhecidas ficam fora da base elegível. Sem pass ou espera. "
                "DI exige pressão na direção da entrada, sem corte de ADX.",
                "",
                "| Filtro | Elegíveis | Mantidas | Excluídas | Desconhecidas | R base | "
                "R/entrada | R/oportunidade | Amostra |",
                "|---|---:|---:|---:|---:|---:|---:|---:|---|",
            ]
        )
        for key, item in groups.items():
            lines.append(
                f"| {FILTERS[key]} | {item['n_eligible']} | {item['n_kept']} | {item['n_excluded']} | "
                f"{item['n_unknown']} | {item['base_avg_r']} | {item['avg_r_per_entry']} | "
                f"{item['avg_r_per_opportunity']} | {item['status']} |"
            )
    check = report["monotonic_check"]
    lines.extend(
        ["", f"Taxas crescentes por faixa — {check['higher_buckets_win_more']} ({check['note']})", ""]
    )
    lines.extend(f"- {warning}" for warning in report["warnings"])
    return "\n".join(lines) + "\n"
