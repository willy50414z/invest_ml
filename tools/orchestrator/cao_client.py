"""The interface layer: the ONLY component that speaks HTTP to CAO.

Everything above this file — the LangGraph graph, the routing, the guards —
deals in `CaoAgent` handles and outcomes. Everything below is CAO's terminal
API. Swap CAO out and this file is the only one that changes.

Two design rules run through the whole module, and both come from the same
place: **an agent's report is a CLAIM, an HTTP response is a FACT.**

1. This layer writes only facts. What it observed: which terminal, which
   status, when, how long, what came back. Claims are written by the agents
   themselves through `cao_state.py`, into a separate file. Merging the two
   would make "who was wrong?" unanswerable after the fact.
2. `answer()` is a distinct method from `send()`, not a flag on it. See its
   docstring — CAO refuses one of them in a state where it accepts the other,
   and collapsing them produces a 409 that reads like a bug.

Async throughout because two plan reviews run concurrently (nature=BOTH). A
blocking poll inside a node silently serialises that fan-out.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

import httpx

DEFAULT_BASE_URL = os.environ.get("CAO_API_BASE_URL", "http://127.0.0.1:9889")

# CAO's own default step budget. Interactive planning skills need far more,
# which is why every call site can override it.
DEFAULT_TURN_TIMEOUT = 600.0

# How long a freshly spawned terminal may take to reach IDLE. Provider init is
# shell warm-up + CLI startup + MCP server launch; CAO's own readiness wait
# allows ~120s and observes 15-30s typically.
DEFAULT_READY_TIMEOUT = 240.0

POLL_INTERVAL = 2.0

# An IDLE reading only counts once the agent has been SEEN working, and then
# only if it holds.  Measured 2026-08-24 on a live run: the first poll after
# `send()` — one second in — came back IDLE because the TUI had not yet
# rendered a spinner.  The turn was declared over with 12 characters of output
# while the supervisor went on to do the whole triage.  CAO's status is a regex
# over the tmux screen, so "no spinner yet" and "finished" look identical; the
# only thing that separates them is having seen the spinner in between.
#
# COMPLETED is trusted immediately — it is an explicit end-of-turn marker, and
# CAO's providers already guard it against Claude's interim summaries
# (`providers/claude_code.py`).  IDLE is the ambiguous one, and it is also the
# ONLY settle codex ever reports.
SETTLE_STABLE_POLLS = 3

# Max characters one `/output/range` read may request.  Mirrors CAO's own
# `TERMINAL_RANGE_MAX_LENGTH`; the server clamps to it regardless.
RANGE_MAX = 1024 * 1024

# The byte cursor's own settle rule.  A status that says "finished" is only
# believed once the on-disk log has stopped growing for this many consecutive
# reads.  Measured 2026-08-24: CAO reported COMPLETED 110 seconds into a live
# triage turn — the supervisor had printed an interim summary ("258 tests
# confirmed as baseline. Now writing the triage artifact.") which matches the
# completion pattern, and StatusMonitor's ready-latch pinned that verdict while
# the agent kept working.
SETTLE_QUIET_POLLS = 3

# Ceiling on the cursor's veto.  Reaching it is NOT an error: a log that is
# still moving means the agent is alive, and the caller is better served by a
# turn that keeps waiting than by one that returns a mid-turn frame.  Bounded
# so a terminal that renders forever cannot outlive the turn budget.
SETTLE_MAX_WAIT = 900.0

# The escape hatch for "it never visibly started at all".  Without it an agent
# whose spinner is never caught would hold the turn until `timeout` (600s+).
# A terminal that has sat at rest this long after being handed a task has not
# quietly finished — it never began, and saying so is more useful than waiting.
NEVER_STARTED_FLOOR = 120.0

# `POST /terminals/{id}/input` takes `message` as a QUERY PARAMETER, not a body
# field (confirmed in api/main.py::send_terminal_input and in every CAO caller).
# So a prompt travels in the URL: it is bounded by the server's request-line
# limit and it lands in HTTP access logs. Long prompts must go through
# `ask()`, which writes them to a file and sends a short pointer — the same
# convention CAO's own supervisor profile mandates ("ALWAYS write task
# descriptions to files before assigning them"). This cap makes the wrong path
# fail loudly instead of producing a truncated or logged prompt.
MAX_INLINE_MESSAGE = 1500

# How much scrollback tail to hand `on_question`. The full buffer can be
# megabytes; the question is always at the bottom.
QUESTION_TAIL_LINES = 120

# Ceiling on interactive questions answered within ONE turn. Measured, not
# guessed: a live deepseek run asked a second question 3s after its first was
# answered. Each round costs a real supervisor turn, so an unbounded loop lets
# one confused agent drain the budget. Five is generous for genuine
# clarification and tight enough that a loop is caught quickly.
MAX_QUESTIONS_PER_TURN = 5


class TerminalStatus(str, Enum):
    """Mirrors CAO's `models/terminal.py::TerminalStatus`.

    Copied rather than imported: this module must run without CAO's package on
    the path. `test_contract_matches_cao.py` pins the two together, so a new
    member upstream becomes a test failure here rather than an unhandled state
    at 3am.
    """

    UNKNOWN = "unknown"
    IDLE = "idle"
    PROCESSING = "processing"
    COMPLETED = "completed"
    WAITING_USER_ANSWER = "waiting_user_answer"
    ERROR = "error"


# A turn is over when the agent is back at rest. CAO's own step substrate
# accepts both, for a reason worth repeating: some providers (codex) never emit
# a COMPLETED marker and settle at IDLE instead.
SETTLED = frozenset({TerminalStatus.COMPLETED, TerminalStatus.IDLE})

# The agent is alive and busy. WAITING_USER_ANSWER belongs here, NOT in a
# failure set: CAO's `agent_step.py` classes it as a working state, and it is
# the state this whole architecture exists to be able to act on.
WORKING = frozenset({TerminalStatus.PROCESSING, TerminalStatus.WAITING_USER_ANSWER})


# --------------------------------------------------------------------------
# Errors
# --------------------------------------------------------------------------


class CaoError(Exception):
    """Base for every failure this layer raises."""


class AgentCrashed(CaoError):
    """The terminal reached ERROR: the provider process is gone or broken.

    Distinct from AgentTimeout on purpose — CAO draws the same line
    (kind="error" vs kind="timeout") because the recoveries differ. A crash
    means rebuild the terminal; a timeout means the agent may still be working.
    """


class AgentTimeout(CaoError):
    """The turn budget elapsed with the agent still working."""


class OutputUnavailable(CaoError):
    """`mode=last` could not find a response marker in the scrollback.

    CAO returns 500 here, deliberately ordered ahead of the 404 arm (issue
    #570): the terminal resolved and the route resolved, only the extraction
    failed. So this is NOT "the agent is gone" — it is "this turn's text could
    not be recovered", and the correct response is to fall back to the agent's
    control file rather than to rebuild anything.
    """


class NotWaiting(CaoError):
    """`answer()` was called on a terminal that is not asking anything."""


class TooManyQuestions(CaoError):
    """One turn exceeded its interactive-question budget.

    Read as a signal, not just a failure: an agent asking this many questions
    about one task is reporting that the task is underspecified. The caller
    should route it the way it routes NEEDS_INFORMATION rather than retry.
    """


class SpawnFailed(CaoError):
    """A terminal could not be created."""


# --------------------------------------------------------------------------
# Fact log
# --------------------------------------------------------------------------


class FactLog:
    """Append-only record of what this layer OBSERVED.

    Never what an agent said about itself. The companion `claims.jsonl` written
    by `cao_state.py` holds that, and keeping them in separate files is what
    lets a post-mortem line up "the reviewer claimed APPROVED" against "the
    terminal errored 40 seconds earlier".

    Best-effort by construction: a logging failure must never take down a run
    that is otherwise fine.
    """

    def __init__(self, run_dir: Path) -> None:
        self.path = Path(run_dir) / "facts.jsonl"

    def record(self, event: str, **fields: Any) -> None:
        row = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "event": event,
            **fields,
        }
        try:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        except OSError:
            pass


# --------------------------------------------------------------------------
# Agent handle
# --------------------------------------------------------------------------


@dataclass
class CaoAgent:
    """One long-lived CAO terminal, held for the whole run.

    Long-lived is the point: a terminal that survives across phases is a model
    session that remembers, so a Planner on its second pass recalls what it
    proposed and why the reviewer rejected it — rather than re-reading a review
    document cold. That is the single capability CAO's workflow script tier
    structurally cannot provide (it refuses `reuse_terminal_id`), and the
    reason this layer talks to the terminal API directly.
    """

    role: str
    terminal_id: str
    provider: str
    session_name: str
    _http: httpx.AsyncClient
    _facts: Optional[FactLog] = None

    # -- reads -------------------------------------------------------------

    async def status(self) -> TerminalStatus:
        """Live status. This is the whole reason for using CAO.

        Driving a CLI with plain `subprocess` gives an exit code and nothing
        else — "is it thinking, stuck, or waiting for me?" is unanswerable, so
        every wait degrades to a timeout. This one call replaces that guess
        with an answer.
        """
        r = await self._http.get(f"/terminals/{self.terminal_id}")
        if r.status_code == 404:
            raise AgentCrashed(f"terminal {self.terminal_id} ({self.role}) no longer exists")
        r.raise_for_status()
        raw = r.json().get("status")
        try:
            return TerminalStatus(raw)
        except ValueError:
            # An unrecognised status is treated as UNKNOWN rather than raised:
            # a CAO release adding a member should degrade this layer to
            # "cannot tell yet", not crash a run mid-phase. The pinning test
            # is what surfaces the addition.
            return TerminalStatus.UNKNOWN

    async def output(self, mode: str = "last") -> str:
        """`last` = the provider-extracted final reply. `full` = raw scrollback."""
        r = await self._http.get(f"/terminals/{self.terminal_id}/output", params={"mode": mode})
        if r.status_code == 500:
            raise OutputUnavailable(
                f"{self.role}: could not extract output (mode={mode}) from "
                f"terminal {self.terminal_id}: {r.text[:400]}"
            )
        if r.status_code == 404:
            raise AgentCrashed(f"terminal {self.terminal_id} ({self.role}) no longer exists")
        r.raise_for_status()
        return r.json()["output"]

    async def read_range(self, offset: int = 0, length: int = RANGE_MAX) -> str:
        """Read a window of the terminal's APPEND-ONLY on-disk log.

        A different channel from `output()` entirely, and that is the point.
        `output()` reads the rolling tmux buffer through a provider's regex;
        this reads the file CAO's `LogWriter` appends every output chunk to.
        No pattern matching, no rolling window, no ready-latch — just characters
        that only ever grow.  That independence is what makes it usable as a
        SECOND OPINION on whether a turn is over.

        An empty string means BOTH "nothing beyond this offset" and "no log file
        yet"; CAO does not distinguish them.
        """
        r = await self._http.get(
            f"/terminals/{self.terminal_id}/output/range",
            params={"offset": offset, "length": min(length, RANGE_MAX)},
        )
        if r.status_code == 404:
            raise AgentCrashed(f"terminal {self.terminal_id} ({self.role}) no longer exists")
        r.raise_for_status()
        data: str = r.json()["data"]
        return data

    async def log_size(self) -> int:
        """How much this terminal has written so far.  Monotonic; grows only.

        The asymmetry in how this may be read IS the design:

        - **Growing ⇒ the agent is alive.**  Reliable.  Something is rendering.
        - **Not growing ⇏ the agent is done.**  NOT reliable.  CAO's event bus
          has bounded per-subscriber queues and drops output chunks under a
          burst, so a quiet log can mean a stalled writer.

        So a growing log may VETO a "finished" verdict; a quiet one may never
        establish one on its own.  Counted in characters, not bytes: the range
        route decodes with ``errors="replace"``, so a byte count cannot be
        recovered from what comes back — and monotonicity is all this needs.
        """
        total = 0
        offset = 0
        # Bounded so a pathological log can never spin here.  Stopping early
        # only under-reports a size that is compared against itself.
        for _ in range(1024):
            chunk = await self.read_range(offset, RANGE_MAX)
            if not chunk:
                return total
            total += len(chunk)
            offset += RANGE_MAX
        return total

    # -- writes ------------------------------------------------------------

    async def send(self, message: str) -> None:
        """Deliver a task. Short messages only — see MAX_INLINE_MESSAGE.

        Carries `orchestration_type=handoff`, which is what marks this as task
        delivery rather than a prompt answer. That distinction is enforced
        server-side; see `answer()`.
        """
        if len(message) > MAX_INLINE_MESSAGE:
            raise CaoError(
                f"message is {len(message)} chars, over the {MAX_INLINE_MESSAGE} "
                "inline cap. `message` is a QUERY parameter on CAO's input route, "
                "so a long prompt would be logged and may exceed the request-line "
                "limit. Use ask(), which writes the prompt to a file and sends a "
                "pointer."
            )
        r = await self._http.post(
            f"/terminals/{self.terminal_id}/input",
            params={
                "message": message,
                "sender_id": "orchestrator",
                "orchestration_type": "handoff",
            },
        )
        if r.status_code == 409:
            raise NotWaiting(
                f"{self.role}: CAO refused task delivery — the terminal is parked "
                f"on an unanswered prompt. Answer it first. ({r.text[:200]})"
            )
        if r.status_code == 404:
            raise AgentCrashed(f"terminal {self.terminal_id} ({self.role}) no longer exists")
        r.raise_for_status()
        self._fact("send", role=self.role, terminal_id=self.terminal_id, chars=len(message))

    async def answer(self, text: str) -> None:
        """Answer an interactive prompt the agent is parked on.

        NOT a flag on `send()`, and the difference is not cosmetic. CAO's
        `send_input` refuses an ORCHESTRATED message (one carrying
        `orchestration_type`) aimed at a terminal showing
        WAITING_USER_ANSWER — the reasoning being that only a real answer
        should resolve a live prompt, never a task delivery pasted into it.
        CAO's own `answer_user_prompt` MCP tool posts `message` + `sender_id`
        and no orchestration type; this mirrors it exactly.

        The status precheck is CAO's too, and it is here so the failure reads
        as "nothing was asking" instead of arriving as a mystery 409 or, worse,
        succeeding by typing into a live session.
        """
        current = await self.status()
        if current is not TerminalStatus.WAITING_USER_ANSWER:
            raise NotWaiting(
                f"{self.role}: status is {current.value}, not waiting_user_answer. "
                "Nothing is asking; refusing to type into a live session."
            )
        r = await self._http.post(
            f"/terminals/{self.terminal_id}/input",
            params={"message": text, "sender_id": "orchestrator"},
        )
        r.raise_for_status()
        self._fact("answer", role=self.role, terminal_id=self.terminal_id, chars=len(text))

    async def press(self, key: str) -> None:
        """Send one tmux special key (`Down`, `Enter`, `Escape`, `a`, `C-c`, ...).

        The fallback path for a prompt that is a SELECTION MENU rather than a
        text field. Claude Code renders `AskUserQuestion` as an Ink menu — CAO's
        own detector keys on `↑/↓ to navigate|Enter to confirm ·` — and a menu
        may ignore pasted text, in which case navigating it is the only way to
        resolve it.

        Unlike `answer()` this does NOT precheck status: a key press is also how
        you dismiss a startup dialog on a terminal that has not settled yet.
        Callers that mean "answer a question" should use `answer()`.
        """
        r = await self._http.post(f"/terminals/{self.terminal_id}/key", params={"key": key})
        if r.status_code == 400:
            raise CaoError(f"{self.role}: CAO rejected key {key!r}: {r.text[:200]}")
        if r.status_code == 404:
            raise AgentCrashed(f"terminal {self.terminal_id} ({self.role}) no longer exists")
        r.raise_for_status()
        self._fact("press", role=self.role, terminal_id=self.terminal_id, key=key)

    async def close(self) -> None:
        """Tear the terminal down. Never raises — teardown is best-effort."""
        try:
            await self._http.delete(f"/terminals/{self.terminal_id}")
            self._fact("close", role=self.role, terminal_id=self.terminal_id)
        except (httpx.HTTPError, CaoError):
            pass

    # -- waits -------------------------------------------------------------

    async def wait_ready(self, timeout: float = DEFAULT_READY_TIMEOUT) -> None:
        """Block until the provider has finished initializing.

        WAITING_USER_ANSWER counts as ready. Some CLI builds open on a trust or
        upsell dialog, and CAO's own claude_code initialize() accepts that state
        for the same reason: the process is alive and reachable, which is what
        "ready" means here. The dialog is then resolved by the normal
        question path rather than by failing the spawn.
        """
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            st = await self.status()
            if st in SETTLED or st is TerminalStatus.WAITING_USER_ANSWER:
                return
            if st is TerminalStatus.ERROR:
                raise AgentCrashed(f"{self.role}: terminal errored during initialization")
            await asyncio.sleep(POLL_INTERVAL)
        raise AgentTimeout(f"{self.role}: not ready within {timeout}s")

    def _fact(self, event: str, **fields: Any) -> None:
        if self._facts is not None:
            self._facts.record(event, **fields)


# --------------------------------------------------------------------------
# Session
# --------------------------------------------------------------------------


@dataclass
class CaoSession:
    """One tmux session holding every role's terminal for a run."""

    session_name: str
    _http: httpx.AsyncClient
    facts: Optional[FactLog] = None
    agents: Dict[str, CaoAgent] = field(default_factory=dict)

    @classmethod
    async def connect(
        cls,
        session_name: str,
        *,
        base_url: str = DEFAULT_BASE_URL,
        run_dir: Optional[Path] = None,
        token: Optional[str] = None,
    ) -> "CaoSession":
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        http = httpx.AsyncClient(
            base_url=base_url,
            headers=headers,
            # Generous: terminal creation without defer_init blocks on provider
            # init. Every long WAIT in this module is a poll loop, not a held
            # socket, so this only bounds single round-trips.
            timeout=httpx.Timeout(300.0, connect=10.0),
        )
        return cls(
            session_name=session_name,
            _http=http,
            facts=FactLog(run_dir) if run_dir else None,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def teardown(self) -> Dict[str, Any]:
        """Close every terminal this process owns; drop the session if empty.

        Two steps rather than one `DELETE /sessions/{name}` on purpose, and the
        reason is the same one `ReconcileReport.orphans` documents: a terminal
        this run never opened and one a PERSON opened by hand in the same tmux
        session are indistinguishable from here.  Deleting the session outright
        would take the second with it.

        So: close what we hold a handle for, re-read the roster, and only drop
        the session when nothing is left.  A session left standing because
        something unknown is still in it is reported, not forced — the caller
        prints it and a human decides.

        Never raises.  Teardown runs after the work is done and its digest is
        written; a failure here must not turn a finished run into a failed one.
        """
        closed: List[str] = []
        for role, agent in list(self.agents.items()):
            await agent.close()  # best-effort by contract
            closed.append(role)
            self.agents.pop(role, None)

        remaining: List[str] = []
        session_deleted = False
        try:
            remaining = [str(row.get("id")) for row in await self.roster()]
        except (httpx.HTTPError, CaoError):
            # Could not establish that the session is empty, so do not delete
            # it.  Leaking a tmux session is recoverable; killing someone's
            # live pane is not.
            remaining = ["<roster unreadable>"]

        if not remaining:
            try:
                r = await self._http.delete(f"/sessions/{self.session_name}")
                session_deleted = r.status_code < 400
            except (httpx.HTTPError, CaoError):
                session_deleted = False

        report = {
            "closed": closed,
            "remaining": remaining,
            "session_deleted": session_deleted,
        }
        if self.facts:
            self.facts.record("teardown", **report)
        return report

    async def open_first(
        self, role: str, provider: str, cwd: str, allowed_tools: Optional[List[str]] = None
    ) -> CaoAgent:
        """Create the session and its first terminal (`POST /sessions`)."""
        params: Dict[str, Any] = {
            "agent_profile": role,
            "provider": provider,
            "session_name": self.session_name,
            "working_directory": cwd,
        }
        if allowed_tools:
            params["allowed_tools"] = ",".join(allowed_tools)
        r = await self._http.post("/sessions", params=params)
        if r.status_code >= 400:
            raise SpawnFailed(f"could not open session for {role}: {r.status_code} {r.text[:300]}")
        return self._adopt(role, provider, r.json())

    async def spawn(
        self,
        role: str,
        provider: str,
        cwd: str,
        allowed_tools: Optional[List[str]] = None,
        *,
        defer_init: bool = True,
    ) -> CaoAgent:
        """Add a terminal to the session.

        `defer_init=True` returns as soon as the tmux window and DB row exist,
        leaving provider init to a background task. That is what makes
        bootstrapping five roles concurrent rather than a 2-minute serial wait —
        spawn them all, then `wait_ready()` on all of them together. The caller
        MUST wait_ready before sending anything.

        `allowed_tools` here is a workflow-level tightening, applied on top of
        the profile's own. It is how a phase can be denied a capability the
        profile grants without editing the profile — the triage step running
        read-only, for instance.
        """
        params: Dict[str, Any] = {
            "agent_profile": role,
            "provider": provider,
            "working_directory": cwd,
            "defer_init": "true" if defer_init else "false",
        }
        if allowed_tools:
            params["allowed_tools"] = ",".join(allowed_tools)
        r = await self._http.post(
            f"/sessions/{self.session_name}/terminals",
            params=params,
            # An empty body is required alongside defer_init; CAO reads
            # `initial_message` from it and we deliberately send none — the
            # prompt goes through ask() so it is never a query parameter.
            json={} if defer_init else None,
        )
        if r.status_code >= 400:
            raise SpawnFailed(f"could not spawn {role}: {r.status_code} {r.text[:300]}")
        return self._adopt(role, provider, r.json())

    async def roster(self) -> List[Dict[str, Any]]:
        """Every terminal CAO has a RECORD of for this session.

        Read the caveat before using this for liveness: this route returns
        database rows (`list_terminals_by_session`) and does NOT compute live
        status — the `Terminal.status` field is documented "live only" and is
        populated by `GET /terminals/{id}`, not here. A row can therefore
        outlive its tmux window. Reconciliation uses this for the ROSTER and
        `CaoAgent.status()` for liveness; treating a row as proof of life is
        exactly the bug reconciliation exists to prevent.
        """
        r = await self._http.get(f"/sessions/{self.session_name}/terminals")
        r.raise_for_status()
        return r.json()

    async def adopt_existing(self, role: str, terminal_id: str) -> Optional[CaoAgent]:
        """Re-attach to a terminal from a previous process, if it is still ours.

        Returns None when the terminal is gone OR when it exists but carries a
        different `agent_profile`. That second check is not paranoia: a CAO
        terminal id is 8 hex characters and ids are reused, so "the id resolves"
        does not establish "this is still the planner". Sending a Planner prompt
        to whatever now holds that id would be a silent, confusing failure.
        """
        r = await self._http.get(f"/terminals/{terminal_id}")
        if r.status_code == 404:
            return None
        if r.status_code >= 400:
            return None
        data = r.json()
        if data.get("agent_profile") != role:
            return None
        if data.get("session_name") != self.session_name:
            return None
        return self._adopt(role, data.get("provider", ""), data)

    def _adopt(self, role: str, provider: str, payload: Dict[str, Any]) -> CaoAgent:
        agent = CaoAgent(
            role=role,
            terminal_id=payload["id"],
            provider=payload.get("provider") or provider,
            session_name=payload.get("session_name", self.session_name),
            _http=self._http,
            _facts=self.facts,
        )
        self.agents[role] = agent
        if self.facts:
            self.facts.record(
                "adopt", role=role, terminal_id=agent.terminal_id, provider=agent.provider
            )
        return agent


# --------------------------------------------------------------------------
# The composed turn
# --------------------------------------------------------------------------


@dataclass
class AskResult:
    """What one agent turn produced, plus what it cost to get there."""

    output: str
    settled_as: TerminalStatus
    seconds: float
    questions_answered: int
    prompt_path: str
    output_available: bool = True


QuestionHandler = Callable[[str], Awaitable[str]]


async def await_quiet_log(agent: CaoAgent) -> bool:
    """Hold until the terminal's on-disk log stops growing.  Returns whether it moved.

    This is the veto on the status heuristic, and it works by WAITING rather
    than by disbelieving: the screen has already said "finished", so the only
    question left is whether characters are still arriving.  While they are,
    the turn is not over — whatever the status says — so the caller simply does
    not get its answer yet.

    The asymmetry is load-bearing.  A moving log conclusively means the agent is
    alive.  A quiet log does NOT conclusively mean it is done — CAO's event bus
    drops output chunks under load — which is why quiet only ever RELEASES a
    verdict the status already reached, and never produces one on its own.

    Never raises.  A transport failure breaks the quiet streak rather than
    extending it: silence we could not observe is not silence we may act on.
    No cursor at all means no veto — evidence we do not have cannot overrule
    evidence we do.  Exhausting `SETTLE_MAX_WAIT` releases, because by then
    reading the outcome channels beats waiting longer.

    A True return means the output captured before this call was a mid-turn
    frame; the caller must re-read it.
    """
    started = time.monotonic()
    try:
        baseline = await agent.log_size()
    except (CaoError, httpx.HTTPError):
        return False

    size = baseline
    quiet_runs = 0
    while time.monotonic() - started < SETTLE_MAX_WAIT:
        await asyncio.sleep(POLL_INTERVAL)
        try:
            current = await agent.log_size()
        except (CaoError, httpx.HTTPError):
            quiet_runs = 0
            continue
        if current == size:
            quiet_runs += 1
            if quiet_runs >= SETTLE_QUIET_POLLS:
                break
        else:
            quiet_runs = 0
            size = current
    return size > baseline


async def ask(
    agent: CaoAgent,
    prompt: str,
    *,
    run_dir: Path,
    label: str,
    on_question: Optional[QuestionHandler] = None,
    timeout: float = DEFAULT_TURN_TIMEOUT,
    max_questions: int = MAX_QUESTIONS_PER_TURN,
    facts: Optional[FactLog] = None,
) -> AskResult:
    """Run one agent turn: deliver, watch, answer if asked, return.

    The prompt is written to `<run_dir>/prompts/<label>.md` and the agent is
    sent a short pointer. Two reasons, and the first is a hard constraint:
    CAO's input route takes `message` as a query parameter, so a long prompt
    would be URL-encoded into the request line and written to access logs.
    The second is that the prompt then survives as an artifact — when a run
    goes wrong, "what were we actually asked?" is answerable.

    `on_question` is what makes the supervisor-answers-planner path ordinary
    rather than special. When the agent parks on an interactive prompt, the
    tail of its screen is handed to this callback and the reply is typed back.
    Passing None means an interactive prompt is a hard failure instead — the
    honest default for an unattended run, because the alternative is burning
    the whole turn budget waiting for a human who is not there.

    `max_questions` bounds that loop, and it is not theoretical: a live
    deepseek run asked a SECOND question three seconds after its first was
    answered. Nothing stops an agent doing that indefinitely, and an unbounded
    question loop turns "the supervisor answers the planner" into "the planner
    interrogates the supervisor until the turn budget runs out" — with every
    round costing a real supervisor turn. Exceeding the bound raises
    `TooManyQuestions`, which the caller should treat as a NEEDS_INFORMATION
    signal: an agent this unsure is telling you the prompt is underspecified.
    """
    prompts_dir = Path(run_dir) / "prompts"
    prompts_dir.mkdir(parents=True, exist_ok=True)
    prompt_path = prompts_dir / f"{label}.md"
    prompt_path.write_text(prompt, encoding="utf-8")

    started = time.monotonic()
    answered = 0
    log = facts or agent._facts

    if log:
        log.record(
            "turn_start",
            role=agent.role,
            terminal_id=agent.terminal_id,
            label=label,
            prompt_path=str(prompt_path),
        )

    await agent.send(f"Your task is in {prompt_path}. Read that file and follow it exactly.")

    deadline = started + timeout
    observed_working = False
    settled_polls = 0
    while time.monotonic() < deadline:
        st = await agent.status()

        if st in WORKING:
            observed_working = True
            settled_polls = 0

        if st in SETTLED:
            settled_polls += 1
            credible = (
                st is TerminalStatus.COMPLETED
                or (observed_working and settled_polls >= SETTLE_STABLE_POLLS)
                or (time.monotonic() - started) >= NEVER_STARTED_FLOOR
            )
            if not credible:
                await asyncio.sleep(POLL_INTERVAL)
                continue

            # The status heuristic has said "finished"; the log gets a veto.
            # `output("last")` is read AFTER this returns, so a turn that was
            # still rendering yields its real final message rather than the
            # interim frame that fooled the status.
            log_moved = await await_quiet_log(agent)

            elapsed = time.monotonic() - started
            try:
                out, available = await agent.output("last"), True
            except OutputUnavailable:
                # Not fatal, and not a rebuild trigger. The agent's control
                # file is the contractual channel; this text is the fallback.
                # Reporting it as unavailable lets the caller go read the file
                # instead of retrying a turn that already ran.
                out, available = "", False
            if log:
                log.record(
                    "turn_end",
                    role=agent.role,
                    terminal_id=agent.terminal_id,
                    label=label,
                    settled_as=st.value,
                    settle_credible_by=(
                        "completed" if st is TerminalStatus.COMPLETED
                        else "stable-after-working" if observed_working
                        else "never-started-floor"
                    ),
                    log_moved_after_settle=log_moved,
                    seconds=round(elapsed, 1),
                    questions_answered=answered,
                    output_available=available,
                    output_chars=len(out),
                )
            return AskResult(out, st, elapsed, answered, str(prompt_path), available)

        if st is TerminalStatus.ERROR:
            if log:
                log.record(
                    "turn_crash", role=agent.role, terminal_id=agent.terminal_id, label=label
                )
            raise AgentCrashed(f"{agent.role} crashed during '{label}'")

        if st is TerminalStatus.WAITING_USER_ANSWER:
            if on_question is None:
                if log:
                    log.record(
                        "turn_blocked",
                        role=agent.role,
                        terminal_id=agent.terminal_id,
                        label=label,
                    )
                raise AgentTimeout(
                    f"{agent.role} is asking an interactive question during "
                    f"'{label}' and no handler was supplied. Either run with "
                    "interactive_planning enabled, or instruct the agent in its "
                    "prompt not to ask and to report NEEDS_INFORMATION instead."
                )
            if answered >= max_questions:
                if log:
                    log.record(
                        "turn_question_flood",
                        role=agent.role,
                        terminal_id=agent.terminal_id,
                        label=label,
                        answered=answered,
                    )
                raise TooManyQuestions(
                    f"{agent.role} asked more than {max_questions} questions during "
                    f"'{label}'. The task is underspecified; treat this as "
                    "NEEDS_INFORMATION rather than retrying."
                )
            question = _tail(await agent.output("full"), QUESTION_TAIL_LINES)
            reply = await on_question(question)
            await agent.answer(reply)
            answered += 1
            if log:
                log.record(
                    "question_answered",
                    role=agent.role,
                    terminal_id=agent.terminal_id,
                    label=label,
                    n=answered,
                )

        await asyncio.sleep(POLL_INTERVAL)

    if log:
        log.record(
            "turn_timeout",
            role=agent.role,
            terminal_id=agent.terminal_id,
            label=label,
            seconds=round(time.monotonic() - started, 1),
        )
    raise AgentTimeout(f"{agent.role} did not settle within {timeout}s during '{label}'")


def _tail(text: str, lines: int) -> str:
    return "\n".join(text.splitlines()[-lines:])
