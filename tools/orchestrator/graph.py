"""The invest_ml development workflow: LangGraph owns the flow, CAO owns agents.

Read ``~/.claude/skills/cao-external-orchestration/references/langgraph.md``
first — this is that worked example, specialised to this repo.

The rules this file is written to, all of which are load-bearing:

1. **A node calls, reads an outcome, and writes state.**  It never decides the
   next node.  There is no ``if outcome == ...: return "planning"`` in any node
   body; that lives in the routers below ``add_conditional_edges``.
2. **Routing consults ``contract.TRANSITIONS`` and nothing else.**  Guards
   (iteration ceilings, gate hits) are applied AFTER the table returns a target
   and may only redirect to HUMAN_REQUIRED/FAILED — never widen the legal set.
3. **Only two transitions are real forks.**  ``(ARBITRATION,
   APPROVE_WITH_CHANGES)`` and ``(IMPLEMENTATION, FAILED)``.  Only there is a
   supervisor proposal consulted, and ``classify_proposal`` still vetoes it.
4. **Every polling node is ``async def``.**  A synchronous poll would serialise
   the parallel review fan-out silently — same answers, twice the wall clock,
   invisible in the output.
5. **RECONCILE is the entry point on every run.**  Near no-op when fresh; on a
   resume it is the only thing standing between the graph and a set of stale
   terminal ids.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import operator
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any, Dict, List, Optional, Sequence, TypedDict

import factcheck
import gates
import notify
from limits import detect_quota_block
import cao_client
from cao_client import (
    CaoError,
    CaoSession,
    FactLog,
    TooManyQuestions,
    ask,
)
from config import (
    ADJUDICATOR_ROLE,
    ALLOWED_TOOLS,
    CAO_BASE_URL,
    CONSULTANT_ROLE,
    INVEST_LAB_ROOT,
    PROMPTS_DIR,
    REPO_ROOT,
    WorkflowConfig,
)
from contract import (
    OUTCOMES,
    TRANSITIONS,
    Role,
    State,
    aggregate_reviews,
    classify_proposal,
    default_next,
    is_forkable,
)
from reconcile import reconcile
from runlog import write_digest

# ── node names ───────────────────────────────────────────────────────
#
# One node per pipeline state, except PLAN_REVIEW which is three: the fan-out
# pair plus the join.  Node names are lowercase state names so routers can
# return `default_next(...).value.lower()` directly.

N_RECONCILE = "reconcile"
N_TRIAGE = "triage"
N_PLANNING = "planning"
N_REVIEW_ENG = "review_eng"
N_REVIEW_CEO = "review_ceo"
N_PLAN_REVIEW = "plan_review"  # the join
N_ARBITRATION = "arbitration"
N_ADJUDICATION = "adjudication"
N_IMPLEMENTATION = "implementation"
N_CODE_REVIEW = "code_review"
N_ESCALATE = "human_required"
N_DONE = "done"
N_FAILED = "failed"

SENTINEL = re.compile(r"CAO_OUTCOME:\s*([A-Z_]+)")

#: The token an answering agent returns when the answer is not in the repo, or
#: when the question is a decision rather than a fact.
NEEDS_HUMAN = "NEEDS_HUMAN"


def _is_needs_human(text: str) -> bool:
    """True when a whole answer is the refusal token.

    Matched on the whole reply (or its last line), not as a substring: an answer
    that happens to MENTION the escalation path — "…otherwise this is
    NEEDS_HUMAN territory" — is still an answer, and treating it as a refusal
    would throw away a real one.
    """
    stripped = (text or "").strip().strip("`*.\"'\u3002")
    if stripped.upper() == NEEDS_HUMAN:
        return True
    lines = [ln.strip().strip("`*.\"'\u3002") for ln in (text or "").splitlines() if ln.strip()]
    return bool(lines) and lines[-1].upper() == NEEDS_HUMAN

#: Where a human may send a parked run with ``--resume``.  Anything else is
#: refused (and lands in FAILED) rather than guessed at — a typo must not
#: silently restart a phase that writes code.
RESUME_TARGETS = frozenset(
    {N_TRIAGE, N_PLANNING, N_IMPLEMENTATION, N_CODE_REVIEW, N_DONE, N_FAILED}
)

#: What the WORKFLOW books when an agent burns its whole question budget
#: without finishing the turn.  The agent claimed nothing — it is still
#: mid-question — so this is the orchestrator choosing a route, and it is
#: recorded in facts.jsonl (never claims.jsonl) with
#: ``outcome_synthesised=True``.  Keeping that distinction is the entire
#: reason the two channels exist: afterwards you can still tell what the
#: agent said from what the interface decided on its behalf.
#:
#: Every value routes somewhere conservative — an agent this unsure is
#: telling you the task is underspecified, which is a supervisor's problem
#: before it is a human's.  REVIEWER is deliberately absent: neither
#: APPROVED nor CHANGES_REQUESTED means "I could not tell", so a flood
#: there stops for a human rather than being dressed up as a review.
QUESTION_FLOOD_OUTCOME: Dict[Role, str] = {
    Role.PLANNER: "NEEDS_INFORMATION",        # -> ADJUDICATION
    Role.PLAN_REVIEWER: "NEEDS_INFORMATION",  # -> ADJUDICATION
    Role.DEVELOPER: "IMPLEMENTATION_BLOCKED", # -> ADJUDICATION
    Role.ARBITER: "NEEDS_HUMAN_DECISION",     # -> HUMAN_REQUIRED
}


@dataclass(frozen=True)
class TurnResult:
    """What one turn produced, plus which signal ended it.

    ``via`` is worth keeping: "control-file+grace" means CAO never reported the
    terminal as settled and we proceeded on the file alone — a standing measure
    of how much the status detection is drifting.
    """

    output: str
    settled_as: str
    via: str


class DevState(TypedDict, total=False):
    """Flow state.  Everything the routers read must be in here."""

    task: str
    run_id: str
    base_ref: str
    invest_lab_baseline: str
    test_baseline: int

    size: str
    nature: str

    #: role -> terminal_id.  The field that makes reconciliation necessary: it
    #: points at OS processes living outside the checkpoint.
    handles: Dict[str, str]

    #: Parallel branches join here.  Each entry carries its plan_iter so a
    #: re-plan loop can ignore the previous round's verdicts (the reducer is
    #: append-only by design and cannot be reset).
    review_outcomes: Annotated[List[Dict[str, Any]], operator.add]

    plan_iter: int
    code_review_iter: int
    retry: int

    last_outcome: Optional[str]
    last_proposal: Optional[Dict[str, Any]]
    last_error: Optional[str]

    gate_hits: List[str]
    gate_redirect: Optional[str]
    changed_files: List[str]
    needs_code_review: bool

    escalation: Dict[str, Any]
    human_decision: Dict[str, Any]
    final_state: str


# ── prompt rendering ─────────────────────────────────────────────────


def render_prompt(name: str, **tokens: Any) -> str:
    """Fill ``prompts/<name>.md``.

    ``{{TOKEN}}`` rather than ``str.format``: the templates contain literal
    braces (JSON shapes, shell snippets) and a formatter would choke on them or,
    worse, silently eat one.
    """
    text = (PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8")
    for key, value in tokens.items():
        text = text.replace("{{" + key + "}}", str(value))
    leftover = re.findall(r"\{\{([A-Z_]+)\}\}", text)
    if leftover:
        raise KeyError(f"prompt {name} has unfilled tokens: {sorted(set(leftover))}")
    return text


def vocabulary(role: Role) -> str:
    return ", ".join(sorted(OUTCOMES[role]))


# ── reading what an agent reported ───────────────────────────────────


def read_claim(
    run_dir: Path, phase: State, role: Role, label: str = ""
) -> Optional[Dict[str, Any]]:
    """The control file is authoritative; a missing one is not fatal here."""
    suffix = f".{label}" if label else ""
    path = run_dir / f"{phase.value.lower()}.{role.value}{suffix}.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def outcome_of(
    run_dir: Path, phase: State, role: Role, output: str, label: str = ""
) -> tuple[Optional[str], Optional[Dict[str, Any]]]:
    """Control file first, sentinel line second, ``None`` third.

    The fallback is not decoration: ``output(mode="last")`` returning 500 is a
    known CAO behaviour that does NOT mean the agent died, and re-running a
    whole phase over a missing scrollback marker is the expensive wrong answer.
    """
    claim = read_claim(run_dir, phase, role, label)
    if claim and claim.get("outcome") in OUTCOMES[role]:
        return claim["outcome"], claim
    match = SENTINEL.search(output or "")
    if match and match.group(1) in OUTCOMES[role]:
        return match.group(1), claim
    return None, claim


# ── the workflow ─────────────────────────────────────────────────────


class Workflow:
    """Binds the graph's nodes to one CAO session and one run's config."""

    def __init__(self, session: CaoSession, cfg: WorkflowConfig, facts: FactLog) -> None:
        self.session = session
        self.cfg = cfg
        self.facts = facts
        #: Telegram, and a no-op when nobody has configured it (see notify.py).
        #: It fires only where a human becomes the NEXT ACTOR — quota hit,
        #: answer ladder exhausted, gate parked the run, run finished — not on
        #: every node, because a channel that buzzes a dozen times per run is
        #: a channel nobody reads the thirteenth message of.
        self.notifier = notify.Notifier(
            run_id=cfg.run_id, run_dir=cfg.run_dir, facts=facts
        )
        # Two plan reviews run CONCURRENTLY when nature=BOTH, and either may
        # park on a question.  They would then drive the ONE supervisor
        # terminal at the same time — interleaved keystrokes into a single
        # tmux pane, with each branch reading the other's reply.  The lock
        # serialises the answering, not the reviews.
        self._supervisor_lock = asyncio.Lock()
        # The consultant has its own single terminal, so it needs its own lock
        # for the same reason the supervisor does.
        self._consultant_lock = asyncio.Lock()
        # The adjudicator is the last read-only rung and also has one terminal;
        # serialise it for the same reason as consultant.
        self._adjudicator_lock = asyncio.Lock()
        # …and so does the plan reviewer, for the SAME reason one step earlier.
        # The comment above worried about the two reviews driving the one
        # SUPERVISOR terminal.  They also drive the one PLAN_REVIEWER terminal,
        # which is the terminal they are actually issued against.
        #
        # Observed on p6-20260827, the first nature=BOTH run: both hats sent
        # their prompt into pane 7cb68146, both turns read back the SAME 223
        # characters of output, and only `review.ceo.iter-0.json` was ever
        # written.  The eng hat's outcome came back `via: status` — screen
        # state, not a control file — so a turn that never ran was scored
        # CHANGES_REQUESTED.  The join then merged two CHANGES_REQUESTED into
        # CONFLICT and spent an arbiter turn resolving a disagreement that did
        # not exist; the arbiter's own summary says "ENG 帽無產出".
        #
        # This serialises the two hats onto their shared terminal.  They are no
        # longer concurrent — that is the cost, and it is worth paying: two
        # sequential real reviews beat one real review plus a phantom.
        self._plan_reviewer_lock = asyncio.Lock()
        self._answer_seq = 0
        self._consultations = 0
        self._rulings = 0
        #: A ``--resume`` note, delivered to the FIRST agent turn after the
        #: resume and then cleared.  The escalation payload advertises this
        #: field, so it has to actually arrive somewhere; without it a human
        #: who writes "the plan is already finished, just report it" watches
        #: the agent redo the work.
        self._pending_note = ""

    # -- helpers ------------------------------------------------------

    @property
    def run_dir(self) -> Path:
        return self.cfg.run_dir

    def _cao_state_cmd(self, phase: State, role: Role, label: str = "") -> str:
        script = Path(__file__).resolve().parent / "cao_state.py"
        label_arg = f" \\\n      --label {label}" if label else ""
        return (
            f"python {script} report \\\n"
            f"      --run-dir {self.run_dir} \\\n"
            f"      --role {role.value} \\\n"
            f"      --phase {phase.value} \\\n"
            f"      --outcome <one of: {vocabulary(role)}> \\\n"
            f"      --summary '<a few sentences>'{label_arg}"
        )

    async def _notify_quota(self, where: str, detail: str, *, key: str) -> None:
        """A provider limit is the one failure a human can only WAIT OUT.

        Every other escalation asks someone to decide something; this one asks
        them to come back later, or to move the role to another provider pool.
        Worth its own message because the useful response is different.
        """
        await self.notifier.asend(
            notify.EVENT_QUOTA_BLOCKED,
            f"{where} 撞到 provider 額度",
            detail,
            fields={"where": where},
            dedup_key=f"quota:{key}",
        )

    async def _supervisor_answers(self, question: str) -> str:
        """Answer a worker's mid-turn question — the ladder, top to bottom.

        This is the one capability that only exists on this tier: CAO's script
        tier never surfaces a terminal_id, so it cannot observe — let alone
        resolve — a mid-turn prompt.

        ``worker asks -> supervisor searches the repo -> (NEEDS_HUMAN) ->
        consultant searches deeper -> (NEEDS_HUMAN) -> adjudicator gives a
        cited read-only ruling or declines -> the run stops for a person.``

        The consultant rung exists because most "it is not in the repo" answers
        are really "nobody looked hard enough".  It is deliberately ONE rung and
        it is capped: a ladder that keeps growing is just a way of making the
        human harder to reach, and the human escalation is the thing that stops
        an unanswerable JUDGEMENT from being answered by an invention.
        """
        async with self._supervisor_lock:
            self._answer_seq += 1
            seq = self._answer_seq
            agent = self.session.agents[Role.SUPERVISOR.value]
            self.facts.record("question_asked", n=seq, question=question[-500:])
            result = await ask(
                agent,
                render_prompt(
                    "answer_question",
                    QUESTION=question,
                    REPO_ROOT=REPO_ROOT,
                    RUN_DIR=self.run_dir,
                ),
                run_dir=self.run_dir,
                label=f"answer.{seq:02d}",
                facts=self.facts,
                timeout=self.cfg.turn_timeout,
            )
        answer = result.output.strip()
        # There is no outcome to be missing here: whatever came back IS the
        # answer the worker will act on. A rate-limit banner delivered as an
        # answer fails nothing and corrupts everything downstream, so it is
        # turned into a miss — which then tries the consultant, on a DIFFERENT
        # provider and therefore a different quota pool.
        quota = detect_quota_block(answer)
        if quota:
            self.facts.record("quota_blocked", role=Role.SUPERVISOR.value, n=seq, detail=quota)
            await self._notify_quota(Role.SUPERVISOR.value, quota, key=f"supervisor:{seq}")
            answer = NEEDS_HUMAN
        else:
            self.facts.record("question_answered_by_supervisor", n=seq, answer=answer[:500])
        if not _is_needs_human(answer):
            return answer
        final = await self._consultant_answers(question, seq)
        if _is_needs_human(final):
            # Supervisor, consultant AND adjudicator all came back empty, so
            # the worker will now report its conservative outcome and the run
            # is headed for a person.  Saying so HERE rather than at the
            # eventual interrupt is the difference between answering while the
            # agent is still warm and reading about it afterwards.
            await self.notifier.asend(
                notify.EVENT_QUESTION_ESCALATED,
                "答案階梯用盡，agent 的問題需要人回答",
                question[-1500:],
                fields={"question_no": seq, "run_dir": str(self.run_dir)},
                dedup_key=f"question_escalated:{seq}",
            )
        return final

    async def _consultant_answers(self, question: str, seq: int) -> str:
        """One deeper search, by a read-only agent that may also decline.

        Returns the consultant's answer, or ``NEEDS_HUMAN`` — which the worker's
        own prompt tells it to treat as "report the conservative outcome".  The
        escalation path is therefore never removed, only given one more chance
        to be answered from evidence.
        """
        if not self.cfg.enable_consultant:
            return NEEDS_HUMAN
        async with self._consultant_lock:
            if self._consultations >= self.cfg.max_consultations:
                self.facts.record(
                    "consultation_budget_exhausted",
                    n=seq,
                    limit=self.cfg.max_consultations,
                )
                return NEEDS_HUMAN
            self._consultations += 1
            used = self._consultations
            self.facts.record("consulted", n=seq, consultation=used)
            agent = self.session.agents.get(CONSULTANT_ROLE)
            if agent is None:
                self.facts.record("consultation_unavailable", n=seq)
                return await self._adjudicator_answers(question, seq)
            try:
                result = await ask(
                    agent,
                    render_prompt(
                        "consultant",
                        QUESTION=question,
                        REPO_ROOT=REPO_ROOT,
                        INVEST_LAB_ROOT=INVEST_LAB_ROOT,
                    ),
                    run_dir=self.run_dir,
                    label=f"consult.{seq:02d}",
                    # No handler: the consultant asking a question would have
                    # nobody to answer it, and it is the last rung anyway.
                    on_question=None,
                    facts=self.facts,
                    timeout=self.cfg.turn_timeout,
                )
            except CaoError as exc:
                self.facts.record("consultation_failed", n=seq, error=str(exc))
                return await self._adjudicator_answers(question, seq)
        advice = result.output.strip()
        quota = detect_quota_block(advice)
        if quota:
            self.facts.record(
                "quota_blocked", role=CONSULTANT_ROLE, n=seq, detail=quota
            )
            await self._notify_quota(CONSULTANT_ROLE, quota, key=f"consultant:{seq}")
            return await self._adjudicator_answers(question, seq)
        declined = _is_needs_human(advice)
        # Advice, never a claim: the consultant files no outcome and its answer
        # is not something an agent "said" about its own phase.
        self.facts.record(
            "consultation_result",
            n=seq,
            declined=declined,
            advice=advice[:500],
        )
        if not declined:
            return advice
        return await self._adjudicator_answers(question, seq)

    async def _adjudicator_answers(self, question: str, seq: int) -> str:
        """The last rung: cited judgement, still read-only and refusable.

        Read-only in exactly the consultant's sense: no outcome vocabulary, no
        shell, no fs_write — what changed is what it is allowed to answer, not
        what it can do. Its reply is advice (facts.jsonl), never a claim.
        """
        if not self.cfg.enable_adjudicator:
            return NEEDS_HUMAN
        agent = self.session.agents.get(ADJUDICATOR_ROLE)
        if agent is None:
            self.facts.record("ruling_unavailable", n=seq)
            return NEEDS_HUMAN
        async with self._adjudicator_lock:
            if self._rulings >= self.cfg.max_rulings:
                self.facts.record(
                    "ruling_budget_exhausted",
                    n=seq,
                    limit=self.cfg.max_rulings,
                )
                return NEEDS_HUMAN
            self._rulings += 1
            used = self._rulings
            self.facts.record("ruling_requested", n=seq, ruling=used)
            try:
                result = await ask(
                    agent,
                    render_prompt(
                        "adjudicator",
                        QUESTION=question,
                        REPO_ROOT=REPO_ROOT,
                        INVEST_LAB_ROOT=INVEST_LAB_ROOT,
                    ),
                    run_dir=self.run_dir,
                    label=f"ruling.{seq:02d}",
                    on_question=None,
                    facts=self.facts,
                    timeout=self.cfg.turn_timeout,
                )
            except CaoError as exc:
                self.facts.record("ruling_failed", n=seq, error=str(exc))
                return NEEDS_HUMAN
        advice = result.output.strip()
        quota = detect_quota_block(advice)
        if quota:
            self.facts.record(
                "quota_blocked", role=ADJUDICATOR_ROLE, n=seq, detail=quota
            )
            await self._notify_quota(ADJUDICATOR_ROLE, quota, key=f"adjudicator:{seq}")
            return NEEDS_HUMAN
        declined = _is_needs_human(advice)
        self.facts.record(
            "ruling_result",
            n=seq,
            declined=declined,
            advice=advice[:500],
        )
        return NEEDS_HUMAN if declined else advice

    async def _gate_factcheck(self, state: DevState) -> Dict[str, Any]:
        """ADVISORY ONLY. Never routes, never suppresses the interrupt."""
        out: Dict[str, Any] = {
            "ran": False,
            "advisory": True,
            "gate_hits": list(state.get("gate_hits", [])),
            "changed": list(state.get("changed_files", [])),
            "diff_stat": "",
            "verdict": None,
            "not_run_reason": None,
        }
        try:
            evidence = await asyncio.to_thread(
                factcheck.diff_evidence, state.get("base_ref"), repo_root=REPO_ROOT
            )
        except Exception as exc:  # pragma: no cover - defensive boundary
            out["not_run_reason"] = f"{type(exc).__name__}: {exc}"
            return out
        out["diff_stat"] = evidence.get("diff_stat", "")
        if evidence.get("error"):
            out["not_run_reason"] = str(evidence["error"])
            return out
        if self.session is None:
            out["not_run_reason"] = "no session"
            return out

        agents = getattr(self.session, "agents", {}) or {}
        agent = None
        prompt_name = "gate_factcheck"
        if self.cfg.enable_adjudicator:
            agent = agents.get(ADJUDICATOR_ROLE)
        if agent is None and self.cfg.enable_consultant:
            agent = agents.get(CONSULTANT_ROLE)
            prompt_name = "gate_factcheck"
        if agent is None:
            out["not_run_reason"] = "no read-only agent"
            return out

        prompt = render_prompt(
            prompt_name,
            TASK=state.get("task", ""),
            GATE_HITS="\n".join(out["gate_hits"]) or "(none)",
            CHANGED_FILES="\n".join(out["changed"]) or "(none)",
            DIFF_STAT=evidence.get("diff_stat", "") or "(empty)",
            PATCH=evidence.get("patch", "") or "(empty)",
        )
        try:
            result = await asyncio.wait_for(
                ask(
                    agent,
                    prompt,
                    run_dir=self.run_dir,
                    label="gate-factcheck",
                    on_question=None,
                    facts=self.facts,
                    timeout=self.cfg.factcheck_timeout,
                ),
                timeout=self.cfg.factcheck_timeout,
            )
        except asyncio.TimeoutError:
            out["not_run_reason"] = f"timeout after {self.cfg.factcheck_timeout:g}s"
            return out
        except CaoError as exc:
            out["not_run_reason"] = f"CaoError: {exc}"
            return out
        except Exception as exc:  # pragma: no cover - defensive boundary
            out["not_run_reason"] = f"{type(exc).__name__}: {exc}"
            return out

        verdict = result.output.strip()
        quota = detect_quota_block(verdict)
        if quota:
            out["not_run_reason"] = f"quota: {quota}"
            return out
        out["ran"] = True
        out["verdict"] = verdict
        return out

    async def _watch_control_file(
        self, phase: State, role: Role, label: str, deadline: float
    ) -> Optional[Dict[str, Any]]:
        """Poll for this turn's control file until *deadline*.

        Runs in a thread because it is synchronous file I/O and this coroutine
        shares an event loop with the parallel review branches (and, under
        LangGraph Studio, with the server itself).
        """
        while time.monotonic() < deadline:
            claim = await asyncio.to_thread(
                read_claim, self.run_dir, phase, role, label
            )
            if claim and claim.get("outcome") in OUTCOMES[role]:
                return claim
            await asyncio.sleep(self.cfg.control_poll)
        return None

    async def _ask_until_reported(
        self,
        agent: Any,
        prompt: str,
        *,
        phase: State,
        role: Role,
        label: str,
        prompt_label: str,
        on_question: Any,
    ) -> "TurnResult":
        """Run one turn, using the CONTROL FILE as the signal that it finished.

        The obvious implementation — ``await ask(...)``, then read the control
        file — makes a successful turn depend on CAO guessing right, because
        ``ask`` only returns once the *status* says settled.  And that status is
        a regex over a TUI screen: ``claude_code`` and ``deepseek`` have no ERROR
        path at all, and ``GET /terminals/{id}`` never checks that the tmux
        window still exists.  A missed "settled" would fail a turn whose work
        was already done and already filed.

        So both are watched at once and the control file wins.  When it lands
        first, the terminal still gets ``settle_grace`` seconds to finish tidying
        up (see the config note) before the run moves on.
        """
        deadline = time.monotonic() + self.cfg.turn_timeout
        ask_task = asyncio.create_task(
            ask(
                agent,
                prompt,
                run_dir=self.run_dir,
                label=prompt_label,
                on_question=on_question,
                max_questions=self.cfg.max_questions,
                timeout=self.cfg.turn_timeout,
                facts=self.facts,
            )
        )
        watch_task = asyncio.create_task(
            self._watch_control_file(phase, role, label, deadline)
        )

        done, _ = await asyncio.wait(
            {ask_task, watch_task}, return_when=asyncio.FIRST_COMPLETED
        )

        if ask_task in done:
            await self._drain(watch_task)
            result = ask_task.result()  # re-raises CaoError for the caller
            return TurnResult(result.output, result.settled_as.value, "status")

        if watch_task.result() is None:
            # The watcher hit the turn deadline without ever seeing a control
            # file. That is not "reported"; let ask finish or time out on its
            # own terms so the caller sees the real failure.
            result = await ask_task
            return TurnResult(result.output, result.settled_as.value, "status")

        # The control file landed first: the turn has SUCCEEDED. Give the
        # terminal a bounded moment to settle so a developer that reports before
        # its last write does not get its diff read mid-flight.
        try:
            result = await asyncio.wait_for(
                asyncio.shield(ask_task), timeout=self.cfg.settle_grace
            )
            return TurnResult(result.output, result.settled_as.value, "control-file")
        except asyncio.TimeoutError:
            await self._drain(ask_task)
            self.facts.record(
                "settled_by_control_file",
                role=role.value,
                phase=phase.value,
                label=label,
                grace=self.cfg.settle_grace,
                detail="terminal never settled; the control file is authoritative",
            )
            output = await self._best_effort_output(agent)
            return TurnResult(output, "unsettled", "control-file+grace")
        except CaoError:
            # Crashed or timed out AFTER filing a valid outcome — the work is
            # done and recorded, so the crash is not this turn's problem.
            self.facts.record(
                "reported_then_failed", role=role.value, phase=phase.value, label=label
            )
            output = await self._best_effort_output(agent)
            return TurnResult(output, "crashed-after-report", "control-file")

    @staticmethod
    async def _drain(task: "asyncio.Task") -> None:
        """Cancel and absorb a task, so a finished turn leaves nothing pending."""
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass

    async def _best_effort_output(self, agent: Any) -> str:
        """The agent's last output, or ``""``.  Never raises: this is a nicety
        for the digest, and a 500 here has never meant the agent failed."""
        try:
            return await agent.output("last")
        except Exception:  # noqa: BLE001 - deliberately total
            return ""

    async def _turn(
        self,
        *,
        role: Role,
        phase: State,
        prompt: str,
        label: str = "",
    ) -> tuple[Optional[str], Optional[Dict[str, Any]], Optional[str]]:
        """One agent turn → ``(outcome, claim, error)``.  No routing decisions."""
        agent = self.session.agents.get(role.value)
        if agent is None:
            return None, None, f"{role.value} has no terminal"
        if self._pending_note:
            prompt = (
                "## 來自人的指示（優先於下面的任務描述）\n\n"
                f"{self._pending_note}\n\n---\n\n" + prompt
            )
            self.facts.record("resume_note_delivered", role=role.value, phase=phase.value)
            self._pending_note = ""
        on_question = self._supervisor_answers if self.cfg.interactive else None
        # The supervisor cannot answer its own question without deadlocking.
        if role is Role.SUPERVISOR:
            on_question = None
        try:
            result = await self._ask_until_reported(
                agent,
                prompt,
                phase=phase,
                role=role,
                label=label,
                prompt_label=label or f"{phase.value.lower()}.{role.value}",
                on_question=on_question,
            )
        except TooManyQuestions as exc:
            # Not a crash: the agent is telling you the task is underspecified.
            # Book the conservative outcome for its role rather than losing the
            # run to a timeout — and mark it as OURS, not the agent's.
            fallback = QUESTION_FLOOD_OUTCOME.get(role)
            self.facts.record(
                "question_flood",
                role=role.value,
                phase=phase.value,
                limit=self.cfg.max_questions,
                outcome=fallback,
                outcome_synthesised=True,
                detail=str(exc),
            )
            if fallback is None:
                return None, None, f"TooManyQuestions: {exc}"
            return fallback, None, None
        except CaoError as exc:
            self.facts.record(
                "turn_error", role=role.value, phase=phase.value, error=str(exc)
            )
            return None, None, f"{type(exc).__name__}: {exc}"
        outcome, claim = outcome_of(self.run_dir, phase, role, result.output, label)
        if outcome is None:
            # A quota-blocked CLI prints its banner and returns to its prompt, so
            # CAO reports a perfectly healthy settled terminal and the only
            # symptom is a missing outcome. Checked ONLY here, where an outcome
            # is already absent, so an agent that merely DISCUSSED rate limiting
            # can never be mistaken for a blocked one.
            quota = detect_quota_block(result.output)
            if quota:
                self.facts.record(
                    "quota_blocked", role=role.value, phase=phase.value, detail=quota
                )
                await self._notify_quota(
                    f"{role.value}/{phase.value}",
                    quota,
                    key=f"turn:{role.value}:{phase.value}:{label}",
                )
                return None, claim, quota
            return None, claim, (
                f"{role.value} finished {phase.value} without a readable outcome "
                f"(settled_as={result.settled_as}, via={result.via})"
            )
        self.facts.record(
            "outcome",
            role=role.value,
            phase=phase.value,
            outcome=outcome,
            label=label,
            via=result.via,
        )
        return outcome, claim, None

    # -- nodes --------------------------------------------------------

    async def _ensure_session_exists(self) -> Optional[str]:
        """Create the tmux session if this run has none yet.

        ``reconcile`` only ever calls ``spawn``, which needs the session to
        already exist — so the very first terminal has to come from
        ``open_first``.  It lives here rather than at startup so that BUILDING
        the graph has no side effects: LangGraph Studio constructs a graph just
        to render it, and a construction that silently spawns six agent
        terminals would be a nasty surprise.

        Returns the bootstrap terminal's id so the caller can hand it to
        reconciliation as a remembered handle.  Without that, reconcile sees no
        handle for the supervisor and spawns a SECOND one, leaving the first as
        an orphan for the whole run — a live claude_code process nobody talks
        to.
        """
        try:
            roster = await self.session.roster()
        except Exception:
            roster = []
        if roster:
            return None
        role = Role.SUPERVISOR
        agent = await self.session.open_first(
            role.value,
            self.cfg.provider_for[role.value],
            str(REPO_ROOT),
            list(ALLOWED_TOOLS[role]),
        )
        await agent.wait_ready()
        return agent.terminal_id

    async def reconcile_node(self, state: DevState) -> Dict[str, Any]:
        """Facts only.  Policy — what to do about them — belongs to the router."""
        bootstrap = await self._ensure_session_exists()
        remembered = dict(state.get("handles") or {})
        if bootstrap and Role.SUPERVISOR.value not in remembered:
            remembered[Role.SUPERVISOR.value] = bootstrap
        report = await reconcile(
            self.session,
            roles=self.cfg.role_names,
            remembered=remembered,
            provider_for=self.cfg.providers,
            cwd=str(REPO_ROOT),
            allowed_tools=self.cfg.tools,
            facts=self.facts,
        )
        self.facts.record("reconciled", summary=report.summary(), orphans=report.orphans)
        update: Dict[str, Any] = {"handles": report.handles}
        if report.ok and (state.get("escalation") or {}).get("roles"):
            # A reconciliation escalation that reconciliation itself has just
            # resolved.  LangGraph merges node output into state, so NOT
            # writing the key leaves the stale payload in place — and
            # `route_after_reconcile` reads `escalation["roles"]` before
            # anything else.  The run would then latch: every resume re-enters
            # through reconcile, reconcile comes back clean, and the graph
            # bounces straight back to ESCALATE quoting a summary that is no
            # longer true.  Observed on p5b-20260826, where the facts log has
            # `needs_decision: []` and an `escalated` event 3ms apart.
            # Only `roles`-bearing payloads are cleared: a gate escalation is
            # not reconciliation's to resolve.
            update["escalation"] = {}
        if not report.ok:
            update["escalation"] = {
                "reason": "reconciliation needs a decision",
                "roles": report.needs_decision,
                "detail": report.summary(),
                "why": (
                    "An interrupted turn's effects are not observable from "
                    "outside. Re-running a plan review is free; re-running an "
                    "implementation may duplicate half a feature."
                ),
            }
        return update

    async def triage_node(self, state: DevState) -> Dict[str, Any]:
        outcome, claim, error = await self._turn(
            role=Role.SUPERVISOR,
            phase=State.TRIAGE,
            prompt=render_prompt(
                "code_supervisor",
                TASK=state["task"],
                REPO_ROOT=REPO_ROOT,
                RUN_DIR=self.run_dir,
                REPORT_CMD=self._cao_state_cmd(State.TRIAGE, Role.SUPERVISOR),
                OUTCOMES="SMALL, MEDIUM, LARGE",
            ),
        )
        return {
            "last_outcome": outcome,
            "last_error": error,
            "size": outcome or "",
            "nature": (claim or {}).get("nature") or "TECHNICAL",
        }

    async def planning_node(self, state: DevState) -> Dict[str, Any]:
        label = f"plan.iter-{state.get('plan_iter', 0)}"
        outcome, _, error = await self._turn(
            role=Role.PLANNER,
            phase=State.PLANNING,
            prompt=render_prompt(
                "planner",
                TASK=state["task"],
                REPO_ROOT=REPO_ROOT,
                RUN_DIR=self.run_dir,
                ITER=state.get("plan_iter", 0),
                NATURE=state.get("nature", "TECHNICAL"),
                REPORT_CMD=self._cao_state_cmd(State.PLANNING, Role.PLANNER, label),
                OUTCOMES=vocabulary(Role.PLANNER),
            ),
            label=label,
        )
        return {"last_outcome": outcome, "last_error": error}

    async def _review(self, state: DevState, mode: str, label_stem: str) -> Dict[str, Any]:
        it = state.get("plan_iter", 0)
        label = f"{label_stem}.iter-{it}"
        async with self._plan_reviewer_lock:
            return await self._review_turn(state, mode, label, it)

    async def _review_turn(
        self, state: DevState, mode: str, label: str, it: int
    ) -> Dict[str, Any]:
        outcome, _, error = await self._turn(
            role=Role.PLAN_REVIEWER,
            phase=State.PLAN_REVIEW,
            prompt=render_prompt(
                "plan_reviewer",
                TASK=state["task"],
                REPO_ROOT=REPO_ROOT,
                RUN_DIR=self.run_dir,
                MODE=mode,
                ITER=it,
                REPORT_CMD=self._cao_state_cmd(
                    State.PLAN_REVIEW, Role.PLAN_REVIEWER, label
                ),
                OUTCOMES=vocabulary(Role.PLAN_REVIEWER),
            ),
            label=label,
        )
        return {
            "review_outcomes": [
                {"outcome": outcome, "mode": mode, "iter": it, "error": error}
            ]
        }

    async def review_eng_node(self, state: DevState) -> Dict[str, Any]:
        return await self._review(state, "TECHNICAL", "review.eng")

    async def review_ceo_node(self, state: DevState) -> Dict[str, Any]:
        return await self._review(state, "BUSINESS", "review.ceo")

    async def plan_review_join(self, state: DevState) -> Dict[str, Any]:
        """Collapse this round's reviews into the one outcome the router uses."""
        it = state.get("plan_iter", 0)
        this_round = [r for r in state.get("review_outcomes", []) if r.get("iter") == it]
        outcomes = [r["outcome"] for r in this_round if r.get("outcome")]
        errors = [r["error"] for r in this_round if r.get("error")]
        if not outcomes:
            return {
                "last_outcome": None,
                "last_error": "; ".join(errors) or "no review outcome",
                "plan_iter": it + 1,
            }
        merged = aggregate_reviews(outcomes)
        self.facts.record("reviews_merged", round=it, inputs=outcomes, merged=merged)
        return {"last_outcome": merged, "last_error": None, "plan_iter": it + 1}

    async def arbitration_node(self, state: DevState) -> Dict[str, Any]:
        outcome, claim, error = await self._turn(
            role=Role.ARBITER,
            phase=State.ARBITRATION,
            prompt=render_prompt(
                "arbiter",
                TASK=state["task"],
                REPO_ROOT=REPO_ROOT,
                RUN_DIR=self.run_dir,
                REPORT_CMD=self._cao_state_cmd(State.ARBITRATION, Role.ARBITER),
                OUTCOMES=vocabulary(Role.ARBITER),
            ),
        )
        return {
            "last_outcome": outcome,
            "last_error": error,
            "last_proposal": (claim or {}).get("proposal"),
        }

    async def adjudication_node(self, state: DevState) -> Dict[str, Any]:
        outcome, claim, error = await self._turn(
            role=Role.SUPERVISOR,
            phase=State.ADJUDICATION,
            prompt=render_prompt(
                "adjudication",
                TASK=state["task"],
                REPO_ROOT=REPO_ROOT,
                RUN_DIR=self.run_dir,
                TRIGGER=state.get("last_outcome") or state.get("last_error") or "unknown",
                REPORT_CMD=self._cao_state_cmd(State.ADJUDICATION, Role.SUPERVISOR),
                OUTCOMES="RESOLVED_IN_REPO, NEEDS_REPLAN, NEEDS_HUMAN",
            ),
        )
        return {
            "last_outcome": outcome,
            "last_error": error,
            "last_proposal": (claim or {}).get("proposal"),
        }

    async def implementation_node(self, state: DevState) -> Dict[str, Any]:
        impl_label = f"impl.attempt-{state.get('retry', 0)}"
        outcome, claim, error = await self._turn(
            role=Role.DEVELOPER,
            phase=State.IMPLEMENTATION,
            prompt=render_prompt(
                "developer",
                TASK=state["task"],
                REPO_ROOT=REPO_ROOT,
                RUN_DIR=self.run_dir,
                SIZE=state.get("size", "MEDIUM"),
                REPORT_CMD=self._cao_state_cmd(
                    State.IMPLEMENTATION, Role.DEVELOPER, impl_label
                ),
                OUTCOMES=vocabulary(Role.DEVELOPER),
            ),
            label=impl_label,
        )

        # Observing what the change touched is reading a fact, not choosing a
        # route: the router below decides what the facts mean.  Run on EVERY
        # exit, not just IMPLEMENTATION_COMPLETE — a blocked developer that
        # rewrote the frozen universe still needs a human.
        # to_thread, not a bare call: this shells out to git and (on a
        # completed implementation) to the whole pytest suite.  Minutes of
        # blocking on the event loop would stall every other branch — and under
        # LangGraph Studio it is a hard error, not merely slow.
        report = await asyncio.to_thread(
            gates.evaluate,
            state["base_ref"],
            invest_lab_baseline=state.get("invest_lab_baseline"),
            test_baseline=state.get("test_baseline"),
            run_suite=outcome == "IMPLEMENTATION_COMPLETE",
        )
        self.facts.record(
            "gates",
            summary=report.summary(),
            hits=[str(h) for h in report.hits],
            needs_independent_review=report.needs_independent_review,
            independent_review_reasons=list(report.independent_review_reasons),
        )
        redirect = report.redirect
        return {
            "last_outcome": outcome,
            "last_error": error,
            "last_proposal": (claim or {}).get("proposal"),
            "gate_hits": [str(h) for h in report.hits],
            "gate_redirect": redirect.value if redirect else None,
            "changed_files": list(report.changed),
            "needs_code_review": report.needs_code_review,
            "escalation": (
                {
                    "reason": "deterministic gate",
                    "hits": [str(h) for h in report.hits],
                    "suite_tail": report.suite_tail,
                    "needs_independent_review": report.needs_independent_review,
                    "independent_review_reasons": list(report.independent_review_reasons),
                }
                if redirect
                else state.get("escalation", {})
            ),
        }

    async def code_review_node(self, state: DevState) -> Dict[str, Any]:
        it = state.get("code_review_iter", 0)
        outcome, _, error = await self._turn(
            role=Role.REVIEWER,
            phase=State.CODE_REVIEW,
            prompt=render_prompt(
                "reviewer",
                TASK=state["task"],
                REPO_ROOT=REPO_ROOT,
                RUN_DIR=self.run_dir,
                CHANGED="\n".join(state.get("changed_files") or []) or "(none detected)",
                REPORT_CMD=self._cao_state_cmd(
                    State.CODE_REVIEW, Role.REVIEWER, f"code-review.iter-{it}"
                ),
                OUTCOMES=vocabulary(Role.REVIEWER),
            ),
            label=f"code-review.iter-{it}",
        )
        return {"last_outcome": outcome, "last_error": error, "code_review_iter": it + 1}

    async def escalate_node(self, state: DevState) -> Dict[str, Any]:
        """Stop the graph and hand everything to a human.

        ``interrupt()`` is the reason LangGraph earns its place here: the
        checkpointer holds the whole run, and ``Command(resume=...)`` continues
        it later without re-deriving anything.
        """
        blocked = detect_quota_block(state.get("last_error") or "")
        payload = {
            "run_id": state.get("run_id"),
            "task": state.get("task"),
            "reason": state.get("escalation") or {"reason": state.get("last_error")},
            "last_outcome": state.get("last_outcome"),
            "plan_iter": state.get("plan_iter", 0),
            "code_review_iter": state.get("code_review_iter", 0),
            "gate_hits": state.get("gate_hits", []),
            "run_dir": str(self.run_dir),
            "resume_with": {
                "next": "one of: " + ", ".join(sorted(RESUME_TARGETS)),
                "note": "free text handed to the next agent turn",
            },
        }
        if blocked:
            # Deliberately NOT retried or slept through: a five-hour limit would
            # mean a five-hour sleeping graph. The checkpointer already makes
            # picking this up later cheap, so the honest move is to stop and say
            # what to wait for.
            payload["provider_quota"] = blocked
            payload["what_to_do"] = (
                "This is a provider quota, not a broken agent or prompt — "
                "re-running now would only spend more of it. Wait for the reset, "
                "then resume this same run; the checkpoint holds everything. "
                "Reassigning the role to a different provider in config.py is the "
                "other way out (each provider is a separate quota pool)."
            )
        if (
            (state.get("escalation") or {}).get("reason") == "deterministic gate"
            and self.cfg.enable_gate_factcheck
        ):
            try:
                payload["factcheck"] = await self._gate_factcheck(state)
            except Exception as exc:  # advisory only: the gate still interrupts
                payload["factcheck"] = {
                    "ran": False,
                    "advisory": True,
                    "gate_hits": list(state.get("gate_hits", [])),
                    "changed": list(state.get("changed_files", [])),
                    "diff_stat": "",
                    "verdict": None,
                    "not_run_reason": f"{type(exc).__name__}: {exc}",
                }
            self.facts.record(
                "gate_factcheck",
                ran=payload["factcheck"]["ran"],
                not_run_reason=payload["factcheck"].get("not_run_reason"),
            )
        self.facts.record("escalated", **{"reason": json.dumps(payload["reason"])[:400]})
        # Sent BEFORE interrupt(), which suspends the graph and never returns
        # until a human resumes it.  De-duplicated on the reason because
        # LangGraph re-executes a node body from the top on resume: without a
        # marker every ``--resume`` would re-send the escalation that was just
        # dealt with.
        resume_cmd = (
            f".venv/bin/python tools/orchestrator/graph.py "
            f"--run-id {state.get('run_id')} --resume '{{\"next\": \"...\", \"note\": \"...\"}}'"
        )
        await self.notifier.asend(
            notify.EVENT_HUMAN_REQUIRED,
            "流程停下來等人裁示",
            json.dumps(payload["reason"], ensure_ascii=False, default=str)[:1200],
            fields={
                "task": (state.get("task") or "").strip().splitlines()[:1],
                "last_outcome": state.get("last_outcome"),
                "gate_hits": state.get("gate_hits") or [],
                "provider_quota": payload.get("provider_quota"),
                "run_dir": str(self.run_dir),
                "resume": resume_cmd,
            },
            dedup_key=(
                "human_required:"
                + json.dumps(payload["reason"], sort_keys=True, default=str)[:300]
                + f":{state.get('last_outcome')}"
            ),
        )
        decision = interrupt(payload)
        if not isinstance(decision, dict):
            decision = {"next": str(decision)}
        self._pending_note = str(decision.get("note") or "").strip()
        return {"human_decision": decision}

    async def done_node(self, state: DevState) -> Dict[str, Any]:
        return await self._finish(state, "DONE")

    async def failed_node(self, state: DevState) -> Dict[str, Any]:
        return await self._finish(state, "FAILED")

    async def _finish(self, state: DevState, final: str) -> Dict[str, Any]:
        path = await asyncio.to_thread(
            write_digest,
            run_id=state.get("run_id", "unknown"),
            run_dir=self.run_dir,
            task=state.get("task", ""),
            final_state=final,
            state=state,
        )
        self.facts.record("digest", path=str(path), final_state=final)
        await self.notifier.asend(
            notify.EVENT_RUN_FINISHED,
            f"workflow 結束：{final}",
            f"digest：{path}",
            fields={
                "final_state": final,
                "changed_files": (state.get("changed_files") or [])[:20],
                "gate_hits": state.get("gate_hits") or [],
                "last_error": (state.get("last_error") or "")[:300],
            },
            dedup_key=f"finished:{final}",
        )
        print(f"\n{final} — digest: {path}")
        await self._release_terminals(final)
        return {"final_state": final}

    async def _release_terminals(self, final: str) -> None:
        try:
            await _tear_down_if_finished(self.session, final, self.cfg)
        except Exception as exc:
            self.facts.record(
                "teardown_failed",
                final_state=final,
                error=repr(exc)[:200],
            )
            print(f"terminal teardown failed after {final}: {exc!r}")

    # -- routers ------------------------------------------------------
    #
    # Every one of these consults TRANSITIONS and then applies guards.  None of
    # them widens the legal set.

    def _next(self, current: State, state: DevState) -> str:
        outcome = state.get("last_outcome")
        if outcome is None:
            return N_ESCALATE
        try:
            legal = TRANSITIONS[(current, outcome)]
        except KeyError:
            # A contract violation, not a routing choice.
            return N_ESCALATE
        target = legal[0]
        if is_forkable(current, outcome):
            target = self._apply_proposal(current, outcome, state, legal)
        return target.value.lower()

    def _apply_proposal(
        self,
        current: State,
        outcome: str,
        state: DevState,
        legal: Sequence[State],
    ) -> State:
        """The two genuine forks.  A vetoed proposal is the interesting signal."""
        proposal = state.get("last_proposal") or {}
        raw = proposal.get("state")
        if not raw:
            return legal[0]
        try:
            proposed = State(raw)
        except ValueError:
            proposed = None
        if proposed is None or proposed not in legal:
            self.facts.record(
                "proposal_vetoed",
                state=current.value,
                outcome=outcome,
                proposed=raw,
                taken=legal[0].value,
                why=(
                    "not in the outcome's legal set"
                    if proposed
                    else "not a known state"
                ),
                classification=(
                    classify_proposal(current, proposed) if proposed else "illegal"
                ),
                reason=proposal.get("reason", ""),
            )
            return legal[0]
        self.facts.record(
            "proposal_accepted",
            state=current.value,
            outcome=outcome,
            proposed=proposed.value,
            reason=proposal.get("reason", ""),
        )
        return proposed

    def route_after_reconcile(self, state: DevState) -> str:
        if state.get("escalation", {}).get("roles"):
            return N_ESCALATE
        if state.get("human_decision"):
            return self.route_after_escalate(state)
        return N_TRIAGE

    def route_after_triage(self, state: DevState) -> str:
        return self._next(State.TRIAGE, state)

    def route_after_planning(self, state: DevState) -> Any:
        target = self._next(State.PLANNING, state)
        if target != State.PLAN_REVIEW.value.lower():
            return target
        nature = (state.get("nature") or "TECHNICAL").upper()
        if nature == "BOTH":
            return [N_REVIEW_ENG, N_REVIEW_CEO]
        return [N_REVIEW_CEO] if nature == "BUSINESS" else [N_REVIEW_ENG]

    def route_after_plan_review(self, state: DevState) -> str:
        outcome = state.get("last_outcome")
        # Guard AFTER the table: a ceiling may only redirect a legal move.
        if (
            outcome == "CHANGES_REQUESTED"
            and state.get("plan_iter", 0) >= self.cfg.max_plan_review_iterations
        ):
            state.setdefault(
                "escalation",
                {
                    "reason": "plan review iteration ceiling reached",
                    "iterations": state.get("plan_iter", 0),
                },
            )
            return N_ESCALATE
        return self._next(State.PLAN_REVIEW, state)

    def route_after_arbitration(self, state: DevState) -> str:
        return self._next(State.ARBITRATION, state)

    def route_after_adjudication(self, state: DevState) -> str:
        return self._next(State.ADJUDICATION, state)

    def route_after_implementation(self, state: DevState) -> str:
        redirect = state.get("gate_redirect")
        if redirect == State.FAILED.value:
            return N_FAILED
        if redirect == State.HUMAN_REQUIRED.value:
            return N_ESCALATE
        outcome = state.get("last_outcome")
        if outcome == "FAILED" and state.get("retry", 0) >= self.cfg.max_retry:
            return N_ADJUDICATION  # the conservative arm; never loop unbounded
        target = self._next(State.IMPLEMENTATION, state)
        if target == State.CODE_REVIEW.value.lower():
            wanted = self.cfg.enable_code_review or (
                self.cfg.code_review_on_research_diff
                and state.get("needs_code_review", False)
            )
            return N_CODE_REVIEW if wanted else N_DONE
        return target

    def route_after_code_review(self, state: DevState) -> str:
        outcome = state.get("last_outcome")
        if (
            outcome == "CHANGES_REQUESTED"
            and state.get("code_review_iter", 0) >= self.cfg.max_code_review_iterations
        ):
            return N_ESCALATE
        return self._next(State.CODE_REVIEW, state)

    def route_after_escalate(self, state: DevState) -> str:
        decision = state.get("human_decision") or {}
        nxt = str(decision.get("next", "")).strip().lower()
        return nxt if nxt in RESUME_TARGETS else N_FAILED


