"""Knobs for the invest_ml development workflow.

Everything a run's behaviour depends on lives here rather than inline in
``graph.py``: loop ceilings, where artifacts land, which tools each role gets,
and how the research suite is invoked.  A gate whose threshold is buried in a
node body is a gate nobody can audit.

Nothing in this module imports langgraph or httpx, so ``gates.py`` and the
tests can use it without the orchestration extra installed.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Tuple

from contract import PROVIDER, Role

# ── locations ────────────────────────────────────────────────────────

ORCHESTRATOR_DIR = Path(__file__).resolve().parent
REPO_ROOT = ORCHESTRATOR_DIR.parents[1]
PROMPTS_DIR = ORCHESTRATOR_DIR / "prompts"

#: Working area for a run.  Deliberately OUTSIDE the repo: it is noisy (prompts,
#: control files, two jsonl logs, agent scratch) and none of it should reach a
#: research commit.  What IS worth keeping is the digest ``runlog.py`` writes to
#: :data:`NOTES_RUNS_DIR`.
RUNS_ROOT = Path(
    os.environ.get(
        "INVEST_ML_WORKFLOW_RUNS",
        Path.home() / ".aws" / "cli-agent-orchestrator" / "workflow-runs",
    )
)

#: Version-controlled run digests — the research trail CLAUDE.md asks for.
NOTES_RUNS_DIR = REPO_ROOT / "notes" / "workflow-runs"

CAO_BASE_URL = os.environ.get("CAO_BASE_URL", "http://127.0.0.1:9889")

#: The interpreter the research suite runs under (also the one agents will use).
AGENT_PYTHON = REPO_ROOT / ".venv" / "bin" / "python"

#: The sibling repo that owns adjudication.  Watched, never written by a run.
INVEST_LAB_ROOT = REPO_ROOT.parent / "invest_lab"


# ── tools per role ───────────────────────────────────────────────────
#
# Passed explicitly on terminal creation, where it OVERRIDES the profile's own
# allowedTools (terminal_service.py only falls back to the profile when the
# per-call value is None).  Two consequences worth stating out loud:
#
# 1. EVERY role needs ``execute_bash``, because the reporting contract is a CLI
#    (``cao_state.py report``).  On claude_code/deepseek that list is enforced
#    natively, so omitting it would make the arbiter physically unable to file
#    its own verdict.
# 2. Therefore NO role here is genuinely read-only — a shell can write anything
#    a file tool could.  That is not an oversight; it is why gates.py exists and
#    why the diff scan, not the tool list, is what protects the frozen universe.
#
# "*" is deliberately never used: on codex it is the trigger for --yolo.

_REPORTING_TOOLS = ("fs_read", "fs_list", "execute_bash", "@cao-mcp-server")

# ── which model does what ────────────────────────────────────────────
#
# `contract.PROVIDER` is the SHARED upstream default, copied byte-identical from
# the CAO repo.  Which model plays which role is a per-project choice, so the
# project states it here and leaves that file alone — editing a copied contract
# is how two sources of truth start.
#
# The assignment is driven by two things:
#
# 1. **Separate quota pools.**  `claude_code`, `deepseek` (the Claude Code binary
#    against a DeepSeek endpoint) and `codex` bill against three different
#    accounts.  Spreading roles across them means one exhausted quota stalls one
#    part of the pipeline, not the run.  See limits.py for what happens when one
#    does run out.
# 2. **Who must not be starved.**  The supervisor sits on the critical path of
#    every worker question AND owns triage and adjudication; the developer's
#    turns are by far the longest.  Those two get pools of their own.
#
#   claude_code : code_supervisor, planner        — judgement, and the answer ladder
#   deepseek    : plan_reviewer, reviewer, arbiter — the routine review traffic
#   codex       : developer, consultant            — long implementation turns
#
# deepseek also HARD-enforces allowedTools (codex only prompts), and it reads
# CLAUDE.md rather than AGENTS.md — so the reviewers inherit the 生死線 text
# without anyone having to remember to repeat it.
PROVIDER_OVERRIDES: Dict[Role, str] = {
    Role.PLAN_REVIEWER: "deepseek",
    Role.REVIEWER: "deepseek",
}


def provider_for_role(role: Role) -> str:
    """This project's provider for *role*, defaulting to the shared contract."""
    return PROVIDER_OVERRIDES.get(role, PROVIDER[role])


#: The consultant is NOT a workflow role: it has no outcome vocabulary, appears
#: in no transition, and files nothing.  It is a second-level ``on_question``
#: handler — an information source, not a flow participant — so it is kept out
#: of ``contract.py`` entirely (that module is the shared, cross-repo contract).
#:
#: It is also the ONE role here that is genuinely read-only, and for a precise
#: reason: it never runs ``cao_state.py``, so it needs no shell.  That is what
#: makes codex's own sandbox usable for it.  ``agent-store/consultant.md``
#: carries ``codexProfile: consultant_ro``, and CAO launches
#: ``codex --profile consultant_ro`` (instead of ``codex --yolo``) whenever a
#: profile names a codexProfile and its allowed tools omit ``"*"``.
#:
#: Verified on this machine, not assumed: the session reports
#: ``sandbox: read-only``, reads invest_ml and ../invest_lab fine, and a write
#: is refused by the OS sandbox — beating the global ``danger-full-access`` and
#: the repo's ``trust_level = "trusted"``.
CONSULTANT_ROLE = "consultant"
CONSULTANT_PROVIDER = "codex"
CONSULTANT_TOOLS: Tuple[str, ...] = ("fs_read", "fs_list")

