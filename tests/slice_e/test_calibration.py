"""Critérios 37 e 38 com preços e relógio controlados."""

from datetime import timedelta

import pytest
from sqlalchemy import insert, update

from tests.foundation.test_dossier import _row
from tests.slice_e.conftest import dossier_payload, hdr, insert_dossier
from tests.slice_e.test_verdicts import DOS, body, failed_gate, post
from xau.calc.fimathe.result import missing_paths
from xau.calc.types import MISSING, Bar, utc
from xau.models import BarRow, VerdictRow
from xau.services.calibration import _stats
from xau.services.outcomes import Outcome, label_outcome

PATH = "/v1/calibration/weekly"
START = utc(2026, 12, 10, 16)


@pytest.mark.parametrize("direction", [1, -1])
def test_outcome_first_touch_and_excursions(direction):
    payload = dossier_payload()
    payload["volatility"] = {"atr14_m15": 2}
    payload["fimathe"]["targets"] = [
        {"label": "T1", "price": 100 + direction * 5},
        {"label": "T2", "price": 100 + direction * 10},
    ]
    row = VerdictRow(
        action="enter",
        side="buy" if direction == 1 else "sell",
        entry=100,
        stop=100 - direction * 4,
        target_label="T2",
    )

    def bar(i, best, worst, close=0):
        a, b = 100 + direction * best, 100 - direction * worst
        return Bar(START + timedelta(minutes=15 * i), 100, max(a, b), min(a, b), 100 + direction * close)

    first = bar(0, 5, 2)
    tie = bar(1, 11, 4)
    win = label_outcome(row, payload, [first, bar(1, 10, 1)])
    assert win.hit_t1_first and win.hit_t2_first and not win.hit_stop_first
    assert (win.green, win.green_t2, win.r_multiple) == (True, True, 2.5)
    assert (win.mfe_atr, win.mae_atr) == (5, 1)
    stopped = label_outcome(row, payload, [tie, bar(2, 15, 1)])
    assert stopped.hit_stop_first and not stopped.hit_t1_first and not stopped.hit_t2_first
    assert (stopped.green, stopped.green_t2, stopped.r_multiple) == (False, False, -1)
    for incomplete in (
        label_outcome(row, payload, [tie, bar(3, 15, 1)]),
        label_outcome(row, payload, [tie], START + timedelta(hours=1)),
    ):
        assert incomplete.hit_stop_first and incomplete.r_multiple == -1
        assert not incomplete.hit_t1_first and not incomplete.hit_t2_first
        assert incomplete.mfe_atr == incomplete.mae_atr == MISSING
    partial = label_outcome(row, payload, [first, tie])
    assert (partial.green, partial.green_t2, partial.r_multiple) == (True, False, -1)
    timeout = label_outcome(row, payload, [bar(0, 3, 1, 2)])
    assert not timeout.hit_stop_first and not timeout.green and timeout.r_multiple == 0.5
    assert label_outcome(row, payload, []) is None


def test_t2_when_t1_is_behind_entry_or_absent():
    row = VerdictRow(action="enter", side="buy", entry=132, stop=128, target_label="T2")
    payload = dossier_payload(targets=[{"label": "T1", "price": 130}, {"label": "T2", "price": 140}])
    bars = [Bar(START, 132, 135, 131, 133), Bar(START + timedelta(minutes=15), 133, 134, 128, 129)]
    loss = label_outcome(row, payload, bars)
    assert loss.hit_t1_first == MISSING and loss.hit_t2_first is False
    assert loss.r_multiple == -1 and loss.hit_stop_first is True

    payload["fimathe"]["targets"][0]["price"] = None
    win = label_outcome(row, payload, [Bar(START, 132, 140, 131, 139)], START + timedelta(hours=1))
    assert win.hit_t1_first == MISSING and win.hit_t2_first is True
    assert win.r_multiple == 2 and win.hit_stop_first is False


