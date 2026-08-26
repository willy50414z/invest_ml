"""Tests for the CAO interface layer.

Every test drives a fake CAO through `httpx.MockTransport`, so the suite needs
no `cao-server`, no tmux, and no provider CLI. What it verifies is the part
that is easy to get wrong and expensive to discover live: the exact shape of
the requests this layer makes, and which CAO behaviors it depends on.

Run with::

    uv run pytest orchestrator/tests -q --no-cov -p no:cacheprovider
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cao_client  # noqa: E402
from cao_client import (  # noqa: E402
    AgentCrashed,
    AgentTimeout,
    CaoAgent,
    CaoError,
    CaoSession,
    FactLog,
    NotWaiting,
    OutputUnavailable,
    TooManyQuestions,
    TerminalStatus,
    ask,
)

TERMINAL_ID = "a3f21b0c"


class FakeCao:
    """A scriptable stand-in for cao-server.

    `statuses` is consumed one entry per `GET /terminals/{id}`, which is how a
    test spells "processing, then waiting, then completed" without any timing.
    """

    def __init__(self, statuses, *, last_output="done", profile="planner", log_series=None):
        self.statuses = list(statuses)
        self.last_output = last_output
        self.profile = profile
        self.requests: list[httpx.Request] = []
        self.output_last_status = 200
        # Successive contents of the append-only log, one entry consumed per
        # `log_size()` call (which always starts its read at offset 0). This is
        # how a test spells "still rendering, still rendering, quiet".
        self.log_series = list(log_series or [""])
        self.log = self.log_series[0]

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path

        if path == f"/terminals/{TERMINAL_ID}" and request.method == "GET":
            status = self.statuses.pop(0) if self.statuses else TerminalStatus.COMPLETED
            return httpx.Response(
                200,
                json={
                    "id": TERMINAL_ID,
                    "name": "w",
                    "provider": "claude_code",
                    "session_name": "s1",
                    "agent_profile": self.profile,
                    "status": status.value,
                },
            )

        if path == f"/terminals/{TERMINAL_ID}/output/range":
            offset = int(request.url.params.get("offset", 0))
            length = int(request.url.params.get("length", 0))
            if offset == 0:
                # a fresh log_size() sweep — advance the script
                if len(self.log_series) > 1:
                    self.log_series.pop(0)
                self.log = self.log_series[0]
            return httpx.Response(200, json={"data": self.log[offset : offset + length]})

        if path == f"/terminals/{TERMINAL_ID}/output":
            if request.url.params.get("mode") == "last":
                if self.output_last_status == 500:
                    return httpx.Response(500, text="No response marker found")
                return httpx.Response(200, json={"output": self.last_output, "mode": "last"})
            return httpx.Response(
                200, json={"output": "line1\nline2\nPick one: [a] [b]", "mode": "full"}
            )

        if path == f"/terminals/{TERMINAL_ID}/input":
            return httpx.Response(200, json={"success": True})

        if path == f"/terminals/{TERMINAL_ID}/key":
            key = request.url.params.get("key", "")
            # Mirrors CAO's TMUX_KEY_PATTERN gate: arrow keys, Enter, Tab,
            # Escape, Space, a single alphanumeric, or a modifier combo.
            if key not in {"Up", "Down", "Left", "Right", "Enter", "Tab", "Escape", "Space"}:
                if not (len(key) == 1 and key.isalnum()):
                    return httpx.Response(400, text="Invalid tmux key name.")
            return httpx.Response(200, json={"success": True})

        if path.endswith("/terminals") and request.method == "POST":
            return httpx.Response(
                201,
                json={
                    "id": TERMINAL_ID,
                    "name": "w",
                    "provider": "claude_code",
                    "session_name": "s1",
                    "agent_profile": self.profile,
                },
            )

        return httpx.Response(404, text=f"unmocked {request.method} {path}")

    def inputs(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.path.endswith("/input")]


@pytest.fixture(autouse=True)
def _no_poll_delay(monkeypatch):
    """Every wait in this module is a poll loop; tests care about ORDER, not time."""
    monkeypatch.setattr(cao_client, "POLL_INTERVAL", 0)


def make_agent(fake: FakeCao, facts: FactLog | None = None) -> CaoAgent:
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler), base_url="http://cao")
    return CaoAgent("planner", TERMINAL_ID, "claude_code", "s1", http, facts)


# --------------------------------------------------------------------------
# The send/answer distinction — the single most load-bearing detail here
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_send_marks_the_message_as_orchestrated():
    fake = FakeCao([])
    await make_agent(fake).send("do the thing")
    params = fake.inputs()[0].url.params
    assert params["orchestration_type"] == "handoff"


@pytest.mark.asyncio
async def test_answer_omits_orchestration_type():
    """The distinction CAO enforces, and the reason answer() is its own method.

    `send_input` REFUSES an orchestrated message aimed at a terminal parked on
    WAITING_USER_ANSWER — only a real answer may resolve a live prompt. CAO's
    own `answer_user_prompt` posts message + sender_id and nothing else. If
    this ever regresses, the supervisor-answers-planner path starts failing
    with a 409 that reads like a CAO bug rather than ours.
    """
    fake = FakeCao([TerminalStatus.WAITING_USER_ANSWER])
    await make_agent(fake).answer("b")
    params = fake.inputs()[0].url.params
    assert "orchestration_type" not in params
    assert params["message"] == "b"


@pytest.mark.asyncio
async def test_answer_refuses_when_nothing_is_asking():
    fake = FakeCao([TerminalStatus.PROCESSING])
    with pytest.raises(NotWaiting, match="not waiting_user_answer"):
        await make_agent(fake).answer("b")
    assert fake.inputs() == [], "must not type into a live session"


@pytest.mark.asyncio
async def test_send_refuses_a_long_message():
    """`message` is a QUERY parameter on CAO's input route.

    A long prompt would be URL-encoded into the request line and written to
    access logs. Failing loudly beats silently logging a 40 KiB prompt.
    """
    with pytest.raises(CaoError, match="inline cap"):
        await make_agent(FakeCao([])).send("x" * 2000)


@pytest.mark.asyncio
async def test_press_sends_a_key_and_does_not_precheck_status():
    """The fallback for a prompt that is a MENU rather than a text field.

    Deliberately skips `answer()`'s status guard: a key press is also how you
    dismiss a startup dialog on a terminal that has not settled yet. The empty
    `statuses` script here would make a precheck read COMPLETED and refuse.
    """
    fake = FakeCao([])
    await make_agent(fake).press("Down")
    keys = [r for r in fake.requests if r.url.path.endswith("/key")]
    assert len(keys) == 1
    assert keys[0].url.params["key"] == "Down"


@pytest.mark.asyncio
async def test_press_surfaces_cao_key_validation_as_a_clear_error():
    with pytest.raises(CaoError, match="rejected key"):
        await make_agent(FakeCao([])).press("PageDown")


# --------------------------------------------------------------------------
# Status reads
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_missing_terminal_reads_as_crashed_not_as_http_error():
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(404, text="gone")),
        base_url="http://cao",
    )
    with pytest.raises(AgentCrashed):
        await CaoAgent("planner", TERMINAL_ID, "claude_code", "s1", http).status()


@pytest.mark.asyncio
async def test_unknown_status_degrades_rather_than_raising():
    """A CAO release adding a status member must not crash a live run."""

    def handler(request):
        return httpx.Response(
            200,
            json={
                "id": TERMINAL_ID,
                "name": "w",
                "provider": "claude_code",
                "session_name": "s1",
                "status": "hibernating",
            },
        )

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://cao")
    agent = CaoAgent("planner", TERMINAL_ID, "claude_code", "s1", http)
    assert await agent.status() is TerminalStatus.UNKNOWN


# --------------------------------------------------------------------------
# ask() — the composed turn
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ask_writes_the_prompt_to_a_file_and_sends_a_pointer(tmp_path):
    fake = FakeCao([TerminalStatus.COMPLETED], last_output="PLAN_READY")
    result = await ask(
        make_agent(fake),
        "a very long plan request\n" * 200,
        run_dir=tmp_path,
        label="plan.iter-1",
    )
    written = tmp_path / "prompts" / "plan.iter-1.md"
    assert written.read_text(encoding="utf-8").startswith("a very long plan request")
    sent = fake.inputs()[0].url.params["message"]
    assert str(written) in sent
    assert len(sent) < 500, "the pointer, not the prompt, travels in the URL"
    assert result.output == "PLAN_READY"


@pytest.mark.asyncio
async def test_an_idle_reading_before_any_work_is_not_a_settle(tmp_path):
    """The failure that killed the first live U3 run, in one second flat.

    CAO's status is a regex over the tmux screen, so a terminal that has been
    handed a task but has not yet drawn a spinner reads exactly like one that
    has finished.  Measured 2026-08-24: the first poll after `send()` returned
    IDLE, the turn was declared over with 12 characters of output, and the
    supervisor went on to do the entire triage into a dead run.

    An IDLE only counts once the agent has been SEEN working, and then only if
    it holds for `SETTLE_STABLE_POLLS`.
    """
    fake = FakeCao(
        [
            TerminalStatus.IDLE,        # the spinner has not rendered yet
            TerminalStatus.PROCESSING,  # ... now it has
            TerminalStatus.IDLE,        # a real settle has to survive
            TerminalStatus.IDLE,        # three consecutive
            TerminalStatus.IDLE,        # readings
        ],
        last_output="TRIAGE_DONE",
    )
    result = await ask(make_agent(fake), "go", run_dir=tmp_path, label="triage")
    assert result.output == "TRIAGE_DONE"
    polls = [r for r in fake.requests if r.url.path == f"/terminals/{TERMINAL_ID}"]
    assert len(polls) == 5, "settled on the first IDLE instead of waiting it out"


@pytest.mark.asyncio
async def test_a_growing_log_holds_a_completed_status_back(tmp_path):
    """The second live U3 failure, and the reason the status alone cannot rule.

    Measured 2026-08-24: CAO reported COMPLETED 110 seconds into a triage turn.
    The supervisor had printed an interim summary — "258 tests confirmed as
    baseline. Now writing the triage artifact." — which matches the completion
    pattern, and StatusMonitor's ready-latch pinned that verdict while the agent
    went on working.  The screen lies; the append-only log cannot.

    So a settle waits for the log to go quiet, and the output is read after.
    """
    fake = FakeCao(
        [TerminalStatus.COMPLETED],
        last_output="TECHNICAL",
        log_series=["ab", "abcd", "abcdef", "abcdef", "abcdef", "abcdef"],
    )
    result = await ask(make_agent(fake), "go", run_dir=tmp_path, label="triage")
    ranges = [r for r in fake.requests if r.url.path.endswith("/output/range")]
    assert len(ranges) > 3, "settled without ever consulting the log"
    assert result.output == "TECHNICAL"


@pytest.mark.asyncio
async def test_a_missing_log_is_not_a_veto(tmp_path):
    """Evidence we do not have cannot overrule evidence we do.

    `/output/range` failing means no cursor, not a busy agent — vetoing on it
    would turn an unavailable route into a hung turn.
    """
    fake = FakeCao([TerminalStatus.COMPLETED], last_output="APPROVED")

    async def broken_range(*_a, **_k):
        raise CaoError("no log")

    agent = make_agent(fake)
    agent.log_size = broken_range  # type: ignore[method-assign]
    result = await ask(agent, "go", run_dir=tmp_path, label="review")
    assert result.output == "APPROVED"


@pytest.mark.asyncio
async def test_completed_settles_on_the_first_reading(tmp_path):
    """COMPLETED is an explicit marker, not an inference from an empty screen.

    Making it wait too would tax every fast turn to buy nothing — CAO's own
    providers already guard COMPLETED against Claude's interim summaries.
    """
    fake = FakeCao([TerminalStatus.COMPLETED], last_output="APPROVED")
    result = await ask(make_agent(fake), "go", run_dir=tmp_path, label="review")
    polls = [r for r in fake.requests if r.url.path == f"/terminals/{TERMINAL_ID}"]
    assert result.output == "APPROVED" and len(polls) == 1


@pytest.mark.asyncio
async def test_an_agent_that_never_visibly_starts_settles_at_the_floor(tmp_path, monkeypatch):
    """Without a floor, an uncaught spinner would hold the turn until timeout.

    A terminal still at rest this long after being handed a task did not
    quietly finish — it never began — and the caller finds that out faster by
    being handed an empty turn than by waiting out ten minutes.
    """
    monkeypatch.setattr(cao_client, "POLL_INTERVAL", 0)
    monkeypatch.setattr(cao_client, "NEVER_STARTED_FLOOR", 0.0)
    fake = FakeCao([TerminalStatus.IDLE], last_output="")
    result = await ask(make_agent(fake), "go", run_dir=tmp_path, label="triage")
    assert result.settled_as is TerminalStatus.IDLE


@pytest.mark.asyncio
async def test_ask_answers_an_interactive_question_and_continues(tmp_path):
    """The path that is structurally impossible in CAO's workflow script tier.

    `step()` is a blocking POST that never surfaces a terminal_id, so nothing
    can observe or resolve a mid-turn prompt. Here it is an ordinary callback.
    """
    asked: list[str] = []

    async def supervisor(question: str) -> str:
        asked.append(question)
        return "a"

    fake = FakeCao(
        [
            TerminalStatus.PROCESSING,
            TerminalStatus.WAITING_USER_ANSWER,  # the poll loop observes the question
            TerminalStatus.WAITING_USER_ANSWER,  # answer()'s own precheck re-reads it
            TerminalStatus.COMPLETED,
        ],
        last_output="APPROVED",
    )
    result = await ask(
        make_agent(fake),
        "review this",
        run_dir=tmp_path,
        label="rev",
        on_question=supervisor,
    )

    assert result.questions_answered == 1
    assert "Pick one" in asked[0], "the handler sees the tail of the screen"
    assert result.output == "APPROVED"
    answer_req = fake.inputs()[1]
    assert "orchestration_type" not in answer_req.url.params


@pytest.mark.asyncio
async def test_ask_bounds_the_question_loop(tmp_path):
    """Measured, not hypothetical: a live deepseek run asked a SECOND question
    three seconds after its first was answered.

    Nothing stops an agent doing that indefinitely, and every round costs a real
    supervisor turn. Unbounded, "the supervisor answers the planner" becomes
    "the planner interrogates the supervisor until the budget runs out".
    """
    answers = 0

    async def always_answer(_q: str) -> str:
        nonlocal answers
        answers += 1
        return "a"

    # Never settles — it just keeps asking, exactly like the live case.
    fake = FakeCao([TerminalStatus.WAITING_USER_ANSWER] * 40)
    with pytest.raises(TooManyQuestions, match="underspecified"):
        await ask(
            make_agent(fake),
            "plan",
            run_dir=tmp_path,
            label="p",
            on_question=always_answer,
            max_questions=3,
            timeout=60,
        )
    assert answers == 3, "the bound must stop the loop, not merely report it afterwards"


@pytest.mark.asyncio
async def test_ask_without_a_handler_fails_fast_on_a_question(tmp_path):
    """Unattended default: do not burn the turn budget on a question no one hears.

    CAO classes WAITING_USER_ANSWER as a WORKING state, so left alone this
    would poll to the full timeout and surface as an ordinary timeout — hiding
    the actual cause.
    """
    fake = FakeCao([TerminalStatus.WAITING_USER_ANSWER])
    with pytest.raises(AgentTimeout, match="interactive question"):
        await ask(make_agent(fake), "plan", run_dir=tmp_path, label="p", timeout=30)


@pytest.mark.asyncio
async def test_ask_reports_extraction_failure_without_failing_the_turn(tmp_path):
    """A 500 from mode=last means the TEXT is unrecoverable, not the work.

    The agent's control file is the contractual channel; this text is the
    fallback. Raising here would discard a turn that actually completed.
    """
    fake = FakeCao([TerminalStatus.COMPLETED])
    fake.output_last_status = 500
    result = await ask(make_agent(fake), "plan", run_dir=tmp_path, label="p")
    assert result.output_available is False
    assert result.output == ""
    assert result.settled_as is TerminalStatus.COMPLETED


@pytest.mark.asyncio
async def test_ask_raises_on_a_crashed_agent(tmp_path):
    fake = FakeCao([TerminalStatus.ERROR])
    with pytest.raises(AgentCrashed):
        await ask(make_agent(fake), "plan", run_dir=tmp_path, label="p")


@pytest.mark.asyncio
async def test_output_unavailable_is_distinct_from_a_dead_terminal():
    fake = FakeCao([])
    fake.output_last_status = 500
    with pytest.raises(OutputUnavailable):
        await make_agent(fake).output("last")


# --------------------------------------------------------------------------
# Reconciliation support
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_adopt_rejects_a_terminal_now_holding_a_different_profile():
    """An id resolving does not prove it is still ours.

    CAO terminal ids are 8 hex characters and are reused. After a restart, the
    id the checkpoint remembers for `planner` may belong to something else;
    sending a Planner prompt to it would be a silent, confusing failure.
    """
    fake = FakeCao([TerminalStatus.IDLE], profile="developer")
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler), base_url="http://cao")
    session = CaoSession("s1", http)
    assert await session.adopt_existing("planner", TERMINAL_ID) is None


@pytest.mark.asyncio
async def test_adopt_accepts_a_matching_terminal():
    fake = FakeCao([TerminalStatus.IDLE], profile="planner")
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler), base_url="http://cao")
    session = CaoSession("s1", http)
    agent = await session.adopt_existing("planner", TERMINAL_ID)
    assert agent is not None and agent.terminal_id == TERMINAL_ID


@pytest.mark.asyncio
async def test_adopt_returns_none_for_a_vanished_terminal():
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(404)),
        base_url="http://cao",
    )
    assert await CaoSession("s1", http).adopt_existing("planner", TERMINAL_ID) is None


# --------------------------------------------------------------------------
# Facts
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_facts_record_observations_not_claims(tmp_path):
    facts = FactLog(tmp_path)
    fake = FakeCao([TerminalStatus.COMPLETED], last_output="PLAN_READY")
    await ask(make_agent(fake, facts), "plan", run_dir=tmp_path, label="plan.iter-1", facts=facts)
    rows = [json.loads(line) for line in (tmp_path / "facts.jsonl").read_text().splitlines()]
    events = [r["event"] for r in rows]
    assert events == ["turn_start", "send", "turn_end"]
    end = rows[-1]
    assert end["settled_as"] == "completed"
    assert end["terminal_id"] == TERMINAL_ID
    assert "outcome" not in end, "an outcome is a CLAIM; it belongs in claims.jsonl"


def test_fact_log_never_raises_on_an_unwritable_path():
    """Losing a log line must never take down a run that is otherwise fine."""
    FactLog(Path("/proc/nonexistent-dir")).record("turn_start", role="planner")


# ── teardown (P7) ────────────────────────────────────────────────────
#
# The leak this closes was measured, not theorised: six runs in one day left 41
# tmux windows and 28 provider processes standing, plus a 1.2 GB server log.


def _teardown_session(*, roster_after, delete_status=200):
    """A fake CAO that records what teardown actually asked it to do."""
    calls = {"deleted_terminals": [], "deleted_sessions": [], "roster_reads": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "DELETE" and path.startswith("/terminals/"):
            calls["deleted_terminals"].append(path.rsplit("/", 1)[-1])
            return httpx.Response(200, json={})
        if request.method == "GET" and path.endswith("/terminals"):
            calls["roster_reads"] += 1
            return httpx.Response(200, json=roster_after)
        if request.method == "DELETE" and path.startswith("/sessions/"):
            calls["deleted_sessions"].append(path.rsplit("/", 1)[-1])
            return httpx.Response(delete_status, json={})
        return httpx.Response(404, text=f"unexpected {request.method} {path}")

    http = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://cao"
    )
    session = CaoSession(session_name="cao-run-1", _http=http)
    for role, tid in (("planner", "aaaa1111"), ("developer", "bbbb2222")):
        session.agents[role] = CaoAgent(
            role=role,
            terminal_id=tid,
            provider="codex",
            session_name="cao-run-1",
            _http=http,
        )
    return session, calls


@pytest.mark.asyncio
async def test_teardown_closes_every_terminal_it_owns_and_drops_an_empty_session():
    session, calls = _teardown_session(roster_after=[])

    report = await session.teardown()

    assert sorted(calls["deleted_terminals"]) == ["aaaa1111", "bbbb2222"]
    assert calls["deleted_sessions"] == ["cao-run-1"]
    assert report["session_deleted"] is True
    assert sorted(report["closed"]) == ["developer", "planner"]
    assert session.agents == {}, "a closed terminal must not stay adoptable"


@pytest.mark.asyncio
async def test_teardown_leaves_a_session_that_still_holds_something_unknown():
    """The orphan doctrine, enforced.

    `ReconcileReport.orphans` reports and never deletes, because a leftover
    from a previous generation and a pane a PERSON opened by hand look
    identical from here. `DELETE /sessions/{name}` would take the second one
    with it, so teardown may only drop a session it has emptied itself.
    """
    session, calls = _teardown_session(roster_after=[{"id": "cccc3333"}])

    report = await session.teardown()

    assert sorted(calls["deleted_terminals"]) == ["aaaa1111", "bbbb2222"]
    assert calls["deleted_sessions"] == [], "someone else's pane is not ours to kill"
    assert report["session_deleted"] is False
    assert report["remaining"] == ["cccc3333"]


@pytest.mark.asyncio
async def test_an_unreadable_roster_keeps_the_session_rather_than_guessing():
    # Not being able to prove the session is empty is not evidence that it is.
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "DELETE" and request.url.path.startswith("/terminals/"):
            return httpx.Response(200, json={})
        if request.method == "GET":
            return httpx.Response(500, text="cao is having a moment")
        raise AssertionError(f"must not reach {request.method} {request.url.path}")

    http = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://cao"
    )
    session = CaoSession(session_name="cao-run-1", _http=http)
    session.agents["planner"] = CaoAgent(
        role="planner",
        terminal_id="aaaa1111",
        provider="codex",
        session_name="cao-run-1",
        _http=http,
    )

    report = await session.teardown()

    assert report["session_deleted"] is False
    assert report["remaining"] == ["<roster unreadable>"]


@pytest.mark.asyncio
async def test_teardown_never_raises_so_a_finished_run_stays_finished():
    # It runs after the digest is written. A teardown failure must not turn a
    # DONE run into a traceback on the operator's terminal.
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("cao-server went away")

    http = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://cao"
    )
    session = CaoSession(session_name="cao-run-1", _http=http)
    session.agents["planner"] = CaoAgent(
        role="planner",
        terminal_id="aaaa1111",
        provider="codex",
        session_name="cao-run-1",
        _http=http,
    )

    report = await session.teardown()

    assert report["closed"] == ["planner"]
    assert report["session_deleted"] is False
