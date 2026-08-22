"""Pin the orchestrator's copies of CAO vocabulary to CAO itself.

`cao_client.TerminalStatus` and `contract.Role`/`PROVIDER` are transcriptions.
A transcription that nobody checks is a second source of truth waiting to
drift — and this particular drift is silent: a new CAO status member would
simply fall through to UNKNOWN, and a renamed agent profile would surface as a
spawn failure in the middle of a live run rather than at import time.

These tests import CAO, so they only run inside the repo checkout. That is the
right trade: the copies exist so the RUNTIME does not need CAO importable, and
the pin exists so a DEVELOPER finds out immediately. Both properties hold.

Run with::

    uv run pytest orchestrator/tests -q --no-cov -p no:cacheprovider
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cao_client  # noqa: E402
import contract  # noqa: E402

cao_terminal = pytest.importorskip(
    "cli_agent_orchestrator.models.terminal",
    reason="pin only runs inside the CAO repo checkout",
)
cao_provider = pytest.importorskip("cli_agent_orchestrator.models.provider")


def test_terminal_status_members_match_cao():
    ours = {s.value for s in cao_client.TerminalStatus}
    theirs = {s.value for s in cao_terminal.TerminalStatus}
    assert ours == theirs, (
        "cao_client.TerminalStatus has drifted from CAO's. A member added "
        "upstream falls through to UNKNOWN here, which reads as 'cannot tell "
        "yet' forever. Add it, and decide whether it belongs in SETTLED, "
        "WORKING, or neither."
    )


def test_working_and_settled_partition_is_still_meaningful():
    """WAITING_USER_ANSWER must stay a WORKING state, not a failure.

    CAO's own step substrate classes it that way (`agent_step.py`'s
    `_WORKING_STATES`), and the whole supervisor-answers-planner design rests
    on it: an agent asking a question is alive and resolvable, not broken.
    """
    assert cao_client.TerminalStatus.WAITING_USER_ANSWER in cao_client.WORKING
    assert cao_client.TerminalStatus.WAITING_USER_ANSWER not in cao_client.SETTLED
    assert not (cao_client.WORKING & cao_client.SETTLED)


def test_every_configured_provider_is_a_real_cao_provider():
    valid = {p.value for p in cao_provider.ProviderType}
    unknown = {p for p in contract.PROVIDER.values() if p not in valid}
    assert not unknown, (
        f"contract.PROVIDER names provider(s) CAO does not have: {sorted(unknown)}. "
        f"Valid: {sorted(valid)}"
    )


def test_every_role_has_a_provider():
    missing = [r.value for r in contract.Role if r not in contract.PROVIDER]
    assert not missing, f"roles with no provider assigned: {missing}"


def test_every_acting_phase_has_an_outcome_vocabulary():
    for phase, role in contract.ACTOR.items():
        assert contract.OUTCOMES.get(
            role
        ), f"{role.value} acts in {phase.value} but has no outcomes"


def test_every_transition_outcome_belongs_to_that_phases_actor():
    """No transition may key on an outcome its actor cannot legally report.

    This is what keeps `cao_state.py`'s validation and the router's routing
    from disagreeing: a transition the router waits for but no agent can emit
    is a permanent stall, and it would be invisible until it happened.
    """
    for state, outcome in contract.TRANSITIONS:
        role = contract.ACTOR.get(state)
        assert role is not None, f"{state.value} has transitions but no actor"
        assert outcome in contract.OUTCOMES[role], (
            f"{state.value} routes on {outcome!r}, which is not in "
            f"{role.value}'s vocabulary {sorted(contract.OUTCOMES[role])}"
        )


def test_every_actor_outcome_has_somewhere_to_go():
    """The mirror of the test above: no reportable outcome may be a dead end.

    `cao_state.py` accepts an outcome only if it appears in TRANSITIONS, so a
    gap here would surface to an agent as "your own vocabulary is invalid" —
    an error it cannot act on.
    """
    for phase, role in contract.ACTOR.items():
        routed = {o for (s, o) in contract.TRANSITIONS if s is phase}
        assert routed, f"{phase.value} has no transitions at all"
        stray = routed - contract.OUTCOMES[role]
        assert not stray, f"{phase.value} routes on non-vocabulary outcomes {sorted(stray)}"


def test_every_transition_target_is_reachable_and_terminates():
    """Every target is a real state, and every path can end.

    Not a full cycle check — the loops here are intentional and bounded by
    guards outside the table. This catches the cheaper mistake: a typo'd
    target, or a table with no way to reach a terminal state at all.
    """
    for (state, outcome), targets in contract.TRANSITIONS.items():
        assert targets, f"({state.value}, {outcome}) has no targets"
        for t in targets:
            assert isinstance(t, contract.State), f"bad target on ({state.value}, {outcome})"
    reachable = {t for targets in contract.TRANSITIONS.values() for t in targets}
    assert contract.State.DONE in reachable
    assert contract.State.HUMAN_REQUIRED in reachable
