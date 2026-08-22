"""The workflow contract: states, per-role outcome vocabularies, legal transitions.

This module is the SINGLE source of truth for the state machine, and it is
imported by both sides of the system:

- ``cao_state.py`` — the CLI an agent calls to file its report. It validates
  against these tables, so an invalid outcome is rejected at the write, with a
  message the agent can act on.
- the LangGraph orchestrator — it routes on these tables, so a transition that
  is not listed here cannot happen.

Deliberately stdlib-only and importing nothing from ``cli_agent_orchestrator``:
``cao_state.py`` runs inside an AGENT's terminal (a Codex or Claude Code
process), which has no reason to have CAO's package importable.

The outcome vocabularies are TRANSCRIBED FROM THE AGENT PROFILE MARKDOWN, not
invented here. Where a profile already names its outcomes, those names win —
there must never be two protocols. Provenance is recorded per role below so a
future reader can check the transcription rather than trust it.
"""

from __future__ import annotations

from enum import Enum
from typing import Dict, FrozenSet, Sequence, Tuple


class State(str, Enum):
    """Workflow phases. RECONCILE is the entry node on every run and resume."""

    RECONCILE = "RECONCILE"
    TRIAGE = "TRIAGE"
    PLANNING = "PLANNING"
    PLAN_REVIEW = "PLAN_REVIEW"
    ARBITRATION = "ARBITRATION"
    ADJUDICATION = "ADJUDICATION"
    IMPLEMENTATION = "IMPLEMENTATION"
    CODE_REVIEW = "CODE_REVIEW"
    HUMAN_REQUIRED = "HUMAN_REQUIRED"
    DONE = "DONE"
    FAILED = "FAILED"


TERMINAL_STATES: FrozenSet[State] = frozenset({State.DONE, State.FAILED})

# Pipeline depth, used ONLY by the proposal rule below (see `classify_proposal`).
# ADJUDICATION and HUMAN_REQUIRED are escalation states rather than pipeline
# positions, so they are deliberately absent: a proposal toward either is always
# "conservative" regardless of where the run currently is.
PHASE_ORDER: Dict[State, int] = {
    State.TRIAGE: 0,
    State.PLANNING: 1,
    State.PLAN_REVIEW: 2,
    State.ARBITRATION: 3,
    State.IMPLEMENTATION: 4,
    State.CODE_REVIEW: 5,
    State.DONE: 6,
}


class Role(str, Enum):
    """Agent profile names, exactly as they resolve in `cao profile list`."""

    SUPERVISOR = "code_supervisor"
    PLANNER = "planner"
    PLAN_REVIEWER = "plan_reviewer"
    ARBITER = "arbiter"
    DEVELOPER = "developer"
    REVIEWER = "reviewer"


# Which provider each role runs on. The script tier and the terminal API both
# take `provider` explicitly per call, so a profile's own `provider:` field is
# NOT what decides this — this table is.
PROVIDER: Dict[Role, str] = {
    Role.SUPERVISOR: "claude_code",
    Role.PLANNER: "claude_code",
    Role.PLAN_REVIEWER: "codex",
    Role.ARBITER: "deepseek",
    Role.DEVELOPER: "codex",
    Role.REVIEWER: "codex",
}


# --------------------------------------------------------------------------
# Per-role outcome vocabularies — transcribed from the agent profile Markdown
# --------------------------------------------------------------------------
#
# A role may emit NOTHING outside its own set. This is what stops the two
# protocols problem: `plan_reviewer` cannot report IMPLEMENTATION_COMPLETE, and
# `developer` cannot report APPROVED, even if a prompt confused it into trying.

