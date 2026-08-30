from __future__ import annotations

import io
import json
from contextlib import AbstractContextManager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from invest_ml.adjudicate.provenance import RepoState, sha256_file
from invest_ml.train import freeze_lending_zero_activity_audit as freeze
from invest_ml.train.lending_zero_activity import resolve_audit
from invest_ml.train.universe_input import FROZEN_UNIVERSE_FILE, UniverseSelection


def _universe() -> UniverseSelection:
    return UniverseSelection(
        members=["1111", "2222", "3333"],
        source="frozen",
        name="fixture",
        combined_sha256="c" * 64,
        path=str(FROZEN_UNIVERSE_FILE),
        verified=True,
        members_sha256="a" * 64,
    )


class _Context(AbstractContextManager[object]):
    def __init__(self, owner: "FakeConnection", kind: str) -> None:
        self.owner = owner
        self.kind = kind

    def __enter__(self) -> object:
        self.owner.log.append(f"{self.kind}:enter")
        if self.kind == "transaction":
            self.owner.transaction_entries += 1
        return self.owner.cursor_obj if self.kind == "cursor" else self.owner

    def __exit__(self, exc_type: object, exc: object, tb: object) -> bool:
        self.owner.log.append(f"{self.kind}:{'rollback' if exc else 'exit'}")
        return False


class FakeCursor:
    def __init__(self, owner: "FakeConnection", *, fail_at: int | None = None) -> None:
        self.owner = owner
        self.fail_at = fail_at
        self.result: list[tuple[object, ...]] = []

    def __enter__(self) -> "FakeCursor":
        self.owner.log.append("cursor:enter")
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> bool:
        self.owner.log.append(f"cursor:{'rollback' if exc else 'exit'}")
        return False

    def execute(self, sql: str, params: object = None) -> None:
        number = len(self.owner.execute_calls) + 1
        self.owner.execute_calls.append((sql, params))
        self.owner.log.append(f"execute:{number}")
        if self.fail_at == number:
            raise RuntimeError("query failed")
        if "current_setting" in sql:
            self.result = [("repeatable read", "on")]
        elif "count(*) FILTER" in sql:
            self.result = [(3, 0, 2, 1, 20, "2001-01-01", "2026-07-31")]
        elif "SELECT DISTINCT stock_id" in sql:
            self.result = [("1111",), ("2222",)]
        elif "GROUP BY stock_id" in sql and "unnest" not in sql:
            self.result = [("1111", 2), ("2222", 1)]
        elif "daily_prices_adj" in sql:
            self.result = [("3333", "2005-01-03", "2020-12-31", 100)]
        elif "unnest" in sql:
            self.result = [("3333", 0)]
        elif "holding_shares_per" in sql:
            self.result = [("holding_shares_per", "3333")]
        else:  # pragma: no cover - catches accidental SQL-shape drift loudly
            raise AssertionError(sql)

    def fetchone(self) -> tuple[object, ...]:
        return self.result[0]

    def fetchall(self) -> list[tuple[object, ...]]:
        return self.result


class FakeConnection:
    def __init__(self, *, fail_at: int | None = None) -> None:
        object.__setattr__(self, "log", [])
        object.__setattr__(self, "execute_calls", [])
        object.__setattr__(self, "transaction_entries", 0)
        object.__setattr__(self, "commit_calls", 0)
        object.__setattr__(self, "cursor_obj", FakeCursor(self, fail_at=fail_at))

    def __setattr__(self, name: str, value: object) -> None:
        if name in {"read_only", "isolation_level"}:
            self.log.append(f"set:{name}")
        object.__setattr__(self, name, value)

    def __enter__(self) -> "FakeConnection":
        self.log.append("connection:enter")
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> bool:
        self.log.append("connection:close")
        return False

    def transaction(self) -> _Context:
        return _Context(self, "transaction")

    def cursor(self) -> FakeCursor:
        return self.cursor_obj

    def commit(self) -> None:
        self.commit_calls += 1


def _evidence() -> freeze.LendingEvidence:
    return freeze.LendingEvidence(
        snapshot={
            "total_rows": 3,
            "zero_volume_rows": 0,
            "distinct_stock_id": 2,
            "volume_min": 1,
            "volume_max": 20,
            "min_date": "2001-01-01",
            "max_date": "2026-07-31",
        },
        db_symbols=frozenset({"1111", "2222"}),
        member_counts={"1111": 2, "2222": 1, "3333": 0},
        price_rows={"3333": ("2005-01-03", "2020-12-31", 100)},
        span_counts={"3333": 0},
        presence={
            "3333": {
                "holding_shares_per": True,
                "margin_short_sale_suspension": False,
                "trading_daily_report": False,
            }
        },
        isolation_level="repeatable read",
        read_only=True,
        statement_count=7,
    )


