"""Offline contract tests for the listing-master importer."""

from __future__ import annotations

import argparse
import copy
import io
import json
from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

from invest_ml.data import listing_master as lm


def _scope_hash(sources=("price",), globals_=("industry/x.feather",)) -> str:
    return lm._scope_sha256(sources, globals_)


def _corroboration(**updates):
    value = {
        "price_first": "2010-01-01",
        "price_last": "2010-01-31",
        "chip_last": "2010-02-01",
        "revenue_last": "2010-02-28",
        "chip_gap_days": 1,
        "revenue_gap_days": 28,
        "universe_data_tail": "2011-01-01",
        "universe_revenue_tail": "2011-01-31",
        "revenue_reaches_universe_tail": False,
        "universe_members_sha256": "a" * 64,
        "universe_combined_sha256": "b" * 64,
        "universe_artifact_sha256": "c" * 64,
        "manifest_sources": ["price"],
        "manifest_global_files": ["industry/x.feather"],
        "manifest_scope_sha256": _scope_hash(),
        "requires_t3_preflight": False,
    }
    value.update(updates)
    return value


def _breakpoint(symbol="1234", event_type="delisted", **updates):
    values = {
        "symbol": symbol,
        "event_type": event_type,
        "market": "unknown",
        "event_date": date(2010, 1, 31),
        "provenance": "price_breakpoint",
        "corroboration": _corroboration(),
    }
    values.update(updates)
    return lm.ListingEvent(**values)


def _exchange(symbol="1234", event_type="listed", **updates):
    values = {
        "symbol": symbol,
        "event_type": event_type,
        "market": "tse",
        "event_date": date(2000, 1, 1),
        "provenance": "exchange_listing_master",
        "source_file": "source.csv",
        "source_sha256": "d" * 64,
        "roc_raw": "089/01/01",
    }
    values.update(updates)
    return lm.ListingEvent(**values)


def _fingerprint(members=("1234",)):
    return lm.UniverseFingerprint(
        name="test",
        members=tuple(members),
        members_sha256="a" * 64,
        combined_sha256="b" * 64,
        artifact_sha256="c" * 64,
        manifest_sources=("price",),
        manifest_global_files=("industry/x.feather",),
        manifest_scope_sha256=_scope_hash(),
    )


def _plan(events=(), *, members=("1234",), parse_failure=0):
    stats = lm.SourceStats(
        source_file="source.csv",
        encoding="utf-8",
        sha256="d" * 64,
        rows=parse_failure,
        parse_failure_date=parse_failure,
    )
    return lm.ImportPlan(
        events=tuple(events),
        source_stats=(stats,),
        universe=_fingerprint(members),
        data_verified=True,
        universe_data_tail=date(2011, 1, 1),
        universe_revenue_tail=date(2011, 1, 31),
        holdout=(date(2018, 1, 1), date(2018, 12, 31)),
        run_id="test-run",
        generated_at=datetime(2019, 1, 1, tzinfo=timezone.utc),
        data_root="fixture",
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("096/10/20", date(2007, 10, 20)),
        ("95/05/10", date(2006, 5, 10)),
        ("099/11/15", date(2010, 11, 15)),
        ("101-06-07", date(2012, 6, 7)),
    ],
)
def test_parse_roc_date_accepts_normalised_forms(raw, expected):
    assert lm.parse_roc_date(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["", "abc", "115/13/01", "093/02/30", "099/11/15 x", "2010/11/15"],
)
def test_parse_roc_date_rejects_invalid(raw):
    assert lm.parse_roc_date(raw) is None


def test_decode_cp950_handles_extension_that_big5_rejects():
    raw = bytes.fromhex("f9da")
    assert lm.decode_bytes(raw, "cp950")
    with pytest.raises(UnicodeDecodeError):
        lm.decode_bytes(raw, "big5")


def test_decode_utf8_bom_strips_bom_from_header_keys(tmp_path):
    path = tmp_path / "上櫃.csv"
    path.write_bytes(
        "索引,股票代號,公司名稱,上櫃日期,每股面額\n1,1234,測試,95/05/10,10\n".encode(
            "utf-8-sig"
        )
    )
    events, stats = lm.read_listed_otc(path)
    assert stats.parsed == 1
    assert events[0].event_date == date(2006, 5, 10)


