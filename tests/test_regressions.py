"""One test per bug found on 2026-12-22. Each fails on the code before the fix."""

from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

import spectral_canary.store as store_module
from spectral_canary.auth import ensure_operators_file
from spectral_canary.contract import capabilities_answer
from spectral_canary.controller import ReleaseError
from spectral_canary.data import load_split_csv
from spectral_canary.drivers import InProcessDriver
from spectral_canary.fixtures import fixture_runtime
from spectral_canary.gates import run_offline_gate
from spectral_canary.llm.evals import run_suite
from spectral_canary.llm.monitor import evaluate_llm_window, input_drift
from spectral_canary.llm.policy import LLMCanaryPolicy
from spectral_canary.paths import PROJECT_ROOT, state_paths
from spectral_canary.scenarios import CHAOS_SCENARIOS, _canary
from spectral_canary.schema import decode_row, validate_record
from spectral_canary.store import Store
from test_llm_lane import llm_rt  # noqa: F401 - fixture

ELIGIBLE = {"promotion_eligible": True, "labels_sufficient": True, "verdict": "healthy", "window_index": 2}


def _features(rt: Any, i: int = 0) -> dict[str, Any]:
    X, _, _ = load_split_csv(rt.paths.data / "val.csv")
    return decode_row(X[i])


def _promote(rt: Any, version: str) -> str:
    rid = _canary(InProcessDriver(rt), version, f"p-{version}")
    rt.store.update_release(rid, last_evaluation=ELIGIBLE, healthy_windows=2)
    rt.controller.approve(rid, "release-manager", "release_manager")
    return rid


# -- release state machine ----------------------------------------------------------------------------------
def test_a_resumed_canary_earns_its_eligibility_again(rt) -> None:
    rid = _canary(InProcessDriver(rt), "v2-hgb", "t")
    rt.store.update_release(rid, last_evaluation=ELIGIBLE, healthy_windows=2)
    rt.controller.pause(rid, "x", "capacity")
    rt.controller.to_canary(rid, "x")
    with pytest.raises(ReleaseError, match="not eligible"):
        rt.controller.approve(rid, "release-manager", "release_manager")


def test_a_second_validated_release_cannot_start_while_one_is_active(rt) -> None:
    d = InProcessDriver(rt)
    waiting = d.propose("v2-hgb")["release_id"]
    active = _canary(d, "v2-hgb", "t")
    with pytest.raises(ReleaseError, match="already active"):
        rt.controller.to_staging(waiting, "x")
    assert rt.store.deployment().release_id == active


def test_a_release_gated_against_an_older_champion_cannot_start(rt) -> None:
    waiting = InProcessDriver(rt).propose("v3-hgb-fresh")["release_id"]
    _promote(rt, "v2-hgb")
    with pytest.raises(ReleaseError, match="propose the candidate again"):
        rt.controller.to_staging(waiting, "x")


def test_rolling_back_the_champion_ends_the_canary_measured_against_it(rt) -> None:
    first = _promote(rt, "v2-hgb")
    second = _canary(InProcessDriver(rt), "v3-hgb-fresh", "t")
    out = rt.controller.rollback(first, "x", "manual", "bad model")
    assert out["rollback_status"] == "rolled_back"
    dep = rt.store.deployment()
    assert (dep.champion_version, dep.mode, dep.release_id) == ("v1-logreg", "none", None)
    assert rt.store.get_release(second)["state"] == "rolled_back"
    assert rt.controller.active_release() is None


def test_a_superseded_release_cannot_be_rolled_back(rt) -> None:
    first = _promote(rt, "v2-hgb")
    _promote(rt, "v3-hgb-fresh")
    with pytest.raises(ReleaseError, match="no longer serves"):
        rt.controller.rollback(first, "x", "manual", "late")
    assert rt.store.deployment().champion_version == "v3-hgb-fresh"


def test_a_window_too_small_to_judge_keeps_eligibility(rt, monkeypatch) -> None:
    rid = _canary(InProcessDriver(rt), "v2-hgb", "t")
    verdict = {"now": "insufficient_evidence"}

    def window(*_: Any) -> dict[str, Any]:
        return {
            "verdict": verdict["now"],
            "window_index": 1,
            "breaches": [],
            "insufficient": [],
            "labels_sufficient": True,
            "window_requests": 3,
            "arms": {},
            "labeled_cumulative": {},
            "drift": {"status": "stable"},
        }

    monkeypatch.setattr(rt.controller, "_evaluate_window", window)
    assert rt.controller.evaluate(rid)["promotion_eligible"] is False  # never earned
    verdict["now"] = "healthy"
    rt.controller.evaluate(rid)
    assert rt.controller.evaluate(rid)["promotion_eligible"] is True
    verdict["now"] = "insufficient_evidence"
    assert rt.controller.evaluate(rid)["promotion_eligible"] is True