# ``interrupt`` is imported lazily so this module can be imported (and its
# routers unit-tested) without langgraph installed.
try:  # pragma: no cover - trivial
    from langgraph.types import interrupt
except ImportError:  # pragma: no cover
    def interrupt(payload):  # type: ignore[misc]
        raise RuntimeError("langgraph is not installed: pip install '.[orchestration]'")


def _targets(state: State, *extra: str) -> List[str]:
    """Every node a router for *state* may return, derived from TRANSITIONS.

    Passed to ``add_conditional_edges`` as its path map, which buys two things:
    LangGraph raises if a router ever returns a node outside the declared set,
    and Studio can actually DRAW the pipeline — without a path map it cannot
    know where a conditional edge leads, so the diagram degenerates to a single
    node pointing at __end__.

    Derived rather than hand-listed so the map cannot drift away from the
    transition table it is supposed to mirror.  ``extra`` covers the targets
    that are policy rather than table: the escalation node (guards), and the
    two places the orchestrator collapses a table answer (CODE_REVIEW -> DONE
    when review is not wanted).
    """
    nodes = {
        target.value.lower()
        for (source, _), targets in TRANSITIONS.items()
        if source is state
        for target in targets
    }
    return sorted(nodes | {N_ESCALATE} | set(extra))


def _announced(wf: Workflow, name: str, fn):
    """Wrap a node so ENTERING it can be announced on Telegram.

    Wrapped here rather than in ``run()``'s stream loop because Studio never
    calls that loop: a notification that works on only one of the two entry
    points is worse than none, because it teaches you to trust a channel that
    goes quiet exactly when you switch tools.

    Off unless ``node_enter`` is in the config's ``events`` — and when it is
    off the node is returned UNWRAPPED, so a run that does not want the
    play-by-play pays nothing for it, not even a skipped call per node.
    """
    if not (wf.notifier.configured and wf.notifier.cfg.wants(notify.EVENT_NODE_ENTER)):
        return fn

    async def announced(state: DevState, *args: Any, **kwargs: Any) -> Any:
        await wf.notifier.asend(
            notify.EVENT_NODE_ENTER,
            f"進入 {name}",
            fields={
                "last_outcome": state.get("last_outcome"),
                "plan_iter": state.get("plan_iter"),
                "code_review_iter": state.get("code_review_iter"),
            },
        )
        return await fn(state, *args, **kwargs)

    announced.__name__ = getattr(fn, "__name__", name)
    return announced


