"""Per-terminal isolated account assignment.

Why this exists (l2b run, 2026-08-28): three concurrent codex roles sharing
one ``~/.codex`` OAuth login got the whole account's token family revoked
mid-run, twice in one night. The first mitigation tried was round-robin
rotation of a SHARED credential file, applied immediately before each prompt
(``rotate_before_prompt``, hooked into ``graph.py::_turn()``). That was
disabled the same night: rotating the shared ``claude`` credential mid-run
overwrote the live ``~/.claude/.credentials.json`` — the SAME file backing
the interactive session running this repo's own director loop — and broke
that session's login (forced re-``/login``, the outgoing account's token lost
with no backup).

This module is the successor design: **no shared live file is ever touched.**
Each CAO terminal that gets rebuilt (``reconcile.py`` Pass 2, ``FRESH`` or
``REBUILT`` verdicts only — ``REUSED`` terminals are untouched and never
consume a cursor slot) is assigned one account from a pool, by simple
round-robin ``cursor`` position — no occupancy tracking, no "is this account
free right now" query. Two terminals landing on the same account in the same
round is an accepted trade-off (2026-08-28 user ruling: spread load, don't
guarantee mutual exclusion), not an error state.

The pool itself is never hand-maintained here: ``_resolve_pool()`` reads
``~/.hasna/accounts/accounts.json`` (the same source of truth
``~/.claude/skills/account-switch/bin/quota.py`` uses) fresh on every call, so
a profile added or removed there is picked up automatically. Only the
``cursor`` position is state this module owns, in
``account_rotation.json`` — machine-local, gitignored (see D2 in
``openspec/changes/per-terminal-account-isolation/design.md``: a stale
snapshot of the pool copied into ``account_rotation.json`` is exactly the
kind of "record vs. reality" gap that bit this repo twice already tonight).

What got REMOVED from the predecessor module (kept only in git history from
here on, not preserved as dead code): ``rotate_before_prompt``, its
``ENABLED`` kill switch, and the ``_turn()`` hook point. The shared-live-file
``_swap()`` helper is gone entirely — nothing here ever writes into
``~/.codex`` or ``~/.claude`` directly. What is a straightforward continuation
of that module's approach: the file-hash idea (``_hash``), repurposed here as
a login-sanity check on one account's OWN directory rather than as a "who
currently owns the shared live file" comparison.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from config import ORCHESTRATOR_DIR

HASNA = Path.home() / ".hasna" / "accounts"
ACCOUNTS_FILE = HASNA / "accounts.json"
CONFIG_PATH = ORCHESTRATOR_DIR / "account_rotation.json"

#: CAO's ``provider`` string -> this module's pool key (== accounts.json's
#: ``profiles[].tool``). ``deepseek`` roles (arbiter/consultant) are
#: deliberately absent: they don't share a credential directory the way
#: codex/claude_code do, so ``assign_isolated_account`` treats an unknown
#: provider as "nothing to isolate" rather than raising.
PROVIDER_TO_TOOL: Dict[str, str] = {"codex": "codex", "claude_code": "claude"}

#: D4 — the exact slash command each provider's TUI accepts to quit cleanly.
#: Not guessed or generalised: these are the two providers this module
#: handles today, confirmed live 2026-08-28. A future provider needing this
#: gets added here when it needs it, not pre-guessed.
QUIT_COMMAND: Dict[str, str] = {"codex": "/quit", "claude_code": "/exit"}

#: The credential file whose presence means "this account dir has actually
#: been logged into", one per pool key. Mirrors quota.py's own
#: ``tool == "codex" -> auth.json`` / else ``.credentials.json`` convention
#: (``~/.claude/skills/account-switch/bin/quota.py:155``) so the two tools
#: agree on what "has auth" means for the same directories.
_AUTH_FILENAME: Dict[str, str] = {"codex": "auth.json", "claude": ".credentials.json"}


class NoAccountAvailable(RuntimeError):
    """No ``accounts.json`` profile is configured for a given pool key."""


def _hash(path: Path) -> Optional[str]:
    """sha256 of a file's bytes, or None if it does not exist.

    Carried over from the predecessor module's shared-live-file comparison,
    repurposed: here it is only ever applied to an account's OWN credential
    file, never compared against a "currently live" file (there is no such
    file any more — see module docstring).
    """
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return None


def account_has_login(tool: str, account_dir: str) -> bool:
    """Best-effort check: does this account's directory look logged in?

    Diagnostic only — never gates cursor assignment (D2 deliberately does no
    occupancy/availability tracking). Useful for a caller deciding how
    surprised to be if a freshly-assigned directory shows a login menu
    instead of a ready prompt.
    """
    filename = _AUTH_FILENAME.get(tool)
    if filename is None:
        return False
    return _hash(Path(account_dir).expanduser() / filename) is not None


def _load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"[fail-closed] {path} is not valid JSON: {exc}") from exc


def _resolve_pool(tool: str) -> List[Dict[str, str]]:
    """Every ``{name, dir}`` profile for ``tool``, read fresh from accounts.json.

    Order is ``accounts.json``'s own ``profiles`` list order — stable across
    calls as long as nobody edits that file mid-run, and never reordered by
    this module.
    """
    data = _load_json(ACCOUNTS_FILE, {})
    pool: List[Dict[str, str]] = []
    for profile in data.get("profiles", []):
        if not isinstance(profile, dict):
            continue
        if profile.get("tool") != tool:
            continue
        name, account_dir = profile.get("name"), profile.get("dir")
        if name and account_dir:
            pool.append({"name": name, "dir": account_dir})
    return pool


def _load_state() -> Dict[str, Any]:
    return _load_json(CONFIG_PATH, {})


def _save_state(state: Dict[str, Any]) -> None:
    CONFIG_PATH.write_text(
        json.dumps(state, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def next_account(tool: str) -> Dict[str, str]:
    """Advance ``tool``'s cursor and return the account it now points at.

    Pure round-robin: ``pool[cursor % len(pool)]``, then ``cursor += 1``,
    written back immediately so a crash between assignment and use still
    leaves the NEXT call pointing past the one just handed out (an account
    reused after a crash is the accepted D2 trade-off, not a bug — see
    module docstring).
    """
    pool = _resolve_pool(tool)
    if not pool:
        raise NoAccountAvailable(
            f"no accounts.json profile has tool={tool!r} ({ACCOUNTS_FILE})"
        )
    state = _load_state()
    entry = state.get(tool) or {}
    cursor = entry.get("cursor", 0)
    if not isinstance(cursor, int) or cursor < 0:
        cursor = 0
    index = cursor % len(pool)
    account = pool[index]
    state[tool] = {"cursor": (index + 1) % len(pool), "accounts": pool}
    _save_state(state)
    return account


__all__ = [
    "ACCOUNTS_FILE",
    "CONFIG_PATH",
    "NoAccountAvailable",
    "PROVIDER_TO_TOOL",
    "QUIT_COMMAND",
    "account_has_login",
    "next_account",
]
