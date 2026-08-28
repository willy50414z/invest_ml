"""Deterministic gates: CLAUDE.md's 生死線, enforced by code rather than prompt.

The workflow's whole premise is that flow is decided by Python, not by asking an
agent nicely.  These are the invest_ml-specific instances of that.  They run
after the developer reports IMPLEMENTATION_COMPLETE and BEFORE routing, and they
obey the guard rule from the skill:

    a gate may only REDIRECT a legal transition to HUMAN_REQUIRED or FAILED.
    It may never widen the legal set, and it is never encoded in TRANSITIONS.

Four layers, deliberately different in kind:

**Layer 0 — environment.**  Booking a verdict into invest_lab's online-FDR
registry needs ``REGISTRY_DB_URL``; ``registry_db.load_registry_db_config``
reads it from the environment and nowhere else.  Agent terminals are launched
without it, so spending alpha is not something an agent can do by deciding to —
it needs a credential only a human shell has.  This is the only layer an agent
cannot argue with, which is why the most expensive action sits behind it.

**Layer 1 — diff scan.**  What the change actually touched.  Catches the
irreversible-by-accident cases: re-freezing the research universe, editing the
trial ledger, reimplementing the judge inside invest_ml, writing into the
sibling repo.

**Layer 2 — the research suite.**  ``pytest -q`` over ``tests/`` (pyproject
pins ``testpaths``), which carries the real leakage checks.

**Layer 3 — director verification.**  Checks the deterministic parts of what a
director used to catch by eye after each run: polluted AGENTS.md, shrinking
test counts, unexpected scratch files, missing docs sync, and trial ledger
accounting.

What layer 1 is NOT: proof that a change does not leak.  No static rule can
decide that — the honest check is ``invest_ml.feature.leakage.leakage_audit``
at runtime plus a human on the ledger.  Layer 1 is a lint over the handful of
edits whose cost is unrecoverable; treating it as more would be false comfort.
"""

from __future__ import annotations

import argparse
import ast
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping, Optional, Sequence, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

from config import (
    INVEST_LAB_ROOT,
    REPO_ROOT,
    RESEARCH_SUITE_CMD,
    RESEARCH_SUITE_TIMEOUT,
)
from contract import State

HUMAN_REQUIRED = "HUMAN_REQUIRED"
FAILED = "FAILED"

# ── the rules ────────────────────────────────────────────────────────

#: Re-freezing the universe invalidates every verdict pinned to the old digest.
#: A-1 (a booked finalist whose frozen artifact vanished) is what this costs.
FROZEN_UNIVERSE_DIR = "universe/"

#: The trial ledger IS the multiple-testing record; an agent editing it is
#: editing the accounting, not the code.
LEDGER_PATHS = ("invest_ml/train/ledger.py",)

#: Redefining any of these inside invest_ml is CLAUDE.md's first clause broken:
#: outcome/null/metrics belong to invest_lab, and a second implementation means
#: the two research paths stop sharing a judge.
JUDGE_FUNCTIONS = (
    "compute_outcomes",
    "compute_metrics",
    "build_return_pool",
    "matched_n_pvalue",
    "adjudicate_external_signal",
)

#: The dependency boundary, mirrored from tests/test_dependency_boundary.py so a
#: run fails with a specific reason instead of an opaque red suite.
FORBIDDEN_IMPORTS = ("langgraph", "httpx", "cao_client", "cao_state", "reconcile")

#: Touching any of these earns a code review regardless of the global flag.
CODE_REVIEW_TRIGGERS = (
    "invest_ml/feature/",
    "invest_ml/train/",
    "tools/orchestrator/gates.py",
)

#: Sentinel for "the caller tried to establish a pytest-count baseline and
#: failed". ``None`` remains the explicit opt-out value.
INVALID_TEST_BASELINE = -1

_CAO_MEMORY_MARKER = re.compile(r"<!--\s*cao-memory|<cao-memory>")
_INDEPENDENT_REVIEW_GATES = {"frozen-universe", "trial-ledger"}
_FAKE_GATE_NAME = re.compile(r"^(assert_|enforce_).+|.*_gate$")


