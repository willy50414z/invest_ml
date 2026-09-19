"""Outcome-blind source eligibility contract for financial Trial 28.

This module deliberately stops at source availability.  It does not import or
call any label, exit, return, portfolio, fitting, scoring, or adjudication code.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Mapping, Sequence

import pandas as pd


DEPENDENCY_SCHEMA = "invest_ml.trial28_dependency_report/v1"
ELIGIBILITY_SCHEMA = "financial_source_eligible_symbols/v1"
PRODUCER = {
    "name": "invest_ml.train.trial28_financial_eligibility",
    "version": 1,
}
ENRICH_WINDOW = ("2013-08-19", "2024-01-01")
SEGMENTS = {
    "train": ("2015-01-01", "2021-01-01"),
    "select": ("2021-01-01", "2022-01-01"),
    "screen": ("2022-02-01", "2024-01-01"),
}
TIER_YEARS = tuple(range(2015, 2024))
TARGET_POPULATION = "TEJ source-covered mid_small"
FULL_T1_STATUS = "no_go_unchanged"
REQUIRED_DEPENDENCIES = (
    "price",
    "descriptor",
    "financial_statements",
    "financial_ratios",
    "dividends",
    "execution_clock",
)
NOT_APPLICABLE_DEPENDENCIES = ("holding", "broker", "lending")
_SHA256_LENGTH = 64


class Trial28FinancialEligibilityError(RuntimeError):
    """A Trial 28 identity or eligibility invariant was not established."""


def canonical_json_bytes(value: Any) -> bytes:
    """Serialize one canonical JSON value using the change-wide convention."""
    try:
        return json.dumps(
            value,
            allow_nan=False,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise Trial28FinancialEligibilityError(
            f"value is not canonical-JSON serializable: {exc}"
        ) from exc


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def _artifact_sha256(value: Mapping[str, Any], digest_field: str) -> str:
    return canonical_sha256(
        {key: item for key, item in value.items() if key != digest_field}
    )


def _is_sha256(value: Any) -> bool:
    if not isinstance(value, str) or len(value) != _SHA256_LENGTH:
        return False
    return all(character in "0123456789abcdefABCDEF" for character in value)


def _normalise_identity(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {"locator": None, "sha256": None, "status": "unverifiable"}
    locator = value.get("locator", value.get("path", value.get("source_locator")))
    digest = value.get("sha256", value.get("digest"))
    extras = {
        str(key): item
        for key, item in value.items()
        if key
        not in {
            "locator",
            "path",
            "source_locator",
            "sha256",
            "digest",
            "role",
            "status",
        }
    }
    identity = {
        "locator": str(locator) if locator not in (None, "") else None,
        "sha256": str(digest).lower() if _is_sha256(digest) else None,
        **extras,
    }
    identity["status"] = (
        "ready"
        if identity["locator"] is not None and identity["sha256"] is not None
        else "unverifiable"
    )
    return identity


def build_dependency_report(
    source_identities: Mapping[str, Mapping[str, Any]],
    *,
    full_t1_evidence: Mapping[str, Any],
) -> dict[str, Any]:
    """Build the closed Trial-28 dependency projection.

    Keys outside ``REQUIRED_DEPENDENCIES`` are intentionally not copied.  In
    particular, changing holding, broker, lending, or raw-chip identities does
    not change this report.  The frozen descriptor bytes are the chip boundary.
    """
    dependencies = {
        name: {
            "role": "required",
            **_normalise_identity(source_identities.get(name)),
        }
        for name in REQUIRED_DEPENDENCIES
    }
    dependencies.update(
        {
            name: {
                "role": "not_applicable_to_trial28",
                "status": "not_applicable_to_trial28",
            }
            for name in NOT_APPLICABLE_DEPENDENCIES
        }
    )
    dependencies["raw_chip"] = {
        "role": "descriptor_identity_only",
        "status": "not_read_unless_descriptor_rebuild_is_requested",
    }
    decision = (
        "go"
        if all(
            dependencies[name]["status"] == "ready"
            for name in REQUIRED_DEPENDENCIES
        )
        else "no_go"
    )
    report: dict[str, Any] = {
        "schema": DEPENDENCY_SCHEMA,
        "producer": dict(PRODUCER),
        "holdout_look": False,
        "target_population": TARGET_POPULATION,
        "full_t1_status": FULL_T1_STATUS,
        "full_t1_evidence": _normalise_identity(full_t1_evidence),
        "dependencies": dependencies,
        "decision": decision,
    }
    report["report_sha256"] = _artifact_sha256(report, "report_sha256")
    return report


produce_dependency_report = build_dependency_report


def validate_dependency_report(
    report: Mapping[str, Any], *, require_go: bool = False
) -> None:
    if report.get("schema") != DEPENDENCY_SCHEMA:
        raise Trial28FinancialEligibilityError("dependency report schema mismatch")
    if report.get("holdout_look") is not False:
        raise Trial28FinancialEligibilityError("dependency report is not outcome-blind")
    if report.get("producer") != PRODUCER:
        raise Trial28FinancialEligibilityError("dependency report producer mismatch")
    if report.get("target_population") != TARGET_POPULATION:
        raise Trial28FinancialEligibilityError("dependency report estimand mismatch")
    if report.get("full_t1_status") != FULL_T1_STATUS:
        raise Trial28FinancialEligibilityError("full T1 status was changed")
    full_t1_evidence = report.get("full_t1_evidence")
    if (
        not isinstance(full_t1_evidence, Mapping)
        or full_t1_evidence.get("status") != "ready"
        or not full_t1_evidence.get("locator")
        or not _is_sha256(full_t1_evidence.get("sha256"))
    ):
        raise Trial28FinancialEligibilityError("full T1 evidence is not hash-bound")
    dependencies = report.get("dependencies")
    if not isinstance(dependencies, Mapping):
        raise Trial28FinancialEligibilityError("dependency report has no dependencies")
    expected_names = {
        *REQUIRED_DEPENDENCIES,
        *NOT_APPLICABLE_DEPENDENCIES,
        "raw_chip",
    }
    if set(dependencies) != expected_names:
        raise Trial28FinancialEligibilityError("dependency report is not a closed set")
    for name in REQUIRED_DEPENDENCIES:
        identity = dependencies.get(name)
        if not isinstance(identity, Mapping) or identity.get("role") != "required":
            raise Trial28FinancialEligibilityError(
                f"dependency report is missing required identity: {name}"
            )
        expected_status = (
            "ready"
            if identity.get("locator") and _is_sha256(identity.get("sha256"))
            else "unverifiable"
        )
        if identity.get("status") != expected_status:
            raise Trial28FinancialEligibilityError(
                f"dependency status is inconsistent: {name}"
            )
    for name in NOT_APPLICABLE_DEPENDENCIES:
        identity = dependencies.get(name)
        if not isinstance(identity, Mapping) or identity != {
            "role": "not_applicable_to_trial28",
            "status": "not_applicable_to_trial28",
        }:
            raise Trial28FinancialEligibilityError(
                f"{name} must remain not_applicable_to_trial28"
            )
    raw_chip = dependencies.get("raw_chip")
    if raw_chip != {
        "role": "descriptor_identity_only",
        "status": "not_read_unless_descriptor_rebuild_is_requested",
    }:
        raise Trial28FinancialEligibilityError("raw chip dependency boundary changed")
    actual_decision = (
        "go"
        if all(
            dependencies[name].get("status") == "ready"
            for name in REQUIRED_DEPENDENCIES
        )
        else "no_go"
    )
    if report.get("decision") != actual_decision:
        raise Trial28FinancialEligibilityError("dependency decision is inconsistent")
    digest = report.get("report_sha256")
    if not _is_sha256(digest) or digest != _artifact_sha256(
        report, "report_sha256"
    ):
        raise Trial28FinancialEligibilityError("dependency report digest mismatch")
    if require_go and actual_decision != "go":
        raise Trial28FinancialEligibilityError("dependency report is not GO")


def _normalise_membership(
    descriptor: Mapping[str, Any], *, expected_years: Sequence[int] | None
) -> dict[str, list[str]]:
    if descriptor.get("tier") != "mid_small":
        raise Trial28FinancialEligibilityError(
            "Trial 28 requires the frozen mid_small descriptor; fallback is forbidden"
        )
    raw = descriptor.get("membership")
    if not isinstance(raw, Mapping) or not raw:
        raise Trial28FinancialEligibilityError("descriptor membership is missing")
    membership: dict[str, list[str]] = {}
    for year_value, names_value in raw.items():
        try:
            year = int(year_value)
        except (TypeError, ValueError) as exc:
            raise Trial28FinancialEligibilityError(
                f"invalid membership year: {year_value!r}"
            ) from exc
        if str(year) in membership:
            raise Trial28FinancialEligibilityError(
                f"descriptor repeats normalized membership year: {year}"
            )
        if not isinstance(names_value, Sequence) or isinstance(names_value, (str, bytes)):
            raise Trial28FinancialEligibilityError(
                f"membership {year} must be a symbol sequence"
            )
        names = [str(name) for name in names_value]
        if any(not name for name in names) or len(names) != len(set(names)):
            raise Trial28FinancialEligibilityError(
                f"membership {year} contains blank or duplicate symbols"
            )
        membership[str(year)] = sorted(names)
    membership = dict(sorted(membership.items(), key=lambda pair: int(pair[0])))
    if expected_years is not None and tuple(map(int, membership)) != tuple(expected_years):
        raise Trial28FinancialEligibilityError(
            "descriptor years do not match the frozen Trial 28 years"
        )
    return membership


def annual_membership_intersection(
    descriptor: Mapping[str, Any],
    retained_symbols: Sequence[str],
) -> dict[str, list[str]]:
    """Intersect every frozen annual membership with one frozen retained set."""
    membership = _normalise_membership(descriptor, expected_years=TIER_YEARS)
    retained = [str(symbol) for symbol in retained_symbols]
    if len(retained) != len(set(retained)):
        raise Trial28FinancialEligibilityError("retained symbols contain duplicates")
    universe = set().union(*(set(names) for names in membership.values()))
    unexpected = sorted(set(retained) - universe)
    if unexpected:
        raise Trial28FinancialEligibilityError(
            f"retained symbols are outside frozen membership: {unexpected}"
        )
    retained_set = set(retained)
    return {
        year: sorted(set(names) & retained_set)
        for year, names in membership.items()
    }


build_annual_candidates = annual_membership_intersection


def _utc(values: Any) -> pd.Series:
    return pd.to_datetime(values, utc=True, errors="coerce")


def _normalise_financial_frame(name: str, frame: pd.DataFrame) -> pd.DataFrame:
    if not isinstance(frame, pd.DataFrame):
        raise Trial28FinancialEligibilityError(f"{name} must be a DataFrame")
    period_column = "period_end_date" if "period_end_date" in frame else "date"
    required = {"symbol", period_column, "announce_date"}
    missing = sorted(required - set(frame.columns))
    if missing:
        raise Trial28FinancialEligibilityError(
            f"{name} is missing required columns: {missing}"
        )
    out = frame.copy()
    if period_column != "period_end_date":
        out = out.rename(columns={period_column: "period_end_date"})
    if out["symbol"].isna().any():
        raise Trial28FinancialEligibilityError(f"{name} contains null symbols")
    out["symbol"] = out["symbol"].astype(str)
    out["period_end_date"] = _utc(out["period_end_date"])
    out["announce_date"] = _utc(out["announce_date"])
    duplicate = out.duplicated(["symbol", "period_end_date"], keep=False)
    if duplicate.any():
        keys = (
            out.loc[duplicate, ["symbol", "period_end_date"]]
            .astype(str)
            .drop_duplicates()
            .to_dict("records")
        )
        raise Trial28FinancialEligibilityError(
            f"{name} has duplicate natural keys: {keys[:5]}"
        )
    return out


def _normalise_calendar(symbol: str, values: Any) -> pd.DatetimeIndex:
    calendar = pd.DatetimeIndex(pd.to_datetime(values, utc=True, errors="coerce"))
    calendar = calendar[calendar.notna()].sort_values().unique()
    if len(calendar) == 0:
        raise Trial28FinancialEligibilityError(
            f"missing execution calendar for membership symbol {symbol}"
        )
    return calendar


def _lifecycle_bounds(
    symbol: str, lifecycle: Mapping[str, Mapping[str, Any]] | None
) -> tuple[pd.Timestamp | None, pd.Timestamp | None]:
    if not lifecycle or symbol not in lifecycle:
        return None, None
    value = lifecycle[symbol]
    if not isinstance(value, Mapping):
        raise Trial28FinancialEligibilityError(f"invalid lifecycle for {symbol}")
    start_value = value.get("listed_at", value.get("start"))
    end_value = value.get("delisted_at", value.get("end"))
    start = pd.to_datetime(start_value, utc=True, errors="coerce")
    end = pd.to_datetime(end_value, utc=True, errors="coerce")
    start = None if start_value in (None, "") else pd.Timestamp(start)
    end = None if end_value in (None, "") else pd.Timestamp(end)
    if (start_value not in (None, "") and pd.isna(start)) or (
        end_value not in (None, "") and pd.isna(end)
    ):
        raise Trial28FinancialEligibilityError(f"invalid lifecycle date for {symbol}")
    if start is not None and end is not None and start > end:
        raise Trial28FinancialEligibilityError(f"inverted lifecycle for {symbol}")
    return start, end


def _first_shifted_bar(
    announce_date: pd.Timestamp, calendar: pd.DatetimeIndex
) -> pd.Timestamp | None:
    mapped = int(calendar.searchsorted(announce_date, side="left"))
    shifted = mapped + 1
    return calendar[shifted] if shifted < len(calendar) else None


def _segment_counts(
    membership: Mapping[str, Sequence[str]],
    retained: set[str],
    segments: Mapping[str, tuple[str, str]],
) -> dict[str, dict[str, int]]:
    counts: dict[str, dict[str, int]] = {}
    for name, (lo_value, hi_value) in segments.items():
        lo = pd.Timestamp(lo_value, tz="UTC")
        hi = pd.Timestamp(hi_value, tz="UTC")
        members: set[str] = set()
        for year, names in membership.items():
            year_lo = pd.Timestamp(f"{year}-01-01", tz="UTC")
            year_hi = pd.Timestamp(f"{int(year) + 1}-01-01", tz="UTC")
            if year_lo < hi and year_hi > lo:
                members.update(names)
        counts[name] = {
            "membership_symbols": len(members),
            "retained_symbols": len(members & retained),
            "excluded_symbols": len(members - retained),
        }
    return counts


def build_eligibility_artifact(
    descriptor: Mapping[str, Any],
    financial_statements: pd.DataFrame,
    financial_ratios: pd.DataFrame,
    trading_calendars: Mapping[str, Any],
    dependency_report: Mapping[str, Any],
    *,
    lifecycle: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Produce the canonical fixed symbol set without inspecting outcomes."""
    validate_dependency_report(dependency_report, require_go=True)
    membership = _normalise_membership(descriptor, expected_years=TIER_YEARS)
    dependencies = dependency_report["dependencies"]
    descriptor_identity = dependencies["descriptor"]
    statements = _normalise_financial_frame(
        "financial_statements", financial_statements
    )
    ratios = _normalise_financial_frame("financial_ratios", financial_ratios)
    joined = statements[
        ["symbol", "period_end_date", "announce_date"]
    ].merge(
        ratios[["symbol", "period_end_date", "announce_date"]],
        on=["symbol", "period_end_date"],
        how="inner",
        suffixes=("_statements", "_ratios"),
        validate="one_to_one",
    )
    lo = pd.Timestamp(ENRICH_WINDOW[0], tz="UTC")
    hi = pd.Timestamp(ENRICH_WINDOW[1], tz="UTC")
    universe = sorted(set().union(*(set(names) for names in membership.values())))
    rows: dict[str, dict[str, Any]] = {}
    retained: list[str] = []
    excluded: list[str] = []

    for symbol in universe:
        years = [int(year) for year, names in membership.items() if symbol in names]
        calendar = _normalise_calendar(symbol, trading_calendars.get(symbol, []))
        listed_at, delisted_at = _lifecycle_bounds(symbol, lifecycle)
        applicable = calendar[
            calendar.year.astype(int).isin(years)
        ]
        if listed_at is not None:
            applicable = applicable[applicable >= listed_at]
        if delisted_at is not None:
            applicable = applicable[applicable <= delisted_at]
        if len(applicable) == 0:
            raise Trial28FinancialEligibilityError(
                f"no applicable membership/lifecycle bars for {symbol}"
            )

        symbol_joined = joined[joined["symbol"] == symbol]
        clock_valid = symbol_joined[
            symbol_joined["announce_date_statements"].notna()
            & symbol_joined["announce_date_ratios"].notna()
            & symbol_joined["period_end_date"].notna()
            & symbol_joined["announce_date_statements"].eq(
                symbol_joined["announce_date_ratios"]
            )
            & symbol_joined["announce_date_statements"].ge(
                symbol_joined["period_end_date"]
            )
            & symbol_joined["announce_date_statements"].ge(lo)
            & symbol_joined["announce_date_statements"].lt(hi)
        ]
        legal_periods: list[dict[str, str]] = []
        for period in clock_valid.itertuples(index=False):
            available = _first_shifted_bar(period.announce_date_statements, calendar)
            if available is None or available not in applicable:
                continue
            legal_periods.append(
                {
                    "period_end_date": period.period_end_date.date().isoformat(),
                    "announce_date": period.announce_date_statements.date().isoformat(),
                    "available_date": available.date().isoformat(),
                }
            )
        legal_periods.sort(
            key=lambda value: (
                value["period_end_date"],
                value["announce_date"],
                value["available_date"],
            )
        )
        is_retained = bool(legal_periods)
        if is_retained:
            retained.append(symbol)
            reason = "legal_matched_period_present"
            status = "retained"
        else:
            excluded.append(symbol)
            reason = "structural_zero_coverage"
            status = "excluded"
        rows[symbol] = {
            "status": status,
            "reason": reason,
            "effective_membership_span": {
                "years": years,
                "first_bar": applicable.min().date().isoformat(),
                "last_bar": applicable.max().date().isoformat(),
            },
            "coverage": {
                "statement_rows": int((statements["symbol"] == symbol).sum()),
                "ratio_rows": int((ratios["symbol"] == symbol).sum()),
                "matched_periods": int(len(symbol_joined)),
                "valid_clock_window_periods": int(len(clock_valid)),
                "legal_periods": len(legal_periods),
            },
            "legal_periods": legal_periods,
        }

    annual_candidates = {
        year: sorted(set(names) & set(retained))
        for year, names in membership.items()
    }
    annual_counts = {
        year: {
            "membership_symbols": len(names),
            "retained_symbols": len(annual_candidates[year]),
            "excluded_symbols": len(set(names) - set(retained)),
        }
        for year, names in membership.items()
    }
    set_projection = {
        "retained_symbols": retained,
        "excluded_symbols": excluded,
        "annual_candidates": annual_candidates,
    }
    sources = {
        name: dict(dependencies[name])
        for name in REQUIRED_DEPENDENCIES
        if name != "descriptor"
    }
    artifact: dict[str, Any] = {
        "schema": ELIGIBILITY_SCHEMA,
        "producer": dict(PRODUCER),
        "holdout_look": False,
        "outcome_blind": True,
        "target_population": TARGET_POPULATION,
        "full_t1_status": FULL_T1_STATUS,
        "full_t1_evidence": dict(dependency_report["full_t1_evidence"]),
        "enrich_window": list(ENRICH_WINDOW),
        "segments": {name: list(window) for name, window in SEGMENTS.items()},
        "membership_years": [int(year) for year in membership],
        "descriptor": dict(descriptor_identity),
        "sources": sources,
        "dependency_report_sha256": dependency_report["report_sha256"],
        "retained_symbols": retained,
        "excluded_symbols": excluded,
        "symbols": rows,
        "annual_candidates": annual_candidates,
        "counts": {
            "membership_symbols": len(universe),
            "retained_symbols": len(retained),
            "excluded_symbols": len(excluded),
            "annual": annual_counts,
            "segments": _segment_counts(membership, set(retained), SEGMENTS),
        },
        "set_sha256": canonical_sha256(set_projection),
    }
    artifact["artifact_sha256"] = _artifact_sha256(
        artifact, "artifact_sha256"
    )
    validate_eligibility_artifact(artifact)
    return artifact