def build_graph(wf: Workflow):
    """Wire the nodes.  All branching lives here, never in a node body."""
    from langgraph.graph import END, StateGraph

    g = StateGraph(DevState)
    g.add_node(N_RECONCILE, _announced(wf, N_RECONCILE, wf.reconcile_node))
    g.add_node(N_TRIAGE, _announced(wf, N_TRIAGE, wf.triage_node))
    g.add_node(N_PLANNING, _announced(wf, N_PLANNING, wf.planning_node))
    g.add_node(N_REVIEW_ENG, _announced(wf, N_REVIEW_ENG, wf.review_eng_node))
    g.add_node(N_REVIEW_CEO, _announced(wf, N_REVIEW_CEO, wf.review_ceo_node))
    g.add_node(N_PLAN_REVIEW, _announced(wf, N_PLAN_REVIEW, wf.plan_review_join))
    g.add_node(N_ARBITRATION, _announced(wf, N_ARBITRATION, wf.arbitration_node))
    g.add_node(N_ADJUDICATION, _announced(wf, N_ADJUDICATION, wf.adjudication_node))
    g.add_node(N_IMPLEMENTATION, _announced(wf, N_IMPLEMENTATION, wf.implementation_node))
    g.add_node(N_CODE_REVIEW, _announced(wf, N_CODE_REVIEW, wf.code_review_node))
    g.add_node(N_ESCALATE, _announced(wf, N_ESCALATE, wf.escalate_node))
    g.add_node(N_DONE, _announced(wf, N_DONE, wf.done_node))
    g.add_node(N_FAILED, _announced(wf, N_FAILED, wf.failed_node))

    g.set_entry_point(N_RECONCILE)

    # A resume decision can re-enter anywhere on the allowlist, and it gets
    # there THROUGH reconcile (see the escalate edge below), so both share
    # RESUME_TARGETS.
    g.add_conditional_edges(
        N_RECONCILE, wf.route_after_reconcile, sorted({N_TRIAGE, *RESUME_TARGETS, N_ESCALATE})
    )
    g.add_conditional_edges(N_TRIAGE, wf.route_after_triage, _targets(State.TRIAGE))
    # PLANNING's table answer is PLAN_REVIEW, which is TWO nodes here (the
    # fan-out), so its map is written out rather than derived.
    g.add_conditional_edges(
        N_PLANNING,
        wf.route_after_planning,
        [N_REVIEW_ENG, N_REVIEW_CEO, N_ADJUDICATION, N_ESCALATE],
    )
    # The join: both branches land here and `operator.add` has already merged
    # their appends.  No executor, no lock.
    g.add_edge(N_REVIEW_ENG, N_PLAN_REVIEW)
    g.add_edge(N_REVIEW_CEO, N_PLAN_REVIEW)
    g.add_conditional_edges(
        N_PLAN_REVIEW, wf.route_after_plan_review, _targets(State.PLAN_REVIEW)
    )
    g.add_conditional_edges(
        N_ARBITRATION, wf.route_after_arbitration, _targets(State.ARBITRATION)
    )
    g.add_conditional_edges(
        N_ADJUDICATION, wf.route_after_adjudication, _targets(State.ADJUDICATION)
    )
    g.add_conditional_edges(
        N_IMPLEMENTATION,
        wf.route_after_implementation,
        _targets(State.IMPLEMENTATION, N_DONE, N_FAILED),
    )
    g.add_conditional_edges(
        N_CODE_REVIEW, wf.route_after_code_review, _targets(State.CODE_REVIEW)
    )
    # ESCALATE goes back through RECONCILE rather than straight to the resumed
    # phase.  ``Command(resume=...)`` restarts INSIDE the interrupted node, not
    # at the entry point, so a resume runs in a brand-new process whose
    # ``Workflow`` has an empty terminal map — jumping straight to `planning`
    # fails with "planner has no terminal" before the agent is ever asked
    # anything.  ``route_after_reconcile`` already forwards a pending
    # ``human_decision`` to ``route_after_escalate``; this edge is what actually
    # sends it there.
    g.add_edge(N_ESCALATE, N_RECONCILE)
    g.add_edge(N_DONE, END)
    g.add_edge(N_FAILED, END)
    return g