def _reconciliation() -> freeze.MaterializeReconciliation:
    return freeze.MaterializeReconciliation(
        gap_candidates=(),
        zero_activity_files_absent=("3333",),
        file_symbols=frozenset({"1111", "2222"}),
    )


def _payload() -> dict[str, object]:
    return freeze.build_payload(
        _evidence(),
        _reconciliation(),
        universe=_universe(),
        window=freeze.PANEL_WINDOW,
        generated_at="2026-08-30T00:00:00+00:00",
        provenance={"fixture": True},
    )


def test_read_evidence_uses_one_ordered_read_only_transaction() -> None:
    conn = FakeConnection()
    evidence = freeze.read_evidence(conn, _universe().members, repeatable_read="RR")

    first_execute = conn.log.index("execute:1")
    assert conn.log.index("set:read_only") < first_execute
    assert conn.log.index("set:isolation_level") < first_execute
    assert conn.transaction_entries == 1
    assert len(conn.execute_calls) == 7
    assert evidence.statement_count == len(conn.execute_calls)
    assert conn.commit_calls == 0
    assert evidence.member_counts == {"1111": 2, "2222": 1, "3333": 0}


def test_read_evidence_query_failure_rolls_back() -> None:
    conn = FakeConnection(fail_at=4)
    with pytest.raises(RuntimeError, match="query failed"):
        freeze.read_evidence(conn, _universe().members, repeatable_read="RR")
    assert conn.transaction_entries == 1
    assert "transaction:rollback" in conn.log
    assert conn.commit_calls == 0


def test_build_payload_is_accepted_by_existing_consumer(tmp_path: Path) -> None:
    target = tmp_path / "audit.json"
    freeze.publish(
        _payload(),
        target=target,
        universe=_universe(),
        window=freeze.PANEL_WINDOW,
        apply=True,
    )
    resolution = resolve_audit(
        universe=_universe(), window=freeze.PANEL_WINDOW, audit_path=target
    )
    assert resolution.ok is True
    assert resolution.symbols == frozenset({"3333"})


def test_publish_rejects_invalid_temp_without_replacing_target(tmp_path: Path) -> None:
    target = tmp_path / "audit.json"
    target.write_bytes(b"old artifact\n")
    payload = _payload()
    payload["symbol_count"] = 99
    with pytest.raises(freeze.AuditFreezeError, match="validation failed"):
        freeze.publish(
            payload,
            target=target,
            universe=_universe(),
            window=freeze.PANEL_WINDOW,
            apply=True,
        )
    assert target.read_bytes() == b"old artifact\n"
    assert list(tmp_path.glob(".*.tmp")) == []


def test_publish_replace_failure_preserves_target_and_cleans_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "audit.json"
    target.write_bytes(b"old artifact\n")

    def fail_replace(self: Path, destination: Path) -> None:
        raise OSError("replace failed")

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(OSError, match="replace failed"):
        freeze.publish(
            _payload(),
            target=target,
            universe=_universe(),
            window=freeze.PANEL_WINDOW,
            apply=True,
        )
    assert target.read_bytes() == b"old artifact\n"
    assert list(tmp_path.glob(".*.tmp")) == []


def test_publish_dry_run_validates_without_writing(tmp_path: Path) -> None:
    target = tmp_path / "audit.json"
    freeze.publish(
        _payload(),
        target=target,
        universe=_universe(),
        window=freeze.PANEL_WINDOW,
        apply=False,
    )
    assert not target.exists()
    assert list(tmp_path.glob(".*.tmp")) == []


def test_generate_apply_rejects_dirty_code_scope_before_connect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(freeze, "_git_status", lambda root, *scope: [" M invest_ml/x.py"])
    connected = False

    def factory() -> FakeConnection:
        nonlocal connected
        connected = True
        return FakeConnection()

    with pytest.raises(freeze.AuditFreezeError, match="requires clean"):
        freeze.generate(
            factory,
            dsn="postgresql://u:p@host/db",
            repeatable_read="RR",
            apply=True,
        )
    assert connected is False
    assert not (tmp_path / "audit.json").exists()


