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
# The split this project runs on:
#
#   codex / claude_code  = the two BRAINS of the pipeline
#   deepseek             = the low-threshold, high-labour work
#
#   claude_code : code_supervisor, planner        — judgement, and the answer ladder
#   codex       : plan_reviewer, reviewer, developer — review IS judgement, not labour
#   deepseek    : arbiter, consultant
#
# `arbiter` sits on deepseek because its own profile says so — see the
# "Provider / Integration Boundary" section of arbiter.md — not because
# arbitration is labour.  `consultant` is the one genuinely low-threshold,
# high-labour role here: its contract forbids judgement outright and its whole
# job is search-and-cite.
#
# The three providers bill against three separate quota pools, so one exhausted
# quota stalls part of the pipeline rather than the run.
#
# The override table is EMPTY today: every workflow role happens to agree with
# upstream.  It is kept (rather than deleted) because this is the one place to
# change an assignment, and the reasoning above is what a future reader needs.
PROVIDER_OVERRIDES: Dict[Role, str] = {}


def provider_for_role(role: Role) -> str:
    """This project's provider for *role*, defaulting to the shared contract."""
    return PROVIDER_OVERRIDES.get(role, PROVIDER[role])


#: The consultant is NOT a workflow role: it has no outcome vocabulary, appears
#: in no transition, and files nothing.  It is a second-level ``on_question``
#: handler — an information source, not a flow participant — so it is kept out
#: of ``contract.py`` entirely (that module is the shared, cross-repo contract).
#:
#: It is also the ONE role here that is genuinely read-only, and for a precise
#: reason: it never runs ``cao_state.py``, so it needs no shell — every other
#: role must have ``execute_bash`` to file its outcome, and a shell can write
#: anything.
#:
#: On deepseek that read-only-ness is enforced by CAO itself:
#: ``TOOL_MAPPING["deepseek"] = TOOL_MAPPING["claude_code"]`` and deepseek is NOT
#: in ``SOFT_ENFORCEMENT_PROVIDERS``, so ``fs_read``+``fs_list`` becomes
#: ``--disallowedTools Bash BashOutput KillShell Task Agent Monitor Edit Write
#: NotebookEdit WebFetch WebSearch`` on the Claude Code binary — the subagent
#: escape included, which CAO's own comment records as found live.
#:
#: That is the CLI's permission layer, one notch weaker than an OS sandbox.
#: ``agent-store/consultant.md`` keeps ``codexProfile: consultant_ro`` and
#: ``~/.codex/consultant_ro.config.toml`` as a documented fallback: on codex the
#: session really does report ``sandbox: read-only`` and refuse a write (verified
#: 2026-08-22, beating the global ``danger-full-access`` and the repo's
#: ``trust_level = "trusted"``).  Switch CONSULTANT_PROVIDER back to "codex" to
#: use it.
CONSULTANT_ROLE = "consultant"
CONSULTANT_PROVIDER = "deepseek"
CONSULTANT_TOOLS: Tuple[str, ...] = ("fs_read", "fs_list")