def test_read_delisted_tse_adapter_preserves_excel_wrapper(tmp_path):
    path = tmp_path / "下市.csv"
    path.write_bytes(
        ('"終止上市公司"\r\n"終止上市日期","公司名稱","上市編號",\r\n'
         '="099/11/15","測試","1234",\r\n').encode("cp950")
    )
    events, stats = lm.read_delisted_tse(path)
    assert stats.parsed == 1
    assert events[0].roc_raw == '="099/11/15"'
    assert events[0].event_date == date(2010, 11, 15)


def test_real_sources_keep_multi_lifecycle_symbol():
    events, stats = lm.read_exchange_sources()
    matches = [event for event in events if event.symbol == "1107" and event.event_type == "delisted"]
    assert [(event.event_date, event.market) for event in matches] == [
        (date(2007, 10, 20), "tse"),
        (date(2012, 6, 7), "otc"),
    ]
    assert sum(item.parsed for item in stats) == 2295
    assert sum(item.parse_failures for item in stats) == 0


def test_missing_column_raises_not_counted(tmp_path):
    path = tmp_path / "上櫃.csv"
    path.write_text("索引,股票代號\n1,1234\n", encoding="utf-8-sig")
    with pytest.raises(lm.DataValidationError, match="缺少必要欄位"):
        lm.read_listed_otc(path)


def test_third_provenance_value_is_rejected():
    with pytest.raises(ValueError, match="provenance"):
        _exchange(provenance="approximately_trusted").validate()


def test_exchange_null_source_hash_is_rejected():
    with pytest.raises(ValueError, match="source_sha256"):
        _exchange(source_sha256=None).validate()


@pytest.mark.parametrize("corroboration", [None, {}, {"chip_last": None}])
def test_breakpoint_without_complete_corroboration_is_rejected(corroboration):
    with pytest.raises(ValueError, match="corroboration"):
        _breakpoint(corroboration=corroboration).validate()


@pytest.mark.parametrize("key", [key for key, kind in lm.CORROBORATION_KEYS.items() if kind in {"date", "sha256"}])
def test_corroboration_rejects_json_null_for_every_string_key(key):
    value = _corroboration()
    value[key] = None
    with pytest.raises(ValueError, match=key):
        lm.validate_corroboration(value)


@pytest.mark.parametrize("key", ["chip_gap_days", "revenue_gap_days"])
def test_corroboration_rejects_float_gap(key):
    value = _corroboration()
    value[key] = 1.5
    with pytest.raises(ValueError, match=key):
        lm.validate_corroboration(value)


@pytest.mark.parametrize("key", ["manifest_sources", "manifest_global_files"])
def test_corroboration_rejects_empty_scope_element(key):
    value = _corroboration()
    value[key] = [""]
    with pytest.raises(ValueError, match=key):
        lm.validate_corroboration(value)


def test_corroboration_recomputes_scope_hash():
    value = _corroboration(manifest_sources=["chip"])
    with pytest.raises(ValueError, match="scope"):
        lm.validate_corroboration(value)


def test_frame_endpoints_rejects_empty_and_nat():
    with pytest.raises(lm.DataValidationError, match="empty"):
        lm.frame_endpoints(pd.DataFrame(), "revenue", "1234")
    frame = pd.DataFrame(index=pd.DatetimeIndex([pd.Timestamp("2010-01-01", tz="UTC"), pd.NaT]))
    with pytest.raises(lm.DataValidationError, match="NaT"):
        lm.frame_endpoints(frame, "revenue", "1234")


def test_revenue_tail_fails_closed_for_non_candidate_missing_member(monkeypatch):
    monkeypatch.setattr(lm, "read_exchange_sources", lambda source_dir: ([], []))
    monkeypatch.setattr(lm, "universe_fingerprint", lambda path: _fingerprint(("1111", "2222")))
    monkeypatch.setattr(lm, "verify_universe_data", lambda *args, **kwargs: {"combined_sha256": "b" * 64})

    def frame(symbol, **kwargs):
        return pd.DataFrame(index=pd.to_datetime(["2010-01-01", "2010-01-02"], utc=True))

    def revenue(symbol, **kwargs):
        if symbol == "2222":
            raise FileNotFoundError("missing")
        return frame(symbol)

    with pytest.raises(lm.DataValidationError, match="2222"):
        lm.build_import_plan(
            universe_file="ignored",
            price_loader=frame,
            chip_loader=frame,
            revenue_loader=revenue,
        )


