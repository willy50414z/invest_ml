"""Network-free tests for the v3 registry provenance repair script."""

from __future__ import annotations

from typing import Any

import pytest

from invest_ml.train import repair_v3_provenance as repair


class _Cursor:
    def __init__(self, row: tuple[Any, ...] | None = None, rowcount: int = -1) -> None:
        self._row = row
        self.rowcount = rowcount

    def fetchone(self) -> tuple[Any, ...] | None:
        return self._row


class _Conn:
    def __init__(
        self,
        *,
        metrics: dict[str, Any] | None = None,
        update_rowcounts: tuple[int, int] = (1, 1),
    ) -> None:
        self.metrics = metrics or {"provenance": {"model_sha256": repair.MODEL_SHA256}}
        self.update_rowcounts = list(update_rowcounts)
        self.executed: list[tuple[str, Any]] = []
        self.committed = False
        self.rolled_back = False
        self.closed = False

    def execute(self, sql: str, params: Any = None) -> _Cursor:
        self.executed.append((sql, params))
        normalized = " ".join(sql.split()).upper()
        if normalized.startswith("SELECT CANDIDATE_ID, METRICS"):
            return _Cursor((repair.SIGNAL_ID, self.metrics))
        if normalized.startswith("UPDATE TEST_BATCHES"):
            return _Cursor(rowcount=self.update_rowcounts.pop(0))
        if normalized.startswith("UPDATE TEST_RESULTS"):
            return _Cursor(rowcount=self.update_rowcounts.pop(0))
        raise AssertionError(f"unexpected SQL: {sql}")

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True

    def close(self) -> None:
        self.closed = True


def _batch(**overrides: Any) -> dict[str, Any]:
    batch = {
        "batch_id": repair.BATCH_ID,
        "family_kind": "external_signal",
        "research_line": repair.RESEARCH_LINE,
        "spec_json": {
            "signal_id": repair.SIGNAL_ID,
            "provenance": {"model_sha256": repair.MODEL_SHA256},
        },
        "decision_reasons": [],
    }
    batch.update(overrides)
    return batch


def _patch_registry(
    monkeypatch: pytest.MonkeyPatch,
    *,
    conn: _Conn | None = None,
    batch: dict[str, Any] | None = None,
    result_count: int = 1,
) -> _Conn:
    fake_conn = conn or _Conn()
    monkeypatch.setattr(repair.registry_db, "load_registry_db_config", lambda: object())
    monkeypatch.setattr(repair.registry_db, "connect", lambda cfg=None: fake_conn)
    monkeypatch.setattr(repair.registry_db, "apply_migrations", lambda conn: [])
    monkeypatch.setattr(
        repair.registry_db,
        "fetch_batch",
        lambda conn, batch_id: _batch() if batch is None else batch,
    )
    monkeypatch.setattr(
        repair.registry_db, "count_results", lambda conn, batch_id: result_count
    )
    return fake_conn


