"""Trial 28 financial-source eligibility remains fixed and outcome-blind."""

from __future__ import annotations

import ast
import copy
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from invest_ml.train import trial28_financial_eligibility as eligibility


def _qualified_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        owner = _qualified_name(node.value)
        return f"{owner}.{node.attr}" if owner else node.attr
    return ""


def _identity(name: str, character: str) -> dict[str, str]:
    return {"locator": f"fixture://{name}", "sha256": character * 64}


def _dependencies(**overrides: dict[str, str]) -> dict:
    identities = {
        name: _identity(name, character)
        for name, character in zip(
            eligibility.REQUIRED_DEPENDENCIES,
            "abcdef",
            strict=True,
        )
    }
    identities.update(
        {
            "holding": _identity("holding", "1"),
            "broker": _identity("broker", "2"),
            "lending": _identity("lending", "3"),
            "raw_chip": _identity("raw_chip", "4"),
        }
    )
    identities.update(overrides)
    return identities


def _dependency_report(**overrides: dict[str, str]) -> dict:
    return eligibility.build_dependency_report(
        _dependencies(**overrides),
        full_t1_evidence=_identity("full-t1-no-go", "9"),
    )


def _descriptor() -> dict:
    return {
        "schema": "invest_ml.pit_tier/v1",
        "tier": "mid_small",
        "membership": {
            str(year): (["A", "B"] if year == 2021 else ["A"])
            for year in eligibility.TIER_YEARS
        },
    }


def _financial_frames(*, partial_nan: bool = True) -> tuple[pd.DataFrame, pd.DataFrame]:
    statements = pd.DataFrame(
        {
            "symbol": ["A", "A", "B"],
            "date": ["2020-03-31", "2020-06-30", "2021-03-31"],
            "announce_date": ["2020-05-15", "2020-08-14", "2021-05-15"],
            "revenue": [10.0, np.nan, 30.0],
        }
    )
    ratios = pd.DataFrame(
        {
            "symbol": ["A", "A", "B"],
            "period_end_date": ["2020-03-31", "2020-06-30", "2021-03-31"],
            "announce_date": ["2020-05-15", "2020-08-14", "2021-05-16"],
            "roe": [10.0, np.nan if partial_nan else 11.0, 12.0],
        }
    )
    return statements, ratios


def _calendars() -> dict[str, pd.DatetimeIndex]:
    return {
        "A": pd.DatetimeIndex(
            [
                "2020-05-15",
                "2020-05-18",
                "2020-08-14",
                "2020-08-17",
                "2021-01-04",
            ],
            tz="UTC",
        ),
        "B": pd.DatetimeIndex(
            ["2021-05-17", "2021-05-18", "2021-05-19"], tz="UTC"
        ),
    }


def _artifact(*, partial_nan: bool = True) -> dict:
    statements, ratios = _financial_frames(partial_nan=partial_nan)
    return eligibility.build_eligibility_artifact(
        _descriptor(),
        statements,
        ratios,
        _calendars(),
        _dependency_report(),
    )


def _rehash_artifact(artifact: dict) -> dict:
    artifact = copy.deepcopy(artifact)
    artifact["artifact_sha256"] = eligibility.canonical_sha256(
        {
            key: value
            for key, value in artifact.items()
            if key != "artifact_sha256"
        }
    )
    return artifact


def _decision_report(schema: str, decision: str = "go") -> dict:
    report = {
        "schema": schema,
        "producer": dict(eligibility.PRODUCER),
        "holdout_look": False,
        "symbols": ["A", "B"],
        "decision": decision,
    }
    report["report_sha256"] = eligibility.canonical_sha256(report)
    return report


def _dividend_report(decision: str = "go") -> dict:
    if decision == "go":
        return eligibility.build_dividend_source_report(
            ["A"],
            {
                "A": pd.DataFrame(
                    {
                        "symbol": ["A"],
                        "date": ["2020-01-01"],
                        "announce_date": ["2020-01-02"],
                    }
                )
            },
            source_identities={"A": _identity("dividend-A", "7")},
        )
    return eligibility.build_dividend_source_report(
        ["A"],
        {"A": pd.DataFrame()},
        source_identities={},
    )


def test_module_has_no_outcome_or_fit_dependency() -> None:
    tree = ast.parse(Path(eligibility.__file__).read_text(encoding="utf-8"))
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    imported.update(
        node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    )
    forbidden = (
        "labels",
        "exit",
        "portfolio",
        "adjudicate",
        "mvp_run",
        "supervised",
    )
    assert not any(any(token in module for token in forbidden) for module in imported)

    called = {
        _qualified_name(node.func)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
    }
    forbidden_calls = {
        "adjudicate_external_signal",
        "compute_metrics",
        "compute_outcomes",
        "evaluate_context",
        "fit",
        "make_labels",
        "predict",
        "predict_proba",
        "prepare_context",
        "score",
        "simulate",
    }
    assert not {
        name for name in called if name.rsplit(".", 1)[-1] in forbidden_calls
    }