def test_a_deleted_champion_file_is_recovered_at_startup(scw_home, tmp_path) -> None:
    home = tmp_path / "home"
    src = state_paths(scw_home)
    shutil.copytree(src.data, home / "data")
    shutil.copytree(src.artifacts, home / "artifacts")
    shutil.copytree(src.home / "secrets", home / "secrets")
    rt = fixture_runtime(tmp_path / "run", home=home)
    _promote(rt, "v2-hgb")
    canary = _canary(InProcessDriver(rt), "v3-hgb-fresh", "t")
    (home / "artifacts" / "v2-hgb" / "model.skops").unlink()
    assert "artifact_missing" in " ".join(rt.controller.health()["problems"])
    rt.close()
    rt2 = fixture_runtime(tmp_path / "run", home=home)
    try:
        assert {"action": "champion_reverted", "to": "v1-logreg"} in rt2.controller.recover()
        assert rt2.store.deployment().champion_version == "v1-logreg"
        assert rt2.store.get_release(canary)["state"] == "rolled_back"
        assert rt2.service.predict({"features": _features(rt2)}).body["model_version"] == "v1-logreg"
    finally:
        rt2.close()


# -- requests and telemetry ---------------------------------------------------------------------------------
def test_an_odd_request_does_not_cost_other_telemetry(rt) -> None:
    good = {"features": _features(rt), "context": {"simulated": True}}
    rt.service.predict({**good, "request_id": "before"})
    rt.service.predict({**good, "request_id": "odd-scenario", "context": {"scenario": {"a": 1}}})
    rt.service.predict({**good, "request_id": "lone-surrogate-\ud800"})  # not storable as text at all
    rt.service.predict({**good, "request_id": "after"})
    rt.service.writer.flush()
    ids = {r["request_id"] for r in rt.store.recent_requests()}
    assert {"before", "odd-scenario", "after"} <= ids


def test_a_busy_database_does_not_lose_telemetry(rt, monkeypatch) -> None:
    rt.service.writer.flush()
    real = rt.store.insert_requests

    def busy(_: Any) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(rt.store, "insert_requests", busy)
    rt.service.predict({"features": _features(rt), "request_id": "held"})
    with pytest.raises(sqlite3.OperationalError):
        rt.service.writer.flush()  # also when the writer thread took the row first: it keeps it
    monkeypatch.setattr(rt.store, "insert_requests", real)
    rt.service.writer.flush()
    assert "held" in {r["request_id"] for r in rt.store.recent_requests()}


def test_an_integer_beyond_the_float_range_is_a_schema_problem(rt) -> None:
    for name in ("account_age_days", "amount"):
        problems = validate_record({**_features(rt), name: 10**400})
        assert problems == [f"{name}: not finite"]


# -- audit log ----------------------------------------------------------------------------------------------
def test_event_times_are_part_of_the_chain_and_older_logs_still_verify(tmp_path: Path, monkeypatch) -> None:
    s = Store(tmp_path / "r.sqlite")
    real = store_module.event_hash
    with monkeypatch.context() as m:  # events written before the time was hashed
        m.setattr(store_module, "event_hash", lambda *a, **_: real(*a[:7]))
        s.append_event("old.event", {"i": 0})
        s.append_event("old.event", {"i": 1})
    for i in range(3):
        s.append_event("new.event", {"i": i})
    assert s.verify_event_chain()["ok"] is True
    conn = sqlite3.connect(tmp_path / "r.sqlite")
    conn.execute("DROP TRIGGER events_no_update")
    conn.execute("UPDATE events SET ts = ts - 86400 WHERE seq = 4")
    conn.commit()
    conn.close()
    res = s.verify_event_chain()
    assert res["ok"] is False and res["broken_at_seq"] == 4


def test_a_served_registry_records_the_run_id(scw_home, tmp_path, monkeypatch) -> None:
    from spectral_canary.runtime import build_runtime

    monkeypatch.setenv("SCW_RUN_ID", "demo-1")
    rt = build_runtime(scw_home, db_path=tmp_path / "r.sqlite")
    try:
        rt.store.append_event("test.event", {})
        assert rt.store.events()[-1]["run_id"] == "demo-1"
    finally:
        rt.close()


# -- reports ------------------------------------------------------------------------------------------------
def test_slices_with_too_little_support_are_named(rt) -> None:
    policy = rt.policy.offline_gate.model_copy(update={"min_slice_positives": 10**6})
    r = run_offline_gate("v2-hgb", "v1-logreg", rt.service.pool, rt.paths, policy)
    named = [c for c in r["checks"] if c["reason"].startswith("insufficient_support")]
    slices = rt.store.get_model("v2-hgb")["manifest"]["metrics"]["test"]["slices"]
    assert r["passed"] and {c["name"] for c in named} == {f"slice_recall:{s}" for s in slices}
    assert all(c["skipped"] for c in named)


