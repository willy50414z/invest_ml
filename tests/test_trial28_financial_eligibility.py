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
