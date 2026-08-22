"""Tests for reconciliation — the divergence between checkpoint and reality.

Each test scripts one way the world can differ from what the checkpoint
remembers, and asserts the verdict. The cases are not hypothetical: every one
is something that happens after `cao shutdown`, a server restart, a machine
reboot, or a crash mid-phase.

Run with::

    uv run pytest orchestrator/tests -q --no-cov -p no:cacheprovider
"""

from __future__ import annotations

import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cao_client import CaoSession, TerminalStatus  # noqa: E402
from reconcile import Verdict, reconcile, sweep_orphans  # noqa: E402

ROLES = ["planner", "plan_reviewer"]
PROVIDER = {"planner": "claude_code", "plan_reviewer": "codex"}


class World:
    """A scriptable CAO whose terminals can be missing, busy, or someone else's.

    `terminals` maps id -> (agent_profile, status) or None for "does not
    exist". Spawns mint fresh ids so a rebuild is distinguishable from a reuse
    by the id alone.
    """

    def __init__(self, terminals: dict, session="s1"):
        self.terminals = dict(terminals)
        self.session = session
        self.spawned: list[str] = []
        self.deleted: list[str] = []
        self.sent: list[tuple[str, str]] = []
        self._next = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method

        if path.startswith("/terminals/") and method == "GET" and path.count("/") == 2:
            tid = path.rsplit("/", 1)[-1]
            entry = self.terminals.get(tid)
            if entry is None:
                return httpx.Response(404, text="gone")
            profile, status = entry
            return httpx.Response(
                200,
                json={
                    "id": tid,
                    "name": "w",
                    "provider": "claude_code",
                    "session_name": self.session,
                    "agent_profile": profile,
                    "status": status.value,
                },
            )

        if path.endswith("/input") and method == "POST":
            tid = path.split("/")[2]
            self.sent.append((tid, request.url.params.get("message", "")))
            return httpx.Response(200, json={"success": True})

        if path == f"/sessions/{self.session}/terminals" and method == "POST":
            self._next += 1
            tid = f"new{self._next:05d}"
            self.spawned.append(request.url.params["agent_profile"])
            self.terminals[tid] = (
                request.url.params["agent_profile"],
                TerminalStatus.IDLE,
            )
            return httpx.Response(
                201,
                json={
                    "id": tid,
                    "name": "w",
                    "provider": request.url.params.get("provider", "claude_code"),
                    "session_name": self.session,
                    "agent_profile": request.url.params["agent_profile"],
                },
            )

        if path == f"/sessions/{self.session}/terminals" and method == "GET":
            return httpx.Response(
                200,
                json=[
                    {"id": tid, "tmux_session": self.session, "agent_profile": p}
                    for tid, (p, _) in self.terminals.items()
                ],
            )

        if path.startswith("/terminals/") and method == "DELETE":
            tid = path.rsplit("/", 1)[-1]
            self.deleted.append(tid)
            self.terminals.pop(tid, None)
            return httpx.Response(200, json={"success": True})

        return httpx.Response(404, text=f"unmocked {method} {path}")

    def session_obj(self) -> CaoSession:
        return CaoSession(
            self.session,
            httpx.AsyncClient(transport=httpx.MockTransport(self.handler), base_url="http://cao"),
        )


def verdict_for(report, role) -> Verdict:
    return next(v.verdict for v in report.verdicts if v.role == role)


async def run(world, remembered, **kw):
    return await reconcile(
        world.session_obj(),
        roles=ROLES,
        remembered=remembered,
        provider_for=PROVIDER,
        cwd="/repo",
        **kw,
    )


# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_new_run_spawns_everything_and_needs_no_decision():
    world = World({})
    report = await run(world, {})
    assert verdict_for(report, "planner") is Verdict.FRESH
    assert set(report.handles) == set(ROLES)
    assert sorted(world.spawned) == ["plan_reviewer", "planner"]
    assert report.ok


