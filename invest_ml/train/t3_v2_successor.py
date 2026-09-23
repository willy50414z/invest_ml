"""Outcome-free identity and append-only state for the Trial 29 successor."""

from __future__ import annotations

from contextlib import AbstractContextManager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
from typing import Any, Mapping

from invest_ml.adjudicate.portfolio_contract import (
    BASE_RESEARCH_LINEAGE,
    V2_JUDGE_API,
    V2_JUDGE_SCHEMA,
    V2_NULL_METHOD,
    V2_PINNED_JUDGE_COMMIT,
    V2_PORTFOLIO_POLICY,
)
from invest_ml.train.financial_bundle import sha256_file
from invest_ml.train.t3_v2_candidate import EXPECTED_FEATURES, canonical_sha256
from invest_ml.train.t3_v2_preparation import (
    EXPECTED_BUNDLE_COMMIT,
    EXPECTED_MANIFEST_SHA256,
    EXPECTED_MODEL_FILES,
    EXPECTED_THRESHOLD,
    REPO_ROOT,
    TRIAL_ID,
    build_trial29_baseline,
)


SUCCESSOR_SCHEMA = "invest_ml.t3_v2_trial29_successor/v2"
STATE_SCHEMA = "invest_ml.t3_v2_successor_state_event/v1"
PREDECESSOR_COMMIT = "e034b223d68ee32718c8e26e7f75efb3c7900e7c"
PREDECESSOR_DIR = REPO_ROOT / "evidence/t3-v2/trial29-burned-parity"
SUCCESSOR_DIR = REPO_ROOT / "evidence/t3-v2-successor"
DEPENDENCY_BLOCKER_CODE = "invest_lab_byte_stable_judge_v2_unavailable"
PREDECESSOR_FILE_SHA256 = {
    "blocker.json": "add9e9a6efb15d2ce7a0798cf17f84e9d4bdbeca42e06db4381d8bf359ade6e7",
    "judge-equity.json": "618a3b2ee4aee058c53be23fe07e5581de68f5ea0c551bbd06926abe21b7a3f2",
    "judge-trades.json": "36dea06592641551d08a9825f42b01dcb2cc2a1068f7deff54576e5948e5bd7c",
    "legacy-equity.json": "1f5a201e4c36e50b4b3b92d2b75c2987e1cd778a50e6bae95783b6ff51aae3ba",
    "legacy-trades.json": "6f4769c184d26223c69f7b2f02ed8184140209a678d468307b9086816d7a9ed9",
    "offered-scores.json": "f9ec5cb15199b2d9136e27253f3600c3965a88082782abe5ec48352a71e35cb6",
    "result.json": "4f167f532b44a6f5f863c5d9713c10335981406735251528a87fc178184b1044",
}
EXPECTED_MODEL_SHA256 = {
    "model-seed1.txt": "fe0e37baff2223e51aa256b64360e55503975adb099c692aa56bb87a686c7ba9",
    "model-seed2.txt": "6c98c2b6a6eb559e6aa4c7ecf5b9cb9a43c00b11aba8a710674df55118e8f18a",
    "model-seed3.txt": "4306e1c7f9bbc98cd1e29bae4e9ec62412de240c3647ff1f98cc5bc92f0845bb",
    "model-seed4.txt": "ef72a76aa9ae750213057363ce89c1f010e57277bacf642f99f7da6935de8091",
    "model-seed5.txt": "b2f7e95f6cfd2850066f562294ab06d5ae385779c9843bedf1bcfe015fdb7340",
}
JUDGE_V2_PINNED_PATHS = (
    "langgraph/src/research_workflow_v3/engine/adjudicate_portfolio.py",
    "langgraph/src/research_workflow_v3/engine/adjudicate_portfolio_v2.py",
    "langgraph/src/research_workflow_v3/external_portfolio_ledger.py",
    "langgraph/src/research_workflow_v3/migrations/0006_external_portfolio_judge_identity.sql",
    "tests/test_adjudicate_external_portfolio_v2.py",
    "openspec/changes/add-byte-stable-portfolio-judge-v2/tasks.md",
)


class T3V2SuccessorError(RuntimeError):
    """The successor identity or its append-only state is not exact."""


def _git(repo: Path, *args: str) -> bytes:
    completed = subprocess.run(
        ("git", *args), cwd=repo, capture_output=True, check=False
    )
    if completed.returncode:
        raise T3V2SuccessorError(
            completed.stderr.decode("utf-8", errors="replace").strip()
            or f"git {' '.join(args)} failed"
        )
    return completed.stdout


