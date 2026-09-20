"""Outcome-free baseline and dependency preflight for prospective T3-v2."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Iterable, Mapping

from invest_ml.train.financial_bundle import sha256_file, verify_bundle
from invest_ml.train.financial_events import project_events, read_events
from invest_ml.adjudicate.portfolio_contract import PINNED_JUDGE_COMMIT


REPO_ROOT = Path(__file__).resolve().parents[2]
TRIAL_ID = "financial-levels-trial29-reproduction"
BUNDLE_RELATIVE = Path("notes/mvp-artifacts/financial-levels-trial29-reproduction")
LEDGER_RELATIVE = Path("notes/mvp-runs/financial-screen-events.jsonl")
RESULTS_RELATIVE = Path("notes/mvp-runs/20260919Z-trial29-financial-reproduction-results.md")
EXPECTED_BUNDLE_COMMIT = "406fb029c0b4b357df5105004c858a4aada85825"
EXPECTED_MANIFEST_SHA256 = "c0c8ca1008794878494414c7c04d5734098518b03104fe4e8b49872741e9792b"
EXPECTED_THRESHOLD = 0.4984018225671295
EXPECTED_DECLARED_FILES = frozenset(
    {
        "config.json",
        "data-manifest.json",
        "feature-spec.json",
        "model-seed1.txt",
        "model-seed2.txt",
        "model-seed3.txt",
        "model-seed4.txt",
        "model-seed5.txt",
        "source-manifest.json",
        "threshold.json",
        "universe-manifest.json",
    }
)
EXPECTED_MODEL_FILES = tuple(f"model-seed{seed}.txt" for seed in (1, 2, 3, 4, 5))
BASELINE_SCHEMA = "invest_ml.t3_v2_trial29_baseline/v1"
DEPENDENCY_REPORT_SCHEMA = "invest_ml.t3_v2_judge_dependency/v1"
BLOCKER_SCHEMA = "invest_ml.t3_v2_blocker/v1"
BLOCKER_CODE = "invest_lab_portfolio_judge_unavailable"
BASELINE_ARTIFACT = REPO_ROOT / "evidence" / "t3-v2" / "trial29-baseline.json"
DEPENDENCY_ARTIFACT = REPO_ROOT / "evidence" / "t3-v2" / "invest-lab-dependency-report.json"
DEPENDENCY_READY_ARTIFACT = REPO_ROOT / "evidence" / "t3-v2" / "invest-lab-dependency-ready.json"
BLOCKER_ARTIFACT = REPO_ROOT / "evidence" / "t3-v2" / "blocker.json"

REQUIRED_INVEST_LAB_SYMBOLS = {
    "portfolio_judge": "adjudicate_external_portfolio",
    "family_reservation": "reserve_external_portfolio_family",
    "portfolio_booking": "book_external_portfolio",
}
REQUIRED_INVEST_LAB_SCHEMA_TOKENS = {
    "request_schema": "invest_lab.external_portfolio_judge/v1",
    "portfolio_null": "within_day_rank_preserving_portfolio_replay/v1",
}


class T3V2PreparationError(RuntimeError):
    """Prospective preparation cannot prove its frozen inputs or dependency."""


def _json_object(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise T3V2PreparationError(f"cannot read JSON object: {path}") from exc
    if not isinstance(value, dict):
        raise T3V2PreparationError(f"JSON root is not an object: {path}")
    return value


def _canonical_bytes(value: Mapping[str, Any]) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")


def payload_sha256(value: Mapping[str, Any]) -> str:
    unsigned = dict(value)
    unsigned.pop("sha256", None)
    return hashlib.sha256(_canonical_bytes(unsigned)).hexdigest()


def _git(repo_root: Path, *args: str) -> bytes:
    completed = subprocess.run(
        ("git", *args), cwd=repo_root, capture_output=True, check=False
    )
    if completed.returncode:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()
        raise T3V2PreparationError(detail or f"git {' '.join(args)} failed")
    return completed.stdout


def _regular_file(root: Path, relative: Path) -> Path:
    path = root / relative
    if path.is_symlink() or not path.is_file():
        raise T3V2PreparationError(f"required regular file missing: {relative}")
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError as exc:
        raise T3V2PreparationError(f"path escapes repository root: {relative}") from exc
    return path


def build_trial29_baseline(repo_root: str | Path = REPO_ROOT) -> dict[str, Any]:
    """Verify the frozen Trial 29 metadata without fitting or reading new outcomes."""
    root = Path(repo_root).resolve()
    bundle = root / BUNDLE_RELATIVE
    if bundle.is_symlink() or not bundle.is_dir():
        raise T3V2PreparationError("Trial 29 bundle is missing or is a symlink")
    manifest = verify_bundle(bundle, trial_id=TRIAL_ID)
    manifest_path = _regular_file(root, BUNDLE_RELATIVE / "bundle-manifest.json")
    manifest_sha256 = sha256_file(manifest_path)
    if manifest_sha256 != EXPECTED_MANIFEST_SHA256:
        raise T3V2PreparationError("Trial 29 manifest SHA-256 mismatch")
    declared = manifest.get("files")
    if not isinstance(declared, dict) or set(declared) != EXPECTED_DECLARED_FILES:
        raise T3V2PreparationError("Trial 29 bundle declared exact-set mismatch")
    if tuple(name for name in sorted(declared) if name.startswith("model-seed")) != EXPECTED_MODEL_FILES:
        raise T3V2PreparationError("Trial 29 model exact-set/order mismatch")

    actual_files = {path.name for path in bundle.iterdir() if path.is_file()}
    if actual_files != EXPECTED_DECLARED_FILES | {"bundle-manifest.json"}:
        raise T3V2PreparationError("Trial 29 bundle physical exact-set mismatch")

    _git(root, "cat-file", "-e", f"{EXPECTED_BUNDLE_COMMIT}^{{commit}}")
    commit_hashes: dict[str, str] = {}
    for name in sorted(actual_files):
        relative = (BUNDLE_RELATIVE / name).as_posix()
        committed = _git(root, "show", f"{EXPECTED_BUNDLE_COMMIT}:{relative}")
        committed_sha = hashlib.sha256(committed).hexdigest()
        current_sha = sha256_file(bundle / name)
        if committed_sha != current_sha:
            raise T3V2PreparationError(f"Trial 29 bytes differ from bundle commit: {name}")
        commit_hashes[name] = committed_sha

    config = _json_object(_regular_file(root, BUNDLE_RELATIVE / "config.json"))
    feature_spec = _json_object(_regular_file(root, BUNDLE_RELATIVE / "feature-spec.json"))
    threshold = _json_object(_regular_file(root, BUNDLE_RELATIVE / "threshold.json"))
    features = feature_spec.get("features")
    if not isinstance(features, list) or len(features) != 16 or len(set(features)) != 16:
        raise T3V2PreparationError("Trial 29 feature spec is not the frozen 16-column set")
    if feature_spec.get("shift") != 1 or threshold != {"q": 0.99, "value": EXPECTED_THRESHOLD}:
        raise T3V2PreparationError("Trial 29 feature clock or threshold mismatch")
    if (
        config.get("missing_policy") != "price_complete_financial_native_nan/v1"
        or config.get("slots") != 10
        or config.get("fee") != 0.005
        or config.get("direction") != "long"
        or config.get("entry_delay") != 1
        or config.get("label") != {"horizon": 20, "sl": 0.05, "tp": 0.1}
    ):
        raise T3V2PreparationError("Trial 29 executable identity mismatch")

    events = read_events(_regular_file(root, LEDGER_RELATIVE))
    projection = {row.get("trial_id"): row for row in project_events(events)}
    row = projection.get(TRIAL_ID)
    if row != {
        "trial_id": TRIAL_ID,
        "status": "financial_screen",
        "run_status": "completed",
        "decision": "screen_pass_not_verdict",
        "basic_strategy_success": True,
        "counts_as_trial": True,
        "trial_count": "28 -> 29",
        "event_count": 2,
        "created_at": row.get("created_at") if isinstance(row, dict) else None,
        "schema": "invest_ml.financial_screen_event/v1",
    }:
        raise T3V2PreparationError("Trial 29 ledger terminal state mismatch")
    group = [event for event in events if event.get("trial_id") == TRIAL_ID]
    terminal = group[-1]
    if terminal.get("bundle") != {
        "commit_sha": EXPECTED_BUNDLE_COMMIT,
        "decision_payload_sha256": manifest.get("decision_payload_sha256"),
        "manifest_sha256": EXPECTED_MANIFEST_SHA256,
        "path": BUNDLE_RELATIVE.as_posix(),
    }:
        raise T3V2PreparationError("Trial 29 ledger bundle binding mismatch")

    results_path = _regular_file(root, RESULTS_RELATIVE)
    results = results_path.read_text(encoding="utf-8")
    required_document_tokens = (
        "completed + screen_pass_not_verdict + basic_strategy_success=true",
        f"Ensemble threshold：`{EXPECTED_THRESHOLD}`",
        f"Bundle manifest SHA-256：`{EXPECTED_MANIFEST_SHA256}`",
        f"Bundle commit：`{EXPECTED_BUNDLE_COMMIT}`",
        "`started -> completed`",
    )
    if any(token not in results for token in required_document_tokens):
        raise T3V2PreparationError("Trial 29 results document differs from frozen metadata")

    report: dict[str, Any] = {
        "schema": BASELINE_SCHEMA,
        "status": "ready",
        "read_only": True,
        "refit_performed": False,
        "prospective_outcome_accessed": False,
        "trial": {
            "trial_id": TRIAL_ID,
            "trial_count": "28 -> 29",
            "run_status": "completed",
            "decision": "screen_pass_not_verdict",
            "basic_strategy_success": True,
            "not_a_formal_verdict": True,
        },
        "bundle": {
            "path": BUNDLE_RELATIVE.as_posix(),
            "commit": EXPECTED_BUNDLE_COMMIT,
            "manifest_sha256": manifest_sha256,
            "declared_file_count": len(declared),
            "physical_file_count": len(actual_files),
            "model_files": list(EXPECTED_MODEL_FILES),
            "file_sha256": commit_hashes,
        },
        "policy": {
            "feature_count": 16,
            "feature_order": features,
            "threshold": EXPECTED_THRESHOLD,
            "missing_policy": config["missing_policy"],
            "universe_members_sha256": config["universe"]["members_sha256"],
            "financial_eligibility_set_sha256": config["eligibility_set_sha256"],
            "direction": "long",
            "entry_delay": 1,
            "horizon": 20,
            "take_profit": 0.1,
            "stop_loss": 0.05,
            "slots": 10,
            "fee": 0.005,
        },
        "documentation": {
            "path": RESULTS_RELATIVE.as_posix(),
            "sha256": sha256_file(results_path),
            "matches_frozen_metadata": True,
        },
    }
    report["sha256"] = payload_sha256(report)
    return report


def validate_baseline(value: Mapping[str, Any]) -> None:
    if value.get("schema") != BASELINE_SCHEMA or value.get("status") != "ready":
        raise T3V2PreparationError("baseline schema/status mismatch")
    if value.get("sha256") != payload_sha256(value):
        raise T3V2PreparationError("baseline payload SHA-256 mismatch")
    if value.get("read_only") is not True or value.get("prospective_outcome_accessed") is not False:
        raise T3V2PreparationError("baseline must remain read-only and outcome-free")


def _committed_files(
    root: Path, suffix: str, *, ref: str = "HEAD",
) -> Iterable[tuple[str, str]]:
    names = _git(root, "ls-tree", "-r", "--name-only", ref).decode("utf-8").splitlines()
    for name in sorted(value for value in names if value.endswith(suffix)):
        try:
            payload = _git(root, "show", f"{ref}:{name}").decode("utf-8")
        except UnicodeDecodeError:
            continue
        yield name, payload


def inspect_invest_lab_dependency(
    invest_lab_root: str | Path,
    *,
    expected_commit: str | None = PINNED_JUDGE_COMMIT,
) -> dict[str, Any]:
    """Inspect committed source/OpenSpec metadata without importing the sibling repo."""
    root = Path(invest_lab_root).resolve()
    if not (root / ".git").exists():
        raise T3V2PreparationError("invest_lab root is not a git checkout")
    head = _git(root, "rev-parse", "HEAD").decode("ascii").strip()
    inspect_commit = head
    if expected_commit is not None:
        ancestor = subprocess.run(
            ("git", "merge-base", "--is-ancestor", expected_commit, head),
            cwd=root, capture_output=True, check=False,
        )
        if ancestor.returncode == 0:
            inspect_commit = expected_commit
    found_symbols: set[str] = set()
    source_text: list[str] = []
    for name, text in _committed_files(root, ".py", ref=inspect_commit):
        try:
            tree = ast.parse(text, filename=name)
        except SyntaxError:
            continue
        source_text.append(text)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                found_symbols.add(node.name)
    combined_source = "\n".join(source_text)

    openspec_text = "\n".join(
        text for name, text in _committed_files(root, ".md", ref=inspect_commit)
        if name.startswith("openspec/")
    )
    has_independent_change = (
        "adjudicate_external_portfolio" in openspec_text
        and "within_day_rank_preserving_portfolio_replay/v1" in openspec_text
    )

    checks = {
        name: symbol in found_symbols for name, symbol in REQUIRED_INVEST_LAB_SYMBOLS.items()
    }
    checks.update(
        {
            name: token in combined_source
            for name, token in REQUIRED_INVEST_LAB_SCHEMA_TOKENS.items()
        }
    )
    checks["independent_openspec_change"] = has_independent_change
    checks["pinned_commit"] = expected_commit is None or inspect_commit == expected_commit
    missing = sorted(name for name, ok in checks.items() if not ok)
    report: dict[str, Any] = {
        "schema": DEPENDENCY_REPORT_SCHEMA,
        "status": "ready" if not missing else "blocked",
        "dependency": "invest_lab",
        "invest_lab_commit": inspect_commit,
        "expected_invest_lab_commit": expected_commit,
        "checks": dict(sorted(checks.items())),
        "missing_capabilities": missing,
        "pooled_fallback_permitted": False,
        "prospective_outcome_accessed": False,
    }
    report["sha256"] = payload_sha256(report)
    return report


def dependency_blocker(report: Mapping[str, Any]) -> dict[str, Any]:
    if report.get("schema") != DEPENDENCY_REPORT_SCHEMA:
        raise T3V2PreparationError("dependency report schema mismatch")
    if report.get("status") != "blocked" or not report.get("missing_capabilities"):
        raise T3V2PreparationError("cannot create a blocker from a ready dependency")
    blocker: dict[str, Any] = {
        "schema": BLOCKER_SCHEMA,
        "status": "blocked",
        "blocker_code": BLOCKER_CODE,
        "dependency": "invest_lab",
        "invest_lab_commit": report["invest_lab_commit"],
        "dependency_report_sha256": report["sha256"],
        "missing_capabilities": report["missing_capabilities"],
        "prohibited_fallback": "adjudicate_external_signal_pooled",
        "next_action": "land an independent invest_lab portfolio judge OpenSpec change",
        "prospective_outcome_accessed": False,
    }
    blocker["sha256"] = payload_sha256(blocker)
    return blocker


def validate_dependency_report(value: Mapping[str, Any]) -> None:
    if value.get("schema") != DEPENDENCY_REPORT_SCHEMA:
        raise T3V2PreparationError("dependency report schema mismatch")
    if value.get("status") not in {"ready", "blocked"}:
        raise T3V2PreparationError("dependency report status mismatch")
    missing = value.get("missing_capabilities")
    if not isinstance(missing, list) or missing != sorted(set(missing)):
        raise T3V2PreparationError("dependency missing-capability exact-set is invalid")
    if (value["status"] == "ready") == bool(missing):
        raise T3V2PreparationError("dependency status and missing capabilities conflict")
    if value.get("pooled_fallback_permitted") is not False:
        raise T3V2PreparationError("pooled fallback must remain forbidden")
    if value.get("sha256") != payload_sha256(value):
        raise T3V2PreparationError("dependency report SHA-256 mismatch")


def validate_blocker(value: Mapping[str, Any], report: Mapping[str, Any]) -> None:
    validate_dependency_report(report)
    if (
        value.get("schema") != BLOCKER_SCHEMA
        or value.get("status") != "blocked"
        or value.get("blocker_code") != BLOCKER_CODE
    ):
        raise T3V2PreparationError("dependency blocker identity mismatch")
    if value.get("dependency_report_sha256") != report.get("sha256"):
        raise T3V2PreparationError("blocker does not bind dependency report")
    if value.get("missing_capabilities") != report.get("missing_capabilities"):
        raise T3V2PreparationError("blocker missing-capability exact-set mismatch")
    if value.get("prohibited_fallback") != "adjudicate_external_signal_pooled":
        raise T3V2PreparationError("blocker does not prohibit pooled fallback")
    if value.get("sha256") != payload_sha256(value):
        raise T3V2PreparationError("blocker SHA-256 mismatch")


def publish_no_clobber(value: Mapping[str, Any], destination: str | Path) -> None:
    """Atomically publish a deterministic report, refusing conflicting bytes."""
    target = Path(destination)
    payload = _canonical_bytes(value)
    if target.exists():
        if target.is_file() and target.read_bytes() == payload:
            return
        raise T3V2PreparationError(f"refusing to overwrite existing evidence: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, raw_temp = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    temp = Path(raw_temp)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def run_dependency_gate(
    invest_lab_root: str | Path,
    *,
    dependency_output: str | Path,
    blocker_output: str | Path,
    expected_commit: str | None = PINNED_JUDGE_COMMIT,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Publish the dependency result and automatically emit a blocker on failure."""
    report = inspect_invest_lab_dependency(
        invest_lab_root, expected_commit=expected_commit
    )
    validate_dependency_report(report)
    publish_no_clobber(report, dependency_output)
    if report["status"] == "ready":
        return report, None
    blocker = dependency_blocker(report)
    validate_blocker(blocker, report)
    publish_no_clobber(blocker, blocker_output)
    return report, blocker


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    baseline = subparsers.add_parser("baseline")
    baseline.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    dependency = subparsers.add_parser("dependency")
    dependency.add_argument("--invest-lab-root", type=Path, default=REPO_ROOT.parent / "invest_lab")
    dependency.add_argument("--dependency-output", type=Path)
    dependency.add_argument("--blocker-output", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "baseline":
        report = build_trial29_baseline(args.repo_root)
    else:
        if (args.dependency_output is None) != (args.blocker_output is None):
            raise T3V2PreparationError(
                "dependency-output and blocker-output must be provided together"
            )
        if args.dependency_output is None:
            report = inspect_invest_lab_dependency(args.invest_lab_root)
        else:
            report, _ = run_dependency_gate(
                args.invest_lab_root,
                dependency_output=args.dependency_output,
                blocker_output=args.blocker_output,
            )
    print(_canonical_bytes(report).decode("utf-8"), end="")
    return 0 if report["status"] == "ready" else 2


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "BASELINE_ARTIFACT",
    "BASELINE_SCHEMA",
    "BLOCKER_CODE",
    "BLOCKER_SCHEMA",
    "BLOCKER_ARTIFACT",
    "DEPENDENCY_ARTIFACT",
    "DEPENDENCY_READY_ARTIFACT",
    "DEPENDENCY_REPORT_SCHEMA",
    "T3V2PreparationError",
    "build_trial29_baseline",
    "dependency_blocker",
    "inspect_invest_lab_dependency",
    "payload_sha256",
    "publish_no_clobber",
    "run_dependency_gate",
    "validate_baseline",
    "validate_blocker",
    "validate_dependency_report",
]