ALLOWED_TOOLS: Dict[Role, Tuple[str, ...]] = {
    Role.SUPERVISOR: _REPORTING_TOOLS,
    Role.PLANNER: _REPORTING_TOOLS + ("fs_write",),
    Role.PLAN_REVIEWER: _REPORTING_TOOLS + ("fs_write",),
    Role.ARBITER: _REPORTING_TOOLS + ("fs_write",),
    Role.DEVELOPER: _REPORTING_TOOLS + ("fs_write", "web_fetch"),
    Role.REVIEWER: _REPORTING_TOOLS + ("fs_write",),
}


@dataclass(frozen=True)
class WorkflowConfig:
    """One run's policy.  Every ceiling here redirects to HUMAN_REQUIRED."""

    task: str = ""
    run_id: str = ""

    #: Plan review → planner loops before a human is asked to look.
    max_plan_review_iterations: int = 3
    #: Code review → implementation loops.
    max_code_review_iterations: int = 2
    #: Retries of a crashed IMPLEMENTATION before escalating.
    max_retry: int = 1
    #: Bound on one agent interrogating another within a single turn.  Ten is
    #: generous on purpose: hitting it is meant to mean "this task was never
    #: specified well enough", not "you asked one question too many".  Every
    #: round still costs a real supervisor turn.
    max_questions: int = 10

    #: Seconds for one agent turn before it is treated as hung.
    turn_timeout: float = 1800.0

    #: When True (the default): a worker that parks on an interactive question
    #: has it answered by the supervisor, from the repo, and carries on.  This
    #: is the capability the whole external-orchestrator tier exists to reach —
    #: ``step()`` on CAO's script tier never surfaces a terminal_id, so it
    #: cannot see a mid-turn prompt at all.
    #:
    #: The cost is real and measured: every answered question is a genuine
    #: supervisor turn, and a live run asked its SECOND question three seconds
    #: after the first was answered.  ``max_questions`` is what keeps that from
    #: becoming an interrogation; the prompts tell workers to search the repo
    #: before asking.  Set False (``--no-interactive``) to make a question a
    #: hard, fast failure instead.
    interactive: bool = True

    #: CODE_REVIEW is off by default and turned on BY THE DIFF: touching the
    #: feature or training layer earns a review, touching docs does not.  See
    #: gates.CODE_REVIEW_TRIGGERS.
    enable_code_review: bool = False
    code_review_on_research_diff: bool = True

    #: Consult the read-only consultant when the supervisor itself answers
    #: NEEDS_HUMAN, before stopping the run for a person.  One consultation per
    #: worker question, capped per run: the ladder must stay a ladder, not a
    #: way of making the human harder to reach.
    enable_consultant: bool = True
    max_consultations: int = 10

    #: Roles whose absence at reconcile time is fatal.
    roles: Tuple[Role, ...] = tuple(Role)

    provider_for: Dict[str, str] = field(
        default_factory=lambda: {r.value: provider_for_role(r) for r in Role}
    )

    @property
    def role_names(self) -> List[str]:
        """Every profile this run needs a terminal for, consultant included."""
        names = [r.value for r in self.roles]
        if self.enable_consultant:
            names.append(CONSULTANT_ROLE)
        return names

    @property
    def providers(self) -> Dict[str, str]:
        table = dict(self.provider_for)
        if self.enable_consultant:
            table[CONSULTANT_ROLE] = CONSULTANT_PROVIDER
        return table

    @property
    def tools(self) -> Dict[str, List[str]]:
        table = {r.value: list(ALLOWED_TOOLS[r]) for r in self.roles}
        if self.enable_consultant:
            table[CONSULTANT_ROLE] = list(CONSULTANT_TOOLS)
        return table

    @property
    def run_dir(self) -> Path:
        return RUNS_ROOT / self.run_id

    @property
    def session_name(self) -> str:
        return f"invest-ml-{self.run_id}"


#: How the research suite is invoked by the layer-2 gate.  `testpaths = ["tests"]`
#: in pyproject keeps this to the research tests — the orchestrator's own suite
#: is run separately and must never be able to block a research verdict.
RESEARCH_SUITE_CMD: Tuple[str, ...] = (str(AGENT_PYTHON), "-m", "pytest", "-q")
RESEARCH_SUITE_TIMEOUT = 1800.0


__all__ = [
    "AGENT_PYTHON",
    "PROVIDER_OVERRIDES",
    "provider_for_role",
    "CONSULTANT_PROVIDER",
    "CONSULTANT_ROLE",
    "CONSULTANT_TOOLS",
    "ALLOWED_TOOLS",
    "CAO_BASE_URL",
    "INVEST_LAB_ROOT",
    "NOTES_RUNS_DIR",
    "ORCHESTRATOR_DIR",
    "PROMPTS_DIR",
    "REPO_ROOT",
    "RESEARCH_SUITE_CMD",
    "RESEARCH_SUITE_TIMEOUT",
    "RUNS_ROOT",
    "WorkflowConfig",
]
