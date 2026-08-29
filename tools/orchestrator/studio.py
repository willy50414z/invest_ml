"""Entry point for LangGraph Studio / `langgraph dev`.

The CLI in ``graph.py`` owns its own checkpointer and prints to a terminal.
The Studio server owns persistence itself, so what it wants is the **uncompiled**
``StateGraph`` — handing it a graph that already has a checkpointer bolted on is
how you get two competing stores for the same thread.

Building a graph here must have **no side effects**.  Studio constructs a graph
just to render the node diagram, and a construction that quietly opened six
agent terminals (and burned six provider inits) every time someone loaded the
page would be an unpleasant surprise.  Terminals are opened by the ``reconcile``
node, at run time, which is where they belong anyway.

Start it yourself with::

    cd /home/willy/code/invest_ml
    .venv/bin/langgraph dev            # http://127.0.0.1:2024, Studio UI opens

Then submit a run whose input is ``{"task": "...", ...}`` — the same shape
``graph.py`` seeds.  Use :func:`initial_state` to get a complete one.
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

import gates  # noqa: E402
from config import WorkflowConfig  # noqa: E402
from graph import build_graph, new_workflow  # noqa: E402


def _run_id(config: Optional[Dict[str, Any]]) -> str:
    """One run directory per Studio thread.

    Keying on ``thread_id`` is what makes the artifacts line up with what the UI
    shows: resuming a thread in Studio lands in the same run directory, with the
    same claims/facts logs, as the turn that produced them.
    """
    configurable = (config or {}).get("configurable") or {}
    thread = configurable.get("run_id") or configurable.get("thread_id")
    if thread:
        return f"studio-{str(thread)[:24]}"
    return "studio-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


async def make_graph(config: Optional[Dict[str, Any]] = None):
    """Factory named by ``langgraph.json``.  Returns an UNCOMPILED StateGraph."""
    configurable = (config or {}).get("configurable") or {}
    cfg = WorkflowConfig(
        run_id=_run_id(config),
        interactive=bool(configurable.get("interactive", True)),
        enable_code_review=bool(configurable.get("enable_code_review", False)),
        enable_adjudicator=bool(configurable.get("enable_adjudicator", True)),
        enable_gate_factcheck=bool(configurable.get("enable_gate_factcheck", True)),
    )
    # new_workflow asserts layer 0 of the 生死線 gate (no REGISTRY_DB_URL
    # anywhere reachable) before anything else — a Studio server started from a
    # shell carrying that credential would put the online-FDR registry back
    # within an agent's reach.
    wf = await new_workflow(cfg)
    return build_graph(wf)


def initial_state(task: str) -> Dict[str, Any]:
    """A complete input payload to paste into Studio's input box."""
    ok, _tail, passed = gates.run_research_suite()
    test_baseline = passed if ok and passed is not None else gates.INVALID_TEST_BASELINE
    return {
        "task": task,
        "run_id": "",
        "base_ref": "HEAD",
        "invest_lab_baseline": gates.invest_lab_fingerprint(),
        "test_baseline": test_baseline,
        "handles": {},
        "review_outcomes": [],
        "plan_iter": 0,
        "code_review_iter": 0,
        "retry": 0,
        "gate_hits": [],
    }


__all__ = ["initial_state", "make_graph"]