# ── entry point ──────────────────────────────────────────────────────


async def new_workflow(cfg: WorkflowConfig) -> Workflow:
    """A Workflow bound to a CAO session, with layer 0 of the gate asserted.

    Opens no terminals — see :meth:`Workflow._ensure_session_exists`.  The
    filesystem work goes through ``to_thread`` because this is also the factory
    LangGraph Studio calls, and there it runs on the server's event loop.
    """

    # The byte cursor's veto may not expire before the turn it is vetoing.
    # ``cao_client.SETTLE_MAX_WAIT`` ships at 900s while this workflow allows a
    # 1800s turn, so a long implementation had its veto released MID-WORK and
    # the run escalated with "developer finished without a readable outcome"
    # while codex was visibly still typing (run q6-20260824, 935s).  Set here
    # rather than edited there: cao_client.py is a byte-identical copy of the
    # upstream module and stays that way.
    cao_client.SETTLE_MAX_WAIT = max(cao_client.SETTLE_MAX_WAIT, cfg.turn_timeout)

    def _prepare() -> FactLog:
        gates.assert_booking_unreachable()
        cfg.run_dir.mkdir(parents=True, exist_ok=True)
        return FactLog(cfg.run_dir)

    facts = await asyncio.to_thread(_prepare)
    session = await CaoSession.connect(
        cfg.session_name, base_url=CAO_BASE_URL, run_dir=cfg.run_dir
    )
    wf = Workflow(session, cfg, facts)
    # THE entry point: both the CLI (``run()``) and Studio (``studio.make_graph``)
    # come through here, so this is the one place that sees every run start.
    # De-duplicated on the run id, so a ``--resume`` of the same run does not
    # re-announce it — a resume is a human action and they already know.
    await wf.notifier.asend(
        notify.EVENT_RUN_START,
        "workflow 開跑",
        (cfg.task or "").strip()[:1500] or "(沒有新的任務描述——大概是 resume)",
        fields={"run_dir": str(cfg.run_dir), "session": cfg.session_name},
        dedup_key=f"run_start:{cfg.run_id}",
    )
    return wf