def test_weekly_t1_only_counts_eligible_entries(client, factory, clock, settings):
    clock.now = START
    settings.calib_min_sample = 1
    payload = dossier_payload(targets=[{"label": "T1", "price": 130}, {"label": "T2", "price": 140}])
    insert_dossier(factory, DOS, payload)
    for p, entry in [(0.7, 132), (0.8, 129), (0.9, 132)]:
        b = body(entry=entry, stop=128, target=140, target_label="T2", answers__action__p=p)
        assert post(client, b).status_code == 201
    with factory.begin() as session:
        session.execute(insert(BarRow), [_row(START, 132), _row(START + timedelta(minutes=15), 129)])
    clock.advance(hours=1)
    params = {"week": "2026-W50", "horizon_h": 1}
    report = client.get(PATH, headers=hdr("read"), params=params).json()
    total = report["enter_all"]
    assert (total["n"], total["green"], total["green_rate"]) == (3, 1, 1)
    assert total["green_t2_rate"] == 0 and total["hit_stop_first"] == 2
    group = report["enter_by_probability"][0]
    assert (total["n_t1"], total["n_t2"]) == (1, 3)
    assert (group["status"], group["status_t1"], group["status_t2"]) == ("ok", "inconclusive", "ok")
    markdown = client.get(PATH + ".md", headers=hdr("read"), params=params).text
    assert "pendentes 0 · indisponíveis 0" in markdown
    assert "T2 · n_t1=1 (ok) · n_t2=3 (ok)" in markdown
    assert "n_t1=0 (inconclusive) · n_t2=1 (ok)" in markdown
    assert group["n"] == 1 and group["green"] == group["green_rate"] == MISSING
    assert report["monotonic_check"]["higher_buckets_win_more"] == "inconclusive"
    assert (
        "| 0.70-0.79 | 1 | missing | missing |"
        in client.get(PATH + ".md", headers=hdr("read"), params=params).text
    )


def test_hypothetical_entry_uses_saved_trigger_and_handles_missing_levels():
    row = VerdictRow(action="pass", side="buy", entry=100, target=101, stop=99, target_label="T2")
    payload = dossier_payload(preferred_target=MISSING, trigger__bar={"c": 4080}, stop_suggestion__price=4070)
    bars = [Bar(START, 4080, 4086, 4078, 4084)]
    outcome = label_outcome(row, payload, bars)
    assert outcome.target_label == "T1" and outcome.r_multiple == 0.6
    assert outcome.green and not outcome.green_t2
    assert outcome.mfe_atr == outcome.mae_atr == MISSING
    payload["fimathe"]["stop_suggestion"] = MISSING
    assert label_outcome(row, payload, bars) is None