class BookingReachable(RuntimeError):
    """Layer 0 failed: the run could reach the online-FDR registry."""


@dataclass(frozen=True)
class GateHit:
    gate: str
    severity: str
    detail: str

    def __str__(self) -> str:  # what lands in the run digest
        return f"[{self.severity}] {self.gate}: {self.detail}"


@dataclass(frozen=True)
class GateReport:
    changed: Tuple[str, ...] = ()
    hits: Tuple[GateHit, ...] = ()
    needs_code_review: bool = False
    needs_independent_review: bool = False
    independent_review_reasons: Tuple[str, ...] = ()
    suite_ok: Optional[bool] = None
    suite_tail: str = ""

    @property
    def redirect(self) -> Optional[State]:
        """The state routing must be redirected to, or None to route normally."""
        if any(h.severity == FAILED for h in self.hits):
            return State.FAILED
        if self.hits:
            return State.HUMAN_REQUIRED
        return None

    def summary(self) -> str:
        head = f"{len(self.changed)} file(s) changed"
        if self.suite_ok is not None:
            head += f"; suite {'green' if self.suite_ok else 'RED'}"
        if not self.hits:
            return head + "; no gate hits"
        return head + "; " + " | ".join(str(h) for h in self.hits)


# ── layer 0 ──────────────────────────────────────────────────────────


def assert_booking_unreachable(
    env: Optional[Mapping[str, str]] = None, *, repo_root: Path = REPO_ROOT
) -> None:
    """Refuse to start a run that could book a verdict.

    Checked at graph startup, not at the gate: by the time a developer has
    written code it is far too late to discover the process was carrying a
    registry credential the whole time.
    """
    environ = os.environ if env is None else env
    if (environ.get("REGISTRY_DB_URL") or "").strip():
        raise BookingReachable(
            "REGISTRY_DB_URL is set in this process, so an agent could book a "
            "verdict into the online-FDR family. Booking spends alpha and is a "
            "human action: unset it and run the booking yourself, in your own "
            "shell, after reading the verdict."
        )
    # Every dotenv at the repo root, not just ".env": `langgraph dev` loads the
    # file named by langgraph.json (.env.langgraph here), and an agent with a
    # shell can source any of them.
    for dotenv in sorted(Path(repo_root).glob(".env*")):
        if not dotenv.is_file():
            continue
        line = _assigns_registry_url(dotenv.read_text(encoding="utf-8", errors="replace"))
        if line:
            raise BookingReachable(
                f"{dotenv}:{line} defines REGISTRY_DB_URL. An agent with a shell "
                "can source it, which puts the registry back within reach of the run."
            )


_REGISTRY_ASSIGNMENT = re.compile(
    r"^\s*(?:export\s+)?REGISTRY_DB_URL\s*=\s*(?P<value>\S.*)$"
)


def _assigns_registry_url(text: str) -> int:
    """1-based line number of a real assignment, or 0.

    A substring search is not good enough, and the false positive is not
    hypothetical: ``.env.langgraph`` documents in a COMMENT that the variable is
    deliberately absent, and a naive check fired on its own documentation. A
    gate that cries wolf gets switched off, and then it protects nothing — so
    this insists on an actual assignment with a non-empty value.
    """
    for n, raw in enumerate(text.splitlines(), start=1):
        if raw.lstrip().startswith("#"):
            continue
        match = _REGISTRY_ASSIGNMENT.match(raw)
        if match and match.group("value").strip().strip("\"'"):
            return n
    return 0


# ── layer 1 ──────────────────────────────────────────────────────────


