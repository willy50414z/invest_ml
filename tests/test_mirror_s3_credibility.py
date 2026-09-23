"""Network-free tests for the S-3 registry credibility mirror."""

from __future__ import annotations

from typing import Any

import pytest

from invest_ml.train import mirror_s3_credibility as mirror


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
        rowcounts: tuple[int, int] = (1, 1),
    ) -> None:
        self.metrics = metrics or {
            "provenance": {"model_sha256": mirror.s3.MODEL_SHA256}
        }
        self.rowcounts = list(rowcounts)
        self.executed: list[tuple[str, Any]] = []
        self.committed = False
        self.rolled_back = False
        self.closed = False

    def execute(self, sql: str, params: Any = None) -> _Cursor:
        self.executed.append((sql, params))
        normalized = " ".join(sql.split()).upper()
        if normalized.startswith("SELECT CANDIDATE_ID, P_VALUE"):
            return _Cursor(
                (
                    mirror.s3.SIGNAL_ID,
                    mirror.EXPECTED_P_VALUE,
                    True,
                    self.metrics,
                )
            )
        if normalized.startswith("UPDATE TEST_BATCHES"):
            return _Cursor(rowcount=self.rowcounts.pop(0))
        if normalized.startswith("UPDATE TEST_RESULTS"):
            return _Cursor(rowcount=self.rowcounts.pop(0))
        raise AssertionError(f"unexpected SQL: {sql}")

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True

    def close(self) -> None:
        self.closed = True


def _batch(*, mirrored: bool = False, **overrides: Any) -> dict[str, Any]:
    credibility = mirror.s3.credibility_patch() if mirrored else None
    batch = {
        "batch_id": mirror.s3.BATCH_ID,
        "research_line": mirror.RESEARCH_LINE,
        "family_kind": "external_signal",
        "verdict": "pass",
        "family_size": 1,
        "spec_json": {
            "signal_id": mirror.s3.SIGNAL_ID,
            "provenance": {"model_sha256": mirror.s3.MODEL_SHA256},
            **({"credibility": credibility} if credibility else {}),
        },
        "decision_reasons": [mirror.DECISION_REASON] if mirrored else [],
    }
    batch.update(overrides)
    return batch


def _patch_inputs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        mirror,
        "_load_inputs",
        lambda **kwargs: mirror.s3.mirror_payload(),
    )


def _patch_registry(
    monkeypatch: pytest.MonkeyPatch,
    *,
    conn: _Conn | None = None,
    batch: dict[str, Any] | None = None,
    result_count: int = 1,
) -> _Conn:
    fake = conn or _Conn()
    monkeypatch.setattr(mirror.registry_db, "load_registry_db_config", lambda: object())
    monkeypatch.setattr(mirror.registry_db, "connect", lambda cfg=None: fake)
    monkeypatch.setattr(
        mirror.registry_db,
        "fetch_batch",
        lambda conn, batch_id: _batch() if batch is None else batch,
    )
    monkeypatch.setattr(
        mirror.registry_db, "count_results", lambda conn, batch_id: result_count
    )
    return fake


def _updates(conn: _Conn) -> list[tuple[str, Any]]:
    return [
        (sql, params)
        for sql, params in conn.executed
        if " ".join(sql.split()).upper().startswith("UPDATE")
    ]


def test_no_registry_url_fails_without_connecting(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _patch_inputs(monkeypatch)
    monkeypatch.setattr(mirror.registry_db, "load_registry_db_config", lambda: None)

    assert mirror.run() != 0
    assert "REGISTRY_DB_URL" in capsys.readouterr().err


def test_dry_run_validates_without_writes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _patch_inputs(monkeypatch)
    conn = _patch_registry(monkeypatch)

    assert mirror.run() == 0

    captured = capsys.readouterr()
    assert "DRY RUN" in captured.out
    assert "statistical fields: unchanged" in captured.out
    assert "would update: test_batches=1, test_results=1" in captured.out
    assert not _updates(conn)
    assert conn.rolled_back is True
    assert conn.committed is False
    assert conn.closed is True


def test_apply_requires_backup_path(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _patch_inputs(monkeypatch)

    assert mirror.run(apply=True) != 0
    assert "--backup-path" in capsys.readouterr().err


def test_mismatched_model_hash_fails_closed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _patch_inputs(monkeypatch)
    batch = _batch()
    batch["spec_json"]["provenance"]["model_sha256"] = "wrong"
    conn = _patch_registry(monkeypatch, batch=batch)

    assert mirror.run() != 0
    assert "model_sha256" in capsys.readouterr().err
    assert not _updates(conn)
    assert conn.rolled_back is True


def test_apply_backs_up_and_updates_both_rows(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _patch_inputs(monkeypatch)
    conn = _patch_registry(monkeypatch)
    backup = tmp_path / "before.json"

    assert mirror.run(apply=True, backup_path=backup) == 0

    assert backup.is_file()
    assert "invest_ml.s3_registry_backup/v1" in backup.read_text(encoding="utf-8")
    updates = _updates(conn)
    assert len(updates) == 2
    assert all(params["batch_id"] == mirror.s3.BATCH_ID for _, params in updates)
    assert conn.committed is True
    assert conn.rolled_back is False
    assert "APPLIED" in capsys.readouterr().out


def test_partial_update_rolls_back(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _patch_inputs(monkeypatch)
    conn = _patch_registry(monkeypatch, conn=_Conn(rowcounts=(1, 0)))

    assert mirror.run(apply=True, backup_path=tmp_path / "before.json") != 0

    assert "test_results update affected 0 rows" in capsys.readouterr().err
    assert conn.rolled_back is True
    assert conn.committed is False


def test_existing_exact_mirror_is_idempotent(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _patch_inputs(monkeypatch)
    metrics = {
        "provenance": {"model_sha256": mirror.s3.MODEL_SHA256},
        "credibility": mirror.s3.credibility_patch(),
    }
    conn = _patch_registry(
        monkeypatch,
        conn=_Conn(metrics=metrics),
        batch=_batch(mirrored=True),
    )

    assert mirror.run() == 0

    assert "NO-OP" in capsys.readouterr().out
    assert not _updates(conn)
    assert conn.rolled_back is True


@pytest.mark.parametrize("result_count", [0, 2])
def test_unexpected_result_count_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    result_count: int,
) -> None:
    _patch_inputs(monkeypatch)
    conn = _patch_registry(monkeypatch, result_count=result_count)

    assert mirror.run() != 0
    assert "test_results rows; expected 1" in capsys.readouterr().err
    assert not _updates(conn)