def current_commit(repo: Path = REPO_ROOT) -> str:
    return _git(repo, "rev-parse", "HEAD").decode("ascii").strip()


def _json(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise T3V2SuccessorError(f"required regular JSON file missing: {path}")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise T3V2SuccessorError(f"cannot read JSON: {path}") from exc
    if not isinstance(value, dict):
        raise T3V2SuccessorError(f"JSON root is not an object: {path}")
    return value


def verify_predecessor() -> dict[str, Any]:
    """Verify the committed terminal exact-set before creating any successor file."""
    baseline = build_trial29_baseline()
    if baseline["trial"]["trial_count"] != "28 -> 29":
        raise T3V2SuccessorError("Trial 29 count drifted")
    actual = {
        path.name for path in PREDECESSOR_DIR.iterdir()
        if path.is_file() or path.is_symlink()
    }
    if actual != set(PREDECESSOR_FILE_SHA256):
        raise T3V2SuccessorError("predecessor physical exact-set mismatch")
    for name, expected in PREDECESSOR_FILE_SHA256.items():
        path = PREDECESSOR_DIR / name
        if path.is_symlink() or not path.is_file() or sha256_file(path) != expected:
            raise T3V2SuccessorError(f"predecessor hash mismatch: {name}")
        committed = _git(
            REPO_ROOT, "show",
            f"{PREDECESSOR_COMMIT}:{path.relative_to(REPO_ROOT).as_posix()}",
        )
        if hashlib.sha256(committed).hexdigest() != expected:
            raise T3V2SuccessorError(f"predecessor commit mismatch: {name}")
    result = _json(PREDECESSOR_DIR / "result.json")
    blocker = _json(PREDECESSOR_DIR / "blocker.json")
    if (
        result.get("status") != "candidate_identity_mismatch"
        or result.get("sha256") != "22c1f2526cc0270cb2b563ac14ab8d64357dfed9dda706e9e3bfa46006fe5213"
        or result.get("candidate", {}).get("sha256")
        != "969037d7b6af932df9b0af58137d97d7db20a7ad0d7c5a84504494655c959e04"
        or blocker.get("sha256")
        != "15c0f5d3c8075d631f78429eb0bc251f59cf62ee71e7f3f379982901dd2e2420"
        or blocker.get("parity_result_sha256") != result.get("sha256")
        or blocker.get("terminal") is not True
    ):
        raise T3V2SuccessorError("predecessor terminal backlink mismatch")
    return {"baseline": baseline, "result": result, "blocker": blocker}


def inspect_judge_v2_dependency(
    invest_lab_root: Path = REPO_ROOT.parent / "invest_lab",
) -> dict[str, Any]:
    """Inspect the landed sibling capability without reading any market outcome."""
    root = invest_lab_root.resolve()
    checks: dict[str, bool] = {}
    try:
        head = _git(root, "rev-parse", "HEAD").decode("ascii").strip()
        checks["working_tree_clean"] = not _git(root, "status", "--porcelain")
        checks["pinned_commit_ancestor"] = subprocess.run(
            ("git", "merge-base", "--is-ancestor", V2_PINNED_JUDGE_COMMIT, head),
            cwd=root,
            capture_output=True,
            check=False,
        ).returncode == 0
        checks["pinned_judge_tree_unchanged"] = subprocess.run(
            (
                "git",
                "diff",
                "--quiet",
                f"{V2_PINNED_JUDGE_COMMIT}..{head}",
                "--",
                *JUDGE_V2_PINNED_PATHS,
            ),
            cwd=root,
            capture_output=True,
            check=False,
        ).returncode == 0
        v1 = root / "langgraph/src/research_workflow_v3/engine/adjudicate_portfolio.py"
        v2 = root / "langgraph/src/research_workflow_v3/engine/adjudicate_portfolio_v2.py"
        ledger = root / "langgraph/src/research_workflow_v3/external_portfolio_ledger.py"
        migration = root / (
            "langgraph/src/research_workflow_v3/migrations/"
            "0006_external_portfolio_judge_identity.sql"
        )
        tests = root / "tests/test_adjudicate_external_portfolio_v2.py"
        tasks = root / "openspec/changes/add-byte-stable-portfolio-judge-v2/tasks.md"
        checks["v1_immutable"] = (
            v1.is_file()
            and sha256_file(v1)
            == "9d7ba8bb2ecd978848bfdda16891e016079d205e77d46bac67ae4317e0bb731a"
        )
        v2_text = v2.read_text(encoding="utf-8")
        checks["v2_api_schema"] = all(
            token in v2_text
            for token in (
                "def adjudicate_external_portfolio_v2(",
                V2_JUDGE_SCHEMA,
                V2_JUDGE_API,
                V2_NULL_METHOD,
                "def _simulate_v2(",
                "runtime_dependency_identity",
            )
        )
        checks["version_bound_registry"] = (
            ledger.is_file()
            and migration.is_file()
            and "base_research_lineage" in ledger.read_text(encoding="utf-8")
            and "judge_commit" in migration.read_text(encoding="utf-8")
        )
        test_text = tests.read_text(encoding="utf-8")
        checks["contract_tests_present"] = all(
            token in test_text
            for token in (
                "test_v2_diagnostic_is_byte_stable_across_worker_counts",
                "test_observed_and_null_share_one_simulator",
                "test_v1_source_is_immutable",
            )
        )
        task_lines = tasks.read_text(encoding="utf-8").splitlines()
        checks["openspec_tasks_complete"] = (
            any(line.startswith("- [x]") for line in task_lines)
            and not any(line.startswith("- [ ]") for line in task_lines)
        )
    except (OSError, UnicodeError, T3V2SuccessorError):
        head = "unavailable"
        checks.setdefault("working_tree_clean", False)
        checks.setdefault("pinned_commit_ancestor", False)
        checks.setdefault("pinned_judge_tree_unchanged", False)
    missing = sorted(name for name, passed in checks.items() if not passed)
    report: dict[str, Any] = {
        "schema": "invest_ml.t3_v2_successor_judge_dependency/v1",
        "status": "ready" if not missing else "blocked",
        "invest_lab_commit": head,
        "expected_commit": V2_PINNED_JUDGE_COMMIT,
        "checks": dict(sorted(checks.items())),
        "missing_capabilities": missing,
        "fallback_v1_permitted": False,
        "prospective_outcome_accessed": False,
    }
    report["sha256"] = canonical_sha256(report)
    return report


def dependency_blocker(report: Mapping[str, Any]) -> dict[str, Any]:
    if report.get("status") != "blocked":
        raise T3V2SuccessorError("cannot block a ready judge v2 dependency")
    blocker: dict[str, Any] = {
        "schema": "invest_ml.t3_v2_successor_blocker/v1",
        "status": "blocked",
        "blocker_code": DEPENDENCY_BLOCKER_CODE,
        "dependency_report_sha256": report["sha256"],
        "missing_capabilities": report["missing_capabilities"],
        "prohibited_actions": ["parity", "storage_upload", "family_reservation", "cutover"],
        "prospective_outcome_accessed": False,
    }
    blocker["sha256"] = canonical_sha256(blocker)
    return blocker


def build_successor_candidate(*, producer_commit: str) -> dict[str, Any]:
    predecessor = verify_predecessor()
    old = predecessor["result"]["candidate"]
    baseline = predecessor["baseline"]
    if producer_commit != current_commit():
        raise T3V2SuccessorError("producer commit is not the current checkout")
    candidate: dict[str, Any] = {
        "schema": SUCCESSOR_SCHEMA,
        "trial_id": TRIAL_ID,
        "trial_number": 29,
        "counts_as_trial": False,
        "refit_performed": False,
        "prospective_outcome_accessed": False,
        "ml_identity": {
            "predecessor_candidate_sha256": old["sha256"],
            "composite_policy_sha256": old["composite_policy_sha256"],
            "bundle_commit": EXPECTED_BUNDLE_COMMIT,
            "bundle_manifest_sha256": EXPECTED_MANIFEST_SHA256,
            "model_order": list(EXPECTED_MODEL_FILES),
            "model_sha256": {
                name: baseline["bundle"]["file_sha256"][name]
                for name in EXPECTED_MODEL_FILES
            },
            "feature_order": list(EXPECTED_FEATURES),
            "threshold": EXPECTED_THRESHOLD,
            "missing_policy": "price_complete_financial_native_nan/v1",
            "eligibility_set_sha256": baseline["policy"][
                "financial_eligibility_set_sha256"
            ],
            "universe_members_sha256": baseline["policy"]["universe_members_sha256"],
            "portfolio_policy": V2_PORTFOLIO_POLICY,
        },
        "predecessor_terminal": {
            "commit": PREDECESSOR_COMMIT,
            "result_payload_sha256": predecessor["result"]["sha256"],
            "blocker_payload_sha256": predecessor["blocker"]["sha256"],
            "physical_file_sha256": dict(PREDECESSOR_FILE_SHA256),
        },
        "judge": {
            "api": V2_JUDGE_API,
            "schema": V2_JUDGE_SCHEMA,
            "commit": V2_PINNED_JUDGE_COMMIT,
            "null_method": V2_NULL_METHOD,
            "arithmetic_identity": "legacy_byte_order/v1",
        },
        "producer": {
            "commit": producer_commit,
            "schema": "invest_ml.t3_v2_successor_producer/v1",
            "outcome_free": True,
        },
        "family_contract": {
            "base_research_lineage": BASE_RESEARCH_LINEAGE,
            "candidate_version": "successor-v2",
            "judge_version_resets_denominator": False,
        },
    }
    candidate["sha256"] = canonical_sha256(candidate)
    return candidate


def validate_successor_candidate(value: Mapping[str, Any]) -> None:
    required = {
        "schema", "trial_id", "trial_number", "counts_as_trial",
        "refit_performed", "prospective_outcome_accessed", "ml_identity",
        "predecessor_terminal", "judge", "producer", "family_contract", "sha256",
    }
    if set(value) != required:
        raise T3V2SuccessorError("successor candidate keys mismatch")
    ml = value.get("ml_identity")
    predecessor = value.get("predecessor_terminal")
    judge = value.get("judge")
    producer = value.get("producer")
    family = value.get("family_contract")
    if not all(isinstance(item, Mapping) for item in (ml, predecessor, judge, producer, family)):
        raise T3V2SuccessorError("successor nested identity is invalid")
    if (
        value["schema"] != SUCCESSOR_SCHEMA
        or value["trial_id"] != TRIAL_ID
        or value["trial_number"] != 29
        or value["counts_as_trial"] is not False
        or value["refit_performed"] is not False
        or value["prospective_outcome_accessed"] is not False
        or ml.get("predecessor_candidate_sha256")
        != "969037d7b6af932df9b0af58137d97d7db20a7ad0d7c5a84504494655c959e04"
        or ml.get("bundle_commit") != EXPECTED_BUNDLE_COMMIT
        or ml.get("bundle_manifest_sha256") != EXPECTED_MANIFEST_SHA256
        or ml.get("model_order") != list(EXPECTED_MODEL_FILES)
        or ml.get("model_sha256") != EXPECTED_MODEL_SHA256
        or ml.get("feature_order") != list(EXPECTED_FEATURES)
        or ml.get("threshold") != EXPECTED_THRESHOLD
        or ml.get("missing_policy") != "price_complete_financial_native_nan/v1"
        or ml.get("eligibility_set_sha256")
        != "21fb0429b48325d112ad3a06c71739265a981202a41c5a6ce880043b5928cf6a"
        or ml.get("universe_members_sha256")
        != "1fee77d73dedfc7209e01ab5c95716d172b9c44361061e86a1b898a0e0d77f58"
        or ml.get("portfolio_policy") != V2_PORTFOLIO_POLICY
        or predecessor.get("commit") != PREDECESSOR_COMMIT
        or predecessor.get("physical_file_sha256") != PREDECESSOR_FILE_SHA256
        or judge != {
            "api": V2_JUDGE_API,
            "schema": V2_JUDGE_SCHEMA,
            "commit": V2_PINNED_JUDGE_COMMIT,
            "null_method": V2_NULL_METHOD,
            "arithmetic_identity": "legacy_byte_order/v1",
        }
        or producer.get("outcome_free") is not True
        or not isinstance(producer.get("commit"), str)
        or len(producer["commit"]) != 40
        or family != {
            "base_research_lineage": BASE_RESEARCH_LINEAGE,
            "candidate_version": "successor-v2",
            "judge_version_resets_denominator": False,
        }
    ):
        raise T3V2SuccessorError("successor candidate identity mismatch")
    unsigned = dict(value)
    digest = unsigned.pop("sha256")
    if digest != canonical_sha256(unsigned):
        raise T3V2SuccessorError("successor candidate SHA-256 mismatch")


def successor_lock_path(repo: Path = REPO_ROOT) -> Path:
    common = Path(_git(repo, "rev-parse", "--git-common-dir").decode("utf-8").strip())
    if not common.is_absolute():
        common = (repo / common).resolve()
    return common / "invest-ml-t3-v2-successor-coordinator.lock"


class SuccessorCoordinatorLock(AbstractContextManager["SuccessorCoordinatorLock"]):
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or successor_lock_path()
        self._handle = None

    def __enter__(self) -> "SuccessorCoordinatorLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open("a+", encoding="utf-8", newline="")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            handle.close()
            raise T3V2SuccessorError("successor coordinator is already active") from exc
        handle.seek(0)
        handle.truncate()
        handle.write(f"pid={os.getpid()}\n")
        handle.flush()
        self._handle = handle
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        if self._handle is not None:
            fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
            self._handle.close()
            self._handle = None


def _canonical_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode(
        "utf-8"
    )


def publish_exact_set(root: Path, files: Mapping[str, Any]) -> dict[str, str]:
    """Atomically publish or reconcile a regular-file exact set in a new namespace."""
    root = root.resolve()
    legacy = PREDECESSOR_DIR.resolve()
    if root == legacy or legacy in root.parents:
        raise T3V2SuccessorError("successor publisher cannot write to v1 namespace")
    if not files:
        raise T3V2SuccessorError("published exact-set cannot be empty")
    payloads: dict[str, bytes] = {}
    for name, value in files.items():
        if Path(name).name != name or name in {".", ".."}:
            raise T3V2SuccessorError(f"invalid artifact basename: {name}")
        payloads[name] = value if isinstance(value, bytes) else _canonical_bytes(value)
    root.mkdir(parents=True, exist_ok=True)
    actual = {p.name for p in root.iterdir() if p.is_file() or p.is_symlink()}
    if actual:
        if actual != set(payloads):
            raise T3V2SuccessorError("existing artifact exact-set mismatch")
        for name, payload in payloads.items():
            path = root / name
            if path.is_symlink() or not path.is_file() or path.read_bytes() != payload:
                raise T3V2SuccessorError(f"existing artifact bytes differ: {name}")
    else:
        for name, payload in payloads.items():
            target = root / name
            fd, raw = tempfile.mkstemp(prefix=f".{name}.", dir=root)
            temp = Path(raw)
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(payload)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp, target)
            finally:
                temp.unlink(missing_ok=True)
    return {name: hashlib.sha256(payload).hexdigest() for name, payload in payloads.items()}