def test_dependency_report_ignores_unused_sources_but_binds_actual_sources() -> None:
    baseline = _dependency_report()
    unused_changed = _dependency_report(
        holding=_identity("holding-mutated", "8"),
        broker=_identity("broker-mutated", "8"),
        lending=_identity("lending-mutated", "8"),
        raw_chip=_identity("raw-chip-mutated", "8"),
    )
    assert unused_changed == baseline
    assert all(
        baseline["dependencies"][name]["status"] == "not_applicable_to_trial28"
        for name in eligibility.NOT_APPLICABLE_DEPENDENCIES
    )

    price_changed = _dependency_report(price=_identity("price", "8"))
    assert price_changed["report_sha256"] != baseline["report_sha256"]
    with pytest.raises(
        eligibility.Trial28FinancialEligibilityError,
        match="digest mismatch",
    ):
        eligibility.validate_dependency_report(
            {**baseline, "dependencies": price_changed["dependencies"]}
        )


@pytest.mark.parametrize("dependency", eligibility.REQUIRED_DEPENDENCIES)
def test_each_actual_dependency_mutation_changes_replay_identity(
    dependency: str,
) -> None:
    baseline_report = _dependency_report()
    baseline_artifact = _artifact()
    changed_report = _dependency_report(
        **{dependency: _identity(f"{dependency}-mutated", "8")}
    )
    statements, ratios = _financial_frames()
    changed_artifact = eligibility.build_eligibility_artifact(
        _descriptor(), statements, ratios, _calendars(), changed_report
    )

    assert changed_report["report_sha256"] != baseline_report["report_sha256"]
    assert changed_artifact["artifact_sha256"] != baseline_artifact[
        "artifact_sha256"
    ]
    with pytest.raises(
        eligibility.Trial28FinancialEligibilityError,
        match="replay differs",
    ):
        eligibility.validate_deterministic_replay(
            baseline_artifact,
            changed_artifact,
        )


def test_missing_actual_dependency_is_no_go_and_cannot_produce_eligibility() -> None:
    sources = _dependencies()
    del sources["dividends"]
    report = eligibility.build_dependency_report(
        sources,
        full_t1_evidence=_identity("full-t1-no-go", "9"),
    )
    assert report["decision"] == "no_go"
    statements, ratios = _financial_frames()
    with pytest.raises(
        eligibility.Trial28FinancialEligibilityError,
        match="not GO",
    ):
        eligibility.build_eligibility_artifact(
            _descriptor(), statements, ratios, _calendars(), report
        )


def test_partial_financial_nan_is_retained_but_zero_legal_period_is_excluded() -> None:
    artifact = _artifact(partial_nan=True)

    assert artifact["retained_symbols"] == ["A"]
    assert artifact["excluded_symbols"] == ["B"]
    assert artifact["symbols"]["A"]["coverage"]["legal_periods"] == 2
    assert artifact["symbols"]["B"]["reason"] == "structural_zero_coverage"
    assert artifact["annual_candidates"]["2021"] == ["A"]
    assert artifact["target_population"] == "TEJ source-covered mid_small"
    assert artifact["full_t1_status"] == "no_go_unchanged"


def test_membership_without_applicable_execution_bar_is_structural_zero() -> None:
    statements, ratios = _financial_frames()
    descriptor = {
        "tier": "mid_small",
        "membership": {
            str(year): (["B"] if year == 2016 else ["A"])
            for year in eligibility.TIER_YEARS
        },
    }
    calendars = _calendars()
    calendars["B"] = pd.DatetimeIndex(["2015-10-01"], tz="UTC")

    artifact = eligibility.build_eligibility_artifact(
        descriptor,
        statements,
        ratios,
        calendars,
        _dependency_report(),
    )

    assert "B" in artifact["excluded_symbols"]
    assert artifact["symbols"]["B"]["reason"] == "structural_zero_coverage"
    assert artifact["symbols"]["B"]["effective_membership_span"] == {
        "years": [2016],
        "first_bar": None,
        "last_bar": None,
    }


def test_no_go_blocker_preserves_trial_count_and_exact_missing_set() -> None:
    dependency = _dependency_report()
    artifact = _artifact()
    reconciliation = _decision_report(eligibility.DB_RECONCILIATION_SCHEMA)
    dividends = _dividend_report("no_go")
    readiness = eligibility.build_readiness_audit(
        dependency, artifact, reconciliation, dividends
    )

    blocker = eligibility.build_no_go_blocker(readiness, dividends)

    assert blocker["symbols"] == ["A"]
    assert blocker["trial_count_before"] == blocker["trial_count_after"] == "27 -> 28"
    assert blocker["counts_as_trial"] is False
    assert "create_trial28_handoff" in blocker["forbidden_actions"]

    tampered = copy.deepcopy(blocker)
    tampered["legal_next_actions"] = ["exclude_blocked_symbols"]
    tampered["blocker_sha256"] = eligibility.canonical_sha256(
        {key: value for key, value in tampered.items() if key != "blocker_sha256"}
    )
    with pytest.raises(
        eligibility.Trial28FinancialEligibilityError,
        match="action contract changed",
    ):
        eligibility.validate_no_go_blocker(tampered)