def test_generate_allows_dirty_files_outside_gate_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def status(root: Path, *scope: str) -> list[str]:
        return [] if scope else ["?? recommdation.md"]

    monkeypatch.setattr(freeze, "_git_status", status)
    monkeypatch.setattr(freeze, "reconcile_materialize", lambda *a, **k: _reconciliation())
    monkeypatch.setattr(
        freeze,
        "_provenance",
        lambda **kwargs: {
            "repo": {"dirty": True},
            "materialize_table_reconciliation": {
                "db_only": [],
                "file_only": [],
            },
        },
    )
    out = io.StringIO()
    target = tmp_path / "audit.json"
    freeze.generate(
        FakeConnection,
        dsn="postgresql://u:p@host/db",
        repeatable_read="RR",
        apply=True,
        universe=_universe(),
        materialize_root=tmp_path,
        target=target,
        generated_at="2026-08-30T00:00:00+00:00",
        out=out,
    )
    assert target.exists()
    assert "outside producer gate scope" in out.getvalue()
    assert json.loads(target.read_text(encoding="utf-8"))["provenance"]["repo"]["dirty"] is True


def test_provenance_records_code_hashes_and_redacts_credentials(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        freeze,
        "repo_state",
        lambda *args: RepoState("invest_ml", str(freeze.REPO_ROOT), "b" * 40, "main", True),
    )
    provenance = freeze._provenance(
        dsn="postgresql://user:secret@localhost:7500/invest_lab",
        universe=_universe(),
        materialize_root=tmp_path,
        gate_clean=True,
        evidence=_evidence(),
        reconciliation=_reconciliation(),
    )
    assert provenance["repo"]["dirty"] is True
    assert provenance["code_identity"]["gate_clean"] is True
    assert provenance["code_identity"]["tool_file_sha256"] == sha256_file(freeze.__file__)
    assert "user" not in json.dumps(provenance)
    assert "secret" not in json.dumps(provenance)


@pytest.mark.parametrize(
    ("evidence", "reconciliation", "message"),
    [
        (replace(_evidence(), snapshot={**_evidence().snapshot, "zero_volume_rows": 1}), _reconciliation(), "volume=0"),
        (_evidence(), replace(_reconciliation(), gap_candidates=("1111",)), "materialize gaps"),
        (replace(_evidence(), member_counts={"1111": 2, "3333": 0}), _reconciliation(), "partition"),
    ],
)
def test_build_payload_fails_closed_on_invalid_evidence(
    evidence: freeze.LendingEvidence,
    reconciliation: freeze.MaterializeReconciliation,
    message: str,
) -> None:
    with pytest.raises(freeze.AuditFreezeError, match=message):
        freeze.build_payload(
            evidence,
            reconciliation,
            universe=_universe(),
            window=freeze.PANEL_WINDOW,
            generated_at="2026-08-30T00:00:00+00:00",
            provenance={},
        )


def test_query_failure_does_not_touch_existing_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "audit.json"
    target.write_bytes(b"old\n")
    monkeypatch.setattr(freeze, "_git_status", lambda *args: [])
    with pytest.raises(RuntimeError, match="query failed"):
        freeze.generate(
            lambda: FakeConnection(fail_at=3),
            dsn="postgresql://u:p@host/db",
            repeatable_read="RR",
            apply=True,
            universe=_universe(),
            materialize_root=tmp_path,
            target=target,
        )
    assert target.read_bytes() == b"old\n"
    assert list(tmp_path.glob(".*.tmp")) == []


def test_main_requires_environment_before_loading_driver(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("REGISTRY_DB_URL", raising=False)
    monkeypatch.setattr(freeze, "_load_psycopg", lambda: pytest.fail("driver loaded"))
    assert freeze.main([]) == 2
    captured = capsys.readouterr()
    assert "REGISTRY_DB_URL" in captured.err
    assert "://" not in captured.err


def test_main_reports_missing_driver_without_dsn(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    password = "do-not-print-this"
    monkeypatch.setenv("REGISTRY_DB_URL", f"postgresql://user:{password}@host/db")

    def unavailable() -> object:
        raise freeze.AuditFreezeError("install invest-ml[booking]")

    monkeypatch.setattr(freeze, "_load_psycopg", unavailable)
    assert freeze.main([]) == 1
    captured = capsys.readouterr()
    assert "invest-ml[booking]" in captured.err
    assert password not in captured.err


def test_main_redacts_connection_failure(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    password = "do-not-print-this"
    dsn = f"postgresql://user:{password}@host/db"
    monkeypatch.setenv("REGISTRY_DB_URL", dsn)
    fake_driver = SimpleNamespace(
        IsolationLevel=SimpleNamespace(REPEATABLE_READ="RR"),
        connect=lambda value: (_ for _ in ()).throw(RuntimeError(f"cannot connect to {value}")),
    )
    monkeypatch.setattr(freeze, "_load_psycopg", lambda: fake_driver)
    monkeypatch.setattr(freeze, "_git_status", lambda *args: [])
    assert freeze.main([]) == 1
    captured = capsys.readouterr()
    assert password not in captured.err
    assert "postgresql://***@host/db" in captured.err
