"""`POST/GET/PATCH /v1/verdicts`: schema, coerência §6.9, overrides, alias, append-only
(critérios 35 e 36)."""

from __future__ import annotations

import copy
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from typing import Any

import pytest
from sqlalchemy import text

from tests.slice_e.conftest import dossier_payload, hdr, insert_dossier
from xau.models import VerdictRow
from xau.services.gate import load_gate_config

DOS = "dos_20261210T204107Z_cr4062-4070_buy_9f3a1c"

GOOD: dict[str, Any] = {
    "dossier_id": DOS,
    "side": "buy",
    "cr": {"high": 4070.0, "low": 4062.0},
    "zn_outer_edge": 4078.0,
    "entry": 4079.8,
    "stop": 4061.7,
    "target": 4086.0,
    "target_label": "T1",
    "answers": {
        "cr_valid": {"answer": "yes", "p": 0.80},
        "closed_beyond_zn": {"answer": "yes", "p": 0.90},
        "with_50_context": {"answer": "yes", "p": 0.72},
        "late": {"answer": "no", "p": 0.70},
        "news_risk": {"score": 1, "p": 0.90},
        "action": {"answer": "enter", "p": 0.72},
    },
    "gate": {"version": "gate.fimathe.v2", "passed": True, "failed_conditions": [], "applied_by": "trader"},
    "executed": False,
    "notes": "free text",
}


def body(**changes: Any) -> dict[str, Any]:
    """Cópia de GOOD; chaves `answers__late` = substitui `answers.late`."""
    b = copy.deepcopy(GOOD)
    for path, value in changes.items():
        cur = b
        parts = path.split("__")
        for part in parts[:-1]:
            cur = cur[part]
        if value is ...:
            del cur[parts[-1]]
        else:
            cur[parts[-1]] = value
    return b


def failed_gate(*conds: str) -> dict[str, Any]:
    return {
        "version": "gate.fimathe.v2",
        "passed": False,
        "failed_conditions": list(conds),
        "applied_by": "trader",
    }


@pytest.fixture
def sha(factory) -> str:
    return insert_dossier(factory, DOS, dossier_payload())


def post(client, b: dict[str, Any], scope: str = "verdicts"):
    return client.post("/v1/verdicts", json=b, headers=hdr(scope))


def err(r) -> tuple[int, str, str]:
    e = r.json()["error"]
    return r.status_code, e["code"], e["message"]


def test_post_happy_path(client, factory, sha, clock) -> None:
    r = post(client, GOOD)
    assert r.status_code == 201, r.text
    data = r.json()
    assert data == {"verdict_id": "ver_000001", "created_at": "2026-12-10T20:41:07Z", "dossier_sha256": sha}
    with factory() as s:
        row = s.get(VerdictRow, "ver_000001")
        assert row is not None
        assert row.gate_json == GOOD["gate"]  # gravado como veio
        assert row.answers_json["closed_beyond_zn"] == {"answer": "yes", "p": 0.9}
        assert row.action == "enter" and row.side == "buy" and row.target_label == "T1"
        assert row.override is False and row.override_rules == [] and row.created_by
        assert row.request_json is not None and row.request_json["cr"] == {"high": 4070.0, "low": 4062.0}
    assert post(client, GOOD).json()["verdict_id"] == "ver_000002"


def test_criterion_36_no_min_rr(client, sha) -> None:
    # risco 16.3, alvo a 4.9 → R:R ≈ 0.3; demais condições ok → aceito com passed=true
    b = body(entry=4078.0, stop=4061.7, target=4082.9)
    assert (b["target"] - b["entry"]) / (b["entry"] - b["stop"]) == pytest.approx(0.3, abs=0.01)
    assert post(client, b).status_code == 201


def test_gate_yaml_has_no_min_rr(tmp_path: Path) -> None:
    cfg = load_gate_config("config/gate.yaml")
    assert cfg.version == "gate.fimathe.v2" and cfg.action_enter_min_p == 0.70 and cfg.news_risk_max == 3
    assert not any("rr" in c for c in cfg.conditions)
    bad = tmp_path / "gate.yaml"
    bad.write_text(
        Path("config/gate.yaml").read_text(encoding="utf-8").replace("min_rr: none", "min_rr: 1.5"),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="min_rr"):
        load_gate_config(bad)