@pytest.mark.asyncio
async def test_terminals_still_at_rest_are_reused_with_their_memory():
    """The best outcome, and the reason for long-lived terminals at all.

    A reused terminal still holds the model session, so a Planner on its second
    pass recalls its own earlier reasoning rather than re-reading a review cold.
    A rebuild would silently lose that while still looking like a success.
    """
    world = World(
        {
            "aaaaaaaa": ("planner", TerminalStatus.IDLE),
            "bbbbbbbb": ("plan_reviewer", TerminalStatus.COMPLETED),
        }
    )
    report = await run(world, {"planner": "aaaaaaaa", "plan_reviewer": "bbbbbbbb"})
    assert verdict_for(report, "planner") is Verdict.REUSED
    assert verdict_for(report, "plan_reviewer") is Verdict.REUSED
    assert report.handles == {"planner": "aaaaaaaa", "plan_reviewer": "bbbbbbbb"}
    assert world.spawned == [], "nothing should have been rebuilt"
    assert report.ok


@pytest.mark.asyncio
async def test_a_vanished_terminal_is_rebuilt():
    world = World({"bbbbbbbb": ("plan_reviewer", TerminalStatus.IDLE)})
    report = await run(world, {"planner": "aaaaaaaa", "plan_reviewer": "bbbbbbbb"})
    assert verdict_for(report, "planner") is Verdict.REBUILT
    assert verdict_for(report, "plan_reviewer") is Verdict.REUSED
    assert world.spawned == ["planner"]
    assert report.handles["planner"].startswith("new")


@pytest.mark.asyncio
async def test_a_recycled_id_is_rebuilt_not_reused():
    """The failure that would otherwise be silent and very confusing.

    The id resolves, so a naive existence check passes — and the Planner's next
    prompt goes to whatever now owns that id.
    """
    world = World(
        {
            "aaaaaaaa": ("developer", TerminalStatus.IDLE),  # id recycled
            "bbbbbbbb": ("plan_reviewer", TerminalStatus.IDLE),
        }
    )
    report = await run(world, {"planner": "aaaaaaaa", "plan_reviewer": "bbbbbbbb"})
    assert verdict_for(report, "planner") is Verdict.REBUILT
    assert world.spawned == ["planner"]
    assert report.handles["planner"] != "aaaaaaaa"


@pytest.mark.asyncio
async def test_an_in_flight_terminal_escalates_instead_of_guessing():
    """PROCESSING at crash: whether it finished, and what it wrote, is unknown.

    Re-running is safe for a read-only review and destructive for an
    implementation, and reconcile cannot tell which phase it was. CAO's own
    replay gate halts on the same ambiguity rather than guessing.
    """
    world = World(
        {
            "aaaaaaaa": ("planner", TerminalStatus.PROCESSING),
            "bbbbbbbb": ("plan_reviewer", TerminalStatus.IDLE),
        }
    )
    report = await run(world, {"planner": "aaaaaaaa", "plan_reviewer": "bbbbbbbb"})
    assert verdict_for(report, "planner") is Verdict.NEEDS_DECISION
    assert report.needs_decision == ["planner"]
    assert not report.ok
    assert world.spawned == [], "must not silently rebuild over unknown work"


@pytest.mark.asyncio
async def test_a_terminal_parked_on_an_old_question_escalates_too():
    """Observed live: a deepseek run asked a question, then another.

    Answering it would make the agent finish a task nobody is collecting — with
    whatever side effects that has. Same category as PROCESSING.
    """
    world = World(
        {
            "aaaaaaaa": ("planner", TerminalStatus.WAITING_USER_ANSWER),
            "bbbbbbbb": ("plan_reviewer", TerminalStatus.IDLE),
        }
    )
    report = await run(world, {"planner": "aaaaaaaa", "plan_reviewer": "bbbbbbbb"})
    assert verdict_for(report, "planner") is Verdict.NEEDS_DECISION
    detail = next(v.detail for v in report.verdicts if v.role == "planner")
    assert "unanswered question" in detail, "the remedy differs from PROCESSING; say which it is"


