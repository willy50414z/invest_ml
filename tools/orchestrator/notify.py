#!/usr/bin/env python3
"""Telegram notifications for the invest_ml workflow — and for the agents in it.

Two consumers, one module:

1. **The orchestrator** (``graph.py``) imports :class:`Notifier` and fires at the
   points where a run stops being self-driving: it started, it hit a provider
   quota, its answer ladder ran out, a deterministic gate parked it, it
   finished.  Those are exactly the moments a human is the next actor, and
   until now the only way to learn about them was to be watching the terminal.
2. **A person**, from any shell, as a CLI — to check the wiring, or to push a
   one-off message from a script::

       python tools/orchestrator/notify.py check     # status, sends nothing
       python tools/orchestrator/notify.py test      # prove the credentials work
       python tools/orchestrator/notify.py send --title "…" --text "…"

   Which is why it is **stdlib only** and imports nothing from this package:
   ``check`` has to work from a venv that has none of this project's
   dependencies installed, which is exactly the situation you are in when you
   are trying to work out why nothing arrived.

Nothing here reaches the ROLE PROMPTS.  The agents do not know this channel
exists, and that is the design: a notification is the workflow talking to a
person, not a step in an agent's job.  The agents' contract stays what it was —
``cao_state.py report``, and the question ladder.

The channel is also **one-way**.  No polling, no webhook, no path from Telegram
back into the run: answering a worker's question or resuming a parked run still
means ``--resume`` in a terminal.  A phone that can steer the graph would be a
back door around the 生死線 gate.

Three rules this module is written to:

* **Never raise, never block a run.**  A notification is telemetry.  A missing
  token, a dead network, a Telegram 5xx — all of them return a
  :class:`NotifyResult` saying what happened and let the caller carry on.  The
  same discipline ``FactLog`` is written to, for the same reason.
* **Nothing secret is committed.**  Credentials live in a machine-local file
  outside the repo (:data:`DEFAULT_CONFIG_PATH`), never in ``.env.langgraph``
  (which is committed on purpose) and never in ``config.py``.
* **Not configured is not an error.**  With no config file the whole feature is
  a no-op, so a checkout without credentials behaves exactly as it did before.

Config file — create it yourself, it is never written by this code::

    ~/.config/invest_ml/telegram.json
    {
      "bot_token": "123456789:AA...",       // BotFather
      "chat_id": "987654321",               // your user id, or a group/channel id
      "enabled": true,                      // master switch, default true
      "events": ["run_start", "..."],       // optional allowlist; omit for the default set
      "timeout": 10.0
    }

``INVEST_ML_TELEGRAM_CONFIG`` overrides the path.  ``TELEGRAM_BOT_TOKEN`` /
``TELEGRAM_CHAT_ID`` override the file's values, which is what a one-off shell
or a CI job wants.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional, Sequence

# ── where credentials live ───────────────────────────────────────────

#: Machine-local, OUTSIDE the repo.  ``~/.config`` rather than the run
#: directory because credentials outlive a run, and rather than the repo
#: because a bot token in git is a bot token on the internet.
DEFAULT_CONFIG_PATH = Path.home() / ".config" / "invest_ml" / "telegram.json"

ENV_CONFIG_PATH = "INVEST_ML_TELEGRAM_CONFIG"
ENV_TOKEN = "TELEGRAM_BOT_TOKEN"
ENV_CHAT_ID = "TELEGRAM_CHAT_ID"

API_TEMPLATE = "https://api.telegram.org/bot{token}/sendMessage"

#: Telegram rejects a message body over 4096 characters outright.  Truncating
#: below that with a visible marker beats losing the whole notification —
#: the message is a pointer to the run directory, not the evidence itself.
MAX_MESSAGE_CHARS = 3800


# ── the event vocabulary ─────────────────────────────────────────────
#
# Named constants rather than free strings so the allowlist in the config file
# can be validated, and so a typo at a call site is a NameError here instead of
# a notification that silently never fires.

EVENT_RUN_START = "run_start"
EVENT_NODE_ENTER = "node_enter"
EVENT_QUOTA_BLOCKED = "quota_blocked"
EVENT_QUESTION_ESCALATED = "question_escalated"
EVENT_HUMAN_REQUIRED = "human_required"
EVENT_RUN_FINISHED = "run_finished"
EVENT_MANUAL = "manual"

KNOWN_EVENTS = (
    EVENT_RUN_START,
    EVENT_NODE_ENTER,
    EVENT_QUOTA_BLOCKED,
    EVENT_QUESTION_ESCALATED,
    EVENT_HUMAN_REQUIRED,
    EVENT_RUN_FINISHED,
    EVENT_MANUAL,
)

#: What fires with no ``events`` key in the config: everything that means "a
#: human is now the next actor", plus the run's start and end so a phone can
#: bracket a run without watching it.
#:
#: ``node_enter`` is deliberately EXCLUDED.  A run walks a dozen-plus nodes and
#: loops through several of them; a message per node turns the channel into a
#: log nobody reads, and the whole value here is that a buzz means something.
#: Add "node_enter" to ``events`` to get the play-by-play anyway.
DEFAULT_EVENTS = frozenset(
    {
        EVENT_RUN_START,
        EVENT_QUOTA_BLOCKED,
        EVENT_QUESTION_ESCALATED,
        EVENT_HUMAN_REQUIRED,
        EVENT_RUN_FINISHED,
        EVENT_MANUAL,
    }
)

#: Prefix per event, so the phone tells them apart before the text is read.
_ICON = {
    EVENT_RUN_START: "▶️",
    EVENT_NODE_ENTER: "➡️",
    EVENT_QUOTA_BLOCKED: "⛔",
    EVENT_QUESTION_ESCALATED: "❓",
    EVENT_HUMAN_REQUIRED: "🛑",
    EVENT_RUN_FINISHED: "✅",
    EVENT_MANUAL: "🤖",
}


# ── config ───────────────────────────────────────────────────────────


@dataclass(frozen=True)
class TelegramConfig:
    """Resolved credentials + policy.  ``configured`` is the only gate."""

    bot_token: str = ""
    chat_id: str = ""
    enabled: bool = True
    events: frozenset = field(default_factory=lambda: DEFAULT_EVENTS)
    timeout: float = 10.0
    source: str = "(none)"
    #: Why this config cannot send, when it cannot.  Human-readable, and it is
    #: what ``notify.py check`` prints — "not configured" must be diagnosable
    #: without reading this file.
    reason: str = "no configuration found"

    @property
    def configured(self) -> bool:
        return bool(self.bot_token and self.chat_id and self.enabled)

    def wants(self, event: str) -> bool:
        return event in self.events


def _coerce_events(raw: Any) -> frozenset:
    if raw is None:
        return DEFAULT_EVENTS
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, Iterable):
        return DEFAULT_EVENTS
    wanted = {str(e).strip() for e in raw if str(e).strip()}
    if "all" in wanted or "*" in wanted:
        return frozenset(KNOWN_EVENTS)
    return frozenset(wanted)


def load_config(path: Optional[Path] = None) -> TelegramConfig:
    """Resolve credentials from file + environment.  Never raises.

    Precedence: environment variables beat the file, because the environment is
    what a one-off shell or a CI job can set without editing a machine's home
    directory.  A malformed file is reported, not swallowed: a JSON typo that
    silently disabled every notification would be indistinguishable from "the
    run never got stuck".
    """
    if path is None:
        env_path = os.environ.get(ENV_CONFIG_PATH, "").strip()
        path = Path(env_path).expanduser() if env_path else DEFAULT_CONFIG_PATH

    data: Dict[str, Any] = {}
    source = str(path)
    problem = ""
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, Mapping):
                data = dict(loaded)
            else:
                problem = f"{path} is not a JSON object"
        except (OSError, json.JSONDecodeError) as exc:
            problem = f"{path} unreadable: {type(exc).__name__}: {exc}"
    else:
        problem = f"{path} does not exist"

    token = (os.environ.get(ENV_TOKEN) or data.get("bot_token") or "").strip()
    chat_id = str(os.environ.get(ENV_CHAT_ID) or data.get("chat_id") or "").strip()
    enabled = bool(data.get("enabled", True))
    if token and os.environ.get(ENV_TOKEN):
        source = f"${ENV_TOKEN}"

    try:
        timeout = float(data.get("timeout", 10.0))
    except (TypeError, ValueError):
        timeout = 10.0

    if token and chat_id:
        reason = "" if enabled else 'disabled by "enabled": false'
    elif problem:
        reason = problem
    else:
        missing = [
            name
            for name, value in (("bot_token", token), ("chat_id", chat_id))
            if not value
        ]
        reason = f"{path} is missing: {', '.join(missing)}"

    return TelegramConfig(
        bot_token=token,
        chat_id=chat_id,
        enabled=enabled,
        events=_coerce_events(data.get("events")),
        timeout=timeout,
        source=source,
        reason=reason,
    )


# ── sending ──────────────────────────────────────────────────────────


@dataclass(frozen=True)
class NotifyResult:
    """What a send attempt did.  ``sent`` is the only thing worth branching on.

    ``skipped`` distinguishes "we chose not to" (not configured, event filtered,
    already sent) from "we tried and failed" — the second is worth a fact in
    the log, the first is normal operation.
    """

    sent: bool
    skipped: bool = False
    reason: str = ""
    event: str = ""

    def __bool__(self) -> bool:  # pragma: no cover - convenience only
        return self.sent


def format_message(
    event: str,
    title: str,
    body: str = "",
    *,
    fields: Optional[Mapping[str, Any]] = None,
    run_id: str = "",
) -> str:
    """Plain text, deliberately.

    No ``parse_mode``: MarkdownV2 needs eighteen characters escaped and HTML
    needs three, and the payloads here are agent output, file paths, and JSON —
    the exact content that breaks naive escaping.  A notification that fails to
    deliver because a summary contained an underscore is worse than one without
    bold text.
    """
    icon = _ICON.get(event, "•")
    head = f"{icon} [{event}] {title}".strip()
    lines = [head]
    if run_id:
        lines.append(f"run: {run_id}")
    for key, value in (fields or {}).items():
        if value in (None, "", [], {}):
            continue
        if isinstance(value, (list, tuple)):
            value = ", ".join(str(v) for v in value)
        elif isinstance(value, Mapping):
            value = json.dumps(value, ensure_ascii=False)
        lines.append(f"{key}: {value}")
    if body:
        lines += ["", body.strip()]
    lines.append(f"— {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%SZ')}")

    text = "\n".join(lines)
    if len(text) > MAX_MESSAGE_CHARS:
        text = text[:MAX_MESSAGE_CHARS] + "\n…(truncated)"
    return text


def send_message(text: str, cfg: Optional[TelegramConfig] = None) -> NotifyResult:
    """POST one message.  Never raises — the caller is mid-run."""
    cfg = cfg or load_config()
    if not cfg.configured:
        return NotifyResult(sent=False, skipped=True, reason=cfg.reason or "not configured")

    payload = json.dumps(
        {
            "chat_id": cfg.chat_id,
            "text": text,
            # Long escalation payloads are the norm here; a link preview would
            # be noise and there are no links to preview anyway.
            "disable_web_page_preview": True,
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        API_TEMPLATE.format(token=cfg.bot_token),
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=cfg.timeout) as response:
            raw = response.read().decode("utf-8", "replace")
        answer = json.loads(raw) if raw else {}
        if not answer.get("ok", False):
            return NotifyResult(
                sent=False,
                reason=f"telegram refused: {str(answer.get('description'))[:200]}",
            )
        return NotifyResult(sent=True)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:200]
        except Exception:  # pragma: no cover - the error body is a bonus
            pass
        return NotifyResult(sent=False, reason=f"HTTP {exc.code}: {detail}")
    except Exception as exc:  # network, DNS, timeout, malformed JSON…
        return NotifyResult(sent=False, reason=f"{type(exc).__name__}: {exc}")


def notify(
    event: str,
    title: str,
    body: str = "",
    *,
    fields: Optional[Mapping[str, Any]] = None,
    run_id: str = "",
    cfg: Optional[TelegramConfig] = None,
) -> NotifyResult:
    """Filter by event, format, send.  The one-shot functional entry point."""
    cfg = cfg or load_config()
    if not cfg.configured:
        return NotifyResult(sent=False, skipped=True, reason=cfg.reason, event=event)
    if not cfg.wants(event):
        return NotifyResult(
            sent=False, skipped=True, reason=f"event {event!r} not in allowlist", event=event
        )
    text = format_message(event, title, body, fields=fields, run_id=run_id)
    result = send_message(text, cfg)
    return NotifyResult(
        sent=result.sent, skipped=result.skipped, reason=result.reason, event=event
    )


# ── the orchestrator's handle ────────────────────────────────────────


class Notifier:
    """A run-scoped sender: stamps the run id, de-duplicates, records facts.

    De-duplication is not a nicety.  ``escalate_node`` calls ``interrupt()``,
    and LangGraph re-executes the node body from the top when the run is
    resumed — so without a marker, every ``--resume`` re-sends the escalation
    that was already dealt with.  The markers live in the run directory
    (``.notified/``) rather than in memory because the resume is a different
    process.
    """

    def __init__(
        self,
        *,
        run_id: str = "",
        run_dir: Optional[Path] = None,
        facts: Any = None,
        cfg: Optional[TelegramConfig] = None,
    ) -> None:
        self.run_id = run_id
        self.run_dir = Path(run_dir) if run_dir else None
        self.facts = facts
        self.cfg = cfg if cfg is not None else load_config()

    @property
    def configured(self) -> bool:
        return self.cfg.configured

    def _marker(self, key: str) -> Optional[Path]:
        if self.run_dir is None:
            return None
        digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
        return self.run_dir / ".notified" / f"{digest}.marker"

    def send(
        self,
        event: str,
        title: str,
        body: str = "",
        *,
        fields: Optional[Mapping[str, Any]] = None,
        dedup_key: Optional[str] = None,
    ) -> NotifyResult:
        """Fire one notification.  Best-effort in every failure mode."""
        if not self.cfg.configured or not self.cfg.wants(event):
            # Not a fact worth logging: with no credentials this would write a
            # line per node on every run of a checkout that never opted in.
            return NotifyResult(
                sent=False,
                skipped=True,
                reason=self.cfg.reason or f"event {event!r} not in allowlist",
                event=event,
            )

        marker = self._marker(dedup_key) if dedup_key else None
        if marker is not None and marker.exists():
            return NotifyResult(
                sent=False, skipped=True, reason="already sent", event=event
            )

        result = notify(
            event, title, body, fields=fields, run_id=self.run_id, cfg=self.cfg
        )
        if result.sent and marker is not None:
            try:
                marker.parent.mkdir(parents=True, exist_ok=True)
                marker.write_text(dedup_key or "", encoding="utf-8")
            except OSError:
                pass  # a lost marker costs a duplicate message, nothing more

        if self.facts is not None and not result.skipped:
            try:
                self.facts.record(
                    "telegram_sent" if result.sent else "telegram_failed",
                    notify_event=event,
                    title=title[:200],
                    reason=result.reason[:200],
                )
            except Exception:  # pragma: no cover - logging must not escalate
                pass
        return result

    async def asend(self, *args: Any, **kwargs: Any) -> NotifyResult:
        """``send`` off the event loop.

        Every polling node in ``graph.py`` is ``async def`` on purpose — a
        synchronous call in one of them serialises the parallel review fan-out.
        An HTTP POST with a 10 s timeout is exactly that kind of call, so it
        goes to a thread.
        """
        import asyncio

        return await asyncio.to_thread(self.send, *args, **kwargs)


# ── CLI (this is the surface agents use) ─────────────────────────────


def cmd_send(args: argparse.Namespace) -> int:
    cfg = load_config(Path(args.config).expanduser() if args.config else None)
    if not cfg.configured:
        # NOT an error exit: an agent must never get stuck retrying a
        # notification because the operator has not set up a bot.  It reports
        # and moves on with its actual turn.
        print(f"SKIPPED (telegram not configured): {cfg.reason}", file=sys.stderr)
        return 0
    result = notify(
        args.event,
        args.title,
        args.text or "",
        run_id=args.run_id or "",
        cfg=cfg,
    )
    if result.sent:
        print("SENT")
        return 0
    if result.skipped:
        print(f"SKIPPED: {result.reason}", file=sys.stderr)
        return 0
    print(f"FAILED: {result.reason}", file=sys.stderr)
    return 1


def cmd_check(args: argparse.Namespace) -> int:
    cfg = load_config(Path(args.config).expanduser() if args.config else None)
    print(f"config source : {cfg.source}")
    print(f"configured    : {cfg.configured}")
    print(f"chat_id       : {cfg.chat_id or '(none)'}")
    print(f"bot_token     : {'set (' + str(len(cfg.bot_token)) + ' chars)' if cfg.bot_token else '(none)'}")
    print(f"events        : {', '.join(sorted(cfg.events))}")
    if not cfg.configured:
        print(f"reason        : {cfg.reason}")
        return 1
    return 0


def cmd_test(args: argparse.Namespace) -> int:
    cfg = load_config(Path(args.config).expanduser() if args.config else None)
    if not cfg.configured:
        print(f"NOT CONFIGURED: {cfg.reason}", file=sys.stderr)
        return 1
    result = send_message(
        format_message(
            EVENT_MANUAL, "telegram 通道測試", "看得到這則訊息就代表設定正確。"
        ),
        cfg,
    )
    print("SENT" if result.sent else f"FAILED: {result.reason}")
    return 0 if result.sent else 1


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", help=f"path to the JSON config (default {DEFAULT_CONFIG_PATH})")
    sub = parser.add_subparsers(dest="command", required=True)

    s = sub.add_parser("send", help="send one notification")
    s.add_argument("--title", required=True, help="one line: what happened")
    s.add_argument("--text", help="the detail; keep it to what a phone can read")
    s.add_argument(
        "--event",
        default=EVENT_MANUAL,
        choices=list(KNOWN_EVENTS),
        help="which event class this is (default: manual)",
    )
    s.add_argument("--run-id", help="the run this belongs to, if any")
    s.set_defaults(func=cmd_send)

    c = sub.add_parser("check", help="print configuration status; send nothing")
    c.set_defaults(func=cmd_check)

    t = sub.add_parser("test", help="send a test message to prove the wiring")
    t.set_defaults(func=cmd_test)

    args = parser.parse_args(list(argv) if argv is not None else None)
    return int(args.func(args))


__all__ = [
    "DEFAULT_CONFIG_PATH",
    "DEFAULT_EVENTS",
    "EVENT_MANUAL",
    "EVENT_HUMAN_REQUIRED",
    "EVENT_NODE_ENTER",
    "EVENT_QUESTION_ESCALATED",
    "EVENT_QUOTA_BLOCKED",
    "EVENT_RUN_FINISHED",
    "EVENT_RUN_START",
    "KNOWN_EVENTS",
    "NotifyResult",
    "Notifier",
    "TelegramConfig",
    "format_message",
    "load_config",
    "main",
    "notify",
    "send_message",
]


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