def test_dossier_not_found(client) -> None:
    r = post(client, GOOD)
    assert err(r)[:2] == (404, "dossier_not_found")


@pytest.mark.parametrize(
    "changes",
    [
        {"answers__cr_valid__p": 1.01},
        {"answers__action__p": -0.1},
        {"answers__news_risk__score": 6},
        {"answers__late__answer": "maybe"},
        {"answers__action__answer": "buy_now"},
        {"target_label": "T3"},
        {"side": "long"},
        {"answers__closed_beyond_zn": ...},
        {"answers__closed_outside": {"answer": "yes", "p": 0.9}},  # as duas chaves ao mesmo tempo
        {"answers__extra_question": {"answer": "yes", "p": 0.5}},
        {"unexpected": 1},
        {"gate": ...},
    ],
)
def test_schema_validation(client, sha, changes) -> None:
    r = post(client, body(**changes))
    assert err(r)[:2] == (422, "validation_error")


def test_scope(client, sha) -> None:
    assert post(client, GOOD, scope="read").status_code == 403
    assert client.get("/v1/verdicts", headers=hdr("read")).status_code == 403
    assert client.post("/v1/verdicts", json=GOOD).status_code == 401


@pytest.mark.parametrize(
    ("changes", "rule"),
    [
        # gate.passed=true com condição que não vale (exemplos do brief)
        ({"answers__action": {"answer": "wait_retest", "p": 0.9}}, "action_enter_p"),
        ({"answers__action__p": 0.69}, "action_enter_p"),
        ({"answers__news_risk__score": 4}, "news_risk_max"),
        ({"answers__late__answer": "yes"}, "late_no"),
        ({"answers__cr_valid__answer": "no"}, "cr_valid"),
        ({"answers__with_50_context__answer": "no"}, "with_50_context"),
        ({"answers__closed_beyond_zn__answer": "no"}, "closed_beyond_zn"),
        ({"gate__version": "gate.fimathe.v1"}, "gate_version"),
        ({"gate__failed_conditions": ["late_no"]}, "passed_with_failed_conditions"),
        ({"side": "sell"}, "side_mismatch"),
        ({"gate": failed_gate()}, "failed_without_conditions"),
        ({"gate": failed_gate("min_rr")}, "unknown_condition"),
        ({"gate": failed_gate("cr_valid")}, "failed_condition_holds"),
    ],
)
def test_gate_inconsistent_rules(client, sha, changes, rule) -> None:
    status, code, message = err(post(client, body(**changes)))
    assert (status, code) == (422, "gate_inconsistent")
    assert message.startswith(f"rule={rule}:")


def _with_dossier(factory, dossier_id: str, **fimathe: Any) -> None:
    insert_dossier(factory, dossier_id, dossier_payload(**fimathe))


def test_passed_requires_triggered_state_and_stop(client, factory) -> None:
    _with_dossier(factory, "d_inv", state_detail__invalidated=True)
    r = post(client, body(dossier_id="d_inv"))
    assert err(r)[2].startswith("rule=state_triggered_same_side:")
    _with_dossier(factory, "d_nostop", stop_suggestion="missing")
    assert err(post(client, body(dossier_id="d_nostop")))[2].startswith("rule=stop_suggestion_present:")
    ok = post(client, body(dossier_id="d_nostop", gate=failed_gate("stop_suggestion_present")))
    assert ok.status_code == 201


def test_enter_requires_trigger_not_invalidated_not_late(client, factory) -> None:
    _with_dossier(factory, "d_armed", state="buy_armed", trigger__occurred=False)
    b = body(
        dossier_id="d_armed",
        gate=failed_gate("state_triggered_same_side"),
        answers__closed_beyond_zn__answer="no",
    )
    assert err(post(client, b))[2].startswith("rule=enter_without_trigger:")

    _with_dossier(factory, "d_inv2", state="invalidated", state_detail__invalidated=True)
    b = body(dossier_id="d_inv2", gate=failed_gate("state_triggered_same_side"))
    assert err(post(client, b))[2].startswith("rule=enter_on_invalidated:")

    _with_dossier(factory, "d_late", consumed__late_flag=True)
    b = body(dossier_id="d_late", gate=failed_gate("late_no"), answers__late__answer="yes")
    assert err(post(client, b))[2].startswith("rule=late_requires_wait_or_pass:")
    b["answers"]["action"] = {"answer": "wait_retest", "p": 0.8}
    b["gate"] = failed_gate("action_enter_p", "late_no")
    assert post(client, b).status_code == 201