def test_announcement_must_match_and_shift_one_bar_into_applicable_membership() -> None:
    statements, ratios = _financial_frames()
    statements = statements.iloc[[0]].assign(
        symbol="B", date="2021-03-31", announce_date="2021-05-15"
    )
    ratios = ratios.iloc[[0]].assign(
        symbol="B",
        period_end_date="2021-03-31",
        announce_date="2021-05-15",
    )
    descriptor = {
        "tier": "mid_small",
        "membership": {str(year): ["B"] for year in eligibility.TIER_YEARS},
    }
    artifact = eligibility.build_eligibility_artifact(
        descriptor,
        statements,
        ratios,
        {"B": _calendars()["B"]},
        _dependency_report(),
    )

    period = artifact["symbols"]["B"]["legal_periods"][0]
    assert period["announce_date"] == "2021-05-15"
    assert period["available_date"] == "2021-05-18"


@pytest.mark.parametrize(
    ("statement_announce", "ratio_announce"),
    [
        (None, "2021-05-15"),
        ("2021-03-30", "2021-03-30"),
        ("2021-05-15", "2021-05-16"),
        ("2024-01-01", "2024-01-01"),
    ],
)
def test_invalid_clock_or_window_never_counts_as_coverage(
    statement_announce: str | None,
    ratio_announce: str,
) -> None:
    statements = pd.DataFrame(
        {
            "symbol": ["A"],
            "date": ["2021-03-31"],
            "announce_date": [statement_announce],
        }
    )
    ratios = pd.DataFrame(
        {
            "symbol": ["A"],
            "date": ["2021-03-31"],
            "announce_date": [ratio_announce],
            "roe": [np.nan],
        }
    )
    descriptor = {
        "tier": "mid_small",
        "membership": {str(year): ["A"] for year in eligibility.TIER_YEARS},
    }
    artifact = eligibility.build_eligibility_artifact(
        descriptor,
        statements,
        ratios,
        {"A": pd.date_range("2021-01-01", "2021-12-31", tz="UTC")},
        _dependency_report(),
    )
    assert artifact["excluded_symbols"] == ["A"]


def test_duplicate_natural_key_fails_closed_without_deduplication() -> None:
    statements, ratios = _financial_frames()
    statements = pd.concat([statements, statements.iloc[[0]]], ignore_index=True)
    with pytest.raises(
        eligibility.Trial28FinancialEligibilityError,
        match="duplicate natural keys",
    ):
        eligibility.build_eligibility_artifact(
            _descriptor(),
            statements,
            ratios,
            _calendars(),
            _dependency_report(),
        )


def test_missing_calendar_fails_instead_of_creating_structural_exclusion() -> None:
    statements, ratios = _financial_frames()
    with pytest.raises(
        eligibility.Trial28FinancialEligibilityError,
        match="missing execution calendar",
    ):
        eligibility.build_eligibility_artifact(
            _descriptor(),
            statements,
            ratios,
            {"A": _calendars()["A"]},
            _dependency_report(),
        )


def test_annual_intersection_never_fills_from_large_or_next_rank() -> None:
    annual = eligibility.annual_membership_intersection(
        _descriptor(), ["A"]
    )
    assert annual["2021"] == ["A"]
    assert all(names == ["A"] for names in annual.values())
    with pytest.raises(
        eligibility.Trial28FinancialEligibilityError,
        match="outside frozen membership",
    ):
        eligibility.annual_membership_intersection(_descriptor(), ["A", "LARGE"])
    with pytest.raises(
        eligibility.Trial28FinancialEligibilityError,
        match="mid_small",
    ):
        eligibility.annual_membership_intersection(
            {**_descriptor(), "tier": "large"}, ["A"]
        )