async def run(cfg: WorkflowConfig, *, resume: Optional[Dict[str, Any]] = None) -> None:
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
    from langgraph.types import Command

    wf = await new_workflow(cfg)
    session, facts = wf.session, wf.facts

    checkpoint_db = cfg.run_dir / "checkpoint.sqlite"
    async with AsyncSqliteSaver.from_conn_string(str(checkpoint_db)) as saver:
        app = build_graph(wf).compile(checkpointer=saver)
        thread = {"configurable": {"thread_id": cfg.run_id}, "recursion_limit": 100}

        if resume is not None:
            stream = app.astream(Command(resume=resume), thread)
        else:
            base_ref = _git_head()
            ok, _tail, passed = await asyncio.to_thread(gates.run_research_suite)
            test_baseline = (
                passed if ok and passed is not None else gates.INVALID_TEST_BASELINE
            )
            facts.record(
                "test_baseline_captured", ok=ok, passed=passed, baseline=test_baseline
            )
            initial: DevState = {
                "task": cfg.task,
                "run_id": cfg.run_id,
                "base_ref": base_ref,
                "invest_lab_baseline": gates.invest_lab_fingerprint(),
                "test_baseline": test_baseline,
                "handles": {},
                "review_outcomes": [],
                "plan_iter": 0,
                "code_review_iter": 0,
                "retry": 0,
                "gate_hits": [],
            }
            facts.record("run_start", run_id=cfg.run_id, base_ref=base_ref, task=cfg.task[:200])
            stream = app.astream(initial, thread)

        async for chunk in stream:
            for node, update in chunk.items():
                if node == "__interrupt__":
                    print("\n=== HUMAN_REQUIRED ===")
                    print(json.dumps(update[0].value, ensure_ascii=False, indent=2))
                    example = json.dumps(
                        {"next": "planning", "note": "what you decided"},
                        ensure_ascii=False,
                    )
                    print(
                        f"\nresume with:\n  .venv/bin/python tools/orchestrator/graph.py "
                        f"--run-id {cfg.run_id} --resume '{example}'"
                    )
                    continue
                print(f"[{node}] {_brief(update)}")

    await session.aclose()



