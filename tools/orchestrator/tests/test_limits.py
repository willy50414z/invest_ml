"""Quota / rate-limit detection.

Neither CAO nor the CLIs report this: a quota-blocked agent prints its banner,
returns to its prompt, and CAO sees a healthy settled terminal. So detection is
string matching against copy that changes, and both directions matter — a miss
costs a confusing escalation, a false positive throws away a real answer.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from limits import detect_quota_block  # noqa: E402


@pytest.mark.parametrize(
    "text",
    [
        "You've reached your usage limit. Your limit will reset at 3pm.",
        "5-hour limit reached ∙ resets 3pm",
        "Weekly limit reached — try again on Monday",
        "You've hit your usage limit.",
        "Error: rate limit exceeded, try again in 42 minutes",
        '{"type":"error","error":{"type":"rate_limit_error"}}',
        "HTTP 429: Too Many Requests",
        "quota exceeded for this organization",
        "insufficient_quota",
    ],
)
def test_a_blocked_agent_is_recognised(text: str) -> None:
    reason = detect_quota_block(text)
    assert reason and reason.startswith("provider quota/rate limit:")


@pytest.mark.parametrize(
    "text",
    [
        "",
        None,
        "ACCEPTED: PLANNING/planner -> PLAN_READY",
        # An agent DISCUSSING rate limiting is not a blocked agent. This is the
        # false positive that would silently discard a good review.
        "The loader should respect the API rate limit of 60 req/min (client.py:40)",
        "I checked the quota handling in ledger.py and it looks correct.",
        "Consider adding a 429 retry with backoff to the fetch helper.",
        "NEEDS_HUMAN",
    ],
)
def test_ordinary_output_is_not_mistaken_for_a_block(text) -> None:
    assert detect_quota_block(text) is None


def test_the_reason_carries_the_reset_time() -> None:
    reason = detect_quota_block(
        "codex\nYou've hit your usage limit.\nTry again in 47 minutes.\n"
    )
    assert "47 minutes" in reason


def test_the_reason_is_bounded() -> None:
    assert len(detect_quota_block("rate limit exceeded " + "x" * 5000)) <= 300