def test_consumer_guard_rejects_replacement_and_segment_or_seed_drift() -> None:
    artifact = _artifact()
    exact = {
        "annual_candidates": copy.deepcopy(artifact["annual_candidates"]),
        "set_sha256": artifact["set_sha256"],
    }
    consumers = {
        f"{segment}-seed-{seed}-q99": copy.deepcopy(exact)
        for segment in ("train", "select", "screen")
        for seed in range(1, 6)
    }
    consumers["portfolio"] = copy.deepcopy(exact)
    eligibility.guard_consumer_sets(artifact, consumers)

    drifted = copy.deepcopy(exact)
    drifted["annual_candidates"]["2021"] = ["A", "B"]
    with pytest.raises(
        eligibility.Trial28FinancialEligibilityError,
        match="changed frozen set",
    ):
        eligibility.guard_consumer_sets(artifact, {"seed-3": drifted})

    forged_sha = copy.deepcopy(exact)
    forged_sha["set_sha256"] = "0" * 64
    with pytest.raises(
        eligibility.Trial28FinancialEligibilityError,
        match="set SHA mismatch",
    ):
        eligibility.guard_consumer_sets(artifact, {"seed-4": forged_sha})


def test_replay_is_deterministic_across_input_row_order() -> None:
    first = _artifact()
    statements, ratios = _financial_frames()
    replay = eligibility.build_eligibility_artifact(
        _descriptor(),
        statements.iloc[::-1].reset_index(drop=True),
        ratios.iloc[::-1].reset_index(drop=True),
        _calendars(),
        _dependency_report(),
    )
    eligibility.validate_deterministic_replay(first, replay)
    assert eligibility.canonical_json_bytes(first) == eligibility.canonical_json_bytes(
        replay
    )


def test_replay_and_artifact_validators_reject_tampering() -> None:
    artifact = _artifact()
    tampered = copy.deepcopy(artifact)
    tampered["annual_candidates"]["2021"] = ["A", "B"]
    with pytest.raises(
        eligibility.Trial28FinancialEligibilityError,
        match="digest mismatch",
    ):
        eligibility.validate_eligibility_artifact(tampered)

    statements, ratios = _financial_frames()
    changed_report = _dependency_report(
        financial_ratios=_identity("financial-ratios", "7")
    )
    changed = eligibility.build_eligibility_artifact(
        _descriptor(), statements, ratios, _calendars(), changed_report
    )
    with pytest.raises(
        eligibility.Trial28FinancialEligibilityError,
        match="replay differs",
    ):
        eligibility.validate_deterministic_replay(artifact, changed)


def test_validator_rederives_counts_years_and_source_roles_after_rehash() -> None:
    artifact = _artifact()
    bad_counts = copy.deepcopy(artifact)
    bad_counts["counts"]["retained_symbols"] = 2
    with pytest.raises(
        eligibility.Trial28FinancialEligibilityError,
        match="counts mismatch",
    ):
        eligibility.validate_eligibility_artifact(_rehash_artifact(bad_counts))

    missing_year = copy.deepcopy(artifact)
    del missing_year["annual_candidates"]["2020"]
    with pytest.raises(
        eligibility.Trial28FinancialEligibilityError,
        match="years are incomplete",
    ):
        eligibility.validate_eligibility_artifact(_rehash_artifact(missing_year))

    bad_role = copy.deepcopy(artifact)
    bad_role["sources"]["price"]["role"] = "optional"
    with pytest.raises(
        eligibility.Trial28FinancialEligibilityError,
        match="role is invalid",
    ):
        eligibility.validate_eligibility_artifact(_rehash_artifact(bad_role))


def test_canonical_json_rejects_non_json_nan() -> None:
    with pytest.raises(eligibility.Trial28FinancialEligibilityError):
        eligibility.canonical_json_bytes({"not_json": float("nan")})


def test_writer_is_canonical_utf8_and_append_only(tmp_path: Path) -> None:
    artifact = _artifact()
    path = eligibility.write_eligibility_artifact(
        artifact, tmp_path / "financial_source_eligible_symbols-v1.json"
    )
    assert path.read_bytes() == eligibility.canonical_json_bytes(artifact) + b"\n"
    with pytest.raises(
        eligibility.Trial28FinancialEligibilityError,
        match="already exists",
    ):
        eligibility.write_eligibility_artifact(artifact, path)


def test_readiness_audit_is_single_go_gate_and_replays_exact_inputs() -> None:
    dependency = _dependency_report()
    artifact = _artifact()
    reconciliation = _decision_report(eligibility.DB_RECONCILIATION_SCHEMA)
    dividends = _dividend_report()

    audit = eligibility.build_readiness_audit(
        dependency, artifact, reconciliation, dividends
    )

    assert audit["decision"] == "go"
    assert audit["blocker"] is None
    assert audit["target_population"] == "TEJ source-covered mid_small"
    assert audit["full_t1_status"] == "no_go_unchanged"
    eligibility.validate_readiness_replay(
        audit,
        dependency,
        artifact,
        reconciliation,
        dividends,
        require_go=True,
    )

    changed = copy.deepcopy(reconciliation)
    changed["symbols"] = ["A", "B", "C"]
    changed["report_sha256"] = eligibility.canonical_sha256(
        {key: value for key, value in changed.items() if key != "report_sha256"}
    )
    with pytest.raises(
        eligibility.Trial28FinancialEligibilityError,
        match="differs from current artifact identities",
    ):
        eligibility.validate_readiness_replay(
            audit, dependency, artifact, changed, dividends
        )