async def _tear_down_if_finished(
    session: CaoSession, final_state: Optional[str], cfg: WorkflowConfig
) -> Optional[Dict[str, Any]]:
    """Release the run's terminals — but ONLY on DONE.

    CLI ``run()`` intentionally no longer owns teardown; it only streams graph
    updates and closes the HTTP client. Terminal release is owned by
    ``Workflow._release_terminals()`` at the graph's terminal node, so CLI and
    Studio share one trigger point. ``--keep-terminals`` still flows through
    ``WorkflowConfig.teardown_on_done``. There is no "already torn down" flag:
    CaoSession's teardown pops each agent as it closes it, so a repeated call
    has nothing left to release; a flag would suppress legitimate teardown of
    terminals that ``reconcile`` re-opened on a re-run of the same thread.

    Three cases, and the two exclusions matter more than the inclusion:

    * ``DONE`` — the work is committed to a digest and nobody is coming back.
      Tear down.  Leaving them is what left 41 tmux windows and 28 provider
      processes standing after six runs in one day.
    * ``FAILED`` — the panes ARE the evidence.  A digest records what the graph
      concluded; the scrollback records what the agent actually saw.
    * interrupted (``final_state`` is None) — a HUMAN_REQUIRED run is going to
      be resumed, and reconcile can only return ``REUSED`` for a terminal that
      is still alive.  Rebuilding one costs its conversational memory: the
      agent no longer recalls its own earlier reasoning, only what artifacts
      on disk can tell it.

    Returns the teardown report, or None when nothing was torn down.
    """
    if final_state != "DONE" or not cfg.teardown_on_done:
        return None
    report = await session.teardown()
    if report["session_deleted"]:
        tail = "; tmux session removed"
    elif report["remaining"]:
        tail = f"; session kept — not ours to empty: {report['remaining']}"
    else:
        tail = "; session kept"
    print(f"torn down {len(report['closed'])} terminal(s){tail}")
    return report


