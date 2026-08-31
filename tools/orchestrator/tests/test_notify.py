"""Telegram notifications: config resolution, filtering, de-dup, and the CLI.

Nothing here reaches the network — ``urllib.request.urlopen`` is replaced in
every test that sends.  The point of the module under test is that it NEVER
takes a run down, so most of these are failure tests: no config, bad JSON, a
refusing API, a dead socket.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import notify  # noqa: E402


def _cfg(**overrides: Any) -> notify.TelegramConfig:
    base: Dict[str, Any] = {
        "bot_token": "123:AA",
        "chat_id": "42",
        "source": "(test)",
        "reason": "",
    }
    base.update(overrides)
    return notify.TelegramConfig(**base)


class _Response:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_Response":
        return self

    def __exit__(self, *exc: Any) -> bool:
        return False


def _capture(monkeypatch, body: bytes = b'{"ok": true}') -> List[Dict[str, Any]]:
    """Replace urlopen; return the list that collects each POSTed payload."""
    sent: List[Dict[str, Any]] = []

    def fake_urlopen(request, timeout=None):  # noqa: ANN001
        sent.append(
            {
                "url": request.full_url,
                "payload": json.loads(request.data.decode("utf-8")),
                "timeout": timeout,
            }
        )
        return _Response(body)

    monkeypatch.setattr(notify.urllib.request, "urlopen", fake_urlopen)
    return sent


# ── config ───────────────────────────────────────────────────────────


def test_missing_config_is_not_configured_and_says_why(tmp_path):
    cfg = notify.load_config(tmp_path / "nope.json")
    assert not cfg.configured
    assert "does not exist" in cfg.reason


def test_config_file_is_read(tmp_path):
    path = tmp_path / "telegram.json"
    path.write_text(
        json.dumps({"bot_token": "123:AA", "chat_id": 42}), encoding="utf-8"
    )
    cfg = notify.load_config(path)
    assert cfg.configured
    # chat_id survives being written as a JSON number — Telegram ids routinely
    # are, and a stringly-typed API would otherwise 400 on it.
    assert cfg.chat_id == "42"
    assert cfg.events == notify.DEFAULT_EVENTS


def test_malformed_config_is_reported_not_swallowed(tmp_path):
    path = tmp_path / "telegram.json"
    path.write_text("{not json", encoding="utf-8")
    cfg = notify.load_config(path)
    assert not cfg.configured
    assert "unreadable" in cfg.reason


def test_env_overrides_file(tmp_path, monkeypatch):
    path = tmp_path / "telegram.json"
    path.write_text(json.dumps({"bot_token": "file", "chat_id": "1"}), encoding="utf-8")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "env")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "2")
    cfg = notify.load_config(path)
    assert (cfg.bot_token, cfg.chat_id) == ("env", "2")


def test_enabled_false_is_a_master_switch(tmp_path):
    path = tmp_path / "telegram.json"
    path.write_text(
        json.dumps({"bot_token": "t", "chat_id": "c", "enabled": False}),
        encoding="utf-8",
    )
    cfg = notify.load_config(path)
    assert not cfg.configured
    assert "enabled" in cfg.reason


def test_node_enter_is_off_by_default_and_opt_in(tmp_path):
    assert notify.EVENT_NODE_ENTER not in notify.DEFAULT_EVENTS
    path = tmp_path / "telegram.json"
    path.write_text(
        json.dumps({"bot_token": "t", "chat_id": "c", "events": ["all"]}),
        encoding="utf-8",
    )
    assert notify.load_config(path).wants(notify.EVENT_NODE_ENTER)


# ── sending ──────────────────────────────────────────────────────────


def test_send_posts_to_the_bot_api(monkeypatch):
    sent = _capture(monkeypatch)
    assert notify.send_message("hello", _cfg()).sent
    assert sent[0]["url"] == "https://api.telegram.org/bot123:AA/sendMessage"
    assert sent[0]["payload"]["chat_id"] == "42"
    assert sent[0]["payload"]["text"] == "hello"
    # No parse_mode: the payloads are agent output and file paths, and escaping
    # them is a bug factory.  Asserted so nobody "improves" it into MarkdownV2.
    assert "parse_mode" not in sent[0]["payload"]


def test_api_refusal_is_a_result_not_an_exception(monkeypatch):
    _capture(monkeypatch, b'{"ok": false, "description": "chat not found"}')
    result = notify.send_message("hi", _cfg())
    assert not result.sent
    assert "chat not found" in result.reason


def test_network_failure_is_a_result_not_an_exception(monkeypatch):
    def boom(request, timeout=None):  # noqa: ANN001
        raise OSError("no route to host")

    monkeypatch.setattr(notify.urllib.request, "urlopen", boom)
    result = notify.send_message("hi", _cfg())
    assert not result.sent
    assert "no route to host" in result.reason


def test_unconfigured_send_is_skipped_never_attempted(monkeypatch):
    sent = _capture(monkeypatch)
    result = notify.notify(notify.EVENT_HUMAN_REQUIRED, "t", cfg=_cfg(bot_token=""))
    assert (result.sent, result.skipped) == (False, True)
    assert sent == []


def test_event_outside_the_allowlist_is_skipped(monkeypatch):
    sent = _capture(monkeypatch)
    cfg = _cfg(events=frozenset({notify.EVENT_HUMAN_REQUIRED}))
    assert notify.notify(notify.EVENT_RUN_START, "t", cfg=cfg).skipped
    assert sent == []
    assert notify.notify(notify.EVENT_HUMAN_REQUIRED, "t", cfg=cfg).sent


def test_long_message_is_truncated_to_fit_telegram(monkeypatch):
    sent = _capture(monkeypatch)
    notify.notify(notify.EVENT_MANUAL, "t", "x" * 20000, cfg=_cfg())
    text = sent[0]["payload"]["text"]
    assert len(text) <= notify.MAX_MESSAGE_CHARS + 20
    assert text.endswith("…(truncated)")


def test_message_carries_event_run_and_fields():
    text = notify.format_message(
        notify.EVENT_QUOTA_BLOCKED,
        "codex 撞牆",
        "body",
        fields={"where": "developer", "empty": "", "none": None},
        run_id="r1",
    )
    assert "[quota_blocked] codex 撞牆" in text
    assert "run: r1" in text
    assert "where: developer" in text
    # Empty fields are dropped rather than rendered as "none: None" noise.
    assert "empty:" not in text and "none:" not in text


# ── the orchestrator's handle ────────────────────────────────────────


class _Facts:
    def __init__(self) -> None:
        self.events: List[str] = []

    def record(self, event: str, **fields: Any) -> None:
        self.events.append(event)


def test_notifier_dedups_across_processes(monkeypatch, tmp_path):
    sent = _capture(monkeypatch)
    first = notify.Notifier(run_id="r1", run_dir=tmp_path, cfg=_cfg())
    assert first.send(notify.EVENT_HUMAN_REQUIRED, "stop", dedup_key="k").sent

    # A resume is a NEW process, so the guard has to live on disk: this is the
    # case that would otherwise re-send an escalation on every --resume.
    second = notify.Notifier(run_id="r1", run_dir=tmp_path, cfg=_cfg())
    again = second.send(notify.EVENT_HUMAN_REQUIRED, "stop", dedup_key="k")
    assert (again.sent, again.skipped) == (False, True)
    assert len(sent) == 1


def test_notifier_without_dedup_key_sends_every_time(monkeypatch, tmp_path):
    sent = _capture(monkeypatch)
    n = notify.Notifier(run_id="r1", run_dir=tmp_path, cfg=_cfg())
    n.send(notify.EVENT_NODE_ENTER, "a")
    n.send(notify.EVENT_NODE_ENTER, "a")
    # node_enter is not in the default allowlist, so this also proves the
    # handle honours the filter rather than the event name.
    assert sent == []
    n2 = notify.Notifier(run_id="r1", run_dir=tmp_path, cfg=_cfg(events=frozenset({notify.EVENT_NODE_ENTER})))
    n2.send(notify.EVENT_NODE_ENTER, "a")
    n2.send(notify.EVENT_NODE_ENTER, "a")
    assert len(sent) == 2


def test_notifier_records_facts_for_attempts_only(monkeypatch, tmp_path):
    _capture(monkeypatch, b'{"ok": false, "description": "nope"}')
    facts = _Facts()
    n = notify.Notifier(run_id="r1", run_dir=tmp_path, facts=facts, cfg=_cfg())
    n.send(notify.EVENT_RUN_START, "go")
    assert facts.events == ["telegram_failed"]

    # A filtered event is normal operation, not an observation worth a line —
    # otherwise an unconfigured checkout writes a fact per node, forever.
    quiet = notify.Notifier(run_id="r1", run_dir=tmp_path, facts=facts, cfg=_cfg(bot_token=""))
    quiet.send(notify.EVENT_RUN_START, "go")
    assert facts.events == ["telegram_failed"]


def test_facts_failure_never_propagates(monkeypatch, tmp_path):
    _capture(monkeypatch)

    class _Broken:
        def record(self, *a: Any, **k: Any) -> None:
            raise RuntimeError("log is on fire")

    n = notify.Notifier(run_id="r1", run_dir=tmp_path, facts=_Broken(), cfg=_cfg())
    assert n.send(notify.EVENT_RUN_START, "go").sent


@pytest.mark.asyncio
async def test_asend_runs_off_the_event_loop(monkeypatch, tmp_path):
    sent = _capture(monkeypatch)
    n = notify.Notifier(run_id="r1", run_dir=tmp_path, cfg=_cfg())
    assert (await n.asend(notify.EVENT_RUN_START, "go")).sent
    assert len(sent) == 1


# ── the CLI agents use ───────────────────────────────────────────────


def test_cli_send_succeeds(monkeypatch, tmp_path, capsys):
    sent = _capture(monkeypatch)
    path = tmp_path / "telegram.json"
    path.write_text(json.dumps({"bot_token": "t", "chat_id": "c"}), encoding="utf-8")
    code = notify.main(
        ["--config", str(path), "send", "--title", "universe 被動到", "--text", "細節"]
    )
    assert code == 0
    assert "universe 被動到" in sent[0]["payload"]["text"]


def test_cli_send_without_config_exits_zero(monkeypatch, tmp_path, capsys):
    sent = _capture(monkeypatch)
    # An agent must never get stuck retrying a notification because nobody set
    # up a bot, so "not configured" is a SKIP, not a failure.
    code = notify.main(["--config", str(tmp_path / "nope.json"), "send", "--title", "x"])
    assert code == 0
    assert sent == []
    assert "SKIPPED" in capsys.readouterr().err


def test_cli_send_failure_exits_nonzero(monkeypatch, tmp_path):
    _capture(monkeypatch, b'{"ok": false, "description": "bad token"}')
    path = tmp_path / "telegram.json"
    path.write_text(json.dumps({"bot_token": "t", "chat_id": "c"}), encoding="utf-8")
    assert notify.main(["--config", str(path), "send", "--title", "x"]) == 1


def test_cli_check_reports_status_without_sending(monkeypatch, tmp_path, capsys):
    sent = _capture(monkeypatch)
    assert notify.main(["--config", str(tmp_path / "nope.json"), "check"]) == 1
    assert sent == []
    assert "configured    : False" in capsys.readouterr().out


def test_cli_rejects_an_unknown_event(tmp_path):
    with pytest.raises(SystemExit):
        notify.main(["send", "--title", "x", "--event", "made_up"])


# ── the wiring into graph.py ─────────────────────────────────────────
#
# These do not exercise routing (test_graph.py owns that); they assert only
# that the notifier is reached from the places a human cares about, and that a
# broken notifier cannot take a node down.


def _workflow(tmp_path, cfg_override=None, **cfg_kwargs):
    import graph
    from config import WorkflowConfig

    wf = graph.Workflow(
        session=object(),
        cfg=WorkflowConfig(task="t", run_id="test-notify", **cfg_kwargs),
        facts=_Facts(),
    )
    wf.notifier = notify.Notifier(
        run_id="test-notify", run_dir=tmp_path, cfg=cfg_override or _cfg()
    )
    return wf


@pytest.mark.asyncio
async def test_escalation_notifies_before_it_blocks(monkeypatch, tmp_path):
    import graph

    sent = _capture(monkeypatch)
    # interrupt() suspends the graph and never returns until a human resumes,
    # so a notification fired after it would never be sent at all.
    monkeypatch.setattr(graph, "interrupt", lambda payload: {"next": "planning"})
    wf = _workflow(tmp_path)
    await wf.escalate_node(
        {
            "run_id": "test-notify",
            "task": "做一件事",
            "last_outcome": "NEEDS_HUMAN_DECISION",
            "escalation": {"reason": "deterministic gate"},
            "gate_hits": ["universe/*.json touched"],
        }
    )
    text = sent[0]["payload"]["text"]
    assert "[human_required]" in text
    assert "universe/*.json touched" in text
    assert "--resume" in text


@pytest.mark.asyncio
async def test_a_quota_block_is_its_own_message(monkeypatch, tmp_path):
    sent = _capture(monkeypatch)
    wf = _workflow(tmp_path)
    await wf._notify_quota("developer/IMPLEMENTATION", "limit resets at 3pm", key="k")
    text = sent[0]["payload"]["text"]
    assert "[quota_blocked]" in text
    assert "resets at 3pm" in text


@pytest.mark.asyncio
async def test_node_wrapping_is_free_when_node_enter_is_off(tmp_path):
    import graph

    wf = _workflow(tmp_path)  # default events: no node_enter
    node = wf.triage_node
    assert graph._announced(wf, "triage", node) is node

    loud = _workflow(tmp_path, cfg_override=_cfg(events=frozenset({notify.EVENT_NODE_ENTER})))
    loud_node = loud.triage_node
    assert graph._announced(loud, "triage", loud_node) is not loud_node


@pytest.mark.asyncio
async def test_a_dead_notifier_cannot_take_a_node_down(monkeypatch, tmp_path):
    import graph

    def boom(request, timeout=None):  # noqa: ANN001
        raise OSError("network is down")

    monkeypatch.setattr(notify.urllib.request, "urlopen", boom)
    monkeypatch.setattr(graph, "interrupt", lambda payload: {"next": "planning"})
    wf = _workflow(tmp_path)
    result = await wf.escalate_node({"run_id": "r", "task": "t", "escalation": {}})
    assert result["human_decision"] == {"next": "planning"}