def test_weekly_report_and_markdown(client, factory, clock, settings):
    clock.now = START + timedelta(minutes=1)
    insert_dossier(factory, DOS, dossier_payload(stop_suggestion__price=4070))
    old = post(client, body(executed=True)).json()["verdict_id"]
    for p, target, label in [(0.7, 4090, "T1"), (0.8, 4094, "T2"), (0.9, 4086, "T1")]:
        result = post(
            client,
            body(
                entry=4078,
                stop=4070,
                target=target,
                target_label=label,
                answers__action__p=p,
                executed=p != 0.9,
            ),
        )
        assert result.status_code == 201, result.text
        if p == 0.7:
            patch = client.patch(
                "/v1/verdicts/" + result.json()["verdict_id"],
                headers=hdr("verdicts"),
                json={"manual_result_r": 0.0},
            )
            assert patch.status_code == 200
    for action in ("pass", "wait_retest"):
        result = post(
            client,
            body(
                entry=100,
                stop=99,
                target=101,
                answers__action={"answer": action, "p": 0.8},
                gate=failed_gate("action_enter_p"),
            ),
        )
        assert result.status_code == 201, result.text
    with factory() as session:
        # A primeira vela já estava aberta. Só as três M15 seguintes entram no horizonte.
        session.execute(
            insert(BarRow),
            [
                _row(START, 4060),
                _row(START + timedelta(minutes=15), 4085),
                _row(START + timedelta(minutes=30), 4082),
                _row(START + timedelta(minutes=45), 4082),
                _row(START + timedelta(minutes=45), 4060, "H1"),
                _row(START + timedelta(hours=1), 4094),
            ],
        )
        session.commit()
    params = {"week": "2026-W50", "horizon_h": 1}
    pending = client.get(PATH, headers=hdr("read"), params=params).json()
    assert pending["enter_filters"]["by_source"] == {}
    assert pending["manual_vs_mechanical"]["n_executed"] == 0
    assert pending["excluded"]["pending"] == 6 and pending["enter_all"]["n"] == 0
    clock.advance(days=7)
    assert post(client, body(supersedes=old)).status_code == 201
    response = client.get(PATH, headers=hdr("read"), params=params)
    assert response.status_code == 200, response.text
    data = response.json()
    assert "null" not in response.text
    assert next(iter(data["enter_filters"]["by_source"].values()))["atr"]["n_unknown"] == 3
    paired = data["manual_vs_mechanical"]
    assert paired["n_executed"] == 2 and paired["n_paired"] == paired["n_missing_manual"] == 1
    assert paired["avg_manual_r"] == 0 and paired["avg_delta_r"] == -0.5
    assert paired["by_target_label"]["T2"]["avg_manual_r"] == MISSING
    assert data["enter_by_htf_alignment"]["unknown"]["n"] == 3
    assert data["opportunity_summary"] == {
        "n_opportunities": 5,
        "n_enter": 3,
        "n_pass_or_wait": 2,
        "avg_r_per_opportunity": 0.4,
        "status": "inconclusive",
    }
    assert data["totals"] == {"verdicts": 5, "enter": 3, "pass": 1, "wait_retest": 1}
    assert data["enter_all"]["green_rate"] == pytest.approx(2 / 3)
    assert data["enter_all"]["status"] == "inconclusive"
    assert data["enter_all"]["green_t2_rate"] == 0
    assert data["expectancy_r"]["enter_all"] == pytest.approx(2 / 3)
    assert data["expectancy_r"]["by_target_label"] == {"T1": 0.75, "T2": 0.5}
    assert data["expectancy_r"]["by_state"]["buy_triggered"] == pytest.approx(2 / 3)
    assert data["passes"]["n"] == data["passes"]["would_be_green_after_horizon"] == 2
    assert data["passes"]["avg_r"] == data["passes"]["rate"] == 1
    assert [(g["n"], g["green"], g["avg_r"]) for g in data["enter_by_probability"]] == [
        (1, 0, 0.5),
        (1, 1, 0.5),
        (1, 1, 1.0),
    ]
    assert data["monotonic_check"]["higher_buckets_win_more"] == "inconclusive"
    assert data["warnings"]
    assert client.get(PATH, headers=hdr("verdicts"), params=params).content == response.content
    md = client.get(PATH + ".md", headers=hdr("read"), params=params)
    assert md.headers["content-type"] == "text/markdown; charset=utf-8"
    assert "| T1 | 2 | 1 | 0.5 | 0.0 | 0.75 | inconclusive |" in md.text
    assert "2026-W50" in md.text and "buy_triggered" in md.text
    settings.calib_min_sample = 1
    data = client.get(PATH, headers=hdr("read"), params=params).json()
    assert data["monotonic_check"]["higher_buckets_win_more"] is False
    assert data["warnings"] == []

    with factory.begin() as session:
        session.execute(update(VerdictRow).where(VerdictRow.executed.is_(True)).values(manual_result_r=1e308))
    legacy = client.get(PATH, headers=hdr("read"), params=params).json()
    assert legacy["manual_vs_mechanical"]["avg_manual_r"] == 1e308
    assert client.get(PATH + ".md", headers=hdr("read"), params=params).status_code == 200


