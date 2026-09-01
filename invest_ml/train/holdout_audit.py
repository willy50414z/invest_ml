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
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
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
    "runs/**/*",
    "notes/**/*",
    "invest_ml/**/*.py",
    "invest_ml/train/*.json",
    "tests/**/*.py",
    "docs/**/*.md",
    "artifacts/**/*",
    "universe/*.json",
    "*.md",
)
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
_DATE_LIKE_KEY_RE = re.compile(
    r"(?i)^(?:date|time|datetime|timestamp|as_of|start|end|from|to|at|evaluated_on)$"
    r"|_(?:date|datetime|timestamp|as_of|start|end|at)$"
)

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
        "inventory": "Hash every regular file under runs/** before parsing.",
        "typed_paths": (
            "Retain dict-key versus list-index segments internally; render legacy locators unchanged, "
            "and normalize only genuine list indexes to [] for closed producer schemas."
        ),
        "range_fields": (
            "Recognise ordered two-ISO-date lists or strings as intervals. Exclude a bounded integer "
            "only at feature_spec.features[].params.window; every other unresolved range field is a "
            "hash-bound report_window candidate."
        ),
        "start_end_fields": (
            "Exclude only values in the closed status enum at "
            "boundary_warmup.rows[].coverage_status_at_select_start. Valid paired dates remain "
            "intervals; all other unpaired or malformed values fail closed as report_window candidates."
        ),
        "binary_files": (
            "Unicode decoding failures become hash-bound binary_asset candidates. JSON and I/O errors "
            "remain report_unreadable and unverifiable."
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
    "artifact_rules": "Scan metadata text files under artifacts/ when that directory exists.",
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
        {"id": "trial_ledger", "scope": "runs/trials.jsonl, row by row"},
        {
            "id": "run_reports",
            "scope": "all regular files under runs/**; every file is hashed before parsing",
        },
        {"id": "notes", "scope": "all regular files under notes/**"},
        {
            "id": "code_windows",
            "scope": "invest_ml/**/*.py, tests/**/*.py, docs/**/*.md, and root Markdown",
        },
        {
            "id": "frozen_artifact_metadata",
            "scope": "JSON/YAML/Markdown/text metadata under artifacts/** when present",
        },
    ],
    "unscanned": [
        {
            "id": "invest_lab_registry",
            "reason": (
                "Layer-0 credentials are intentionally unavailable; booked verdict ranges "
                "may exist only in the registry."
            ),
            "next_step": "An authorised operator must export a read-only registry range report.",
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
                "The entire runs/ tree is gitignored, so trials.jsonl and report/log hashes describe "
                "machine-local files that a clean clone cannot independently reproduce."
            ),
            "next_step": (
                "Move decision-relevant inputs such as trials.jsonl and hold-out usage logs to a "
                "versioned evidence path, or publish a committed deterministic export."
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
    ],
}

# Public snapshots remain available for callers that render the contract, but
# these canonical JSON strings are the immutable authority.  Producers and
# consumers rebuild fresh values so mutating one payload cannot weaken later
# validation in the same Python process.
_REQUIRED_BY_CONTRACT = tuple(REQUIRED_BY)
_AUDIT_DEFINITION_CONTRACT_JSON = json.dumps(AUDIT_DEFINITION, ensure_ascii=False, sort_keys=True)
_SCOPE_LIMITS_CONTRACT_JSON = json.dumps(SCOPE_LIMITS, ensure_ascii=False, sort_keys=True)


def required_by_contract() -> list[str]:
    """Return a fresh machine-readable list of consumers gated by this audit."""
    return list(_REQUIRED_BY_CONTRACT)


def audit_definition_contract() -> dict[str, Any]:
    """Return a fresh audit-policy object from immutable canonical JSON."""
    return json.loads(_AUDIT_DEFINITION_CONTRACT_JSON)


def scope_limits_contract() -> dict[str, Any]:
    """Return a fresh scope-limit object from immutable canonical JSON."""
    return json.loads(_SCOPE_LIMITS_CONTRACT_JSON)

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
PathSegment = tuple[str, str]
TypedPath = tuple[PathSegment, ...]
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
_TEXT_FIELD_TOKEN_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_])(?P<field>[A-Za-z][A-Za-z0-9_-]*)(?![A-Za-z0-9_])"
)


def _path_face(relative: str) -> str | None:
    """Assign each inventoried path to exactly one evidence face."""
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


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_utf8(path: Path) -> str:
    return path.read_text(encoding="utf-8")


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


