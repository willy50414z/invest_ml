#!/usr/bin/env python3
"""The report gate: the ONE way an agent files its outcome.

An agent calls this from its own terminal::

    python3 /abs/path/orchestrator/cao_state.py report \\
        --run-dir /abs/run/dir \\
        --role plan_reviewer \\
        --phase PLAN_REVIEW \\
        --outcome CHANGES_REQUESTED \\
        --artifact /abs/run/dir/plan-review-eng.md \\
        --summary "Two blocking findings on the migration path."

Why a CLI instead of "write this JSON yourself":

1. **It validates, so drift becomes a visible error rather than a silent one.**
   An outcome outside the role's vocabulary is REFUSED with a message naming
   the valid set. The agent reads the error and corrects. That is enforcement;
   a paragraph of prompt saying "please use one of these values" is not.
2. **It owns the path.** The agent never chooses where the file lands, so it
   cannot scatter reports the orchestrator will not find.
3. **It separates claims from facts.** This tool writes only what an agent
   SAYS. What actually happened — which terminal, what status, how long, what
   the output was — is observed and written by the orchestrator's interface
   layer, which is the only component that sees the HTTP responses. Keeping
   the two apart is what makes "who was wrong?" answerable after the fact.

Stdlib only, and it imports nothing from ``cli_agent_orchestrator``: this runs
inside an agent's terminal (Codex, Claude Code, DeepSeek), which has no reason
to have CAO's package importable. It only needs ``contract.py`` beside it.

Exit codes: 0 accepted, 1 rejected (message on stderr), 2 usage error.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from contract import (  # noqa: E402  — deliberate, after the sys.path line above
    ACTOR,
    NATURES,
    OUTCOMES,
    TRANSITIONS,
    Role,
    State,
)

# A summary is for a human skimming the run and for the next agent's prompt
# preamble. Anything longer belongs in the artifact, which is why this is a hard
# cap rather than a truncation: silently keeping the first 2 KiB of a 40 KiB
# "summary" would hide that the agent put its findings in the wrong place.
MAX_SUMMARY_CHARS = 2000

CLAIMS_LOG = "claims.jsonl"


def _fail(message: str) -> "NoReturn":  # type: ignore[valid-type]
    """Reject with a message written FOR THE AGENT to act on.

    Every rejection names what was wrong AND what would be right. An agent that
    reads "invalid outcome" learns nothing; one that reads the valid set can fix
    the call on its next turn without a human in the loop.
    """
    print(f"REJECTED: {message}", file=sys.stderr)
    sys.exit(1)


def _validate_role(raw: str) -> Role:
    try:
        return Role(raw)
    except ValueError:
        _fail(
            f"role {raw!r} is not a known role. "
            f"Valid: {', '.join(sorted(r.value for r in Role))}"
        )


def _validate_phase(raw: str) -> State:
    try:
        return State(raw)
    except ValueError:
        _fail(
            f"phase {raw!r} is not a known phase. "
            f"Valid: {', '.join(sorted(s.value for s in State))}"
        )


def _validate_actor(role: Role, phase: State) -> None:
    """Refuse a report from a role that does not act in this phase.

    Catches a whole class of confusion early: a Developer filing a PLAN_REVIEW
    report, or a supervisor reporting on a phase it was not asked about. Without
    this the report would be well-formed and wrong, which is worse than
    malformed.
    """
    expected = ACTOR.get(phase)
    if expected is None:
        _fail(
            f"phase {phase.value} takes no agent report "
            "(it is an entry, escalation, or terminal state)"
        )
    if expected is not role:
        _fail(
            f"phase {phase.value} is acted by {expected.value}, not {role.value}. "
            "Check the --phase you were given in your task prompt."
        )


def _validate_outcome(role: Role, phase: State, outcome: str) -> None:
    """Two independent checks, because they catch different mistakes.

    The vocabulary check catches an invented value. The transition check catches
    a value that is real for this role but meaningless in this phase — which is
    reachable for the supervisor, whose vocabulary spans TRIAGE and ADJUDICATION
    while any single call is only ever one of them.
    """
    allowed = OUTCOMES[role]
    if outcome not in allowed:
        _fail(
            f"outcome {outcome!r} is not in {role.value}'s vocabulary. "
            f"Valid: {', '.join(sorted(allowed))}. "
            "Do not invent a value; if none fits, use the one that most "
            "conservatively describes the situation."
        )
    if (phase, outcome) not in TRANSITIONS:
        valid_here = sorted(o for (s, o) in TRANSITIONS if s is phase)
        _fail(
            f"outcome {outcome!r} is not meaningful in phase {phase.value}. "
            f"Valid here: {', '.join(valid_here)}"
        )


def _validate_run_dir(raw: str) -> Path:
    p = Path(raw)
    if not p.is_absolute():
        _fail(f"--run-dir must be an absolute path, got {raw!r}")
    if not p.is_dir():
        _fail(f"--run-dir {raw!r} does not exist. It is created by the orchestrator.")
    return p.resolve()


def _validate_artifact(raw: str | None, run_dir: Path) -> str | None:
    """An artifact path must exist and be readable, or the claim is hollow.

    Deliberately NOT confined to run_dir: a Planner writing an OpenSpec change
    under the project's own ``openspec/changes/`` is doing the right thing, and
    forcing it to duplicate the file into run_dir would create two copies that
    drift. Existence is the check that matters — a report pointing at a file
    that was never written is the failure worth catching.
    """
    if raw is None:
        return None
    p = Path(raw)
    if not p.is_absolute():
        _fail(f"--artifact must be an absolute path, got {raw!r}")
    if not p.is_file():
        _fail(
            f"--artifact {raw!r} does not exist. "
            "Write the artifact FIRST, then file this report."
        )
    if not os.access(p, os.R_OK):
        _fail(f"--artifact {raw!r} exists but is not readable")
    return str(p.resolve())


def _validate_proposal(args: argparse.Namespace, phase: State) -> dict | None:
    """A proposal is optional, advisory, and must be justified.

    It is NOT validated against the legal transition set here. That check is the
    orchestrator's, on purpose: this tool records what the agent claimed, and an
    accepted-then-vetoed proposal is a data point worth having. Rejecting it at
    the write would erase the evidence that the supervisor keeps trying to skip
    a gate.
    """
    if args.proposed_next is None:
        if args.reason:
            _fail("--reason is only meaningful together with --proposed-next")
        return None
    try:
        proposed = State(args.proposed_next)
    except ValueError:
        _fail(
            f"--proposed-next {args.proposed_next!r} is not a known state. "
            f"Valid: {', '.join(sorted(s.value for s in State))}"
        )
    if not args.reason:
        _fail(
            "--proposed-next requires --reason. A proposal without a stated "
            "reason cannot be reviewed, so it will not be recorded."
        )
    return {"state": proposed.value, "reason": args.reason}


def cmd_report(args: argparse.Namespace) -> int:
    run_dir = _validate_run_dir(args.run_dir)
    role = _validate_role(args.role)
    phase = _validate_phase(args.phase)
    _validate_actor(role, phase)
    _validate_outcome(role, phase, args.outcome)

    if len(args.summary) > MAX_SUMMARY_CHARS:
        _fail(
            f"--summary is {len(args.summary)} chars, over the "
            f"{MAX_SUMMARY_CHARS} cap. Put the detail in the artifact and keep "
            "the summary to a few sentences."
        )

    # `nature` rides on the TRIAGE report only: it picks the Planner's skill
    # track AND how many plan reviews run, so it is required exactly where it is
    # consumed and refused everywhere else.
    nature = None
    if phase is State.TRIAGE:
        if args.nature is None:
            _fail("a TRIAGE report requires --nature. " f"Valid: {', '.join(sorted(NATURES))}")
        if args.nature not in NATURES:
            _fail(f"--nature {args.nature!r} is invalid. " f"Valid: {', '.join(sorted(NATURES))}")
        nature = args.nature
    elif args.nature is not None:
        _fail("--nature is only accepted on a TRIAGE report")

    claim = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "phase": phase.value,
        "role": role.value,
        "outcome": args.outcome,
        "nature": nature,
        "artifact": _validate_artifact(args.artifact, run_dir),
        "summary": args.summary,
        "proposal": _validate_proposal(args, phase),
        # The agent's own terminal, self-reported. Recorded for cross-checking
        # against the orchestrator's observed facts, NEVER trusted as identity:
        # anything the agent writes is a claim, including this.
        "claimed_terminal_id": os.environ.get("CAO_TERMINAL_ID"),
    }

    # Append-only history first. If the latest-pointer write below fails, the
    # claim still survives — the reverse ordering could lose it entirely.
    with (run_dir / CLAIMS_LOG).open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(claim, ensure_ascii=False) + "\n")

    # Convenience pointer to the newest claim for this phase+role, written
    # atomically so a reader never observes a half-written file. One per
    # phase+role rather than one per phase: two parallel plan reviews
    # (nature=BOTH) both report on PLAN_REVIEW and must not clobber each other.
    suffix = f".{args.label}" if args.label else ""
    latest = run_dir / f"{phase.value.lower()}.{role.value}{suffix}.json"
    tmp = latest.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(claim, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(latest)

    print(f"ACCEPTED: {phase.value}/{role.value} -> {args.outcome}")
    print(f"  recorded: {latest}")
    if claim["proposal"]:
        print(
            f"  proposal: {claim['proposal']['state']} "
            "(advisory — the orchestrator decides whether it is legal)"
        )
    return 0


def cmd_vocabulary(args: argparse.Namespace) -> int:
    """Print what a role may report. Cheaper for an agent than guessing."""
    role = _validate_role(args.role)
    print(f"role: {role.value}")
    print(f"outcomes: {', '.join(sorted(OUTCOMES[role]))}")
    phases = sorted(s.value for s, r in ACTOR.items() if r is role)
    print(f"phases: {', '.join(phases)}")
    for phase_name in phases:
        phase = State(phase_name)
        here = sorted(o for (s, o) in TRANSITIONS if s is phase)
        print(f"  {phase_name}: {', '.join(here)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cao_state.py",
        description="File a workflow outcome report. Validated on write.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    r = sub.add_parser("report", help="file an outcome for the phase you were given")
    r.add_argument("--run-dir", required=True, help="absolute path given in your prompt")
    r.add_argument("--role", required=True, help="your agent profile name")
    r.add_argument("--phase", required=True, help="the phase named in your prompt")
    r.add_argument("--outcome", required=True, help="one value from your vocabulary")
    r.add_argument("--summary", required=True, help="a few sentences, not the findings")
    r.add_argument("--artifact", help="absolute path to the document you wrote")
    r.add_argument("--nature", help="TRIAGE only: TECHNICAL | BUSINESS | BOTH")
    r.add_argument("--label", help="disambiguator when a phase runs twice, e.g. 'eng'")
    r.add_argument("--proposed-next", help="optional, advisory; requires --reason")
    r.add_argument("--reason", help="why you propose that next state")
    r.set_defaults(func=cmd_report)

    v = sub.add_parser("vocabulary", help="print the outcomes a role may report")
    v.add_argument("--role", required=True)
    v.set_defaults(func=cmd_vocabulary)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