def test_empty_missing_and_scopes(client, clock, factory):
    clock.now = utc(2027, 1, 5)
    response = client.get(PATH, headers=hdr("read"))
    report = response.json()
    assert report["week"] == "2026-W53" and report["horizon_h"] == 24
    assert report["expectancy_r"]["enter_all"] == MISSING
    assert report.pop("missing") == sorted(missing_paths(report))
    assert "null" not in response.text
    assert client.get(PATH, headers=hdr("ingest")).status_code == 403
    assert client.get(PATH + ".md").status_code == 401
    for params in ({"week": "2026-W2"}, {"week": "2025-W53"}, {"week": "2026-W00"}, {"horizon_h": 0}):
        assert client.get(PATH, params=params, headers=hdr("read")).status_code == 422
    insert_dossier(factory, DOS, dossier_payload())
    assert post(client, body()).status_code == 201
    clock.advance(days=7)
    report = client.get(PATH, headers=hdr("read")).json()
    assert report["excluded"]["unavailable"] == 1
    assert report["totals"]["enter"] == 1 and report["enter_all"]["n"] == 0


def test_horizon_requires_last_m15_unless_terminal(client, clock, factory):
    clock.now = START
    insert_dossier(factory, DOS, dossier_payload())
    assert post(client, body()).status_code == 201
    with factory.begin() as session:
        session.execute(insert(BarRow), [_row(START, 4080)])
    clock.advance(hours=1)

    def report():
        return client.get(PATH, headers=hdr("read"), params={"week": "2026-W50", "horizon_h": 1}).json()

    assert report()["excluded"]["unavailable"] == 1
    with factory.begin() as session:
        session.execute(insert(BarRow), [_row(START + timedelta(minutes=30), 4080)])
    assert report()["excluded"]["unavailable"] == 1
    with factory.begin() as session:
        session.execute(insert(BarRow), [_row(START + timedelta(minutes=15), 4080)])
    assert report()["excluded"]["unavailable"] == 1
    with factory.begin() as session:
        session.execute(insert(BarRow), [_row(START + timedelta(minutes=45), 4060)])
    assert report()["enter_all"]["n"] == 1
    friday = Bar(utc(2026, 12, 11, 21, 45), 4080, 4081, 4079, 4080)
    row = VerdictRow(action="enter", side="buy", entry=4080, stop=4070)
    sunday = utc(2026, 12, 13, 23, 15)
    assert label_outcome(row, dossier_payload(), [friday], sunday - timedelta(seconds=1))
    assert label_outcome(row, dossier_payload(), [friday], sunday) is None
    terminal = Bar(START, 4080, 4094, 4079, 4080)
    assert label_outcome(row, dossier_payload(), [terminal], clock()).green


@pytest.mark.parametrize("before,high,low", [(4081, 4086, 4079), (4086, 4094, 4079), (4081, 4081, 4070)])
def test_unresolved_gap_before_t1_t2_or_stop(before, high, low):
    row = VerdictRow(created_at=START, action="enter", side="buy", entry=4080, stop=4070)
    payload = dossier_payload()
    early = Bar(START, 4080, before, 4079, 4080)
    later = Bar(START + timedelta(minutes=30), 4080, high, low, 4080)
    assert label_outcome(row, payload, [early, later]) is None
    assert label_outcome(row, payload, [later]) is None
    row.created_at = START + timedelta(minutes=15, microseconds=1)
    assert label_outcome(row, payload, [later]) is not None


def test_other_target_and_terminal_gap():
    row = VerdictRow(
        created_at=START, action="enter", side="buy", entry=4080, stop=4070, target_label="other", target=4100
    )
    bars = [Bar(START, 4080, 4094, 4079, 4080), Bar(START + timedelta(minutes=30), 4080, 4100, 4079, 4080)]
    assert label_outcome(row, dossier_payload(), bars) is None
    row.target = 4090
    assert label_outcome(row, dossier_payload(), bars).green_t2