def changed_files(base_ref: str, *, repo_root: Path = REPO_ROOT) -> Tuple[str, ...]:
    """Repo-relative paths changed since *base_ref*, including untracked files.

    Untracked matters: a new module that reimplements the judge has no diff
    against the base, and dropping it would be the one omission that makes the
    scan worthless.

    An unresolvable *base_ref* raises ``ValueError`` rather than reporting an
    empty diff: a gate that turns "the baseline itself is broken" into "zero
    files changed, no hits" is a fail-open, and fail-closed is the point.
    """
    if not _git(repo_root, "rev-parse", "--verify", f"{base_ref}^{{commit}}"):
        raise ValueError(f"base_ref does not resolve to a commit: {base_ref!r}")
    tracked = _git(repo_root, "diff", "--name-only", base_ref)
    untracked = _git(repo_root, "ls-files", "--others", "--exclude-standard")
    return tuple(sorted({p for p in (tracked + untracked) if p}))


def invest_lab_fingerprint(*, root: Path = INVEST_LAB_ROOT) -> str:
    """A cheap snapshot of the sibling repo's dirty state.

    Taken at run start and compared at the gate.  Comparing to *baseline*
    rather than to "clean" is what keeps a pre-existing edit of yours from
    being blamed on the run.
    """
    if not (Path(root) / ".git").exists():
        return "absent"
    return "\n".join(_git(Path(root), "status", "--porcelain"))


def scan_diff(
    changed: Sequence[str],
    *,
    repo_root: Path = REPO_ROOT,
    invest_lab_baseline: Optional[str] = None,
) -> Tuple[Tuple[GateHit, ...], bool]:
    """Apply the layer-1 rules.  Returns ``(hits, needs_code_review)``."""
    hits: list[GateHit] = []

    frozen = [p for p in changed if p.startswith(FROZEN_UNIVERSE_DIR) and p.endswith(".json")]
    if frozen:
        hits.append(
            GateHit(
                "frozen-universe",
                HUMAN_REQUIRED,
                f"{', '.join(frozen)} changed. Re-freezing the research universe "
                "moves the digest every pinned verdict is verified against; it is "
                "a human act, not an implementation detail.",
            )
        )

    ledger = [p for p in changed if p in LEDGER_PATHS]
    if ledger:
        hits.append(
            GateHit(
                "trial-ledger",
                HUMAN_REQUIRED,
                f"{', '.join(ledger)} changed. The ledger is the multiple-testing "
                "record; changing how trials are counted changes what the FDR "
                "accounting means.",
            )
        )

    if invest_lab_baseline is not None:
        now = invest_lab_fingerprint()
        if now != invest_lab_baseline:
            hits.append(
                GateHit(
                    "sibling-repo",
                    HUMAN_REQUIRED,
                    "invest_lab's working tree changed during this run. "
                    "Adjudication lives there and this workflow does not own it.",
                )
            )

    judges, imports = _scan_sources(changed, repo_root=repo_root)
    if judges:
        hits.append(
            GateHit(
                "judge-reimplemented",
                HUMAN_REQUIRED,
                "; ".join(judges)
                + ". outcome/null/metrics belong to invest_lab — a second "
                "implementation here means the two research paths stop sharing "
                "a judge (CLAUDE.md, first rule).",
            )
        )
    if imports:
        hits.append(
            GateHit(
                "dependency-boundary",
                FAILED,
                "; ".join(imports)
                + ". The research package may not depend on the development "
                "orchestrator, or langgraph lands in the adjudication install "
                "closure.",
            )
        )

    needs_review = any(p.startswith(CODE_REVIEW_TRIGGERS) for p in changed)
    return tuple(hits), needs_review