def _path_key(path: TypedPath) -> str:
    """Render the legacy locator while retaining container kinds internally."""
    return ".".join(text for _, text in path)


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
                or (pattern_kind == "index" and pattern_text == "*")
            )
            for (actual_kind, actual_text), (pattern_kind, pattern_text) in zip(
                path, pattern, strict=True
            )
        ):
            return schema_value
    return None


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
                continue

            start_key, raw_start_key = start_matches[0]
            end_key, raw_end_key = end_matches[0]
            locator = _path_key((*path, ("key", f"{start_key}/{end_key}")))
            endpoints = (value[raw_start_key], value[raw_end_key])
            if any(_naive_datetime_near_boundary(item, holdout) for item in endpoints):
                malformed.append(f"{locator} (naive datetime near hold-out boundary)")
                continue
            lo, hi = map(_iso_date, endpoints)
            if lo is not None and hi is not None and lo <= hi:
                intervals.append((locator, (lo, hi)))
            elif report_window_candidates is not None:
                _append_report_window_candidate(
                    report_window_candidates,
                    locator=locator,
                    value={start_key: endpoints[0], end_key: endpoints[1]},
                )
            else:
                malformed.append(locator)

        for raw_key, child in value.items():
            key = str(raw_key)
            if raw_key in paired_keys:
                continue
            child_path = (*path, ("key", key))
            inner = inside_inner_metric or key == "inner_metric"
            if _is_range_key(child_path):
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
                        else:
                            intervals.append((_path_key(child_path), interval))
                    elif disposition == "unresolved":
                        _append_report_window_candidate(
                            report_window_candidates,
                            locator=_path_key(child_path),
                            value=child,
                        )
                    continue
                if isinstance(child, (list, tuple)) and len(child) == 2:
                    locator = _path_key(child_path)
                    if any(_naive_datetime_near_boundary(item, holdout) for item in child):
                        malformed.append(f"{locator} (naive datetime near hold-out boundary)")
                        continue
                    lo, hi = map(_iso_date, child)
                    if lo is not None and hi is not None and lo <= hi:
                        intervals.append((_path_key(child_path), (lo, hi)))
                    else:
                        malformed.append(locator)
                elif child is None:
                    malformed.append(_path_key(child_path))
                else:
                    malformed.append(_path_key(child_path))
                continue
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
            )
            intervals.extend(child_intervals)
            malformed.extend(child_malformed)
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            child_intervals, child_malformed = _usage_windows(
                child,
                path=(*path, ("index", str(index))),
                inside_inner_metric=inside_inner_metric,
                holdout=holdout,
                consume_date_like_points=consume_date_like_points,
                report_window_candidates=report_window_candidates,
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


def _csv_usage_windows(
    text: str,
    *,
    report_window_candidates: list[dict[str, Any]] | None = None,
) -> tuple[list[tuple[str, tuple[date, date]]], list[str]] | None:
    """Bind CSV data cells to named window headers, or decline non-window CSV."""
    try:
        rows = list(csv.reader(io.StringIO(text)))
    except csv.Error:
        return None
    if not rows:
        return None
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
        for _, field in fields:
            locator = f"line[1].{field}"
            if report_window_candidates is not None:
                _append_report_window_candidate(
                    report_window_candidates,
                    locator=locator,
                    value="",
                )
            else:
                malformed.append(locator)
        return intervals, malformed
    for line_number, row in enumerate(rows[1:], 2):
        for column, field in fields:
            locator = f"line[{line_number}].{field}"
            cell = row[column] if column < len(row) else ""
            interval, bad = _parsed_text_interval(cell, locator=locator)
            if interval is not None:
                intervals.append(interval)
            if bad is not None:
                if report_window_candidates is not None:
                    _append_report_window_candidate(
                        report_window_candidates,
                        locator=bad,
                        value=cell,
                    )
                else:
                    malformed.append(bad)
    return intervals, malformed


def _text_usage_windows(
    text: str,
    *,
    csv_mode: bool = False,
    report_window_candidates: list[dict[str, Any]] | None = None,
) -> tuple[list[tuple[str, tuple[date, date]]], list[str]]:
    """Extract explicit decision-window metadata from non-JSON text artifacts."""
    if csv_mode:
        csv_result = _csv_usage_windows(
            text,
            report_window_candidates=report_window_candidates,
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
            if bad is not None:
                if report_window_candidates is not None:
                    _append_report_window_candidate(
                        report_window_candidates,
                        locator=bad,
                        value=line,
                    )
                else:
                    malformed.append(bad)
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
) -> tuple[list[Path], list[dict[str, Any]]]:
    path = repo_root / "runs" / "trials.jsonl"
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
    records: list[dict[str, Any]] = []
    for line_number, line in enumerate(lines, 1):
        locator = f"runs/trials.jsonl:{line_number}"
        try:
            row = json.loads(line)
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
        intervals, malformed = _usage_windows(row, holdout=holdout)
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
) -> tuple[list[Path], list[dict[str, Any]], list[dict[str, Any]]]:
    runs_root = repo_root / "runs"
    records: list[dict[str, Any]] = []
    classified_candidates: list[dict[str, Any]] = []
    if not runs_root.exists() or not runs_root.is_dir():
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
        paths = _paths_for_face(repo_root, "reports")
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
    if not paths:
        records.append(
            _record(
                "runs/",
                classification="report_surface_enumerated",
                evidence={"rationale": "runs/ was enumerated successfully and has no report files"},
            )
        )
    for path in paths:
        locator = path.relative_to(repo_root).as_posix()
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
        structured = path.suffix.lower() == ".json"
        if structured:
            try:
                payload: Any = json.loads(text)
            except json.JSONDecodeError as exc:
                records.append(
                    _record(
                        locator,
                        classification="report_unreadable",
                        unverifiable_details=[f"report parse failed: {type(exc).__name__}"],
                    )
                )
                continue
        else:
            payload = text
        raw_report_candidates: list[dict[str, Any]] = []
        intervals, malformed = (
            _usage_windows(
                payload,
                holdout=holdout,
                consume_date_like_points=True,
                report_window_candidates=raw_report_candidates,
            )
            if structured
            else _text_usage_windows(
                text,
                csv_mode=path.suffix.lower() == ".csv",
                report_window_candidates=raw_report_candidates,
            )
        )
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
            candidate["_key"] = _classification_key(candidate)
            classified_candidates.append(candidate)
        candidates = (
            _report_date_candidates(payload)
            if structured
            else _text_report_date_candidates(text)
        )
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
                    if path.suffix.lower() == ".json"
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
    return paths, records, classified_candidates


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
    window = _half_open_window(str(candidate.get("line", "")), holdout)
    if window is not None:
        evidence["window"] = window
    locator = candidate["path"]
    if candidate_type == "in_range_token":
        locator += f":{candidate['line_no']}"
    elif candidate_type == "report_window":
        locator += f":{candidate['locator']}"
    violation_details = [copy.deepcopy(evidence)] if verdict == "violation" else []
    unverifiable_details = [row["reason"]] if verdict == "unverifiable" else []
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