OUTCOMES: Dict[Role, FrozenSet[str]] = {
    # planner.md — "### Planner Workflow Outcomes"
    Role.PLANNER: frozenset({"PLAN_READY", "NEEDS_INFORMATION", "BLOCKED", "NOT_APPLICABLE"}),
    # plan_reviewer.md — "## Standardized Review Outcomes"
    Role.PLAN_REVIEWER: frozenset(
        {"APPROVED", "CHANGES_REQUESTED", "CONFLICT", "NEEDS_INFORMATION"}
    ),
    # arbiter.md — "## Standardized Arbitration Outcomes"
    Role.ARBITER: frozenset(
        {
            "APPROVE_ORIGINAL",
            "APPROVE_WITH_CHANGES",
            "RETURN_TO_PLANNER",
            "NEEDS_HUMAN_DECISION",
        }
    ),
    # NOT in developer.md — the stock profile defines no outcome vocabulary at
    # all. Supplied by the workflow's prompt template and recorded in
    # required-agent-changes.md. See that document before changing these names.
    Role.DEVELOPER: frozenset(
        {"IMPLEMENTATION_COMPLETE", "IMPLEMENTATION_BLOCKED", "PLAN_DEVIATION", "FAILED"}
    ),
    # NOT in reviewer.md — same gap as developer.
    Role.REVIEWER: frozenset({"APPROVED", "CHANGES_REQUESTED"}),
    # NOT in code_supervisor.md — same gap. The supervisor emits a different
    # shape depending on which phase invoked it, so its set is the union and the
    # per-phase legality is enforced by TRANSITIONS below rather than here.
    Role.SUPERVISOR: frozenset(
        {
            # TRIAGE
            "SMALL",
            "MEDIUM",
            "LARGE",
            # ADJUDICATION
            "RESOLVED_IN_REPO",
            "NEEDS_REPLAN",
            "NEEDS_HUMAN",
        }
    ),
}

# Second axis of the TRIAGE result: it selects the Planner's skill track AND how
# many plan reviews run. One field, two decisions — they are never independent.
NATURES: FrozenSet[str] = frozenset({"TECHNICAL", "BUSINESS", "BOTH"})

# Which role acts in each phase.
ACTOR: Dict[State, Role] = {
    State.TRIAGE: Role.SUPERVISOR,
    State.PLANNING: Role.PLANNER,
    State.PLAN_REVIEW: Role.PLAN_REVIEWER,
    State.ARBITRATION: Role.ARBITER,
    State.ADJUDICATION: Role.SUPERVISOR,
    State.IMPLEMENTATION: Role.DEVELOPER,
    State.CODE_REVIEW: Role.REVIEWER,
}


# --------------------------------------------------------------------------
# The legal transition table
# --------------------------------------------------------------------------
#
# (state, outcome) -> the ORDERED tuple of states this outcome may lead to.
#
# A tuple with ONE entry is a deterministic mapping: no judgment is involved and
# no proposal is accepted. A tuple with TWO entries is a genuine fork the
# outcome alone cannot settle — those, and only those, are where the supervisor
# gets to propose (see `is_forkable`). The FIRST entry is the default the
# orchestrator takes when no proposal arrives or a proposal is vetoed.
#
# Guards (iteration ceilings) are NOT encoded here. They are applied by the
# orchestrator AFTER this table returns a target, because a guard can only ever
# REDIRECT a legal transition to HUMAN_REQUIRED — never widen the legal set.

