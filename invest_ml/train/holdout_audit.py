"""Validate and independently recompute the frozen T3 hold-out audit.

The audit proves only what the repository records show.  It never loads price
bars or features, never contacts the registry, and deliberately treats missing
evidence as ``unverifiable`` rather than as a clean result.
"""

from __future__ import annotations

import copy
import csv
import hashlib
import io
import json
import math
import os
import re
import stat
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterable


SCHEMA = "invest_ml.t3_holdout_audit/v1"
AUDIT_ID = "t3-holdout-2024-20260830-v1"
HOLDOUT_AUDIT_PATH = Path(__file__).with_name("t3_holdout_2024_audit.json")
HOLDOUT_CLASSIFICATIONS_PATH = Path(__file__).with_name(
    "t3_holdout_2024_audit_classifications.json"
)
REPO_ROOT = Path(__file__).resolve().parents[2]
REQUIRED_BY = ["T3_single_holdout_verdict"]
STATUSES = frozenset({"clean", "violation", "unverifiable"})
FACE_ORDER = ("trials", "reports", "notes", "code_windows", "artifacts", "registry")
FACE_IDS = frozenset(FACE_ORDER)
# Freshness inventory is intentionally broader than parser support.  Every
# regular file selected here is hashed before a face decides how to inspect it.
SCAN_GLOBS = (
    "notes/**/*",
    "invest_ml/**/*.py",
    "invest_ml/train/*.json",
    "tests/**/*.py",
    "docs/**/*.md",
    "artifacts/**/*",
    "universe/*.json",
    "*.md",
)
RUN_EVIDENCE_EXPORT_PATH = "invest_ml/train/t3_run_evidence_export.json"
RUN_EVIDENCE_ROOT = "evidence/run_evidence"
RUN_EVIDENCE_STAGING_ROOT = ".run_evidence_staging"
RUN_EVIDENCE_SCHEMA = "invest_ml.t3_run_evidence_export/v1"
RUN_EVIDENCE_SHA256_SCOPE = "canonical JSON excluding top-level sha256"
RUN_EVIDENCE_GENERATION_RE = re.compile(r"[0-9a-f]{16}\Z")
SCAN_EXCLUDED_PATHS = frozenset(
    {
        "invest_ml/train/t3_holdout_2024_audit.json",
        "invest_ml/train/t3_holdout_2024_audit_classifications.json",
    }
)
_STATUS_PRIORITY = {"clean": 0, "unverifiable": 1, "violation": 2}
_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
_GIT_HEAD_RE = re.compile(r"[0-9a-f]{40}\Z")
_ISO_DATE_RE = re.compile(r"(?<!\d)(20\d{2}-\d{2}-\d{2})(?!\d)")
_RANGE_KEY_RE = re.compile(r"_(?:range|window)\Z")
_SHORT_RANGE_KEYS = frozenset({"train", "select", "holdout", "adjudicate", "oos"})
_RANGE_LITERAL_RE = re.compile(
    r"\s*(?P<lo>20\d{2}-\d{2}-\d{2})\s*"
    r"(?:~|--|\.\.|to|until|through|/|–|—|-)\s*"
    r"(?P<hi>20\d{2}-\d{2}-\d{2})\s*\Z",
    re.IGNORECASE,
)
_DATE_LIKE_KEY_RE = re.compile(
    r"(?i)^(?:date|time|datetime|timestamp|as_of|start|end|from|to|at|evaluated_on)$"
    r"|_(?:date|datetime|timestamp|as_of|start|end|at)$"
)
_AWARE_RFC3339_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})\Z"
)
_DATE_LIKE_YMD_RE = re.compile(
    r"(?<!\d)\d{4}(?P<separator>[-/.])\d{1,2}(?P=separator)\d{1,2}(?!\d)"
)
_DATE_LIKE_YEAR_LAST_SLASH_RE = re.compile(
    r"(?<!\d)\d{1,2}/\d{1,2}/\d{4}(?!\d)"
)
_DATE_LIKE_ENGLISH_MONTH_RE = re.compile(
    r"(?<![A-Za-z0-9])\d{1,2}\s+"
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+"
    r"\d{4}(?![A-Za-z0-9])",
    re.IGNORECASE,
)
APPROVED_RULING_PATHS = frozenset(
    {"notes/reviews/" + "2026" + "-09-01-xsmom-cross-market-ruling.md"}
)
_SELECTION_USE_ATTESTATION = (
    "not_used_for_tw_equity_feature_threshold_direction_model_or_finalist_selection"
)
_SELECTION_USE_BASIS_KEYS = frozenset(
    {
        "results_used_in_tw_selection",
        "features_used_in_tw_selection",
        "market_read_used_in_tw_selection",
        "surfaces_checked",
        "narrative",
    }
)
_SELECTION_USE_FALSE_FIELDS = (
    "results_used_in_tw_selection",
    "features_used_in_tw_selection",
    "market_read_used_in_tw_selection",
)
_SELECTION_USE_SURFACES = frozenset(
    {"feature", "threshold", "direction", "model", "finalist"}
)
_OVERTURN_CONDITIONS = (
    "Overturn the cross-market exemption if crypto results, features, thresholds, "
    "direction, market interpretation, model choice, or finalist selection influenced "
    "the Taiwan-equity research task."
)
_OVERTURN_CONDITIONS_SHA256 = hashlib.sha256(
    _OVERTURN_CONDITIONS.encode("utf-8")
).hexdigest()

# These definitions are embedded in the artifact and checked byte-for-byte by
# the consumer.  A policy change therefore requires a deliberate re-freeze.
AUDIT_DEFINITION: dict[str, Any] = {
    "claim": (
        "Enumerate repository evidence for candidate hold-out use and report every "
        "classified overlap, including data-load windows used for horizon-tail settlement."
    ),
    "non_claim": "The audit does not prove that unrecorded use never occurred.",
    "interval_semantics": "closed intervals overlap when max(start) <= min(end)",
    "datetime_semantics": {
        "canonical_timezone": "UTC",
        "aware": "Convert to UTC before taking the calendar date.",
        "naive": (
            "Interpret as UTC, but mark unverifiable when the written date is within one day "
            "of either candidate hold-out boundary."
        ),
    },
    "record_status_priority": ["violation", "unverifiable", "clean"],
    "face_status_priority": ["violation", "unverifiable", "clean"],
    "independent_hit_sets": True,
    "trial_rules": {
        "scan": "every JSONL row; never reduce to the last snapshot per trial_id",
        "required_ranges": ["train_range", "select_range", "holdout_range"],
        "inner_metric": "every ISO date field is checked as a point or interval",
    },
    "report_rules": {
        "inventory": (
            "Read every logical runs/** source from the committed run-evidence export; "
            "small files are re-parsed from immutable copies and large/binary files use hash-bound derivations."
        ),
        "typed_paths": (
            "Retain dict-key versus list-index segments internally; render legacy locators unchanged, "
            "and normalize only genuine list indexes to [] for closed producer schemas."
        ),
        "range_fields": (
            "Observe every ordered two-ISO-date pair and strict range literal regardless of key name. "
            "Unknown two-element values and malformed range-named scalars fail closed. Exclude numeric "
            "values only at closed producer-schema paths."
        ),
        "start_end_fields": (
            "Exclude only values in the closed status enum at "
            "boundary_warmup.rows[].coverage_status_at_select_start. Valid paired dates remain "
            "intervals; all other unpaired or malformed values fail closed as report_window candidates."
        ),
        "closed_structured_jsonl": (
            "Only runs/trial31-financial-dynamics/events.jsonl is decoded as strict one-object-per-line "
            "JSON so its nested start/end window remains explicit evidence; every other JSONL report "
            "keeps the legacy text treatment."
        ),
        "closed_csv_interval_pairs": (
            "Only runs/trial31-financial-dynamics/result-package/trade-ledger.csv binds entry_date "
            "and exit_date as a per-row interval. Missing, duplicate, malformed, or reversed endpoints "
            "fail closed as report_window candidates."
        ),
        "binary_files": (
            "Unicode decoding failures become hash-bound binary_asset candidates. JSON and I/O errors "
            "remain report_unreadable and unverifiable. Compressed .gz/.bz2/.xz logs cannot be signed "
            "clean solely because their container is binary."
        ),
        "classification": (
            "Reports use the shared independently hashed classification table. Candidate and table key "
            "sets must match exactly; absent, duplicate, cross-surface, or stale rows are unverifiable."
        ),
        "candidate_keys": {
            "report_window": ["path", "locator", "digest"],
            "binary_asset": ["path", "file_sha256"],
        },
    },
    "scan_globs": list(SCAN_GLOBS),
    "scan_excluded_paths": sorted(SCAN_EXCLUDED_PATHS),
    "notes_rules": {
        "candidate_generation": (
            "Mechanically enumerate every valid in-range ISO token, every malformed ISO-shaped "
            "token, every file containing both a pre-window and post-window date, and every "
            "non-UTF-8 regular file. No prose semantics are inferred by the scanner."
        ),
        "classification": (
            "Human classifications live in a separately hashed JSON table. Candidate and table "
            "key sets must match exactly; absent or stale rows are unverifiable."
        ),
        "candidate_keys": {
            "in_range_token": ["path", "line_no", "line_sha256"],
            "spanning_candidate": ["path", "file_sha256"],
            "binary_asset": ["path", "file_sha256"],
        },
    },
    "shape_first_rules": {
        "classification": [
            "interval: an ordered two-ISO-date list/tuple or a strict two-date range literal",
            (
                "mechanical_non_temporal: interval matching runs first; then a closed file scope, "
                "typed path, and machine-owned value predicate produce a hash-bound observation. "
                "Matched-invalid values become unresolved with the first failure reason in predicate order"
            ),
            "unresolved: every other two-element container or malformed range-named non-object",
            "date_bearing_text: text with at least two ISO tokens that is not a strict range literal",
        ],
        "consumed_dispositions": [
            "C1 legacy_disposition is not legacy_ignored",
            "C2 an exact-set candidate was emitted for the typed locator",
            "C3 artifacts emitted a per-field mechanical_non_overlap record",
            "C4 artifacts or reports emitted a per-field mechanical_non_temporal record",
            "C5 reports emitted a mechanical_container record while independently retaining date descendants",
        ],
        "surface_limit": "Artifacts enable C2-C4; reports enable bounded C4-C5 producer schemas.",
        "identity": (
            "Canonical typed_locator is the only join key. Paired sibling endpoints use a pair "
            "segment; malformed sibling groups additionally bind the sorted endpoint-key multiset. "
            "Repeated text/CSV fields use a physical-position segment. None relies on the "
            "potentially colliding display locator."
        ),
    },
    "artifact_rules": {
        "scope": (
            "Scan JSON and UTF-8 metadata selected on the artifacts face, including frozen train JSON "
            "and universe manifests."
        ),
        "candidate_keys": {
            "artifact_window": [
                "candidate_type",
                "path",
                "typed_locator",
                "digest",
                "file_sha256",
            ],
            "artifact_unresolved_range": [
                "candidate_type",
                "path",
                "typed_locator",
                "digest",
                "file_sha256",
            ],
        },
        "classification": (
            "Per-field candidates and classification rows must match as a bidirectional exact set. "
            "Missing and stale rows are unverifiable; only holdout_data_consumed is a violation."
        ),
        "non_overlap_evidence": (
            "Every non-overlapping interval emits one hash-bound, typed-locator-bound, per-field "
            "mechanical_non_overlap clean record and never enters the human exact set."
        ),
        "mechanical_non_temporal_evidence": (
            "Every valid machine-owned schema match emits one hash-bound, typed-locator-bound, "
            "per-field clean record naming its rule, scope pattern, and typed-path pattern; it "
            "never enters the human exact set. Matched-invalid values remain unresolved candidates."
        ),
        "paired_interval_identity": (
            "Every start/end sibling group emits a shape-first finding at formation time. Complete "
            "pairs keep their canonical pair segment; missing or ambiguous groups additionally bind "
            "the exact sorted endpoint-key multiset, including multiplicity."
        ),
        "date_like_definition": (
            "The defense-in-depth detector recognises Y-M-D with a consistent dash, slash, or dot "
            "separator; M/D/Y or D/M/Y with slashes (without resolving the ambiguity); D Mon YYYY "
            "with a case-insensitive three-letter English month; standalone canonical YYYYMMDD; "
            "bounded integer calendar/epoch forms; and epoch-second floats. This finite list is not "
            "a completeness claim. Bool, containers, and null are not date-like elements themselves."
        ),
        "non_temporal_value_type": {
            "validation_order": [
                "candidate kind is unresolved",
                "selected value_type and optional namespace match a machine-owned artifact/typed-path schema",
                "the value satisfies that closed type and machine-owned namespace",
                "the defense-in-depth date-like detector finds no date-like element",
            ],
            "row_shape": (
                "A discriminated union with exact keys. The signer selects value_type and, only for "
                "namespaced_identifier_list, namespace; signer-provided regex or allowed_values are forbidden."
            ),
            "value_types": {
                "namespaced_identifier_list": {
                    "namespaces": {
                        "code_scope": ["invest_ml", "tests"],
                        "registry_table": ["test_batches", "test_results"],
                        "data_source": ["chip", "price"],
                    },
                    "shape": (
                        "non-empty duplicate-free list[str], each matching "
                        "[A-Za-z_][A-Za-z0-9_]* and belonging to the machine-owned namespace"
                    ),
                },
                "relative_asset_path_list": (
                    "non-empty duplicate-free canonical POSIX relative paths without backslashes, empty, dot, "
                    "or dot-dot segments; machine-owned extension set is exactly [.feather]"
                ),
                "duration_token_list": (
                    "non-empty duplicate-free list[str] matching [1-9][0-9]{0,3}(m|h|d|w), with each "
                    "duration between one minute and 366 days inclusive"
                ),
                "bounded_integer_grid_list": (
                    "non-empty duplicate-free list[int], excluding bool, with every value in 1..1000 and "
                    "the typed path in the machine-owned search-grid schema"
                ),
            },
        },
        "free_structure_non_temporality_unverifiable": {
            "scope": (
                "Only an unresolved nested list/dict that satisfies no closed non-temporal schema; "
                "it always remains unverifiable."
            ),
            "machine_reason_code": "no_closed_non_temporal_schema",
        },
        "non_temporal_schema_paths": [
            (
                "artifacts/*/artifact.json :: "
                "feature_spec.features[].columns :: frozen_artifact_feature_columns"
            ),
            (
                "artifacts/*/artifact.json :: single_symbol_enrich_window :: "
                "frozen_artifact_null_enrich_window (JSON null only; producer guarantee: "
                "invest_ml/train/artifact.py:295)"
            ),
            (
                "invest_ml/train/t3_registry_export.json :: "
                "rows[].spec_json.indicators[].optimize_grid.* :: numeric_search_grid"
            ),
            (
                "invest_ml/train/t3_registry_export.json :: "
                "rows[].spec_json.indicators[].screen_grid.* :: numeric_search_grid"
            ),
        ],
        "cross_market_ruling": {
            "approved_paths": sorted(APPROVED_RULING_PATHS),
            "attestation_vocabulary": [_SELECTION_USE_ATTESTATION],
            "overturn_conditions": _OVERTURN_CONDITIONS,
            "overturn_conditions_sha256": _OVERTURN_CONDITIONS_SHA256,
            "selection_use_basis_schema": {
                "exact_keys": sorted(_SELECTION_USE_BASIS_KEYS),
                "false_fields": list(_SELECTION_USE_FALSE_FIELDS),
                "surfaces_checked": sorted(_SELECTION_USE_SURFACES),
                "narrative": (
                    "required non-empty string preserved verbatim as evidence; machines validate "
                    "only its type and non-emptiness, without quality checks, semantic scoring, "
                    "or denylist matching"
                ),
            },
        },
        "classification_evidence_fields": {
            "data_availability": ["producer", "decision_window_ref"],
            "cross_market_ruling_exempt": [
                "batch_id",
                "market_exchange",
                "market_pairs_sha256",
                "market_pairs_count",
                "required_market_data",
                "evaluated_through",
                "evidence_ref",
                "ruling_path",
                "ruling_sha256",
                "overturn_conditions_sha256",
                "selection_use_attestation",
                "selection_use_basis",
            ],
            "non_temporal_value_type": ["value_type", "namespace", "value_semantics"],
            "free_structure_non_temporality_unverifiable": [
                "value_semantics",
                "reason_code",
            ],
            "document_authoring_date": ["text_date_tokens", "value_semantics"],
            "unverifiable": ["reason"],
            "holdout_data_consumed": ["evidence_ref"],
        },
    },
    "code_window_rules": {
        "scope": "invest_ml/**/*.py, tests/**/*.py, docs/**/*.md, and root Markdown",
        "classification": "Use the same independently hashed human classification table as notes.",
        "load_window_semantics": "load_universe_frames uses a half-open [lo, hi) interval.",
        "boundary_rule": "A right edge equal to the hold-out start touches no hold-out bar.",
    },
    "registry_rule": "Always unverifiable without operator-provided layer-0 credentials.",
}

SCOPE_LIMITS: dict[str, Any] = {
    "scanned_evidence": [
        {
            "id": "trial_ledger",
            "scope": "committed byte-identical copy of runs/trials.jsonl, row by row",
        },
        {
            "id": "run_reports",
            "scope": (
                "all logical runs/** sources through the committed export; T1 copies are parsed "
                "from bytes and T2 derivations remain hash-bound"
            ),
        },
        {"id": "notes", "scope": "all regular files under notes/**"},
        {
            "id": "code_windows",
            "scope": "invest_ml/**/*.py, tests/**/*.py, docs/**/*.md, and root Markdown",
        },
        {
            "id": "frozen_artifact_metadata",
            "scope": (
                "JSON/YAML/Markdown/text metadata on the artifacts face, including artifacts/**, "
                "universe/*.json, and invest_ml/train/*.json."
            ),
        },
    ],
    "unscanned": [
        {
            "id": "invest_lab_registry",
            "reason": (
                "A committed read-only full-table registry export is scanned on the artifacts "
                "face, but the registry rows do not record exact upstream bar-load extent."
            ),
            "next_step": (
                "Regenerate the authorised export when the registry changes and retain "
                "unverifiable until exact consumption provenance is recorded."
            ),
        },
        {
            "id": "artifact_point_timestamps",
            "reason": (
                "Artifacts enumerate range-shaped values but do not classify isolated "
                "date-like points as decision windows in this change."
            ),
            "next_step": "Decide separately whether artifacts should consume date-like points.",
        },
        {
            "id": "artifact_binary_metadata",
            "reason": (
                "Non-UTF-8 artifact metadata remains unreadable and unverifiable; no binary "
                "artifact candidate vocabulary is introduced."
            ),
            "next_step": "Publish deterministic UTF-8 metadata sidecars for binary artifacts.",
        },
        {
            "id": "unversioned_work",
            "reason": "Uncommitted scripts, scratchpads, notebooks, and human memory leave no auditable record.",
            "next_step": "Require future selection work to emit ledger rows and frozen metadata.",
        },
        {
            "id": "market_payloads",
            "reason": "Price bars and feature payloads are intentionally not read by this records-only audit.",
            "next_step": "None for R1a; loading them would cross the task boundary.",
        },
        {
            "id": "binary_files_not_scanned",
            "reason": (
                "Binary files are freshness-inventoried with sha256 but are not decoded as text; "
                "their metadata meaning cannot be inferred from bytes alone."
            ),
            "next_step": (
                "Review the hashed binary alongside its producing source/report, or publish a "
                "deterministic UTF-8 metadata sidecar."
            ),
        },
        {
            "id": "non_iso_date_forms",
            "reason": (
                "The mechanical candidate inventory recognises ISO-shaped dates only; locale, "
                "month-name, ordinal, and other non-ISO date forms are not enumerated."
            ),
            "next_step": (
                "Require decision-relevant metadata to use canonical ISO dates, then separately "
                "inventory and classify any legacy non-ISO records before T3."
            ),
        },
        {
            "id": "env_supplied_windows",
            "reason": (
                "Runtime environment variables and shell-only overrides are outside repository "
                "records, so a window supplied only at execution time leaves no scanned value."
            ),
            "next_step": (
                "Freeze resolved runtime windows into a versioned report or ledger export and "
                "re-run this audit against that evidence."
            ),
        },
        {
            "id": "producer_identity_time_evidence_is_mutable",
            "reason": (
                "Filesystem and recorded mtimes can be moved in either direction, so they may "
                "miss a contradiction or create a false contradiction; they never prove identity."
            ),
            "next_step": "Future producers should embed immutable commit/code hashes and signed creation metadata.",
        },
        {
            "id": "t2_derived_summary_not_recomputable_from_absent_bytes",
            "reason": (
                "Five large or binary run sources are represented by hash-bound derivations; a clean clone "
                "can validate internal consistency but cannot recompute them from absent source bytes."
            ),
            "next_step": "Retain the source hashes and regenerate the export whenever original run evidence is available.",
        },
    ],
    "structural_gaps": [
        {
            "id": "P16_ledger_holdout_range_none",
            "reason": (
                "Historical TrialLedger rows omit holdout_range, so repository records cannot "
                "machine-prove which adjudication segment each row consumed."
            ),
            "next_step": "Resolve task.md P16 in a separately authorised ledger change.",
        },
        {
            "id": "gitignored_run_evidence_machine_local",
            "reason": (
                "The runs/ tree remains gitignored. Twenty-five small files now have immutable committed "
                "copies; three large reports and two policy archives remain hash-bound derivations."
            ),
            "next_step": (
                "Keep the export current and preserve the explicit T2 limitation; do not claim that "
                "derived summaries provide the same zero-trust replay as committed bytes."
            ),
        },
        {
            "id": "report_producer_identity_absent",
            "reason": (
                "Under currently committed evidence and actions allowed by this task, no logical run source "
                "has all-of exact producer identity; the two historical logs therefore keep reports unverifiable."
            ),
            "next_step": (
                "Reassess only if historical evidence mechanically binds original log hash, metrics, producer "
                "identity, and a committed corroborating record."
            ),
        },
        {
            "id": "record_absence_not_usage_absence",
            "reason": (
                "No recorded overlap proves only that the scanned records contain no evidence of "
                "use; it does not prove that the candidate window was never used."
            ),
            "next_step": (
                "Require every future model, feature, threshold, and direction decision to emit "
                "immutable window provenance before treating record absence as actionable evidence."
            ),
        },
        {
            "id": "upstream_load_extent_unrecorded",
            "reason": (
                "invest_lab v3 run artifacts record train-sliced evaluation frames but not the "
                "range, n_bars, and sha256 of the full source loaded before slicing."
            ),
            "next_step": (
                "Persist source-load range, n_bars, and sha256 in invest_lab provenance before "
                "reclassifying affected registry rows."
            ),
        },
    ],
}