def _scan_sources(
    changed: Iterable[str], *, repo_root: Path
) -> Tuple[list[str], list[str]]:
    """AST-scan changed invest_ml sources for judge redefinitions and bad imports.

    AST rather than grep: the word ``compute_metrics`` in a docstring explaining
    that invest_lab owns it must not fire the gate.  A gate that cries wolf gets
    switched off, and then it protects nothing.
    """
    judges: list[str] = []
    imports: list[str] = []
    for rel in changed:
        if not rel.startswith("invest_ml/") or not rel.endswith(".py"):
            continue
        path = Path(repo_root) / rel
        if not path.exists():  # deleted in this change
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        except SyntaxError as exc:  # broken code is layer 2's problem, not ours
            imports.append(f"{rel} does not parse ({exc.msg})")
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name in JUDGE_FUNCTIONS:
                    judges.append(f"{rel}:{node.lineno} defines {node.name}()")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if root in FORBIDDEN_IMPORTS:
                        imports.append(f"{rel}:{node.lineno} imports {root}")
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                root = node.module.split(".")[0]
                if root in FORBIDDEN_IMPORTS:
                    imports.append(f"{rel}:{node.lineno} imports from {root}")
    return judges, imports


# ── layer 2 helpers ─────────────────────────────────────────────────


def parse_passed_count(output: str) -> Optional[int]:
    """Return pytest's final ``N passed`` count, or ``None`` if absent."""
    matches = re.findall(r"(\d+)\s+passed\b", output)
    return int(matches[-1]) if matches else None


def scan_test_regression(
    current: Optional[int], baseline: Optional[int]
) -> Tuple[GateHit, ...]:
    """Fail closed when the requested pytest-count comparison cannot be made."""
    if baseline is None:
        return ()
    if baseline == INVALID_TEST_BASELINE:
        return (
            GateHit(
                "test-count-regression",
                HUMAN_REQUIRED,
                "Startup could not establish a pytest passed-count baseline; "
                "fail closed because this run cannot prove the test count did "
                "not shrink.",
            ),
        )
    if current is None:
        return (
            GateHit(
                "test-count-regression",
                HUMAN_REQUIRED,
                "The current pytest output did not contain a parseable passed "
                "count; fail closed rather than treating it as zero or infinity.",
            ),
        )
    if current < baseline:
        return (
            GateHit(
                "test-count-regression",
                HUMAN_REQUIRED,
                f"pytest passed count dropped from {baseline} to {current}.",
            ),
        )
    return ()


# ── layer 2 ──────────────────────────────────────────────────────────