produce_financial_source_eligible_symbols = build_eligibility_artifact


def validate_eligibility_artifact(artifact: Mapping[str, Any]) -> None:
    if artifact.get("schema") != ELIGIBILITY_SCHEMA:
        raise Trial28FinancialEligibilityError("eligibility artifact schema mismatch")
    if artifact.get("holdout_look") is not False or artifact.get("outcome_blind") is not True:
        raise Trial28FinancialEligibilityError("eligibility artifact is not outcome-blind")
    if artifact.get("producer") != PRODUCER:
        raise Trial28FinancialEligibilityError("eligibility producer mismatch")
    if artifact.get("target_population") != TARGET_POPULATION:
        raise Trial28FinancialEligibilityError("eligibility estimand mismatch")
    if artifact.get("enrich_window") != list(ENRICH_WINDOW):
        raise Trial28FinancialEligibilityError("eligibility window mismatch")
    if artifact.get("segments") != {
        name: list(window) for name, window in SEGMENTS.items()
    }:
        raise Trial28FinancialEligibilityError("eligibility segments mismatch")
    if artifact.get("full_t1_status") != FULL_T1_STATUS:
        raise Trial28FinancialEligibilityError("full T1 status was changed")
    digest = artifact.get("artifact_sha256")
    if not _is_sha256(digest) or digest != _artifact_sha256(
        artifact, "artifact_sha256"
    ):
        raise Trial28FinancialEligibilityError("eligibility artifact digest mismatch")
    retained = artifact.get("retained_symbols")
    excluded = artifact.get("excluded_symbols")
    symbols = artifact.get("symbols")
    annual = artifact.get("annual_candidates")
    membership_years = artifact.get("membership_years")
    if (
        not isinstance(membership_years, list)
        or membership_years != list(TIER_YEARS)
        or any(not isinstance(year, int) for year in membership_years)
    ):
        raise Trial28FinancialEligibilityError("membership years are not canonical")
    if not all(isinstance(value, list) for value in (retained, excluded)):
        raise Trial28FinancialEligibilityError("exact symbol sets are missing")
    if retained != sorted(set(retained)) or excluded != sorted(set(excluded)):
        raise Trial28FinancialEligibilityError("exact symbol sets are not canonical")
    if set(retained) & set(excluded):
        raise Trial28FinancialEligibilityError("retained and excluded sets overlap")
    if not isinstance(symbols, Mapping) or set(symbols) != set(retained) | set(excluded):
        raise Trial28FinancialEligibilityError("symbol details do not close over exact sets")
    for symbol in retained:
        detail = symbols[symbol]
        if detail.get("status") != "retained" or detail.get(
            "reason"
        ) != "legal_matched_period_present":
            raise Trial28FinancialEligibilityError(
                f"retained symbol has invalid reason: {symbol}"
            )
        coverage = detail.get("coverage", {})
        legal_periods = detail.get("legal_periods")
        if (
            not isinstance(legal_periods, list)
            or not legal_periods
            or coverage.get("legal_periods") != len(legal_periods)
        ):
            raise Trial28FinancialEligibilityError(
                f"retained symbol has invalid legal coverage: {symbol}"
            )
    for symbol in excluded:
        detail = symbols[symbol]
        if detail.get("status") != "excluded" or detail.get("reason") != (
            "structural_zero_coverage"
        ):
            raise Trial28FinancialEligibilityError(
                f"excluded symbol has invalid reason: {symbol}"
            )
        if detail.get("coverage", {}).get("legal_periods") != 0:
            raise Trial28FinancialEligibilityError(
                f"excluded symbol has legal coverage: {symbol}"
            )
        if detail.get("legal_periods") != []:
            raise Trial28FinancialEligibilityError(
                f"excluded symbol lists legal periods: {symbol}"
            )
    if not isinstance(annual, Mapping):
        raise Trial28FinancialEligibilityError("annual candidates are missing")
    expected_year_keys = {str(year) for year in membership_years}
    if set(annual) != expected_year_keys:
        raise Trial28FinancialEligibilityError("annual candidate years are incomplete")
    derived_membership: dict[str, list[str]] = {year: [] for year in expected_year_keys}
    for symbol, detail in symbols.items():
        span = detail.get("effective_membership_span")
        if not isinstance(span, Mapping):
            raise Trial28FinancialEligibilityError(
                f"effective membership span is missing: {symbol}"
            )
        years = span.get("years")
        if (
            not isinstance(years, list)
            or years != sorted(set(years))
            or not years
            or not set(years) <= set(membership_years)
            or not span.get("first_bar")
            or not span.get("last_bar")
        ):
            raise Trial28FinancialEligibilityError(
                f"effective membership span is invalid: {symbol}"
            )
        for year in years:
            derived_membership[str(year)].append(symbol)
    derived_membership = {
        year: sorted(names) for year, names in derived_membership.items()
    }
    for year, names in annual.items():
        if names != sorted(set(names)) or not set(names) <= set(retained):
            raise Trial28FinancialEligibilityError(
                f"annual candidate set is invalid for {year}"
            )
        expected = sorted(set(derived_membership[year]) & set(retained))
        if names != expected:
            raise Trial28FinancialEligibilityError(
                f"annual candidate set was recomputed for {year}"
            )
    expected_set_sha = canonical_sha256(
        {
            "retained_symbols": retained,
            "excluded_symbols": excluded,
            "annual_candidates": annual,
        }
    )
    if artifact.get("set_sha256") != expected_set_sha:
        raise Trial28FinancialEligibilityError("eligibility set SHA mismatch")
    counts = artifact.get("counts")
    if not isinstance(counts, Mapping):
        raise Trial28FinancialEligibilityError("eligibility counts are missing")
    expected_overall_counts = {
        "membership_symbols": len(symbols),
        "retained_symbols": len(retained),
        "excluded_symbols": len(excluded),
    }
    if any(counts.get(key) != value for key, value in expected_overall_counts.items()):
        raise Trial28FinancialEligibilityError("overall eligibility counts mismatch")
    expected_annual_counts = {
        year: {
            "membership_symbols": len(names),
            "retained_symbols": len(set(names) & set(retained)),
            "excluded_symbols": len(set(names) - set(retained)),
        }
        for year, names in derived_membership.items()
    }
    if counts.get("annual") != expected_annual_counts:
        raise Trial28FinancialEligibilityError("annual eligibility counts mismatch")
    expected_segment_counts = _segment_counts(
        derived_membership, set(retained), SEGMENTS
    )
    if counts.get("segments") != expected_segment_counts:
        raise Trial28FinancialEligibilityError("segment eligibility counts mismatch")
    sources = artifact.get("sources")
    expected_source_names = set(REQUIRED_DEPENDENCIES) - {"descriptor"}
    if not isinstance(sources, Mapping) or set(sources) != expected_source_names:
        raise Trial28FinancialEligibilityError("artifact source identities are incomplete")
    if not _is_sha256(artifact.get("dependency_report_sha256")):
        raise Trial28FinancialEligibilityError("dependency report SHA is missing")
    full_t1_evidence = artifact.get("full_t1_evidence")
    identities = {"descriptor": artifact.get("descriptor"), **dict(sources)}
    for identity_name, identity in identities.items():
        if not isinstance(identity, Mapping) or identity.get("role") != "required":
            raise Trial28FinancialEligibilityError(
                f"artifact source role is invalid: {identity_name}"
            )
    if isinstance(full_t1_evidence, Mapping):
        identities["full_t1_evidence"] = full_t1_evidence
    else:
        raise Trial28FinancialEligibilityError("full T1 evidence is missing")
    for identity_name, identity in identities.items():
        if not isinstance(identity, Mapping) or identity.get("status") != "ready":
            raise Trial28FinancialEligibilityError(
                f"artifact source is not hash-bound: {identity_name}"
            )
        if not identity.get("locator") or not _is_sha256(identity.get("sha256")):
            raise Trial28FinancialEligibilityError(
                f"artifact source is not hash-bound: {identity_name}"
            )


