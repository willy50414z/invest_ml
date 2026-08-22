#!/usr/bin/env python3
"""Live smoke test against a real cao-server, a real CLI, and a real prompt.

This exists to close the one gap the mocked suite cannot: **can an interactive
question actually be answered from outside the terminal?** Everything else in
`cao_client.py` is verified against `httpx.MockTransport`, which proves the
requests are shaped right but proves nothing about whether CAO and the provider
behave the way the docs imply.

The specific unknown, stated plainly so the result is interpretable:

    CAO's `answer_user_prompt` documents an answer as "'1' for a clarify
    choice, 'o' for approve once, or custom free-form text" — i.e. TEXT. But
    Claude Code renders `AskUserQuestion` as an Ink SELECTION MENU, and CAO's
    own detector keys on `↑/↓ to navigate|Enter to confirm ·`. A menu may
    ignore pasted text entirely, in which case arrow keys are the only way
    through.

So this script tries text FIRST, and falls back to keys, and REPORTS WHICH ONE
WORKED. That answer decides whether `on_question` in the orchestrator returns a
string or a key sequence — which is why it is worth spending three minutes and
a few thousand tokens to find out before building the graph on top.

It is diagnostic, not pass/fail: every step prints what it observed, including
the raw screen tail, so an ambiguous result is still informative.

    # terminal A — from SOURCE, so the deepseek provider exists
    uv run cao-server

    # terminal B
    uv run python orchestrator/smoke_live.py --provider claude_code

Costs: one CLI session, a handful of turns, one tmux window. The window is torn
down on every exit path including Ctrl-C, unless --keep is passed.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cao_client import (  # noqa: E402
    DEFAULT_BASE_URL,
    CaoError,
    CaoSession,
    TerminalStatus,
    ask,
)

# Phrased to make the tool the ONLY way to comply. "Ask me a question" invites a
# plain-text question in the transcript, which would settle the turn at
# COMPLETED and prove nothing; naming the tool and forbidding the alternative is
# what actually parks the terminal on a menu.
QUESTION_PROMPT = """\
Use your AskUserQuestion tool RIGHT NOW to ask me exactly one question:
"Which colour should the widget be?" with the options "red" and "blue".