TRANSITIONS: Dict[Tuple[State, str], Tuple[State, ...]] = {
    # -- TRIAGE ------------------------------------------------------------
    # The supervisor classifies; the workflow maps. The supervisor never names
    # the next state here — SMALL/MEDIUM/LARGE is CONTENT, and this mapping is
    # FLOW.
    (State.TRIAGE, "SMALL"): (State.IMPLEMENTATION,),
    (State.TRIAGE, "MEDIUM"): (State.PLANNING,),
    (State.TRIAGE, "LARGE"): (State.PLANNING,),
    # -- PLANNING ----------------------------------------------------------
    (State.PLANNING, "PLAN_READY"): (State.PLAN_REVIEW,),
    (State.PLANNING, "NEEDS_INFORMATION"): (State.ADJUDICATION,),
    (State.PLANNING, "BLOCKED"): (State.ADJUDICATION,),
    # The Planner claims this was never a Medium/Large task. Routing straight
    # to IMPLEMENTATION on its say-so would let one agent overturn the triage,
    # so it goes to the supervisor, which owns classification.
    (State.PLANNING, "NOT_APPLICABLE"): (State.ADJUDICATION,),
    # -- PLAN_REVIEW -------------------------------------------------------
    # When two reviews ran (nature=BOTH) the orchestrator aggregates them into
    # ONE outcome before consulting this table. See `aggregate_reviews`.
    (State.PLAN_REVIEW, "APPROVED"): (State.IMPLEMENTATION,),
    (State.PLAN_REVIEW, "CHANGES_REQUESTED"): (State.PLANNING,),
    (State.PLAN_REVIEW, "CONFLICT"): (State.ARBITRATION,),
    (State.PLAN_REVIEW, "NEEDS_INFORMATION"): (State.ADJUDICATION,),
    # -- ARBITRATION -------------------------------------------------------
    (State.ARBITRATION, "APPROVE_ORIGINAL"): (State.IMPLEMENTATION,),
    # THE fork of this workflow. arbiter.md says to proceed "only with the
    # explicit changes listed", but says nothing about whether those changes are
    # material — and that judgment decides whether the plan may go straight to
    # the Developer or must be re-reviewed first. No deterministic rule can make
    # that call, and letting the Arbiter make it would let it change scope
    # without a re-review (the thing section 9 of the requirements forbids).
    # So this is the one place a supervisor proposal is genuinely load-bearing.
    # Default is the CONSERVATIVE arm: re-plan and re-review.
    (State.ARBITRATION, "APPROVE_WITH_CHANGES"): (State.PLANNING, State.IMPLEMENTATION),
    (State.ARBITRATION, "RETURN_TO_PLANNER"): (State.PLANNING,),
    (State.ARBITRATION, "NEEDS_HUMAN_DECISION"): (State.HUMAN_REQUIRED,),
    # -- ADJUDICATION (the supervisor acting, not proposing) ---------------
    (State.ADJUDICATION, "RESOLVED_IN_REPO"): (State.PLANNING,),
    (State.ADJUDICATION, "NEEDS_REPLAN"): (State.PLANNING,),
    (State.ADJUDICATION, "NEEDS_HUMAN"): (State.HUMAN_REQUIRED,),
    # -- IMPLEMENTATION ----------------------------------------------------
    # CODE_REVIEW here is the table's answer; the orchestrator collapses it to
    # DONE when code review is disabled. Encoding the flag in the table would
    # make the table depend on config, which is exactly what makes a transition
    # table stop being readable.
    (State.IMPLEMENTATION, "IMPLEMENTATION_COMPLETE"): (State.CODE_REVIEW,),
    # Section 12's gate: the Developer must NEVER edit the approved plan and
    # carry on. It reports deviation and the pipeline re-enters planning THROUGH
    # the supervisor.
    (State.IMPLEMENTATION, "PLAN_DEVIATION"): (State.ADJUDICATION,),
    (State.IMPLEMENTATION, "IMPLEMENTATION_BLOCKED"): (State.ADJUDICATION,),
    # A crash may be transient (a flaky test, a lock) or structural. Retrying is
    # the optimistic arm, so it is NOT the default: the default sends it to the
    # supervisor, which can read the failure and say which it was.
    (State.IMPLEMENTATION, "FAILED"): (State.ADJUDICATION, State.IMPLEMENTATION),
    # -- CODE_REVIEW -------------------------------------------------------
    (State.CODE_REVIEW, "APPROVED"): (State.DONE,),
    (State.CODE_REVIEW, "CHANGES_REQUESTED"): (State.IMPLEMENTATION,),
}