def guard_consumer_sets(
    artifact: Mapping[str, Any],
    consumers: Mapping[str, Mapping[str, Any]],
) -> None:
    """Require every segment/seed/config consumer to use the frozen annual sets."""
    validate_eligibility_artifact(artifact)
    expected = artifact["annual_candidates"]
    expected_sha = artifact["set_sha256"]
    if not consumers:
        raise Trial28FinancialEligibilityError("no eligibility consumers supplied")
    for consumer, value in consumers.items():
        candidate_sets: Any = value
        if "annual_candidates" in value:
            if value.get("set_sha256") != expected_sha:
                raise Trial28FinancialEligibilityError(
                    f"consumer set SHA mismatch: {consumer}"
                )
            candidate_sets = value["annual_candidates"]
        if not isinstance(candidate_sets, Mapping) or set(candidate_sets) != set(expected):
            raise Trial28FinancialEligibilityError(
                f"consumer years differ from frozen eligibility: {consumer}"
            )
        for year, names_value in candidate_sets.items():
            if not isinstance(names_value, Sequence) or isinstance(
                names_value, (str, bytes)
            ):
                raise Trial28FinancialEligibilityError(
                    f"consumer symbols are invalid: {consumer}/{year}"
                )
            names = [str(name) for name in names_value]
            if len(names) != len(set(names)) or set(names) != set(expected[year]):
                raise Trial28FinancialEligibilityError(
                    f"consumer changed frozen set: {consumer}/{year}"
                )