def test_revenue_tail_fails_closed_for_non_candidate_empty_frame(monkeypatch):
    monkeypatch.setattr(lm, "read_exchange_sources", lambda source_dir: ([], []))
    monkeypatch.setattr(lm, "universe_fingerprint", lambda path: _fingerprint(("1111", "2222")))
    monkeypatch.setattr(lm, "verify_universe_data", lambda *args, **kwargs: {"combined_sha256": "b" * 64})

    def frame(symbol, **kwargs):
        return pd.DataFrame(index=pd.to_datetime(["2010-01-01", "2010-01-02"], utc=True))

    def revenue(symbol, **kwargs):
        return pd.DataFrame() if symbol == "2222" else frame(symbol)

    with pytest.raises(lm.DataValidationError, match="2222.*empty"):
        lm.build_import_plan(
            universe_file="ignored",
            price_loader=frame,
            chip_loader=frame,
            revenue_loader=revenue,
        )


def test_parse_holdout_window_rejects_malformed_and_reversed():
    with pytest.raises(ValueError):
        lm.parse_holdout_window(("not-a-date", "2018-12-31"))
    with pytest.raises(ValueError):
        lm.parse_holdout_window(("2018-12-31", "2018-01-01"))


def test_preflight_boundary_dates_are_inclusive():
    lo, hi = lm.parse_holdout_window(("2018-01-01", "2018-12-31"))
    assert lo <= date(2018, 1, 1) <= hi
    assert lo <= date(2018, 12, 31) <= hi
    assert not lo <= date(2017, 12, 31) <= hi
    assert not lo <= date(2019, 1, 1) <= hi


def test_detect_key_collisions_fails_loud():
    event = _exchange()
    with pytest.raises(lm.KeyCollisionError):
        lm.detect_key_collisions([event, event])


def test_reconcile_is_idempotent_and_note_is_semantic():
    event = _breakpoint(note="warning")
    plan = _plan([event])
    existing = {event.key: lm._semantic(event)}
    same = lm.reconcile(plan, existing)
    assert same.identical == (event.key,)
    changed = copy.deepcopy(existing)
    changed[event.key]["note"] = "old warning"
    assert lm.reconcile(plan, changed).changed == (event.key,)


def test_ddl_fail_closed_contract_for_nulls_floats_and_empty_arrays():
    ddl = "\n".join(lm.ddl_statements())
    assert '"source_sha256" IS NOT NULL' in ddl
    assert '"corroboration" IS NOT NULL' in ddl
    for key, kind in lm.CORROBORATION_KEYS.items():
        if kind in {"date", "sha256"}:
            assert f'jsonb_typeof("corroboration"->\'{key}\') = \'string\'' in ddl
    for key in ("chip_gap_days", "revenue_gap_days"):
        assert f'jsonb_typeof("corroboration"->\'{key}\') = \'number\'' in ddl
        assert f'("corroboration"->>\'{key}\') ~ \'^-?[0-9]+$\'' in ddl
    assert '@ == ""' in ddl


def test_ddl_only_targets_listing_master_and_comments_every_column():
    statements = lm.ddl_statements()
    joined = "\n".join(statements)
    assert '"listing_master"."listing_events"' in joined
    for forbidden in ('"public"', '"finmind"', '"research_registry"'):
        assert forbidden not in joined
    comment_statements = [statement for statement in statements if statement.startswith("COMMENT ON COLUMN")]
    assert len(comment_statements) == len(lm.COLUMN_COMMENTS) == 12
    for column in lm.COLUMN_COMMENTS:
        assert any(f'."{column}" IS ' in statement for statement in comment_statements)


class FakeCursor:
    def __init__(self, *, lock=True, version="120000", rows=()):
        self.lock = lock
        self.version = version
        self.rows = list(rows)
        self.statements = []
        self._fetch_kind = None

    def execute(self, statement, params=None):
        self.statements.append((statement, params))
        if "pg_try_advisory" in statement:
            self._fetch_kind = "lock"
        elif "server_version_num" in statement:
            self._fetch_kind = "version"
        elif statement.startswith("SELECT \"symbol\""):
            self._fetch_kind = "rows"

    def fetchone(self):
        if self._fetch_kind == "lock":
            return (self.lock,)
        if self._fetch_kind == "version":
            return (self.version,)
        raise AssertionError("unexpected fetchone")

    def fetchall(self):
        assert self._fetch_kind == "rows"
        return self.rows