def test_readiness_no_go_has_one_blocker_and_cannot_be_required_as_go() -> None:
    audit = eligibility.build_readiness_audit(
        _dependency_report(),
        _artifact(),
        _decision_report(eligibility.DB_RECONCILIATION_SCHEMA, "no_go"),
        _dividend_report("no_go"),
    )

    assert audit["decision"] == "no_go"
    assert audit["blocker"]["code"] == (
        "trial28_financial_readiness_not_established"
    )
    assert set(audit["blocker"]["checks"]) == {
        "financial_reconciliation_no_go",
        "dividend_source_report_no_go",
    }
    with pytest.raises(
        eligibility.Trial28FinancialEligibilityError, match="not GO"
    ):
        eligibility.validate_readiness_audit(audit, require_go=True)


def test_readiness_writer_is_canonical_and_append_only(tmp_path: Path) -> None:
    audit = eligibility.build_readiness_audit(
        _dependency_report(),
        _artifact(),
        _decision_report(eligibility.DB_RECONCILIATION_SCHEMA),
        _dividend_report(),
    )
    path = eligibility.write_readiness_audit(audit, tmp_path / "readiness.json")
    assert path.read_bytes() == eligibility.canonical_json_bytes(audit) + b"\n"
    with pytest.raises(
        eligibility.Trial28FinancialEligibilityError, match="already exists"
    ):
        eligibility.write_readiness_audit(audit, path)


class _DbContext:
    def __init__(self, owner: "_DbConnection", kind: str) -> None:
        self.owner = owner
        self.kind = kind

    def __enter__(self):
        self.owner.log.append(f"{self.kind}:enter")
        return self.owner.cursor_obj if self.kind == "cursor" else self.owner

    def __exit__(self, exc_type, exc, traceback) -> bool:
        self.owner.log.append(f"{self.kind}:{'rollback' if exc else 'exit'}")
        return False


class _DbCursor:
    def __init__(self, owner: "_DbConnection") -> None:
        self.owner = owner
        self.result: list[tuple] = []

    def __enter__(self):
        self.owner.log.append("cursor:enter")
        return self

    def __exit__(self, exc_type, exc, traceback) -> bool:
        self.owner.log.append(f"cursor:{'rollback' if exc else 'exit'}")
        return False

    def execute(self, sql: str, params=None) -> None:
        self.owner.calls.append((sql, params))
        self.owner.log.append(f"execute:{len(self.owner.calls)}")
        if "current_setting" in sql:
            self.result = [("repeatable read", "on", "100:100:")]
        elif "count(DISTINCT" in sql:
            self.result = [(3, 3, 0, "2020-03-31", "2021-03-31", "2020-05-15", "2021-05-15")]
        elif "FROM public.financial_statements" in sql:
            self.result = [
                ("A", "2020-03-31", "2020-05-15"),
                ("A", "2020-06-30", "2020-08-14"),
                ("B", "2021-03-31", "2021-05-15"),
            ]
        elif "FROM public.financial_ratios" in sql:
            self.result = [
                ("A", "2020-03-31", "2020-05-15", 10, 20, None, 30),
                ("A", "2020-06-30", "2020-08-14", None, 21, 5, 31),
                ("B", "2021-03-31", "2021-05-15", 12, 22, 6, 32),
            ]
        else:  # pragma: no cover - fail loudly on accidental SQL-shape drift
            raise AssertionError(sql)

    def fetchone(self):
        return self.result[0]

    def fetchall(self):
        return self.result


class _DbConnection:
    def __init__(self) -> None:
        object.__setattr__(self, "log", [])
        object.__setattr__(self, "calls", [])
        object.__setattr__(self, "cursor_obj", _DbCursor(self))

    def __setattr__(self, name, value) -> None:
        if name in {"read_only", "isolation_level"}:
            self.log.append(f"set:{name}")
        object.__setattr__(self, name, value)

    def transaction(self):
        return _DbContext(self, "transaction")

    def cursor(self):
        return self.cursor_obj


def _db_snapshot() -> eligibility.FinancialDbSnapshot:
    conn = _DbConnection()
    return eligibility.read_financial_db_snapshot(
        conn,
        ["A", "B"],
        repeatable_read="RR",
    )


def _feather_projection() -> dict[str, pd.DataFrame]:
    snapshot = _db_snapshot()
    statements = snapshot.statements.rename(
        columns={"company_id": "symbol", "period_end_date": "date"}
    )
    ratios = snapshot.ratios.rename(
        columns={"company_id": "symbol", "period_end_date": "date"}
    )
    return {
        "financial_statements": statements,
        "financial_ratios": ratios,
    }