# Public snapshots remain available for callers that render the contract, but
# these canonical JSON strings are the immutable authority.  Producers and
# consumers rebuild fresh values so mutating one payload cannot weaken later
# validation in the same Python process.
_REQUIRED_BY_CONTRACT = tuple(REQUIRED_BY)
_AUDIT_DEFINITION_CONTRACT_JSON = json.dumps(AUDIT_DEFINITION, ensure_ascii=False, sort_keys=True)
_SCOPE_LIMITS_CONTRACT_JSON = json.dumps(SCOPE_LIMITS, ensure_ascii=False, sort_keys=True)


class DuplicateJSONKeyError(ValueError):
    """Raised when an audit JSON object repeats a key.

    Python's default decoder silently applies last-wins semantics. Audit
    boundaries must reject the entire payload instead, because the discarded
    value may contain the only hold-out overlap.
    """

    def __init__(self, key: str) -> None:
        super().__init__(f"duplicate JSON object key: {key}")
        self.key = key


def _reject_duplicate_object_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise DuplicateJSONKeyError(key)
        result[key] = value
    return result


def _json_loads_strict(text: str) -> Any:
    """Decode audit JSON without permitting duplicate object keys."""
    return json.loads(text, object_pairs_hook=_reject_duplicate_object_keys)


def required_by_contract() -> list[str]:
    """Return a fresh machine-readable list of consumers gated by this audit."""
    return list(_REQUIRED_BY_CONTRACT)


def audit_definition_contract() -> dict[str, Any]:
    """Return a fresh audit-policy object from immutable canonical JSON."""
    return _json_loads_strict(_AUDIT_DEFINITION_CONTRACT_JSON)


def scope_limits_contract() -> dict[str, Any]:
    """Return a fresh scope-limit object from immutable canonical JSON."""
    return _json_loads_strict(_SCOPE_LIMITS_CONTRACT_JSON)

CLASSIFICATIONS_SCHEMA = "invest_ml.t3_holdout_audit_classifications/v1"
NOTE_CATEGORY_VERDICTS = {
    "data_availability": "clean",
    "document_authoring_date": "clean",
    "doc_example": "clean",
    "doc_mirror_of_code_constant": "clean",
    "synthetic_fixture": "clean",
    "boundary_touch_excluded": "clean",
    "data_load_window": "violation",
    "selection_decision": "violation",
    "unclassified": "unverifiable",
}
SPANNING_CATEGORY_VERDICTS = {
    "spanning_selection_interval": "violation",
    "no_spanning_interval": "clean",
    "unverifiable": "unverifiable",
}
BINARY_CATEGORY_VERDICTS = {"binary_asset": "clean", "unverifiable": "unverifiable"}
REPORT_WINDOW_CATEGORY_VERDICTS = {"unverifiable": "unverifiable"}
PRODUCER_IDENTITY_VERDICTS = frozenset(
    {"identity_proven", "identity_absent", "identity_contradicted"}
)
PRODUCER_IDENTITY_REASONS = frozenset(
    {
        "declaration_invalid",
        "record_precedes_commit",
        "working_tree_dirty",
        "commit_time_unavailable",
        "no_declaration",
    }
)
PRODUCER_IDENTITY_TIME_SOURCES = frozenset(
    {
        "self_declared_in_file",
        "run_id_directory",
        "export_recorded_mtime",
        "filesystem_mtime",
    }
)
PRODUCER_IDENTITY_CONTRADICTION_STRENGTHS = frozenset(
    {"self_declared_time", "mutable_recorded_time"}
)
ARTIFACT_WINDOW_CATEGORY_VERDICTS = {
    "data_availability": "clean",
    "cross_market_ruling_exempt": "clean",
    "unverifiable": "unverifiable",
    "holdout_data_consumed": "violation",
}
ARTIFACT_UNRESOLVED_CATEGORY_VERDICTS = {
    "non_temporal_value_type": "clean",
    "free_structure_non_temporality_unverifiable": "unverifiable",
    "document_authoring_date": "clean",
    "unverifiable": "unverifiable",
}
PathSegment = tuple[str, str]
TypedPath = tuple[PathSegment, ...]
PATH_SEGMENT_KINDS = frozenset(
    {"key", "index", "line", "field", "column", "position", "pair", "text"}
)
LEGACY_DISPOSITIONS = frozenset(
    {
        "legacy_interval",
        "legacy_malformed",
        "legacy_report_candidate",
        "legacy_ignored",
    }
)


@dataclass(frozen=True)
class MechanicalSchemaMatch:
    """One machine-owned scope/path rule match and its value-predicate result."""

    rule_id: str
    scope_pattern: tuple[Any, ...]
    typed_path_pattern: TypedPath
    valid: bool
    reason: str | None
    basis: str | None = None


@dataclass(frozen=True)
class RangeFinding:
    """One shape-first range observation with an injective typed identity."""

    typed_path: TypedPath
    typed_locator: str
    display_locator: str
    kind: str
    interval: tuple[date, date] | None
    value: Any
    legacy_disposition: str
    schema_match: MechanicalSchemaMatch | None = None


class RangeFindingIdentityError(ValueError):
    """A parser could not assign distinct canonical identities to its findings."""


_MECHANICAL_NON_TEMPORAL_SCHEMAS: dict[
    tuple[Any, ...], dict[TypedPath, str]
] = {
    ("artifacts", "*", "artifact.json"): {
        (
            ("key", "feature_spec"),
            ("key", "features"),
            ("index", "*"),
            ("key", "columns"),
        ): "frozen_artifact_feature_columns",
        (
            ("key", "single_symbol_enrich_window"),
        ): "frozen_artifact_null_enrich_window",
    },
    ("invest_ml", "train", "t3_registry_export.json"): {
        (
            ("key", "rows"),
            ("index", "*"),
            ("key", "spec_json"),
            ("key", "indicators"),
            ("index", "*"),
            ("key", "optimize_grid"),
            ("key", "*"),
        ): "numeric_search_grid",
        (
            ("key", "rows"),
            ("index", "*"),
            ("key", "spec_json"),
            ("key", "indicators"),
            ("index", "*"),
            ("key", "screen_grid"),
            ("key", "*"),
        ): "numeric_search_grid",
    },
    (
        "runs",
        "holding_cadence_audit",
        re.compile(r"\d{8}T\d{6}Z\Z"),
        re.compile(r"baseline_universe_[0-9a-f]{7}_parent\.json\Z"),
    ): {
        (("key", "sources"),): "run_baseline_data_sources",
    },
    (
        "runs",
        frozenset({"rl_maskppo_v0", "rl_maskppo_v1"}),
        "artifact.json",
    ): {
        (("key", "extra"), ("key", "episode_length")): "rl_episode_length_grid",
        (
            ("key", "feature_spec"),
            ("key", "features"),
            ("index", "*"),
            ("key", "columns"),
        ): "run_artifact_feature_columns",
    },
    ("runs", "trial30-historical-oot", "preflight.json"): {
        (
            ("key", "membership"),
            ("key", "rule"),
            ("key", "sources"),
        ): "trial30_membership_sources",
    },
    ("runs", "trial31-financial-dynamics", "preflight.json"): {
        (
            ("key", "descriptor"),
            ("key", "sources"),
        ): "trial31_universe_sources",
        (
            ("key", "identity"),
            ("key", "universe"),
            ("key", "sources"),
        ): "trial31_universe_sources",
    },
    (
        "runs",
        "trial31-financial-dynamics",
        "result-package",
        "identity.json",
    ): {
        (
            ("key", "universe"),
            ("key", "sources"),
        ): "trial31_universe_sources",
    },
    (
        "runs",
        "trial31-financial-dynamics",
        "result-package",
        "universe-manifest.json",
    ): {
        (("key", "sources"),): "trial31_universe_sources",
    },
    ("runs", "trial32-expected-return", "preflight.json"): {
        (
            ("key", "descriptor"),
            ("key", "sources"),
        ): "trial32_universe_sources",
        (
            ("key", "identity"),
            ("key", "universe"),
            ("key", "sources"),
        ): "trial32_universe_sources",
    },
    (
        "runs",
        "trial32-expected-return",
        "result-package",
        "preflight.json",
    ): {
        (
            ("key", "descriptor"),
            ("key", "sources"),
        ): "trial32_universe_sources",
        (
            ("key", "identity"),
            ("key", "universe"),
            ("key", "sources"),
        ): "trial32_universe_sources",
    },
    (
        "runs",
        "trial32-expected-return",
        "result-package",
        "identity.json",
    ): {
        (
            ("key", "universe"),
            ("key", "sources"),
        ): "trial32_universe_sources",
    },
    (
        "runs",
        "trial32-expected-return",
        "result-package",
        "universe-manifest.json",
    ): {
        (("key", "sources"),): "trial32_universe_sources",
    },
    (
        "runs",
        "trial32-expected-return",
        "result-package",
        "ranking-policy.json",
    ): {
        (("key", "sort"),): "trial32_ranking_sort",
    },
    (
        "runs",
        "t1_smoke",
        re.compile(
            r"(?:\d{8}T\d{6}Z|coverage-check|determinism-check|p5-coverage-check|p5b-coverage-check)\Z"
        ),
        "report.json",
    ): {
        (
            ("key", "boundary_warmup"),
            ("key", "rows"),
            ("index", "*"),
            ("key", "budget_understated_symbols"),
        ): "tw_symbol_list",
    },
    (
        "runs",
        "t1_full",
        re.compile(r"\d{8}T\d{6}Z\Z"),
        "report.json",
    ): {
        (
            ("key", "boundary_warmup"),
            ("key", "rows"),
            ("index", "*"),
            ("key", "budget_understated_symbols"),
        ): "tw_symbol_list",
        (
            ("key", "residual_gate"),
            ("key", "allowed_for"),
        ): "t1_residual_allowed_for",
    },
    ("invest_ml", "train", "t1_v1_failure_baseline.json"): {
        (
            ("key", "load_accounting"),
            ("key", "out_of_window"),
        ): "tw_symbol_list",
        (
            ("key", "violation_summary"),
            ("key", "non_out_of_window"),
        ): "t1_v1_non_out_of_window_count",
    },
}
_MECHANICAL_CONTAINER_SCHEMAS: dict[tuple[Any, ...], dict[TypedPath, str]] = {
    (
        "runs",
        "holding_cadence_audit",
        re.compile(r"\d{8}T\d{6}Z\Z"),
        "report.json",
    ): {
        (
            ("key", "symbols"),
            ("index", "*"),
            ("key", "violations"),
        ): "holding_cadence_violations",
    },
    (
        "runs",
        "t1_smoke",
        re.compile(
            r"(?:\d{8}T\d{6}Z|coverage-check|determinism-check|p5-coverage-check|p5b-coverage-check)\Z"
        ),
        "report.json",
    ): {
        (("key", "manifest"), ("key", "repos")): "repo_state_declarations",
    },
    (
        "runs",
        "t1_full",
        re.compile(r"\d{8}T\d{6}Z\Z"),
        "report.json",
    ): {
        (("key", "manifest"), ("key", "repos")): "repo_state_declarations",
    },
}
_REPO_STATE_KEYS = frozenset({"name", "root", "head_sha", "branch", "dirty"})
REPORT_NON_TEMPORAL_RANGE_PATHS = {
    (
        ("key", "feature_spec"),
        ("key", "features"),
        ("index", "*"),
        ("key", "params"),
        ("key", "window"),
    ): "rolling_window_bars",
}
REPORT_STATUS_ENUM_PATHS = {
    (
        ("key", "boundary_warmup"),
        ("key", "rows"),
        ("index", "*"),
        ("key", "coverage_status_at_select_start"),
    ): frozenset({"available", "mixed", "source_not_started"}),
}
_STRUCTURED_JSONL_REPORT_SCOPES = frozenset(
    {"runs/trial31-financial-dynamics/events.jsonl"}
)
_CSV_INTERVAL_PAIR_SCHEMAS = {
    "runs/trial31-financial-dynamics/result-package/trade-ledger.csv": (
        "symbol",
        "entry_date",
        "exit_date",
        "gross_return",
        "net_return",
        "notional",
    ),
}
_TRIAL31_EVENT_SCHEMA = "invest_ml.trial31_event/v1"
_TRIAL31_EVENT_STATES = frozenset(
    {
        "preregistered",
        "outcome_access_started",
        "completed_pass",
        "completed_fail",
        "execution_failed",
    }
)
_NON_TEMPORAL_IDENTIFIER_NAMESPACES = {
    "code_scope": frozenset({"invest_ml", "tests"}),
    "registry_table": frozenset({"test_batches", "test_results"}),
    "data_source": frozenset({"price", "chip"}),
}
_NON_TEMPORAL_TYPED_PATH_SCHEMAS: dict[str, dict[TypedPath, tuple[str, str | None]]] = {
    "invest_ml/train/t1_lending_zero_activity_audit.json": {
        (
            ("key", "provenance"),
            ("key", "code_identity"),
            ("key", "gate_scope"),
        ): ("namespaced_identifier_list", "code_scope"),
    },
    "invest_ml/train/t3_registry_export.json": {
        (("key", "query_scope"), ("key", "tables")): (
            "namespaced_identifier_list",
            "registry_table",
        ),
        (
            ("key", "rows"),
            ("index", "*"),
            ("key", "spec_json"),
            ("key", "x_runner_protocol"),
            ("key", "horizons"),
        ): ("duration_token_list", None),
        (
            ("key", "rows"),
            ("index", "*"),
            ("key", "spec_json"),
            ("key", "candidate_family"),
            ("key", "horizons"),
        ): ("duration_token_list", None),
        (
            ("key", "rows"),
            ("index", "*"),
            ("key", "spec_json"),
            ("key", "candidate_family"),
            ("key", "signal"),
            ("key", "lookbacks"),
        ): ("bounded_integer_grid_list", None),
    },
    "universe/tw_long_tb_v1.json": {
        (("key", "manifest_global_files"),): ("relative_asset_path_list", None),
        (("key", "sources"),): ("namespaced_identifier_list", "data_source"),
    },
}
_NON_TEMPORAL_VALUE_TYPES = frozenset(
    {
        "namespaced_identifier_list",
        "relative_asset_path_list",
        "duration_token_list",
        "bounded_integer_grid_list",
    }
)
_NON_TEMPORAL_IDENTIFIER_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_FROZEN_ARTIFACT_COLUMN_RE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_NON_TEMPORAL_ASSET_EXTENSIONS = frozenset({".feather"})
_DURATION_TOKEN_RE = re.compile(r"(?P<amount>[1-9][0-9]{0,3})(?P<unit>m|h|d|w)\Z")
_DURATION_MINUTES = {"m": 1, "h": 60, "d": 24 * 60, "w": 7 * 24 * 60}
_MAX_DURATION_MINUTES = 366 * 24 * 60
_FREE_STRUCTURE_REASON_CODE = "no_closed_non_temporal_schema"
_TEXT_FIELD_TOKEN_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_])(?P<field>[A-Za-z][A-Za-z0-9_-]*)(?![A-Za-z0-9_])"
)


def _path_face(relative: str) -> str | None:
    """Assign each inventoried path to exactly one evidence face."""
    if relative == RUN_EVIDENCE_EXPORT_PATH:
        return "reports"
    evidence_prefix = f"{RUN_EVIDENCE_ROOT}/"
    if relative.startswith(evidence_prefix):
        suffix = relative[len(evidence_prefix):].split("/", 1)
        if len(suffix) == 2 and RUN_EVIDENCE_GENERATION_RE.fullmatch(suffix[0]):
            return _path_face(suffix[1])
    if relative == "runs/trials.jsonl":
        return "trials"
    if relative.startswith("runs/"):
        return "reports"
    if relative.startswith("notes/"):
        return "notes"
    if (
        (relative.startswith("invest_ml/") and relative.endswith(".py"))
        or (relative.startswith("tests/") and relative.endswith(".py"))
        or (relative.startswith("docs/") and relative.endswith(".md"))
        or ("/" not in relative and relative.endswith(".md"))
    ):
        return "code_windows"
    if (
        relative.startswith("artifacts/")
        or relative.startswith("universe/")
        or (relative.startswith("invest_ml/train/") and relative.endswith(".json"))
    ):
        return "artifacts"
    return None


def _enumerate_scan_paths(repo_root: Path) -> list[Path]:
    """Enumerate the complete freshness set independently from all parsers."""
    paths: set[Path] = set()
    for pattern in SCAN_GLOBS:
        for path in repo_root.glob(pattern):
            if not path.is_file():
                continue
            relative = path.relative_to(repo_root).as_posix()
            if relative in SCAN_EXCLUDED_PATHS or _path_face(relative) is None:
                continue
            paths.add(path)
    return sorted(paths)


def _paths_for_face(repo_root: Path, face: str) -> list[Path]:
    return [
        path
        for path in _enumerate_scan_paths(repo_root)
        if _path_face(path.relative_to(repo_root).as_posix()) == face
    ]


@dataclass(frozen=True)
class HoldoutAuditResolution:
    """Fail-closed result returned to the future T3 driver."""

    artifact_valid: bool
    ok: bool
    reason: str
    status: str = "unverifiable"
    audit_id: str | None = None
    audit_sha256: str | None = None
    face_statuses: dict[str, str] = field(default_factory=dict)
    checks: dict[str, bool] = field(default_factory=dict)
    findings: list[dict[str, Any]] = field(default_factory=list)

    def report(self) -> dict[str, Any]:
        """Return a JSON-ready diagnostic block."""
        return {
            "artifact_valid": self.artifact_valid,
            "ok": self.ok,
            "reason": self.reason,
            "status": self.status,
            "audit_id": self.audit_id,
            "audit_sha256": self.audit_sha256,
            "face_statuses": self.face_statuses,
            "checks": self.checks,
            "findings": self.findings,
        }