def _validated_classification_row(row: Any) -> tuple[tuple[Any, ...] | None, str | None]:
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
        if candidate_type == "report_window"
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
    return key, None


def _reconcile_classified_candidates(
    *,
    candidates: list[dict[str, Any]],
    records: list[dict[str, Any]],
    classifications_path: Path,
    surface: str,
    holdout: tuple[date, date],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Apply one closed classification table to a mechanically complete set."""
    classifications_sha256: str | None = None
    classifications_valid = True
    rows: list[Any] = []
    try:
        classifications_sha256 = _sha256_file(classifications_path)
        classification_payload = json.loads(classifications_path.read_text(encoding="utf-8"))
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
    }
    classified: dict[tuple[Any, ...], dict[str, Any]] = {}
    for index, row in enumerate(rows, 1):
        key, error = _validated_classification_row(row)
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
        records.append(_candidate_record(candidate_by_key[key], classified[key], holdout))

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
) -> tuple[list[Path], list[dict[str, Any]], dict[str, Any]]:
    """Enumerate one classified surface and reconcile it with human review."""
    if surface not in {"reports", "notes", "code_windows"}:
        raise ValueError(f"unsupported classified surface: {surface}")
    if surface == "reports":
        paths, records, candidates = _scan_run_reports(repo_root, holdout, read_text)
        records, summary = _reconcile_classified_candidates(
            candidates=candidates,
            records=records,
            classifications_path=classifications_path,
            surface=surface,
            holdout=holdout,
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
    )
    return paths, records, summary


def _scan_artifacts(
    repo_root: Path,
    holdout: tuple[date, date],
    read_text: Callable[[Path], str],
) -> tuple[list[Path], list[dict[str, Any]]]:
    artifacts_root = repo_root / "artifacts"
    paths = _paths_for_face(repo_root, "artifacts")
    records: list[dict[str, Any]] = []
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
            text = read_text(path)
            payload: Any = json.loads(text) if path.suffix.lower() == ".json" else text
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            records.append(
                _record(
                    locator,
                    classification="artifact_metadata_unreadable",
                    unverifiable_details=[f"metadata parse failed: {type(exc).__name__}"],
                )
            )
            continue
        intervals, malformed = (
            _usage_windows(payload, holdout=holdout)
            if path.suffix.lower() == ".json"
            else _text_usage_windows(text)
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
                classification="frozen_artifact_metadata",
                violation_details=overlaps,
                unverifiable_details=[f"malformed explicit range: {field}" for field in malformed],
                evidence={"ranges_checked": [field for field, _ in intervals]},
            )
        )
    return paths, records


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
    classification_file = (
        Path(classifications_path)
        if classifications_path is not None
        else root / "invest_ml/train" / HOLDOUT_CLASSIFICATIONS_PATH.name
    )
    scanners = {
        "trials": lambda: _scan_trials(root, holdout, reader),
        "artifacts": lambda: _scan_artifacts(root, holdout, reader),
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
            )
            summaries.append(summary)
        else:
            paths, records = scanners[name]()
        relative_paths = [path.relative_to(root).as_posix() for path in paths]
        faces[name] = _face(name, relative_paths, records)

    inventory = [
        _inventory_entry(root, path, _path_face(path.relative_to(root).as_posix()) or "")
        for path in _enumerate_scan_paths(root)
    ]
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
        payload = json.loads(artifact.read_text(encoding="utf-8"))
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
