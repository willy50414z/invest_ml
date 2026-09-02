"""Build and optionally import the Taiwan listing-master event snapshot.

The module intentionally keeps exchange facts and price-derived breakpoints as
two distinct provenance values.  Dry-run is the default and performs every
data and inventory gate without importing a PostgreSQL driver or opening a
connection.  The operator-only ``--apply`` path writes only
``listing_master.listing_events``.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import sys
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence, TextIO

import pandas as pd

from invest_lab.market_data.tw_stock import load_chip, load_price, load_revenue
from invest_ml.feature.universe import load_universe_artifact, verify_universe_data
from invest_ml.train.freeze_t3_holdout_2024_audit import EXPECTED_HOLDOUT

REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE_DIR = REPO_ROOT / "notes" / "listing_master"
CANONICAL_UNIVERSE_FILE = REPO_ROOT / "universe" / "tw_long_tb_v1.json"
DEFAULT_INVENTORY_FILE = SOURCE_DIR / "爭議標的盤點.md"

SCHEMA_NAME = "listing_master"
TABLE_NAME = "listing_events"
EVENT_TYPES = frozenset({"listed", "delisted"})
MARKETS = frozenset({"tse", "otc", "unknown"})
PROVENANCES = frozenset({"exchange_listing_master", "price_breakpoint"})
EVENT_KEY_FIELDS = ("symbol", "event_type", "event_date", "provenance")
SEMANTIC_FIELDS = (
    "market",
    "source_file",
    "source_sha256",
    "roc_raw",
    "corroboration",
    "note",
)

# The order is part of the canonical contract used by Python validation, DDL,
# and scope hashing.  Do not duplicate this key list elsewhere.
CORROBORATION_KEYS: dict[str, str] = {
    "price_first": "date",
    "price_last": "date",
    "chip_last": "date",
    "revenue_last": "date",
    "chip_gap_days": "int",
    "revenue_gap_days": "int",
    "universe_data_tail": "date",
    "universe_revenue_tail": "date",
    "revenue_reaches_universe_tail": "bool",
    "universe_members_sha256": "sha256",
    "universe_combined_sha256": "sha256",
    "universe_artifact_sha256": "sha256",
    "manifest_sources": "str_array",
    "manifest_global_files": "str_array",
    "manifest_scope_sha256": "sha256",
    "requires_t3_preflight": "bool",
}

COLUMN_COMMENTS: dict[str, str] = {
    "symbol": "股票代號",
    "event_type": "事件類型：listed 或 delisted",
    "market": "市場：上市 tse、上櫃 otc，或未知 unknown",
    "event_date": "事件的西元日期",
    "provenance": (
        "證據來源；price_breakpoint 由本專案股價序列首末根推導，不是交易所事實"
    ),
    "source_file": "交易所原始來源檔名",
    "source_sha256": "交易所原始來源檔位元組的 SHA-256",
    "roc_raw": "交易所來源保留的原始民國日期字串",
    "corroboration": "股價斷點的完整旁證與資料範圍指紋",
    "note": "事件警示或補充說明",
    "imported_at": "本次匯入時間（UTC）",
    "run_id": "本次匯入執行識別碼",
}

LISTED_THRESHOLD = date(2014, 6, 1)
DELISTED_GAP_DAYS = 30
ADVISORY_LOCK_NAME = "listing_master.listing_events"
LOCK_TIMEOUT = "5s"
MIN_POSTGRES_VERSION_NUM = 120000
_SYMBOL_RE = re.compile(r"^[0-9A-Z]{4,6}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_ROC_RE = re.compile(r"^(?P<year>[0-9]{2,3})(?P<sep>[/\-])(?P<month>[0-9]{2})(?P=sep)(?P<day>[0-9]{2})$")
_USERINFO_RE = re.compile(r"(?P<scheme>postgres(?:ql)?(?:\+psycopg)?://)[^\s/@]+(?::[^\s/@]*)?@")


class ListingMasterError(RuntimeError):
    """Base class for failures with an intentional CLI exit code."""

    exit_code = 1


class UsageGateError(ListingMasterError):
    exit_code = 2


class InventoryMismatchError(ListingMasterError):
    exit_code = 3


class SnapshotDriftError(ListingMasterError):
    exit_code = 4


class DataValidationError(ListingMasterError):
    exit_code = 5


class KeyCollisionError(ListingMasterError):
    exit_code = 6


class LockContendedError(ListingMasterError):
    exit_code = 7


@dataclass(frozen=True)
class SourceStats:
    source_file: str
    encoding: str
    sha256: str
    rows: int = 0
    parsed: int = 0
    non_data_row: int = 0
    no_date: int = 0
    parse_failure_date: int = 0
    parse_failure_symbol: int = 0

    @property
    def parse_failures(self) -> int:
        return self.parse_failure_date + self.parse_failure_symbol


@dataclass(frozen=True)
class ListingEvent:
    symbol: str
    event_type: str
    market: str
    event_date: date
    provenance: str
    source_file: str | None = None
    source_sha256: str | None = None
    roc_raw: str | None = None
    corroboration: Mapping[str, Any] | None = None
    note: str | None = None

    @property
    def key(self) -> tuple[str, str, date, str]:
        return (self.symbol, self.event_type, self.event_date, self.provenance)

    def validate(self) -> None:
        validate_event(self)


@dataclass(frozen=True)
class UniverseFingerprint:
    name: str
    members: tuple[str, ...]
    members_sha256: str
    combined_sha256: str
    artifact_sha256: str
    manifest_sources: tuple[str, ...]
    manifest_global_files: tuple[str, ...]
    manifest_scope_sha256: str


@dataclass(frozen=True)
class ImportPlan:
    events: tuple[ListingEvent, ...]
    source_stats: tuple[SourceStats, ...]
    universe: UniverseFingerprint
    data_verified: bool
    universe_data_tail: date
    universe_revenue_tail: date
    holdout: tuple[date, date]
    run_id: str
    generated_at: datetime
    data_root: str

    @property
    def parse_failures(self) -> int:
        return sum(item.parse_failures for item in self.source_stats)

    @property
    def counts(self) -> Counter[tuple[str, str]]:
        return Counter((event.provenance, event.event_type) for event in self.events)


@dataclass(frozen=True)
class InventoryDiff:
    missing: tuple[tuple[str, ...], ...] = ()
    unexpected: tuple[tuple[str, ...], ...] = ()

    @property
    def matches(self) -> bool:
        return not self.missing and not self.unexpected


@dataclass(frozen=True)
class Reconciliation:
    added: tuple[tuple[str, str, date, str], ...] = ()
    changed: tuple[tuple[str, str, date, str], ...] = ()
    missing: tuple[tuple[str, str, date, str], ...] = ()
    identical: tuple[tuple[str, str, date, str], ...] = ()

    @property
    def has_drift(self) -> bool:
        return bool(self.added or self.changed or self.missing)


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _scope_sha256(sources: Sequence[str], global_files: Sequence[str]) -> str:
    payload = {"sources": list(sources), "global_files": list(global_files)}
    return _sha256(_canonical_json(payload).encode("utf-8"))


def decode_bytes(raw: bytes, encoding: str) -> str:
    """Decode a source strictly; replacement characters would corrupt facts."""
    return raw.decode(encoding, errors="strict")


def parse_roc_date(text: str) -> date | None:
    """Parse an already-normalised two/three-digit ROC date without guessing."""
    match = _ROC_RE.fullmatch(text.strip())
    if match is None:
        return None
    try:
        return date(
            int(match.group("year")) + 1911,
            int(match.group("month")),
            int(match.group("day")),
        )
    except ValueError:
        return None


def _stats(source_file: str, encoding: str, raw: bytes, **counts: int) -> SourceStats:
    return SourceStats(source_file=source_file, encoding=encoding, sha256=_sha256(raw), **counts)


def _require_columns(fieldnames: Sequence[str] | None, required: Iterable[str], source: str) -> None:
    actual = set(fieldnames or ())
    missing = sorted(set(required) - actual)
    if missing:
        raise DataValidationError(f"{source} 缺少必要欄位：{', '.join(missing)}")


def _read_csv_events(
    path: str | Path,
    *,
    encoding: str,
    header_line: int,
    symbol_column: str,
    date_column: str,
    event_type: str,
    market: str,
    unwrap_excel_date: bool = False,
) -> tuple[list[ListingEvent], SourceStats]:
    source_path = Path(path)
    raw = source_path.read_bytes()
    decoded = decode_bytes(raw, encoding)
    lines = decoded.splitlines(keepends=True)
    if len(lines) < header_line:
        raise DataValidationError(f"{source_path.name} 沒有表頭")
    reader = csv.DictReader(io.StringIO("".join(lines[header_line - 1 :])))
    _require_columns(reader.fieldnames, (symbol_column, date_column), source_path.name)
    has_index = "索引" in (reader.fieldnames or ())
    events: list[ListingEvent] = []
    counts = Counter[str]()
    for row in reader:
        counts["rows"] += 1
        values = [str(value or "").strip() for value in row.values()]
        if (has_index and not str(row.get("索引") or "").strip().isdigit()) or (
            not has_index and not any(values)
        ):
            counts["non_data_row"] += 1
            continue
        roc_raw = str(row.get(date_column) or "").strip()
        if not roc_raw:
            counts["no_date"] += 1
            continue
        parse_input = roc_raw
        if unwrap_excel_date:
            wrapper = re.fullmatch(r'=\"([^\"]+)\"', roc_raw)
            if wrapper is not None:
                parse_input = wrapper.group(1)
        event_date = parse_roc_date(parse_input)
        if event_date is None:
            counts["parse_failure_date"] += 1
            continue
        symbol = str(row.get(symbol_column) or "").strip().upper()
        if _SYMBOL_RE.fullmatch(symbol) is None:
            counts["parse_failure_symbol"] += 1
            continue
        event = ListingEvent(
            symbol=symbol,
            event_type=event_type,
            market=market,
            event_date=event_date,
            provenance="exchange_listing_master",
            source_file=source_path.name,
            source_sha256=_sha256(raw),
            roc_raw=roc_raw,
        )
        event.validate()
        events.append(event)
        counts["parsed"] += 1
    return events, _stats(source_path.name, encoding, raw, **dict(counts))


def read_listed_tse(path: str | Path) -> tuple[list[ListingEvent], SourceStats]:
    return _read_csv_events(
        path,
        encoding="cp950",
        header_line=2,
        symbol_column="公司代號",
        date_column="股票上市買賣日期",
        event_type="listed",
        market="tse",
    )


def read_listed_otc(path: str | Path) -> tuple[list[ListingEvent], SourceStats]:
    return _read_csv_events(
        path,
        encoding="utf-8-sig",
        header_line=1,
        symbol_column="股票代號",
        date_column="上櫃日期",
        event_type="listed",
        market="otc",
    )


def read_delisted_tse(path: str | Path) -> tuple[list[ListingEvent], SourceStats]:
    return _read_csv_events(
        path,
        encoding="cp950",
        header_line=2,
        symbol_column="上市編號",
        date_column="終止上市日期",
        event_type="delisted",
        market="tse",
        unwrap_excel_date=True,
    )


def read_delisted_otc(path: str | Path) -> tuple[list[ListingEvent], SourceStats]:
    source_path = Path(path)
    raw = source_path.read_bytes()
    payload = json.loads(decode_bytes(raw, "utf-8"))
    try:
        table = payload["tables"][0]
        fields = table["fields"]
        rows = table["data"]
    except (KeyError, IndexError, TypeError) as exc:
        raise DataValidationError(f"{source_path.name} JSON 結構不符") from exc
    _require_columns(fields, ("股票代號", "終止上櫃日期"), source_path.name)
    events: list[ListingEvent] = []
    counts = Counter[str]()
    for values in rows:
        counts["rows"] += 1
        if not isinstance(values, list) or len(values) != len(fields):
            counts["parse_failure_symbol"] += 1
            continue
        row = dict(zip(fields, values, strict=True))
        if not any(str(value or "").strip() for value in values):
            counts["non_data_row"] += 1
            continue
        roc_raw = str(row.get("終止上櫃日期") or "").strip()
        if not roc_raw:
            counts["no_date"] += 1
            continue
        event_date = parse_roc_date(roc_raw)
        if event_date is None:
            counts["parse_failure_date"] += 1
            continue
        symbol = str(row.get("股票代號") or "").strip().upper()
        if _SYMBOL_RE.fullmatch(symbol) is None:
            counts["parse_failure_symbol"] += 1
            continue
        event = ListingEvent(
            symbol=symbol,
            event_type="delisted",
            market="otc",
            event_date=event_date,
            provenance="exchange_listing_master",
            source_file=source_path.name,
            source_sha256=_sha256(raw),
            roc_raw=roc_raw,
        )
        event.validate()
        events.append(event)
        counts["parsed"] += 1
    return events, _stats(source_path.name, "utf-8", raw, **dict(counts))


def read_exchange_sources(source_dir: str | Path = SOURCE_DIR) -> tuple[list[ListingEvent], list[SourceStats]]:
    root = Path(source_dir)
    readers = (
        (read_listed_tse, root / "上市.csv"),
        (read_listed_otc, root / "上櫃.csv"),
        (read_delisted_tse, root / "下市.csv"),
        (read_delisted_otc, root / "下櫃.json"),
    )
    events: list[ListingEvent] = []
    stats: list[SourceStats] = []
    for reader, path in readers:
        parsed, source_stats = reader(path)
        events.extend(parsed)
        stats.append(source_stats)
    return events, stats


def parse_holdout_window(raw: tuple[str, str]) -> tuple[date, date]:
    """Validate and normalise the hold-out window once at the boundary."""
    if len(raw) != 2:
        raise ValueError("hold-out window must contain exactly two dates")
    try:
        lo, hi = (date.fromisoformat(part) for part in raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("hold-out window must contain valid ISO dates") from exc
    if lo > hi:
        raise ValueError("hold-out window start is after its end")
    return lo, hi


def universe_fingerprint(path: str | Path) -> UniverseFingerprint:
    artifact_path = Path(path)
    raw = artifact_path.read_bytes()
    payload = load_universe_artifact(artifact_path)
    members = payload.get("members")
    sources = payload.get("manifest_sources")
    global_files = payload.get("manifest_global_files")
    if not isinstance(members, list) or not all(isinstance(item, str) and item for item in members):
        raise DataValidationError("universe members 必須是非空字串陣列")
    _validate_string_array(sources, "manifest_sources")
    _validate_string_array(global_files, "manifest_global_files")
    members_sha256 = str(payload.get("members_sha256") or "")
    combined_sha256 = str(payload.get("combined_sha256") or "")
    if _SHA256_RE.fullmatch(members_sha256) is None or _SHA256_RE.fullmatch(combined_sha256) is None:
        raise DataValidationError("universe artifact 缺少有效 SHA-256")
    return UniverseFingerprint(
        name=str(payload.get("name") or artifact_path.stem),
        members=tuple(members),
        members_sha256=members_sha256,
        combined_sha256=combined_sha256,
        artifact_sha256=_sha256(raw),
        manifest_sources=tuple(sources),
        manifest_global_files=tuple(global_files),
        manifest_scope_sha256=_scope_sha256(sources, global_files),
    )


def frame_endpoints(frame: pd.DataFrame, source: str, symbol: str) -> tuple[date, date]:
    """Return strict endpoints, rejecting empty, NaT, invalid, or reversed data."""
    if frame is None or len(frame.index) == 0:
        raise DataValidationError(f"{source} endpoint invalid: {symbol}（empty frame）")
    try:
        index = pd.to_datetime(frame.index, utc=True, errors="raise")
    except (TypeError, ValueError) as exc:
        raise DataValidationError(f"{source} endpoint invalid: {symbol}（非法日期）") from exc
    if index.isna().any():
        raise DataValidationError(f"{source} endpoint invalid: {symbol}（NaT）")
    first = index.min().date()
    last = index.max().date()
    if first > last:
        raise DataValidationError(f"{source} endpoint invalid: {symbol}（first > last）")
    return first, last


def _load_endpoints_fail_closed(
    members: Sequence[str],
    *,
    source: str,
    loader: Callable[..., pd.DataFrame],
    data_root: str | Path | None,
) -> dict[str, tuple[date, date]]:
    result: dict[str, tuple[date, date]] = {}
    failures: list[str] = []
    for symbol in members:
        try:
            frame = loader(symbol, data_root=data_root)
            result[symbol] = frame_endpoints(frame, source, symbol)
        except Exception as exc:  # aggregate every member; fail closed as one gate
            failures.append(f"{symbol}: {exc}")
    if failures:
        raise DataValidationError(
            f"{source} endpoints 未能完整驗證（{len(failures)} 檔）：" + "; ".join(failures)
        )
    return result


def _validate_string_array(value: Any, key: str) -> None:
    if not isinstance(value, (list, tuple)) or not value:
        raise ValueError(f"{key} must be a non-empty string array")
    if any(not isinstance(item, str) or not item.strip() for item in value):
        raise ValueError(f"{key} contains a non-string or empty element")
    if len(set(value)) != len(value):
        raise ValueError(f"{key} contains duplicate elements")


def validate_corroboration(value: Mapping[str, Any] | None) -> None:
    if value is None or not isinstance(value, Mapping):
        raise ValueError("price_breakpoint requires corroboration object")
    actual = set(value)
    expected = set(CORROBORATION_KEYS)
    if actual != expected:
        raise ValueError(
            f"corroboration keys mismatch: missing={sorted(expected-actual)}, extra={sorted(actual-expected)}"
        )
    for key, kind in CORROBORATION_KEYS.items():
        item = value[key]
        if kind == "date":
            if not isinstance(item, str):
                raise ValueError(f"{key} must be a date string")
            try:
                parsed = date.fromisoformat(item)
            except ValueError as exc:
                raise ValueError(f"{key} must be a valid ISO date") from exc
            if parsed.isoformat() != item:
                raise ValueError(f"{key} must be a canonical ISO date")
        elif kind == "int":
            if type(item) is not int:
                raise ValueError(f"{key} must be an integer")
        elif kind == "bool":
            if type(item) is not bool:
                raise ValueError(f"{key} must be a boolean")
        elif kind == "sha256":
            if not isinstance(item, str) or _SHA256_RE.fullmatch(item) is None:
                raise ValueError(f"{key} must be a lowercase SHA-256")
        elif kind == "str_array":
            _validate_string_array(item, key)
        else:  # pragma: no cover - changing the contract must add validation
            raise AssertionError(f"unknown corroboration kind {kind!r}")
    expected_scope = _scope_sha256(value["manifest_sources"], value["manifest_global_files"])
    if value["manifest_scope_sha256"] != expected_scope:
        raise ValueError("manifest_scope_sha256 does not match the canonical scope")
    if value["revenue_reaches_universe_tail"] != (
        value["revenue_last"] == value["universe_revenue_tail"]
    ):
        raise ValueError("revenue_reaches_universe_tail is inconsistent")
    price_last = date.fromisoformat(value["price_last"])
    if value["chip_gap_days"] != (date.fromisoformat(value["chip_last"]) - price_last).days:
        raise ValueError("chip_gap_days is inconsistent")
    if value["revenue_gap_days"] != (
        date.fromisoformat(value["revenue_last"]) - price_last
    ).days:
        raise ValueError("revenue_gap_days is inconsistent")


def validate_event(event: ListingEvent) -> None:
    if _SYMBOL_RE.fullmatch(event.symbol) is None:
        raise ValueError(f"invalid symbol {event.symbol!r}")
    if event.event_type not in EVENT_TYPES:
        raise ValueError(f"invalid event_type {event.event_type!r}")
    if event.market not in MARKETS:
        raise ValueError(f"invalid market {event.market!r}")
    if event.provenance not in PROVENANCES:
        raise ValueError(f"invalid provenance {event.provenance!r}")
    if type(event.event_date) is not date:
        raise ValueError("event_date must be a date")
    if event.provenance == "exchange_listing_master":
        if event.market == "unknown":
            raise ValueError("exchange event requires a known market")
        if not event.source_file or not event.roc_raw:
            raise ValueError("exchange event requires source_file and roc_raw")
        if not event.source_sha256 or _SHA256_RE.fullmatch(event.source_sha256) is None:
            raise ValueError("exchange event requires a valid source_sha256")
    else:
        if event.market != "unknown":
            raise ValueError("price_breakpoint market must be unknown")
        validate_corroboration(event.corroboration)


def detect_key_collisions(events: Iterable[ListingEvent]) -> None:
    counts = Counter(event.key for event in events)
    collisions = sorted(key for key, count in counts.items() if count > 1)
    if collisions:
        raise KeyCollisionError(f"listing event key collision: {collisions}")


def build_breakpoint_events(
    *,
    members: Sequence[str],
    price_endpoints: Mapping[str, tuple[date, date]],
    revenue_endpoints: Mapping[str, tuple[date, date]],
    chip_loader: Callable[..., pd.DataFrame],
    data_root: str | Path | None,
    exchange_events: Sequence[ListingEvent],
    universe: UniverseFingerprint,
    holdout: tuple[date, date],
) -> tuple[list[ListingEvent], date, date]:
    universe_data_tail = max(price_endpoints[symbol][1] for symbol in members)
    # Every one of the frozen members was validated before this max.  Never
    # replace this with dropna/available-only logic.
    universe_revenue_tail = max(revenue_endpoints[symbol][1] for symbol in members)
    exchange_index = {(event.symbol, event.event_type) for event in exchange_events}
    candidates: list[tuple[str, str, date]] = []
    for symbol in members:
        price_first, price_last = price_endpoints[symbol]
        if price_first > LISTED_THRESHOLD and (symbol, "listed") not in exchange_index:
            candidates.append((symbol, "listed", price_first))
        if (
            (universe_data_tail - price_last).days > DELISTED_GAP_DAYS
            and (symbol, "delisted") not in exchange_index
        ):
            candidates.append((symbol, "delisted", price_last))
    candidate_symbols = tuple(sorted({symbol for symbol, _, _ in candidates}))
    chip_endpoints = _load_endpoints_fail_closed(
        candidate_symbols,
        source="chip",
        loader=chip_loader,
        data_root=data_root,
    )
    result: list[ListingEvent] = []
    for symbol, event_type, event_date in candidates:
        price_first, price_last = price_endpoints[symbol]
        chip_last = chip_endpoints[symbol][1]
        revenue_last = revenue_endpoints[symbol][1]
        corroboration: dict[str, Any] = {
            "price_first": price_first.isoformat(),
            "price_last": price_last.isoformat(),
            "chip_last": chip_last.isoformat(),
            "revenue_last": revenue_last.isoformat(),
            "chip_gap_days": (chip_last - price_last).days,
            "revenue_gap_days": (revenue_last - price_last).days,
            "universe_data_tail": universe_data_tail.isoformat(),
            "universe_revenue_tail": universe_revenue_tail.isoformat(),
            "revenue_reaches_universe_tail": revenue_last == universe_revenue_tail,
            "universe_members_sha256": universe.members_sha256,
            "universe_combined_sha256": universe.combined_sha256,
            "universe_artifact_sha256": universe.artifact_sha256,
            "manifest_sources": list(universe.manifest_sources),
            "manifest_global_files": list(universe.manifest_global_files),
            "manifest_scope_sha256": universe.manifest_scope_sha256,
            "requires_t3_preflight": holdout[0] <= event_date <= holdout[1],
        }
        note = None
        if corroboration["requires_t3_preflight"]:
            note = (
                "斷點落在 T3 hold-out 窗內，T3 pre-flight 必須單獨複查；"
                "本列為 price_breakpoint，不得視為交易所事實"
            )
        event = ListingEvent(
            symbol=symbol,
            event_type=event_type,
            market="unknown",
            event_date=event_date,
            provenance="price_breakpoint",
            corroboration=corroboration,
            note=note,
        )
        event.validate()
        result.append(event)
    return result, universe_data_tail, universe_revenue_tail


def build_import_plan(
    *,
    source_dir: str | Path = SOURCE_DIR,
    universe_file: str | Path = CANONICAL_UNIVERSE_FILE,
    data_root: str | Path | None = None,
    verify_data: bool = True,
    price_loader: Callable[..., pd.DataFrame] = load_price,
    chip_loader: Callable[..., pd.DataFrame] = load_chip,
    revenue_loader: Callable[..., pd.DataFrame] = load_revenue,
    run_id: str | None = None,
    generated_at: datetime | None = None,
) -> ImportPlan:
    exchange_events, source_stats = read_exchange_sources(source_dir)
    universe = universe_fingerprint(universe_file)
    if verify_data:
        verification = verify_universe_data(universe_file, data_root=data_root)
        if verification.get("combined_sha256") != universe.combined_sha256:
            raise DataValidationError("universe data verification returned a mismatched digest")
    price_endpoints = _load_endpoints_fail_closed(
        universe.members,
        source="price",
        loader=price_loader,
        data_root=data_root,
    )
    # Revenue tail is a frozen-300 corroboration.  Missing, empty, NaT, or
    # invalid data for even a non-candidate member invalidates the whole plan.
    revenue_endpoints = _load_endpoints_fail_closed(
        universe.members,
        source="revenue",
        loader=revenue_loader,
        data_root=data_root,
    )
    holdout = parse_holdout_window(EXPECTED_HOLDOUT)
    breakpoint_events, data_tail, revenue_tail = build_breakpoint_events(
        members=universe.members,
        price_endpoints=price_endpoints,
        revenue_endpoints=revenue_endpoints,
        chip_loader=chip_loader,
        data_root=data_root,
        exchange_events=exchange_events,
        universe=universe,
        holdout=holdout,
    )
    events = tuple(exchange_events + breakpoint_events)
    detect_key_collisions(events)
    now = generated_at or datetime.now(timezone.utc)
    identifier = run_id or f"{now.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
    return ImportPlan(
        events=events,
        source_stats=tuple(source_stats),
        universe=universe,
        data_verified=verify_data,
        universe_data_tail=data_tail,
        universe_revenue_tail=revenue_tail,
        holdout=holdout,
        run_id=identifier,
        generated_at=now,
        data_root=str(data_root or "<default>"),
    )


def _clean_markdown_cell(cell: str) -> str:
    return cell.strip().replace("`", "").replace("**", "")


def _inventory_rows(text: str, heading: str, next_heading: str | None) -> list[list[str]]:
    try:
        section = text.split(heading, 1)[1]
    except IndexError as exc:
        raise InventoryMismatchError(f"盤點缺少章節：{heading}") from exc
    if next_heading and next_heading in section:
        section = section.split(next_heading, 1)[0]
    rows: list[list[str]] = []
    for line in section.splitlines():
        if not line.startswith("|"):
            continue
        cells = [_clean_markdown_cell(cell) for cell in line.strip().strip("|").split("|")]
        if cells and _SYMBOL_RE.fullmatch(cells[0]):
            rows.append(cells)
    return rows


def crosscheck_inventory(events: Sequence[ListingEvent], notes_path: str | Path) -> InventoryDiff:
    text = Path(notes_path).read_text(encoding="utf-8")
    delisted_rows = _inventory_rows(text, "## 二、", "## 三、")
    listed_rows = _inventory_rows(text, "## 三、", "## 四、")
    expected: set[tuple[str, ...]] = set()
    for row in delisted_rows:
        if len(row) < 5:
            raise InventoryMismatchError("盤點下市表數值欄不足")
        expected.add((row[0], "delisted", row[2], row[1], row[2], row[3], row[4]))
    for row in listed_rows:
        if len(row) < 3:
            raise InventoryMismatchError("盤點上市表數值欄不足")
        expected.add((row[0], "listed", row[1], row[1], row[2]))
    actual: set[tuple[str, ...]] = set()
    for event in events:
        if event.provenance != "price_breakpoint":
            continue
        corroboration = event.corroboration or {}
        prefix = (
            event.symbol,
            event.event_type,
            event.event_date.isoformat(),
            str(corroboration.get("price_first")),
            str(corroboration.get("price_last")),
        )
        if event.event_type == "delisted":
            prefix += (
                str(corroboration.get("chip_last")),
                str(corroboration.get("revenue_last")),
            )
        actual.add(prefix)
    return InventoryDiff(
        missing=tuple(sorted(expected - actual)),
        unexpected=tuple(sorted(actual - expected)),
    )


def _sql_array(values: Iterable[str]) -> str:
    return "ARRAY[" + ",".join("'" + value.replace("'", "''") + "'" for value in values) + "]"


def ddl_statements() -> list[str]:
    keys_sql = _sql_array(CORROBORATION_KEYS)
    date_keys = [key for key, kind in CORROBORATION_KEYS.items() if kind == "date"]
    hash_keys = [key for key, kind in CORROBORATION_KEYS.items() if kind == "sha256"]
    scalar_checks: list[str] = []
    for key in date_keys:
        scalar_checks.extend(
            (
                f"jsonb_typeof(\"corroboration\"->'{key}') = 'string'",
                f"(\"corroboration\"->>'{key}') ~ '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}$'",
            )
        )
    for key in hash_keys:
        scalar_checks.extend(
            (
                f"jsonb_typeof(\"corroboration\"->'{key}') = 'string'",
                f"(\"corroboration\"->>'{key}') ~ '^[0-9a-f]{{64}}$'",
            )
        )
    for key in ("chip_gap_days", "revenue_gap_days"):
        scalar_checks.extend(
            (
                f"jsonb_typeof(\"corroboration\"->'{key}') = 'number'",
                f"(\"corroboration\"->>'{key}') ~ '^-?[0-9]+$'",
            )
        )
    scalar_checks.extend(
        f"jsonb_typeof(\"corroboration\"->'{key}') = 'boolean'"
        for key in ("revenue_reaches_universe_tail", "requires_t3_preflight")
    )
    scalar_sql = "\n      AND ".join(scalar_checks)
    table = f'''CREATE TABLE IF NOT EXISTS "{SCHEMA_NAME}"."{TABLE_NAME}" (
  "symbol" TEXT NOT NULL,
  "event_type" TEXT NOT NULL,
  "market" TEXT NOT NULL,
  "event_date" DATE NOT NULL,
  "provenance" TEXT NOT NULL,
  "source_file" TEXT,
  "source_sha256" TEXT,
  "roc_raw" TEXT,
  "corroboration" JSONB,
  "note" TEXT,
  "imported_at" TIMESTAMPTZ NOT NULL,
  "run_id" TEXT NOT NULL,
  CONSTRAINT "listing_events_pkey" PRIMARY KEY ("symbol","event_type","event_date","provenance"),
  CONSTRAINT "listing_events_symbol_shape" CHECK ("symbol" ~ '^[0-9A-Z]{{4,6}}$'),
  CONSTRAINT "listing_events_event_type_closed" CHECK ("event_type" IN ('listed','delisted')),
  CONSTRAINT "listing_events_market_closed" CHECK ("market" IN ('tse','otc','unknown')),
  CONSTRAINT "listing_events_provenance_closed" CHECK ("provenance" IN ('exchange_listing_master','price_breakpoint')),
  CONSTRAINT "listing_events_exchange_source" CHECK (
    "provenance" <> 'exchange_listing_master' OR (
      "source_file" IS NOT NULL AND length(btrim("source_file")) > 0 AND
      "roc_raw" IS NOT NULL AND length(btrim("roc_raw")) > 0 AND
      "source_sha256" IS NOT NULL AND "source_sha256" ~ '^[0-9a-f]{{64}}$')),
  CONSTRAINT "listing_events_breakpoint_corroboration" CHECK (
    "provenance" <> 'price_breakpoint' OR (
      "corroboration" IS NOT NULL
      AND "market" = 'unknown'
      AND jsonb_typeof("corroboration") = 'object'
      AND "corroboration" ?& {keys_sql}
      AND ("corroboration" - {keys_sql}) = '{{}}'::jsonb
      AND {scalar_sql}
      AND jsonb_typeof("corroboration"->'manifest_sources') = 'array'
      AND jsonb_typeof("corroboration"->'manifest_global_files') = 'array'
      AND jsonb_array_length("corroboration"->'manifest_sources') > 0
      AND jsonb_array_length("corroboration"->'manifest_global_files') > 0
      AND NOT ("corroboration" @? '$.manifest_sources[*] ? (@.type() != "string" || @ == "")')
      AND NOT ("corroboration" @? '$.manifest_global_files[*] ? (@.type() != "string" || @ == "")')))
)'''
    statements = [
        f'CREATE SCHEMA IF NOT EXISTS "{SCHEMA_NAME}"',
        table,
        f'COMMENT ON TABLE "{SCHEMA_NAME}"."{TABLE_NAME}" IS \'上市、下市與股價斷點的事件式事實快照\'',
    ]
    statements.extend(
        f'COMMENT ON COLUMN "{SCHEMA_NAME}"."{TABLE_NAME}"."{column}" IS \'{comment.replace(chr(39), chr(39) * 2)}\''
        for column, comment in COLUMN_COMMENTS.items()
    )
    return statements


def read_existing(cursor: Any) -> dict[tuple[str, str, date, str], dict[str, Any]]:
    cursor.execute(
        f'SELECT "symbol","event_type","event_date","provenance",'
        f'"market","source_file","source_sha256","roc_raw","corroboration","note" '
        f'FROM "{SCHEMA_NAME}"."{TABLE_NAME}"'
    )
    existing: dict[tuple[str, str, date, str], dict[str, Any]] = {}
    for row in cursor.fetchall():
        key = (str(row[0]), str(row[1]), row[2], str(row[3]))
        corroboration = row[8]
        if isinstance(corroboration, str):
            corroboration = json.loads(corroboration)
        existing[key] = dict(zip(SEMANTIC_FIELDS, (*row[4:8], corroboration, row[9]), strict=True))
    return existing


def _semantic(event: ListingEvent) -> dict[str, Any]:
    return {field: getattr(event, field) for field in SEMANTIC_FIELDS}


def reconcile(
    plan: ImportPlan,
    existing: Mapping[tuple[str, str, date, str], Mapping[str, Any]],
) -> Reconciliation:
    planned = {event.key: event for event in plan.events}
    planned_keys = set(planned)
    existing_keys = set(existing)
    common = planned_keys & existing_keys
    changed = tuple(sorted(key for key in common if _semantic(planned[key]) != dict(existing[key])))
    identical = tuple(sorted(common - set(changed)))
    return Reconciliation(
        added=tuple(sorted(planned_keys - existing_keys)),
        changed=changed,
        missing=tuple(sorted(existing_keys - planned_keys)),
        identical=identical,
    )


def _insert_events(cursor: Any, plan: ImportPlan) -> None:
    statement = f'''INSERT INTO "{SCHEMA_NAME}"."{TABLE_NAME}" (
      "symbol","event_type","market","event_date","provenance","source_file",
      "source_sha256","roc_raw","corroboration","note","imported_at","run_id")
    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s)
    ON CONFLICT ("symbol","event_type","event_date","provenance") DO UPDATE SET
      "imported_at"=EXCLUDED."imported_at", "run_id"=EXCLUDED."run_id"'''
    for event in plan.events:
        cursor.execute(
            statement,
            (
                event.symbol,
                event.event_type,
                event.market,
                event.event_date,
                event.provenance,
                event.source_file,
                event.source_sha256,
                event.roc_raw,
                json.dumps(event.corroboration, ensure_ascii=False) if event.corroboration is not None else None,
                event.note,
                plan.generated_at,
                plan.run_id,
            ),
        )


def apply_plan(connect: Callable[[], Any], plan: ImportPlan) -> Reconciliation:
    """Apply one immutable snapshot under a transaction-scoped domain lock."""
    connection = connect()
    try:
        cursor = connection.cursor()
        cursor.execute("BEGIN")
        cursor.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
        cursor.execute(
            "SELECT pg_try_advisory_xact_lock(hashtext(%s)::bigint)",
            (ADVISORY_LOCK_NAME,),
        )
        lock_row = cursor.fetchone()
        if not lock_row or lock_row[0] is not True:
            connection.rollback()
            raise LockContendedError("另一個 listing-master apply 正在進行")
        # PostgreSQL 12 is mandatory because the reviewed DB element-type gate
        # uses SQL/JSON path.  Never weaken the constraint at first apply.
        cursor.execute("SHOW server_version_num")
        version_row = cursor.fetchone()
        try:
            version_num = int(version_row[0])
        except (TypeError, ValueError, IndexError) as exc:
            connection.rollback()
            raise DataValidationError("無法判定 PostgreSQL server_version_num") from exc
        if version_num < MIN_POSTGRES_VERSION_NUM:
            connection.rollback()
            raise DataValidationError("listing_master apply 需要 PostgreSQL 12 以上")
        for statement in ddl_statements():
            cursor.execute(statement)
        cursor.execute(
            f'LOCK TABLE "{SCHEMA_NAME}"."{TABLE_NAME}" IN SHARE ROW EXCLUSIVE MODE'
        )
        existing = read_existing(cursor)
        comparison = reconcile(plan, existing)
        if existing and comparison.has_drift:
            connection.rollback()
            raise SnapshotDriftError(
                "來源或資料已漂移，舊事實可能失效；需另行授權的遷移審查，本工具不自行併入；"
                f" added={comparison.added}, changed={comparison.changed}, missing={comparison.missing}"
            )
        _insert_events(cursor, plan)
        connection.commit()
        return comparison
    except Exception:
        # rollback is safe even when the intentional branch already rolled back.
        try:
            connection.rollback()
        except Exception:
            pass
        raise
    finally:
        try:
            connection.close()
        except Exception:
            pass


def _load_psycopg() -> Any:
    try:
        import psycopg
    except ImportError as exc:
        raise UsageGateError("缺少 psycopg；請安裝 invest-ml[db]") from exc
    return psycopg


def _redact(text: str) -> str:
    return _USERINFO_RE.sub(lambda match: f"{match.group('scheme')}***@", text)


def render_plan(plan: ImportPlan, *, dry_run: bool, inventory: InventoryDiff | None) -> str:
    mode = "DRY RUN — no database connection" if dry_run else "APPLY"
    lines = [
        f"LISTING MASTER IMPORT PLAN ({mode})",
        f"  data_root             : {plan.data_root}",
        f"  universe              : {plan.universe.name} members={len(plan.universe.members)}",
        f"  members_sha256        : {plan.universe.members_sha256}",
        f"  combined_sha256       : {plan.universe.combined_sha256}",
        f"  artifact_sha256       : {plan.universe.artifact_sha256}",
        f"  scope_sha256          : {plan.universe.manifest_scope_sha256}",
        f"  manifest_sources      : {list(plan.universe.manifest_sources)}",
        f"  manifest_global_files : {list(plan.universe.manifest_global_files)}",
        f"  data_verified         : {str(plan.data_verified).lower()}",
        f"  universe_data_tail    : {plan.universe_data_tail.isoformat()}",
        f"  universe_revenue_tail : {plan.universe_revenue_tail.isoformat()}",
        f"  t3_holdout            : {plan.holdout[0].isoformat()} ~ {plan.holdout[1].isoformat()}",
        f"  run_id                : {plan.run_id}",
        "",
        "SOURCE PARSE",
    ]
    for stats in plan.source_stats:
        lines.append(
            f"  {stats.source_file} {stats.encoding} rows={stats.rows} parsed={stats.parsed} "
            f"non_data_row={stats.non_data_row} no_date={stats.no_date} "
            f"pf_date={stats.parse_failure_date} pf_symbol={stats.parse_failure_symbol} "
            f"sha256={stats.sha256}"
        )
    lines.extend((f"  TOTAL parse_failure = {plan.parse_failures}", "", "PLAN BY provenance × event_type"))
    for provenance in ("exchange_listing_master", "price_breakpoint"):
        lines.append(
            f"  {provenance} × listed / delisted : "
            f"{plan.counts[(provenance, 'listed')]} / {plan.counts[(provenance, 'delisted')]}"
        )
    lines.extend((f"  TOTAL rows to upsert : {len(plan.events)}", "", "PRICE_BREAKPOINT 逐檔"))
    breakpoints = sorted(
        (event for event in plan.events if event.provenance == "price_breakpoint"),
        key=lambda event: (0 if event.event_type == "delisted" else 1, event.event_date, event.symbol),
    )
    for event in breakpoints:
        corroboration = event.corroboration or {}
        lines.append(
            "  {symbol} {kind} {event_date} price_first={price_first} price_last={price_last} "
            "chip_last={chip_last} revenue_last={revenue_last} chip_gap={chip_gap:+d} "
            "revenue_gap={revenue_gap:+d} revenue_reaches_tail={tail} t3_preflight={preflight}".format(
                symbol=event.symbol,
                kind=event.event_type,
                event_date=event.event_date.isoformat(),
                price_first=corroboration["price_first"],
                price_last=corroboration["price_last"],
                chip_last=corroboration["chip_last"],
                revenue_last=corroboration["revenue_last"],
                chip_gap=corroboration["chip_gap_days"],
                revenue_gap=corroboration["revenue_gap_days"],
                tail=str(corroboration["revenue_reaches_universe_tail"]).lower(),
                preflight=str(corroboration["requires_t3_preflight"]).lower(),
            )
        )
    delisted = [event for event in breakpoints if event.event_type == "delisted"]
    chip_nonzero = [event for event in delisted if event.corroboration["chip_gap_days"] != 0]
    revenue_nonzero = [event for event in delisted if event.corroboration["revenue_gap_days"] != 0]
    reaches_tail = [event.symbol for event in delisted if event.corroboration["revenue_reaches_universe_tail"]]
    preflight = [event.symbol for event in breakpoints if event.corroboration["requires_t3_preflight"]]
    lines.extend(
        (
            "",
            "CORROBORATION SUMMARY",
            f"  chip 同日（chip_gap_days=0）：{len(delisted)-len(chip_nonzero)}/{len(delisted)} delisted；"
            "非零：" + ", ".join(f"{event.symbol} ({event.corroboration['chip_gap_days']:+d})" for event in chip_nonzero),
            "  revenue_gap_days 非零：" + ", ".join(f"{event.symbol} ({event.corroboration['revenue_gap_days']:+d})" for event in revenue_nonzero),
            "  revenue_reaches_universe_tail=true：" + " / ".join(reaches_tail),
            "  requires_t3_preflight=true：" + " / ".join(preflight),
        )
    )
    if not plan.data_verified:
        lines.append("WARNING: data verification was skipped; --apply is forbidden")
    if inventory is not None:
        if inventory.matches:
            counts = Counter(event.event_type for event in breakpoints)
            lines.append(
                f"INVENTORY CROSSCHECK: match (delisted={counts['delisted']}, listed={counts['listed']})"
            )
        else:
            lines.append(f"INVENTORY CROSSCHECK: mismatch missing={inventory.missing} unexpected={inventory.unexpected}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="build and print the plan (default)")
    mode.add_argument("--apply", action="store_true", help="write the reviewed plan to PostgreSQL")
    parser.add_argument("--data-root", type=Path)
    parser.add_argument(
        "--universe-file",
        type=Path,
        default=None,
        help="alternate universe for dry-run/test diagnostics only",
    )
    parser.add_argument("--notes-file", type=Path, default=DEFAULT_INVENTORY_FILE)
    parser.add_argument(
        "--crosscheck-inventory",
        action=argparse.BooleanOptionalAction,
        default=True,
    )
    parser.add_argument("--skip-data-verification", action="store_true")
    return parser


def run_cli(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    stderr: TextIO,
    plan_builder: Callable[..., ImportPlan] = build_import_plan,
) -> int:
    # Apply authorization is intentionally path-based, not hash-based.  An
    # explicit alternate is diagnostic-only and is rejected before sources,
    # DSN, or driver are touched—even when its members happen to look similar.
    if args.apply and args.universe_file is not None:
        raise UsageGateError(
            "--universe-file 僅供 dry-run／測試診斷；--apply 固定使用 canonical tw_long_tb_v1"
        )
    if args.apply and args.skip_data_verification:
        raise UsageGateError("--skip-data-verification 僅供 dry-run；--apply 一律拒絕")
    universe_file = args.universe_file or CANONICAL_UNIVERSE_FILE
    plan = plan_builder(
        source_dir=SOURCE_DIR,
        universe_file=universe_file,
        data_root=args.data_root,
        verify_data=not args.skip_data_verification,
    )
    if args.apply and len(plan.universe.members) != 300:
        raise UsageGateError("canonical apply universe 必須恰為 300 檔")
    inventory = (
        crosscheck_inventory(plan.events, args.notes_file)
        if args.crosscheck_inventory
        else None
    )
    print(_redact(render_plan(plan, dry_run=not args.apply, inventory=inventory)), file=stdout)
    if inventory is not None and not inventory.matches:
        raise InventoryMismatchError("盤點數值與匯入計畫不一致")
    if not args.apply:
        return 0
    if plan.parse_failures:
        raise UsageGateError(f"來源有 {plan.parse_failures} 筆解析失敗，拒絕 apply")
    if not plan.data_verified:
        raise UsageGateError("data_verified=false，拒絕 apply")
    dsn = os.environ.get("REGISTRY_DB_URL", "").strip()
    if not dsn:
        raise UsageGateError("REGISTRY_DB_URL 未設定，拒絕 apply")
    psycopg = _load_psycopg()
    apply_plan(lambda: psycopg.connect(dsn), plan)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return run_cli(args, stdout=sys.stdout, stderr=sys.stderr)
    except ListingMasterError as exc:
        print(_redact(str(exc)), file=sys.stderr)
        return exc.exit_code
    except Exception as exc:
        print(_redact(str(exc)), file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover - exercised through subprocess
    raise SystemExit(main())