class FakeConnection:
    def __init__(self, cursor):
        self._cursor = cursor
        self.commits = 0
        self.rollbacks = 0
        self.closed = False

    def cursor(self):
        return self._cursor

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True


def test_apply_sql_order_is_begin_timeout_advisory_ddl_table_lock_read():
    cursor = FakeCursor()
    connection = FakeConnection(cursor)
    lm.apply_plan(lambda: connection, _plan())
    sql = [statement for statement, _ in cursor.statements]
    assert sql[0] == "BEGIN"
    assert sql[1].startswith("SET LOCAL lock_timeout")
    advisory = next(i for i, statement in enumerate(sql) if "pg_try_advisory" in statement)
    first_ddl = next(i for i, statement in enumerate(sql) if statement.startswith("CREATE"))
    table_lock = next(i for i, statement in enumerate(sql) if statement.startswith("LOCK TABLE"))
    read = next(i for i, statement in enumerate(sql) if statement.startswith("SELECT \"symbol\""))
    assert advisory < first_ddl < table_lock < read


def test_apply_aborts_when_advisory_lock_is_contended():
    cursor = FakeCursor(lock=False)
    connection = FakeConnection(cursor)
    with pytest.raises(lm.LockContendedError):
        lm.apply_plan(lambda: connection, _plan())
    assert not any(statement.startswith("CREATE") for statement, _ in cursor.statements)
    assert connection.commits == 0
    assert connection.rollbacks >= 1


def test_apply_rejects_postgresql_before_12_without_weakening_ddl():
    cursor = FakeCursor(version="119999")
    connection = FakeConnection(cursor)
    with pytest.raises(lm.DataValidationError, match="12"):
        lm.apply_plan(lambda: connection, _plan())
    assert not any(statement.startswith("CREATE") for statement, _ in cursor.statements)


def test_apply_inserts_initial_snapshot_and_commits():
    event = _breakpoint()
    cursor = FakeCursor()
    connection = FakeConnection(cursor)
    comparison = lm.apply_plan(lambda: connection, _plan([event]))
    assert comparison.added == (event.key,)
    assert connection.commits == 1
    assert any(statement.startswith("INSERT INTO") for statement, _ in cursor.statements)


def test_apply_identical_snapshot_only_refreshes_bookkeeping():
    event = _breakpoint(note="same")
    row = (
        event.symbol,
        event.event_type,
        event.event_date,
        event.provenance,
        event.market,
        event.source_file,
        event.source_sha256,
        event.roc_raw,
        dict(event.corroboration),
        event.note,
    )
    cursor = FakeCursor(rows=[row])
    connection = FakeConnection(cursor)
    comparison = lm.apply_plan(lambda: connection, _plan([event]))
    assert comparison.identical == (event.key,)
    assert connection.commits == 1


def test_apply_note_drift_rolls_back_without_insert():
    event = _breakpoint(note="new warning")
    row = (
        event.symbol,
        event.event_type,
        event.event_date,
        event.provenance,
        event.market,
        event.source_file,
        event.source_sha256,
        event.roc_raw,
        dict(event.corroboration),
        "old warning",
    )
    cursor = FakeCursor(rows=[row])
    connection = FakeConnection(cursor)
    with pytest.raises(lm.SnapshotDriftError):
        lm.apply_plan(lambda: connection, _plan([event]))
    assert connection.commits == 0
    assert not any(statement.startswith("INSERT INTO") for statement, _ in cursor.statements)


@pytest.mark.parametrize("member_count", [299, 301])
def test_apply_rejects_alternate_universe_before_plan_or_dsn(member_count, tmp_path, monkeypatch):
    alternate = tmp_path / f"alternate-{member_count}.json"
    alternate.write_text(json.dumps({"members": [str(i) for i in range(member_count)]}), encoding="utf-8")
    args = lm.build_parser().parse_args(["--apply", "--universe-file", str(alternate)])
    monkeypatch.delenv("REGISTRY_DB_URL", raising=False)

    def forbidden(**kwargs):
        raise AssertionError("alternate apply must fail before plan construction")

    with pytest.raises(lm.UsageGateError, match="universe-file"):
        lm.run_cli(args, stdout=io.StringIO(), stderr=io.StringIO(), plan_builder=forbidden)


