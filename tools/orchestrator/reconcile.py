"""Reconciliation: make the remembered world match the actual world.

The problem this exists for, in one sentence: **LangGraph checkpoints STATE,
but the agents are live OS processes that change without telling it.**

A normal LangGraph node is a pure function over an LLM API call, so the
checkpoint IS the whole world and resume is just "load and continue". Here a
node holds `terminal_id="a3f21b0c"` — a string pointing at something living in
tmux, outside the checkpoint, which may have died, been killed by
`cao shutdown`, or had its id recycled while the process was gone.

So `reconcile` runs FIRST on every entry, new run and resume alike. On a new
run it is nearly a no-op. On a resume it is the only thing standing between the
graph and a set of stale handles.

The division of labour is deliberate and load-bearing:

    reconcile()   gathers FACTS   — what is actually there, per role
    the graph     applies POLICY  — what to do about it

`reconcile` never decides that re-running an interrupted phase is acceptable,
because it cannot know: an interrupted plan review is read-only and safe to
redo, an interrupted implementation may have written half a feature. Only the
caller knows which phase it was in. That case comes back as
`Verdict.NEEDS_DECISION`, and CAO draws the same line for the same reason — its
own replay gate HALTS rather than guessing, and waits for
`--decide <step>=rerun|skip`.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from enum import Enum
from typing import Awaitable, Callable, Dict, List, Optional

from cao_client import (
    AgentCrashed,
    CaoAgent,
    CaoSession,
    CaoError,
    FactLog,
    TerminalStatus,
)


class Verdict(str, Enum):
    """What reconciliation concluded about one role's terminal."""

    FRESH = "fresh"
    """No terminal was remembered. Spawned one. Normal on a new run."""

    REUSED = "reused"
    """Alive, ours, and at rest. The best outcome — its memory is intact, so
    the agent still recalls its own earlier reasoning."""

    REBUILT = "rebuilt"
    """Gone, recycled, or broken. A new terminal was spawned and primed from
    artifacts. The work survives; the conversational memory does not."""

    NEEDS_DECISION = "needs_decision"
    """Alive but mid-flight when the process died — PROCESSING, or parked on an
    unanswered question. Whether it finished, and what it touched, is not
    observable from outside. Escalated rather than guessed."""


@dataclass
class RoleVerdict:
    role: str
    verdict: Verdict
    terminal_id: Optional[str]
    detail: str = ""


@dataclass
class ReconcileReport:
    """Facts for the graph to act on."""

    handles: Dict[str, str] = field(default_factory=dict)
    """role -> terminal_id, for every role that is usable right now."""

    verdicts: List[RoleVerdict] = field(default_factory=list)

    orphans: List[str] = field(default_factory=list)
    """Terminal ids in this session belonging to no expected role.

    Reported, never deleted. A leftover from a previous generation and a
    terminal someone opened by hand look identical from here, and deleting the
    second would destroy a person's live session. CAO's own orphan sweep runs
    on a run it OWNS and can be sure about; this one cannot."""

    @property
    def needs_decision(self) -> List[str]:
        return [v.role for v in self.verdicts if v.verdict is Verdict.NEEDS_DECISION]

    @property
    def ok(self) -> bool:
        """True when every role is usable and nothing needs a human."""
        return not self.needs_decision

    def summary(self) -> str:
        return ", ".join(f"{v.role}={v.verdict.value}" for v in self.verdicts)


# Given a role, return a priming message that rebuilds enough context from
# artifacts on disk, or None to skip priming. The orchestrator supplies this;
# reconcile has no idea what a plan or a review looks like.
Rehydrator = Callable[[str], Awaitable[Optional[str]]]