@pytest.mark.parametrize("day,reopen", [(10, 10), (11, 13)])
def test_market_break_is_not_a_gap(day, reopen):
    first = utc(2026, 12, day, 21, 45)
    row = VerdictRow(created_at=first, action="enter", side="buy", entry=4080, stop=4070)
    bars = [Bar(first, 4080, 4081, 4079, 4080), Bar(utc(2026, 12, reopen, 23), 4080, 4094, 4079, 4080)]
    assert label_outcome(row, dossier_payload(), bars).green_t2
    row.created_at = bars[0].close_time_utc
    assert label_outcome(row, dossier_payload(), bars[1:]).green_t2


def test_last_full_bar_can_change_unresolved_outcome():
    row = VerdictRow(created_at=START, action="enter", side="buy", entry=4080, stop=4070)
    bars = [Bar(START + timedelta(minutes=i), 4080, 4081, 4079, 4080) for i in (0, 15, 30)]
    cutoff = START + timedelta(hours=1)
    assert label_outcome(row, dossier_payload(), bars, cutoff - timedelta(seconds=1))
    assert label_outcome(row, dossier_payload(), bars, cutoff) is None
    bars.append(Bar(START + timedelta(minutes=45), 4080, 4081, 4069, 4070))
    assert label_outcome(row, dossier_payload(), bars, cutoff).hit_stop_first


@pytest.mark.parametrize(
    "d1,h4,bucket",
    [
        (True, True, "aligned_d1_h4"),
        (True, False, "d1_aligned_h4_against"),
        (False, True, "d1_against"),
        (True, MISSING, "unknown"),
    ],
)
def test_weekly_context(client, clock, factory, d1, h4, bucket):
    clock.now = START
    payload = dossier_payload()
    payload["session"] = {"liquidity_session": "ny_late"}
    payload["trend"] = {"d1": {"ema50_gt_ema200": d1}, "h4": {"ema50_gt_ema200": h4}}
    insert_dossier(factory, DOS, payload)
    assert post(client, body(entry=4080, stop=4070)).status_code == 201
    with factory.begin() as session:
        session.execute(insert(BarRow), [_row(START, 4060)])
    clock.advance(hours=1)
    data = client.get(PATH, headers=hdr("read"), params={"week": "2026-W50", "horizon_h": 1}).json()
    assert data["enter_by_htf_alignment"][bucket]["n"] == 1
    assert data["enter_by_liquidity_session"]["ny_late"]["n"] == 1


@pytest.mark.parametrize("tf", ["d1", "h4", None])
def test_weekly_neutral_or_legacy_context(client, clock, factory, tf):
    clock.now = START
    payload = dossier_payload()
    payload["session"] = MISSING
    payload["trend"] = MISSING
    if tf:
        payload["trend"] = {key: {"ema50_gt_ema200": False} for key in ("d1", "h4")}
        payload["trend"][tf].update(ema50=4080, ema200=4080.0)
    insert_dossier(factory, DOS, payload)
    assert post(client, body(entry=4080, stop=4070)).status_code == 201
    with factory.begin() as session:
        session.execute(insert(BarRow), [_row(START, 4060)])
    clock.advance(hours=1)
    data = client.get(PATH, headers=hdr("read"), params={"week": "2026-W50", "horizon_h": 1}).json()
    assert data["enter_by_htf_alignment"]["unknown"]["n"] == 1


def test_legacy_extreme_outcome_stats():
    outcome = Outcome("T1", True, False, False, 1e308, float("inf"), -1e308)
    stats = _stats([outcome, outcome], 1)
    assert stats["avg_mfe_atr"] == 1e308
    assert stats["avg_mae_atr"] == MISSING
    assert stats["avg_r"] == -1e308