@pytest.mark.parametrize("name", ["same-candidates.json", "renamed.json", "changed-bytes.json"])
def test_apply_rejects_every_alternate_artifact_identity_before_dsn(name, tmp_path, monkeypatch):
    alternate = tmp_path / name
    alternate.write_text("{}", encoding="utf-8")
    args = lm.build_parser().parse_args(["--apply", "--universe-file", str(alternate)])
    monkeypatch.delenv("REGISTRY_DB_URL", raising=False)
    with pytest.raises(lm.UsageGateError):
        lm.run_cli(
            args,
            stdout=io.StringIO(),
            stderr=io.StringIO(),
            plan_builder=lambda **kwargs: (_ for _ in ()).throw(AssertionError("must not build")),
        )


def test_apply_without_dsn_fails_loud_and_never_loads_driver(monkeypatch):
    args = lm.build_parser().parse_args(["--apply", "--no-crosscheck-inventory"])
    plan = _plan(members=tuple(f"{i:04d}" for i in range(300)))
    monkeypatch.delenv("REGISTRY_DB_URL", raising=False)
    monkeypatch.setattr(lm, "_load_psycopg", lambda: (_ for _ in ()).throw(AssertionError("driver loaded")))
    with pytest.raises(lm.UsageGateError, match="REGISTRY_DB_URL"):
        lm.run_cli(args, stdout=io.StringIO(), stderr=io.StringIO(), plan_builder=lambda **kwargs: plan)


def test_dry_run_never_loads_driver_or_opens_connection(monkeypatch):
    args = lm.build_parser().parse_args(["--dry-run", "--no-crosscheck-inventory"])
    monkeypatch.setattr(lm, "_load_psycopg", lambda: (_ for _ in ()).throw(AssertionError("driver loaded")))
    output = io.StringIO()
    assert lm.run_cli(args, stdout=output, stderr=io.StringIO(), plan_builder=lambda **kwargs: _plan()) == 0
    assert "no database connection" in output.getvalue()


def test_redact_hides_password_for_both_supported_dsn_schemes():
    for dsn in (
        "postgresql://user:secret@host/db",
        "postgresql+psycopg://user:secret@host/db",
    ):
        redacted = lm._redact(f"connect failed: {dsn}")
        assert "secret" not in redacted
        assert "***@host/db" in redacted


def test_render_plan_separates_revenue_gap_from_tail_semantics():
    tail = _breakpoint(
        corroboration=_corroboration(
            revenue_last="2011-01-31",
            revenue_gap_days=365,
            universe_revenue_tail="2011-01-31",
            revenue_reaches_universe_tail=True,
        )
    )
    output = lm.render_plan(_plan([tail]), dry_run=True, inventory=None)
    gap_line = next(line for line in output.splitlines() if "revenue_gap_days 非零" in line)
    tail_line = next(line for line in output.splitlines() if "revenue_reaches_universe_tail=true" in line)
    assert gap_line != tail_line
    assert "1234" in tail_line


def test_scope_hash_changes_for_remove_add_and_reorder():
    base = lm._scope_sha256(("price", "chip"), ("a", "b"))
    assert base != lm._scope_sha256(("price",), ("a", "b"))
    assert base != lm._scope_sha256(("price", "chip", "revenue"), ("a", "b"))
    assert base != lm._scope_sha256(("chip", "price"), ("a", "b"))


def test_artifact_bytes_change_changes_artifact_sha256(tmp_path):
    payload = {
        "schema": "invest_ml.universe/v1",
        "name": "fixture",
        "members": ["1234"],
        "member_count": 1,
        "members_sha256": lm.hashlib.sha256(b"1234").hexdigest(),
        "combined_sha256": "b" * 64,
        "manifest_sources": ["price"],
        "manifest_global_files": ["industry/x.feather"],
    }
    path = tmp_path / "universe.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    before = lm.universe_fingerprint(path).artifact_sha256
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    assert lm.universe_fingerprint(path).artifact_sha256 != before