def test_armed_or_waiting_requires_pass(client, factory) -> None:
    _with_dossier(factory, "d_wait", state="waiting", trigger__occurred=False)
    b = body(
        dossier_id="d_wait",
        answers__closed_beyond_zn__answer="no",
        answers__action={"answer": "wait_retest", "p": 0.6},
        gate=failed_gate("action_enter_p", "closed_beyond_zn", "state_triggered_same_side"),
    )
    assert err(post(client, b))[2].startswith("rule=no_trigger_requires_pass:")
    b["answers"]["action"] = {"answer": "pass", "p": 0.8}
    assert post(client, b).status_code == 201


def test_fact_contradictions_need_override_with_notes(client, factory) -> None:
    _with_dossier(factory, "d_nt", state="sell_triggered", trigger__occurred=False)
    b = body(
        dossier_id="d_nt",
        answers__action={"answer": "pass", "p": 0.8},
        gate=failed_gate("action_enter_p", "state_triggered_same_side"),
    )
    status, code, msg = err(post(client, b))
    assert (status, code) == (422, "gate_inconsistent")
    assert msg.startswith("rule=closed_beyond_zn_vs_engine_trigger:") and "override=true" in msg
    b["override"] = True
    b["notes"] = "   "
    assert post(client, b).status_code == 422
    b["notes"] = "M15 closed beyond on the broker chart; engine bar data lagging"
    r = post(client, b)
    assert r.status_code == 201
    rows = client.get("/v1/verdicts", headers=hdr("verdicts")).json()["verdicts"]
    assert rows[-1]["override"] is True and rows[-1]["override_rules"] == [
        "closed_beyond_zn_vs_engine_trigger"
    ]

    _with_dossier(factory, "d_lf", consumed__late_flag=True)
    b = body(
        dossier_id="d_lf", answers__action={"answer": "pass", "p": 0.8}, gate=failed_gate("action_enter_p")
    )
    assert err(post(client, b))[2].startswith("rule=late_vs_engine_late_flag:")
    b.update(override=True, notes="measured from my own ZN edge")
    assert post(client, b).status_code == 201


def test_closed_outside_alias(client, factory, sha) -> None:
    legacy = body()
    legacy["answers"]["closed_outside"] = legacy["answers"].pop("closed_beyond_zn")
    status, code, _ = err(post(client, legacy))
    assert (status, code) == (422, "question_key_mismatch")

    _with_dossier(
        factory, "d_legacy", entry_trigger_mode="close_beyond_cr_edge", geometry_mode="opposite_to_breakout"
    )
    legacy["dossier_id"] = "d_legacy"
    r = post(client, legacy)
    assert r.status_code == 201, r.text
    row = client.get("/v1/verdicts", headers=hdr("verdicts")).json()["verdicts"][-1]
    assert "closed_beyond_zn" in row["answers"] and "closed_outside" not in row["answers"]


def test_list_filters_and_supersedes(client, clock, sha) -> None:
    first = post(client, GOOD).json()["verdict_id"]
    clock.advance(minutes=5)
    passed = body(
        answers__action={"answer": "pass", "p": 0.8}, gate=failed_gate("action_enter_p"), supersedes=first
    )
    second = post(client, passed).json()["verdict_id"]
    bad = body(supersedes="ver_999999")
    assert err(post(client, bad))[:2] == (422, "supersedes_not_found")

    data = client.get("/v1/verdicts", headers=hdr("verdicts")).json()
    assert data["count"] == 2
    v1, v2 = data["verdicts"]
    assert v1["verdict_id"] == first and v1["superseded_by"] == [second] and v1["supersedes"] == "missing"
    assert v2["supersedes"] == first and v2["executed"] is False and v2["fill_price"] == "missing"
    detail = client.get(f"/v1/verdicts/{first}", headers=hdr("verdicts")).json()
    assert "fill_price" in detail.pop("missing")
    assert detail == v1
    assert client.get(f"/v1/verdicts/{first}", headers=hdr("read")).status_code == 403
    missing = client.get("/v1/verdicts/unknown", headers=hdr("verdicts"))
    assert err(missing)[:2] == (404, "verdict_not_found")
    assert "null" not in client.get("/v1/verdicts", headers=hdr("verdicts")).text

    only_pass = client.get("/v1/verdicts?action=pass", headers=hdr("verdicts")).json()
    assert [v["verdict_id"] for v in only_pass["verdicts"]] == [second]
    window = client.get(
        "/v1/verdicts",
        params={"from": "2026-12-10T20:42:00Z", "to": "2026-12-10T21:00:00Z"},
        headers=hdr("verdicts"),
    ).json()
    assert [v["verdict_id"] for v in window["verdicts"]] == [second]
    r = client.get(
        "/v1/verdicts",
        params={"from": "2026-12-11T00:00:00Z", "to": "2026-12-10T00:00:00Z"},
        headers=hdr("verdicts"),
    )
    assert r.status_code == 422
    assert client.get("/v1/verdicts?action=buy", headers=hdr("verdicts")).status_code == 422


