"""Trial 28 financial-source eligibility remains fixed and outcome-blind."""

from __future__ import annotations

import ast
import copy
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from invest_ml.train import trial28_financial_eligibility as eligibility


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
        ("2026-05-15", "2026-05-15"),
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
    eligibility.guard_consumer_sets(
        artifact,
        {
            "train-seed-1": exact,
            "screen-seed-5-q99": copy.deepcopy(exact),
            "portfolio": copy.deepcopy(exact),
        },
    )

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