def test_db_snapshot_uses_one_read_only_repeatable_read_transaction() -> None:
    conn = _DbConnection()
    snapshot = eligibility.read_financial_db_snapshot(
        conn,
        ["A", "B"],
        repeatable_read="RR",
    )

    first_execute = conn.log.index("execute:1")
    assert conn.log.index("set:read_only") < first_execute
    assert conn.log.index("set:isolation_level") < first_execute
    assert conn.log.count("transaction:enter") == 1
    assert snapshot.statement_count == len(conn.calls) == 5
    assert snapshot.locator["snapshot_id"] == "100:100:"
    assert snapshot.locator["read_only"] is True
    assert snapshot.table_stats["financial_ratios"]["duplicate_natural_keys"] == 0
    assert all(sql.lstrip().upper().startswith("SELECT") for sql, _ in conn.calls)


def test_reconcile_projection_matches_db_and_preserves_partial_ratio_null() -> None:
    result = eligibility.reconcile_db_feather_projection(
        _db_snapshot(),
        _feather_projection(),
        symbols=["A", "B"],
    )

    assert result.report["decision"] == "go"
    assert result.report["coverage"]["legal_periods"] == 3
    assert result.report["projections"]["financial_statements"]["projection_equal"]
    ratio_stats = result.report["projections"]["financial_ratios"]["db"][
        "ratio_stats"
    ]
    assert ratio_stats["roe"] == {"finite": 2, "null": 1, "non_finite": 0}
    assert result.financial_ratios["roe"].isna().sum() == 1
    assert result.report["report_sha256"] == eligibility.canonical_sha256(
        {
            key: value
            for key, value in result.report.items()
            if key != "report_sha256"
        }
    )


def test_reconcile_projection_conflict_cannot_count_as_coverage() -> None:
    feathers = _feather_projection()
    feathers["financial_ratios"] = feathers["financial_ratios"].copy()
    feathers["financial_ratios"].loc[
        feathers["financial_ratios"]["symbol"] == "B", "announce_date"
    ] = "2021-05-16"

    result = eligibility.reconcile_db_feather_projection(
        _db_snapshot(),
        feathers,
        symbols=["A", "B"],
    )

    assert result.report["decision"] == "no_go"
    assert result.report["retained_identity_affected_symbols"] == ["B"]
    assert result.report["coverage"]["periods_by_symbol"] == {"A": 2, "B": 0}
    assert set(result.financial_statements["symbol"]) == {"A"}
    assert any(
        conflict["reason"] == "canonical_row_mismatch"
        for conflict in result.report["conflicts"]
    )


def test_reconcile_projection_partial_conflict_keeps_fixed_symbol_identity() -> None:
    feathers = _feather_projection()
    extra = feathers["financial_statements"].iloc[[0]].assign(
        date="2020-09-30", announce_date="2020-11-15"
    )
    feathers["financial_statements"] = pd.concat(
        [feathers["financial_statements"], extra], ignore_index=True
    )

    result = eligibility.reconcile_db_feather_projection(
        _db_snapshot(),
        feathers,
        symbols=["A", "B"],
    )

    assert result.report["decision"] == "go"
    assert result.report["retained_identity_affected_symbols"] == []
    assert result.report["coverage"]["periods_by_symbol"] == {"A": 2, "B": 1}
    assert result.report["projections"]["financial_statements"][
        "projection_equal"
    ] is False


def test_reconcile_projection_duplicate_natural_key_is_always_no_go() -> None:
    feathers = _feather_projection()
    feathers["financial_ratios"] = pd.concat(
        [feathers["financial_ratios"], feathers["financial_ratios"].iloc[[0]]],
        ignore_index=True,
    )

    result = eligibility.reconcile_db_feather_projection(
        _db_snapshot(),
        feathers,
        symbols=["A", "B"],
    )

    assert result.report["decision"] == "no_go"
    assert any(
        conflict["reason"] == "duplicate_natural_key"
        for conflict in result.report["conflicts"]
    )


def test_projection_sha_is_stable_across_db_and_feather_row_order() -> None:
    baseline = eligibility.reconcile_db_feather_projection(
        _db_snapshot(),
        _feather_projection(),
        symbols=["A", "B"],
    )
    snapshot = _db_snapshot()
    reversed_snapshot = eligibility.FinancialDbSnapshot(
        locator=snapshot.locator,
        table_stats=snapshot.table_stats,
        statements=snapshot.statements.iloc[::-1].reset_index(drop=True),
        ratios=snapshot.ratios.iloc[::-1].reset_index(drop=True),
        statement_count=snapshot.statement_count,
    )
    feathers = {
        source: frame.iloc[::-1].reset_index(drop=True)
        for source, frame in _feather_projection().items()
    }
    replay = eligibility.reconcile_db_feather_projection(
        reversed_snapshot,
        feathers,
        symbols=["A", "B"],
    )

    assert replay.report["canonical_projection_sha256"] == baseline.report[
        "canonical_projection_sha256"
    ]
    assert replay.report["coverage"]["keys_sha256"] == baseline.report["coverage"][
        "keys_sha256"
    ]