def test_patch_only_real_result_fields(client, factory, sha) -> None:
    vid = post(client, GOOD).json()["verdict_id"]
    url = f"/v1/verdicts/{vid}"
    r = client.patch(
        url,
        json={
            "executed": True,
            "fill_price": 4080.1,
            "close_price": 4086.0,
            "closed_at": "2026-12-10T19:30:00-03:00",
            "manual_result_r": 0.36,
        },
        headers=hdr("verdicts"),
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert (
        out["executed"] is True
        and out["closed_at"] == "2026-12-10T22:30:00Z"
        and out["manual_result_r"] == 0.36
    )
    assert out["answers"]["action"]["answer"] == "enter" and out["gate"] == GOOD["gate"]

    for bad in (
        {"answers": {}},
        {"gate": {"passed": False}},
        {"action": "pass"},
        {"executed": True, "notes": "x"},
    ):
        status, code, _ = err(client.patch(url, json=bad, headers=hdr("verdicts")))
        assert (status, code) == (422, "immutable_field")
    assert err(client.patch(url, json={}, headers=hdr("verdicts")))[:2] == (422, "validation_error")
    assert (
        err(client.patch(url, json={"closed_at": "2026-12-10T19:30:00"}, headers=hdr("verdicts")))[0] == 422
    )
    assert err(client.patch(url, json={"fill_price": None}, headers=hdr("verdicts")))[0] == 422
    assert err(client.patch(url, json={"executed": "kinda"}, headers=hdr("verdicts")))[0] == 422
    assert err(client.patch("/v1/verdicts/ver_404404", json={"executed": True}, headers=hdr("verdicts")))[
        :2
    ] == (
        404,
        "verdict_not_found",
    )
    assert client.patch(url, json={"executed": False}, headers=hdr("read")).status_code == 403

    # append-only no banco também (trigger da migração 0002 cobre as colunas novas)
    with factory() as s:
        for col in ("answers_json = '{}'", "dossier_sha256 = 'x'", "override = 1", "request_json = '{}'"):
            with pytest.raises(Exception, match="append-only"):
                s.execute(text(f"UPDATE verdicts SET {col} WHERE verdict_id = :v"), {"v": vid})
            s.rollback()


def test_verdict_order_applies_before_limit(client, clock, sha):
    ids = [post(client, body()).json()["verdict_id"] for _ in range(2)]
    clock.advance(seconds=1)
    ids.append(post(client, body()).json()["verdict_id"])

    def listing(**params):
        result = client.get("/v1/verdicts", headers=hdr("verdicts"), params={"limit": 2, **params})
        assert result.status_code == 200 and "null" not in result.text
        return [v["verdict_id"] for v in result.json()["verdicts"]]

    assert listing() == listing(order="asc") == ids[:2]
    assert listing(order="desc") == ids[:0:-1]
    assert client.get("/v1/verdicts?order=unknown", headers=hdr("verdicts")).status_code == 422


def test_only_one_concurrent_correction(client, sha):
    original = post(client, GOOD).json()["verdict_id"]
    barrier = Barrier(2, timeout=5)

    def correct(_):
        barrier.wait()
        return post(client, body(supersedes=original))

    with ThreadPoolExecutor(max_workers=2) as pool:
        ok, conflict = sorted(pool.map(correct, range(2)), key=lambda r: r.status_code)
    assert ok.status_code == 201
    assert err(conflict)[:2] == (409, "verdict_already_superseded")
    assert post(client, body(supersedes=ok.json()["verdict_id"])).status_code == 201