def is_forkable(state: State, outcome: str) -> bool:
    """True when the outcome alone does not determine the next state.

    Only a forkable (state, outcome) accepts a supervisor proposal. Everywhere
    else the mapping is a fact, and a proposal would be an opinion about a fact.
    """
    return len(TRANSITIONS.get((state, outcome), ())) > 1


def default_next(state: State, outcome: str) -> State:
    """The transition taken absent a proposal, or when one is vetoed.

    Raises KeyError for an unknown (state, outcome) pair — that is a contract
    violation, not a routing decision, and the orchestrator must escalate it
    rather than guess.
    """
    return TRANSITIONS[(state, outcome)][0]


def classify_proposal(current: State, proposed: State) -> str:
    """Rank a proposed transition as ``conservative`` / ``forward`` / ``illegal``.

    The rule the veto layer runs on, and the reason it is checkable at all:

    - ``conservative`` — escalating to a human, or moving BACK to an earlier
      pipeline phase. Always allowed, because the failure mode of being too
      careful is wasted tokens, not wrong code shipped. Still COUNTED by the
      orchestrator's guards: "always allowed" is not "unbounded".
    - ``forward`` — moving to a later pipeline phase. Allowed ONLY when it is
      in the outcome's own legal set. This is what stops a supervisor from
      talking its way past plan review.
    - ``illegal`` — anything else.

    Note the asymmetry is the whole point. A supervisor arguing "we should be
    more careful here" needs no permission; one arguing "we can skip this" needs
    the outcome to have already said so.
    """
    if proposed in (State.HUMAN_REQUIRED, State.ADJUDICATION):
        return "conservative"
    here, there = PHASE_ORDER.get(current), PHASE_ORDER.get(proposed)
    if here is None or there is None:
        return "illegal"
    return "conservative" if there < here else "forward"


# Priority used to collapse two parallel plan reviews (nature=BOTH) into one
# outcome. Highest priority wins. A tie between two different outcomes cannot
# occur — the list is a total order over the vocabulary.
#
# CONFLICT outranks everything because a conflict BETWEEN the two reviews is
# exactly the case arbitration exists for, and demoting it to
# CHANGES_REQUESTED would silently pick one reviewer as authoritative.
REVIEW_PRIORITY: Tuple[str, ...] = (
    "CONFLICT",
    "NEEDS_INFORMATION",
    "CHANGES_REQUESTED",
    "APPROVED",
)


def aggregate_reviews(outcomes: Sequence[str]) -> str:
    """Collapse one or two plan-review outcomes into the one the router uses.

    With a single review (nature=TECHNICAL or BUSINESS) this is the identity.
    With two (nature=BOTH) it applies REVIEW_PRIORITY, with one addition that
    is the whole reason section 9 of the requirements wanted two reviews:

        two reviews that BOTH want changes are escalated to CONFLICT.

    That looks aggressive until you consider what the alternative does. The
    business review and the engineering review are answering different
    questions, so when both demand changes there is no reason to assume the two
    sets of demands are compatible — and CHANGES_REQUESTED would send the
    Planner off to satisfy both without anyone having checked that it is
    possible. Arbitration is precisely the step that decides which requirement
    wins when two valid ones collide, so routing there is the honest move. It
    costs one extra agent call; the alternative costs a re-plan loop that
    cannot converge.

    A single CHANGES_REQUESTED is NOT escalated — one reviewer wanting changes
    is ordinary review, not a collision.
    """
    if not outcomes:
        raise ValueError("aggregate_reviews requires at least one outcome")
    unknown = [o for o in outcomes if o not in REVIEW_PRIORITY]
    if unknown:
        raise ValueError(f"not plan-review outcomes: {unknown}")

    if len(outcomes) > 1 and all(o == "CHANGES_REQUESTED" for o in outcomes):
        return "CONFLICT"
    return min(outcomes, key=REVIEW_PRIORITY.index)
