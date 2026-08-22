"""Deterministic gates: CLAUDE.md's 生死線, enforced by code rather than prompt.

The workflow's whole premise is that flow is decided by Python, not by asking an
agent nicely.  These are the invest_ml-specific instances of that.  They run
after the developer reports IMPLEMENTATION_COMPLETE and BEFORE routing, and they
obey the guard rule from the skill:

    a gate may only REDIRECT a legal transition to HUMAN_REQUIRED or FAILED.
    It may never widen the legal set, and it is never encoded in TRANSITIONS.

Three layers, deliberately different in kind:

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

What layer 1 is NOT: proof that a change does not leak.  No static rule can
decide that — the honest check is ``invest_ml.feature.leakage.leakage_audit``
at runtime plus a human on the ledger.  Layer 1 is a lint over the handful of
edits whose cost is unrecoverable; treating it as more would be false comfort.
"""

from __future__ import annotations

import ast
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping, Optional, Sequence, Tuple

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

#: Touching either earns a code review regardless of the global flag.
CODE_REVIEW_TRIGGERS = ("invest_ml/feature/", "invest_ml/train/")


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
    """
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


# ── layer 2 ──────────────────────────────────────────────────────────


def run_research_suite(
    *, repo_root: Path = REPO_ROOT, tail_lines: int = 25
) -> Tuple[bool, str]:
    """Run the research test suite.  Returns ``(green, tail_of_output)``."""
    try:
        proc = subprocess.run(
            RESEARCH_SUITE_CMD,
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=RESEARCH_SUITE_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return False, f"the suite did not finish within {RESEARCH_SUITE_TIMEOUT:.0f}s"
    out = (proc.stdout + proc.stderr).strip().splitlines()
    return proc.returncode == 0, "\n".join(out[-tail_lines:])


# ── the composed gate ────────────────────────────────────────────────


def evaluate(
    base_ref: str,
    *,
    repo_root: Path = REPO_ROOT,
    invest_lab_baseline: Optional[str] = None,
    run_suite: bool = True,
) -> GateReport:
    """Run layers 1 and 2 over the work done since *base_ref*.

    Layer 0 is asserted at startup (:func:`assert_booking_unreachable`) rather
    than here — a credential check is worthless once the work is already done.
    """
    changed = changed_files(base_ref, repo_root=repo_root)
    hits, needs_review = scan_diff(
        changed, repo_root=repo_root, invest_lab_baseline=invest_lab_baseline
    )

    suite_ok: Optional[bool] = None
    tail = ""
    if run_suite:
        suite_ok, tail = run_research_suite(repo_root=repo_root)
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

    return GateReport(
        changed=changed,
        hits=hits,
        needs_code_review=needs_review,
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


__all__ = [
    "BookingReachable",
    "GateHit",
    "GateReport",
    "assert_booking_unreachable",
    "changed_files",
    "evaluate",
    "invest_lab_fingerprint",
    "run_research_suite",
    "scan_diff",
]