def test_dividend_three_states_do_not_treat_a_missing_file_as_zero() -> None:
    positive = pd.DataFrame(
        {
            "symbol": ["A"],
            "date": ["2020-07-01"],
            "announce_date": ["2020-06-01"],
            "cash_dividend_earnings_per_share": [2.0],
        }
    )
    attestation = {
        "locator": "fixture://B-zero-events",
        "sha256": "b" * 64,
        "window": list(eligibility.ENRICH_WINDOW),
        "zero_events": True,
    }
    report = eligibility.build_dividend_source_report(
        ["A", "B", "C"],
        {"A": positive, "B": pd.DataFrame(), "C": None},
        source_identities={"A": _identity("A-dividends", "a")},
        negative_attestations={"B": attestation},
    )

    assert report["states"] == {
        "positive_events": ["A"],
        "attested_zero_events": ["B"],
        "retained_nan": [],
        "missing_source_identity": ["C"],
    }
    assert report["decision"] == "no_go"

    resolved = eligibility.build_dividend_source_report(
        ["A", "B", "C"],
        {"A": positive, "B": pd.DataFrame(), "C": None},
        source_identities={"A": _identity("A-dividends", "a")},
        negative_attestations={
            "B": attestation,
            "C": {
                "locator": "fixture://C-zero-events",
                "sha256": "c" * 64,
                "window": list(eligibility.ENRICH_WINDOW),
                "zero_events": True,
            },
        },
    )
    assert resolved["decision"] == "go"

    retained_nan = eligibility.build_dividend_source_report(
        ["A", "B", "C"],
        {"A": positive, "B": pd.DataFrame(), "C": None},
        source_identities={"A": _identity("A-dividends", "a")},
        negative_attestations={"B": attestation},
        retained_nan_attestations={
            "C": {
                "locator": "fixture://C-retained-nan",
                "sha256": "c" * 64,
                "window": list(eligibility.ENRICH_WINDOW),
                "feature_value": "nan",
                "retained": True,
                "basis": "source_not_sustainably_updateable",
            }
        },
    )
    assert retained_nan["decision"] == "go"
    assert retained_nan["states"]["retained_nan"] == ["C"]


def test_dividend_zero_attestation_conflicting_with_events_fails_closed() -> None:
    events = pd.DataFrame(
        {
            "symbol": ["A"],
            "date": ["2020-07-01"],
            "announce_date": ["2020-06-01"],
        }
    )
    with pytest.raises(
        eligibility.Trial28FinancialEligibilityError,
        match="conflict",
    ):
        eligibility.build_dividend_source_report(
            ["A"],
            {"A": events},
            source_identities={"A": _identity("A-dividends", "a")},
            negative_attestations={
                "A": {
                    "locator": "fixture://A-zero-events",
                    "sha256": "b" * 64,
                    "window": list(eligibility.ENRICH_WINDOW),
                    "zero_events": True,
                }
            },
        )


def _tej_rows() -> pd.DataFrame:
    frame = pd.DataFrame(
        {
            " 公司 ": ["1592 英特磊", "2330 台積電"],
            "年月": ["12/31/2019", "2019/12/31"],
            "季別": [4, 4],
            "合併(Y/N)": ["Y", "Y"],
            "單季(Q)/單半年(H)": ["Q", "Q"],
            " 財報發布日 ": ["2020-03-20", "2020-03-19"],
            "財報類別": ["3", "合併"],
            "營業收入淨額": ["1,234", "2,345"],
            "ROE(A)－稅後": [1.0, 2.0],
            "稅後淨利率": [3.0, 4.0],
            "營收成長率": [5.0, ""],
            "總負債/總淨值": [7.0, 8.0],
        }
    )
    for column in (*eligibility.TEJ_STATEMENT_COLUMNS, *eligibility.TEJ_RATIO_COLUMNS):
        if column not in frame:
            frame[column] = None
    return frame


def _write_tej_csv(tmp_path: Path, frame: pd.DataFrame | None = None) -> Path:
    path = tmp_path / "licensed-tej.csv"
    (frame if frame is not None else _tej_rows()).to_csv(
        path, index=False, encoding="utf-8-sig"
    )
    return path


def _tej_manifest(tmp_path: Path, frame: pd.DataFrame | None = None) -> dict:
    return eligibility.build_tej_gap_manifest(
        _write_tej_csv(tmp_path, frame),
        exact_symbols=["1592", "2330"],
        window=("2013-01-01", "2024-01-01"),
        source_version="TEJ fixture/v1",
        query_metadata={
            "method": "operator_export",
            "consolidated": True,
            "frequency": "single_quarter",
        },
    )


