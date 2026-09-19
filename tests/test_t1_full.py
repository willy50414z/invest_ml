"""Formal T1 driver tests; all data paths are synthetic and DB-free."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from invest_ml.train import t1_full as t1
from invest_ml.train.coverage_gate import BROKER_KNOWN_ABSENT
from invest_ml.train.frames import UniverseCoverageError
from invest_ml.train.ledger import TrialLedger
from invest_ml.train.lending_zero_activity import LendingZeroActivityResolution
from invest_ml.train.universe_input import UniverseSelection


RUN_ID = "20260830T120000Z"


def _members() -> list[str]:
    """Independent 300-member oracle: 26 ruled absent plus 274 active names."""
    active = [f"9{value:03d}" for value in range(274)]
    members = sorted(BROKER_KNOWN_ABSENT) + active
    assert len(BROKER_KNOWN_ABSENT) == 26
    assert len(members) == 300
    assert len(set(members)) == 300
    return members


def _selection(members: list[str]) -> UniverseSelection:
    return UniverseSelection(
        members=members,
        source="frozen",
        name="tw_long_tb_v1",
        combined_sha256="b" * 64,
        path="/fixture/universe.json",
        verified=True,
        members_sha256="a" * 64,
    )


def _panel() -> pd.DataFrame:
    index = pd.MultiIndex.from_tuples(
        [(pd.Timestamp("2015-01-02", tz="UTC"), "9000")],
        names=["date", "symbol"],
    )
    return pd.DataFrame({"close": [10.0]}, index=index)


class _FakeLoad:
    def __init__(
        self,
        members: list[str],
        panel: pd.DataFrame,
        *,
        loaded_count: int | None = None,
        missing: dict[str, str] | None = None,
        out_of_window: dict[str, int] | None = None,
    ) -> None:
        count = len(members) if loaded_count is None else loaded_count
        self.frames = {symbol: pd.DataFrame() for symbol in members[:count]}
        self.missing = missing or {}
        self.out_of_window = out_of_window or {}
        self._panel = panel

    def require_complete(
        self,
        *,
        allow_missing: tuple[str, ...],
        context: str,
    ) -> _FakeLoad:
        assert allow_missing == ()
        assert context == "t1_full panel"
        if self.missing:
            raise UniverseCoverageError(f"unexcused fixture missing: {self.missing}")
        return self

    def to_panel(self) -> pd.DataFrame:
        return self._panel


def _holding_audit(members: list[str]) -> dict[str, Any]:
    return {
        "schema": "invest_ml.holding_cadence_audit/v1",
        "ok": False,
        "window": list(t1.READINESS_WINDOW),
        "symbol_count": len(members),
        "classification_counts": {"unclassified": 1},
        "excluded_known_absent": ["1311"],
        "violations": [
            {
                "kind": "unclassified_gap",
                "source": "holding",
                "symbol": members[-1],
            }
        ],
    }


def _patch_pipeline(
    monkeypatch: pytest.MonkeyPatch,
    *,
    coverage_ok: bool = True,
    coverage_violations: list[dict[str, Any]] | None = None,
    outcome: str | None = "clean_pass",
    lending_resolution: LendingZeroActivityResolution | None = None,
    frame_load: _FakeLoad | None = None,
) -> tuple[list[str], dict[str, Any]]:
    members = _members()
    panel = _panel()
    selection = _selection(members)
    calls: dict[str, Any] = {}
    load = frame_load or _FakeLoad(members, panel)

    monkeypatch.setattr(t1, "resolve_universe", lambda **kwargs: selection)

    def fake_loader(universe: list[str], window: tuple[str, str], **kwargs: Any) -> _FakeLoad:
        calls["loader_members"] = list(universe)
        calls["loader_window"] = tuple(window)
        return load

    monkeypatch.setattr(t1, "load_universe_frames", fake_loader)

    def fake_enrich(frame: pd.DataFrame, *, window: tuple[str, str], **kwargs: Any) -> pd.DataFrame:
        calls["enrich_window"] = tuple(window)
        return frame

    monkeypatch.setattr(t1, "enrich_panel", fake_enrich)
    monkeypatch.setattr(
        t1,
        "build_features",
        lambda enriched, spec: pd.DataFrame({"feature": [1.0]}, index=panel.index),
    )
    monkeypatch.setattr(t1, "warmup_budget", lambda spec, columns: {"feature": 0})

    def fake_manifest(
        symbols: list[str], window: tuple[str, str], **kwargs: Any
    ) -> dict[str, Any]:
        calls["manifest_members"] = list(symbols)
        calls["manifest_window"] = tuple(window)
        return {
            "window": list(window),
            "symbol_count": len(symbols),
            "combined_sha256": "c" * 64,
            "symbols": {symbol: {} for symbol in symbols},
        }

    monkeypatch.setattr(t1, "build_windowed_data_manifest", fake_manifest)
    resolution = lending_resolution or LendingZeroActivityResolution(
        ok=True,
        reason="verified",
        symbols=frozenset(),
        audit_id="fixture-audit",
        audit_sha256="d" * 64,
    )
    monkeypatch.setattr(t1, "resolve_audit", lambda **kwargs: resolution)

    violations = list(coverage_violations or [])

    def fake_coverage(
        manifest: dict[str, Any],
        enriched: pd.DataFrame,
        *,
        window: tuple[str, str],
        lending_zero_activity: LendingZeroActivityResolution,
    ) -> dict[str, Any]:
        calls["coverage_window"] = tuple(window)
        calls["lending_resolution"] = lending_zero_activity
        return {
            "ok": coverage_ok,
            "rows": [],
            "violations": list(violations),
            "excluded_known_absent": sorted(BROKER_KNOWN_ABSENT),
            "lending_zero_activity_passed": [],
            "lending_zero_activity_audit": lending_zero_activity.report(),
            "event_status_by_symbol": {},
        }

    monkeypatch.setattr(t1, "coverage_table", fake_coverage)
    active = [symbol for symbol in members if symbol not in BROKER_KNOWN_ABSENT]
    monkeypatch.setattr(t1, "available_symbols", lambda **kwargs: active)
    monkeypatch.setattr(
        t1,
        "boundary_warmup_table",
        lambda *args, **kwargs: {"ok": True, "rows": []},
    )
    monkeypatch.setattr(
        t1,
        "nan_table",
        lambda *args, **kwargs: {"ok": True, "rows": []},
    )
    monkeypatch.setattr(t1, "leakage_table", lambda *args, **kwargs: {"ok": True})
    monkeypatch.setattr(
        t1,
        "fit_readiness_model",
        lambda *args, **kwargs: {"ok": True, "train_rows": 1, "select_rows": 1},
    )
    monkeypatch.setattr(t1, "gather_repo_states", lambda: [])

    def fake_holding(
        symbols: list[str], window: tuple[str, str], **kwargs: Any
    ) -> dict[str, Any]:
        calls["holding_members"] = list(symbols)
        calls["holding_window"] = tuple(window)
        return _holding_audit(symbols)

    monkeypatch.setattr(t1, "run_holding_cadence_audit", fake_holding)

    def fake_readiness(report: dict[str, Any], holding: dict[str, Any]) -> dict[str, Any]:
        calls["report_before_readiness"] = report
        if outcome == "clean_pass":
            return {
                "readiness_outcome": "clean_pass",
                "all_ok": True,
                "residual_gate": {"ok": None, "reason": "not_needed_for_clean_pass"},
                "ledger_fields": {},
            }
        if outcome == "qualified_pass":
            return {
                "readiness_outcome": "qualified_pass",
                "all_ok": False,
                "residual_gate": {"ok": True, "reason": "exact_match"},
                "ledger_fields": {
                    "residual_manifest_id": "fixture-residual",
                    "residual_manifest_sha256": "e" * 64,
                },
            }
        return {
            "readiness_outcome": None,
            "all_ok": False,
            "residual_gate": {"ok": False, "reason": "mismatch"},
            "ledger_fields": {},
        }

    monkeypatch.setattr(t1, "evaluate_readiness_outcome", fake_readiness)
    return members, calls


def test_driver_passes_all_300_members_and_keeps_windows_separate(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    members, calls = _patch_pipeline(
        monkeypatch,
        coverage_ok=False,
        coverage_violations=[{"source": "holding", "reason": "fixture"}],
        outcome=None,
    )

    report, _ = t1.run_t1_full(
        runs_root=tmp_path / "runs",
        ledger_path=tmp_path / "trials.jsonl",
        run_id=RUN_ID,
    )

    assert calls["loader_members"] == members
    assert calls["manifest_members"] == members
    assert calls["holding_members"] == members
    assert calls["loader_window"] == t1.READINESS_WINDOW
    assert calls["manifest_window"] == t1.READINESS_WINDOW
    assert calls["coverage_window"] == t1.READINESS_WINDOW
    assert calls["holding_window"] == t1.READINESS_WINDOW
    assert calls["enrich_window"] == t1.ENRICH_WINDOW
    assert report["manifest"]["load_accounting"]["accounted"] == 300


def test_driver_calls_validate_enrich_window_before_loading(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _patch_pipeline(monkeypatch)
    original = t1.validate_enrich_window
    calls: list[tuple[tuple[str, str], dict[str, Any]]] = []

    def validating(window: tuple[str, str], **kwargs: Any) -> None:
        calls.append((window, kwargs))
        original(window, **kwargs)

    monkeypatch.setattr(t1, "validate_enrich_window", validating)

    t1.run_t1_full(
        runs_root=tmp_path / "runs",
        ledger_path=tmp_path / "trials.jsonl",
        run_id=RUN_ID,
    )

    assert calls == [
        (
            t1.ENRICH_WINDOW,
            {
                "segment_start": t1.TRAIN_RANGE[0],
                "segment_end_exclusive": t1.SEGMENT_END_EXCLUSIVE,
                "sources": t1.enrich_sources_for(t1.full_feature_spec()),
            },
        )
    ]


def test_manifest_symbol_count_guard_rejects_299_before_publication(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    members, calls = _patch_pipeline(monkeypatch)

    def incomplete_manifest(
        symbols: list[str], window: tuple[str, str], **kwargs: Any
    ) -> dict[str, Any]:
        assert symbols == members
        return {
            "window": list(window),
            "symbol_count": 299,
            "combined_sha256": "c" * 64,
            "symbols": {symbol: {} for symbol in symbols[:-1]},
        }

    monkeypatch.setattr(t1, "build_windowed_data_manifest", incomplete_manifest)

    with pytest.raises(t1.T1FullError, match="all 300"):
        t1.run_t1_full(
            runs_root=tmp_path / "runs",
            ledger_path=tmp_path / "trials.jsonl",
            run_id=RUN_ID,
        )

    assert "report_before_readiness" not in calls
    assert not (tmp_path / "runs" / RUN_ID).exists()
    assert not (tmp_path / "trials.jsonl").exists()


def test_panel_end_boundary_guard_rejects_end_exclusive_row(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    members = _members()
    boundary_panel = pd.DataFrame(
        {"close": [10.0]},
        index=pd.MultiIndex.from_tuples(
            [(pd.Timestamp(t1.READINESS_WINDOW[1], tz="UTC"), members[0])],
            names=["date", "symbol"],
        ),
    )
    _, calls = _patch_pipeline(
        monkeypatch,
        frame_load=_FakeLoad(members, boundary_panel),
    )

    with pytest.raises(t1.T1FullError, match="at or after READINESS_WINDOW end"):
        t1.run_t1_full(
            runs_root=tmp_path / "runs",
            ledger_path=tmp_path / "trials.jsonl",
            run_id=RUN_ID,
        )

    assert "enrich_window" not in calls
    assert not (tmp_path / "runs" / RUN_ID).exists()
    assert not (tmp_path / "trials.jsonl").exists()


def test_broker_273_of_274_fails_report_and_names_missing_symbol(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    members, _ = _patch_pipeline(monkeypatch, outcome=None)
    active = [symbol for symbol in members if symbol not in BROKER_KNOWN_ABSENT]
    missing = active[-1]
    monkeypatch.setattr(t1, "available_symbols", lambda **kwargs: active[:-1])

    report, _ = t1.run_t1_full(
        runs_root=tmp_path / "runs",
        ledger_path=tmp_path / "trials.jsonl",
        run_id=RUN_ID,
    )

    hard_gate = report["coverage"]["broker_hard_gate"]
    assert hard_gate["required"] == 274
    assert hard_gate["available"] == 273
    assert hard_gate["missing_symbols"] == [missing]
    assert missing in hard_gate["message"]
    assert report["coverage"]["ok"] is False
    assert report["all_ok"] is False
    assert report["readiness_outcome"] is None
    assert not (tmp_path / "trials.jsonl").exists()


def test_broker_exclusion_mismatch_raises_before_training_or_publication(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _, calls = _patch_pipeline(monkeypatch)
    original = t1.coverage_table

    def mismatched(*args: Any, **kwargs: Any) -> dict[str, Any]:
        result = original(*args, **kwargs)
        result["excluded_known_absent"] = result["excluded_known_absent"][:-1]
        return result

    monkeypatch.setattr(t1, "coverage_table", mismatched)
    training_called = False

    def training(*args: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal training_called
        training_called = True
        return {"ok": True}

    monkeypatch.setattr(t1, "fit_readiness_model", training)

    with pytest.raises(t1.T1FullError, match="excluded_known_absent mismatch"):
        t1.run_t1_full(
            runs_root=tmp_path / "runs",
            ledger_path=tmp_path / "trials.jsonl",
            run_id=RUN_ID,
        )

    assert training_called is False
    assert "report_before_readiness" not in calls
    assert not (tmp_path / "runs" / RUN_ID).exists()
    assert not (tmp_path / "trials.jsonl").exists()


def test_invalid_lending_audit_stays_fail_closed_and_writes_no_ledger(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    invalid = LendingZeroActivityResolution(
        ok=False,
        reason="audit_sha256_mismatch",
        checks={"sha256": False},
    )
    _, calls = _patch_pipeline(
        monkeypatch,
        coverage_ok=False,
        coverage_violations=[{"source": "lending", "reason": "unknown_in_span_coverage"}],
        outcome=None,
        lending_resolution=invalid,
    )

    report, _ = t1.run_t1_full(
        runs_root=tmp_path / "runs",
        ledger_path=tmp_path / "trials.jsonl",
        run_id=RUN_ID,
    )

    assert calls["lending_resolution"] is invalid
    assert report["coverage"]["lending_zero_activity_audit"]["ok"] is False
    assert report["readiness_outcome"] is None
    assert report["ledger_intent"]["will_record"] is False
    assert not (tmp_path / "trials.jsonl").exists()


@pytest.mark.parametrize("failed_gate", ["nan", "boundary_warmup"])
def test_non_holding_gate_failure_is_null_and_does_not_write_ledger(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    failed_gate: str,
) -> None:
    _patch_pipeline(monkeypatch, outcome=None)
    monkeypatch.setattr(
        t1,
        f"{failed_gate}_table",
        lambda *args, **kwargs: {"ok": False, "rows": [{"ok": False}]},
    )

    report, _ = t1.run_t1_full(
        runs_root=tmp_path / "runs",
        ledger_path=tmp_path / "trials.jsonl",
        run_id=RUN_ID,
    )

    assert report[failed_gate]["ok"] is False
    assert report["readiness_outcome"] is None
    assert report["ledger_intent"]["will_record"] is False
    assert not (tmp_path / "trials.jsonl").exists()


def test_enrich_window_accepts_exact_500_day_floor_and_rejects_bad_shapes() -> None:
    sources = t1.enrich_sources_for(t1.full_feature_spec())
    t1.validate_enrich_window(
        t1.ENRICH_WINDOW,
        segment_start=t1.TRAIN_RANGE[0],
        segment_end_exclusive=t1.SEGMENT_END_EXCLUSIVE,
        sources=sources,
    )

    for window, match in (
        (("2013-08-19", "2021-12-31"), "before segment end"),
        (("2013-08-19", "2022-01-02"), "after segment end"),
        (("2014-06-01", "2022-01-01"), "lacks PIT warm-up"),
    ):
        with pytest.raises(ValueError, match=match):
            t1.validate_enrich_window(
                window,
                segment_start=t1.TRAIN_RANGE[0],
                segment_end_exclusive=t1.SEGMENT_END_EXCLUSIVE,
                sources=sources,
            )


def test_manifest_returning_enrich_window_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _patch_pipeline(monkeypatch)

    def wrong_manifest(
        symbols: list[str], window: tuple[str, str], **kwargs: Any
    ) -> dict[str, Any]:
        return {
            "window": list(t1.ENRICH_WINDOW),
            "symbol_count": len(symbols),
            "combined_sha256": "c" * 64,
            "symbols": {symbol: {} for symbol in symbols},
        }

    monkeypatch.setattr(t1, "build_windowed_data_manifest", wrong_manifest)

    with pytest.raises(t1.T1FullError, match="READINESS_WINDOW"):
        t1.run_t1_full(
            runs_root=tmp_path / "runs",
            ledger_path=tmp_path / "trials.jsonl",
            run_id=RUN_ID,
        )


def test_atomic_publisher_rejects_existing_run_without_clobber(tmp_path: Path) -> None:
    existing = tmp_path / "runs" / RUN_ID
    existing.mkdir(parents=True)
    report_path = existing / "report.json"
    report_path.write_text("original", encoding="utf-8")

    with pytest.raises(t1.T1FullError, match="already exists"):
        t1.publish_report_atomic(
            {"schema": t1.SCHEMA}, runs_root=tmp_path / "runs", run_id=RUN_ID
        )

    assert report_path.read_text(encoding="utf-8") == "original"


def test_atomic_publisher_cleans_temp_and_final_on_serialization_failure(
    tmp_path: Path,
) -> None:
    with pytest.raises(TypeError):
        t1.publish_report_atomic(
            {"not_json": object()}, runs_root=tmp_path / "runs", run_id=RUN_ID
        )

    assert not (tmp_path / "runs" / RUN_ID / "report.json").exists()
    assert not list((tmp_path / "runs").rglob("*.tmp"))


def test_atomic_publisher_cleans_temp_and_final_on_write_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    def fail_fsync(fd: int) -> None:
        raise OSError("fixture fsync failure")

    monkeypatch.setattr(t1.os, "fsync", fail_fsync)

    with pytest.raises(OSError, match="fixture fsync failure"):
        t1.publish_report_atomic(
            {"schema": t1.SCHEMA}, runs_root=tmp_path / "runs", run_id=RUN_ID
        )

    assert not (tmp_path / "runs" / RUN_ID / "report.json").exists()
    assert not list((tmp_path / "runs").rglob("*.tmp"))


@pytest.mark.parametrize("outcome", ["clean_pass", "qualified_pass"])
def test_passing_outcome_records_exactly_one_complete_provenance_entry(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    outcome: str,
) -> None:
    _patch_pipeline(
        monkeypatch,
        coverage_ok=outcome == "clean_pass",
        coverage_violations=(
            [] if outcome == "clean_pass" else [{"source": "holding", "reason": "fixture"}]
        ),
        outcome=outcome,
    )
    ledger_path = tmp_path / "trials.jsonl"

    report, report_path = t1.run_t1_full(
        runs_root=tmp_path / "runs",
        ledger_path=ledger_path,
        run_id=RUN_ID,
    )

    assert len(ledger_path.read_text(encoding="utf-8").splitlines()) == 1
    trial = next(iter(TrialLedger(ledger_path)._state().values()))
    metric = trial.inner_metric
    assert trial.trial_id == report["ledger_intent"]["trial_id"]
    assert report["ledger_intent"]["will_record"] is True
    assert metric["universe"] == {
        "name": "tw_long_tb_v1",
        "member_count": 300,
        "members_sha256": "a" * 64,
    }
    assert metric["windowed_data_manifest_sha256"] == "c" * 64
    assert metric["readiness_window"] == list(t1.READINESS_WINDOW)
    assert metric["enrich_window"] == list(t1.ENRICH_WINDOW)
    assert metric["train_range"] == list(t1.TRAIN_RANGE)
    assert metric["select_range"] == list(t1.SELECT_RANGE)
    assert metric["label_spec"]["horizon_bars"] == t1.LABEL_HORIZON
    assert metric["cost_spec"]["model"] == "TwCostModel"
    assert metric["run_id"] == RUN_ID
    assert metric["kind"] == "readiness"
    assert metric["holdout_look"] is False
    assert metric["booked"] is False
    assert metric["report_sha256"] == t1.sha256_file(report_path)
    assert metric["readiness_outcome"] == outcome
    if outcome == "qualified_pass":
        assert metric["residual_manifest_id"] == "fixture-residual"


def test_ledger_append_failure_propagates_and_leaves_searchable_orphan_report(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _patch_pipeline(monkeypatch, outcome="clean_pass")

    def fail_record(self: TrialLedger, **kwargs: Any) -> None:
        raise OSError("ledger append failed")

    monkeypatch.setattr(TrialLedger, "record", fail_record)
    report_path = tmp_path / "runs" / RUN_ID / "report.json"

    with pytest.raises(OSError, match="ledger append failed"):
        t1.run_t1_full(
            runs_root=tmp_path / "runs",
            ledger_path=tmp_path / "trials.jsonl",
            run_id=RUN_ID,
        )

    persisted = json.loads(report_path.read_text(encoding="utf-8"))
    assert persisted["ledger_intent"]["will_record"] is True
    assert persisted["ledger_intent"]["trial_id"]
    assert not (tmp_path / "trials.jsonl").exists()


def test_allow_missing_override_is_rejected_before_loader(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    loader_called = False

    def loader(*args: Any, **kwargs: Any) -> None:
        nonlocal loader_called
        loader_called = True

    monkeypatch.setattr(t1, "load_universe_frames", loader)
    monkeypatch.setenv("ALLOW_MISSING", "9001")

    with pytest.raises(t1.T1FullError, match="ALLOW_MISSING"):
        t1.run_t1_full(runs_root=tmp_path / "runs", run_id=RUN_ID)

    assert loader_called is False


@pytest.mark.parametrize(
    ("env_name", "env_value", "match"),
    [
        ("UNIVERSE_DYNAMIC_N", "5", "UNIVERSE_DYNAMIC_N"),
        ("UNIVERSE_FILE", "/fixture/other-universe.json", "UNIVERSE_FILE"),
    ],
)
def test_universe_overrides_are_rejected_before_loader(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    env_name: str,
    env_value: str,
    match: str,
) -> None:
    loader_called = False

    def loader(*args: Any, **kwargs: Any) -> None:
        nonlocal loader_called
        loader_called = True

    monkeypatch.setattr(t1, "load_universe_frames", loader)
    monkeypatch.setenv(env_name, env_value)

    with pytest.raises(t1.T1FullError, match=match):
        t1.run_t1_full(runs_root=tmp_path / "runs", run_id=RUN_ID)

    assert loader_called is False


def test_incomplete_accounting_raises_before_enrich_training_report_and_ledger(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    members = _members()
    bad_load = _FakeLoad(members, _panel(), loaded_count=299)
    _, calls = _patch_pipeline(monkeypatch, frame_load=bad_load)

    with pytest.raises(t1.T1FullError, match="load accounting mismatch"):
        t1.run_t1_full(
            runs_root=tmp_path / "runs",
            ledger_path=tmp_path / "trials.jsonl",
            run_id=RUN_ID,
        )

    assert "enrich_window" not in calls
    assert not (tmp_path / "runs" / RUN_ID).exists()
    assert not (tmp_path / "trials.jsonl").exists()


def test_accounted_but_unauthorized_missing_raises_before_downstream_stages(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    members = _members()
    bad_load = _FakeLoad(
        members,
        _panel(),
        loaded_count=299,
        missing={members[-1]: "fixture data gap"},
    )
    _, calls = _patch_pipeline(monkeypatch, frame_load=bad_load)

    with pytest.raises(UniverseCoverageError, match="unexcused fixture missing"):
        t1.run_t1_full(
            runs_root=tmp_path / "runs",
            ledger_path=tmp_path / "trials.jsonl",
            run_id=RUN_ID,
        )

    assert "enrich_window" not in calls
    assert not (tmp_path / "runs" / RUN_ID).exists()
    assert not (tmp_path / "trials.jsonl").exists()


@pytest.mark.parametrize(
    "run_id",
    ["r", "../escape", "20260830T120000Z/other", "20261330T120000Z"],
)
def test_strict_run_id_rejects_ambiguous_or_unsafe_values(run_id: str) -> None:
    with pytest.raises(t1.T1FullError, match="run_id"):
        t1.validate_run_id(run_id)


def test_v1_executable_is_retired_after_the_canonical_failure() -> None:
    with pytest.raises(t1.T1FullError, match="v1 is retired"):
        t1.main()


def test_retired_canonical_run_id_is_fixed() -> None:
    assert t1.RETIRED_CANONICAL_RUN_ID == "20260909T094803Z"


def test_driver_ast_keeps_train_select_only_red_lines() -> None:
    tree = ast.parse(Path(t1.__file__).read_text(encoding="utf-8"))
    called_names = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    called_attrs = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }

    assert not {name for name in called_names | called_attrs if name.startswith("adjudicate_")}
    assert "book" not in called_names | called_attrs
    assert "select_deterministic_subset" not in called_names
    source = Path(t1.__file__).read_text(encoding="utf-8")
    assert "UNIVERSE_DYNAMIC_N" in source
    assert "UNIVERSE_FILE" in source
    assert "ALLOW_MISSING" in source
