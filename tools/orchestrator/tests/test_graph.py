"""Flow tests: routing tables, guards, the parallel join, and escalation.

Nothing here talks to CAO. Agent turns are scripted, so every branch of the
pipeline is exercised in milliseconds — which is the point of keeping "who acts
next" out of the agents in the first place: it becomes testable.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gates  # noqa: E402
import graph  # noqa: E402
import reconcile as reconcile_mod  # noqa: E402
from config import ADJUDICATOR_ROLE, WorkflowConfig  # noqa: E402
from contract import Role, State  # noqa: E402


_DEFAULT_SESSION = object()


class _Facts:
    def __init__(self) -> None:
        self.events: List[Tuple[str, Dict[str, Any]]] = []

    def record(self, event: str, **fields: Any) -> None:
        self.events.append((event, fields))

    def has(self, event: str) -> bool:
        return any(e == event for e, _ in self.events)


class _RosterSession:
    """A narrow fake for the ``CaoSession.teardown()`` roster mutation.

    Real teardown also re-reads CAO's HTTP roster and treats an unreadable
    deleted session as "do not delete again"; ``test_cao_client.py`` owns that
    HTTP-layer coverage.  This fake only models the property P10 depends on:
    each agent is popped while it is closed, so a repeated teardown call finds
    no owned terminal left to release.
    """

    def __init__(self, remaining: List[str] | None = None) -> None:
        self.agents: Dict[str, object] = {"planner": object(), "developer": object()}
        self.teardown_calls = 0
        self.closed_roles: List[str] = []
        self.session_deletes = 0
        self._remaining = remaining or []

    async def teardown(self) -> Dict[str, Any]:
        self.teardown_calls += 1
        closed: List[str] = []
        for role in list(self.agents):
            self.agents.pop(role)
            closed.append(role)
        self.closed_roles.extend(closed)
        deleted = bool(closed) and not self._remaining
        if deleted:
            self.session_deletes += 1
        return {
            "closed": closed,
            "remaining": self._remaining,
            "session_deleted": deleted,
        }


def _wf(session: Any = _DEFAULT_SESSION, **cfg_kwargs: Any) -> graph.Workflow:
    cfg = WorkflowConfig(task="t", run_id="test", **cfg_kwargs)
    if session is _DEFAULT_SESSION:
        session = _RosterSession()
    return graph.Workflow(session=session, cfg=cfg, facts=_Facts())


# ── routing: the table decides ───────────────────────────────────────


@pytest.mark.parametrize(
    "size,expected",
    [("SMALL", "implementation"), ("MEDIUM", "planning"), ("LARGE", "planning")],
)
def test_triage_maps_size_to_phase(size: str, expected: str) -> None:
    assert _wf().route_after_triage({"last_outcome": size}) == expected


@pytest.mark.parametrize(
    "nature,expected",
    [
        ("TECHNICAL", [graph.N_REVIEW_ENG]),
        ("BUSINESS", [graph.N_REVIEW_CEO]),
        ("BOTH", [graph.N_REVIEW_ENG, graph.N_REVIEW_CEO]),
    ],
)
def test_nature_picks_the_reviewers(nature: str, expected: list) -> None:
    state = {"last_outcome": "PLAN_READY", "nature": nature}
    assert _wf().route_after_planning(state) == expected


def test_planner_needing_information_goes_through_the_supervisor() -> None:
    # NOT straight back to planning: the supervisor owns "is it really missing?"
    assert _wf().route_after_planning({"last_outcome": "NEEDS_INFORMATION"}) == "adjudication"


def test_unknown_outcome_escalates_instead_of_guessing() -> None:
    assert _wf().route_after_triage({"last_outcome": "PROBABLY_FINE"}) == graph.N_ESCALATE


def test_missing_outcome_escalates() -> None:
    assert _wf().route_after_planning({"last_outcome": None}) == graph.N_ESCALATE


# ── guards: applied after the table, never widening it ───────────────


def test_plan_review_ceiling_redirects_to_a_human() -> None:
    wf = _wf(max_plan_review_iterations=2)
    state = {"last_outcome": "CHANGES_REQUESTED", "plan_iter": 2}
    assert wf.route_after_plan_review(state) == graph.N_ESCALATE
    # one round earlier the SAME outcome routes normally
    assert wf.route_after_plan_review({**state, "plan_iter": 1}) == "planning"


def test_code_review_ceiling_redirects_to_a_human() -> None:
    wf = _wf(max_code_review_iterations=1)
    state = {"last_outcome": "CHANGES_REQUESTED", "code_review_iter": 1}
    assert wf.route_after_code_review(state) == graph.N_ESCALATE


def test_implementation_retry_is_bounded() -> None:
    wf = _wf(max_retry=1)
    over = {"last_outcome": "FAILED", "retry": 1}
    assert wf.route_after_implementation(over) == graph.N_ADJUDICATION


def test_gate_hit_beats_a_successful_implementation() -> None:
    wf = _wf()
    state = {"last_outcome": "IMPLEMENTATION_COMPLETE", "gate_redirect": "HUMAN_REQUIRED"}
    assert wf.route_after_implementation(state) == graph.N_ESCALATE
    state["gate_redirect"] = "FAILED"
    assert wf.route_after_implementation(state) == graph.N_FAILED


def test_code_review_is_switched_on_by_the_diff_not_the_flag() -> None:
    wf = _wf()  # enable_code_review defaults False
    done = {"last_outcome": "IMPLEMENTATION_COMPLETE", "needs_code_review": False}
    assert wf.route_after_implementation(done) == graph.N_DONE
    reviewed = {**done, "needs_code_review": True}
    assert wf.route_after_implementation(reviewed) == graph.N_CODE_REVIEW


def test_code_review_flag_still_forces_it_on() -> None:
    wf = _wf(enable_code_review=True)
    state = {"last_outcome": "IMPLEMENTATION_COMPLETE", "needs_code_review": False}
    assert wf.route_after_implementation(state) == graph.N_CODE_REVIEW


# ── the two genuine forks ────────────────────────────────────────────


def test_no_proposal_takes_the_conservative_default() -> None:
    wf = _wf()
    state = {"last_outcome": "APPROVE_WITH_CHANGES", "last_proposal": None}
    assert wf.route_after_arbitration(state) == "planning"


def test_a_legal_forward_proposal_is_honoured() -> None:
    wf = _wf()
    state = {
        "last_outcome": "APPROVE_WITH_CHANGES",
        "last_proposal": {"state": "IMPLEMENTATION", "reason": "one-line change"},
    }
    assert wf.route_after_arbitration(state) == "implementation"
    assert wf.facts.has("proposal_accepted")


def test_an_illegal_proposal_is_vetoed_and_recorded() -> None:
    # "The supervisor tried to skip plan review four times" is the signal that
    # makes recording vetoes worth it.
    wf = _wf()
    state = {
        "last_outcome": "APPROVE_WITH_CHANGES",
        "last_proposal": {"state": "DONE", "reason": "trust me"},
    }
    assert wf.route_after_arbitration(state) == "planning"
    assert wf.facts.has("proposal_vetoed")


def test_a_proposal_on_a_non_forkable_transition_is_ignored() -> None:
    wf = _wf()
    state = {
        "last_outcome": "APPROVE_ORIGINAL",
        "last_proposal": {"state": "DONE", "reason": "no"},
    }
    assert wf.route_after_arbitration(state) == "implementation"
    assert not wf.facts.has("proposal_accepted")


# ── the parallel join ────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_both_reviewers_wanting_changes_escalates_to_conflict() -> None:
    wf = _wf()
    state = {
        "plan_iter": 0,
        "review_outcomes": [
            {"outcome": "CHANGES_REQUESTED", "mode": "TECHNICAL", "iter": 0},
            {"outcome": "CHANGES_REQUESTED", "mode": "BUSINESS", "iter": 0},
        ],
    }
    out = await wf.plan_review_join(state)
    assert out["last_outcome"] == "CONFLICT"
    assert wf.route_after_plan_review({**state, **out}) == "arbitration"


@pytest.mark.asyncio
async def test_one_reviewer_wanting_changes_is_ordinary_review() -> None:
    wf = _wf()
    state = {"plan_iter": 0, "review_outcomes": [
        {"outcome": "CHANGES_REQUESTED", "mode": "TECHNICAL", "iter": 0}]}
    out = await wf.plan_review_join(state)
    assert out["last_outcome"] == "CHANGES_REQUESTED"


@pytest.mark.asyncio
async def test_the_join_ignores_the_previous_rounds_verdicts() -> None:
    # The reducer is append-only and cannot be reset, so a re-plan loop would
    # otherwise be judged on the reviews that caused it.
    wf = _wf()
    state = {
        "plan_iter": 1,
        "review_outcomes": [
            {"outcome": "CHANGES_REQUESTED", "mode": "TECHNICAL", "iter": 0},
            {"outcome": "APPROVED", "mode": "TECHNICAL", "iter": 1},
        ],
    }
    out = await wf.plan_review_join(state)
    assert out["last_outcome"] == "APPROVED"
    assert out["plan_iter"] == 2


@pytest.mark.asyncio
async def test_a_review_that_produced_nothing_escalates() -> None:
    wf = _wf()
    state = {"plan_iter": 0, "review_outcomes": [
        {"outcome": None, "mode": "TECHNICAL", "iter": 0, "error": "timeout"}]}
    out = await wf.plan_review_join(state)
    assert out["last_outcome"] is None
    assert wf.route_after_plan_review({**state, **out}) == graph.N_ESCALATE


# ── reconcile policy ─────────────────────────────────────────────────


def test_needs_decision_escalates_rather_than_guessing() -> None:
    wf = _wf()
    state = {"escalation": {"roles": ["developer"]}}
    assert wf.route_after_reconcile(state) == graph.N_ESCALATE


def test_a_clean_reconcile_starts_the_pipeline() -> None:
    assert _wf().route_after_reconcile({}) == graph.N_TRIAGE


@pytest.mark.asyncio
async def test_a_clean_reconcile_clears_the_escalation_it_resolved(monkeypatch) -> None:
    """Otherwise the run latches and NO resume value can free it.

    LangGraph merges node output into state, so a key the node does not write
    keeps its previous value.  `route_after_reconcile` reads
    `escalation["roles"]` first, so a reconciliation escalation left behind
    after reconciliation succeeded sends every single resume straight back to
    ESCALATE — quoting a summary that is no longer true.  Seen for real on
    p5b-20260826.
    """
    wf = _wf()

    async def fake_ensure() -> str:
        return "boot1234"

    async def clean_reconcile(_session, **_kwargs):
        return reconcile_mod.ReconcileReport(
            handles={"developer": "d00d"},
            verdicts=[
                reconcile_mod.RoleVerdict(
                    "developer", reconcile_mod.Verdict.FRESH, "d00d"
                )
            ],
        )

    monkeypatch.setattr(wf, "_ensure_session_exists", fake_ensure)
    monkeypatch.setattr(graph, "reconcile", clean_reconcile)

    stale = {"reason": "reconciliation needs a decision", "roles": ["developer"]}
    out = await wf.reconcile_node({"handles": {}, "escalation": stale})

    assert out["escalation"] == {}, "a resolved escalation must not survive"
    assert wf.route_after_reconcile({"escalation": stale, **out}) != graph.N_ESCALATE


@pytest.mark.asyncio
async def test_a_clean_reconcile_leaves_a_gate_escalation_alone(monkeypatch) -> None:
    # Reconciliation only owns escalations it raised — the `roles` ones.  A
    # deterministic-gate escalation is still the human's to answer, and
    # clearing it here would drop the payload the escalate node reports.
    wf = _wf()

    async def fake_ensure() -> str:
        return "boot1234"

    async def clean_reconcile(_session, **_kwargs):
        return reconcile_mod.ReconcileReport(handles={}, verdicts=[])

    monkeypatch.setattr(wf, "_ensure_session_exists", fake_ensure)
    monkeypatch.setattr(graph, "reconcile", clean_reconcile)

    gate = {"reason": "deterministic gate", "hits": ["ledger.py"]}
    out = await wf.reconcile_node({"handles": {}, "escalation": gate})

    assert "escalation" not in out


# ── human decision ───────────────────────────────────────────────────


@pytest.mark.parametrize(
    "decision,expected",
    [
        ({"next": "planning"}, graph.N_PLANNING),
        ({"next": "implementation"}, graph.N_IMPLEMENTATION),
        ({"next": "done"}, graph.N_DONE),
        ({"next": "arbitration"}, graph.N_FAILED),   # not an allowed resume target
        ({}, graph.N_FAILED),
    ],
)
def test_resume_targets_are_an_allowlist(decision: dict, expected: str) -> None:
    assert _wf().route_after_escalate({"human_decision": decision}) == expected


# ── outcome parsing ──────────────────────────────────────────────────


def test_control_file_beats_the_sentinel(tmp_path: Path) -> None:
    (tmp_path / "plan_review.plan_reviewer.json").write_text(
        '{"outcome": "APPROVED"}', encoding="utf-8"
    )
    outcome, _ = graph.outcome_of(
        tmp_path, State.PLAN_REVIEW, Role.PLAN_REVIEWER, "CAO_OUTCOME: CONFLICT"
    )
    assert outcome == "APPROVED"


def test_sentinel_is_used_when_the_control_file_is_missing(tmp_path: Path) -> None:
    # output(mode="last") returning 500 is a known CAO behaviour that does NOT
    # mean the agent died; re-running the phase would be the expensive answer.
    outcome, _ = graph.outcome_of(
        tmp_path, State.PLAN_REVIEW, Role.PLAN_REVIEWER, "...\nCAO_OUTCOME: APPROVED\n"
    )
    assert outcome == "APPROVED"


def test_an_outcome_outside_the_role_vocabulary_is_not_accepted(tmp_path: Path) -> None:
    outcome, _ = graph.outcome_of(
        tmp_path, State.PLAN_REVIEW, Role.PLAN_REVIEWER, "CAO_OUTCOME: LGTM"
    )
    assert outcome is None


# ── prompts ──────────────────────────────────────────────────────────


def test_every_role_prompt_names_its_own_vocabulary() -> None:
    wf = _wf()
    for role, phase, name in [
        (Role.PLANNER, State.PLANNING, "planner"),
        (Role.PLAN_REVIEWER, State.PLAN_REVIEW, "plan_reviewer"),
        (Role.ARBITER, State.ARBITRATION, "arbiter"),
        (Role.DEVELOPER, State.IMPLEMENTATION, "developer"),
        (Role.REVIEWER, State.CODE_REVIEW, "reviewer"),
    ]:
        text = (graph.PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8")
        assert "{{REPORT_CMD}}" in text
        assert "{{OUTCOMES}}" in text
        # the question policy is role-dependent now; see the interactive tests


def test_render_refuses_a_half_filled_prompt() -> None:
    with pytest.raises(KeyError, match="unfilled"):
        graph.render_prompt("planner", TASK="t")


# ── end to end through the compiled graph ────────────────────────────
#
# The router tests above cannot catch a MIS-WIRED edge: a conditional edge
# pointing at a node that was never added, or a fan-out whose branches do not
# both reach the join. These run the real StateGraph with scripted agent turns.


def _compiled(wf: graph.Workflow, script: Dict[Tuple[str, str], str], monkeypatch, *,
              gate: gates.GateReport | None = None, reconciled: List[str] | None = None):
    from langgraph.checkpoint.memory import MemorySaver

    async def fake_turn(*, role, phase, prompt, label=""):
        key = (role.value, phase.value)
        if key not in script:
            return None, None, f"unscripted turn {key}"
        outcome = script[key]
        claim = {"outcome": outcome}
        if phase is State.TRIAGE:
            claim["nature"] = script.get(("nature", "nature"), "TECHNICAL")
        return outcome, claim, None

    async def fake_reconcile(state):
        if reconciled is not None:
            reconciled.append("reconcile")
        return {"handles": {r.value: "aaaaaaaa" for r in Role}}

    monkeypatch.setattr(wf, "_turn", fake_turn)
    monkeypatch.setattr(wf, "reconcile_node", fake_reconcile)
    monkeypatch.setattr(
        graph.gates, "evaluate", lambda *a, **k: gate or gates.GateReport(suite_ok=True)
    )
    monkeypatch.setattr(graph, "write_digest", lambda **k: Path("/dev/null"))
    return graph.build_graph(wf).compile(checkpointer=MemorySaver())


_INITIAL = {
    "task": "t",
    "run_id": "test",
    "base_ref": "HEAD",
    "test_baseline": 466,
    "handles": {},
    "review_outcomes": [],
    "plan_iter": 0,
    "code_review_iter": 0,
    "retry": 0,
    "gate_hits": [],
}
_THREAD = {"configurable": {"thread_id": "t"}}


@pytest.mark.asyncio
async def test_medium_technical_run_reaches_done(monkeypatch) -> None:
    wf = _wf()
    app = _compiled(
        wf,
        {
            ("code_supervisor", "TRIAGE"): "MEDIUM",
            ("planner", "PLANNING"): "PLAN_READY",
            ("plan_reviewer", "PLAN_REVIEW"): "APPROVED",
            ("developer", "IMPLEMENTATION"): "IMPLEMENTATION_COMPLETE",
        },
        monkeypatch,
    )
    final = await app.ainvoke(dict(_INITIAL), _THREAD)
    assert final["final_state"] == "DONE"


@pytest.mark.asyncio
async def test_small_task_skips_planning_entirely(monkeypatch) -> None:
    wf = _wf()
    app = _compiled(
        wf,
        {
            ("code_supervisor", "TRIAGE"): "SMALL",
            ("developer", "IMPLEMENTATION"): "IMPLEMENTATION_COMPLETE",
        },
        monkeypatch,
    )
    final = await app.ainvoke(dict(_INITIAL), _THREAD)
    # planning was never scripted; reaching DONE proves it was never entered
    assert final["final_state"] == "DONE"


@pytest.mark.asyncio
async def test_both_reviews_fan_out_and_join_into_arbitration(monkeypatch) -> None:
    wf = _wf()
    app = _compiled(
        wf,
        {
            ("code_supervisor", "TRIAGE"): "LARGE",
            ("nature", "nature"): "BOTH",
            ("planner", "PLANNING"): "PLAN_READY",
            ("plan_reviewer", "PLAN_REVIEW"): "CHANGES_REQUESTED",
            ("arbiter", "ARBITRATION"): "APPROVE_ORIGINAL",
            ("developer", "IMPLEMENTATION"): "IMPLEMENTATION_COMPLETE",
        },
        monkeypatch,
    )
    final = await app.ainvoke(dict(_INITIAL), _THREAD)
    # two branches ran, both requested changes, the join escalated to CONFLICT,
    # the arbiter settled it, and the run finished
    assert len([r for r in final["review_outcomes"] if r["iter"] == 0]) == 2
    assert final["final_state"] == "DONE"


@pytest.mark.asyncio
async def test_a_gate_hit_stops_the_run_for_a_human(monkeypatch) -> None:
    wf = _wf()
    hit = gates.GateHit("frozen-universe", gates.HUMAN_REQUIRED, "universe/x.json changed")
    app = _compiled(
        wf,
        {
            ("code_supervisor", "TRIAGE"): "SMALL",
            ("developer", "IMPLEMENTATION"): "IMPLEMENTATION_COMPLETE",
        },
        monkeypatch,
        gate=gates.GateReport(hits=(hit,), changed=("universe/x.json",), suite_ok=True),
    )
    final = await app.ainvoke(dict(_INITIAL), _THREAD)
    # interrupt() parks the graph instead of returning a final state
    assert "final_state" not in final
    assert final["__interrupt__"][0].value["gate_hits"] == [str(hit)]


@pytest.mark.asyncio
async def test_a_clean_factcheck_does_not_open_the_deterministic_gate(monkeypatch) -> None:
    wf = _wf()
    hit = gates.GateHit("frozen-universe", gates.HUMAN_REQUIRED, "universe/x.json changed")

    async def clean_factcheck(_state):
        return {
            "ran": True,
            "advisory": True,
            "verdict": "一致：這正是任務要做的事，沒有多動任何檔案",
        }

    monkeypatch.setattr(wf, "_gate_factcheck", clean_factcheck)
    app = _compiled(
        wf,
        {
            ("code_supervisor", "TRIAGE"): "SMALL",
            ("developer", "IMPLEMENTATION"): "IMPLEMENTATION_COMPLETE",
        },
        monkeypatch,
        gate=gates.GateReport(hits=(hit,), changed=("universe/x.json",), suite_ok=True),
    )
    final = await app.ainvoke(dict(_INITIAL), _THREAD)
    assert "final_state" not in final
    payload = final["__interrupt__"][0].value
    assert payload["gate_hits"] == [str(hit)]
    assert payload["factcheck"]["verdict"] == "一致：這正是任務要做的事，沒有多動任何檔案"


@pytest.mark.asyncio
async def test_a_factcheck_that_could_not_run_still_interrupts_and_says_so(monkeypatch) -> None:
    wf = _wf()
    hit = gates.GateHit("frozen-universe", gates.HUMAN_REQUIRED, "universe/x.json changed")

    async def broken_factcheck(_state):
        raise RuntimeError("factcheck crashed")

    monkeypatch.setattr(wf, "_gate_factcheck", broken_factcheck)
    app = _compiled(
        wf,
        {
            ("code_supervisor", "TRIAGE"): "SMALL",
            ("developer", "IMPLEMENTATION"): "IMPLEMENTATION_COMPLETE",
        },
        monkeypatch,
        gate=gates.GateReport(hits=(hit,), changed=("universe/x.json",), suite_ok=True),
    )
    final = await app.ainvoke(dict(_INITIAL), _THREAD)
    assert "final_state" not in final
    fact = final["__interrupt__"][0].value["factcheck"]
    assert fact["ran"] is False
    assert fact["not_run_reason"]


@pytest.mark.asyncio
async def test_gate_escalation_carries_independent_review_reasons(monkeypatch) -> None:
    wf = _wf()
    hit = gates.GateHit("frozen-universe", gates.HUMAN_REQUIRED, "universe/x.json changed")
    app = _compiled(
        wf,
        {
            ("code_supervisor", "TRIAGE"): "SMALL",
            ("developer", "IMPLEMENTATION"): "IMPLEMENTATION_COMPLETE",
        },
        monkeypatch,
        gate=gates.GateReport(
            hits=(hit,),
            changed=("universe/x.json",),
            suite_ok=True,
            needs_independent_review=True,
            independent_review_reasons=("layer 1 touched frozen universe or trial ledger",),
        ),
    )
    final = await app.ainvoke(dict(_INITIAL), _THREAD)
    payload = final["__interrupt__"][0].value["reason"]
    assert payload["needs_independent_review"] is True
    assert payload["independent_review_reasons"] == [
        "layer 1 touched frozen universe or trial ledger"
    ]


def test_the_factcheck_never_reaches_a_router() -> None:
    state = {
        "last_outcome": "IMPLEMENTATION_COMPLETE",
        "gate_redirect": "HUMAN_REQUIRED",
        "factcheck": {"ran": True, "verdict": "OK"},
    }
    assert _wf().route_after_implementation(state) == graph.N_ESCALATE


@pytest.mark.asyncio
async def test_a_non_gate_escalation_does_not_pay_for_a_factcheck(monkeypatch) -> None:
    wf = _wf()
    called = False

    async def fake_factcheck(_state):
        nonlocal called
        called = True
        return {"ran": True}

    monkeypatch.setattr(wf, "_gate_factcheck", fake_factcheck)
    monkeypatch.setattr(graph, "interrupt", lambda payload: {"next": "done"})
    out = await wf.escalate_node(
        {
            "run_id": "r",
            "task": "t",
            "last_error": "reconciliation needs a decision",
            "escalation": {"reason": "reconciliation needs a decision"},
        }
    )
    assert out["human_decision"] == {"next": "done"}
    assert called is False


@pytest.mark.asyncio
async def test_implementation_node_passes_test_baseline_to_gates(monkeypatch) -> None:
    wf = _wf()
    seen: Dict[str, Any] = {}

    async def fake_turn(**kwargs):
        return "IMPLEMENTATION_COMPLETE", {"outcome": "IMPLEMENTATION_COMPLETE"}, None

    def fake_evaluate(*args, **kwargs):
        seen.update(kwargs)
        return gates.GateReport(suite_ok=True)

    monkeypatch.setattr(wf, "_turn", fake_turn)
    monkeypatch.setattr(graph.gates, "evaluate", fake_evaluate)
    out = await wf.implementation_node(
        {"task": "t", "base_ref": "HEAD", "test_baseline": 466}
    )
    assert out["gate_redirect"] is None
    assert seen["test_baseline"] == 466


@pytest.mark.asyncio
async def test_a_human_can_resume_the_parked_run(monkeypatch) -> None:
    from langgraph.types import Command

    wf = _wf()
    hit = gates.GateHit("frozen-universe", gates.HUMAN_REQUIRED, "universe/x.json changed")
    app = _compiled(
        wf,
        {
            ("code_supervisor", "TRIAGE"): "SMALL",
            ("developer", "IMPLEMENTATION"): "IMPLEMENTATION_COMPLETE",
        },
        monkeypatch,
        gate=gates.GateReport(hits=(hit,), changed=("universe/x.json",), suite_ok=True),
    )
    await app.ainvoke(dict(_INITIAL), _THREAD)
    resumed = await app.ainvoke(Command(resume={"next": "done", "note": "I re-froze it"}), _THREAD)
    assert resumed["final_state"] == "DONE"


@pytest.mark.asyncio
async def test_a_resume_re_enters_through_reconciliation(monkeypatch) -> None:
    """A resumed run must rebuild its terminal map before it asks an agent.

    ``Command(resume=...)`` restarts INSIDE the interrupted node, not at the
    entry point, and it runs in a brand-new process whose ``Workflow`` has an
    empty ``remembered``.  Routing ESCALATE straight to the resumed phase
    therefore died with "planner has no terminal" before the agent was asked
    anything — measured on run ``q6-20260824``.
    """
    from langgraph.types import Command

    wf = _wf()
    hit = gates.GateHit("frozen-universe", gates.HUMAN_REQUIRED, "universe/x.json changed")
    calls: List[str] = []
    app = _compiled(
        wf,
        {
            ("code_supervisor", "TRIAGE"): "SMALL",
            ("developer", "IMPLEMENTATION"): "IMPLEMENTATION_COMPLETE",
        },
        monkeypatch,
        gate=gates.GateReport(hits=(hit,), changed=("universe/x.json",), suite_ok=True),
        reconciled=calls,
    )
    await app.ainvoke(dict(_INITIAL), _THREAD)
    assert calls == ["reconcile"]
    resumed = await app.ainvoke(Command(resume={"next": "done"}), _THREAD)
    assert calls == ["reconcile", "reconcile"], "the resume skipped reconciliation"
    assert resumed["final_state"] == "DONE"


@pytest.mark.asyncio
async def test_a_resume_note_reaches_the_next_agent(monkeypatch) -> None:
    """The escalation payload advertises ``note``; it has to actually arrive.

    Without this the human writes "the plan is already finished, just report
    it" and watches the agent redo the whole turn.
    """
    wf = _wf()
    wf._pending_note = "計畫已經寫完了，只要回報 PLAN_READY，不要重寫。"

    seen: List[str] = []

    class _Agent:
        role = "planner"

    class _Result:
        output = "CAO_OUTCOME: PLAN_READY"
        settled_as = "completed"
        via = "status"

    async def fake_ask_until_reported(agent, prompt, **kw):
        seen.append(prompt)
        return _Result()

    wf.session = type("S", (), {"agents": {"planner": _Agent()}})()
    monkeypatch.setattr(wf, "_ask_until_reported", fake_ask_until_reported)

    for _ in range(2):
        await wf._turn(role=Role.PLANNER, phase=State.PLANNING, prompt="ORIGINAL", label="plan.iter-1")

    assert "不要重寫" in seen[0] and "ORIGINAL" in seen[0]
    # delivered ONCE: a note is an instruction for the resumed turn, not a
    # standing order that quietly rides along on every later phase.
    assert seen[1] == "ORIGINAL"


@pytest.mark.asyncio
async def test_the_byte_cursor_veto_outlives_the_turn_it_guards(monkeypatch) -> None:
    """A veto that expires mid-turn is worse than no veto: it releases a
    still-working agent AND reports it as finished.

    Upstream ships ``SETTLE_MAX_WAIT`` at 900s while this workflow allows a
    1800s turn.  Measured on run q6-20260824: the developer's log was still
    growing at 935s, the veto gave up, and the run escalated with "developer
    finished IMPLEMENTATION without a readable outcome" while codex was
    visibly still typing.
    """
    import cao_client as cc

    monkeypatch.setattr(cc, "SETTLE_MAX_WAIT", 900.0)
    monkeypatch.setattr(graph.gates, "assert_booking_unreachable", lambda: None)

    async def fake_connect(name, **kw):
        return type("S", (), {"agents": {}})()

    monkeypatch.setattr(graph.CaoSession, "connect", staticmethod(fake_connect))

    cfg = WorkflowConfig(task="t", run_id="settle-test", turn_timeout=1800.0)
    await graph.new_workflow(cfg)
    assert cc.SETTLE_MAX_WAIT >= cfg.turn_timeout


# ── interactive mode: workers ask, the supervisor answers ────────────


def test_interactive_is_the_default() -> None:
    assert WorkflowConfig(task="t", run_id="r").interactive is True


@pytest.mark.asyncio
async def test_the_bootstrap_supervisor_is_handed_to_reconciliation() -> None:
    """Otherwise the run opens with two supervisors and talks to one of them.

    The session has to be created before reconcile can spawn into it, so the
    first terminal comes from `open_first`.  On a fresh run the checkpoint
    remembers no handles, so reconcile would spawn its own supervisor and leave
    the bootstrap one running, unaddressed, for the length of the run.
    """
    wf = _wf()
    seen: Dict[str, Any] = {}

    async def fake_ensure() -> str:
        return "boot1234"

    async def fake_reconcile(_session, **kwargs):
        seen.update(kwargs)
        raise _Stop()

    class _Stop(Exception):
        pass

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(wf, "_ensure_session_exists", fake_ensure)
    monkeypatch.setattr(graph, "reconcile", fake_reconcile)
    try:
        with pytest.raises(_Stop):
            await wf.reconcile_node({"handles": {}})
    finally:
        monkeypatch.undo()

    assert seen["remembered"][Role.SUPERVISOR.value] == "boot1234"


def test_code_review_can_be_switched_off_for_a_research_diff() -> None:
    """`--no-code-review` drops the read, not the gates.

    The diff scan and the research suite are layer 1 and layer 2; they run
    inside the implementation node regardless. This flag only decides whether a
    reviewer agent gets a turn afterwards.
    """
    wf = _wf(code_review_on_research_diff=False)
    state = {
        "last_outcome": "IMPLEMENTATION_COMPLETE",
        "needs_code_review": True,
        "base_ref": "x",
    }
    assert wf.route_after_implementation(state) == graph.N_DONE

    wf_on = _wf()
    assert wf_on.route_after_implementation(dict(state)) == graph.N_CODE_REVIEW


def test_session_name_carries_the_cao_prefix() -> None:
    # Measured 2026-08-24: CAO prepends "cao-" only when CREATING a session.
    # The add-a-terminal route matches the raw name, so an unprefixed name
    # opens the session and then fails every later spawn with
    # "Session '<name>' not found" — one terminal up, six missing.
    assert WorkflowConfig(task="t", run_id="r").session_name == "cao-invest-ml-r"


class _Agent:
    def __init__(self, role: str) -> None:
        self.role = role


def _with_agents(wf: graph.Workflow) -> graph.Workflow:
    class _Session:
        agents = {r.value: _Agent(r.value) for r in Role}
        agents[graph.CONSULTANT_ROLE] = _Agent(graph.CONSULTANT_ROLE)
        agents[graph.ADJUDICATOR_ROLE] = _Agent(graph.ADJUDICATOR_ROLE)

    wf.session = _Session()  # type: ignore[assignment]
    return wf


@pytest.mark.asyncio
async def test_workers_get_a_question_handler_but_the_supervisor_does_not(monkeypatch) -> None:
    # The supervisor cannot answer its own question without deadlocking on its
    # own terminal.
    seen: Dict[str, Any] = {}

    async def fake_ask(agent, prompt, **kw):
        seen[agent.role] = kw["on_question"]
        raise graph.CaoError("stop here")

    wf = _with_agents(_wf())
    monkeypatch.setattr(graph, "ask", fake_ask)
    await wf._turn(role=Role.PLANNER, phase=State.PLANNING, prompt="p")
    await wf._turn(role=Role.SUPERVISOR, phase=State.TRIAGE, prompt="p")
    assert seen["planner"] is not None
    assert seen["code_supervisor"] is None


@pytest.mark.asyncio
async def test_no_interactive_leaves_every_role_without_a_handler(monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    async def fake_ask(agent, prompt, **kw):
        seen[agent.role] = kw["on_question"]
        raise graph.CaoError("stop here")

    wf = _with_agents(_wf(interactive=False))
    monkeypatch.setattr(graph, "ask", fake_ask)
    await wf._turn(role=Role.PLANNER, phase=State.PLANNING, prompt="p")
    assert seen["planner"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "role,phase,expected,route",
    [
        (Role.PLANNER, State.PLANNING, "NEEDS_INFORMATION", "adjudication"),
        (Role.DEVELOPER, State.IMPLEMENTATION, "IMPLEMENTATION_BLOCKED", "adjudication"),
        (Role.ARBITER, State.ARBITRATION, "NEEDS_HUMAN_DECISION", graph.N_ESCALATE),
    ],
)
async def test_a_question_flood_routes_conservatively(
    monkeypatch, role, phase, expected, route
) -> None:
    async def flood(*a, **k):
        raise graph.TooManyQuestions("asked more than 5 questions")

    wf = _with_agents(_wf())
    monkeypatch.setattr(graph, "ask", flood)
    outcome, claim, error = await wf._turn(role=role, phase=phase, prompt="p")
    assert (outcome, claim, error) == (expected, None, None)
    router = {
        State.PLANNING: wf.route_after_planning,
        State.IMPLEMENTATION: wf.route_after_implementation,
        State.ARBITRATION: wf.route_after_arbitration,
    }[phase]
    assert router({"last_outcome": outcome, "nature": "TECHNICAL"}) == route


@pytest.mark.asyncio
async def test_a_flood_is_logged_as_the_workflow_speaking_not_the_agent(monkeypatch) -> None:
    # claims.jsonl is what agents SAID; this outcome is ours. Losing that
    # distinction makes "who was wrong?" unanswerable afterwards.
    async def flood(*a, **k):
        raise graph.TooManyQuestions("too many")

    wf = _with_agents(_wf())
    monkeypatch.setattr(graph, "ask", flood)
    await wf._turn(role=Role.PLANNER, phase=State.PLANNING, prompt="p")
    event = next(f for e, f in wf.facts.events if e == "question_flood")
    assert event["outcome_synthesised"] is True
    assert event["outcome"] == "NEEDS_INFORMATION"


@pytest.mark.asyncio
async def test_a_reviewer_flood_has_no_conservative_outcome_and_escalates(monkeypatch) -> None:
    async def flood(*a, **k):
        raise graph.TooManyQuestions("too many")

    wf = _with_agents(_wf())
    monkeypatch.setattr(graph, "ask", flood)
    outcome, _, error = await wf._turn(
        role=Role.REVIEWER, phase=State.CODE_REVIEW, prompt="p"
    )
    assert outcome is None and "TooManyQuestions" in error
    assert wf.route_after_code_review({"last_outcome": None}) == graph.N_ESCALATE


def test_every_flood_outcome_is_legal_for_its_role_and_phase() -> None:
    from contract import ACTOR, OUTCOMES, TRANSITIONS

    phase_of = {role: phase for phase, role in ACTOR.items()}
    for role, outcome in graph.QUESTION_FLOOD_OUTCOME.items():
        assert outcome in OUTCOMES[role], role
        assert (phase_of[role], outcome) in TRANSITIONS, (role, outcome)


@pytest.mark.asyncio
async def test_parallel_branches_cannot_drive_the_supervisor_at_once(monkeypatch) -> None:
    # nature=BOTH runs two reviews concurrently; if both park on a question they
    # would interleave keystrokes into ONE tmux pane and read each other's reply.
    import asyncio

    concurrent = 0
    peak = 0

    async def fake_ask(agent, prompt, **kw):
        nonlocal concurrent, peak
        concurrent += 1
        peak = max(peak, concurrent)
        await asyncio.sleep(0.01)
        concurrent -= 1

        class R:
            output = "answer"

        return R()

    wf = _with_agents(_wf())
    monkeypatch.setattr(graph, "ask", fake_ask)
    await asyncio.gather(*(wf._supervisor_answers(f"q{i}") for i in range(4)))
    assert peak == 1


@pytest.mark.asyncio
async def test_each_answer_gets_its_own_prompt_file(monkeypatch) -> None:
    labels = []

    async def fake_ask(agent, prompt, **kw):
        labels.append(kw["label"])

        class R:
            output = "a"

        return R()

    wf = _with_agents(_wf())
    monkeypatch.setattr(graph, "ask", fake_ask)
    for i in range(3):
        await wf._supervisor_answers(f"q{i}")
    assert len(set(labels)) == 3  # a same-second collision would overwrite one


def test_asking_roles_are_told_the_budget_and_the_fallback() -> None:
    for name, flood in [
        ("planner", "NEEDS_INFORMATION"),
        ("plan_reviewer", "NEEDS_INFORMATION"),
        ("arbiter", "NEEDS_HUMAN_DECISION"),
        ("developer", "IMPLEMENTATION_BLOCKED"),
    ]:
        text = (graph.PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8")
        assert "可以發問" in text and "最多 10 次" in text
        assert flood in text


def test_the_supervisor_is_still_told_not_to_ask() -> None:
    for name in ("code_supervisor", "adjudication"):
        text = (graph.PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8")
        assert "不要發問" in text


# ── the declared graph matches what the routers actually return ──────


def test_every_router_answer_is_inside_its_declared_path_map() -> None:
    """The path map is what Studio draws AND what LangGraph enforces.

    Derived from TRANSITIONS, so this test is the pin that keeps the three in
    step: table -> map -> router. A router returning a node outside its map is
    a runtime error at the worst possible moment.
    """
    from contract import TRANSITIONS

    wf = _wf()
    routers = {
        State.TRIAGE: (wf.route_after_triage, graph._targets(State.TRIAGE)),
        State.PLAN_REVIEW: (wf.route_after_plan_review, graph._targets(State.PLAN_REVIEW)),
        State.ARBITRATION: (wf.route_after_arbitration, graph._targets(State.ARBITRATION)),
        State.ADJUDICATION: (wf.route_after_adjudication, graph._targets(State.ADJUDICATION)),
        State.IMPLEMENTATION: (
            wf.route_after_implementation,
            graph._targets(State.IMPLEMENTATION, graph.N_DONE, graph.N_FAILED),
        ),
        State.CODE_REVIEW: (wf.route_after_code_review, graph._targets(State.CODE_REVIEW)),
    }
    for (state, outcome) in TRANSITIONS:
        if state not in routers:
            continue
        router, allowed = routers[state]
        for extra in ({}, {"needs_code_review": True}, {"plan_iter": 99, "code_review_iter": 99}):
            target = router({"last_outcome": outcome, "nature": "TECHNICAL", **extra})
            assert target in allowed, (state, outcome, extra, target, allowed)


def test_planning_fan_out_targets_are_declared() -> None:
    wf = _wf()
    declared = {graph.N_REVIEW_ENG, graph.N_REVIEW_CEO, graph.N_ADJUDICATION, graph.N_ESCALATE}
    for outcome in ("PLAN_READY", "NEEDS_INFORMATION", "BLOCKED", "NOT_APPLICABLE"):
        for nature in ("TECHNICAL", "BUSINESS", "BOTH"):
            got = wf.route_after_planning({"last_outcome": outcome, "nature": nature})
            targets = got if isinstance(got, list) else [got]
            assert set(targets) <= declared, (outcome, nature, targets)


def test_resume_targets_are_the_only_way_back_in() -> None:
    # A typo must not silently restart a phase that writes code.
    assert graph.RESUME_TARGETS == frozenset(
        {"triage", "planning", "implementation", "code_review", "done", "failed"}
    )
    wf = _wf()
    assert wf.route_after_escalate({"human_decision": {"next": "arbitration"}}) == graph.N_FAILED


# ── the read-only answer rungs ───────────────────────────────────────
#
# The consultant is an information source, not a flow participant: no outcome
# vocabulary, no transition, no state. It gets one more search in before the
# adjudicator may make a cited judgement. Both may decline, which is the point.


class _Reply:
    def __init__(self, output: str) -> None:
        self.output = output


def _scripted(replies: Dict[str, str], seen: List[str]):
    async def fake_ask(agent, prompt, **kw):
        seen.append(agent.role)
        return _Reply(replies[agent.role])

    return fake_ask


@pytest.mark.asyncio
async def test_a_supervisor_answer_never_reaches_the_consultant(monkeypatch) -> None:
    seen: List[str] = []
    wf = _with_agents(_wf())
    monkeypatch.setattr(graph, "ask", _scripted({"code_supervisor": "see frames.py:92"}, seen))
    assert await wf._supervisor_answers("where?") == "see frames.py:92"
    assert seen == ["code_supervisor"]


@pytest.mark.asyncio
async def test_needs_human_from_the_supervisor_escalates_to_the_consultant(monkeypatch) -> None:
    seen: List[str] = []
    wf = _with_agents(_wf())
    monkeypatch.setattr(
        graph,
        "ask",
        _scripted(
            {"code_supervisor": "NEEDS_HUMAN", "consultant": "registry_db.py:40 reads it"},
            seen,
        ),
    )
    assert await wf._supervisor_answers("which env var?") == "registry_db.py:40 reads it"
    assert seen == ["code_supervisor", "consultant"]


@pytest.mark.asyncio
async def test_a_declining_consultant_still_reaches_the_human(monkeypatch) -> None:
    # The whole risk of adding this rung is that it makes the human harder to
    # reach. A refusal must pass straight through.
    seen: List[str] = []
    wf = _with_agents(_wf())
    monkeypatch.setattr(
        graph,
        "ask",
        _scripted(
            {
                "code_supervisor": "NEEDS_HUMAN",
                "consultant": "NEEDS_HUMAN",
                "adjudicator": "`NEEDS_HUMAN`",
            },
            seen,
        ),
    )
    assert await wf._supervisor_answers("should we spend alpha?") == graph.NEEDS_HUMAN
    assert seen == ["code_supervisor", "consultant", "adjudicator"]


@pytest.mark.asyncio
async def test_a_consultant_refusal_now_reaches_the_adjudicator(monkeypatch) -> None:
    seen: List[str] = []
    wf = _with_agents(_wf())
    answer = "frames.py:92 says the local contract is B; tests/test_graph.py:44 pins it."
    monkeypatch.setattr(
        graph,
        "ask",
        _scripted(
            {
                "code_supervisor": "NEEDS_HUMAN",
                "consultant": "NEEDS_HUMAN",
                "adjudicator": answer,
            },
            seen,
        ),
    )
    assert await wf._supervisor_answers("which option matches the tests?") == answer
    assert seen == ["code_supervisor", "consultant", "adjudicator"]


@pytest.mark.asyncio
async def test_an_answer_that_merely_mentions_the_token_is_still_an_answer(monkeypatch) -> None:
    seen: List[str] = []
    wf = _with_agents(_wf())
    reply = "gates.py:96 lists them; anything beyond that is NEEDS_HUMAN territory"
    monkeypatch.setattr(graph, "ask", _scripted({"code_supervisor": reply}, seen))
    assert await wf._supervisor_answers("which gates?") == reply
    assert seen == ["code_supervisor"]  # no needless consultation


@pytest.mark.asyncio
async def test_consultations_are_capped_per_run(monkeypatch) -> None:
    seen: List[str] = []
    wf = _with_agents(_wf(max_consultations=2))
    monkeypatch.setattr(
        graph,
        "ask",
        _scripted({"code_supervisor": "NEEDS_HUMAN", "consultant": "an answer"}, seen),
    )
    assert [await wf._supervisor_answers(f"q{i}") for i in range(3)] == [
        "an answer",
        "an answer",
        graph.NEEDS_HUMAN,
    ]
    assert seen.count("consultant") == 2
    assert seen.count("adjudicator") == 0
    assert any(e == "consultation_budget_exhausted" for e, _ in wf.facts.events)


@pytest.mark.asyncio
async def test_rulings_have_their_own_cap(monkeypatch) -> None:
    seen: List[str] = []
    wf = _with_agents(_wf(max_rulings=1))
    monkeypatch.setattr(
        graph,
        "ask",
        _scripted(
            {
                "code_supervisor": "NEEDS_HUMAN",
                "consultant": "NEEDS_HUMAN",
                "adjudicator": "frames.py:92 chooses B",
            },
            seen,
        ),
    )
    assert await wf._supervisor_answers("q1") == "frames.py:92 chooses B"
    assert await wf._supervisor_answers("q2") == graph.NEEDS_HUMAN
    assert seen.count("adjudicator") == 1
    assert any(e == "ruling_budget_exhausted" for e, _ in wf.facts.events)


@pytest.mark.asyncio
async def test_the_consultant_can_be_switched_off(monkeypatch) -> None:
    seen: List[str] = []
    wf = _with_agents(_wf(enable_consultant=False))
    monkeypatch.setattr(graph, "ask", _scripted({"code_supervisor": "NEEDS_HUMAN"}, seen))
    assert await wf._supervisor_answers("q") == graph.NEEDS_HUMAN
    assert seen == ["code_supervisor"]


@pytest.mark.asyncio
async def test_a_broken_consultant_does_not_lose_the_question(monkeypatch) -> None:
    async def fake_ask(agent, prompt, **kw):
        if agent.role == "consultant":
            raise graph.CaoError("terminal died")
        return _Reply("NEEDS_HUMAN")

    wf = _with_agents(_wf())
    monkeypatch.setattr(graph, "ask", fake_ask)
    assert await wf._supervisor_answers("q") == graph.NEEDS_HUMAN


@pytest.mark.asyncio
async def test_the_consultant_is_never_given_a_question_handler(monkeypatch) -> None:
    handlers: Dict[str, Any] = {}

    async def fake_ask(agent, prompt, **kw):
        handlers[agent.role] = kw.get("on_question", "absent")
        return _Reply("NEEDS_HUMAN")

    wf = _with_agents(_wf())
    monkeypatch.setattr(graph, "ask", fake_ask)
    await wf._supervisor_answers("q")
    assert handlers["consultant"] is None
    assert handlers["adjudicator"] is None


@pytest.mark.asyncio
async def test_parallel_branches_cannot_drive_the_consultant_at_once(monkeypatch) -> None:
    import asyncio

    concurrent = 0
    peak = 0

    async def fake_ask(agent, prompt, **kw):
        nonlocal concurrent, peak
        if agent.role == "consultant":
            concurrent += 1
            peak = max(peak, concurrent)
            await asyncio.sleep(0.01)
            concurrent -= 1
            return _Reply("answered")
        return _Reply("NEEDS_HUMAN")

    wf = _with_agents(_wf())
    monkeypatch.setattr(graph, "ask", fake_ask)
    await asyncio.gather(*(wf._supervisor_answers(f"q{i}") for i in range(4)))
    assert peak == 1


def test_the_consultant_is_read_only_and_shell_less() -> None:
    # It never runs cao_state.py, which is exactly why codex's own sandbox is
    # usable for it — every other role needs a shell to file its outcome.
    from config import CONSULTANT_TOOLS, WorkflowConfig

    assert "execute_bash" not in CONSULTANT_TOOLS
    assert "fs_write" not in CONSULTANT_TOOLS
    cfg = WorkflowConfig(run_id="r")
    assert cfg.tools["consultant"] == ["fs_read", "fs_list"]
    assert "consultant" in cfg.role_names


def test_the_adjudicator_is_read_only_and_shell_less() -> None:
    from config import ADJUDICATOR_TOOLS, WorkflowConfig

    assert "execute_bash" not in ADJUDICATOR_TOOLS
    assert "fs_write" not in ADJUDICATOR_TOOLS
    cfg = WorkflowConfig(run_id="r")
    assert cfg.tools["adjudicator"] == ["fs_read", "fs_list"]
    assert "adjudicator" in cfg.role_names


def test_the_consultant_is_not_a_workflow_role() -> None:
    from contract import ACTOR, OUTCOMES, Role as ContractRole

    assert "consultant" not in {r.value for r in ContractRole}
    assert all("consultant" != r.value for r in OUTCOMES)
    assert all("consultant" != r.value for r in ACTOR.values())


def test_the_adjudicator_is_not_a_workflow_role() -> None:
    from contract import ACTOR, OUTCOMES, Role as ContractRole

    assert ADJUDICATOR_ROLE not in {r.value for r in ContractRole}
    assert all(ADJUDICATOR_ROLE != r.value for r in OUTCOMES)
    assert all(ADJUDICATOR_ROLE != r.value for r in ACTOR.values())


def test_the_consultant_prompt_carries_its_refusal_contract() -> None:
    text = (graph.PROMPTS_DIR / "consultant.md").read_text(encoding="utf-8")
    assert "NEEDS_HUMAN" in text
    assert "檔案:行號" in text
    assert "{{INVEST_LAB_ROOT}}" in text  # it may read the judge's source


def test_the_adjudicator_prompt_carries_its_refusal_contract() -> None:
    text = (graph.PROMPTS_DIR / "adjudicator.md").read_text(encoding="utf-8")
    assert "NEEDS_HUMAN" in text
    assert ("file:line" in text) or ("檔案:行號" in text)
    assert "alpha" in text
    assert "book()" in text
    assert "不可逆" in text


def test_the_adjudicator_profile_is_installed_and_matches_config() -> None:
    path = Path(__file__).resolve().parents[1] / "agents" / "adjudicator.md"
    text = path.read_text(encoding="utf-8")
    assert "name: adjudicator" in text
    assert "provider: codex" in text
    assert "codexProfile: consultant_ro" in text
    assert "  - fs_read" in text
    assert "  - fs_list" in text
    store = Path.home() / ".aws" / "cli-agent-orchestrator" / "agent-store" / "adjudicator.md"
    if not store.exists():
        pytest.skip("local CAO agent-store adjudicator profile is not installed")
    assert store.read_text(encoding="utf-8") == text


# ── running out of quota ─────────────────────────────────────────────
#
# CAO has no rate-limit concept and claude_code/deepseek status detection has no
# ERROR path, so a blocked agent looks exactly like a healthy one that said
# nothing. These pin what the workflow does about that.

_LIMIT = "You've reached your usage limit. Your limit will reset at 3pm."


@pytest.mark.asyncio
async def test_a_blocked_turn_escalates_naming_the_quota(monkeypatch) -> None:
    async def fake_ask(agent, prompt, **kw):
        class R:
            output = _LIMIT
            settled_as = type("S", (), {"value": "completed"})()

        return R()

    wf = _with_agents(_wf())
    monkeypatch.setattr(graph, "ask", fake_ask)
    outcome, _, error = await wf._turn(
        role=Role.PLANNER, phase=State.PLANNING, prompt="p"
    )
    assert outcome is None
    assert "quota" in error and "3pm" in error
    assert wf.facts.has("quota_blocked")
    assert wf.route_after_planning({"last_outcome": None}) == graph.N_ESCALATE


@pytest.mark.asyncio
async def test_a_normal_missing_outcome_is_not_blamed_on_quota(monkeypatch) -> None:
    async def fake_ask(agent, prompt, **kw):
        class R:
            output = "I had a look and I think we should refactor first."
            settled_as = type("S", (), {"value": "completed"})()

        return R()

    wf = _with_agents(_wf())
    monkeypatch.setattr(graph, "ask", fake_ask)
    _, _, error = await wf._turn(role=Role.PLANNER, phase=State.PLANNING, prompt="p")
    assert "without a readable outcome" in error
    assert not wf.facts.has("quota_blocked")


@pytest.mark.asyncio
async def test_a_blocked_supervisor_does_not_answer_with_its_banner(monkeypatch) -> None:
    # The dangerous case: there is no outcome to be missing, so nothing fails —
    # the worker would simply act on a rate-limit banner as if it were an answer.
    seen: List[str] = []
    wf = _with_agents(_wf())
    monkeypatch.setattr(
        graph, "ask", _scripted({"code_supervisor": _LIMIT, "consultant": "see gates.py:96"}, seen)
    )
    answer = await wf._supervisor_answers("which gates exist?")
    assert answer == "see gates.py:96"          # fell through to the other pool
    assert seen == ["code_supervisor", "consultant"]
    assert wf.facts.has("quota_blocked")


@pytest.mark.asyncio
async def test_a_blocked_consultant_reaches_the_human(monkeypatch) -> None:
    seen: List[str] = []
    wf = _with_agents(_wf())
    monkeypatch.setattr(
        graph,
        "ask",
        _scripted(
            {
                "code_supervisor": "NEEDS_HUMAN",
                "consultant": _LIMIT,
                "adjudicator": "NEEDS_HUMAN",
            },
            seen,
        ),
    )
    assert await wf._supervisor_answers("q") == graph.NEEDS_HUMAN


@pytest.mark.asyncio
async def test_a_blocked_adjudicator_reaches_the_human(monkeypatch) -> None:
    seen: List[str] = []
    wf = _with_agents(_wf())
    monkeypatch.setattr(
        graph,
        "ask",
        _scripted(
            {
                "code_supervisor": "NEEDS_HUMAN",
                "consultant": "NEEDS_HUMAN",
                "adjudicator": _LIMIT,
            },
            seen,
        ),
    )
    assert await wf._supervisor_answers("q") == graph.NEEDS_HUMAN
    assert any(
        e == "quota_blocked" and fields.get("role") == "adjudicator"
        for e, fields in wf.facts.events
    )


@pytest.mark.asyncio
async def test_a_broken_adjudicator_does_not_lose_the_question(monkeypatch) -> None:
    async def fake_ask(agent, prompt, **kw):
        if agent.role == "adjudicator":
            raise graph.CaoError("terminal died")
        return _Reply("NEEDS_HUMAN")

    wf = _with_agents(_wf())
    monkeypatch.setattr(graph, "ask", fake_ask)
    assert await wf._supervisor_answers("q") == graph.NEEDS_HUMAN


# ── provider assignment ──────────────────────────────────────────────


def test_roles_are_spread_across_three_quota_pools() -> None:
    import collections

    from config import WorkflowConfig

    pools = collections.defaultdict(set)
    for role, provider in WorkflowConfig(run_id="r").providers.items():
        pools[provider].add(role)
    # codex and claude_code are the two BRAINS; deepseek takes the
    # low-threshold, high-labour work.  Review is judgement, not labour, so both
    # reviewers stay on a brain.  arbiter is on deepseek because its own profile
    # says so, and consultant because search-and-cite is exactly labour.
    assert pools["claude_code"] == {"code_supervisor", "planner"}
    assert pools["codex"] == {"plan_reviewer", "reviewer", "developer", "adjudicator"}
    assert pools["deepseek"] == {"arbiter", "consultant"}
    # The property the exact assignment above exists to serve: no pool holds
    # every role, so one pool running out of quota stalls part of a run, never
    # all of it.
    assert len(pools) == 3, "a role must never be the only thing on its pool"


def test_workflow_roles_follow_the_shared_contract_verbatim() -> None:
    # contract.py is copied byte-identical from CAO; per-project assignment
    # belongs in config.py or the two files become two sources of truth. The
    # override table is empty today — this pins that no role has silently
    # drifted from upstream.
    from config import PROVIDER_OVERRIDES, provider_for_role
    from contract import PROVIDER

    assert PROVIDER_OVERRIDES == {}
    for role in Role:
        assert provider_for_role(role) == PROVIDER[role], role


def test_the_consultant_is_not_on_the_developers_pool() -> None:
    # It is the labour role; leaving it on codex would have it competing for
    # quota with the longest turns in the pipeline.
    from config import CONSULTANT_PROVIDER, WorkflowConfig

    assert CONSULTANT_PROVIDER == "deepseek"
    providers = WorkflowConfig(run_id="r").providers
    assert providers["consultant"] != providers["developer"]


def test_no_two_adjacent_answer_rungs_share_a_quota_pool() -> None:
    providers = WorkflowConfig(run_id="r").providers
    assert providers["code_supervisor"] != providers["consultant"]
    assert providers["consultant"] != providers["adjudicator"]


def test_every_provider_used_is_installed_in_cao() -> None:
    # A renamed or absent provider must fail here, not mid-run on a spawn.
    from config import WorkflowConfig

    assert set(WorkflowConfig(run_id="r").providers.values()) <= {
        "claude_code",
        "deepseek",
        "codex",
    }


# ── Part 0: the label an agent is told to write == the one we read ───
#
# These are the same string in two places: _turn(label=…) picks the control
# file to READ, _cao_state_cmd(…, label) puts --label in the prompt the agent
# obeys. When they disagree the agent reports correctly, the reader looks for a
# filename that was never written, and a SUCCESSFUL turn is scored as a failure.


@pytest.mark.asyncio
async def test_every_node_tells_the_agent_the_label_it_will_read(monkeypatch) -> None:
    import re as _re

    seen: List[Tuple[str, str, str]] = []

    async def fake_turn(*, role, phase, prompt, label=""):
        match = _re.search(r"--label\s+(\S+)", prompt)
        seen.append((phase.value, label, match.group(1) if match else ""))
        return None, None, "captured"

    wf = _with_agents(_wf())
    monkeypatch.setattr(wf, "_turn", fake_turn)
    monkeypatch.setattr(graph.gates, "evaluate", lambda *a, **k: gates.GateReport())

    base = {"task": "t", "base_ref": "HEAD"}
    await wf.triage_node(dict(base))
    await wf.planning_node({**base, "plan_iter": 2})
    await wf.review_eng_node({**base, "plan_iter": 1})
    await wf.review_ceo_node({**base, "plan_iter": 1})
    await wf.arbitration_node(dict(base))
    await wf.adjudication_node(dict(base))
    await wf.implementation_node({**base, "retry": 1})
    await wf.code_review_node({**base, "code_review_iter": 1})

    assert len(seen) == 8
    for phase, read_label, prompt_label in seen:
        assert read_label == prompt_label, (
            f"{phase}: reads '{read_label}' but tells the agent to write "
            f"'{prompt_label}' — every successful turn here would be scored as a "
            "failure"
        )


def test_iterating_phases_actually_carry_a_label() -> None:
    # The label is not decoration: without it a failed re-plan would read the
    # PREVIOUS iteration's control file and be scored a success — a false
    # success, much worse than a false failure.
    wf = _wf()
    cmd = wf._cao_state_cmd(State.PLANNING, Role.PLANNER, "plan.iter-1")
    assert "--label plan.iter-1" in cmd
    assert "--label" not in wf._cao_state_cmd(State.TRIAGE, Role.SUPERVISOR)


def test_every_reporting_prompt_asks_for_the_sentinel_fallback() -> None:
    # outcome_of() parses `CAO_OUTCOME: X` when the control file is missing —
    # dead code unless the prompts actually ask for the line.
    for name in ("code_supervisor", "adjudication", "planner", "plan_reviewer",
                 "arbiter", "developer", "reviewer"):
        text = (graph.PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8")
        assert "CAO_OUTCOME:" in text, name


# ── Part 1: the control file, not CAO's status, ends a turn ──────────


class _Settled:
    def __init__(self, output: str = "done") -> None:
        self.output = output
        self.settled_as = type("S", (), {"value": "completed"})()


@pytest.fixture()
def run_dir(tmp_path: Path, monkeypatch) -> Path:
    import config

    monkeypatch.setattr(config, "RUNS_ROOT", tmp_path)
    d = tmp_path / "test"
    d.mkdir()
    return d


def _report(run_dir: Path, phase: State, role: Role, outcome: str, label: str = "") -> None:
    suffix = f".{label}" if label else ""
    (run_dir / f"{phase.value.lower()}.{role.value}{suffix}.json").write_text(
        json.dumps({"outcome": outcome}), encoding="utf-8"
    )


async def _drive(wf, monkeypatch, fake_ask, **kw):
    monkeypatch.setattr(graph, "ask", fake_ask)
    return await wf._ask_until_reported(
        _Agent("planner"),
        "prompt",
        phase=State.PLANNING,
        role=Role.PLANNER,
        label="",
        prompt_label="planning.planner",
        on_question=None,
        **kw,
    )


@pytest.mark.asyncio
async def test_a_settled_terminal_ends_the_turn_the_ordinary_way(run_dir, monkeypatch) -> None:
    async def fake_ask(*a, **k):
        return _Settled()

    wf = _wf(control_poll=0.01, settle_grace=1.0)
    result = await _drive(wf, monkeypatch, fake_ask)
    assert (result.via, result.settled_as) == ("status", "completed")


@pytest.mark.asyncio
async def test_the_control_file_ends_a_turn_whose_status_never_settles(
    run_dir, monkeypatch
) -> None:
    # THE case this exists for: claude_code and deepseek have no ERROR path and
    # GET /terminals/{id} never checks the tmux window, so a missed "settled"
    # would fail a turn whose work is already done and already filed.
    async def fake_ask(*a, **k):
        await asyncio.sleep(30)
        raise AssertionError("should have been cancelled")

    _report(run_dir, State.PLANNING, Role.PLANNER, "PLAN_READY")
    wf = _wf(control_poll=0.01, settle_grace=0.05)
    result = await _drive(wf, monkeypatch, fake_ask)
    assert result.via == "control-file+grace"
    assert wf.facts.has("settled_by_control_file")


@pytest.mark.asyncio
async def test_the_grace_period_ends_as_soon_as_the_terminal_settles(
    run_dir, monkeypatch
) -> None:
    # The grace is a ceiling, not a sleep: a tidy agent must not cost 60s.
    async def fake_ask(*a, **k):
        await asyncio.sleep(0.02)
        return _Settled()

    _report(run_dir, State.PLANNING, Role.PLANNER, "PLAN_READY")
    wf = _wf(control_poll=0.01, settle_grace=30.0)
    started = time.monotonic()
    result = await _drive(wf, monkeypatch, fake_ask)
    assert result.via == "control-file"
    assert time.monotonic() - started < 5.0


@pytest.mark.asyncio
async def test_an_illegal_outcome_in_the_control_file_is_not_a_report(
    run_dir, monkeypatch
) -> None:
    # cao_state.py refuses to write one; this is the second lock on the door.
    async def fake_ask(*a, **k):
        await asyncio.sleep(0.05)
        return _Settled()

    _report(run_dir, State.PLANNING, Role.PLANNER, "LGTM")
    wf = _wf(control_poll=0.01, settle_grace=30.0)
    result = await _drive(wf, monkeypatch, fake_ask)
    assert result.via == "status"


@pytest.mark.asyncio
async def test_a_crash_after_reporting_is_not_this_turns_problem(
    run_dir, monkeypatch
) -> None:
    async def fake_ask(*a, **k):
        await asyncio.sleep(0.02)
        raise graph.CaoError("terminal vanished")

    _report(run_dir, State.PLANNING, Role.PLANNER, "PLAN_READY")
    wf = _wf(control_poll=0.01, settle_grace=30.0)
    result = await _drive(wf, monkeypatch, fake_ask)
    assert result.via == "control-file"
    assert wf.facts.has("reported_then_failed")


@pytest.mark.asyncio
async def test_no_control_file_lets_the_real_failure_surface(run_dir, monkeypatch) -> None:
    # The watcher hitting its own deadline must not be mistaken for a report.
    async def fake_ask(*a, **k):
        await asyncio.sleep(0.05)
        raise graph.CaoError("did not settle within 0.02s")

    wf = _wf(control_poll=0.01, settle_grace=1.0, turn_timeout=0.02)
    with pytest.raises(graph.CaoError, match="did not settle"):
        await _drive(wf, monkeypatch, fake_ask)


# ── terminal lifecycle (P7) ──────────────────────────────────────────
#
# graph.py used to close only its HTTP client, so every finished run left its
# seven terminals standing. Measured cost before this: six runs in one day =
# 41 tmux windows, 28 provider processes, a 1.2 GB server log, and a manual
# sweep. What follows pins WHEN it is safe to release them, which is the part
# that can silently destroy work.


class _RecordingSession:
    def __init__(self, remaining=None):
        self.torn_down = 0
        self._remaining = remaining or []

    async def teardown(self):
        self.torn_down += 1
        return {
            "closed": ["planner", "developer"],
            "remaining": self._remaining,
            "session_deleted": not self._remaining,
        }


@pytest.mark.asyncio
async def test_a_done_run_releases_its_terminals() -> None:
    session = _RecordingSession()
    report = await graph._tear_down_if_finished(session, "DONE", WorkflowConfig(run_id="r"))
    assert session.torn_down == 1
    assert report["session_deleted"] is True


@pytest.mark.asyncio
async def test_a_failed_run_keeps_its_panes_as_evidence() -> None:
    # The digest says what the graph concluded; the scrollback says what the
    # agent actually saw. Deleting the second to save a tmux window is a bad
    # trade on the one run where someone needs to look.
    session = _RecordingSession()
    assert await graph._tear_down_if_finished(session, "FAILED", WorkflowConfig(run_id="r")) is None
    assert session.torn_down == 0


@pytest.mark.asyncio
async def test_an_interrupted_run_keeps_terminals_for_the_resume() -> None:
    """HUMAN_REQUIRED leaves `final_state` unset, and that must not tear down.

    reconcile can only return REUSED for a terminal that is still alive; a
    rebuild costs the agent's memory of its own earlier reasoning. Tearing down
    here would silently downgrade every resume.
    """
    session = _RecordingSession()
    assert await graph._tear_down_if_finished(session, None, WorkflowConfig(run_id="r")) is None
    assert session.torn_down == 0


@pytest.mark.asyncio
async def test_keep_terminals_opts_out_of_teardown_on_a_done_run() -> None:
    session = _RecordingSession()
    cfg = WorkflowConfig(run_id="r", teardown_on_done=False)
    assert await graph._tear_down_if_finished(session, "DONE", cfg) is None
    assert session.torn_down == 0


def test_keep_terminals_is_reachable_from_the_command_line(monkeypatch) -> None:
    # A flag that never reaches the config is a flag that does nothing.
    seen: Dict[str, Any] = {}

    def fake_run(cfg, *, resume=None):
        seen["teardown_on_done"] = cfg.teardown_on_done

    monkeypatch.setattr(graph.asyncio, "run", lambda coro: coro)
    monkeypatch.setattr(graph, "run", fake_run)

    graph.main(["--task", "t", "--run-id", "r"])
    assert seen["teardown_on_done"] is True

    graph.main(["--task", "t", "--run-id", "r", "--keep-terminals"])
    assert seen["teardown_on_done"] is False


# ── trigger point: reaching the graph end is what counts (P10) ────────
#
# These tests pin the graph-level trigger, not the teardown mechanics above.
# If the `_finish()` connection is removed, the positive cases fail immediately:
# the DONE run never calls teardown, the failure path stops recording
# `teardown_failed`, and replay never gets to prove single release.  The
# negative cases remain green in that broken state because they guard the other
# half of the contract: panes must stay alive when teardown is not allowed.


@pytest.mark.asyncio
async def test_a_done_run_tears_down_by_reaching_the_graphs_end(monkeypatch) -> None:
    session = _RosterSession()
    wf = _wf(session=session)
    app = _compiled(
        wf,
        {
            ("code_supervisor", "TRIAGE"): "SMALL",
            ("developer", "IMPLEMENTATION"): "IMPLEMENTATION_COMPLETE",
        },
        monkeypatch,
    )
    final = await app.ainvoke(dict(_INITIAL), _THREAD)
    assert final["final_state"] == "DONE"
    assert session.teardown_calls == 1
    assert session.closed_roles == ["planner", "developer"]
    assert session.agents == {}


@pytest.mark.asyncio
async def test_a_failed_run_reaching_the_end_keeps_its_panes(monkeypatch) -> None:
    session = _RosterSession()
    wf = _wf(session=session)
    app = _compiled(
        wf,
        {
            ("code_supervisor", "TRIAGE"): "SMALL",
            ("developer", "IMPLEMENTATION"): "IMPLEMENTATION_COMPLETE",
        },
        monkeypatch,
        gate=gates.GateReport(
            hits=(gates.GateHit("test-suite", gates.FAILED, "suite red"),),
            suite_ok=False,
        ),
    )
    final = await app.ainvoke(dict(_INITIAL), _THREAD)
    assert final["final_state"] == "FAILED"
    assert session.teardown_calls == 0
    assert session.closed_roles == []


@pytest.mark.asyncio
async def test_an_interrupted_run_keeps_its_terminals_for_the_resume(monkeypatch) -> None:
    session = _RosterSession()
    wf = _wf(session=session)
    hit = gates.GateHit("frozen-universe", gates.HUMAN_REQUIRED, "universe/x.json changed")
    app = _compiled(
        wf,
        {
            ("code_supervisor", "TRIAGE"): "SMALL",
            ("developer", "IMPLEMENTATION"): "IMPLEMENTATION_COMPLETE",
        },
        monkeypatch,
        gate=gates.GateReport(hits=(hit,), changed=("universe/x.json",), suite_ok=True),
    )
    final = await app.ainvoke(dict(_INITIAL), _THREAD)
    assert "final_state" not in final
    assert session.teardown_calls == 0


@pytest.mark.asyncio
async def test_keep_terminals_still_opts_out_after_the_move(monkeypatch) -> None:
    session = _RosterSession()
    wf = _wf(session=session, teardown_on_done=False)
    app = _compiled(
        wf,
        {
            ("code_supervisor", "TRIAGE"): "SMALL",
            ("developer", "IMPLEMENTATION"): "IMPLEMENTATION_COMPLETE",
        },
        monkeypatch,
    )
    final = await app.ainvoke(dict(_INITIAL), _THREAD)
    assert final["final_state"] == "DONE"
    assert session.teardown_calls == 0
    assert set(session.agents) == {"planner", "developer"}


@pytest.mark.asyncio
async def test_a_teardown_failure_does_not_unfinish_a_done_run(monkeypatch) -> None:
    class _FailingSession(_RosterSession):
        async def teardown(self) -> Dict[str, Any]:
            self.teardown_calls += 1
            raise RuntimeError("cao is down")

    session = _FailingSession()
    wf = _wf(session=session)
    app = _compiled(
        wf,
        {
            ("code_supervisor", "TRIAGE"): "SMALL",
            ("developer", "IMPLEMENTATION"): "IMPLEMENTATION_COMPLETE",
        },
        monkeypatch,
    )
    final = await app.ainvoke(dict(_INITIAL), _THREAD)
    assert final["final_state"] == "DONE"
    assert session.teardown_calls == 1
    assert wf.facts.has("teardown_failed")


@pytest.mark.asyncio
async def test_replaying_a_finished_thread_releases_terminals_only_once(monkeypatch) -> None:
    session = _RosterSession()
    wf = _wf(session=session)
    app = _compiled(
        wf,
        {
            ("code_supervisor", "TRIAGE"): "SMALL",
            ("developer", "IMPLEMENTATION"): "IMPLEMENTATION_COMPLETE",
        },
        monkeypatch,
    )
    final = await app.ainvoke(dict(_INITIAL), _THREAD)
    assert final["final_state"] == "DONE"

    history = [snapshot async for snapshot in app.aget_state_history(_THREAD)]
    done_cfg = next(snapshot.config for snapshot in history if snapshot.next == ("done",))
    replayed = await app.ainvoke(None, done_cfg)

    assert replayed["final_state"] == "DONE"
    assert session.teardown_calls == 2
    assert session.closed_roles == ["planner", "developer"]
    assert session.session_deletes == 1
    assert session.agents == {}


# ── the two review hats share ONE terminal ───────────────────────────
#
# nature=BOTH fans out to review_eng and review_ceo. Both are issued against
# Role.PLAN_REVIEWER, which owns exactly one tmux pane. Run concurrently they
# interleave into that pane, and the run p6-20260827 showed what that costs:
# two prompts sent, the same 223 chars of output read back for both labels,
# only review.ceo.iter-0.json ever written, and the eng outcome recovered
# `via: status` — a turn that never ran, scored CHANGES_REQUESTED. The join
# merged the two into CONFLICT and spent an arbiter turn on a disagreement
# that did not exist.


@pytest.mark.asyncio
async def test_the_two_review_hats_never_share_the_terminal_at_once() -> None:
    """A phantom review is worse than a slow one.

    This asserts on OVERLAP, not on the presence of a lock: an implementation
    that gives each hat its own terminal would also satisfy it, and that is a
    legitimate way to fix this.
    """
    wf = _wf()
    live = 0
    max_live = 0
    labels: List[str] = []

    async def fake_turn(*, role, phase, prompt, label=""):
        nonlocal live, max_live
        assert role is Role.PLAN_REVIEWER
        live += 1
        max_live = max(max_live, live)
        labels.append(label)
        await asyncio.sleep(0)  # a real turn awaits; make interleaving possible
        live -= 1
        return "CHANGES_REQUESTED", {"outcome": "CHANGES_REQUESTED"}, None

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(wf, "_turn", fake_turn)
    try:
        state = {"task": "t", "base_ref": "HEAD", "plan_iter": 0}
        await asyncio.gather(
            wf.review_eng_node(dict(state)), wf.review_ceo_node(dict(state))
        )
    finally:
        monkeypatch.undo()

    assert max_live == 1, (
        "both hats were in flight on the one plan_reviewer terminal at once — "
        "their prompts interleave and one turn reads the other's output"
    )
    assert sorted(labels) == ["review.ceo.iter-0", "review.eng.iter-0"]


@pytest.mark.asyncio
async def test_serialising_the_hats_still_produces_two_review_outcomes() -> None:
    # The fix must not quietly drop one hat: BOTH means two real reads.
    wf = _wf()

    async def fake_turn(*, role, phase, prompt, label=""):
        return "APPROVED", {"outcome": "APPROVED"}, None

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(wf, "_turn", fake_turn)
    try:
        state = {"task": "t", "base_ref": "HEAD", "plan_iter": 1}
        eng, ceo = await asyncio.gather(
            wf.review_eng_node(dict(state)), wf.review_ceo_node(dict(state))
        )
    finally:
        monkeypatch.undo()

    assert eng["review_outcomes"][0]["mode"] == "TECHNICAL"
    assert ceo["review_outcomes"][0]["mode"] == "BUSINESS"
    assert eng["review_outcomes"][0]["iter"] == 1