def test_no_registry_url_fails_without_connecting(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(repair.registry_db, "load_registry_db_config", lambda: None)

    def fail_connect(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("connect must not be called without REGISTRY_DB_URL")

    monkeypatch.setattr(repair.registry_db, "connect", fail_connect)

    assert repair.run(apply=False) != 0
    captured = capsys.readouterr()
    assert "REGISTRY_DB_URL" in captured.err


def test_missing_batch_fails_before_update(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    conn = _patch_registry(monkeypatch, batch=None)
    monkeypatch.setattr(repair.registry_db, "fetch_batch", lambda conn, batch_id: None)

    assert repair.run(apply=False) != 0
    captured = capsys.readouterr()
    assert "target batch not found" in captured.err
    assert not _update_sqls(conn)
    assert conn.rolled_back is True


def test_mismatched_batch_fails_closed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    conn = _patch_registry(
        monkeypatch,
        batch=_batch(family_kind="candidate"),
    )

    assert repair.run(apply=False) != 0
    captured = capsys.readouterr()
    assert "family_kind='external_signal'" in captured.err
    assert not _update_sqls(conn)
    assert conn.rolled_back is True


@pytest.mark.parametrize("result_count", [0, 2])
def test_unexpected_result_count_fails_before_update(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    result_count: int,
) -> None:
    conn = _patch_registry(monkeypatch, result_count=result_count)

    assert repair.run(apply=False) != 0
    captured = capsys.readouterr()
    assert "test_results rows; expected 1" in captured.err
    assert not _update_sqls(conn)
    assert conn.rolled_back is True


def test_dry_run_prints_payload_without_update(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    conn = _patch_registry(monkeypatch)

    assert repair.run(apply=False) == 0
    captured = capsys.readouterr()
    assert "DRY RUN" in captured.out
    assert "provenance_status" in captured.out
    assert "bit_identical_replay_available" in captured.out
    assert "model_sha256" in captured.out
    assert "jsonb_set" in captured.out
    assert not _update_sqls(conn)
    assert conn.rolled_back is True
    assert conn.committed is False
    assert conn.closed is True


def test_dry_run_does_not_apply_migrations(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    conn = _patch_registry(monkeypatch)

    def fail_migration(conn: _Conn) -> None:
        raise AssertionError("dry-run must not apply migrations")

    monkeypatch.setattr(repair.registry_db, "apply_migrations", fail_migration)

    assert repair.run(apply=False) == 0
    captured = capsys.readouterr()
    assert "DRY RUN" in captured.out
    assert conn.rolled_back is True
    assert conn.closed is True


def test_dry_run_reports_schema_migration_need_without_migrating(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class UndefinedTable(Exception):
        sqlstate = "42P01"

    conn = _patch_registry(monkeypatch)

    def fail_migration(conn: _Conn) -> None:
        raise AssertionError("dry-run must not apply migrations")

    def fail_fetch(conn: _Conn, batch_id: str) -> dict[str, Any] | None:
        raise UndefinedTable("relation test_batches does not exist")

    monkeypatch.setattr(repair.registry_db, "apply_migrations", fail_migration)
    monkeypatch.setattr(repair.registry_db, "fetch_batch", fail_fetch)

    assert repair.run(apply=False) != 0
    captured = capsys.readouterr()
    assert "schema needs migration" in captured.err
    assert "--apply" in captured.err
    assert "test_batches" in captured.err
    assert conn.rolled_back is True
    assert conn.closed is True


def test_apply_updates_both_rows_in_one_transaction(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    conn = _patch_registry(monkeypatch)

    assert repair.run(apply=True) == 0
    captured = capsys.readouterr()
    updates = _update_sqls(conn)
    assert len(updates) == 2
    assert all("jsonb_set" in sql for sql, _ in updates)
    assert all("COALESCE" in sql for sql, _ in updates)
    assert all(params["batch_id"] == repair.BATCH_ID for _, params in updates)
    assert all(type(params["new_provenance"]).__name__ == "Jsonb"
               for _, params in updates)
    assert "rowcount=1" in captured.out
    assert conn.committed is True
    assert conn.rolled_back is False
    assert conn.closed is True


def test_apply_rolls_back_on_partial_rowcount(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    conn = _patch_registry(monkeypatch, conn=_Conn(update_rowcounts=(1, 0)))

    assert repair.run(apply=True) != 0
    captured = capsys.readouterr()
    assert "test_results update affected 0 rows" in captured.err
    assert conn.rolled_back is True
    assert conn.committed is False
    assert conn.closed is True


def test_reason_needed_is_idempotent() -> None:
    assert repair._reason_needed(["already there"], "already there") is False
    assert repair._reason_needed([], "new") is True


def test_merged_provenance_preserves_existing_model_sha() -> None:
    merged = repair._merged_provenance({"model_sha256": repair.MODEL_SHA256})
    assert merged["model_sha256"] == repair.MODEL_SHA256
    assert merged["artifact_available"] is False
    assert merged["signal_sequence_available"] is False


def _update_sqls(conn: _Conn) -> list[tuple[str, Any]]:
    return [
        (sql, params)
        for sql, params in conn.executed
        if " ".join(sql.split()).upper().startswith("UPDATE")
    ]