validate_consumer_sets = guard_consumer_sets


def validate_deterministic_replay(
    reference: Mapping[str, Any], replay: Mapping[str, Any]
) -> None:
    """Fail closed unless two independently produced artifacts are identical."""
    validate_eligibility_artifact(reference)
    validate_eligibility_artifact(replay)
    if canonical_json_bytes(reference) != canonical_json_bytes(replay):
        raise Trial28FinancialEligibilityError(
            "eligibility replay differs from the frozen artifact"
        )


def write_eligibility_artifact(
    artifact: Mapping[str, Any], path: str | Path
) -> Path:
    """Write one canonical artifact without overwriting an existing identity."""
    validate_eligibility_artifact(artifact)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with target.open("xb") as handle:
            handle.write(canonical_json_bytes(artifact) + b"\n")
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError as exc:
        raise Trial28FinancialEligibilityError(
            f"eligibility artifact already exists: {target}"
        ) from exc
    return target


__all__ = [
    "DEPENDENCY_SCHEMA",
    "ELIGIBILITY_SCHEMA",
    "ENRICH_WINDOW",
    "FULL_T1_STATUS",
    "NOT_APPLICABLE_DEPENDENCIES",
    "PRODUCER",
    "REQUIRED_DEPENDENCIES",
    "SEGMENTS",
    "TARGET_POPULATION",
    "TIER_YEARS",
    "Trial28FinancialEligibilityError",
    "annual_membership_intersection",
    "build_annual_candidates",
    "build_dependency_report",
    "build_eligibility_artifact",
    "canonical_json_bytes",
    "canonical_sha256",
    "guard_consumer_sets",
    "produce_dependency_report",
    "produce_financial_source_eligible_symbols",
    "validate_consumer_sets",
    "validate_dependency_report",
    "validate_deterministic_replay",
    "validate_eligibility_artifact",
    "write_eligibility_artifact",
]
