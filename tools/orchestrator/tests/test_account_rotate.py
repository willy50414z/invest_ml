"""Per-terminal isolated account assignment — the pool/cursor logic.

Scope: the pure, file-based decisions (:func:`next_account`,
:func:`account_has_login`) — no live tmux/CAO here, per the OpenSpec task
that asked for this file (``openspec/changes/per-terminal-account-isolation/
tasks.md`` 5.1): "quit/重啟/press() 這段需要真實 tmux/CAO，單元測試用 mock 或
fake session 覆蓋判斷邏輯本身，不要求跑真實 provider process." The
quit/restart flow itself is tested separately once it exists.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import account_rotate as ar  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ar, "ACCOUNTS_FILE", tmp_path / "accounts.json")
    monkeypatch.setattr(ar, "CONFIG_PATH", tmp_path / "account_rotation.json")


def _write_accounts(tmp_path: Path, profiles: list[dict]) -> None:
    ar.ACCOUNTS_FILE.write_text(
        json.dumps({"profiles": profiles}, ensure_ascii=False), encoding="utf-8"
    )


def test_next_account_cycles_through_the_pool_in_file_order(tmp_path: Path) -> None:
    _write_accounts(
        tmp_path,
        [
            {"name": "codex-a", "tool": "codex", "dir": "/a"},
            {"name": "codex-b", "tool": "codex", "dir": "/b"},
        ],
    )
    picked = [ar.next_account("codex")["name"] for _ in range(4)]
    assert picked == ["codex-a", "codex-b", "codex-a", "codex-b"]


def test_next_account_persists_cursor_across_calls(tmp_path: Path) -> None:
    _write_accounts(
        tmp_path,
        [
            {"name": "codex-a", "tool": "codex", "dir": "/a"},
            {"name": "codex-b", "tool": "codex", "dir": "/b"},
        ],
    )
    ar.next_account("codex")
    state = json.loads(ar.CONFIG_PATH.read_text(encoding="utf-8"))
    assert state["codex"]["cursor"] == 1
    assert ar.next_account("codex")["name"] == "codex-b"
    state = json.loads(ar.CONFIG_PATH.read_text(encoding="utf-8"))
    assert state["codex"]["cursor"] == 0


def test_next_account_ignores_other_tools_and_malformed_profiles(tmp_path: Path) -> None:
    _write_accounts(
        tmp_path,
        [
            {"name": "claude-a", "tool": "claude", "dir": "/c"},
            {"tool": "codex", "dir": "/missing-name"},
            {"name": "codex-only", "tool": "codex"},  # missing dir
            "not-a-dict",
            {"name": "codex-a", "tool": "codex", "dir": "/a"},
        ],
    )
    assert ar.next_account("codex")["name"] == "codex-a"


def test_next_account_raises_when_pool_is_empty(tmp_path: Path) -> None:
    _write_accounts(tmp_path, [{"name": "claude-a", "tool": "claude", "dir": "/c"}])
    with pytest.raises(ar.NoAccountAvailable, match="codex"):
        ar.next_account("codex")


def test_next_account_recovers_from_a_stale_out_of_range_cursor(tmp_path: Path) -> None:
    """A pool that shrank since the cursor was last saved must not raise or hang."""
    _write_accounts(tmp_path, [{"name": "codex-a", "tool": "codex", "dir": "/a"}])
    ar.CONFIG_PATH.write_text(
        json.dumps({"codex": {"cursor": 99, "accounts": []}}), encoding="utf-8"
    )
    assert ar.next_account("codex")["name"] == "codex-a"


def test_next_account_rejects_a_negative_cursor(tmp_path: Path) -> None:
    _write_accounts(tmp_path, [{"name": "codex-a", "tool": "codex", "dir": "/a"}])
    ar.CONFIG_PATH.write_text(
        json.dumps({"codex": {"cursor": -3, "accounts": []}}), encoding="utf-8"
    )
    assert ar.next_account("codex")["name"] == "codex-a"


def test_next_account_resyncs_a_pool_that_grew_since_last_save(tmp_path: Path) -> None:
    """The persisted `accounts` snapshot is not the source of truth — accounts.json is.

    A 2-account pool advanced to cursor=1 (pointing at codex-b); accounts.json
    then grows to 3. The NEXT call must resolve against the current 3-account
    pool, not the 2-account snapshot saved last time — proven by the snapshot
    written back afterwards matching the grown pool, not the stale one.
    """
    _write_accounts(
        tmp_path,
        [
            {"name": "codex-a", "tool": "codex", "dir": "/a"},
            {"name": "codex-b", "tool": "codex", "dir": "/b"},
        ],
    )
    assert ar.next_account("codex")["name"] == "codex-a"  # cursor 0 -> 1
    _write_accounts(
        tmp_path,
        [
            {"name": "codex-a", "tool": "codex", "dir": "/a"},
            {"name": "codex-b", "tool": "codex", "dir": "/b"},
            {"name": "codex-c", "tool": "codex", "dir": "/c"},
        ],
    )
    assert ar.next_account("codex")["name"] == "codex-b"  # cursor 1 against the grown pool
    state = json.loads(ar.CONFIG_PATH.read_text(encoding="utf-8"))
    assert [a["name"] for a in state["codex"]["accounts"]] == [
        "codex-a",
        "codex-b",
        "codex-c",
    ]


def test_config_path_rejects_invalid_json(tmp_path: Path) -> None:
    _write_accounts(tmp_path, [{"name": "codex-a", "tool": "codex", "dir": "/a"}])
    ar.CONFIG_PATH.write_text("{not json", encoding="utf-8")
    with pytest.raises(RuntimeError, match="fail-closed"):
        ar.next_account("codex")


def test_account_has_login_true_when_credential_file_exists(tmp_path: Path) -> None:
    account_dir = tmp_path / "codex-a"
    account_dir.mkdir()
    (account_dir / "auth.json").write_text("{}", encoding="utf-8")
    assert ar.account_has_login("codex", str(account_dir)) is True


def test_account_has_login_false_when_credential_file_is_absent(tmp_path: Path) -> None:
    account_dir = tmp_path / "codex-b"
    account_dir.mkdir()
    assert ar.account_has_login("codex", str(account_dir)) is False


def test_account_has_login_checks_the_right_filename_per_tool(tmp_path: Path) -> None:
    account_dir = tmp_path / "claude-a"
    account_dir.mkdir()
    (account_dir / ".credentials.json").write_text("{}", encoding="utf-8")
    assert ar.account_has_login("claude", str(account_dir)) is True
    assert ar.account_has_login("codex", str(account_dir)) is False


def test_account_has_login_false_for_an_unknown_tool(tmp_path: Path) -> None:
    assert ar.account_has_login("deepseek", str(tmp_path)) is False


def test_provider_to_tool_and_quit_command_cover_the_two_shared_credential_providers() -> None:
    assert ar.PROVIDER_TO_TOOL == {"codex": "codex", "claude_code": "claude"}
    assert ar.QUIT_COMMAND == {"codex": "/quit", "claude_code": "/exit"}