def _brief(update: Any) -> str:
    if not isinstance(update, dict):
        return str(update)
    keep = {k: v for k, v in update.items() if k in {"last_outcome", "size", "nature", "last_error", "gate_redirect", "final_state"}}
    return json.dumps(keep, ensure_ascii=False, default=str)


def _git_head() -> str:
    import subprocess

    proc = subprocess.run(
        ("git", "rev-parse", "HEAD"), cwd=str(REPO_ROOT), capture_output=True, text=True
    )
    return proc.stdout.strip() or "HEAD"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--task", help="what to build; a file path is read as the task")
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--resume", help="JSON decision for a HUMAN_REQUIRED interrupt")
    parser.add_argument("--no-interactive", action="store_true",
                        help="a worker question becomes a hard failure instead "
                             "of being answered by the supervisor")
    review = parser.add_mutually_exclusive_group()
    review.add_argument("--code-review", action="store_true",
                        help="force code review on regardless of the diff")
    review.add_argument("--no-code-review", action="store_true",
                        help="skip code review even when the diff touches the "
                             "research layer. The layer-1 diff scan and the "
                             "layer-2 suite still run — this drops the human-"
                             "grade read, not the gates")
    parser.add_argument("--keep-terminals", action="store_true",
                        help="leave the run's terminals and tmux session "
                             "standing after DONE. They are normally torn "
                             "down; keep them to inspect what an agent did")
    parser.add_argument("--no-adjudicator", action="store_true",
                        help="disable the final read-only ruling rung after "
                             "consultant declines, useful when codex quota is "
                             "exhausted")
    parser.add_argument("--no-gate-factcheck", action="store_true",
                        help="do not add the advisory read-only factcheck to "
                             "deterministic-gate interrupt payloads")
    args = parser.parse_args(argv)

    task = args.task or ""
    if task and Path(task).exists():
        task = Path(task).read_text(encoding="utf-8")

    run_id = args.run_id or datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    cfg = WorkflowConfig(
        task=task,
        run_id=run_id,
        interactive=not args.no_interactive,
        enable_code_review=args.code_review,
        code_review_on_research_diff=not args.no_code_review,
        teardown_on_done=not args.keep_terminals,
        enable_adjudicator=not args.no_adjudicator,
        enable_gate_factcheck=not args.no_gate_factcheck,
    )
    resume = json.loads(args.resume) if args.resume else None
    if resume is None and not task:
        parser.error("--task is required unless --resume is given")

    asyncio.run(run(cfg, resume=resume))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