Do not answer it yourself. Do not write any files. Do not explain first.
Call the tool as your very first action, then wait for my answer.
After I answer, reply with exactly: CHOSE=<the option I picked>
"""

BANNER = "=" * 72


def say(msg: str = "") -> None:
    print(msg, flush=True)


def step(n: str, msg: str) -> None:
    say(f"\n[{n}] {msg}")


def tail(text: str, lines: int = 25) -> str:
    body = "\n".join(text.splitlines()[-lines:])
    return "\n".join(f"    | {ln}" for ln in body.splitlines())


async def wait_for(agent, predicate, *, timeout: float, label: str):
    """Poll until `predicate(status)`, printing each transition as it happens.

    Printing transitions rather than a spinner is the point of the exercise:
    the sequence of statuses IS the finding. A run that never leaves PROCESSING
    tells you something different from one that reaches WAITING_USER_ANSWER and
    goes back to PROCESSING on its own.
    """
    deadline = time.monotonic() + timeout
    seen = None
    while time.monotonic() < deadline:
        st = await agent.status()
        if st is not seen:
            say(f"    status: {st.value}  (+{time.monotonic() - deadline + timeout:.0f}s)")
            seen = st
        if predicate(st):
            return st
        await asyncio.sleep(1.5)
    say(f"    TIMEOUT after {timeout:.0f}s waiting for {label}")
    return None


async def preflight(base_url: str) -> bool:
    try:
        async with httpx.AsyncClient(base_url=base_url, timeout=5.0) as http:
            r = await http.get("/health")
            r.raise_for_status()
            say(f"    cao-server ok at {base_url}")
            return True
    except Exception as exc:  # noqa: BLE001 — this is a user-facing preflight
        say(f"    cannot reach cao-server at {base_url}: {exc}")
        say("    start it first:  uv run cao-server")
        return False


async def run(args) -> int:
    run_dir = Path(args.run_dir).resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    session_name = f"smoke-{int(time.time())}"

    say(BANNER)
    say("CAO live smoke test — interactive-answer path")
    say(BANNER)
    say(f"  provider : {args.provider}")
    say(f"  profile  : {args.profile}")
    say(f"  session  : {session_name}")
    say(f"  run dir  : {run_dir}")

    step("0", "Preflight")
    if not await preflight(args.base_url):
        return 2

    session = await CaoSession.connect(session_name, base_url=args.base_url, run_dir=run_dir)
    agent = None
    findings: dict[str, str] = {}

    try:
        step("1", f"Spawn a {args.profile} terminal (provider init takes 15-30s)")
        agent = await session.open_first(args.profile, args.provider, str(run_dir))
        say(f"    terminal_id: {agent.terminal_id}")
        await agent.wait_ready(timeout=args.ready_timeout)
        say("    ready")
        findings["spawn"] = "ok"

        step("2", "Send a prompt that forces an interactive question")
        await agent.send(QUESTION_PROMPT.replace("\n", " ")[:1400])

        step("3", "Watch for WAITING_USER_ANSWER — does CAO detect the menu?")
        st = await wait_for(
            agent,
            lambda s: s is TerminalStatus.WAITING_USER_ANSWER,
            timeout=args.question_timeout,
            label="waiting_user_answer",
        )
        if st is None:
            final = await agent.status()
            findings["detect"] = f"NOT DETECTED (settled as {final.value})"
            say("\n    The terminal never reported waiting_user_answer.")
            say("    Screen tail — did it ask in plain text instead?")
            say(tail(await agent.output("full"), 30))
            return 1

        findings["detect"] = "ok — CAO reported waiting_user_answer"
        say("\n    Screen tail at the moment of detection:")
        screen_before = await agent.output("full")
        say(tail(screen_before, 25))

        step("4", "Attempt A — answer with PLAIN TEXT via /terminals/{id}/input")
        await agent.answer(args.text_answer)
        say(f"    sent: {args.text_answer!r}")
        st = await wait_for(
            agent,
            lambda s: s is not TerminalStatus.WAITING_USER_ANSWER,
            timeout=args.answer_timeout,
            label="the prompt to clear",
        )

        if st is not None:
            findings["text_answer"] = "WORKED — the menu accepted plain text"
            say("\n    Plain text resolved it.")
        else:
            findings["text_answer"] = "did not clear the prompt"
            say("\n    Still parked. The menu ignored the text, as suspected.")

            step("5", "Attempt B — navigate the menu with arrow keys + Enter")
            for key in ("Down", "Enter"):
                await agent.press(key)
                say(f"    pressed: {key}")
                await asyncio.sleep(1.0)
            st = await wait_for(
                agent,
                lambda s: s is not TerminalStatus.WAITING_USER_ANSWER,
                timeout=args.answer_timeout,
                label="the prompt to clear",
            )
            findings["key_answer"] = (
                "WORKED — arrow keys resolved it" if st else "did not clear the prompt"
            )

        step("6", "Did the agent actually continue and see the answer?")
        st = await wait_for(
            agent,
            lambda s: s in (TerminalStatus.COMPLETED, TerminalStatus.IDLE),
            timeout=args.answer_timeout,
            label="the turn to settle",
        )
        if st is None:
            findings["continued"] = "the turn never settled"
        else:
            try:
                out = await agent.output("last")
                say("\n    Final reply:")
                say(tail(out, 12))
                findings["continued"] = (
                    "ok — CHOSE= present" if "CHOSE=" in out else "settled, no CHOSE= marker"
                )
            except CaoError as exc:
                findings["continued"] = f"settled, output unavailable ({type(exc).__name__})"

        step("7", "Second turn on the SAME terminal — does it remember?")
        result = await ask(
            agent,
            "In one short sentence: what colour did I just pick, and what was "
            "the other option? If you do not recall, say NO MEMORY.",
            run_dir=run_dir,
            label="memory-probe",
            timeout=args.answer_timeout,
        )
        say("\n    Reply:")
        say(tail(result.output, 8))
        findings["memory"] = (
            "NO MEMORY" if "NO MEMORY" in result.output.upper() else "ok — recalled the exchange"
        )

        return 0

    except CaoError as exc:
        say(f"\n    FAILED: {type(exc).__name__}: {exc}")
        findings.setdefault("error", f"{type(exc).__name__}: {exc}")
        return 1
    finally:
        say("\n" + BANNER)
        say("FINDINGS")
        say(BANNER)
        for k, v in findings.items():
            say(f"  {k:<14} {v}")
        say(f"\n  facts log: {run_dir / 'facts.jsonl'}")

        if agent is not None and not args.keep:
            say("\n  tearing down the terminal ...")
            await agent.close()
        elif agent is not None:
            say(f"\n  --keep: terminal {agent.terminal_id} left running.")
            say(f"  inspect: tmux attach -t {session_name}")
            say(f"  clean up: cao shutdown --session {session_name}")
        await session.aclose()


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--provider", default="claude_code", help="claude_code | deepseek | codex")
    p.add_argument("--profile", default="developer", help="an installed agent profile")
    p.add_argument("--base-url", default=DEFAULT_BASE_URL)
    p.add_argument(
        "--run-dir",
        default="/tmp/cao-smoke",
        help="where prompts and facts.jsonl are written",
    )
    p.add_argument(
        "--text-answer",
        default="red",
        help="the plain-text answer tried first",
    )
    p.add_argument("--ready-timeout", type=float, default=240.0)
    p.add_argument("--question-timeout", type=float, default=180.0)
    p.add_argument("--answer-timeout", type=float, default=180.0)
    p.add_argument(
        "--keep",
        action="store_true",
        help="leave the terminal running so you can attach and look at it",
    )
    args = p.parse_args()

    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        # The `finally` in run() already tore the terminal down; this only stops
        # the traceback. Leaving a live CLI session behind on Ctrl-C would be a
        # real cost (a tmux window and a running provider process), which is why
        # teardown lives in a finally rather than at the end of the happy path.
        say("\ninterrupted")
        return 130


if __name__ == "__main__":
    sys.exit(main())