def run_research_suite(
    *, repo_root: Path = REPO_ROOT, tail_lines: int = 25
) -> Tuple[bool, str, Optional[int]]:
    """Run the research test suite. Returns ``(green, tail, passed_count)``."""
    try:
        proc = subprocess.run(
            RESEARCH_SUITE_CMD,
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=RESEARCH_SUITE_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return False, f"the suite did not finish within {RESEARCH_SUITE_TIMEOUT:.0f}s", None
    full_output = (proc.stdout + proc.stderr).strip()
    out = full_output.splitlines()
    return proc.returncode == 0, "\n".join(out[-tail_lines:]), parse_passed_count(full_output)


# ── layer 3 ──────────────────────────────────────────────────────────


def scan_agents_md(
    changed: Sequence[str], *, repo_root: Path = REPO_ROOT, base_ref: str
) -> Tuple[GateHit, ...]:
    """Block only when this diff introduces a CAO memory marker into AGENTS.md."""
    if "AGENTS.md" not in changed:
        return ()
    old_text = "\n".join(_git(repo_root, "show", f"{base_ref}:AGENTS.md"))
    new_path = Path(repo_root) / "AGENTS.md"
    new_text = new_path.read_text(encoding="utf-8") if new_path.exists() else ""
    if _CAO_MEMORY_MARKER.search(new_text) and not _CAO_MEMORY_MARKER.search(old_text):
        return (
            GateHit(
                "agents-md-cao-memory",
                HUMAN_REQUIRED,
                "AGENTS.md introduced a cao-memory marker in this diff. "
                "Conversation memory must not be promoted into the repo-wide "
                "agent contract.",
            ),
        )
    return ()


def scan_untracked_files(*, repo_root: Path = REPO_ROOT) -> Tuple[GateHit, ...]:
    """Block unexpected untracked files; notes/workflow-runs/ is the run log sink."""
    unexpected: list[str] = []
    for line in _git(repo_root, "status", "--porcelain", "--untracked-files=all"):
        if not line.startswith("?? "):
            continue
        rel = line[3:]
        if rel.startswith("notes/workflow-runs/"):
            continue
        unexpected.append(rel)
    if not unexpected:
        return ()
    return (
        GateHit(
            "unexpected-untracked-files",
            HUMAN_REQUIRED,
            "Untracked files outside notes/workflow-runs/ must be reviewed or "
            f"staged before handoff: {', '.join(sorted(unexpected))}.",
        ),
    )


def scan_docs_sync(changed: Sequence[str]) -> Tuple[GateHit, ...]:
    if any(p.startswith("invest_ml/") for p in changed) and not any(
        p.startswith("docs/") for p in changed
    ):
        return (
            GateHit(
                "docs-sync",
                HUMAN_REQUIRED,
                "invest_ml/** changed but docs/** did not. CLAUDE.md requires "
                "module changes to update the corresponding project docs.",
            ),
        )
    return ()


def scan_trial_ledger(
    changed: Sequence[str],
    *,
    repo_root: Path = REPO_ROOT,
    experiment_ran: Optional[bool] = None,
    trials_baseline_count: Optional[int] = None,
) -> Tuple[GateHit, ...]:
    """Block train changes after an experiment unless runs/trials.jsonl grew."""
    if experiment_ran is not True:
        return ()
    if not any(p.startswith("invest_ml/train/") for p in changed):
        return ()
    if trials_baseline_count is None:
        return ()
    ledger = Path(repo_root) / "runs" / "trials.jsonl"
    current = len(ledger.read_text(encoding="utf-8").splitlines()) if ledger.exists() else 0
    if current <= trials_baseline_count:
        return (
            GateHit(
                "trial-not-recorded",
                HUMAN_REQUIRED,
                "invest_ml/train/** changed and this run executed an experiment, "
                f"but runs/trials.jsonl did not grow ({current} <= {trials_baseline_count}).",
            ),
        )
    return ()


def independent_review_reasons(
    changed: Sequence[str],
    hits: Sequence[GateHit],
    *,
    repo_root: Path = REPO_ROOT,
    base_ref: str,
    current_passed: Optional[int],
    test_baseline: Optional[int],
) -> Tuple[str, ...]:
    reasons: list[str] = []
    if any(h.gate in _INDEPENDENT_REVIEW_GATES for h in hits):
        reasons.append("layer 1 touched frozen universe or trial ledger")
    if "tools/orchestrator/gates.py" in changed:
        reasons.append("tools/orchestrator/gates.py changed")
    added_gate_functions = _added_gate_like_functions(
        changed, repo_root=repo_root, base_ref=base_ref
    )
    if added_gate_functions and _test_count_did_not_increase(current_passed, test_baseline):
        reasons.append(
            "gate-like function(s) added without a higher pytest passed count: "
            + ", ".join(added_gate_functions)
        )
    return tuple(reasons)


def _test_count_did_not_increase(
    current: Optional[int], baseline: Optional[int]
) -> bool:
    if current is None or baseline is None or baseline == INVALID_TEST_BASELINE:
        return False
    return current <= baseline


def _added_gate_like_functions(
    changed: Sequence[str], *, repo_root: Path, base_ref: str
) -> Tuple[str, ...]:
    added: list[str] = []
    for rel in changed:
        if not rel.endswith(".py"):
            continue
        path = Path(repo_root) / rel
        if not path.exists():
            continue
        old_text = "\n".join(_git(repo_root, "show", f"{base_ref}:{rel}"))
        new_text = path.read_text(encoding="utf-8")
        for name in sorted(_function_names(new_text) - _function_names(old_text)):
            if _FAKE_GATE_NAME.match(name):
                added.append(f"{rel}::{name}")
    return tuple(added)


def _function_names(text: str) -> set[str]:
    try:
        tree = ast.parse(text or "")
    except SyntaxError:
        return set()
    return {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


# ── the composed gate ────────────────────────────────────────────────


def evaluate(
    base_ref: str,
    *,
    repo_root: Path = REPO_ROOT,
    invest_lab_baseline: Optional[str] = None,
    run_suite: bool = True,
    test_baseline: Optional[int] = None,
    trials_baseline_count: Optional[int] = None,
    experiment_ran: Optional[bool] = None,
) -> GateReport:
    """Run layers 1 and 2 over the work done since *base_ref*.

    Layer 0 is asserted at startup (:func:`assert_booking_unreachable`) rather
    than here — a credential check is worthless once the work is already done.
    """
    changed = changed_files(base_ref, repo_root=repo_root)
    hits, needs_review = scan_diff(
        changed, repo_root=repo_root, invest_lab_baseline=invest_lab_baseline
    )
    hits = hits + scan_agents_md(changed, repo_root=repo_root, base_ref=base_ref)
    hits = hits + scan_untracked_files(repo_root=repo_root)
    hits = hits + scan_docs_sync(changed)
    hits = hits + scan_trial_ledger(
        changed,
        repo_root=repo_root,
        experiment_ran=experiment_ran,
        trials_baseline_count=trials_baseline_count,
    )

    suite_ok: Optional[bool] = None
    tail = ""
    passed_count: Optional[int] = None
    if run_suite:
        suite_ok, tail, passed_count = run_research_suite(repo_root=repo_root)
        if not suite_ok:
            hits = hits + (
                GateHit(
                    "research-suite",
                    HUMAN_REQUIRED,
                    "pytest is red. The suite carries the leakage and "
                    "fail-closed checks, so a red run cannot be reported as "
                    "complete.",
                ),
            )
        hits = hits + scan_test_regression(passed_count, test_baseline)

    reasons = independent_review_reasons(
        changed,
        hits,
        repo_root=repo_root,
        base_ref=base_ref,
        current_passed=passed_count,
        test_baseline=test_baseline,
    )

    return GateReport(
        changed=changed,
        hits=hits,
        needs_code_review=needs_review,
        needs_independent_review=bool(reasons),
        independent_review_reasons=reasons,
        suite_ok=suite_ok,
        suite_tail=tail,
    )


def _git(cwd: Path, *args: str) -> list[str]:
    proc = subprocess.run(
        ("git", *args), cwd=str(cwd), capture_output=True, text=True, check=False
    )
    if proc.returncode != 0:
        return []
    return proc.stdout.splitlines()


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the invest_ml deterministic gates against a git diff."
    )
    parser.add_argument("--base-ref", required=True)
    parser.add_argument("--test-baseline", type=int, default=None)
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    parser.add_argument(
        "--no-suite",
        action="store_true",
        help="skip pytest and run only diff/layer-3 checks",
    )
    args = parser.parse_args(argv)

    try:
        report = evaluate(
            args.base_ref,
            repo_root=args.repo_root,
            test_baseline=args.test_baseline,
            run_suite=not args.no_suite,
        )
    except ValueError as exc:
        # Exit code 2 = the gate could not run at all. Distinct from 1 (hits),
        # and never 0 — a broken baseline must not look like a clean repo.
        print(f"gate failed closed: {exc}", file=sys.stderr)
        return 2
    print(report.summary())
    if report.hits:
        print("gate hits:")
        for hit in report.hits:
            print(f"  {hit}")
    if report.needs_independent_review:
        print("needs independent review:")
        for reason in report.independent_review_reasons:
            print(f"  - {reason}")
    return 1 if report.redirect is not None else 0


__all__ = [
    "BookingReachable",
    "GateHit",
    "GateReport",
    "INVALID_TEST_BASELINE",
    "assert_booking_unreachable",
    "changed_files",
    "evaluate",
    "independent_review_reasons",
    "invest_lab_fingerprint",
    "main",
    "parse_passed_count",
    "run_research_suite",
    "scan_agents_md",
    "scan_diff",
    "scan_docs_sync",
    "scan_test_regression",
    "scan_trial_ledger",
    "scan_untracked_files",
]


if __name__ == "__main__":
    raise SystemExit(main())