def test_a_load_test_cell_without_one_answer_fails() -> None:
    from spectral_canary.loadtest import slo_compliance

    ok = {
        "mode": "champion",
        "concurrency": 4,
        "availability": 1.0,
        "latency_ms": {"p95": 1.0},
        "telemetry_dropped": 0,
    }
    dead = {**ok, "concurrency": 8, "availability": 0.0, "latency_ms": None}
    rows = slo_compliance([ok, dead, {**dead, "concurrency": 64}])
    assert [(r["cell"], r["availability_ok"], r["latency_p95_ok"]) for r in rows] == [
        ("champion-c4", True, True),
        ("champion-c8", False, False),
    ]


def test_capabilities_match_the_product() -> None:
    c = capabilities_answer()
    n = len(CHAOS_SCENARIOS) + 2  # plus restart_recovery and promotion_race
    assert any(f"{n} failure scenarios" in x for x in c["implemented"])
    assert not any("saturation" in x for x in c["not_implemented"])


def test_contract_check_accepts_a_state_directory_outside_the_repo(scw_home) -> None:
    p = subprocess.run(
        [sys.executable, "scripts/check_contract.py"],
        cwd=PROJECT_ROOT,
        env={**os.environ, "SCW_HOME": str(scw_home)},
        capture_output=True,
        text=True,
    )
    assert p.returncode == 0, p.stdout + p.stderr


# -- LLM lane -----------------------------------------------------------------------------------------------
def test_an_alert_with_unusual_fields_does_not_stop_the_guardrails(llm_rt) -> None:  # noqa: F811
    good = llm_rt.controller.gold_dev[0]["fields"]
    odd = [{"note": "x"}, {**good, "amount": "twelve"}, {**good, "declines_1h": -1}, {**good, "amount": 10**400}]
    assert input_drift([{"alert": {"fields": f}} for f in [good, *odd]])["n"] == 1
    assert input_drift([{"alert": {"fields": f}} for f in odd])["status"] == "no_data"


def test_an_eval_during_an_outage_is_not_reused_and_blocks(llm_rt) -> None:  # noqa: F811
    c, b = llm_rt.controller, llm_rt.backend
    b.fail_versions = {"triage-p2"}
    down = c.propose("triage-p2", "oncall-operator")
    assert down["state"] == "blocked" and "backend_answered_all_calls" in down["reason"]
    b.fail_versions = set()
    assert c.propose("triage-p2", "oncall-operator")["state"] == "validated"


def test_champion_call_errors_do_not_lower_the_bar(llm_rt, tmp_path) -> None:  # noqa: F811
    c, b = llm_rt.controller, llm_rt.backend
    for f in c.eval_dir.glob("triage-p1-*"):
        f.unlink()
    b.fail_versions = {"triage-p1"}
    out = c.propose("triage-p3", "oncall-operator")
    assert out["state"] == "blocked" and "backend_answered_all_calls" in out["reason"]
    b.fail_versions = set()
    lb, cases = llm_rt.service.pool.get("triage-p1"), c.gold_dev[:3]
    assert run_suite(lb, cases, b, 1, tmp_path, "0" * 64)[2] is False
    assert run_suite(lb, cases, b, 1, tmp_path, "0" * 64)[2] is True


def test_the_invalid_output_limit_is_applied() -> None:
    call = {"version": "c", "status": "ok", "latency_ms": 5.0, "input_tokens": 1, "output_tokens": 1, "escalate": True}
    rows = [{"arm": "candidate", "served_version": "c", "candidate": dict(call), "champion": call} for _ in range(100)]
    rows[0]["candidate"]["status"] = "invalid_output"
    price = {"input_usd_per_mtok": 0.1, "output_usd_per_mtok": 0.4}

    def breaches(limit: float) -> list[str]:
        policy = LLMCanaryPolicy(min_candidate_requests=50, max_error_rate=0.05, max_invalid_output_rate=limit)
        return evaluate_llm_window(rows, rows, policy, 1, "c", price)["breaches"]

    assert breaches(0.02) == []
    assert any("invalid-output rate" in b for b in breaches(0.005))


def test_two_processes_starting_at_once_share_one_set_of_tokens(tmp_path, monkeypatch) -> None:
    path = tmp_path / "secrets" / "operators.local.json"
    first = ensure_operators_file(path)
    seen = iter([False])  # the other process created the file just after this one looked
    real = Path.exists
    monkeypatch.setattr(Path, "exists", lambda self, **kw: next(seen, None) is None and real(self, **kw))
    assert ensure_operators_file(path) == first
    assert path.stat().st_mode & 0o777 == 0o600
    assert [p.name for p in path.parent.iterdir()] == [path.name]
