"""Suite-wide guards for the orchestrator's own tests.

One job today, and it is not optional: **the test suite must never be able to
send a real Telegram message.**  ``notify.load_config()`` reads a machine-local
file in ``~/.config``, so on the developer's own laptop — the only machine that
has credentials — every test that builds a ``Workflow`` and walks it to
escalation would buzz their phone.  Pointing the config path at a file that
cannot exist makes the whole feature a no-op for the duration of the run,
which is exactly what a unit test wants; the tests that DO exercise sending
build a ``TelegramConfig`` explicitly.
"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _no_real_telegram(monkeypatch, tmp_path_factory):
    monkeypatch.setenv(
        "INVEST_ML_TELEGRAM_CONFIG",
        str(tmp_path_factory.mktemp("no-telegram") / "absent.json"),
    )
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