@pytest.mark.asyncio
async def test_an_errored_terminal_is_rebuilt():
    world = World(
        {
            "aaaaaaaa": ("planner", TerminalStatus.ERROR),
            "bbbbbbbb": ("plan_reviewer", TerminalStatus.IDLE),
        }
    )
    report = await run(world, {"planner": "aaaaaaaa", "plan_reviewer": "bbbbbbbb"})
    assert verdict_for(report, "planner") is Verdict.REBUILT
    assert world.spawned == ["planner"]


# --------------------------------------------------------------------------
# Rehydration
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_rebuilt_terminal_is_primed_from_artifacts():
    world = World({})

    async def rehydrate(role: str):
        return f"Context for {role}: read /run/plan.md" if role == "planner" else None

    report = await run(world, {}, rehydrate=rehydrate)
    primed = [msg for _, msg in world.sent]
    assert any("Context for planner" in m for m in primed)
    assert len(primed) == 1, "a rehydrator returning None must send nothing"
    assert "primed from artifacts" in next(v.detail for v in report.verdicts if v.role == "planner")


@pytest.mark.asyncio
async def test_a_failing_rehydrator_degrades_rather_than_failing_the_resume():
    """The terminal is up and usable; it just did not get its context back.

    Failing the whole resume here would be worse than continuing with a cold
    agent — but doing it SILENTLY would be worse still, so it is recorded.
    """
    world = World({})

    async def rehydrate(role: str):
        raise RuntimeError("plan.md is missing")

    report = await run(world, {}, rehydrate=rehydrate)
    assert set(report.handles) == set(ROLES)
    assert report.ok, "a priming failure is not a decision for a human"
    assert "rehydrate raised" in next(v.detail for v in report.verdicts if v.role == "planner")


# --------------------------------------------------------------------------
# Orphans
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_orphans_are_reported_but_never_deleted():
    """Reconcile cannot tell a stale worker from a session a person opened.

    So it names them and stops. `sweep_orphans` exists for when the CALLER is
    sure — which mirrors why CAO's own sweep only runs on a run it owns.
    """
    world = World(
        {
            "aaaaaaaa": ("planner", TerminalStatus.IDLE),
            "bbbbbbbb": ("plan_reviewer", TerminalStatus.IDLE),
            "cccccccc": ("developer", TerminalStatus.IDLE),  # from a previous generation
        }
    )
    report = await run(world, {"planner": "aaaaaaaa", "plan_reviewer": "bbbbbbbb"})
    assert report.orphans == ["cccccccc"]
    assert world.deleted == []


@pytest.mark.asyncio
async def test_sweep_orphans_deletes_only_what_it_is_told_to():
    world = World(
        {
            "aaaaaaaa": ("planner", TerminalStatus.IDLE),
            "cccccccc": ("developer", TerminalStatus.IDLE),
        }
    )
    deleted = await sweep_orphans(world.session_obj(), ["cccccccc"])
    assert deleted == ["cccccccc"]
    assert world.deleted == ["cccccccc"]
    assert "aaaaaaaa" in world.terminals


@pytest.mark.asyncio
async def test_a_roster_read_failure_does_not_fail_the_resume():
    """Orphan reporting is a nicety; the handles are the point."""
    world = World({"aaaaaaaa": ("planner", TerminalStatus.IDLE)})
    original = world.handler

    def handler(request):
        if request.url.path.endswith("/terminals") and request.method == "GET":
            return httpx.Response(500, text="db locked")
        return original(request)

    world.handler = handler  # type: ignore[method-assign]
    report = await run(world, {"planner": "aaaaaaaa"})
    assert report.orphans == []
    assert report.handles["planner"] == "aaaaaaaa"
