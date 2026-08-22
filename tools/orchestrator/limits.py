"""Recognise a provider quota/rate limit in an agent's output.

Neither CAO nor the CLIs give this to us. CAO has no rate-limit concept at all,
and ``claude_code``/``deepseek`` status detection has no ERROR path — it only
tells PROCESSING / WAITING_USER_ANSWER / COMPLETED / IDLE apart by looking at
the screen. So when an agent runs out of quota the CLI prints its limit message,
returns to its prompt, and CAO reports a perfectly healthy **settled** terminal.

Without this module the consequences are:

1. The turn produces no control file and no sentinel, so the run escalates to
   HUMAN_REQUIRED with the reason "finished without a readable outcome" — true,
   but it points the operator at the prompt or the agent instead of at the
   clock. The usual response is to re-run, which spends more of the quota that
   just ran out.
2. Worse, in the question ladder there IS no outcome to miss: the supervisor's
   reply is whatever text came back, so a rate-limit banner would be handed to
   the waiting worker **as the answer to its question**. Nothing fails; the
   worker just acts on nonsense.

The patterns are heuristics against CLI copy that changes, so they are written
to fail SAFE: an unmatched limit still escalates (just with a vaguer reason),
and a match only ever makes the workflow more conservative — it never lets a
run continue.
"""

from __future__ import annotations

import re
from typing import Optional

# Anchored on "a limit was HIT", never on the bare words: an agent discussing
# API rate limiting in code review must not be mistaken for a blocked one.
_PATTERNS = (
    # Claude Code / deepseek (deepseek runs the Claude Code binary)
    re.compile(r"(?:usage|weekly|5-?hour)\s+limit\s+(?:reached|exceeded)", re.I),
    re.compile(r"you'?ve\s+(?:reached|hit)\s+your\s+(?:usage|weekly|rate)\s+limit", re.I),
    re.compile(r"limit\s+will\s+reset\s+at", re.I),
    # Codex
    re.compile(r"you'?ve\s+(?:hit|reached)\s+your\s+(?:usage|rate)\s+limit", re.I),
    re.compile(r"rate\s+limit\s+(?:reached|exceeded)", re.I),
    # API-level, if a CLI surfaces the raw error
    re.compile(r"\brate_limit_error\b", re.I),
    re.compile(r"\b429\b[^\n]{0,40}\btoo many requests\b", re.I),
    re.compile(r"\bquota\s+(?:exceeded|exhausted)\b", re.I),
    re.compile(r"\binsufficient[_ ]quota\b", re.I),
)

#: Anything that looks like "resets at 3pm" / "try again in 42 minutes", so the
#: escalation can tell a person WHEN rather than just THAT.
_RESET = re.compile(
    r"(?:resets?|try again|available again)\s+(?:at|in|on)\s+[^\n.]{1,60}", re.I
)


def detect_quota_block(text: Optional[str]) -> Optional[str]:
    """Return a short human-readable reason, or ``None`` if nothing matched.

    The reason is meant to land in an escalation payload, so it names the
    evidence: the line that matched, plus a reset time when the CLI printed one.
    """
    if not text:
        return None
    for pattern in _PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        line = _line_around(text, match.start())
        reset = _RESET.search(text)
        reason = f"provider quota/rate limit: {line}"
        if reset and reset.group(0) not in line:
            reason += f" ({reset.group(0).strip()})"
        return reason[:300]
    return None


def _line_around(text: str, index: int) -> str:
    start = text.rfind("\n", 0, index) + 1
    end = text.find("\n", index)
    return text[start : end if end != -1 else len(text)].strip()[:200]


__all__ = ["detect_quota_block"]