#: The adjudicator is also NOT a workflow role: it has no outcome vocabulary,
#: files no outcome, and writes only advisory facts.  It is the final rung after
#: the consultant has classified a question as "not a factual answer I can
#: provide"; what changes is what this role is allowed to answer, not what it
#: can do.  It stays read-only with the same tool surface as consultant.
#:
#: Quota tradeoff: this role runs on codex, sharing the pool with
#: plan_reviewer/reviewer/developer.  That is intentional judgement capacity,
#: but it means a codex limit can block all four.  The answer path must continue
#: to run detect_quota_block() and turn banners into NEEDS_HUMAN, never a
#: ruling; --no-adjudicator is the escape hatch.  The adjacent rungs remain on
#: different pools (claude_code -> deepseek -> codex) so a limit falls toward a
#: different provider before it reaches a person.
ADJUDICATOR_ROLE = "adjudicator"
ADJUDICATOR_PROVIDER = "codex"
ADJUDICATOR_TOOLS: Tuple[str, ...] = ("fs_read", "fs_list")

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

    #: How often to look for the agent's control file while a turn runs.  The
    #: control file — not CAO's screen-scraped status — is what says a turn
    #: succeeded, so this is the primary signal, not a fallback.
    control_poll: float = 2.0

    #: After the control file appears, how long to keep waiting for the terminal
    #: to actually settle before moving on.
    #:
    #: Not a safety margin — a specific hazard: an agent may run
    #: ``cao_state.py report`` and only THEN finish tidying up (write the last
    #: file, update a doc).  Proceeding the instant the file lands would run the
    #: gate's ``git diff`` against a half-written working tree.  Bounded, so a
    #: mis-read status costs at most this many seconds instead of failing a turn
    #: that actually succeeded.
    settle_grace: float = 60.0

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

    #: Final read-only ruling rung after the consultant declines.  Disable this
    #: to return to the older behaviour where a consultant refusal stops for a
    #: person immediately, useful when the codex quota pool is exhausted.
    enable_adjudicator: bool = True
    #: Rulings are costlier and more consequential than fact-finding, so they
    #: have their own cap in addition to max_consultations.
    max_rulings: int = 3

    #: Add an advisory read-only factcheck to deterministic-gate interrupt
    #: payloads.  It never routes and never suppresses the interrupt.
    enable_gate_factcheck: bool = True
    factcheck_timeout: float = 300.0

    #: Tear the run's terminals (and its tmux session, if it ends up empty)
    #: down when the run reaches DONE.  Only DONE: a FAILED run's panes are
    #: the evidence a human needs, and a HUMAN_REQUIRED run is going to be
    #: resumed — reusing a live terminal keeps the agent's own memory of its
    #: earlier reasoning, which a rebuild throws away.
    #:
    #: Default on because the alternative is what actually happened: six runs
    #: in one day left 41 tmux windows and 28 provider processes standing.
    #: ``--keep-terminals`` opts out for debugging a DONE run.
    teardown_on_done: bool = True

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
        if self.enable_adjudicator:
            names.append(ADJUDICATOR_ROLE)
        return names

    @property
    def providers(self) -> Dict[str, str]:
        table = dict(self.provider_for)
        if self.enable_consultant:
            table[CONSULTANT_ROLE] = CONSULTANT_PROVIDER
        if self.enable_adjudicator:
            table[ADJUDICATOR_ROLE] = ADJUDICATOR_PROVIDER
        return table

    @property
    def tools(self) -> Dict[str, List[str]]:
        table = {r.value: list(ALLOWED_TOOLS[r]) for r in self.roles}
        if self.enable_consultant:
            table[CONSULTANT_ROLE] = list(CONSULTANT_TOOLS)
        if self.enable_adjudicator:
            table[ADJUDICATOR_ROLE] = list(ADJUDICATOR_TOOLS)
        return table

    @property
    def run_dir(self) -> Path:
        return RUNS_ROOT / self.run_id

    @property
    def session_name(self) -> str:
        # The "cao-" prefix is carried EXPLICITLY, because CAO only normalises
        # it on the create path.  `POST /sessions` prepends SESSION_PREFIX when
        # it is missing (terminal_service.py, the `new_session=True` branch),
        # but `POST /sessions/{name}/terminals` takes the `new_session=False`
        # branch and checks `session_exists(session_name)` against the RAW name.
        # So an unprefixed name creates `cao-invest-ml-<run>` and then fails
        # every subsequent spawn with "Session 'invest-ml-<run>' not found" —
        # the session opens with one terminal and the other six never appear.
        # Both routes accept an already-prefixed name unchanged, so naming it
        # in full is the fix that needs no client patch.
        return f"cao-invest-ml-{self.run_id}"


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
    "ADJUDICATOR_PROVIDER",
    "ADJUDICATOR_ROLE",
    "ADJUDICATOR_TOOLS",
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