async def reconcile(
    session: CaoSession,
    *,
    roles: List[str],
    remembered: Dict[str, str],
    provider_for: Dict[str, str],
    cwd: str,
    allowed_tools: Optional[Dict[str, List[str]]] = None,
    rehydrate: Optional[Rehydrator] = None,
    facts: Optional[FactLog] = None,
) -> ReconcileReport:
    """Bring every role in `roles` to a usable terminal, or report why not.

    `remembered` is the checkpoint's `role -> terminal_id` map; empty on a new
    run. `provider_for` and `allowed_tools` describe how to rebuild a role that
    cannot be reused.

    Rebuilds run CONCURRENTLY. Five roles at ~25s of provider init each is over
    two minutes serially, and every one of those is a resume the operator is
    waiting through. `defer_init` returns as soon as the tmux window exists, so
    the whole set can initialize in parallel and be waited on together.
    """
    report = ReconcileReport()
    to_rebuild: List[str] = []

    # -- Pass 1: classify every role from observed state ---------------------
    for role in roles:
        tid = remembered.get(role)
        if tid is None:
            to_rebuild.append(role)
            report.verdicts.append(RoleVerdict(role, Verdict.FRESH, None, "no terminal remembered"))
            continue

        # `adopt_existing` is where identity is checked, not just existence: a
        # CAO terminal id is 8 hex characters and ids are recycled, so a
        # resolving id does not prove the terminal is still this role's.
        agent = await session.adopt_existing(role, tid)
        if agent is None:
            to_rebuild.append(role)
            report.verdicts.append(
                RoleVerdict(role, Verdict.REBUILT, None, f"{tid} is gone or no longer {role}")
            )
            continue

        try:
            status = await agent.status()
        except AgentCrashed:
            to_rebuild.append(role)
            report.verdicts.append(
                RoleVerdict(role, Verdict.REBUILT, None, f"{tid} vanished between reads")
            )
            continue

        if status in (TerminalStatus.IDLE, TerminalStatus.COMPLETED):
            report.handles[role] = agent.terminal_id
            report.verdicts.append(
                RoleVerdict(role, Verdict.REUSED, agent.terminal_id, f"at rest ({status.value})")
            )

        elif status is TerminalStatus.PROCESSING:
            # The interrupted turn may have completed, may have written files,
            # may have done nothing. None of that is observable from here, and
            # guessing wrong in the IMPLEMENTATION phase means duplicated or
            # half-applied edits.
            report.handles[role] = agent.terminal_id
            report.verdicts.append(
                RoleVerdict(
                    role,
                    Verdict.NEEDS_DECISION,
                    agent.terminal_id,
                    "still PROCESSING — an interrupted turn whose effects are unknown",
                )
            )

        elif status is TerminalStatus.WAITING_USER_ANSWER:
            # Alive and answerable, but the question belongs to a turn whose
            # result nobody will collect. Answering it makes the agent finish
            # that old task — which may write files — so this is the same
            # category as PROCESSING, not a lesser one. Reported separately
            # because the remedy differs: this one can be resolved by answering
            # or by Escape, where PROCESSING can only be waited out or killed.
            report.handles[role] = agent.terminal_id
            report.verdicts.append(
                RoleVerdict(
                    role,
                    Verdict.NEEDS_DECISION,
                    agent.terminal_id,
                    "parked on an unanswered question from the interrupted turn",
                )
            )

        else:  # ERROR, UNKNOWN
            to_rebuild.append(role)
            report.verdicts.append(
                RoleVerdict(role, Verdict.REBUILT, None, f"unusable ({status.value})")
            )

    # -- Pass 2: rebuild what has to be rebuilt, concurrently ----------------
    if to_rebuild:
        spawned = await asyncio.gather(
            *(
                session.spawn(
                    role,
                    provider_for[role],
                    cwd,
                    (allowed_tools or {}).get(role),
                    defer_init=True,
                )
                for role in to_rebuild
            ),
            return_exceptions=True,
        )
        alive: List[CaoAgent] = []
        for role, outcome in zip(to_rebuild, spawned):
            if isinstance(outcome, BaseException):
                _mark_failed(report, role, f"spawn failed: {outcome}")
            else:
                alive.append(outcome)

        ready = await asyncio.gather(*(a.wait_ready() for a in alive), return_exceptions=True)
        primed: List[CaoAgent] = []
        for agent, outcome in zip(alive, ready):
            if isinstance(outcome, BaseException):
                await agent.close()
                _mark_failed(report, agent.role, f"never became ready: {outcome}")
            else:
                report.handles[agent.role] = agent.terminal_id
                _set_terminal(report, agent.role, agent.terminal_id)
                primed.append(agent)

        # -- Pass 3: prime the rebuilt ones from artifacts -------------------
        # Sequential, unlike the spawns. A rebuilt agent has to actually READ
        # its priming material, so these are full model turns; running five at
        # once would put five providers under load for no scheduling gain, and
        # a failure here must not poison the others.
        if rehydrate is not None:
            for agent in primed:
                try:
                    message = await rehydrate(agent.role)
                except Exception as exc:  # noqa: BLE001 — priming is caller-supplied
                    _note(report, agent.role, f"rehydrate raised: {exc}")
                    continue
                if not message:
                    continue
                try:
                    await agent.send(message)
                    _note(report, agent.role, "primed from artifacts")
                except CaoError as exc:
                    # The terminal is up and usable; it just did not get its
                    # context back. Degraded, not failed — say so and move on.
                    _note(report, agent.role, f"priming failed ({exc}); rebuilt WITHOUT memory")

    # -- Pass 4: report leftovers -------------------------------------------
    try:
        expected_ids = set(report.handles.values())
        report.orphans = [
            row["id"] for row in await session.roster() if row.get("id") not in expected_ids
        ]
    except Exception:  # noqa: BLE001 — a roster read failing must not fail the resume
        report.orphans = []

    if facts:
        facts.record(
            "reconcile",
            summary=report.summary(),
            needs_decision=report.needs_decision,
            orphans=report.orphans,
        )
    return report


async def sweep_orphans(session: CaoSession, terminal_ids: List[str]) -> List[str]:
    """Tear down terminals the caller has confirmed are leftovers.

    Separate from `reconcile` and never called by it, because deleting a
    terminal is irreversible and reconcile cannot tell a stale worker from a
    session a person opened by hand in the same tmux session. The caller states
    which ids it means; this only carries it out.
    """
    deleted = []
    for tid in terminal_ids:
        agent = CaoAgent("orphan", tid, "", session.session_name, session._http, session.facts)
        await agent.close()
        deleted.append(tid)
    return deleted


def _mark_failed(report: ReconcileReport, role: str, detail: str) -> None:
    report.handles.pop(role, None)
    for v in report.verdicts:
        if v.role == role:
            v.verdict = Verdict.NEEDS_DECISION
            v.terminal_id = None
            v.detail = detail
            return
    report.verdicts.append(RoleVerdict(role, Verdict.NEEDS_DECISION, None, detail))


def _set_terminal(report: ReconcileReport, role: str, terminal_id: str) -> None:
    for v in report.verdicts:
        if v.role == role:
            v.terminal_id = terminal_id
            return


def _note(report: ReconcileReport, role: str, note: str) -> None:
    for v in report.verdicts:
        if v.role == role:
            v.detail = f"{v.detail}; {note}" if v.detail else note
            return