def test_tej_bom_header_whitespace_and_dates_are_normalised(tmp_path: Path) -> None:
    assert len(eligibility.TEJ_STATEMENT_COLUMNS) + 3 == 36
    assert len(eligibility.TEJ_RATIO_COLUMNS) + 3 == 29
    path = _write_tej_csv(tmp_path)
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")

    frame = eligibility.parse_tej_licensed_csv(
        path,
        exact_symbols=["1592", "2330"],
        window=("2013-01-01", "2024-01-01"),
    )
    assert list(frame["company_id"]) == ["1592", "2330"]
    assert list(frame["period_end_date"]) == ["2019-12-31", "2019-12-31"]
    assert list(frame["announce_date"]) == ["2020-03-20", "2020-03-19"]
    assert "公司" in frame.attrs["raw_columns"]
    assert " 公司 " not in frame.attrs["raw_columns"]


def test_tej_duplicate_revision_and_2026_window_fail_closed(tmp_path: Path) -> None:
    duplicate = pd.concat([_tej_rows(), _tej_rows().iloc[[0]]], ignore_index=True)
    with pytest.raises(
        eligibility.Trial28FinancialEligibilityError,
        match="duplicate TEJ",
    ):
        _tej_manifest(tmp_path, duplicate)

    revised = pd.concat(
        [
            _tej_rows(),
            _tej_rows().iloc[[0]].assign(**{" 財報發布日 ": "2020-04-01"}),
        ],
        ignore_index=True,
    )
    with pytest.raises(
        eligibility.Trial28FinancialEligibilityError,
        match="revision_history_unknown",
    ):
        _tej_manifest(tmp_path, revised)

    sample_2026 = _tej_rows().assign(年月="6/30/2026", **{" 財報發布日 ": "8/12/2026"})
    with pytest.raises(
        eligibility.Trial28FinancialEligibilityError,
        match="outside the exact query window",
    ):
        _tej_manifest(tmp_path, sample_2026)


def test_tej_manifest_is_immutable_and_credential_free(tmp_path: Path) -> None:
    path = _write_tej_csv(tmp_path)
    manifest = eligibility.build_tej_gap_manifest(
        path,
        exact_symbols=["1592", "2330"],
        window=("2013-01-01", "2024-01-01"),
        source_version="TEJ fixture/v1",
        query_metadata={"method": "operator_export"},
    )
    assert manifest["raw"]["storage"] == "external_licensed"
    assert manifest["raw"]["sha256"] == eligibility._file_sha256(path)
    assert manifest["manifest_sha256"] == eligibility.canonical_sha256(
        {
            key: value
            for key, value in manifest.items()
            if key != "manifest_sha256"
        }
    )
    with pytest.raises(
        eligibility.Trial28FinancialEligibilityError,
        match="credential-shaped",
    ):
        eligibility.build_tej_gap_manifest(
            path,
            exact_symbols=["1592", "2330"],
            window=("2013-01-01", "2024-01-01"),
            source_version="TEJ fixture/v1",
            query_metadata={"token": "not-allowed"},
        )


def test_tej_staging_and_before_after_reconciliation_are_exact_keyed(
    tmp_path: Path,
) -> None:
    staging = eligibility.stage_tej_gap_bundle(
        _tej_manifest(tmp_path),
        applicable_symbols=["1592"],
    )
    assert staging.report["allowed_keys"] == [["1592", "2019-12-31"]]
    assert staging.financial_ratios.loc[0, "revenue_growth"] == 5.0

    after = {
        "financial_statements": staging.financial_statements.copy(),
        "financial_ratios": staging.financial_ratios.copy(),
    }
    feather = {
        source: frame.rename(
            columns={"company_id": "symbol", "period_end_date": "date"}
        )
        for source, frame in after.items()
    }
    report = eligibility.reconcile_tej_gap_materialization(
        staging,
        before={source: pd.DataFrame() for source in eligibility.FINANCIAL_TABLES},
        database_after=after,
        feather_after=feather,
    )
    assert report["decision"] == "go"
    assert report["changed_keys"] == [["1592", "2019-12-31"]]

    escaped = {
        source: pd.concat(
            [
                frame,
                frame.iloc[[0]].assign(
                    company_id="9999", period_end_date="2019-09-30"
                ),
            ],
            ignore_index=True,
        )
        for source, frame in after.items()
    }
    with pytest.raises(
        eligibility.Trial28FinancialEligibilityError,
        match="outside the manifest",
    ):
        eligibility.reconcile_tej_gap_materialization(
            staging,
            before={source: pd.DataFrame() for source in eligibility.FINANCIAL_TABLES},
            database_after=escaped,
            feather_after=escaped,
        )
