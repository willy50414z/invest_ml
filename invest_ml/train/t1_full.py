"""Formal all-universe T1 readiness driver.

This entry point is deliberately separate from :mod:`t1_smoke`: the smoke
driver preserves its historical deterministic 15-symbol exercise, while this
driver evaluates every member of the frozen 300-symbol universe.  It remains a
train/select-only readiness check and never loads or spends hold-out evidence.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from invest_ml.adjudicate.provenance import gather_repo_states, sha256_file
from invest_ml.feature.audit import (
    ALL_SOURCES,
    GLOBAL_FILES,
    build_windowed_data_manifest,
)
from invest_ml.feature.build import build_features
from invest_ml.feature.enrich import (
    enrich_panel,
    enrich_sources_for,
    full_feature_spec,
    validate_enrich_window,
)
from invest_ml.feature.panel import available_symbols
from invest_ml.train.cost import TwCostModel
from invest_ml.train.coverage_gate import evaluate_broker_hard_gate
from invest_ml.train.frames import load_universe_frames
from invest_ml.train.holding_cadence import run_holding_cadence_audit
from invest_ml.train.ledger import TrialLedger, feature_spec_id
from invest_ml.train.lending_zero_activity import resolve_audit
from invest_ml.train.t1_residual_readiness import evaluate_readiness_outcome
from invest_ml.train.t1_smoke import (
    EMBARGO_DAYS,
    LABEL_HORIZON,
    LABEL_SL,
    LABEL_TP,
    LGBM_PARAMS,
    SELECT_RANGE,
    TRAIN_RANGE,
    apply_eligibility_mask,
    boundary_warmup_table,
    coverage_table,
    fit_readiness_model,
    leakage_table,
    nan_table,
    warmup_budget,
)
from invest_ml.train.universe_input import FROZEN_UNIVERSE_FILE, resolve_universe

READINESS_WINDOW = ("2014-06-01", "2022-01-01")
ENRICH_WINDOW = ("2013-08-19", "2022-01-01")
SEGMENT_END_EXCLUSIVE = "2022-01-01"
EXPECTED_UNIVERSE_SIZE = 300

RUNS_ROOT = Path("runs/t1_full")
LEDGER_PATH = Path("runs/trials.jsonl")
SCHEMA = "invest_ml.t1_full/v1"
RETIRED_CANONICAL_RUN_ID = "20260909T094803Z"

_RUN_ID_PATTERN = re.compile(r"^[0-9]{8}T[0-9]{6}Z$")
_PASS_OUTCOMES = frozenset({"clean_pass", "qualified_pass"})


class T1FullError(RuntimeError):
    """The formal readiness run failed a fail-closed invariant."""


def validate_run_id(run_id: str) -> str:
    """Accept only canonical UTC timestamp run ids.

    Besides keeping run directories sortable, this prevents separators,
    traversal components, and ambiguous caller-chosen aliases from entering an
    append-only research record.
    """
    if not isinstance(run_id, str) or _RUN_ID_PATTERN.fullmatch(run_id) is None:
        raise T1FullError(
            "run_id must use canonical UTC YYYYMMDDTHHMMSSZ format, "
            f"got {run_id!r}"
        )
    try:
        datetime.strptime(run_id, "%Y%m%dT%H%M%SZ")
    except ValueError as exc:
        raise T1FullError(f"run_id is not a valid UTC timestamp: {run_id!r}") from exc
    return run_id


def _assert_frozen_universe_env() -> None:
    if os.environ.get("UNIVERSE_DYNAMIC_N"):
        raise T1FullError(
            "T1-full refuses UNIVERSE_DYNAMIC_N; use the frozen universe"
        )
    universe_file = os.environ.get("UNIVERSE_FILE")
    if universe_file and Path(universe_file).resolve() != FROZEN_UNIVERSE_FILE.resolve():
        raise T1FullError(
            "T1-full refuses UNIVERSE_FILE overrides; use "
            f"{FROZEN_UNIVERSE_FILE}"
        )
    allow_missing = tuple(
        symbol.strip()
        for symbol in os.environ.get("ALLOW_MISSING", "").split(",")
        if symbol.strip()
    )
    if allow_missing:
        raise T1FullError(
            "T1-full refuses non-empty ALLOW_MISSING; formal universe "
            f"accounting must fail closed, got {list(allow_missing)!r}"
        )


def _json_ready(value: Any) -> Any:
    """Reuse the smoke JSON projection without exposing its private helper."""
    # The formal report is composed of ordinary JSON values plus datetimes from
    # repository provenance.  ``default=str`` would silently accept arbitrary
    # objects, so keep the accepted conversion surface explicit.
    if isinstance(value, dict):
        return {str(key): _json_ready(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_ready(item) for item in value]
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def publish_report_atomic(
    report: dict[str, Any],
    *,
    runs_root: str | Path,
    run_id: str,
) -> Path:
    """Exclusively claim ``run_id`` and atomically publish its report.

    The run directory is the concurrency claim.  JSON is written to one unique
    sibling temporary file and renamed only after a successful flush/fsync.
    Any pre-existing run directory is a hard no-clobber failure.
    """
    validated_run_id = validate_run_id(run_id)
    root = Path(runs_root)
    root.mkdir(parents=True, exist_ok=True)
    run_dir = root / validated_run_id
    try:
        run_dir.mkdir(exist_ok=False)
    except FileExistsError as exc:
        raise T1FullError(
            f"run_id {validated_run_id!r} already exists; refusing to overwrite"
        ) from exc

    report_path = run_dir / "report.json"
    temp_path: Path | None = None
    try:
        payload = json.dumps(
            _json_ready(report),
            indent=2,
            sort_keys=True,
            ensure_ascii=False,
        )
        fd, temp_name = tempfile.mkstemp(
            dir=run_dir,
            prefix=".report.",
            suffix=".tmp",
        )
        temp_path = Path(temp_name)
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        if report_path.exists():
            raise T1FullError(
                f"report target already exists at {report_path}; refusing to overwrite"
            )
        os.rename(temp_path, report_path)
        temp_path = None
        return report_path
    except Exception:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
        # A failed pre-publication claim has no durable artifact.  Remove only
        # the exact empty directory created above so a corrected rerun can use
        # the timestamp; a non-empty directory is left visible for inspection.
        try:
            run_dir.rmdir()
        except OSError:
            pass
        raise


def _canonical_provenance(
    *,
    selection: Any,
    windowed_manifest: dict[str, Any],
    run_id: str,
) -> dict[str, Any]:
    """Build the single readiness provenance projection shared with ledger."""
    return {
        "universe": {
            "name": selection.name,
            "member_count": len(selection.members),
            "members_sha256": selection.members_sha256,
        },
        "windowed_data_manifest_sha256": windowed_manifest["combined_sha256"],
        "readiness_window": list(READINESS_WINDOW),
        "enrich_window": list(ENRICH_WINDOW),
        "train_range": list(TRAIN_RANGE),
        "select_range": list(SELECT_RANGE),
        "label_spec": {
            "kind": "first_passage",
            "horizon_bars": LABEL_HORIZON,
            "take_profit": LABEL_TP,
            "stop_loss": LABEL_SL,
        },
        "cost_spec": {
            "model": "TwCostModel",
            "parameters": asdict(TwCostModel()),
            "applied_to_readiness_fit": False,
        },
        "run_id": run_id,
        "inner_metric": {"kind": "readiness"},
        "holdout_look": False,
        "booked": False,
    }


def _merge_broker_hard_gate(
    coverage: dict[str, Any],
    broker_hard_gate: dict[str, Any],
) -> None:
    """Attach the broker hard gate to coverage without creating a sixth table."""
    coverage_excluded = set(map(str, coverage.get("excluded_known_absent", [])))
    hard_gate_excluded = set(
        map(str, broker_hard_gate.get("excluded_known_absent", []))
    )
    if coverage_excluded != hard_gate_excluded:
        raise T1FullError(
            "broker excluded_known_absent mismatch between coverage and hard "
            f"gate: coverage={sorted(coverage_excluded)!r}, "
            f"hard_gate={sorted(hard_gate_excluded)!r}"
        )

    coverage["broker_hard_gate"] = broker_hard_gate
    if broker_hard_gate["ok"]:
        return
    coverage["ok"] = False
    coverage.setdefault("violations", []).append(
        {
            "source": "broker",
            "reason": "broker_hard_gate_failed",
            "missing_symbols": list(broker_hard_gate["missing_symbols"]),
            "message": broker_hard_gate["message"],
        }
    )


def _ledger_intent(
    *,
    outcome: str | None,
    ledger_path: str | Path,
    trial_id: str,
) -> dict[str, Any]:
    will_record = outcome in _PASS_OUTCOMES
    return {
        "will_record": will_record,
        "reason": (
            f"readiness_outcome={outcome} is ledger-eligible"
            if will_record
            else f"readiness_outcome={outcome} is not ledger-eligible"
        ),
        "ledger_path": str(ledger_path),
        "trial_id": trial_id,
    }


def record_readiness_trial(
    report_path: Path,
    *,
    spec: Any,
    readiness: dict[str, Any],
    provenance: dict[str, Any],
    trial_id: str,
    ledger_path: str | Path,
    model_class: str = "t1_full/lgbm_readiness",
    notes: str = (
        "T1-full formal readiness run — train/select only, booked=False, "
        "hold-out never loaded"
    ),
) -> None:
    """Append exactly one formal readiness entry for a passing outcome."""
    outcome = readiness.get("readiness_outcome")
    if outcome not in _PASS_OUTCOMES:
        return
    inner_metric = {
        **provenance,
        "kind": "readiness",
        "report_path": str(report_path),
        "report_sha256": sha256_file(report_path),
        "readiness_outcome": outcome,
        "all_ok": bool(readiness.get("all_ok")),
        "audited_boundary": "train_to_select",
    }
    # Avoid two competing representations of the kind in the ledger payload;
    # the top-level ``kind`` is the TrialLedger taxonomy authority.
    inner_metric.pop("inner_metric", None)
    if outcome == "qualified_pass":
        inner_metric.update(readiness.get("ledger_fields", {}))
    TrialLedger(ledger_path).record(
        model_class=model_class,
        feature_spec=spec,
        params=LGBM_PARAMS,
        train_range=TRAIN_RANGE,
        select_range=SELECT_RANGE,
        inner_metric=inner_metric,
        notes=notes,
        trial_id=trial_id,
    )


def run_t1_full(
    *,
    data_root: str | Path | None = None,
    runs_root: str | Path = RUNS_ROOT,
    ledger_path: str | Path = LEDGER_PATH,
    run_id: str | None = None,
    report_schema: str = SCHEMA,
    eligibility_aware: bool = False,
    provenance_extra: dict[str, Any] | None = None,
    ledger_model_class: str = "t1_full/lgbm_readiness",
) -> tuple[dict[str, Any], Path]:
    """Run the formal frozen-universe T1 readiness pipeline once."""
    _assert_frozen_universe_env()
    resolved_run_id = validate_run_id(
        run_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    )

    spec = full_feature_spec()
    # Validate the PIT load/warm-up window before resolving or loading any data.
    validate_enrich_window(
        ENRICH_WINDOW,
        segment_start=TRAIN_RANGE[0],
        segment_end_exclusive=SEGMENT_END_EXCLUSIVE,
        sources=enrich_sources_for(spec),
    )
    selection = resolve_universe(
        context="t1_full",
        universe_file=FROZEN_UNIVERSE_FILE,
        data_root=data_root,
    )
    if (
        selection.source != "frozen"
        or not selection.verified
        or len(selection.members) != EXPECTED_UNIVERSE_SIZE
        or not selection.members_sha256
    ):
        raise T1FullError(
            "T1-full requires a verified frozen 300-member universe with a "
            "membership digest"
        )

    frame_load = load_universe_frames(
        selection.members,
        READINESS_WINDOW,
        require_chip=True,
        min_bars=0,
        data_root=data_root,
    )
    accounted = (
        len(frame_load.frames)
        + len(frame_load.out_of_window)
        + len(frame_load.missing)
    )
    if accounted != EXPECTED_UNIVERSE_SIZE:
        raise T1FullError(
            "T1-full load accounting mismatch: "
            f"loaded={len(frame_load.frames)} + "
            f"out_of_window={len(frame_load.out_of_window)} + "
            f"missing={len(frame_load.missing)} != {EXPECTED_UNIVERSE_SIZE}"
        )
    loaded = frame_load.require_complete(
        allow_missing=(),
        context="t1_full panel",
    )
    panel = loaded.to_panel()
    if panel.empty:
        raise T1FullError("panel is empty")
    panel_dates = panel.index.get_level_values("date")
    if panel_dates.max() >= pd.Timestamp(READINESS_WINDOW[1], tz="UTC"):
        raise T1FullError("panel includes rows at or after READINESS_WINDOW end")

    enriched = enrich_panel(panel, window=ENRICH_WINDOW, data_root=data_root)
    x = build_features(enriched, spec)
    budgets = warmup_budget(spec, list(x.columns))
    windowed = build_windowed_data_manifest(
        selection.members,
        READINESS_WINDOW,
        data_root=data_root,
        sources=ALL_SOURCES,
        global_files=GLOBAL_FILES,
    )
    if tuple(windowed.get("window", ())) != READINESS_WINDOW:
        raise T1FullError(
            "windowed data manifest did not preserve READINESS_WINDOW; "
            f"got {windowed.get('window')!r}"
        )
    if int(windowed.get("symbol_count", -1)) != EXPECTED_UNIVERSE_SIZE:
        raise T1FullError(
            "windowed data manifest must account for all 300 universe members"
        )

    lending_resolution = resolve_audit(
        universe=selection,
        window=READINESS_WINDOW,
    )
    coverage = coverage_table(
        windowed,
        enriched,
        window=READINESS_WINDOW,
        lending_zero_activity=lending_resolution,
    )
    broker_hard_gate = evaluate_broker_hard_gate(
        selection.members,
        available_symbols(source="broker", data_root=data_root),
    )
    _merge_broker_hard_gate(coverage, broker_hard_gate)

    boundary = boundary_warmup_table(x, enriched, spec, budgets)
    nans = nan_table(x, enriched, spec, budgets, boundary)
    leakage = leakage_table(x, spec)
    fit_x = apply_eligibility_mask(x, boundary) if eligibility_aware else x
    training = fit_readiness_model(enriched, fit_x, spec)

    repos = [asdict(state) for state in gather_repo_states()]
    manifest = {
        "universe_verification": {
            "source": selection.source,
            "name": selection.name,
            "member_count": len(selection.members),
            "members_sha256": selection.members_sha256,
            "combined_sha256": selection.combined_sha256,
            "path": selection.path,
            "verified": selection.verified,
        },
        "load_accounting": {
            "expected": EXPECTED_UNIVERSE_SIZE,
            "loaded": len(frame_load.frames),
            "out_of_window": dict(frame_load.out_of_window),
            "missing": dict(frame_load.missing),
            "accounted": accounted,
        },
        "windowed_source_fingerprint": windowed,
        "feature_spec_id": feature_spec_id(spec),
        "repos": repos,
    }
    report: dict[str, Any] = {
        "schema": report_schema,
        "all_ok": False,
        "gate_tables": [
            "coverage",
            "nan",
            "leakage",
            "boundary_warmup",
            "training",
        ],
        "informational_tables": ["manifest"],
        "readiness_window": list(READINESS_WINDOW),
        "enrich_window": list(ENRICH_WINDOW),
        "train_range": list(TRAIN_RANGE),
        "select_range": list(SELECT_RANGE),
        "embargo_days": EMBARGO_DAYS,
        "holdout_look": False,
        "booked": False,
        "readiness_outcome": None,
        "residual_gate": {"ok": None, "reason": "not_evaluated"},
        "manifest": manifest,
        "coverage": coverage,
        "nan": nans,
        "leakage": leakage,
        "boundary_warmup": boundary,
        "training": training,
    }
    report["all_ok"] = all(bool(report[name]["ok"]) for name in report["gate_tables"])

    # Always run the full-membership holding audit.  It is needed for a
    # qualified pass today, and retaining it on a future clean pass prevents a
    # second, conditionally skipped full-universe evidence path.
    holding_audit = run_holding_cadence_audit(
        selection.members,
        READINESS_WINDOW,
        data_root=data_root,
        universe_selection=selection,
    )
    report["holding_cadence_residual_audit"] = {
        "schema": holding_audit["schema"],
        "ok": holding_audit["ok"],
        "window": holding_audit["window"],
        "symbol_count": holding_audit["symbol_count"],
        "classification_counts": holding_audit["classification_counts"],
        "excluded_known_absent": holding_audit["excluded_known_absent"],
        "violations": holding_audit["violations"],
    }
    readiness = evaluate_readiness_outcome(report, holding_audit)
    report["readiness_outcome"] = readiness["readiness_outcome"]
    report["residual_gate"] = readiness["residual_gate"]

    provenance = _canonical_provenance(
        selection=selection,
        windowed_manifest=windowed,
        run_id=resolved_run_id,
    )
    if provenance_extra:
        provenance.update(provenance_extra)
    trial_id = uuid.uuid4().hex[:12]
    report["provenance"] = provenance
    report["ledger_intent"] = _ledger_intent(
        outcome=readiness["readiness_outcome"],
        ledger_path=ledger_path,
        trial_id=trial_id,
    )

    report_path = publish_report_atomic(
        report,
        runs_root=runs_root,
        run_id=resolved_run_id,
    )
    record_readiness_trial(
        report_path,
        spec=spec,
        readiness=readiness,
        provenance=provenance,
        trial_id=trial_id,
        ledger_path=ledger_path,
        model_class=ledger_model_class,
        notes=(
            "T1-v2 prospective readiness run — train/select only, booked=False, "
            "hold-out never loaded"
            if report_schema != SCHEMA
            else "T1-full formal readiness run — train/select only, booked=False, hold-out never loaded"
        ),
    )
    return report, report_path


def main() -> None:
    # The one authorised v1 run is immutable and failed closed.  Keep the
    # library function importable for historical fixture tests, but retire the
    # executable entry point so a new timestamp cannot silently buy a second
    # canonical attempt under the old post-result contract.
    raise T1FullError(
        "invest_ml.t1_full/v1 is retired after canonical run "
        f"{RETIRED_CANONICAL_RUN_ID}; use the prospective T1-v2 workflow"
    )


if __name__ == "__main__":
    main()