def audit_payload_sha256(payload: dict[str, Any]) -> str:
    """Hash canonical JSON while excluding the self-referential top-level hash."""
    material = {key: value for key, value in payload.items() if key != "sha256"}
    encoded = json.dumps(
        material,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def run_evidence_generation_id(payload: dict[str, Any]) -> str:
    """Bind a generation name to every stable export identity input.

    The top-level payload hash includes ``generation_id``.  This independent
    digest excludes both self-referential fields so the loader can recompute
    the content address instead of trusting any syntactically valid name.
    """
    material = {
        key: value
        for key, value in payload.items()
        if key not in {"generation_id", "sha256"}
    }
    encoded = json.dumps(
        material,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_utf8(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _valid_run_logical_path(value: Any) -> bool:
    """Enforce the canonical POSIX path grammar at the evidence trust boundary."""
    if not isinstance(value, str) or not value or "\\" in value or "\x00" in value:
        return False
    pure = PurePosixPath(value)
    parts = value.split("/")
    return bool(
        not pure.is_absolute()
        and parts[0] == "runs"
        and all(part not in {"", ".", ".."} for part in parts)
        and pure.as_posix() == value
    )


def _ordinary_file_without_symlinks(path: Path, root: Path) -> bool:
    """Reject symlinks in every component, escapes, and non-regular targets."""
    try:
        relative = path.relative_to(root)
        current = root
        for part in relative.parts:
            current = current / part
            mode = current.lstat().st_mode
            if stat.S_ISLNK(mode):
                return False
        resolved_root = root.resolve(strict=True)
        resolved = path.resolve(strict=True)
        resolved.relative_to(resolved_root)
        return stat.S_ISREG(resolved.stat().st_mode)
    except (OSError, ValueError):
        return False


def _declarations_from_payload(payload: Any) -> tuple[list[dict[str, Any]], bool]:
    if not isinstance(payload, dict) or not isinstance(payload.get("manifest"), dict):
        return [], False
    manifest = payload["manifest"]
    if "repos" not in manifest:
        return [], False
    declarations = manifest["repos"]
    if not isinstance(declarations, list) or not declarations:
        return [], True
    valid_entries = [copy.deepcopy(item) for item in declarations if _repo_state_is_valid(item)]
    names = [item["name"] for item in valid_entries]
    declaration_invalid = len(valid_entries) != len(declarations) or len(set(names)) != len(names)
    return valid_entries, declaration_invalid


def _commit_index_map(value: Any) -> tuple[dict[tuple[str, str], dict[str, Any]], bool]:
    if not isinstance(value, list):
        return {}, False
    result: dict[tuple[str, str], dict[str, Any]] = {}
    valid = True
    for row in value:
        if not isinstance(row, dict):
            valid = False
            continue
        repo, head_sha = row.get("repo"), row.get("head_sha")
        key = (repo, head_sha)
        resolved = set(row) == {"repo", "head_sha", "committer_epoch"} and isinstance(
            row.get("committer_epoch"), int
        ) and not isinstance(row.get("committer_epoch"), bool)
        unresolved = set(row) == {"repo", "head_sha", "status"} and row.get(
            "status"
        ) == "unresolvable_external_repo"
        if (
            not isinstance(repo, str)
            or not repo
            or not isinstance(head_sha, str)
            or _GIT_HEAD_RE.fullmatch(head_sha) is None
            or not (resolved or unresolved)
            or key in result
        ):
            valid = False
            continue
        result[key] = {
            key: copy.deepcopy(item)
            for key, item in row.items()
            if key not in {"repo", "head_sha"}
        }
    return result, valid


def _load_run_evidence_export(
    repo_root: Path,
    expected_holdout: tuple[str, str],
) -> tuple[dict[str, Any] | None, str | None]:
    """Load and fully validate the committed run-evidence trust anchor."""
    path = repo_root / RUN_EVIDENCE_EXPORT_PATH
    if not path.exists():
        return None, "export_missing"
    if not _ordinary_file_without_symlinks(path, repo_root):
        return None, "export_path_invalid"
    try:
        payload = _json_loads_strict(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError, DuplicateJSONKeyError):
        return None, "export_unreadable"
    if not isinstance(payload, dict):
        return None, "export_schema_invalid"
    if (
        payload.get("schema") != RUN_EVIDENCE_SCHEMA
        or payload.get("expected_holdout") != list(expected_holdout)
        or payload.get("sha256_scope") != RUN_EVIDENCE_SHA256_SCOPE
        or not isinstance(payload.get("sha256"), str)
        or _SHA256_RE.fullmatch(payload["sha256"]) is None
        or audit_payload_sha256(payload) != payload["sha256"]
        or not isinstance(payload.get("generation_id"), str)
        or RUN_EVIDENCE_GENERATION_RE.fullmatch(payload["generation_id"]) is None
        or run_evidence_generation_id(payload) != payload["generation_id"]
        or not isinstance(payload.get("logical_sources"), list)
    ):
        return None, "export_schema_invalid"
    generation_id = payload["generation_id"]
    generation_root = repo_root / RUN_EVIDENCE_ROOT / generation_id
    sources: dict[str, dict[str, Any]] = {}
    expected_declarations: set[tuple[str, str]] = set()
    t1_paths: set[str] = set()
    for row in payload["logical_sources"]:
        if not isinstance(row, dict):
            return None, "source_declaration_invalid"
        logical = row.get("path")
        kind = row.get("storage")
        required = {"path", "face", "sha256", "size", "recorded_mtime", "storage", "declarations", "declaration_invalid"}
        expected_keys = required | ({"derived"} if kind == "derived" else set())
        if (
            set(row) != expected_keys
            or not _valid_run_logical_path(logical)
            or logical in sources
            or row.get("face") != _path_face(logical)
            or kind not in {"copy", "derived"}
            or not isinstance(row.get("sha256"), str)
            or _SHA256_RE.fullmatch(row["sha256"]) is None
            or not isinstance(row.get("size"), int)
            or row["size"] < 0
            or not isinstance(row.get("recorded_mtime"), (int, float))
            or isinstance(row.get("recorded_mtime"), bool)
            or not isinstance(row.get("declarations"), list)
            or not isinstance(row.get("declaration_invalid"), bool)
        ):
            return None, "source_declaration_invalid"
        if not all(_repo_state_is_valid(item) for item in row["declarations"]):
            return None, "source_declaration_invalid"
        for item in row["declarations"]:
            expected_declarations.add((item["name"], item["head_sha"]))
        if kind == "copy":
            physical = generation_root.joinpath(*logical.split("/"))
            if not _ordinary_file_without_symlinks(physical, generation_root):
                return None, "copy_path_invalid"
            try:
                resolved = physical.resolve(strict=True)
                resolved.relative_to(generation_root.resolve(strict=True))
            except (OSError, ValueError):
                return None, "copy_path_invalid"
            if _sha256_file(physical) != row["sha256"] or physical.stat().st_size != row["size"]:
                return None, "copy_hash_mismatch"
            t1_paths.add(logical)
            row = {**row, "physical_path": physical}
        else:
            derived = row.get("derived")
            if not isinstance(derived, dict) or set(derived) != {
                "records", "candidates", "date_token_histogram", "date_candidate_count"
            }:
                return None, "derived_summary_invalid"
            histogram = derived["date_token_histogram"]
            if (
                not isinstance(derived["records"], list)
                or not isinstance(derived["candidates"], list)
                or not isinstance(histogram, dict)
                or not all(isinstance(k, str) and isinstance(v, int) and v >= 0 for k, v in histogram.items())
                or sum(histogram.values()) != derived.get("date_candidate_count")
            ):
                return None, "derived_summary_invalid"
        sources[logical] = row
    if not sources or set(sources) != {row["path"] for row in payload["logical_sources"]}:
        return None, "source_exact_set_invalid"
    # Physical paths are derived, never trusted from the export. Reject every
    # unlisted file, symlinked directory/file, FIFO, or other special node.
    actual_t1: set[str] = set()
    if not generation_root.is_dir() or generation_root.is_symlink():
        return None, "generation_path_invalid"
    for candidate in generation_root.rglob("*"):
        if candidate.is_dir() and not candidate.is_symlink():
            continue
        if not _ordinary_file_without_symlinks(candidate, generation_root):
            return None, "copy_path_invalid"
        relative = candidate.relative_to(generation_root).as_posix()
        if not _valid_run_logical_path(relative):
            return None, "copy_path_invalid"
        actual_t1.add(relative)
    if actual_t1 != t1_paths:
        return None, "copy_exact_set_invalid"
    commit_index, commit_valid = _commit_index_map(payload.get("commit_index"))
    if not commit_valid or set(commit_index) != expected_declarations:
        return None, "commit_index_invalid"
    payload["_sources"] = sources
    payload["_commit_index"] = commit_index
    return payload, None


def _iso_date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    if len(value) == 10:
        try:
            parsed_date = date.fromisoformat(value)
        except ValueError:
            return None
        return parsed_date if parsed_date.isoformat() == value else None
    try:
        parsed_datetime = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError:
        return None
    if parsed_datetime.tzinfo is None:
        # Project price axes are UTC.  Boundary-adjacent naive datetimes are
        # rejected separately because their unstated timezone can change the
        # calendar day used for overlap classification.
        return parsed_datetime.date()
    return parsed_datetime.astimezone(timezone.utc).date()


def _naive_datetime_near_boundary(
    value: Any,
    holdout: tuple[date, date] | None,
) -> bool:
    """Return whether an unstated timezone can affect a boundary decision."""
    if holdout is None or not isinstance(value, str) or len(value) == 10:
        return False
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError:
        return False
    if parsed.tzinfo is not None:
        return False
    written_date = parsed.date()
    return any(
        abs(written_date - boundary) <= timedelta(days=1)
        for boundary in holdout
    )


def _validated_holdout(expected_holdout: tuple[str, str]) -> tuple[date, date]:
    if not isinstance(expected_holdout, tuple) or len(expected_holdout) != 2:
        raise ValueError("expected_holdout must be an explicit (start, end) tuple")
    lo, hi = map(_iso_date, expected_holdout)
    if lo is None or hi is None or lo > hi:
        raise ValueError("expected_holdout must contain ordered ISO dates")
    return lo, hi


def _overlaps(interval: tuple[date, date], holdout: tuple[date, date]) -> bool:
    return max(interval[0], holdout[0]) <= min(interval[1], holdout[1])


def _display_locator(path: TypedPath) -> str:
    """Render a typed path for people without using it as an identity."""
    pieces: list[str] = []
    for index, (kind, value) in enumerate(path):
        if kind not in PATH_SEGMENT_KINDS:
            raise ValueError(f"unsupported typed-path segment kind: {kind}")
        if kind in {"key", "index"}:
            pieces.append(value if index == 0 else f".{value}")
        elif kind == "line":
            if index != 0:
                raise ValueError("line segment must be first")
            pieces.append(f"line[{value}]")
        elif kind in {"field", "column"}:
            pieces.append(f".{value}")
        elif kind == "pair":
            pieces.append(value if index == 0 else f".{value}")
        elif kind == "position":
            continue
        else:
            pieces.append(f".text[{value}]")
    return "".join(pieces)


def _path_key(path: TypedPath) -> str:
    """Backward-compatible display renderer; never use this as an identity."""
    return _display_locator(path)


def _typed_locator(path: TypedPath) -> str:
    return json.dumps(path, ensure_ascii=False, separators=(",", ":"))


def _schema_value_for_path(
    path: TypedPath,
    schema: dict[TypedPath, Any],
) -> Any | None:
    """Look up a closed schema without flattening typed path segments."""
    for pattern, schema_value in schema.items():
        if len(path) != len(pattern):
            continue
        if all(
            actual_kind == pattern_kind
            and (
                actual_text == pattern_text
                or pattern_text == "*"
            )
            for (actual_kind, actual_text), (pattern_kind, pattern_text) in zip(
                path, pattern, strict=True
            )
        ):
            return schema_value
    return None


def _is_bounded_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 1000


def _scope_segment_matches(expected: Any, actual: str) -> bool:
    """Match one closed scope segment without broadening existing wildcard rules."""
    if isinstance(expected, str):
        return actual == expected or (expected == "*" and bool(actual))
    if isinstance(expected, frozenset):
        return actual in expected
    if isinstance(expected, re.Pattern):
        return expected.fullmatch(actual) is not None
    raise TypeError(f"unsupported scope segment: {expected!r}")


def _scope_pattern_text(pattern: tuple[Any, ...]) -> str:
    parts: list[str] = []
    for segment in pattern:
        if isinstance(segment, str):
            parts.append(segment)
        elif isinstance(segment, frozenset):
            parts.append("{" + ",".join(sorted(segment)) + "}")
        elif isinstance(segment, re.Pattern):
            parts.append(f"re:{segment.pattern}")
        else:  # pragma: no cover - tables and renderer are one closed contract.
            raise TypeError(f"unsupported scope segment: {segment!r}")
    return "/".join(parts)


def _scope_matches(pattern: tuple[Any, ...], scope: str) -> bool:
    """Match a repository-relative scope using literal, allowlist, or regex segments."""
    segments = tuple(scope.split("/"))
    return len(segments) == len(pattern) and all(
        _scope_segment_matches(expected, actual)
        for actual, expected in zip(segments, pattern, strict=True)
    )


def _repo_state_is_valid(value: Any) -> bool:
    return bool(
        isinstance(value, dict)
        and set(value) == _REPO_STATE_KEYS
        and isinstance(value.get("name"), str)
        and bool(value["name"])
        and isinstance(value.get("root"), str)
        and isinstance(value.get("head_sha"), str)
        and _GIT_HEAD_RE.fullmatch(value["head_sha"]) is not None
        and isinstance(value.get("branch"), str)
        and isinstance(value.get("dirty"), bool)
    )


def _holding_violation_is_valid(value: Any) -> bool:
    if not isinstance(value, dict) or not isinstance(value.get("kind"), str):
        return False
    required: dict[str, dict[str, type[Any]]] = {
        "missing_holding_feather": {"kind": str, "symbol": str, "error": str},
        "raw_nan_release": {
            "kind": str,
            "symbol": str,
            "column": str,
            "release_date": object,
        },
        "unclassified_gap": {
            "kind": str,
            "symbol": str,
            "prev_release": str,
            "next_release": str,
            "gap_days": int,
            "classification": str,
        },
    }
    fields = required.get(value["kind"])
    if fields is None:
        return False
    allowed = set(fields) | ({"reason"} if value["kind"] == "raw_nan_release" else set())
    if not (set(value) <= allowed and set(fields) <= set(value)):
        return False
    for name, expected in fields.items():
        if name == "release_date":
            if value[name] is not None and _iso_date(value[name]) is None:
                return False
        elif not isinstance(value[name], expected) or (
            expected is int and isinstance(value[name], bool)
        ):
            return False
    return "reason" not in value or isinstance(value["reason"], str)


def _date_like_typed_paths(value: Any, *, path: TypedPath = ()) -> set[TypedPath]:
    """Independently enumerate every date-like descendant for container safety."""
    found: set[TypedPath] = set()
    if _is_date_like_element(value):
        found.add(path)
    elif isinstance(value, dict):
        for key, child in value.items():
            found.update(_date_like_typed_paths(child, path=(*path, ("key", str(key)))))
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            found.update(
                _date_like_typed_paths(child, path=(*path, ("index", str(index))))
            )
    return found


def _mechanical_container_match(
    path: TypedPath,
    value: Any,
    scope: str | None,
) -> MechanicalSchemaMatch | None:
    """Validate a machine-owned parent while keeping every temporal child visible."""
    if scope is None:
        return None
    for scope_pattern, path_schemas in _MECHANICAL_CONTAINER_SCHEMAS.items():
        if not _scope_matches(scope_pattern, scope):
            continue
        for typed_path_pattern, rule_id in path_schemas.items():
            if _schema_value_for_path(path, {typed_path_pattern: rule_id}) is None:
                continue
            reason: str | None = None
            if not isinstance(value, (list, tuple)):
                reason = "not_a_list"
            elif rule_id == "holding_cadence_violations" and not all(
                _holding_violation_is_valid(item) for item in value
            ):
                reason = "violation_row_outside_closed_union"
            elif rule_id == "repo_state_declarations" and (
                not value
                or not all(_repo_state_is_valid(item) for item in value)
                or len({item["name"] for item in value}) != len(value)
            ):
                reason = "repo_state_declaration_invalid"
            if reason is None:
                enumerated = {
                    tuple(candidate["typed_path"])
                    for candidate in _report_date_candidates(value, path=path)
                }
                if not _date_like_typed_paths(value, path=path) <= enumerated:
                    reason = "date_like_descendant_not_enumerated"
            return MechanicalSchemaMatch(
                rule_id=rule_id,
                scope_pattern=scope_pattern,
                typed_path_pattern=typed_path_pattern,
                valid=reason is None,
                reason=reason,
                basis="machine-owned parent schema; temporal descendants remain independently enumerated",
            )
    return None


def _mechanical_non_temporal_match(
    path: TypedPath,
    value: Any,
    scope: str | None,
) -> MechanicalSchemaMatch | None:
    """Return the three-state result of a machine-owned scope/path/value rule."""
    if scope is None:
        return None
    for scope_pattern, path_schemas in _MECHANICAL_NON_TEMPORAL_SCHEMAS.items():
        if not _scope_matches(scope_pattern, scope):
            continue
        for typed_path_pattern, rule_id in path_schemas.items():
            if _schema_value_for_path(path, {typed_path_pattern: rule_id}) is None:
                continue
            reason: str | None = None
            if rule_id == "frozen_artifact_feature_columns":
                if not isinstance(value, (list, tuple)):
                    reason = "not_a_list"
                elif not 1 <= len(value) <= 64:
                    reason = "length_out_of_range"
                elif _contains_date_like_element(value):
                    reason = "date_like_element_present"
                elif not all(
                    isinstance(item, str)
                    and _FROZEN_ARTIFACT_COLUMN_RE.fullmatch(item) is not None
                    for item in value
                ):
                    reason = "element_not_snake_token"
            elif rule_id == "frozen_artifact_null_enrich_window":
                if value is not None:
                    reason = "not_json_null"
            elif rule_id == "numeric_search_grid":
                if not (
                    _is_bounded_int(value)
                    or (
                        isinstance(value, (list, tuple))
                        and bool(value)
                        and all(_is_bounded_int(item) for item in value)
                    )
                ):
                    reason = "not_a_bounded_integer_grid"
            elif rule_id == "run_baseline_data_sources":
                if not _matches_namespaced_identifier_list(value, "data_source"):
                    reason = "element_outside_data_source_enum"
            elif rule_id == "rl_episode_length_grid":
                if not (
                    isinstance(value, (list, tuple))
                    and bool(value)
                    and len(value) <= 64
                    and all(_is_bounded_int(item) for item in value)
                    and list(value) == sorted(set(value))
                ):
                    reason = "not_an_increasing_bounded_integer_grid"
            elif rule_id == "run_artifact_feature_columns":
                if not isinstance(value, (list, tuple)):
                    reason = "not_a_list"
                elif not 1 <= len(value) <= 64:
                    reason = "length_out_of_range"
                elif _contains_date_like_element(value):
                    reason = "date_like_element_present"
                elif not all(
                    isinstance(item, str)
                    and _FROZEN_ARTIFACT_COLUMN_RE.fullmatch(item) is not None
                    for item in value
                ):
                    reason = "element_not_snake_token"
            elif rule_id == "trial30_membership_sources":
                if value != ["price", "chip"]:
                    reason = "value_outside_trial30_membership_source_enum"
            elif rule_id == "trial31_universe_sources":
                if value != ["price", "chip"]:
                    reason = "value_outside_trial31_universe_source_enum"
            elif rule_id == "trial32_universe_sources":
                if value != ["price", "chip"]:
                    reason = "value_outside_trial32_universe_source_enum"
            elif rule_id == "trial32_ranking_sort":
                if value != ["score_descending", "symbol_ascending"]:
                    reason = "value_outside_trial32_ranking_sort_enum"
            elif rule_id == "tw_symbol_list":
                if not (
                    isinstance(value, (list, tuple))
                    and len(value) == len(set(value))
                    and all(isinstance(item, str) and re.fullmatch(r"[0-9]{4}", item) for item in value)
                    and not _contains_date_like_element(value)
                ):
                    reason = "not_a_unique_tw_symbol_list"
            elif rule_id == "t1_residual_allowed_for":
                if value != ["T2_select_only", "T3_single_holdout_verdict"]:
                    reason = "value_outside_t1_residual_allowed_for_enum"
            elif rule_id == "t1_v1_non_out_of_window_count":
                if value != 98:
                    reason = "value_not_canonical_t1_v1_non_out_of_window_count"
            else:  # pragma: no cover - the table and matcher are one closed contract.
                raise AssertionError(f"unsupported mechanical schema rule: {rule_id}")
            return MechanicalSchemaMatch(
                rule_id=rule_id,
                scope_pattern=scope_pattern,
                typed_path_pattern=typed_path_pattern,
                valid=reason is None,
                reason=reason,
                basis=(
                    "invest_ml/train/artifact.py:295 always emits "
                    "single_symbol_enrich_window; JSON null positively declares "
                    "that no enrich window was configured"
                    if rule_id == "frozen_artifact_null_enrich_window"
                    else None
                ),
            )
    return None


def _schema_proves_non_temporal(path: TypedPath, value: Any) -> bool:
    report_kind = _schema_value_for_path(path, REPORT_NON_TEMPORAL_RANGE_PATHS)
    return report_kind == "rolling_window_bars" and _is_bounded_int(value)


def _interval_shape(value: Any) -> tuple[date, date] | None:
    if isinstance(value, (list, tuple)) and len(value) == 2:
        lo, hi = map(_iso_date, value)
        return (lo, hi) if lo is not None and hi is not None and lo <= hi else None
    if isinstance(value, str):
        match = _RANGE_LITERAL_RE.fullmatch(value)
        if match is not None:
            lo, hi = _iso_date(match.group("lo")), _iso_date(match.group("hi"))
            return (lo, hi) if lo is not None and hi is not None and lo <= hi else None
    return None


def _finding_kind(
    path: TypedPath,
    value: Any,
    schema_scope: str | None = None,
) -> tuple[
    str,
    tuple[date, date] | None,
    MechanicalSchemaMatch | None,
] | None:
    interval = _interval_shape(value)
    if interval is not None:
        return "interval", interval, None
    schema_match = _mechanical_non_temporal_match(path, value, schema_scope)
    if schema_match is not None:
        if schema_match.valid:
            return "mechanical_non_temporal", None, schema_match
        return "unresolved", None, schema_match
    # A closed producer scope/path is authoritative for every value shape.
    # The matcher itself validates the value and returns an unresolved result
    # for malformed containers; candidate discovery must never depend on the
    # historical two-element heuristic that originally exposed H-5.
    container_match = _mechanical_container_match(path, value, schema_scope)
    if container_match is not None:
        if container_match.valid:
            return "mechanical_container", None, container_match
        return "unresolved", None, container_match
    if _schema_proves_non_temporal(path, value):
        return None
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return "unresolved", None, None
    if _is_range_key(path) and not isinstance(value, dict):
        return "unresolved", None, None
    if isinstance(value, str) and len(_ISO_DATE_RE.findall(value)) >= 2:
        return "date_bearing_text", None, None
    return None


def _emit_finding(
    findings: list[RangeFinding] | None,
    *,
    path: TypedPath,
    value: Any,
    disposition: str,
    kind: str | None = None,
    interval: tuple[date, date] | None = None,
    schema_scope: str | None = None,
) -> None:
    """Append one observation at its legacy handling site."""
    if findings is None:
        return
    if disposition not in LEGACY_DISPOSITIONS:
        raise ValueError(f"unsupported legacy disposition: {disposition}")
    classified = (
        (kind, interval, None)
        if kind is not None
        else _finding_kind(path, value, schema_scope)
    )
    if classified is None:
        return
    finding_kind, finding_interval, schema_match = classified
    finding = RangeFinding(
        typed_path=path,
        typed_locator=_typed_locator(path),
        display_locator=_display_locator(path),
        kind=finding_kind,
        interval=finding_interval,
        value=copy.deepcopy(value),
        legacy_disposition=disposition,
        schema_match=schema_match,
    )
    if any(existing.typed_locator == finding.typed_locator for existing in findings):
        raise RangeFindingIdentityError(
            f"duplicate range finding: {finding.typed_locator}"
        )
    findings.append(finding)


def _collect_ignored_descendants(
    value: Any,
    *,
    path: TypedPath,
    findings: list[RangeFinding] | None,
    schema_scope: str | None = None,
) -> None:
    """Observe descendants hidden by a legacy terminal branch."""
    if findings is None:
        return
    if isinstance(value, dict):
        children = ((("key", str(key)), child) for key, child in value.items())
    elif isinstance(value, (list, tuple)):
        children = ((("index", str(index)), child) for index, child in enumerate(value))
    else:
        return
    for segment, child in children:
        child_path = (*path, segment)
        _emit_finding(
            findings,
            path=child_path,
            value=child,
            disposition="legacy_ignored",
            schema_scope=schema_scope,
        )
        _collect_ignored_descendants(
            child,
            path=child_path,
            findings=findings,
            schema_scope=schema_scope,
        )


def _canonical_value_sha256(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _is_date_like_element(value: Any) -> bool:
    if isinstance(value, str):
        stripped = value.strip()
        return bool(
            _DATE_LIKE_YMD_RE.search(value)
            or _DATE_LIKE_YEAR_LAST_SLASH_RE.search(value)
            or _DATE_LIKE_ENGLISH_MONTH_RE.search(value)
            or re.fullmatch(r"\d{8}", stripped)
        )
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return (
            19000101 <= value <= 29991231
            or 946684800 <= value <= 4102444800
            or 946684800000 <= value <= 4102444800000
        )
    if isinstance(value, float):
        return 946684800 <= value <= 4102444800
    return False


def _contains_date_like_element(value: Any) -> bool:
    if _is_date_like_element(value):
        return True
    if isinstance(value, dict):
        return any(_contains_date_like_element(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_contains_date_like_element(item) for item in value)
    return False


def _row_identity(payload: Any, finding: RangeFinding) -> dict[str, Any] | None:
    prefix = finding.typed_path[:2]
    if (
        not isinstance(payload, dict)
        or payload.get("export_kind") != "invest_lab_registry_range_evidence"
        or len(prefix) != 2
        or prefix[0] != ("key", "rows")
        or prefix[1][0] != "index"
    ):
        return None
    try:
        row = payload["rows"][int(prefix[1][1])]
        spec = row["spec_json"]
        market = spec["market"]
        pairs = market["pairs"]
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    return {
        "batch_id": row.get("batch_id"),
        "market_exchange": market.get("exchange"),
        "market_pairs_sha256": _canonical_value_sha256(pairs),
        "market_pairs_count": len(pairs) if isinstance(pairs, list) else None,
        "required_market_data": copy.deepcopy(spec.get("required_market_data")),
    }


def _is_range_key(path: TypedPath) -> bool:
    if not path:
        return False
    key = path[-1][1].lower()
    if key == "window" or key in _SHORT_RANGE_KEYS:
        return True
    if _RANGE_KEY_RE.search(key):
        return True
    return False


def _is_date_like_key(path: TypedPath) -> bool:
    """Return whether an inner-metric field promises a date/time value."""
    return bool(path and _DATE_LIKE_KEY_RE.search(path[-1][1]))


def _range_key_disposition(
    path: TypedPath,
    value: Any,
) -> tuple[str, tuple[date, date] | None]:
    """Classify a report range field, excluding only schema-proven bar counts."""
    if isinstance(value, (list, tuple)) and len(value) == 2:
        lo, hi = map(_iso_date, value)
        if lo is not None and hi is not None and lo <= hi:
            return "interval", (lo, hi)
    elif isinstance(value, str):
        tokens = [match.group(1) for match in _ISO_DATE_RE.finditer(value)]
        parsed = [_iso_date(token) for token in tokens]
        if (
            len(tokens) == 2
            and all(item is not None for item in parsed)
            and parsed[0] <= parsed[1]
        ):
            return "interval", (parsed[0], parsed[1])  # type: ignore[return-value]

    schema_kind = _schema_value_for_path(path, REPORT_NON_TEMPORAL_RANGE_PATHS)
    if (
        schema_kind == "rolling_window_bars"
        and isinstance(value, int)
        and not isinstance(value, bool)
        and 1 <= value <= 1000
    ):
        return "non_temporal", None
    return "unresolved", None


def _append_report_window_candidate(
    candidates: list[dict[str, Any]],
    *,
    locator: str,
    value: Any,
) -> None:
    candidates.append({"locator": locator, "value": copy.deepcopy(value)})


def _usage_windows(
    value: Any,
    *,
    path: TypedPath = (),
    inside_inner_metric: bool = False,
    holdout: tuple[date, date] | None = None,
    consume_date_like_points: bool = False,
    report_window_candidates: list[dict[str, Any]] | None = None,
    findings: list[RangeFinding] | None = None,
    schema_scope: str | None = None,
) -> tuple[list[tuple[str, tuple[date, date]]], list[str]]:
    """Extract decision-relevant intervals and malformed explicit fields."""
    intervals: list[tuple[str, tuple[date, date]]] = []
    malformed: list[str] = []
    if isinstance(value, dict):
        # Bind sibling ``*_start`` / ``*_end`` fields before the ordinary
        # recursive walk.  Treating them as two unrelated points loses the
        # explicit interval written by the producer.
        paired_keys: set[Any] = set()
        key_entries = [
            (str(raw_key), str(raw_key).lower(), raw_key) for raw_key in value
        ]
        sibling_groups: dict[str, dict[str, list[tuple[str, Any]]]] = {}
        for display_key, normalized_key, raw_key in key_entries:
            child_path = (*path, ("key", display_key))
            status_values = _schema_value_for_path(child_path, REPORT_STATUS_ENUM_PATHS)
            if (
                report_window_candidates is not None
                and status_values is not None
                and isinstance(value[raw_key], str)
                and value[raw_key] in status_values
            ):
                paired_keys.add(raw_key)
                continue
            if normalized_key in {"start", "end"}:
                base = ""
                side = normalized_key
            elif normalized_key.endswith("_start"):
                base = normalized_key[:-6]
                side = "start"
            elif normalized_key.endswith("_end"):
                base = normalized_key[:-4]
                side = "end"
            else:
                continue
            group = sibling_groups.setdefault(base, {"start": [], "end": []})
            group[side].append((display_key, raw_key))

        for base, group in sibling_groups.items():
            start_matches = group["start"]
            end_matches = group["end"]
            # Consume every interval-shaped sibling even when its schema is
            # ambiguous.  Otherwise the recursive point scanner can turn a
            # malformed interval back into apparently valid point evidence.
            paired_keys.update(raw_key for _, raw_key in (*start_matches, *end_matches))
            normalized_start_key = f"{base}_start" if base else "start"
            normalized_end_key = f"{base}_end" if base else "end"
            group_locator = _path_key(
                (*path, ("key", f"{normalized_start_key}/{normalized_end_key}"))
            )
            if len(start_matches) != 1:
                problem = (
                    "ambiguous sibling interval start"
                    if len(start_matches) > 1
                    else "missing sibling interval start"
                )
                malformed.append(f"{group_locator} ({problem})")
            if len(end_matches) != 1:
                problem = (
                    "ambiguous sibling interval end"
                    if len(end_matches) > 1
                    else "missing sibling interval end"
                )
                malformed.append(f"{group_locator} ({problem})")
            if len(start_matches) != 1 or len(end_matches) != 1:
                # Keep the human-facing pair locator stable while binding the
                # canonical identity to the exact, sorted endpoint multiset.
                # Sorting makes the identity independent of dict iteration;
                # retaining a list preserves multiplicity for ambiguous groups.
                endpoint_groups = {
                    side: sorted(
                        (
                            {
                                "key": display_key,
                                "value": copy.deepcopy(value[raw_key]),
                            }
                            for display_key, raw_key in group[side]
                        ),
                        key=lambda endpoint: endpoint["key"].encode("utf-8"),
                    )
                    for side in ("start", "end")
                }
                endpoint_identity = json.dumps(
                    {
                        side: [endpoint["key"] for endpoint in endpoint_groups[side]]
                        for side in ("start", "end")
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                )
                malformed_pair_path = (
                    *path,
                    ("pair", f"{normalized_start_key}/{normalized_end_key}"),
                    ("position", endpoint_identity),
                )
                _emit_finding(
                    findings,
                    path=malformed_pair_path,
                    value=endpoint_groups,
                    disposition="legacy_malformed",
                    kind="unresolved",
                    schema_scope=schema_scope,
                )
                if (
                    report_window_candidates is not None
                    and len(start_matches) + len(end_matches) == 1
                ):
                    display_key, raw_key = (start_matches or end_matches)[0]
                    _append_report_window_candidate(
                        report_window_candidates,
                        locator=_path_key((*path, ("key", display_key))),
                        value=value[raw_key],
                    )
                continue

            start_key, raw_start_key = start_matches[0]
            end_key, raw_end_key = end_matches[0]
            pair_path = (*path, ("pair", f"{start_key}/{end_key}"))
            locator = _path_key(pair_path)
            endpoints = (value[raw_start_key], value[raw_end_key])
            if any(_naive_datetime_near_boundary(item, holdout) for item in endpoints):
                malformed.append(f"{locator} (naive datetime near hold-out boundary)")
                _emit_finding(
                    findings,
                    path=pair_path,
                    value={start_key: endpoints[0], end_key: endpoints[1]},
                    disposition="legacy_malformed",
                    kind="unresolved",
                    schema_scope=schema_scope,
                )
                continue
            lo, hi = map(_iso_date, endpoints)
            if lo is not None and hi is not None and lo <= hi:
                intervals.append((locator, (lo, hi)))
                _emit_finding(
                    findings,
                    path=pair_path,
                    value={start_key: endpoints[0], end_key: endpoints[1]},
                    disposition="legacy_interval",
                    kind="interval",
                    interval=(lo, hi),
                    schema_scope=schema_scope,
                )
            elif report_window_candidates is not None:
                _append_report_window_candidate(
                    report_window_candidates,
                    locator=locator,
                    value={start_key: endpoints[0], end_key: endpoints[1]},
                )
                _emit_finding(
                    findings,
                    path=pair_path,
                    value={start_key: endpoints[0], end_key: endpoints[1]},
                    disposition="legacy_report_candidate",
                    kind="unresolved",
                    schema_scope=schema_scope,
                )
            else:
                malformed.append(locator)
                _emit_finding(
                    findings,
                    path=pair_path,
                    value={start_key: endpoints[0], end_key: endpoints[1]},
                    disposition="legacy_malformed",
                    kind="unresolved",
                    schema_scope=schema_scope,
                )

        for raw_key, child in value.items():
            key = str(raw_key)
            if raw_key in paired_keys:
                continue
            child_path = (*path, ("key", key))
            inner = inside_inner_metric or key == "inner_metric"
            # A range-named object is a namespace, not a scalar range value.
            # Recurse into it so a child interval cannot be hidden by its parent key.
            if _is_range_key(child_path) and not isinstance(child, dict):
                if report_window_candidates is not None:
                    disposition, interval = _range_key_disposition(child_path, child)
                    if disposition == "interval":
                        assert interval is not None
                        if any(
                            _naive_datetime_near_boundary(item, holdout)
                            for item in (
                                child if isinstance(child, (list, tuple)) else [child]
                            )
                        ):
                            malformed.append(
                                f"{_path_key(child_path)} (naive datetime near hold-out boundary)"
                            )
                            legacy_disposition = "legacy_malformed"
                        else:
                            intervals.append((_path_key(child_path), interval))
                            legacy_disposition = "legacy_interval"
                    elif disposition == "unresolved":
                        _append_report_window_candidate(
                            report_window_candidates,
                            locator=_path_key(child_path),
                            value=child,
                        )
                        legacy_disposition = "legacy_report_candidate"
                    else:
                        legacy_disposition = "legacy_ignored"
                    _emit_finding(
                        findings,
                        path=child_path,
                        value=child,
                        disposition=legacy_disposition,
                        schema_scope=schema_scope,
                    )
                    _collect_ignored_descendants(
                        child,
                        path=child_path,
                        findings=findings,
                        schema_scope=schema_scope,
                    )
                    continue
                if isinstance(child, (list, tuple)) and len(child) == 2:
                    locator = _path_key(child_path)
                    if any(_naive_datetime_near_boundary(item, holdout) for item in child):
                        malformed.append(f"{locator} (naive datetime near hold-out boundary)")
                        legacy_disposition = "legacy_malformed"
                        _emit_finding(
                            findings,
                            path=child_path,
                            value=child,
                            disposition=legacy_disposition,
                            schema_scope=schema_scope,
                        )
                        _collect_ignored_descendants(
                            child,
                            path=child_path,
                            findings=findings,
                            schema_scope=schema_scope,
                        )
                        continue
                    lo, hi = map(_iso_date, child)
                    if lo is not None and hi is not None and lo <= hi:
                        intervals.append((_path_key(child_path), (lo, hi)))
                        legacy_disposition = "legacy_interval"
                    else:
                        malformed.append(locator)
                        legacy_disposition = "legacy_malformed"
                elif child is None:
                    malformed.append(_path_key(child_path))
                    legacy_disposition = "legacy_malformed"
                else:
                    malformed.append(_path_key(child_path))
                    legacy_disposition = "legacy_malformed"
                _emit_finding(
                    findings,
                    path=child_path,
                    value=child,
                    disposition=legacy_disposition,
                    schema_scope=schema_scope,
                )
                _collect_ignored_descendants(
                    child,
                    path=child_path,
                    findings=findings,
                    schema_scope=schema_scope,
                )
                continue
            _emit_finding(
                findings,
                path=child_path,
                value=child,
                disposition="legacy_ignored",
                schema_scope=schema_scope,
            )
            consume_point = inner or (
                consume_date_like_points and _is_date_like_key(child_path)
            )
            if consume_point and isinstance(child, str):
                if _naive_datetime_near_boundary(child, holdout):
                    malformed.append(
                        f"{_path_key(child_path)} (naive datetime near hold-out boundary)"
                    )
                    continue
                point = _iso_date(child)
                if point is not None:
                    intervals.append((_path_key(child_path), (point, point)))
                    continue
                if _is_date_like_key(child_path):
                    malformed.append(_path_key(child_path))
                    continue
            elif inner and _is_date_like_key(child_path):
                malformed.append(_path_key(child_path))
                continue
            child_intervals, child_malformed = _usage_windows(
                child,
                path=child_path,
                inside_inner_metric=inner,
                holdout=holdout,
                consume_date_like_points=consume_date_like_points,
                report_window_candidates=report_window_candidates,
                findings=findings,
                schema_scope=schema_scope,
            )
            intervals.extend(child_intervals)
            malformed.extend(child_malformed)
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            child_path = (*path, ("index", str(index)))
            _emit_finding(
                findings,
                path=child_path,
                value=child,
                disposition="legacy_ignored",
                schema_scope=schema_scope,
            )
            child_intervals, child_malformed = _usage_windows(
                child,
                path=child_path,
                inside_inner_metric=inside_inner_metric,
                holdout=holdout,
                consume_date_like_points=consume_date_like_points,
                report_window_candidates=report_window_candidates,
                findings=findings,
                schema_scope=schema_scope,
            )
            intervals.extend(child_intervals)
            malformed.extend(child_malformed)
    return intervals, malformed


def _text_range_fields(line: str) -> list[tuple[re.Match[str], str]]:
    """Return text fields accepted by the same key rule as structured metadata."""
    fields: list[tuple[re.Match[str], str]] = []
    for match in _TEXT_FIELD_TOKEN_RE.finditer(line):
        normalized = match.group("field").lower().replace("-", "_")
        if _is_range_key((("key", normalized),)):
            fields.append((match, normalized))
    return fields


def _parsed_text_interval(
    value: str,
    *,
    locator: str,
) -> tuple[tuple[str, tuple[date, date]] | None, str | None]:
    """Parse one field-local text cell without borrowing adjacent dates."""
    parsed = [
        candidate
        for match in _ISO_DATE_RE.finditer(value)
        if (candidate := _iso_date(match.group(1))) is not None
    ]
    if len(parsed) == 2 and parsed[0] <= parsed[1]:
        return (locator, (parsed[0], parsed[1])), None
    return None, locator


def _aware_rfc3339(value: Any) -> datetime | None:
    """Parse one timezone-aware RFC3339 timestamp without accepting date-only values."""
    if not isinstance(value, str) or _AWARE_RFC3339_RE.fullmatch(value) is None:
        return None
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _trial31_event_rows(text: str) -> list[tuple[int, dict[str, Any]]]:
    """Decode and validate the exact Trial 31 append-only event-log shape."""
    rows: list[tuple[int, dict[str, Any]]] = []
    for line_number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        row = _json_loads_strict(line)
        if not isinstance(row, dict):
            raise ValueError(f"line {line_number} is not an object")
        required = {
            "created_at",
            "details",
            "event_sha256",
            "previous_event_sha256",
            "schema",
            "state",
            "trial_count",
            "trial_id",
        }
        if not required <= set(row):
            raise ValueError(f"line {line_number} omits required event fields")
        if row.get("schema") != _TRIAL31_EVENT_SCHEMA:
            raise ValueError(f"line {line_number} has an unexpected event schema")
        if row.get("state") not in _TRIAL31_EVENT_STATES:
            raise ValueError(f"line {line_number} has an unexpected event state")
        if row.get("trial_count") != "30 -> 31" or row.get("trial_id") != "financial-dynamics-trial31":
            raise ValueError(f"line {line_number} has an unexpected trial identity")
        if _aware_rfc3339(row.get("created_at")) is None:
            raise ValueError(f"line {line_number} has an invalid created_at")
        if not isinstance(row.get("details"), dict):
            raise ValueError(f"line {line_number} details is not an object")
        event_sha = row.get("event_sha256")
        previous_sha = row.get("previous_event_sha256")
        if (
            not isinstance(event_sha, str)
            or _SHA256_RE.fullmatch(event_sha) is None
            or (
                previous_sha is not None
                and (
                    not isinstance(previous_sha, str)
                    or _SHA256_RE.fullmatch(previous_sha) is None
                )
            )
        ):
            raise ValueError(f"line {line_number} has an invalid hash-chain field")
        if row["state"] == "outcome_access_started":
            screen = row["details"].get("screen")
            if not isinstance(screen, dict) or set(screen) != {"start", "end"}:
                raise ValueError(f"line {line_number} has an invalid screen window")
        rows.append((line_number, row))
    if not rows:
        raise ValueError("closed JSONL report has no event rows")
    return rows


def _finite_number(value: str) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _csv_usage_windows(
    text: str,
    *,
    report_window_candidates: list[dict[str, Any]] | None = None,
    findings: list[RangeFinding] | None = None,
    schema_scope: str | None = None,
) -> tuple[list[tuple[str, tuple[date, date]]], list[str]] | None:
    """Bind CSV data cells to named window headers, or decline non-window CSV."""
    try:
        rows = list(csv.reader(io.StringIO(text)))
    except csv.Error:
        return None
    if not rows:
        return None
    closed_header = _CSV_INTERVAL_PAIR_SCHEMAS.get(schema_scope or "")
    if closed_header is not None:
        start_name, end_name = closed_header[1:3]
        pair_locator = f"{start_name}/{end_name}"
        if tuple(rows[0]) != closed_header:
            locator = f"line[1].{pair_locator}"
            value = {
                "headers": rows[0],
                "expected_headers": list(closed_header),
            }
            if report_window_candidates is not None:
                _append_report_window_candidate(
                    report_window_candidates,
                    locator=locator,
                    value=value,
                )
                disposition = "legacy_report_candidate"
            else:
                disposition = "legacy_malformed"
            _emit_finding(
                findings,
                path=(("line", "1"), ("pair", pair_locator), ("position", "header")),
                value=value,
                disposition=disposition,
                kind="unresolved",
                schema_scope=schema_scope,
            )
            return [], [locator] if report_window_candidates is None else []

        start_column, end_column = 1, 2
        intervals: list[tuple[str, tuple[date, date]]] = []
        malformed: list[str] = []
        data_rows = rows[1:] or [[]]
        for line_number, row in enumerate(data_rows, 2):
            locator = f"line[{line_number}].{pair_locator}"
            start_value = row[start_column] if start_column < len(row) else ""
            end_value = row[end_column] if end_column < len(row) else ""
            value = {
                "row": row,
                start_name: start_value,
                end_name: end_value,
            }
            start_at, end_at = _aware_rfc3339(start_value), _aware_rfc3339(end_value)
            row_valid = (
                len(row) == len(closed_header)
                and re.fullmatch(r"[0-9]{4}", row[0]) is not None
                and all(_finite_number(row[index]) for index in (3, 4, 5))
            )
            interval = (
                (start_at.date(), end_at.date())
                if row_valid
                and start_at is not None
                and end_at is not None
                and start_at <= end_at
                else None
            )
            if interval is not None:
                intervals.append((locator, interval))
                disposition = "legacy_interval"
            elif report_window_candidates is not None:
                _append_report_window_candidate(
                    report_window_candidates,
                    locator=locator,
                    value=value,
                )
                disposition = "legacy_report_candidate"
            else:
                malformed.append(locator)
                disposition = "legacy_malformed"
            _emit_finding(
                findings,
                path=(
                    ("line", str(line_number)),
                    ("pair", pair_locator),
                    ("position", f"{start_column}:{end_column}"),
                ),
                value=value,
                disposition=disposition,
                kind="interval" if interval is not None else "unresolved",
                interval=interval,
                schema_scope=schema_scope,
            )
        return intervals, malformed
    fields: list[tuple[int, str]] = []
    for index, header in enumerate(rows[0]):
        normalized = header.strip().lower().replace("-", "_")
        if _is_range_key((("key", normalized),)):
            fields.append((index, normalized))
    if not fields:
        return None
    intervals: list[tuple[str, tuple[date, date]]] = []
    malformed: list[str] = []
    if len(rows) == 1:
        for column, field in fields:
            locator = f"line[1].{field}"
            typed_path = (
                ("line", "1"),
                ("column", field),
                ("position", str(column)),
            )
            if report_window_candidates is not None:
                _append_report_window_candidate(
                    report_window_candidates,
                    locator=locator,
                    value="",
                )
                disposition = "legacy_report_candidate"
            else:
                malformed.append(locator)
                disposition = "legacy_malformed"
            _emit_finding(
                findings,
                path=typed_path,
                value="",
                disposition=disposition,
                schema_scope=schema_scope,
            )
        return intervals, malformed
    for line_number, row in enumerate(rows[1:], 2):
        for column, field in fields:
            locator = f"line[{line_number}].{field}"
            typed_path = (
                ("line", str(line_number)),
                ("column", field),
                ("position", str(column)),
            )
            cell = row[column] if column < len(row) else ""
            interval, bad = _parsed_text_interval(cell, locator=locator)
            if interval is not None:
                intervals.append(interval)
                disposition = "legacy_interval"
            if bad is not None:
                if report_window_candidates is not None:
                    _append_report_window_candidate(
                        report_window_candidates,
                        locator=bad,
                        value=cell,
                    )
                    disposition = "legacy_report_candidate"
                else:
                    malformed.append(bad)
                    disposition = "legacy_malformed"
            _emit_finding(
                findings,
                path=typed_path,
                value=cell,
                disposition=disposition,
                kind="interval" if interval is not None else None,
                interval=interval[1] if interval is not None else None,
                schema_scope=schema_scope,
            )
    return intervals, malformed


def _text_usage_windows(
    text: str,
    *,
    csv_mode: bool = False,
    report_window_candidates: list[dict[str, Any]] | None = None,
    findings: list[RangeFinding] | None = None,
    schema_scope: str | None = None,
) -> tuple[list[tuple[str, tuple[date, date]]], list[str]]:
    """Extract explicit decision-window metadata from non-JSON text artifacts."""
    if csv_mode:
        csv_result = _csv_usage_windows(
            text,
            report_window_candidates=report_window_candidates,
            findings=findings,
            schema_scope=schema_scope,
        )
        if csv_result is not None:
            return csv_result
    intervals: list[tuple[str, tuple[date, date]]] = []
    malformed: list[str] = []
    lines = text.splitlines()
    for line_number, line in enumerate(lines, 1):
        fields = _text_range_fields(line)
        for index, (field, field_name) in enumerate(fields):
            segment_end = fields[index + 1][0].start() if index + 1 < len(fields) else len(line)
            locator = f"line[{line_number}].{field_name}"
            typed_path = (
                ("line", str(line_number)),
                ("field", field_name),
                ("position", str(index)),
            )
            field_value = line[field.end():segment_end]
            # Support a field-local YAML block without borrowing dates from a
            # sibling key or later free-form prose.
            if not list(_ISO_DATE_RE.finditer(field_value)) and field_value.strip() in {"", ":"}:
                indent = len(line) - len(line.lstrip())
                continuation: list[str] = []
                for candidate in lines[line_number:]:
                    if not candidate.strip():
                        continue
                    candidate_indent = len(candidate) - len(candidate.lstrip())
                    if candidate_indent <= indent:
                        break
                    continuation.append(candidate)
                field_value = "\n".join(continuation)
            interval, bad = _parsed_text_interval(
                field_value,
                locator=locator,
            )
            if interval is not None:
                intervals.append(interval)
                disposition = "legacy_interval"
            if bad is not None:
                if report_window_candidates is not None:
                    _append_report_window_candidate(
                        report_window_candidates,
                        locator=bad,
                        value=line,
                    )
                    disposition = "legacy_report_candidate"
                else:
                    malformed.append(bad)
                    disposition = "legacy_malformed"
            _emit_finding(
                findings,
                path=typed_path,
                value=field_value,
                disposition=disposition,
                kind="interval" if interval is not None else None,
                interval=interval[1] if interval is not None else None,
                schema_scope=schema_scope,
            )
        if not fields:
            _emit_finding(
                findings,
                path=(("line", str(line_number)), ("text", "0")),
                value=line,
                disposition="legacy_ignored",
                schema_scope=schema_scope,
            )
    return intervals, malformed


def _record(
    locator: str,
    *,
    classification: str,
    violation_details: Iterable[dict[str, Any]] = (),
    unverifiable_details: Iterable[str] = (),
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    violations = list(violation_details)
    unverifiable = list(unverifiable_details)
    if violations:
        status = "violation"
    elif unverifiable:
        status = "unverifiable"
    else:
        status = "clean"
    return {
        "locator": locator,
        "status": status,
        "classification": classification,
        "violation_details": violations,
        "unverifiable_details": unverifiable,
        "evidence": evidence or {},
    }


def _face(name: str, files: list[str], records: list[dict[str, Any]]) -> dict[str, Any]:
    if not records:
        records = [
            _record(
                f"{name}/",
                classification="surface_without_observation",
                unverifiable_details=["scanner produced no explicit evidence-surface observation"],
            )
        ]
    violation_hits = [copy.deepcopy(row) for row in records if row["violation_details"]]
    unverifiable_hits = [copy.deepcopy(row) for row in records if row["unverifiable_details"]]
    clean_hits = [
        copy.deepcopy(row)
        for row in records
        if not row["violation_details"] and not row["unverifiable_details"]
    ]
    status = "clean"
    if unverifiable_hits:
        status = "unverifiable"
    if violation_hits:
        status = "violation"
    remediation: list[dict[str, str]] = []
    if violation_hits:
        remediation.append(
            {
                "severity": "blocking",
                "action": "Do not adjudicate T3 on this hold-out; preserve each overlap and seek a new ruling.",
            }
        )
    if unverifiable_hits:
        action = (
            "Resolve P16 in a separately authorised ledger change and recover historical ranges."
            if name == "trials"
            else "Restore readable, structured evidence before relying on this face."
        )
        remediation.append({"severity": "blocking", "action": action})
    if name == "trials":
        remediation.append(
            {
                "severity": "informational",
                "action": "Keep the previously viewed 2022-02-01~2023-12-31 segment as extended embargo.",
            }
        )
    return {
        "status": status,
        "files": files,
        "record_count": len(records),
        "counts_are_independent": True,
        "counts": {
            "violation": len(violation_hits),
            "unverifiable": len(unverifiable_hits),
            "clean": len(clean_hits),
            "mechanical_non_temporal": sum(
                row["classification"] == "mechanical_non_temporal"
                for row in records
            ),
            **(
                {
                    "mechanical_container": sum(
                        row["classification"] == "mechanical_container"
                        for row in records
                    )
                }
                if any(row["classification"] == "mechanical_container" for row in records)
                else {}
            ),
        },
        "violation_hits": violation_hits,
        "unverifiable_hits": unverifiable_hits,
        "clean_hits": clean_hits,
        "findings": violation_hits,
        "remediation": remediation,
    }


def _inventory_entry(repo_root: Path, path: Path, face: str) -> dict[str, Any]:
    relative = path.relative_to(repo_root).as_posix()
    try:
        sha256 = _sha256_file(path)
        error = None
    except OSError as exc:
        sha256 = None
        error = type(exc).__name__
    return {"path": relative, "face": face, "sha256": sha256, "error": error}


def _shape_first_unreconciled_record(
    face: str,
    findings: list[tuple[str, RangeFinding]],
    holdout: tuple[date, date],
    *,
    consumed_typed_locators: set[tuple[str, str]] | None = None,
) -> dict[str, Any] | None:
    """Expose every shape-first observation not consumed by a closed path."""
    additionally_consumed = consumed_typed_locators or set()
    unconsumed = [
        (path, finding)
        for path, finding in findings
        if finding.legacy_disposition == "legacy_ignored"
        and (path, finding.typed_locator) not in additionally_consumed
    ]
    if not unconsumed:
        return None
    overlapping = [
        (path, finding)
        for path, finding in unconsumed
        if finding.kind == "interval"
        and finding.interval is not None
        and _overlaps(finding.interval, holdout)
    ]
    return _record(
        f"{face}#shape_first_unreconciled",
        classification="shape_first_candidates_unreconciled",
        violation_details=[
            {
                "field": finding.display_locator,
                "recorded_range": [
                    finding.interval[0].isoformat(),
                    finding.interval[1].isoformat(),
                ],
                "overlap": [
                    max(finding.interval[0], holdout[0]).isoformat(),
                    min(finding.interval[1], holdout[1]).isoformat(),
                ],
            }
            for _, finding in overlapping
            if finding.interval is not None
        ],
        unverifiable_details=[
            f"{len(unconsumed)} shape-first range findings have no closed consumption path"
        ],
        evidence={
            "unreconciled_count": len(unconsumed),
            "overlapping_count": len(overlapping),
            "locators": sorted(
                (
                    {
                        "path": path,
                        "locator": finding.display_locator,
                        "typed_locator": finding.typed_locator,
                        "kind": finding.kind,
                    }
                    for path, finding in unconsumed
                ),
                key=lambda item: (
                    item["path"],
                    item["typed_locator"],
                    item["kind"],
                ),
            ),
        },
    )


def inventory_is_valid(entries: Any) -> bool:
    """Validate that a frozen inventory is complete enough to prove freshness."""
    if not isinstance(entries, list):
        return False
    seen: set[str] = set()
    for row in entries:
        if not isinstance(row, dict):
            return False
        path = row.get("path")
        if (
            not isinstance(path, str)
            or not path
            or path in seen
            or row.get("face") not in FACE_IDS - {"registry"}
            or row.get("error") is not None
            or not isinstance(row.get("sha256"), str)
            or not _SHA256_RE.fullmatch(row["sha256"])
        ):
            return False
        seen.add(path)
    return True


def _scan_trials(
    repo_root: Path,
    holdout: tuple[date, date],
    read_text: Callable[[Path], str],
    *,
    path: Path | None = None,
    logical_path: str = "runs/trials.jsonl",
) -> tuple[list[Path], list[dict[str, Any]]]:
    emit_identity = path is not None
    path = path or (repo_root / "runs" / "trials.jsonl")
    if not path.is_file():
        return [], [
            _record(
                "runs/trials.jsonl",
                classification="ledger_unavailable",
                unverifiable_details=["ledger file is missing"],
            )
        ]
    try:
        lines = read_text(path).splitlines()
    except (OSError, UnicodeError) as exc:
        return [path], [
            _record(
                "runs/trials.jsonl",
                classification="ledger_unreadable",
                unverifiable_details=[f"ledger read failed: {type(exc).__name__}"],
            )
        ]
    records: list[dict[str, Any]] = ([
        _record(
            f"{logical_path}#producer_identity",
            classification="producer_identity",
            evidence={
                "producer_identity": "identity_absent",
                "producer_identity_reason": "no_declaration",
                "verdict": "identity_absent",
                "reason": "no_declaration",
                "producer_identity_declarations": [],
                "identifier_rule": "family_token_is_not_range_evidence",
                "excluded_identifier_fields": [],
            },
        )
    ] if emit_identity else [])
    face_findings: list[tuple[str, RangeFinding]] = []
    for line_number, line in enumerate(lines, 1):
        locator = f"{logical_path}:{line_number}"
        try:
            row = _json_loads_strict(line)
        except DuplicateJSONKeyError as exc:
            records.append(
                _record(
                    locator,
                    classification="malformed_trial_row",
                    unverifiable_details=[str(exc)],
                )
            )
            continue
        except json.JSONDecodeError as exc:
            records.append(
                _record(
                    locator,
                    classification="malformed_trial_row",
                    unverifiable_details=[f"invalid JSON: {exc.msg}"],
                )
            )
            continue
        if not isinstance(row, dict):
            records.append(
                _record(
                    locator,
                    classification="malformed_trial_row",
                    unverifiable_details=["trial row is not an object"],
                )
            )
            continue
        row_findings: list[RangeFinding] = []
        intervals, malformed = _usage_windows(
            row,
            holdout=holdout,
            findings=row_findings,
        )
        face_findings.extend((locator, finding) for finding in row_findings)
        overlaps = [
            {
                "field": field,
                "recorded_range": [interval[0].isoformat(), interval[1].isoformat()],
                "overlap": [
                    max(interval[0], holdout[0]).isoformat(),
                    min(interval[1], holdout[1]).isoformat(),
                ],
            }
            for field, interval in intervals
            if _overlaps(interval, holdout)
        ]
        missing = [key for key in ("train_range", "select_range", "holdout_range") if row.get(key) is None]
        unverifiable = [f"missing required {key}" for key in missing]
        unverifiable.extend(f"malformed explicit range: {field}" for field in malformed if field not in missing)
        records.append(
            _record(
                locator,
                classification="trial_ledger_row",
                violation_details=overlaps,
                unverifiable_details=unverifiable,
                evidence={
                    "trial_id": row.get("trial_id"),
                    "status": row.get("status"),
                    "booked": row.get("booked"),
                    "ranges_checked": [field for field, _ in intervals],
                },
            )
        )
    unreconciled = _shape_first_unreconciled_record(
        "trials",
        face_findings,
        holdout,
    )
    if unreconciled is not None:
        records.append(unreconciled)
    return [path], records


def _report_date_candidates(
    value: Any,
    *,
    path: TypedPath = (),
) -> list[dict[str, Any]]:
    """Mechanically enumerate ISO-shaped tokens without inferring prose semantics."""
    candidates: list[dict[str, Any]] = []
    if isinstance(value, dict):
        for raw_key, child in value.items():
            candidates.extend(
                _report_date_candidates(child, path=(*path, ("key", str(raw_key))))
            )
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            candidates.extend(
                _report_date_candidates(child, path=(*path, ("index", str(index))))
            )
    elif isinstance(value, str):
        locator = _path_key(path)
        for match in _ISO_DATE_RE.finditer(value):
            token = match.group(1)
            candidates.append(
                {
                    "locator": locator,
                    "typed_path": path,
                    "token": token,
                    "parsed": _iso_date(token),
                }
            )
    return candidates


def _text_report_date_candidates(text: str) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for line_number, line in enumerate(text.splitlines(), 1):
        for match in _ISO_DATE_RE.finditer(line):
            token = match.group(1)
            candidates.append(
                {
                    "locator": f"line[{line_number}]",
                    "token": token,
                    "parsed": _iso_date(token),
                }
            )
    return candidates


def _identity_record_time(
    locator: str,
    payload: Any,
    file_meta: dict[str, Any],
) -> tuple[int | None, str, str]:
    """Choose a declared/recorded time without ever using it as positive identity proof."""
    if isinstance(payload, dict):
        freeze_info = payload.get("freeze_info")
        if isinstance(freeze_info, dict) and isinstance(freeze_info.get("created_at"), str):
            try:
                parsed = datetime.fromisoformat(
                    freeze_info["created_at"].replace("Z", "+00:00")
                )
                return int(parsed.timestamp()), "self_declared_in_file", "self_declared_time"
            except ValueError:
                pass
    for segment in locator.split("/"):
        if re.fullmatch(r"\d{8}T\d{6}Z", segment):
            parsed = datetime.strptime(segment, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
            return int(parsed.timestamp()), "run_id_directory", "self_declared_time"
    recorded = file_meta.get("recorded_mtime")
    if isinstance(recorded, (int, float)) and not isinstance(recorded, bool):
        return int(recorded), "export_recorded_mtime", "mutable_recorded_time"
    filesystem = file_meta.get("filesystem_mtime")
    if isinstance(filesystem, (int, float)) and not isinstance(filesystem, bool):
        return int(filesystem), "filesystem_mtime", "mutable_recorded_time"
    return None, "export_recorded_mtime", "mutable_recorded_time"


def _producer_identity_entry(
    entry: dict[str, Any],
    commit_index: dict[tuple[str, str], dict[str, Any]],
    record_time: int | None,
    time_source: str,
    contradiction_strength: str,
) -> dict[str, Any]:
    indexed = commit_index.get((entry["name"], entry["head_sha"]))
    if indexed is None:
        # The export loader owns this condition and rejects it before scanning.
        # Direct parser tests without an export remain conservatively absent.
        indexed = {"status": "unresolvable_external_repo"}
    result: dict[str, Any] = {
        "repo": entry["name"],
        "head_sha": entry["head_sha"],
        "dirty": entry["dirty"],
        "time_source": time_source,
    }
    if "committer_epoch" in indexed:
        result["index_status"] = "resolved"
    else:
        result["index_status"] = indexed.get("status")
    commit_time = indexed.get("committer_epoch")
    if (
        isinstance(commit_time, int)
        and record_time is not None
        and record_time < commit_time
    ):
        result.update(
            {
                "verdict": "identity_contradicted",
                "reason": "record_precedes_commit",
                "record_epoch": record_time,
                "committer_epoch": commit_time,
                "contradiction_strength": contradiction_strength,
            }
        )
    elif entry["dirty"]:
        result.update(
            {"verdict": "identity_absent", "reason": "working_tree_dirty"}
        )
    elif indexed.get("status") == "unresolvable_external_repo":
        result.update(
            {"verdict": "identity_absent", "reason": "commit_time_unavailable"}
        )
    else:
        result.update({"verdict": "identity_proven", "reason": None})
    return result


def _family_tokens_excluded_from_range_evidence(value: Any) -> list[str]:
    """Record that family/research identifiers are never accepted as range evidence."""
    excluded: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            if (
                str(key) in {"family_for_booking", "research_line"}
                and isinstance(child, str)
                and re.search(r"(?<!\d)20\d{2}-20\d{2}(?!\d)", child)
            ):
                excluded.append(str(key))
            excluded.extend(_family_tokens_excluded_from_range_evidence(child))
    elif isinstance(value, (list, tuple)):
        for child in value:
            excluded.extend(_family_tokens_excluded_from_range_evidence(child))
    return sorted(set(excluded))


def _producer_identity(
    locator: str,
    payload: Any,
    file_meta: dict[str, Any],
    commit_index: dict[tuple[str, str], dict[str, Any]],
) -> dict[str, Any]:
    """Aggregate exact producer declarations with fail-closed all-of semantics."""
    declarations: Any = None
    declaration_present = False
    if isinstance(payload, dict) and isinstance(payload.get("manifest"), dict):
        manifest = payload["manifest"]
        if "repos" in manifest:
            declaration_present = True
            declarations = manifest["repos"]
    common = {
        "excluded_identifier_fields": _family_tokens_excluded_from_range_evidence(payload),
        "identifier_rule": "family_token_is_not_range_evidence",
    }
    if not declaration_present:
        return {
            "verdict": "identity_absent",
            "reason": "no_declaration",
            "producer_identity_declarations": [],
            **common,
        }
    valid_declarations, declaration_invalid = _declarations_from_payload(payload)
    record_time, time_source, strength = _identity_record_time(locator, payload, file_meta)
    details = sorted(
        (
            _producer_identity_entry(
                item, commit_index, record_time, time_source, strength
            )
            for item in valid_declarations
        ),
        key=lambda item: (item["repo"], item["head_sha"]),
    )
    contradictions = [item for item in details if item["verdict"] == "identity_contradicted"]
    if declaration_invalid:
        verdict, reason = "identity_absent", "declaration_invalid"
    elif contradictions:
        verdict, reason = "identity_contradicted", "record_precedes_commit"
    elif all(item["verdict"] == "identity_proven" for item in details):
        verdict, reason = "identity_proven", None
    elif any(item["reason"] == "working_tree_dirty" for item in details):
        verdict, reason = "identity_absent", "working_tree_dirty"
    else:
        verdict, reason = "identity_absent", "commit_time_unavailable"
    return {
        "verdict": verdict,
        "reason": reason,
        "producer_identity_declarations": details,
        **common,
    }


def _structured_interval_fields(field: str) -> tuple[str, ...]:
    """Expand a paired-field locator into the JSON paths that supplied it."""
    if "/" not in field:
        return (field,)
    left, right = field.split("/", 1)
    parent = left.rsplit(".", 1)[0] if "." in left else ""
    return (left, f"{parent}.{right}" if parent else right)


def _report_candidate_consumed(
    candidate: dict[str, Any],
    intervals: list[tuple[str, tuple[date, date]]],
    *,
    structured: bool,
    report_window_locators: set[str] | None = None,
) -> bool:
    parsed = candidate["parsed"]
    if parsed is None:
        return False
    for locator in report_window_locators or set():
        if structured and (
            candidate["locator"] == locator
            or candidate["locator"].startswith(f"{locator}.")
        ):
            return True
        if not structured and locator.startswith(f"{candidate['locator']}."):
            return True
    for field, interval in intervals:
        if parsed not in interval:
            continue
        if structured:
            if any(
                candidate["locator"] == source
                or candidate["locator"].startswith(f"{source}.")
                for source in _structured_interval_fields(field)
            ):
                return True
        elif field.startswith(f"{candidate['locator']}."):
            return True
    return False


def _unconsumed_report_candidate_details(
    candidates: list[dict[str, Any]],
    intervals: list[tuple[str, tuple[date, date]]],
    holdout: tuple[date, date],
    *,
    structured: bool,
    report_window_locators: set[str] | None = None,
) -> tuple[list[str], list[dict[str, str]]]:
    """Return fail-closed details for lexical candidates no parser consumed."""
    unconsumed = [
        candidate
        for candidate in candidates
        if not _report_candidate_consumed(
            candidate,
            intervals,
            structured=structured,
            report_window_locators=report_window_locators,
        )
    ]
    details: list[str] = []
    evidence: list[dict[str, str]] = []
    for candidate in unconsumed:
        parsed = candidate["parsed"]
        if parsed is None:
            reason = "malformed ISO-shaped report date candidate"
        elif holdout[0] <= parsed <= holdout[1]:
            reason = "unconsumed report date candidate in candidate hold-out"
        else:
            continue
        details.append(f"{reason}: {candidate['locator']}={candidate['token']}")
        evidence.append(
            {
                "locator": candidate["locator"],
                "token": candidate["token"],
                "reason": reason,
            }
        )

    before = [candidate for candidate in unconsumed if candidate["parsed"] and candidate["parsed"] < holdout[0]]
    after = [candidate for candidate in unconsumed if candidate["parsed"] and candidate["parsed"] > holdout[1]]
    if before and after:
        details.append("unconsumed report dates form a cross-window interval candidate")
        evidence.append(
            {
                "locator": "file",
                "token": f"{before[0]['token']}..{after[0]['token']}",
                "reason": "unconsumed cross-window report date candidate",
            }
        )
    return details, evidence


def _scan_run_reports(
    repo_root: Path,
    holdout: tuple[date, date],
    read_text: Callable[[Path], str],
    *,
    paths: list[tuple[str, Path, dict[str, Any]]] | None = None,
    commit_index: dict[tuple[str, str], dict[str, Any]] | None = None,
) -> tuple[list[Path], list[dict[str, Any]], list[dict[str, Any]]]:
    runs_root = repo_root / "runs"
    records: list[dict[str, Any]] = []
    classified_candidates: list[dict[str, Any]] = []
    face_findings: list[tuple[str, RangeFinding]] = []
    emit_identity = commit_index is not None
    if paths is None and (not runs_root.exists() or not runs_root.is_dir()):
        return (
            [],
            [
                _record(
                    "runs/",
                    classification="report_surface_unavailable",
                    unverifiable_details=[
                        "required runs/ evidence root is missing or is not a directory"
                    ],
                )
            ],
            [],
        )
    try:
        physical_paths = _paths_for_face(repo_root, "reports") if paths is None else []
    except OSError as exc:
        return (
            [],
            [
                _record(
                    "runs/",
                    classification="report_surface_unavailable",
                    unverifiable_details=[f"runs enumeration failed: {type(exc).__name__}"],
                )
            ],
            [],
        )
    source_entries = paths if paths is not None else [
        (
            path.relative_to(repo_root).as_posix(),
            path,
            {"filesystem_mtime": path.stat().st_mtime},
        )
        for path in physical_paths
    ]
    if not source_entries:
        records.append(
            _record(
                "runs/",
                classification="report_surface_enumerated",
                evidence={"rationale": "runs/ was enumerated successfully and has no report files"},
            )
        )
    returned_paths: list[Path] = []
    for locator, path, file_meta in source_entries:
        returned_paths.append(path)
        try:
            text = read_text(path)
        except UnicodeError:
            try:
                file_sha256 = _sha256_file(path)
            except OSError as exc:
                records.append(
                    _record(
                        locator,
                        classification="report_unreadable",
                        unverifiable_details=[f"report hash failed: {type(exc).__name__}"],
                    )
                )
                continue
            candidate = {
                "candidate_type": "binary_asset",
                "path": locator,
                "file_sha256": file_sha256,
            }
            candidate["_key"] = _classification_key(candidate)
            classified_candidates.append(candidate)
            identity = _producer_identity(locator, None, file_meta, commit_index or {})
            if emit_identity:
                records.append(
                    _record(
                        f"{locator}#producer_identity",
                        classification="producer_identity",
                        evidence={
                            "producer_identity": identity["verdict"],
                            "producer_identity_reason": identity["reason"],
                            **identity,
                        },
                    )
                )
            continue
        except OSError as exc:
            records.append(
                _record(
                    locator,
                    classification="report_unreadable",
                    unverifiable_details=[f"report parse failed: {type(exc).__name__}"],
                )
            )
            continue
        structured_jsonl = locator in _STRUCTURED_JSONL_REPORT_SCOPES
        jsonl_rows: list[tuple[int, dict[str, Any]]] | None = None
        structured = path.suffix.lower() == ".json" or structured_jsonl
        if structured:
            try:
                if structured_jsonl:
                    jsonl_rows = _trial31_event_rows(text)
                    payload = {"events": [row for _, row in jsonl_rows]}
                else:
                    payload = _json_loads_strict(text)
            except DuplicateJSONKeyError as exc:
                records.append(
                    _record(
                        locator,
                        classification="report_duplicate_json_key",
                        unverifiable_details=[str(exc)],
                    )
                )
                continue
            except json.JSONDecodeError as exc:
                records.append(
                    _record(
                        locator,
                        classification="report_unreadable",
                        unverifiable_details=[f"report parse failed: {type(exc).__name__}"],
                    )
                )
                continue
            except ValueError as exc:
                records.append(
                    _record(
                        locator,
                        classification="report_unreadable",
                        unverifiable_details=[f"report parse failed: {exc}"],
                    )
                )
                continue
        else:
            payload = text
        identity = _producer_identity(locator, payload, file_meta, commit_index or {})
        if emit_identity:
            records.append(
                _record(
                    f"{locator}#producer_identity",
                    classification="producer_identity",
                    evidence={
                        "producer_identity": identity["verdict"],
                        "producer_identity_reason": identity["reason"],
                        **identity,
                    },
                )
            )
        raw_report_candidates: list[dict[str, Any]] = []
        report_findings: list[RangeFinding] = []
        try:
            if jsonl_rows is not None:
                intervals = []
                malformed = []
                for line_number, row in jsonl_rows:
                    row_intervals, row_malformed = _usage_windows(
                        row,
                        path=(("line", str(line_number)),),
                        holdout=holdout,
                        consume_date_like_points=True,
                        report_window_candidates=raw_report_candidates,
                        findings=report_findings,
                        schema_scope=locator,
                    )
                    intervals.extend(row_intervals)
                    malformed.extend(row_malformed)
            elif structured:
                intervals, malformed = _usage_windows(
                    payload,
                    holdout=holdout,
                    consume_date_like_points=True,
                    report_window_candidates=raw_report_candidates,
                    findings=report_findings,
                    schema_scope=locator,
                )
            else:
                intervals, malformed = _text_usage_windows(
                    text,
                    csv_mode=path.suffix.lower() == ".csv",
                    report_window_candidates=raw_report_candidates,
                    findings=report_findings,
                    schema_scope=locator,
                )
        except RangeFindingIdentityError as exc:
            records.append(
                _record(
                    locator,
                    classification="range_finding_identity_collision",
                    unverifiable_details=[str(exc)],
                )
            )
            continue
        face_findings.extend((locator, finding) for finding in report_findings)
        for raw_candidate in raw_report_candidates:
            raw_value = raw_candidate["value"]
            digest = (
                hashlib.sha256(
                    json.dumps(
                        raw_value,
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    ).encode("utf-8")
                ).hexdigest()
                if structured
                else hashlib.sha256(str(raw_value).encode("utf-8")).hexdigest()
            )
            candidate = {
                "candidate_type": "report_window",
                "path": locator,
                "locator": raw_candidate["locator"],
                "digest": digest,
                "value": copy.deepcopy(raw_value),
            }
            if emit_identity:
                candidate.update(
                    {
                        "producer_identity": identity["verdict"],
                        "producer_identity_reason": identity["reason"],
                        "producer_identity_evidence": copy.deepcopy(identity),
                        "identity_binding_required": True,
                    }
                )
            candidate["_key"] = _classification_key(candidate)
            classified_candidates.append(candidate)
        if jsonl_rows is not None:
            candidates = [
                candidate
                for line_number, row in jsonl_rows
                for candidate in _report_date_candidates(
                    row,
                    path=(("line", str(line_number)),),
                )
            ]
        elif structured:
            candidates = _report_date_candidates(payload)
        else:
            candidates = _text_report_date_candidates(text)
        candidate_details, candidate_evidence = _unconsumed_report_candidate_details(
            candidates,
            intervals,
            holdout,
            structured=structured,
            report_window_locators={
                candidate["locator"] for candidate in raw_report_candidates
            },
        )
        overlaps = [
            {
                "field": field,
                "recorded_range": [interval[0].isoformat(), interval[1].isoformat()],
                "overlap": [
                    max(interval[0], holdout[0]).isoformat(),
                    min(interval[1], holdout[1]).isoformat(),
                ],
            }
            for field, interval in intervals
            if _overlaps(interval, holdout)
        ]
        records.append(
            _record(
                locator,
                classification=(
                    "run_report_metadata"
                    if structured
                    else "run_report_text_metadata"
                ),
                violation_details=overlaps,
                unverifiable_details=(
                    [f"malformed explicit range: {field}" for field in malformed]
                    + candidate_details
                ),
                evidence={
                    "ranges_checked": [field for field, _ in intervals],
                    "date_candidate_count": len(candidates),
                    "unconsumed_date_candidates": candidate_evidence,
                },
            )
        )
        mechanical_locators: set[str] = set()
        container_locators: set[str] = set()
        for finding in report_findings:
            if finding.kind not in {"mechanical_non_temporal", "mechanical_container"}:
                continue
            match = finding.schema_match
            assert match is not None and match.valid
            classification = finding.kind
            records.append(
                _record(
                    f"{locator}:{finding.display_locator}",
                    classification=classification,
                    evidence={
                        "path": locator,
                        "typed_locator": finding.typed_locator,
                        "locator": finding.display_locator,
                        "digest": _canonical_value_sha256(finding.value),
                        "schema_rule": match.rule_id,
                        "schema_basis": match.basis,
                        "schema_scope": _scope_pattern_text(match.scope_pattern),
                        "schema_typed_path": _typed_locator(match.typed_path_pattern),
                    },
                )
            )
            (mechanical_locators if classification == "mechanical_non_temporal" else container_locators).add(
                finding.typed_locator
            )
        consumed = {
            (locator, finding.typed_locator)
            for finding in report_findings
            if finding.legacy_disposition != "legacy_ignored"
            or finding.typed_locator in mechanical_locators
            or finding.typed_locator in container_locators
        }
        if mechanical_locators & container_locators:
            raise AssertionError("report finding occupied more than one reconciliation disposition")
        # Preserve the exact-set join independently from the legacy parser.
        for key in consumed:
            if key not in {(item[0], item[1].typed_locator) for item in face_findings}:
                raise AssertionError("consumed report finding was not mechanically observed")
        for index, (finding_locator, finding) in enumerate(face_findings):
            if finding_locator == locator and (locator, finding.typed_locator) in consumed:
                face_findings[index] = (
                    finding_locator,
                    RangeFinding(
                        typed_path=finding.typed_path,
                        typed_locator=finding.typed_locator,
                        display_locator=finding.display_locator,
                        kind=finding.kind,
                        interval=finding.interval,
                        value=finding.value,
                        legacy_disposition=(
                            finding.legacy_disposition
                            if finding.legacy_disposition != "legacy_ignored"
                            else "legacy_report_candidate"
                        ),
                        schema_match=finding.schema_match,
                    ),
                )
    unreconciled = _shape_first_unreconciled_record(
        "reports",
        face_findings,
        holdout,
    )
    if unreconciled is not None:
        records.append(unreconciled)
    return returned_paths, records, classified_candidates


def _scan_reports_from_export(
    repo_root: Path,
    holdout: tuple[date, date],
    read_text: Callable[[Path], str],
    export: dict[str, Any],
) -> tuple[list[str], list[dict[str, Any]], list[dict[str, Any]]]:
    """Rebuild reports once per logical source from copies or bound derivations."""
    logical_paths: list[str] = []
    records: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    commit_index = export["_commit_index"]
    for logical, row in sorted(export["_sources"].items()):
        if row["face"] != "reports":
            continue
        logical_paths.append(logical)
        if row["storage"] == "copy":
            _, source_records, source_candidates = _scan_run_reports(
                repo_root,
                holdout,
                read_text,
                paths=[
                    (
                        logical,
                        row["physical_path"],
                        {"recorded_mtime": row["recorded_mtime"]},
                    )
                ],
                commit_index=commit_index,
            )
        else:
            source_records = copy.deepcopy(row["derived"]["records"])
            source_candidates = copy.deepcopy(row["derived"]["candidates"])
            for candidate in source_candidates:
                candidate["_key"] = _classification_key(candidate)
        records.extend(source_records)
        candidates.extend(source_candidates)
    return logical_paths, records, candidates


def derive_report_source(
    repo_root: Path,
    logical: str,
    physical: Path,
    holdout: tuple[date, date],
    *,
    recorded_mtime: float,
    commit_index: dict[tuple[str, str], dict[str, Any]],
) -> dict[str, Any]:
    """Create the complete hash-bound contribution for one non-copied source."""
    _, records, candidates = _scan_run_reports(
        repo_root,
        holdout,
        _read_utf8,
        paths=[(logical, physical, {"recorded_mtime": recorded_mtime})],
        commit_index=commit_index,
    )
    try:
        text = physical.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        tokens: list[str] = []
    else:
        tokens = _ISO_DATE_RE.findall(text)
    histogram = dict(sorted(Counter(tokens).items()))
    return {
        "records": copy.deepcopy(records),
        "candidates": [
            {key: copy.deepcopy(value) for key, value in candidate.items() if key != "_key"}
            for candidate in candidates
        ],
        "date_token_histogram": histogram,
        "date_candidate_count": len(tokens),
    }


def _run_evidence_consistent_with_live(
    repo_root: Path,
    export: dict[str, Any],
    holdout: tuple[date, date],
) -> bool:
    runs_root = repo_root / "runs"
    if not runs_root.exists():
        return True
    if not runs_root.is_dir() or runs_root.is_symlink():
        return False
    live: dict[str, Path] = {}
    for path in runs_root.rglob("*"):
        if path.is_dir() and not path.is_symlink():
            continue
        if not _ordinary_file_without_symlinks(path, runs_root):
            return False
        logical = path.relative_to(repo_root).as_posix()
        if not _valid_run_logical_path(logical) or logical in live:
            return False
        live[logical] = path
    sources = export["_sources"]
    if set(live) != set(sources):
        return False
    for logical, path in live.items():
        row = sources[logical]
        if _sha256_file(path) != row["sha256"] or path.stat().st_size != row["size"]:
            return False
        if row["storage"] == "copy":
            if _sha256_file(row["physical_path"]) != row["sha256"]:
                return False
        else:
            derived = derive_report_source(
                repo_root,
                logical,
                path,
                holdout,
                recorded_mtime=row["recorded_mtime"],
                commit_index=export["_commit_index"],
            )
            if derived != row["derived"]:
                return False
    return True


def _classification_key(row: dict[str, Any]) -> tuple[Any, ...] | None:
    candidate_type = row.get("candidate_type")
    path = row.get("path")
    if candidate_type == "in_range_token":
        return (candidate_type, path, row.get("line_no"), row.get("line_sha256"))
    if candidate_type in {"spanning_candidate", "binary_asset"}:
        return (candidate_type, path, row.get("file_sha256"))
    if candidate_type == "report_window":
        return (
            candidate_type,
            path,
            row.get("locator"),
            row.get("digest"),
        )
    if candidate_type in {"artifact_window", "artifact_unresolved_range"}:
        return (
            candidate_type,
            path,
            row.get("typed_locator"),
            row.get("digest"),
            row.get("file_sha256"),
        )
    return None


def _half_open_window(line: str, holdout: tuple[date, date]) -> dict[str, Any] | None:
    """Derive effective bar coverage for a literal two-date load window."""
    parsed = [_iso_date(match.group(1)) for match in _ISO_DATE_RE.finditer(line)]
    dates = [value for value in parsed if value is not None]
    if len(dates) != 2 or dates[0] >= dates[1]:
        return None
    lower, exclusive_upper = dates
    actual_last = exclusive_upper - timedelta(days=1)
    overlap_start = max(lower, holdout[0])
    overlap_end = min(actual_last, holdout[1])
    overlap = (
        [overlap_start.isoformat(), overlap_end.isoformat()]
        if overlap_start <= overlap_end
        else None
    )
    return {
        "declared": [lower.isoformat(), exclusive_upper.isoformat()],
        "semantics": "half-open [lo, hi)",
        "actual_last_date": actual_last.isoformat(),
        "holdout_overlap": overlap,
    }


def _candidate_record(
    candidate: dict[str, Any],
    row: dict[str, Any],
    holdout: tuple[date, date],
) -> dict[str, Any]:
    """Convert one explicitly reviewed candidate into a face record."""
    candidate_type = candidate["candidate_type"]
    category = row["category"]
    verdict = row["verdict"]
    evidence = {key: copy.deepcopy(value) for key, value in candidate.items() if key != "_key"}
    evidence.update({"category": category, "verdict": verdict, "reason": row["reason"]})
    evidence_fields = {
        "cross_market_ruling_exempt": {
            "batch_id",
            "market_exchange",
            "market_pairs_sha256",
            "market_pairs_count",
            "required_market_data",
            "evaluated_through",
            "evidence_ref",
            "ruling_path",
            "ruling_sha256",
            "overturn_conditions_sha256",
            "selection_use_attestation",
            "selection_use_basis",
        },
        "data_availability": {"producer", "decision_window_ref"},
        "non_temporal_value_type": {"value_type", "namespace", "value_semantics"},
        "free_structure_non_temporality_unverifiable": {"value_semantics"},
        "document_authoring_date": {"text_date_tokens", "value_semantics"},
        "unverifiable": set(),
        "holdout_data_consumed": {"evidence_ref"},
    }
    for key in evidence_fields.get(category, set()):
        if key in row:
            evidence[key] = copy.deepcopy(row[key])
    if category == "free_structure_non_temporality_unverifiable":
        evidence["reason_code"] = _FREE_STRUCTURE_REASON_CODE
    window = (
        _half_open_window(str(candidate.get("line", "")), holdout)
        if candidate_type == "in_range_token"
        else None
    )
    if window is not None:
        evidence["window"] = window
    locator = candidate["path"]
    if candidate_type == "in_range_token":
        locator += f":{candidate['line_no']}"
    elif candidate_type == "report_window":
        locator += f":{candidate['locator']}"
    elif candidate_type in {"artifact_window", "artifact_unresolved_range"}:
        locator += f":{candidate['locator']}"
    violation_details = [copy.deepcopy(evidence)] if verdict == "violation" else []
    unverifiable_details = [row["reason"]] if verdict == "unverifiable" else []
    if candidate_type == "artifact_unresolved_range" and category in {
        "non_temporal_value_type",
        "free_structure_non_temporality_unverifiable",
        "document_authoring_date",
    }:
        binding_error = _candidate_classification_error(candidate, row)
        if binding_error is not None:
            unverifiable_details = [binding_error]
    if (
        candidate_type in {"artifact_window", "artifact_unresolved_range"}
        and category == "cross_market_ruling_exempt"
    ):
        identity = candidate.get("row_identity")
        identity_fields = (
            "batch_id",
            "market_exchange",
            "market_pairs_sha256",
            "market_pairs_count",
            "required_market_data",
        )
        if not isinstance(identity, dict) or any(
            row.get(name) != identity.get(name) for name in identity_fields
        ):
            unverifiable_details = [
                "cross_market_ruling_exempt identity does not match the exported row"
            ]
    if category == "data_load_window" and (window is None or window["holdout_overlap"] is None):
        violation_details = []
        unverifiable_details = ["data_load_window classification lacks a mechanically overlapping window"]
    if category == "boundary_touch_excluded" and (
        window is None or window["holdout_overlap"] is not None
    ):
        unverifiable_details = ["boundary_touch_excluded classification does not match half-open coverage"]
    return _record(
        locator,
        classification=category,
        violation_details=violation_details,
        unverifiable_details=unverifiable_details,
        evidence=evidence,
    )


def _decoded_typed_locator(value: Any) -> TypedPath | None:
    if not isinstance(value, str):
        return None
    try:
        decoded = _json_loads_strict(value)
    except (json.JSONDecodeError, DuplicateJSONKeyError):
        return None
    if not (
        isinstance(decoded, list)
        and all(
            isinstance(segment, list)
            and len(segment) == 2
            and all(isinstance(item, str) for item in segment)
            and segment[0] in PATH_SEGMENT_KINDS
            for segment in decoded
        )
        and json.dumps(decoded, ensure_ascii=False, separators=(",", ":")) == value
    ):
        return None
    return tuple((segment[0], segment[1]) for segment in decoded)


def _validated_typed_locator(value: Any) -> bool:
    return _decoded_typed_locator(value) is not None


def _closed_non_temporal_schema(
    candidate: dict[str, Any],
) -> tuple[str, str | None] | None:
    """Resolve the machine-owned type for one exact artifact and typed path."""
    path_schema = _NON_TEMPORAL_TYPED_PATH_SCHEMAS.get(candidate.get("path"))
    typed_path = _decoded_typed_locator(candidate.get("typed_locator"))
    if path_schema is None or typed_path is None:
        return None
    return _schema_value_for_path(typed_path, path_schema)


def _is_nonempty_unique_list(value: Any, item_type: type[Any]) -> bool:
    if not isinstance(value, list) or not value:
        return False
    if not all(isinstance(item, item_type) for item in value):
        return False
    return len(value) == len(set(value))


def _matches_namespaced_identifier_list(value: Any, namespace: str | None) -> bool:
    allowed_values = _NON_TEMPORAL_IDENTIFIER_NAMESPACES.get(namespace or "")
    return bool(
        allowed_values is not None
        and _is_nonempty_unique_list(value, str)
        and all(
            _NON_TEMPORAL_IDENTIFIER_RE.fullmatch(item) and item in allowed_values
            for item in value
        )
    )


def _matches_relative_asset_path_list(value: Any) -> bool:
    if not _is_nonempty_unique_list(value, str):
        return False
    for item in value:
        if (
            not item
            or item.startswith("/")
            or "\\" in item
            or any(segment in {"", ".", ".."} for segment in item.split("/"))
            or PurePosixPath(item).suffix not in _NON_TEMPORAL_ASSET_EXTENSIONS
        ):
            return False
    return True


def _matches_duration_token_list(value: Any) -> bool:
    if not _is_nonempty_unique_list(value, str):
        return False
    for item in value:
        match = _DURATION_TOKEN_RE.fullmatch(item)
        if match is None:
            return False
        minutes = int(match.group("amount")) * _DURATION_MINUTES[match.group("unit")]
        if not 1 <= minutes <= _MAX_DURATION_MINUTES:
            return False
    return True


def _matches_bounded_integer_grid_list(value: Any) -> bool:
    return bool(
        isinstance(value, list)
        and value
        and all(_is_bounded_int(item) for item in value)
        and len(value) == len(set(value))
    )


def _value_matches_closed_non_temporal_type(
    value: Any,
    value_type: str,
    namespace: str | None,
) -> bool:
    if value_type == "namespaced_identifier_list":
        return _matches_namespaced_identifier_list(value, namespace)
    if value_type == "relative_asset_path_list":
        return _matches_relative_asset_path_list(value)
    if value_type == "duration_token_list":
        return _matches_duration_token_list(value)
    if value_type == "bounded_integer_grid_list":
        return _matches_bounded_integer_grid_list(value)
    return False


def _is_nested_free_structure(value: Any) -> bool:
    if isinstance(value, dict):
        return any(isinstance(item, (dict, list)) for item in value.values())
    if isinstance(value, list):
        return any(isinstance(item, (dict, list)) for item in value)
    return False


def _non_temporal_row_shape_error(row: dict[str, Any]) -> str | None:
    """Validate the signer-controlled half of the discriminated union."""
    common_keys = {
        "candidate_type",
        "path",
        "typed_locator",
        "digest",
        "file_sha256",
        "category",
        "verdict",
        "reason",
        "value_semantics",
    }
    value_type = row.get("value_type")
    if value_type not in _NON_TEMPORAL_VALUE_TYPES:
        return "non_temporal_value_type value_type is outside the closed vocabulary"
    expected_keys = common_keys | {"value_type"}
    if value_type == "namespaced_identifier_list":
        expected_keys.add("namespace")
        if row.get("namespace") not in _NON_TEMPORAL_IDENTIFIER_NAMESPACES:
            return "non_temporal_value_type namespace is outside the closed vocabulary"
    if set(row) != expected_keys:
        return "non_temporal_value_type row keys do not match the closed discriminated union"
    return None


def _free_structure_row_shape_error(row: dict[str, Any]) -> str | None:
    expected_keys = {
        "candidate_type",
        "path",
        "typed_locator",
        "digest",
        "file_sha256",
        "category",
        "verdict",
        "reason",
        "value_semantics",
    }
    if set(row) != expected_keys:
        return (
            "free_structure_non_temporality_unverifiable row keys do not match the closed schema"
        )
    return None


def _validated_ruling(row: dict[str, Any], repo_root: Path) -> str | None:
    ruling_path = row.get("ruling_path")
    if ruling_path not in APPROVED_RULING_PATHS:
        return "cross-market ruling path is not approved"
    path = repo_root / ruling_path
    if path.is_symlink():
        return "cross-market ruling path must not be a symlink"
    resolved_root = repo_root.resolve()
    try:
        resolved = path.resolve(strict=True)
        resolved.relative_to(resolved_root)
    except (OSError, ValueError):
        return "cross-market ruling path escapes the repository or is missing"
    if not resolved.is_file() or row.get("ruling_sha256") != _sha256_file(resolved):
        return "cross-market ruling sha256 does not match the approved file"
    return None


def _selection_use_basis_is_valid(value: Any) -> bool:
    """Validate the closed attestation; require prose without scoring its content."""
    if not isinstance(value, dict) or set(value) != _SELECTION_USE_BASIS_KEYS:
        return False
    if any(value.get(name) is not False for name in _SELECTION_USE_FALSE_FIELDS):
        return False
    surfaces = value.get("surfaces_checked")
    if (
        not isinstance(surfaces, list)
        or len(surfaces) != len(_SELECTION_USE_SURFACES)
        or not all(isinstance(item, str) for item in surfaces)
        or set(surfaces) != _SELECTION_USE_SURFACES
    ):
        return False
    narrative = value.get("narrative")
    return isinstance(narrative, str) and bool(narrative.strip())


def _validated_classification_row(
    row: Any,
    *,
    repo_root: Path,
) -> tuple[tuple[Any, ...] | None, str | None]:
    if not isinstance(row, dict):
        return None, "classification row is not an object"
    key = _classification_key(row)
    reason = row.get("reason")
    category = row.get("category")
    verdict = row.get("verdict")
    if key is None or not isinstance(row.get("path"), str) or not row["path"]:
        return None, "classification candidate key is invalid"
    if not isinstance(reason, str) or not reason.strip():
        return None, "classification reason is required"
    candidate_type = row["candidate_type"]
    vocabularies = {
        "in_range_token": NOTE_CATEGORY_VERDICTS,
        "spanning_candidate": SPANNING_CATEGORY_VERDICTS,
        "binary_asset": BINARY_CATEGORY_VERDICTS,
        "report_window": REPORT_WINDOW_CATEGORY_VERDICTS,
        "artifact_window": ARTIFACT_WINDOW_CATEGORY_VERDICTS,
        "artifact_unresolved_range": ARTIFACT_UNRESOLVED_CATEGORY_VERDICTS,
    }
    vocabulary = vocabularies.get(candidate_type)
    if vocabulary is None:
        return None, "classification candidate type is unsupported"
    if category not in vocabulary or vocabulary[category] != verdict:
        return None, "classification category/verdict is outside the closed vocabulary"
    digest_field = (
        "line_sha256"
        if candidate_type == "in_range_token"
        else "digest"
        if candidate_type in {
            "report_window",
            "artifact_window",
            "artifact_unresolved_range",
        }
        else "file_sha256"
    )
    if not isinstance(row.get(digest_field), str) or not _SHA256_RE.fullmatch(row[digest_field]):
        return None, f"classification {digest_field} is invalid"
    if candidate_type == "in_range_token" and (
        not isinstance(row.get("line_no"), int) or row["line_no"] < 1
    ):
        return None, "classification line_no is invalid"
    if candidate_type == "report_window" and (
        not isinstance(row.get("locator"), str) or not row["locator"]
    ):
        return None, "classification report locator is invalid"
    if (
        candidate_type == "report_window"
        and "producer_identity" in row
        and row.get("producer_identity") not in PRODUCER_IDENTITY_VERDICTS
    ):
        return None, "classification producer_identity is outside the closed vocabulary"
    if candidate_type in {"artifact_window", "artifact_unresolved_range"}:
        if not _validated_typed_locator(row.get("typed_locator")):
            return None, "classification typed_locator is invalid"
        if (
            not isinstance(row.get("file_sha256"), str)
            or not _SHA256_RE.fullmatch(row["file_sha256"])
        ):
            return None, "classification file_sha256 is invalid"
    if (
        candidate_type == "binary_asset"
        and str(row["path"]).lower().endswith((".gz", ".bz2", ".xz"))
        and category == "binary_asset"
    ):
        return None, "compressed text-like assets cannot be classified clean by container type"
    if category == "cross_market_ruling_exempt":
        required_identity = {
            "batch_id": str,
            "market_exchange": str,
            "market_pairs_sha256": str,
            "market_pairs_count": int,
            "required_market_data": list,
        }
        if any(not isinstance(row.get(name), kind) for name, kind in required_identity.items()):
            return None, "cross-market identity binding is incomplete"
        if not _SHA256_RE.fullmatch(row["market_pairs_sha256"]):
            return None, "cross-market pairs sha256 is invalid"
        if row.get("selection_use_attestation") != _SELECTION_USE_ATTESTATION:
            return None, "cross-market selection-use attestation is invalid"
        basis = row.get("selection_use_basis")
        if not _selection_use_basis_is_valid(basis):
            return None, "cross-market selection-use basis schema is invalid"
        if row.get("overturn_conditions_sha256") != _OVERTURN_CONDITIONS_SHA256:
            return None, "cross-market overturn conditions binding is invalid"
        ruling_error = _validated_ruling(row, repo_root)
        if ruling_error is not None:
            return None, ruling_error
        if not all(
            isinstance(row.get(name), str) and row[name].strip()
            for name in ("evaluated_through", "evidence_ref")
        ):
            return None, "cross-market evaluation evidence is incomplete"
    required_evidence = {
        "data_availability": ("producer", "decision_window_ref"),
        "non_temporal_value_type": ("value_semantics",),
        "free_structure_non_temporality_unverifiable": ("value_semantics",),
        "document_authoring_date": ("value_semantics",),
        "holdout_data_consumed": ("evidence_ref",),
    }
    if candidate_type in {
        "artifact_window",
        "artifact_unresolved_range",
    } and any(
        not isinstance(row.get(name), str) or not row[name].strip()
        for name in required_evidence.get(category, ())
    ):
        return None, f"{category} evidence is incomplete"
    if category == "non_temporal_value_type":
        shape_error = _non_temporal_row_shape_error(row)
        if shape_error is not None:
            return None, shape_error
    if category == "free_structure_non_temporality_unverifiable":
        shape_error = _free_structure_row_shape_error(row)
        if shape_error is not None:
            return None, shape_error
    if (
        candidate_type == "artifact_unresolved_range"
        and category == "document_authoring_date"
        and not (
            isinstance(row.get("text_date_tokens"), list)
            and bool(row["text_date_tokens"])
            and all(
                isinstance(item, str) and _iso_date(item) is not None
                for item in row["text_date_tokens"]
            )
        )
    ):
        return None, "document authoring date tokens are invalid"
    return key, None


def _candidate_classification_error(
    candidate: dict[str, Any],
    row: dict[str, Any],
) -> str | None:
    """Validate category rules that require the discovered candidate value."""
    candidate_type = candidate.get("candidate_type")
    category = row.get("category")
    if candidate_type == "report_window":
        if candidate.get("identity_binding_required") and row.get("producer_identity") != candidate.get("producer_identity"):
            return "report_window producer_identity does not match mechanical identity"
        if (
            row.get("verdict") == "clean"
            and candidate.get("producer_identity") != "identity_proven"
        ):
            return "clean report_window requires identity_proven"
        return None
    unresolved_only_categories = (
        ARTIFACT_UNRESOLVED_CATEGORY_VERDICTS.keys() - ARTIFACT_WINDOW_CATEGORY_VERDICTS.keys()
    )
    if candidate_type == "artifact_window" and category in unresolved_only_categories:
        return "artifact_window interval candidate cannot use unresolved classification vocabulary"
    if candidate_type != "artifact_unresolved_range":
        return None
    value = candidate.get("value")
    if category == "non_temporal_value_type":
        if candidate.get("kind") != "unresolved":
            return (
                "non_temporal_value_type requires an unresolved candidate"
            )
        closed_schema = _closed_non_temporal_schema(candidate)
        selected_schema = (row.get("value_type"), row.get("namespace"))
        if closed_schema is None or selected_schema != closed_schema:
            return (
                "non_temporal_value_type is not applicable to this machine-owned typed path "
                "and namespace"
            )
        if not _value_matches_closed_non_temporal_type(value, *closed_schema):
            return "non_temporal_value_type value does not satisfy its closed machine schema"
        if _contains_date_like_element(value):
            return "non_temporal_value_type contains a mechanically date-like element"
        return None
    if category == "free_structure_non_temporality_unverifiable":
        if candidate.get("kind") != "unresolved" or not _is_nested_free_structure(value):
            return (
                "free_structure_non_temporality_unverifiable requires an unresolved nested "
                "list/dict candidate"
            )
        closed_schema = _closed_non_temporal_schema(candidate)
        if closed_schema is not None and _value_matches_closed_non_temporal_type(
            value, *closed_schema
        ):
            return (
                "free_structure_non_temporality_unverifiable cannot replace a matching closed "
                "non-temporal schema"
            )
        return None
    if category != "document_authoring_date":
        return None
    if candidate.get("kind") != "date_bearing_text" or not isinstance(value, str):
        return "document_authoring_date requires a date_bearing_text string candidate"
    tokens = _ISO_DATE_RE.findall(value)
    if not tokens or row.get("text_date_tokens") != tokens:
        return "document_authoring_date tokens do not match non-empty mechanical extraction"
    return None


def _reconcile_classified_candidates(
    *,
    candidates: list[dict[str, Any]],
    records: list[dict[str, Any]],
    classifications_path: Path,
    surface: str,
    holdout: tuple[date, date],
    repo_root: Path,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Apply one closed classification table to a mechanically complete set."""
    classifications_sha256: str | None = None
    classifications_valid = True
    rows: list[Any] = []
    try:
        classifications_sha256 = _sha256_file(classifications_path)
        classification_payload = _json_loads_strict(
            classifications_path.read_text(encoding="utf-8")
        )
        if (
            not isinstance(classification_payload, dict)
            or classification_payload.get("schema") != CLASSIFICATIONS_SCHEMA
            or not isinstance(classification_payload.get("classifications"), list)
        ):
            raise ValueError("classification table schema is invalid")
        rows = classification_payload["classifications"]
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        classifications_valid = False
        records.append(
            _record(
                classifications_path.as_posix(),
                classification="classification_table_unavailable",
                unverifiable_details=[f"classification table failed: {type(exc).__name__}"],
            )
        )

    allowed_types = {
        "reports": {"report_window", "binary_asset"},
        "notes": {"in_range_token", "spanning_candidate", "binary_asset"},
        "code_windows": {"in_range_token", "spanning_candidate", "binary_asset"},
        "artifacts": {"artifact_window", "artifact_unresolved_range"},
    }
    classified: dict[tuple[Any, ...], dict[str, Any]] = {}
    for index, row in enumerate(rows, 1):
        key, error = _validated_classification_row(row, repo_root=repo_root)
        if error is not None or key in classified:
            classifications_valid = False
            records.append(
                _record(
                    f"{classifications_path.as_posix()}:{index}",
                    classification="classification_table_invalid",
                    unverifiable_details=[error or "duplicate classification key"],
                )
            )
            continue
        assert key is not None
        row_surface = _path_face(row["path"])
        if row_surface not in allowed_types:
            classifications_valid = False
            records.append(
                _record(
                    f"{classifications_path.as_posix()}:{index}",
                    classification="classification_table_invalid",
                    unverifiable_details=[
                        "classification path belongs to an unsupported evidence surface"
                    ],
                )
            )
            continue
        if row["candidate_type"] not in allowed_types[row_surface]:
            classifications_valid = False
            records.append(
                _record(
                    f"{classifications_path.as_posix()}:{index}",
                    classification="classification_table_invalid",
                    unverifiable_details=[
                        "classification candidate type is not allowed on its evidence surface"
                    ],
                )
            )
            continue
        if row_surface != surface:
            continue
        classified[key] = row

    candidate_by_key = {candidate["_key"]: candidate for candidate in candidates}
    unclassified = [
        candidate for key, candidate in candidate_by_key.items() if key not in classified
    ]
    stale = [(key, row) for key, row in classified.items() if key not in candidate_by_key]
    for candidate in sorted(unclassified, key=lambda item: repr(item["_key"])):
        records.append(
            _record(
                candidate["path"],
                classification="unclassified",
                unverifiable_details=[
                    "mechanically discovered candidate has no matching human classification"
                ],
                evidence={key: value for key, value in candidate.items() if key != "_key"},
            )
        )
    for key, row in sorted(stale, key=lambda item: repr(item[0])):
        records.append(
            _record(
                row["path"],
                classification="classification_stale",
                unverifiable_details=[
                    "classification key no longer matches a discovered candidate"
                ],
                evidence={"classification_key": list(key), "reason": row["reason"]},
            )
        )
    for key in sorted(candidate_by_key.keys() & classified.keys(), key=repr):
        candidate = candidate_by_key[key]
        row = classified[key]
        binding_error = _candidate_classification_error(candidate, row)
        if binding_error is not None:
            classifications_valid = False
            records.append(
                _record(
                    row["path"],
                    classification="classification_table_invalid",
                    unverifiable_details=[binding_error],
                    evidence={
                        "candidate_type": candidate["candidate_type"],
                        "typed_locator": candidate.get("typed_locator"),
                        "category": row["category"],
                    },
                )
            )
            continue
        records.append(_candidate_record(candidate, row, holdout))

    return records, {
        "classifications_sha256": classifications_sha256,
        "classifications_valid": classifications_valid,
        "spanning_candidate_count": sum(
            candidate["candidate_type"] == "spanning_candidate" for candidate in candidates
        ),
        "unclassified_count": len(unclassified),
    }


def _scan_classified_surface(
    repo_root: Path,
    holdout: tuple[date, date],
    read_text: Callable[[Path], str],
    classifications_path: Path,
    *,
    surface: str,
    run_evidence_export: dict[str, Any] | None = None,
) -> tuple[list[Path], list[dict[str, Any]], dict[str, Any]]:
    """Enumerate one classified surface and reconcile it with human review."""
    if surface not in {"reports", "notes", "code_windows"}:
        raise ValueError(f"unsupported classified surface: {surface}")
    if surface == "reports":
        if run_evidence_export is None:
            live_paths = sorted(
                (
                    path
                    for path in (repo_root / "runs").rglob("*")
                    if path.is_file() and path.relative_to(repo_root).as_posix() != "runs/trials.jsonl"
                ),
                key=lambda path: path.as_posix(),
            ) if (repo_root / "runs").is_dir() else []
            paths, records, candidates = _scan_run_reports(
                repo_root,
                holdout,
                read_text,
                paths=[
                    (
                        path.relative_to(repo_root).as_posix(),
                        path,
                        {"filesystem_mtime": path.stat().st_mtime},
                    )
                    for path in live_paths
                ] if live_paths else None,
            )
        else:
            logical_paths, records, candidates = _scan_reports_from_export(
                repo_root, holdout, read_text, run_evidence_export
            )
            paths = [repo_root / logical for logical in logical_paths]
        records, summary = _reconcile_classified_candidates(
            candidates=candidates,
            records=records,
            classifications_path=classifications_path,
            surface=surface,
            holdout=holdout,
            repo_root=repo_root,
        )
        return paths, records, summary
    records: list[dict[str, Any]] = []
    required_roots = [repo_root / "notes"] if surface == "notes" else [
        repo_root / "invest_ml",
        repo_root / "tests",
        repo_root / "docs",
    ]
    missing_roots = [path for path in required_roots if not path.exists() or not path.is_dir()]
    if missing_roots:
        records.append(
            _record(
                f"{surface}/",
                classification=f"{surface}_surface_unavailable",
                unverifiable_details=[
                    "required evidence root is missing or is not a directory: "
                    + ", ".join(path.relative_to(repo_root).as_posix() for path in missing_roots)
                ],
            )
        )
    try:
        paths = _paths_for_face(repo_root, surface)
    except OSError as exc:
        records.append(
            _record(
                f"{surface}/",
                classification=f"{surface}_surface_unavailable",
                unverifiable_details=[f"surface enumeration failed: {type(exc).__name__}"],
            )
        )
        return [], records, {
            "classifications_sha256": None,
            "classifications_valid": False,
            "spanning_candidate_count": 0,
            "unclassified_count": 0,
        }

    candidates: list[dict[str, Any]] = []
    malformed_records: list[dict[str, Any]] = []
    for path in paths:
        relative = path.relative_to(repo_root).as_posix()
        try:
            file_sha256 = _sha256_file(path)
        except OSError as exc:
            records.append(
                _record(
                    relative,
                    classification="note_unreadable",
                    unverifiable_details=[f"note hash failed: {type(exc).__name__}"],
                )
            )
            continue
        try:
            lines = read_text(path).splitlines()
        except UnicodeError:
            candidate = {
                "candidate_type": "binary_asset",
                "path": relative,
                "file_sha256": file_sha256,
            }
            candidate["_key"] = _classification_key(candidate)
            candidates.append(candidate)
            continue
        except OSError as exc:
            records.append(
                _record(
                    relative,
                    classification="note_unreadable",
                    unverifiable_details=[f"note read failed: {type(exc).__name__}"],
                )
            )
            continue

        before_dates: set[str] = set()
        after_dates: set[str] = set()
        for line_number, line in enumerate(lines, 1):
            in_range_dates: list[str] = []
            malformed_dates: list[str] = []
            for match in _ISO_DATE_RE.finditer(line):
                token = match.group(1)
                parsed = _iso_date(token)
                if parsed is None:
                    if surface == "notes":
                        malformed_records.append(
                            _record(
                                f"{relative}:{line_number}:{match.start() + 1}",
                                classification="malformed_iso_date",
                                unverifiable_details=[f"malformed ISO-shaped date token: {token}"],
                                evidence={"token": token, "line": line},
                            )
                        )
                    else:
                        # Code and documentation commonly contain deliberately
                        # malformed fixtures/examples; require an explicit row
                        # instead of treating the entire face as unknowable.
                        malformed_dates.append(token)
                elif parsed < holdout[0]:
                    before_dates.add(token)
                elif parsed > holdout[1]:
                    after_dates.add(token)
                else:
                    in_range_dates.append(token)
            if in_range_dates or malformed_dates:
                candidate = {
                    "candidate_type": "in_range_token",
                    "path": relative,
                    "line_no": line_number,
                    "line_sha256": hashlib.sha256(line.encode("utf-8")).hexdigest(),
                    "dates": sorted(set(in_range_dates)),
                    "line": line,
                }
                if malformed_dates:
                    candidate["malformed_dates"] = sorted(set(malformed_dates))
                candidate["_key"] = _classification_key(candidate)
                candidates.append(candidate)
        if before_dates and after_dates:
            candidate = {
                "candidate_type": "spanning_candidate",
                "path": relative,
                "file_sha256": file_sha256,
                "before_dates": sorted(before_dates),
                "after_dates": sorted(after_dates),
            }
            candidate["_key"] = _classification_key(candidate)
            candidates.append(candidate)

    records.extend(malformed_records)
    records, summary = _reconcile_classified_candidates(
        candidates=candidates,
        records=records,
        classifications_path=classifications_path,
        surface=surface,
        holdout=holdout,
        repo_root=repo_root,
    )
    return paths, records, summary


def _scan_artifacts(
    repo_root: Path,
    holdout: tuple[date, date],
    read_text: Callable[[Path], str],
) -> tuple[list[Path], list[dict[str, Any]], list[dict[str, Any]]]:
    paths = _paths_for_face(repo_root, "artifacts")
    records: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    if not paths:
        records.append(
            _record(
                "artifacts/",
                classification="optional_surface_absent",
                evidence={
                    "rationale": (
                        "No frozen metadata path selected by SCAN_GLOBS exists; absence was "
                        "observed rather than inferred from a parser allowlist."
                    )
                },
            )
        )
    for path in paths:
        locator = path.relative_to(repo_root).as_posix()
        try:
            file_sha256 = _sha256_file(path)
            text = read_text(path)
            payload: Any = _json_loads_strict(text) if path.suffix.lower() == ".json" else text
        except DuplicateJSONKeyError as exc:
            records.append(
                _record(
                    locator,
                    classification="artifact_duplicate_json_key",
                    unverifiable_details=[str(exc)],
                )
            )
            continue
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            records.append(
                _record(
                    locator,
                    classification="artifact_metadata_unreadable",
                    unverifiable_details=[f"metadata parse failed: {type(exc).__name__}"],
                )
            )
            continue
        artifact_findings: list[RangeFinding] = []
        try:
            if path.suffix.lower() == ".json":
                _usage_windows(
                    payload,
                    holdout=holdout,
                    findings=artifact_findings,
                    schema_scope=locator,
                )
            else:
                _text_usage_windows(
                    text,
                    findings=artifact_findings,
                    schema_scope=locator,
                )
        except RangeFindingIdentityError as exc:
            records.append(
                _record(
                    locator,
                    classification="range_finding_identity_collision",
                    unverifiable_details=[str(exc)],
                )
            )
            continue
        candidate_locators: set[str] = set()
        non_overlap_locators: set[str] = set()
        mechanical_locators: set[str] = set()
        for finding in artifact_findings:
            common = {
                "path": locator,
                "typed_locator": finding.typed_locator,
                "locator": finding.display_locator,
                "digest": _canonical_value_sha256(finding.value),
                "file_sha256": file_sha256,
                "value": copy.deepcopy(finding.value),
                "kind": finding.kind,
            }
            if finding.schema_match is not None and not finding.schema_match.valid:
                common["schema_match_reason"] = finding.schema_match.reason
            if finding.kind == "mechanical_non_temporal":
                match = finding.schema_match
                assert match is not None and match.valid
                records.append(
                    _record(
                        f"{locator}:{finding.display_locator}",
                        classification="mechanical_non_temporal",
                        evidence={
                            **common,
                            "schema_rule": match.rule_id,
                            **(
                                {"schema_basis": match.basis}
                                if match.basis is not None
                                else {}
                            ),
                            "schema_scope": _scope_pattern_text(match.scope_pattern),
                            "schema_typed_path": _typed_locator(
                                match.typed_path_pattern
                            ),
                        },
                    )
                )
                mechanical_locators.add(finding.typed_locator)
            elif finding.kind == "interval":
                assert finding.interval is not None
                recorded_range = [
                    finding.interval[0].isoformat(),
                    finding.interval[1].isoformat(),
                ]
                if _overlaps(finding.interval, holdout):
                    overlap = [
                        max(finding.interval[0], holdout[0]).isoformat(),
                        min(finding.interval[1], holdout[1]).isoformat(),
                    ]
                    candidate = {
                        "candidate_type": "artifact_window",
                        **common,
                        "recorded_range": recorded_range,
                        "overlap": overlap,
                    }
                    identity = _row_identity(payload, finding)
                    if identity is not None:
                        candidate["row_identity"] = identity
                    candidate["_key"] = _classification_key(candidate)
                    candidates.append(candidate)
                    candidate_locators.add(finding.typed_locator)
                else:
                    records.append(
                        _record(
                            f"{locator}:{finding.display_locator}",
                            classification="mechanical_non_overlap",
                            evidence={
                                "candidate_type": "artifact_window",
                                **common,
                                "recorded_range": recorded_range,
                                "holdout": [
                                    holdout[0].isoformat(),
                                    holdout[1].isoformat(),
                                ],
                                "overlap": False,
                            },
                        )
                    )
                    non_overlap_locators.add(finding.typed_locator)
            else:
                candidate = {
                    "candidate_type": "artifact_unresolved_range",
                    **common,
                }
                identity = _row_identity(payload, finding)
                if identity is not None:
                    candidate["row_identity"] = identity
                candidate["_key"] = _classification_key(candidate)
                candidates.append(candidate)
                candidate_locators.add(finding.typed_locator)

        if (
            candidate_locators & non_overlap_locators
            or candidate_locators & mechanical_locators
            or non_overlap_locators & mechanical_locators
        ):
            raise AssertionError(
                "artifact finding occupied more than one reconciliation disposition"
            )

        consumed = {
            (locator, finding.typed_locator)
            for finding in artifact_findings
            if (
                finding.legacy_disposition != "legacy_ignored"
                or finding.typed_locator in candidate_locators
                or finding.typed_locator in non_overlap_locators
                or finding.typed_locator in mechanical_locators
            )
        }
        unreconciled = _shape_first_unreconciled_record(
            "artifacts",
            [(locator, finding) for finding in artifact_findings],
            holdout,
            consumed_typed_locators=consumed,
        )
        if unreconciled is not None:
            records.append(unreconciled)
    return paths, records, candidates


def _scan_registry() -> tuple[list[Path], list[dict[str, Any]]]:
    return [], [
        _record(
            "invest_lab registry DB",
            classification="layer_0_registry_unavailable",
            unverifiable_details=[
                "registry credentials are intentionally unavailable; booked verdict ranges may exist only there"
            ],
        )
    ]


def _plus_one_calendar_month(value: date) -> date:
    """Return the same day next month, clamped to that month's final day."""
    if value.month == 12:
        year, month = value.year + 1, 1
    else:
        year, month = value.year, value.month + 1
    if month == 12:
        following = date(year + 1, 1, 1)
    else:
        following = date(year, month + 1, 1)
    last_day = (following - timedelta(days=1)).day
    return date(year, month, min(value.day, last_day))


def scan_repository(
    repo_root: str | Path,
    *,
    expected_holdout: tuple[str, str],
    read_text: Callable[[Path], str] | None = None,
    classifications_path: str | Path | None = None,
) -> dict[str, Any]:
    """Scan only repository records and return deterministic face evidence."""
    root = Path(repo_root).resolve()
    holdout = _validated_holdout(expected_holdout)
    reader = read_text or _read_utf8
    run_export, run_export_error = _load_run_evidence_export(root, expected_holdout)
    run_export_valid = run_export is not None
    run_export_consistent = (
        _run_evidence_consistent_with_live(root, run_export, holdout)
        if run_export is not None
        else False
    )
    classification_file = (
        Path(classifications_path)
        if classifications_path is not None
        else root / "invest_ml/train" / HOLDOUT_CLASSIFICATIONS_PATH.name
    )
    if run_export is not None:
        trial_row = run_export["_sources"].get("runs/trials.jsonl")
    else:
        trial_row = None
    scanners = {
        "trials": lambda: _scan_trials(
            root,
            holdout,
            reader,
            **(
                {
                    "path": trial_row["physical_path"],
                    "logical_path": "runs/trials.jsonl",
                }
                if isinstance(trial_row, dict) and trial_row.get("storage") == "copy"
                else {}
            ),
        ),
        "registry": _scan_registry,
    }
    faces: dict[str, Any] = {}
    summaries: list[dict[str, Any]] = []
    for name in FACE_ORDER:
        if name in {"reports", "notes", "code_windows"}:
            paths, records, summary = _scan_classified_surface(
                root,
                holdout,
                reader,
                classification_file,
                surface=name,
                run_evidence_export=run_export,
            )
            summaries.append(summary)
        elif name == "artifacts":
            paths, records, candidates = _scan_artifacts(root, holdout, reader)
            records, summary = _reconcile_classified_candidates(
                candidates=candidates,
                records=records,
                classifications_path=classification_file,
                surface=name,
                holdout=holdout,
                repo_root=root,
            )
            summaries.append(summary)
        else:
            paths, records = scanners[name]()
        relative_paths = [path.relative_to(root).as_posix() for path in paths]
        if name == "trials" and run_export is not None and trial_row is not None:
            relative_paths = ["runs/trials.jsonl"]
        faces[name] = _face(name, relative_paths, records)

    inventory = [
        _inventory_entry(root, path, _path_face(path.relative_to(root).as_posix()) or "")
        for path in _enumerate_scan_paths(root)
    ]
    if run_export is not None:
        for logical, row in run_export["_sources"].items():
            inventory.append(
                {
                    "path": logical,
                    "face": row["face"],
                    "sha256": row["sha256"],
                    "error": None,
                }
            )
            if row["storage"] == "copy":
                inventory.append(
                    _inventory_entry(root, row["physical_path"], row["face"])
                )
    else:
        runs_root = root / "runs"
        if runs_root.is_dir():
            inventory.extend(
                _inventory_entry(root, path, _path_face(path.relative_to(root).as_posix()) or "")
                for path in runs_root.rglob("*")
                if path.is_file()
            )
    inventory.sort(key=lambda row: (row["path"], row["face"]))
    status = max(
        (face["status"] for face in faces.values()),
        key=lambda value: _STATUS_PRIORITY[value],
    )
    findings = [
        {"face": name, **copy.deepcopy(hit)}
        for name, face in faces.items()
        for hit in face["violation_hits"]
    ]
    remediation = [
        {"face": name, **copy.deepcopy(item)}
        for name, face in faces.items()
        for item in face["remediation"]
    ]
    touched_dates = [
        date.fromisoformat(overlap[1])
        for hit in faces["code_windows"]["violation_hits"]
        for overlap in [hit.get("evidence", {}).get("window", {}).get("holdout_overlap")]
        if isinstance(overlap, list) and len(overlap) == 2
    ]
    max_touched = max(touched_dates) if touched_dates else None
    earliest_clean = (
        _plus_one_calendar_month(max_touched + timedelta(days=1))
        if max_touched is not None
        else None
    )
    if max_touched is not None and earliest_clean is not None:
        remediation.append(
            {
                "face": "code_windows",
                "severity": "blocking",
                "action": "Move the candidate start beyond every mechanically observed load window plus one calendar-month embargo.",
                "max_touched_date": max_touched.isoformat(),
                "earliest_clean_start": earliest_clean.isoformat(),
                "basis": "half-open load-window overlap followed by the repository's one-month embargo convention",
            }
        )
    classification_digests = {
        summary.get("classifications_sha256") for summary in summaries
    }
    return {
        "run_evidence_export_valid": run_export_valid,
        "run_evidence_export_error": run_export_error,
        "run_evidence_export_consistent": run_export_consistent,
        "scan_files": inventory,
        "classifications_sha256": (
            next(iter(classification_digests)) if len(classification_digests) == 1 else None
        ),
        "classifications_valid": all(
            summary.get("classifications_valid") is True for summary in summaries
        ),
        "spanning_candidate_count": sum(
            int(summary.get("spanning_candidate_count", 0)) for summary in summaries
        ),
        "unclassified_count": sum(
            int(summary.get("unclassified_count", 0)) for summary in summaries
        ),
        "faces": faces,
        "status": status,
        "ok": all(face["status"] == "clean" for face in faces.values()),
        "findings": findings,
        "remediation": remediation,
        "max_touched_date": max_touched.isoformat() if max_touched is not None else None,
        "earliest_clean_start": earliest_clean.isoformat() if earliest_clean is not None else None,
    }


def _failure(
    reason: str,
    checks: dict[str, bool],
    payload: dict[str, Any] | None = None,
    *,
    findings: list[dict[str, Any]] | None = None,
) -> HoldoutAuditResolution:
    payload = payload or {}
    return HoldoutAuditResolution(
        artifact_valid=False,
        ok=False,
        reason=reason,
        status="unverifiable",
        audit_id=payload.get("audit_id") if isinstance(payload.get("audit_id"), str) else None,
        audit_sha256=payload.get("sha256") if isinstance(payload.get("sha256"), str) else None,
        checks=checks,
        findings=findings or [],
    )


def resolve_holdout_audit(
    *,
    expected_holdout: tuple[str, str],
    repo_root: str | Path = REPO_ROOT,
    audit_path: str | Path | None = HOLDOUT_AUDIT_PATH,
    classifications_path: str | Path | None = None,
) -> HoldoutAuditResolution:
    """Validate the artifact and recompute all repository evidence fail-closed."""
    _validated_holdout(expected_holdout)
    checks: dict[str, bool] = {}
    if audit_path is None:
        checks["artifact.available"] = False
        return _failure("artifact_unavailable", checks)
    artifact = Path(audit_path)
    if not artifact.is_file():
        checks["artifact.available"] = False
        return _failure("artifact_unavailable", checks)
    try:
        payload = _json_loads_strict(artifact.read_text(encoding="utf-8"))
    except DuplicateJSONKeyError:
        checks["artifact.available"] = False
        checks["artifact.duplicate_json_key"] = False
        return _failure("artifact_duplicate_json_key", checks)
    except (OSError, UnicodeError, json.JSONDecodeError):
        checks["artifact.available"] = False
        return _failure("artifact_unreadable", checks)
    if not isinstance(payload, dict):
        checks["artifact.object"] = False
        return _failure("artifact_schema_mismatch", checks)
    checks["artifact.available"] = True
    required = {
        "schema", "audit_id", "sha256", "sha256_scope", "generated_at", "git_head",
        "expected_holdout", "required_by", "audit_definition", "scan_files", "faces",
        "status", "ok", "findings", "remediation", "scope_limits",
        "classifications_sha256", "classifications_valid", "spanning_candidate_count",
        "unclassified_count", "max_touched_date", "earliest_clean_start",
        "run_evidence_export_valid", "run_evidence_export_error",
        "run_evidence_export_consistent",
    }
    checks["required_fields"] = required <= payload.keys()
    checks["schema"] = payload.get("schema") == SCHEMA
    if not checks["required_fields"] or not checks["schema"]:
        return _failure("artifact_schema_mismatch", checks, payload)
    checks["sha256.format"] = isinstance(payload.get("sha256"), str) and bool(
        _SHA256_RE.fullmatch(payload["sha256"])
    )
    checks["sha256.scope"] = payload.get("sha256_scope") == "canonical JSON excluding top-level sha256"
    checks["sha256.matches"] = checks["sha256.format"] and audit_payload_sha256(payload) == payload["sha256"]
    if not all(checks[key] for key in ("sha256.format", "sha256.scope", "sha256.matches")):
        return _failure("artifact_sha256_mismatch", checks, payload)

    try:
        datetime.fromisoformat(str(payload.get("generated_at")))
        generated_at_valid = True
    except ValueError:
        generated_at_valid = False
    checks["audit_id"] = payload.get("audit_id") == AUDIT_ID
    checks["generated_at"] = generated_at_valid
    checks["git_head"] = isinstance(payload.get("git_head"), str) and bool(
        _GIT_HEAD_RE.fullmatch(payload["git_head"])
    )
    checks["expected_holdout"] = payload.get("expected_holdout") == list(expected_holdout)
    checks["required_by"] = payload.get("required_by") == required_by_contract()
    checks["audit_definition"] = payload.get("audit_definition") == audit_definition_contract()
    if not all(
        checks[key]
        for key in ("audit_id", "generated_at", "git_head", "expected_holdout", "required_by", "audit_definition")
    ):
        return _failure("artifact_contract_mismatch", checks, payload)

    checks["faces.object"] = isinstance(payload.get("faces"), dict)
    checks["faces.exact"] = checks["faces.object"] and set(payload["faces"]) == FACE_IDS
    if not checks["faces.exact"]:
        return _failure("artifact_contract_mismatch", checks, payload)

    limits = payload.get("scope_limits")
    checks["scope_limits.object"] = isinstance(limits, dict)
    unscanned_ids = {
        item.get("id") for item in limits.get("unscanned", []) if isinstance(item, dict)
    } if isinstance(limits, dict) else set()
    gap_ids = {
        item.get("id") for item in limits.get("structural_gaps", []) if isinstance(item, dict)
    } if isinstance(limits, dict) else set()
    checks["scope_limits.registry"] = "invest_lab_registry" in unscanned_ids
    checks["scope_limits.binary_files"] = "binary_files_not_scanned" in unscanned_ids
    checks["scope_limits.non_iso_date_forms"] = "non_iso_date_forms" in unscanned_ids
    checks["scope_limits.env_supplied_windows"] = "env_supplied_windows" in unscanned_ids
    checks["scope_limits.P16"] = "P16_ledger_holdout_range_none" in gap_ids
    checks["scope_limits.machine_local_runs"] = "gitignored_run_evidence_machine_local" in gap_ids
    checks["scope_limits.record_absence_not_usage_absence"] = (
        "record_absence_not_usage_absence" in gap_ids
    )
    checks["scope_limits.exact"] = limits == scope_limits_contract()
    if not all(value for key, value in checks.items() if key.startswith("scope_limits.")):
        return _failure("scope_limits_incomplete", checks, payload)

    checks["inventory.payload"] = inventory_is_valid(payload.get("scan_files"))
    checks["classifications_sha256.format"] = isinstance(
        payload.get("classifications_sha256"), str
    ) and bool(_SHA256_RE.fullmatch(payload["classifications_sha256"]))
    checks["classifications.valid"] = payload.get("classifications_valid") is True
    if (
        not checks["inventory.payload"]
        or not checks["classifications_sha256.format"]
        or not checks["classifications.valid"]
    ):
        return _failure("artifact_inventory_invalid", checks, payload)

    current = scan_repository(
        repo_root,
        expected_holdout=expected_holdout,
        classifications_path=classifications_path,
    )
    requires_run_export = bool(
        payload.get("run_evidence_export_valid") is True
        or artifact.name == HOLDOUT_AUDIT_PATH.name
        or artifact.name.startswith(f".{HOLDOUT_AUDIT_PATH.name}.")
    )
    checks["run_evidence_export.valid"] = (
        current.get("run_evidence_export_valid") is True or not requires_run_export
    )
    checks["run_evidence_export.consistent"] = (
        current.get("run_evidence_export_consistent") is True or not requires_run_export
    )
    if requires_run_export and (
        not checks["run_evidence_export.valid"]
        or not checks["run_evidence_export.consistent"]
    ):
        return _failure("run_evidence_export_invalid", checks, payload)
    checks["inventory.current"] = inventory_is_valid(current.get("scan_files"))
    if not checks["inventory.current"]:
        return _failure("current_inventory_invalid", checks, payload)
    checks["scan_files.current"] = payload.get("scan_files") == current["scan_files"]
    if not checks["scan_files.current"]:
        return _failure("artifact_stale", checks, payload)
    for key in (
        "classifications_sha256",
        "classifications_valid",
        "spanning_candidate_count",
        "unclassified_count",
        "faces",
        "status",
        "ok",
        "findings",
        "remediation",
        "max_touched_date",
        "earliest_clean_start",
        "run_evidence_export_valid",
        "run_evidence_export_error",
        "run_evidence_export_consistent",
    ):
        checks[f"recomputed.{key}"] = payload.get(key) == current[key]
    if not all(value for key, value in checks.items() if key.startswith("recomputed.")):
        return _failure("artifact_conclusion_mismatch", checks, payload, findings=current["findings"])
    checks["statuses.closed_set"] = (
        payload["status"] in STATUSES
        and all(face.get("status") in STATUSES for face in payload["faces"].values())
    )
    if not checks["statuses.closed_set"]:
        return _failure("artifact_contract_mismatch", checks, payload)

    face_statuses = {name: face["status"] for name, face in payload["faces"].items()}
    return HoldoutAuditResolution(
        artifact_valid=True,
        ok=payload["ok"],
        reason="ok" if payload["ok"] else "audit_not_clean",
        status=payload["status"],
        audit_id=payload["audit_id"],
        audit_sha256=payload["sha256"],
        face_statuses=face_statuses,
        checks=checks,
        findings=copy.deepcopy(payload["findings"]),
    )


__all__ = [
    "AUDIT_DEFINITION",
    "AUDIT_ID",
    "CLASSIFICATIONS_SCHEMA",
    "HOLDOUT_AUDIT_PATH",
    "HOLDOUT_CLASSIFICATIONS_PATH",
    "HoldoutAuditResolution",
    "REPO_ROOT",
    "REQUIRED_BY",
    "RUN_EVIDENCE_EXPORT_PATH",
    "RUN_EVIDENCE_ROOT",
    "RUN_EVIDENCE_SCHEMA",
    "RUN_EVIDENCE_STAGING_ROOT",
    "SCHEMA",
    "SCOPE_LIMITS",
    "audit_payload_sha256",
    "audit_definition_contract",
    "inventory_is_valid",
    "required_by_contract",
    "resolve_holdout_audit",
    "scan_repository",
    "scope_limits_contract",
]