_TRANSITIONS = {
    None: {"identity_sealed"},
    "identity_sealed": {"parity_started"},
    "parity_started": {
        "parity_passed", "candidate_identity_mismatch", "parity_execution_ambiguous",
    },
    "parity_passed": {"infrastructure_preflight_started"},
    "infrastructure_preflight_started": {"blocked", "infrastructure_ready"},
    "infrastructure_ready": {"reserved"},
    "reserved": {"sealed"},
    "sealed": {"waiting_for_future_holdout"},
}


def read_state(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    if path.is_symlink() or not path.is_file():
        raise T3V2SuccessorError("state ledger must be a regular file")
    events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    previous = None
    for ordinal, event in enumerate(events):
        if event.get("schema") != STATE_SCHEMA or event.get("ordinal") != ordinal:
            raise T3V2SuccessorError("state ledger schema/ordinal mismatch")
        if event.get("state") not in _TRANSITIONS.get(previous, set()):
            raise T3V2SuccessorError("illegal successor state transition")
        unsigned = dict(event)
        digest = unsigned.pop("sha256", None)
        if digest != canonical_sha256(unsigned):
            raise T3V2SuccessorError("state event SHA-256 mismatch")
        previous = event["state"]
    return events


def append_state(path: Path, state: str, *, candidate_sha256: str, evidence: Mapping[str, Any]) -> dict[str, Any]:
    events = read_state(path)
    previous = events[-1]["state"] if events else None
    if state not in _TRANSITIONS.get(previous, set()):
        raise T3V2SuccessorError(f"illegal successor state transition: {previous} -> {state}")
    event: dict[str, Any] = {
        "schema": STATE_SCHEMA,
        "ordinal": len(events),
        "state": state,
        "candidate_sha256": candidate_sha256,
        "evidence": dict(evidence),
    }
    event["sha256"] = canonical_sha256(event)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="") as handle:
        handle.write(json.dumps(event, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    return event


__all__ = [
    "DEPENDENCY_BLOCKER_CODE",
    "PREDECESSOR_COMMIT", "PREDECESSOR_DIR", "PREDECESSOR_FILE_SHA256",
    "STATE_SCHEMA", "SUCCESSOR_DIR", "SUCCESSOR_SCHEMA", "SuccessorCoordinatorLock",
    "T3V2SuccessorError", "append_state", "build_successor_candidate",
    "current_commit", "dependency_blocker", "inspect_judge_v2_dependency",
    "publish_exact_set", "read_state", "successor_lock_path",
    "validate_successor_candidate", "verify_predecessor",
]
