"""Gap-only Goodinfo dividend capture for Trial 28.

The public dividend table is the canonical source for ordinary listed issuers.
This module is deliberately narrower: it captures only explicitly requested
symbols whose public source identity is missing.  It never writes PostgreSQL,
never overwrites an existing feather, and never attempts to solve or bypass a
website security challenge.

Goodinfo does not expose a stable machine API for this page.  Operators may
therefore either provide browser-saved HTML via ``--html-dir`` or use the
polite HTTP fetcher with a browser-exported Netscape cookie jar.  A Cloudflare
challenge is detected and reported as an operator action, not automated.
"""

from __future__ import annotations

import argparse
import hashlib
import http.cookiejar
import json
import math
import re
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Mapping, Sequence

import pandas as pd


GOODINFO_URL = "https://goodinfo.tw/tw/StockDividendSchedule.asp?STOCK_ID={symbol}"
DEFAULT_SYMBOLS = ("2305", "9103", "9105")
EXPECTED_ISSUERS = {
    "2305": "全友",
    "9103": "美德醫療-DR",
    "9105": "泰金寶-DR",
}
FIXED_WINDOW = ("2013-08-19", "2024-01-01")
SCHEMA = "invest_ml.goodinfo_dividend_gap/v1"
PARSER_VERSION = 1
MIN_FETCH_DELAY_SECONDS = 12.0
_SYMBOL_RE = re.compile(r"^[0-9A-Z]{4,10}$")
_YEAR_RE = re.compile(r"(?<!\d)(\d{2,4})(?:\s*年)?(?!\d)")
_FULL_DATE_RE = re.compile(r"(?<!\d)(\d{2,4})[./-](\d{1,2})[./-](\d{1,2})(?!\d)")
_MONTH_DAY_RE = re.compile(r"(?<!\d)(\d{1,2})[./-](\d{1,2})(?!\d)")
_CHALLENGE_MARKERS = (
    "performing security verification",
    "verify you are human",
    "just a moment",
    "cf-chl-",
    "cf_chl_",
)
_MISSING = frozenset({"", "-", "--", "---", "n/a", "na", "不適用", "尚未公告"})


class GoodinfoDividendError(RuntimeError):
    """Base error for a fail-closed Goodinfo gap capture."""


class GoodinfoChallengeRequired(GoodinfoDividendError):
    """Goodinfo requires a human browser verification."""


class GoodinfoParseError(GoodinfoDividendError):
    """The captured page cannot be mapped without guessing."""


@dataclass(frozen=True)
class _Cell:
    text: str
    tag: str
    rowspan: int
    colspan: int


@dataclass(frozen=True)
class GoodinfoDividendRow:
    company_id: str
    earnings_year: int | None
    distribution_year: int
    shareholders_meeting_date: date
    ex_dividend_date: date | None
    ex_rights_date: date | None
    cash_dividend_earnings_per_share: float
    cash_dividend_capital_reserve_per_share: float
    cash_dividend_total_per_share: float
    stock_dividend_earnings_per_share: float
    stock_dividend_capital_reserve_per_share: float
    stock_dividend_total_per_share: float

    @property
    def event_date(self) -> date:
        if self.cash_dividend_total_per_share > 0:
            if self.ex_dividend_date is None:
                raise GoodinfoParseError(
                    f"{self.company_id}: cash dividend row has no ex-dividend date"
                )
            return self.ex_dividend_date
        if self.stock_dividend_total_per_share > 0:
            if self.ex_rights_date is None:
                raise GoodinfoParseError(
                    f"{self.company_id}: stock dividend row has no ex-rights date"
                )
            return self.ex_rights_date
        raise GoodinfoParseError(f"{self.company_id}: row has no dividend event")


@dataclass(frozen=True)
class ParsedGoodinfoPage:
    rows: tuple[GoodinfoDividendRow, ...]
    title: str
    issuer_name: str
    headers: tuple[str, ...]
    raw_rows: tuple[tuple[str, ...], ...]
    header_mapping: Mapping[str, int]


@dataclass(frozen=True)
class CapturedHtml:
    payload: bytes
    acquisition_method: str
    http_status: int | None
    final_url: str
    content_type: str | None
    source_path: Path | None


class _GoodinfoTableParser(HTMLParser):
    """Small dependency-free HTML table collector.

    Goodinfo pages contain layout tables, so all tables are retained and the
    dividend table is selected by semantic headers later.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[_Cell]]] = []
        self._table_stack: list[list[list[_Cell]]] = []
        self._row: list[_Cell] | None = None
        self._cell_tag: str | None = None
        self._cell_attrs: dict[str, str] = {}
        self._cell_text: list[str] = []
        self._in_title = False
        self._title_text: list[str] = []

    @property
    def title(self) -> str:
        return _clean_text(" ".join(self._title_text))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        name = tag.lower()
        if name == "title":
            self._in_title = True
            return
        if name == "table":
            self._table_stack.append([])
            return
        if not self._table_stack:
            return
        if name == "tr":
            self._row = []
        elif name in {"th", "td"} and self._row is not None:
            self._cell_tag = name
            self._cell_attrs = {key.lower(): value or "" for key, value in attrs}
            self._cell_text = []

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_text.append(data)
        if self._cell_tag is not None:
            self._cell_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        name = tag.lower()
        if name == "title":
            self._in_title = False
            return
        if name in {"th", "td"} and self._cell_tag == name and self._row is not None:
            text = _clean_text(" ".join(self._cell_text))
            self._row.append(
                _Cell(
                    text=text,
                    tag=name,
                    rowspan=_positive_span(self._cell_attrs.get("rowspan")),
                    colspan=_positive_span(self._cell_attrs.get("colspan")),
                )
            )
            self._cell_tag = None
            self._cell_attrs = {}
            self._cell_text = []
        elif name == "tr" and self._row is not None and self._table_stack:
            if self._row:
                self._table_stack[-1].append(self._row)
            self._row = None
        elif name == "table" and self._table_stack:
            table = self._table_stack.pop()
            if table:
                self.tables.append(table)

    def finish(self) -> None:
        """Commit tables left open by Goodinfo's occasionally malformed HTML."""
        if self._cell_tag is not None and self._row is not None:
            self._row.append(
                _Cell(
                    text=_clean_text(" ".join(self._cell_text)),
                    tag=self._cell_tag,
                    rowspan=_positive_span(self._cell_attrs.get("rowspan")),
                    colspan=_positive_span(self._cell_attrs.get("colspan")),
                )
            )
            self._cell_tag = None
            self._cell_attrs = {}
            self._cell_text = []
        if self._row is not None and self._table_stack:
            if self._row:
                self._table_stack[-1].append(self._row)
            self._row = None
        while self._table_stack:
            table = self._table_stack.pop()
            if table:
                self.tables.append(table)


def _positive_span(raw: str | None) -> int:
    try:
        value = int(raw or "1")
    except ValueError:
        return 1
    return max(value, 1)


def _clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", value.replace("\xa0", " ")).strip()


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_bytes(value)).hexdigest()


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def validate_symbol(value: str) -> str:
    symbol = str(value).strip().upper()
    if not _SYMBOL_RE.fullmatch(symbol):
        raise GoodinfoDividendError(f"invalid company_id: {value!r}")
    return symbol


def source_url(symbol: str) -> str:
    return GOODINFO_URL.format(symbol=validate_symbol(symbol))


def _decode_html(payload: bytes) -> str:
    for encoding in ("utf-8-sig", "big5", "cp950"):
        try:
            return payload.decode(encoding)
        except UnicodeDecodeError:
            pass
    raise GoodinfoParseError("Goodinfo HTML is neither UTF-8 nor Big5/CP950")


def _reject_challenge(html: str) -> None:
    lowered = html.lower()
    if any(marker in lowered for marker in _CHALLENGE_MARKERS):
        raise GoodinfoChallengeRequired(
            "Goodinfo security verification is active; complete it manually in a "
            "normal browser and save the resulting page HTML. The batch will not "
            "solve or bypass the challenge."
        )


def fetch_capture(
    symbol: str,
    *,
    cookie_jar: Path | None = None,
    timeout_seconds: float = 30.0,
) -> CapturedHtml:
    """Fetch one public page, optionally with a browser-exported cookie jar."""
    handlers: list[Any] = []
    if cookie_jar is not None:
        jar = http.cookiejar.MozillaCookieJar(str(cookie_jar))
        try:
            jar.load(ignore_discard=True, ignore_expires=False)
        except (OSError, http.cookiejar.LoadError) as exc:
            raise GoodinfoDividendError(f"cannot load cookie jar: {cookie_jar}") from exc
        handlers.append(urllib.request.HTTPCookieProcessor(jar))
    opener = urllib.request.build_opener(*handlers)
    request = urllib.request.Request(
        source_url(symbol),
        headers={
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "Chrome/128.0 Safari/537.36"
            ),
            "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.5",
        },
    )
    try:
        with opener.open(request, timeout=timeout_seconds) as response:
            payload = response.read()
            status = response.status
            final_url = response.geturl()
            content_type = response.headers.get("Content-Type")
    except urllib.error.HTTPError as exc:
        payload = exc.read()
        if payload:
            try:
                _reject_challenge(_decode_html(payload))
            except GoodinfoChallengeRequired:
                raise
        raise GoodinfoDividendError(f"Goodinfo HTTP error for {symbol}: {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise GoodinfoDividendError(f"Goodinfo request failed for {symbol}: {exc.reason}") from exc
    _reject_challenge(_decode_html(payload))
    return CapturedHtml(
        payload=payload,
        acquisition_method="direct_http_with_operator_cookies"
        if cookie_jar is not None
        else "direct_http",
        http_status=status,
        final_url=final_url,
        content_type=content_type,
        source_path=None,
    )


def fetch_html(
    symbol: str,
    *,
    cookie_jar: Path | None = None,
    timeout_seconds: float = 30.0,
) -> bytes:
    """Compatibility wrapper returning only the verified response bytes."""
    return fetch_capture(
        symbol,
        cookie_jar=cookie_jar,
        timeout_seconds=timeout_seconds,
    ).payload


def _expand_table(rows: Sequence[Sequence[_Cell]]) -> list[list[str]]:
    grid: dict[tuple[int, int], str] = {}
    max_col = 0
    for row_index, row in enumerate(rows):
        col = 0
        for cell in row:
            while (row_index, col) in grid:
                col += 1
            for dr in range(cell.rowspan):
                for dc in range(cell.colspan):
                    key = (row_index + dr, col + dc)
                    if key in grid:
                        raise GoodinfoParseError("overlapping rowspan/colspan in Goodinfo table")
                    grid[key] = cell.text
            col += cell.colspan
            max_col = max(max_col, col)
    return [
        [grid.get((row_index, col), "") for col in range(max_col)]
        for row_index in range(len(rows))
    ]


def _looks_like_year(value: str) -> bool:
    match = _YEAR_RE.fullmatch(_clean_text(value))
    if not match:
        return False
    year = int(match.group(1))
    return 80 <= year <= 2200


def _header_mapping(headers: Sequence[Sequence[str]], width: int) -> dict[str, int]:
    labels: list[str] = []
    for col in range(width):
        pieces: list[str] = []
        for row in headers:
            value = _clean_text(row[col]) if col < len(row) else ""
            if value and (not pieces or pieces[-1] != value):
                pieces.append(value)
        labels.append("/".join(pieces))

    mapping: dict[str, int] = {}
    for index, label in enumerate(labels):
        compact = label.replace(" ", "")
        field: str | None = None
        if "盈餘所屬年度" in compact or "股利所屬期間" in compact:
            field = "earnings_year"
        elif "股利發放年度" in compact or "股利發放期間" in compact:
            field = "distribution_year"
        elif "股東會日期" in compact:
            field = "shareholders_meeting_date"
        elif "除息交易日" in compact:
            field = "ex_dividend_date"
        elif "除權交易日" in compact:
            field = "ex_rights_date"
        elif "現金股利" in compact and "盈餘" in compact:
            field = "cash_earnings"
        elif "現金股利" in compact and "公積" in compact:
            field = "cash_reserve"
        elif "現金股利" in compact and "合計" in compact:
            field = "cash_total"
        elif "股票股利" in compact and "盈餘" in compact:
            field = "stock_earnings"
        elif "股票股利" in compact and "公積" in compact:
            field = "stock_reserve"
        elif "股票股利" in compact and "合計" in compact:
            field = "stock_total"
        if field is not None:
            if field in mapping:
                raise GoodinfoParseError(f"duplicate Goodinfo header mapping: {field}")
            mapping[field] = index

    required = {
        "distribution_year",
        "shareholders_meeting_date",
        "ex_dividend_date",
        "ex_rights_date",
        "cash_earnings",
        "cash_reserve",
        "cash_total",
        "stock_earnings",
        "stock_reserve",
        "stock_total",
    }
    missing = sorted(required - set(mapping))
    if missing:
        raise GoodinfoParseError(
            "Goodinfo dividend table is missing required semantic headers: "
            + ", ".join(missing)
        )
    return mapping


def _parse_year(value: str, *, required: bool) -> int | None:
    match = _YEAR_RE.search(_clean_text(value))
    if not match:
        if required:
            raise GoodinfoParseError(f"cannot parse dividend year: {value!r}")
        return None
    year = int(match.group(1))
    if year < 1911:
        year += 1911
    if not 1900 <= year <= 2200:
        raise GoodinfoParseError(f"dividend year is outside range: {value!r}")
    return year


def _parse_date(value: str, *, default_year: int, required: bool) -> date | None:
    text = _clean_text(value).lower()
    if text in _MISSING:
        if required:
            raise GoodinfoParseError("required Goodinfo date is blank")
        return None
    match = _FULL_DATE_RE.search(text)
    if match:
        year, month, day = map(int, match.groups())
        if year < 100:
            year += (default_year // 100) * 100
            if year > default_year + 1:
                year -= 100
        elif year < 1911:
            year += 1911
    else:
        match = _MONTH_DAY_RE.search(text)
        if not match:
            if required:
                raise GoodinfoParseError(f"cannot parse Goodinfo date: {value!r}")
            return None
        year = default_year
        month, day = map(int, match.groups())
    try:
        return date(year, month, day)
    except ValueError as exc:
        raise GoodinfoParseError(f"invalid Goodinfo date: {value!r}") from exc


def _parse_number(value: str) -> float:
    text = _clean_text(value).lower()
    if text in _MISSING:
        return 0.0
    text = text.replace(",", "").replace("元", "").replace("股", "")
    match = re.search(r"[-+]?\d+(?:\.\d+)?", text)
    if not match:
        raise GoodinfoParseError(f"cannot parse Goodinfo dividend value: {value!r}")
    number = float(match.group(0))
    if not math.isfinite(number) or number < 0:
        raise GoodinfoParseError(f"invalid Goodinfo dividend value: {value!r}")
    return 0.0 if number == 0 else number


def parse_page(
    payload: bytes,
    symbol: str,
    *,
    expected_issuer_name: str | None = None,
) -> ParsedGoodinfoPage:
    """Parse a captured Goodinfo dividend schedule without positional guessing."""
    company_id = validate_symbol(symbol)
    html = _decode_html(payload)
    _reject_challenge(html)
    parser = _GoodinfoTableParser()
    parser.feed(html)
    parser.close()
    parser.finish()
    title = parser.title
    if not re.search(rf"(?<![0-9A-Z]){re.escape(company_id)}(?![0-9A-Z])", html):
        raise GoodinfoParseError(f"Goodinfo page does not identify issuer {company_id}")
    issuer_name = expected_issuer_name or EXPECTED_ISSUERS.get(company_id)
    if not issuer_name:
        raise GoodinfoParseError(
            f"expected issuer name is required for unsupported company_id {company_id}"
        )
    if _clean_text(issuer_name) not in _clean_text(html):
        raise GoodinfoParseError(
            f"Goodinfo page issuer name does not match {company_id}: {issuer_name}"
        )

    candidates: list[tuple[list[list[str]], int]] = []
    for raw_table in parser.tables:
        grid = _expand_table(raw_table)
        flattened = " ".join(value for row in grid for value in row)
        compact = flattened.replace(" ", "")
        if "現金股利" not in compact or "除息交易日" not in compact:
            continue
        first_data = next(
            (
                index
                for index, row in enumerate(grid)
                if len(row) >= 2 and _looks_like_year(row[0]) and _looks_like_year(row[1])
            ),
            -1,
        )
        if first_data >= 1:
            candidates.append((grid, first_data))
    if len(candidates) != 1:
        raise GoodinfoParseError(
            f"expected exactly one Goodinfo dividend table, found {len(candidates)}"
        )

    grid, first_data = candidates[0]
    headers = grid[:first_data]
    mapping = _header_mapping(headers, len(grid[first_data]))
    records: list[GoodinfoDividendRow] = []
    positive_rows_without_meeting: list[int] = []
    for row_index, values in enumerate(grid[first_data:], start=first_data + 1):
        if not values or not _looks_like_year(values[0]):
            continue
        distribution_year = _parse_year(
            values[mapping["distribution_year"]], required=True
        )
        assert distribution_year is not None
        earnings_year = (
            _parse_year(values[mapping["earnings_year"]], required=False)
            if "earnings_year" in mapping
            else None
        )
        ex_dividend = _parse_date(
            values[mapping["ex_dividend_date"]],
            default_year=distribution_year,
            required=False,
        )
        ex_rights = _parse_date(
            values[mapping["ex_rights_date"]],
            default_year=distribution_year,
            required=False,
        )
        cash_earnings = _parse_number(values[mapping["cash_earnings"]])
        cash_reserve = _parse_number(values[mapping["cash_reserve"]])
        cash_total = _parse_number(values[mapping["cash_total"]])
        stock_earnings = _parse_number(values[mapping["stock_earnings"]])
        stock_reserve = _parse_number(values[mapping["stock_reserve"]])
        stock_total = _parse_number(values[mapping["stock_total"]])
        if not math.isclose(cash_earnings + cash_reserve, cash_total, abs_tol=1e-6):
            raise GoodinfoParseError(
                f"{company_id} row {row_index}: cash dividend components do not sum"
            )
        if not math.isclose(stock_earnings + stock_reserve, stock_total, abs_tol=1e-6):
            raise GoodinfoParseError(
                f"{company_id} row {row_index}: stock dividend components do not sum"
            )
        if cash_total == 0 and stock_total == 0:
            continue
        meeting_raw = _clean_text(values[mapping["shareholders_meeting_date"]]).lower()
        if meeting_raw in _MISSING:
            positive_rows_without_meeting.append(distribution_year)
            continue
        meeting = _parse_date(
            values[mapping["shareholders_meeting_date"]],
            default_year=distribution_year,
            required=True,
        )
        assert meeting is not None
        record = GoodinfoDividendRow(
            company_id=company_id,
            earnings_year=earnings_year,
            distribution_year=distribution_year,
            shareholders_meeting_date=meeting,
            ex_dividend_date=ex_dividend,
            ex_rights_date=ex_rights,
            cash_dividend_earnings_per_share=cash_earnings,
            cash_dividend_capital_reserve_per_share=cash_reserve,
            cash_dividend_total_per_share=cash_total,
            stock_dividend_earnings_per_share=stock_earnings,
            stock_dividend_capital_reserve_per_share=stock_reserve,
            stock_dividend_total_per_share=stock_total,
        )
        if record.shareholders_meeting_date > record.event_date:
            raise GoodinfoParseError(
                f"{company_id} row {row_index}: PIT proxy is after event date"
            )
        records.append(record)
    if positive_rows_without_meeting:
        raise GoodinfoParseError(
            f"{company_id}: positive dividend rows have no shareholders meeting "
            f"date for distribution years {sorted(set(positive_rows_without_meeting))}"
        )
    keys = [(record.event_date, record.shareholders_meeting_date) for record in records]
    if len(keys) != len(set(keys)):
        raise GoodinfoParseError(f"{company_id}: duplicate event/PIT natural key")
    ordered = tuple(
        sorted(records, key=lambda item: (item.event_date, item.shareholders_meeting_date))
    )
    header_labels: list[str] = []
    for col in range(len(grid[first_data])):
        pieces: list[str] = []
        for header in headers:
            value = _clean_text(header[col]) if col < len(header) else ""
            if value and (not pieces or pieces[-1] != value):
                pieces.append(value)
        header_labels.append("/".join(pieces))
    return ParsedGoodinfoPage(
        rows=ordered,
        title=title,
        issuer_name=issuer_name,
        headers=tuple(header_labels),
        raw_rows=tuple(tuple(value for value in row) for row in grid[first_data:]),
        header_mapping=dict(sorted(mapping.items())),
    )


def parse_html(
    payload: bytes,
    symbol: str,
    *,
    expected_issuer_name: str | None = None,
) -> list[GoodinfoDividendRow]:
    """Return parsed rows for callers that do not need page-level provenance."""
    return list(
        parse_page(
            payload,
            symbol,
            expected_issuer_name=expected_issuer_name,
        ).rows
    )


def _iso_or_none(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _git_head() -> str | None:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=Path(__file__).resolve().parents[2],
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    value = result.stdout.strip()
    return value if re.fullmatch(r"[0-9a-f]{40}", value) else None


def build_feather(
    rows: Sequence[GoodinfoDividendRow],
    *,
    symbol: str,
    raw_sha256: str,
    url: str,
    window: tuple[str, str] = FIXED_WINDOW,
) -> pd.DataFrame:
    company_id = validate_symbol(symbol)
    lo = pd.Timestamp(window[0], tz="UTC")
    hi = pd.Timestamp(window[1], tz="UTC")
    projected: list[dict[str, Any]] = []
    for row in rows:
        if row.company_id != company_id:
            raise GoodinfoDividendError("Goodinfo row escaped the exact company_id")
        meeting = pd.Timestamp(row.shareholders_meeting_date, tz="UTC")
        # The page exposes only a calendar date, not a publication timestamp.
        # Advancing one calendar day makes same-day trading impossible; align_pit
        # then maps weekends/holidays to the next available trading bar.
        pit = meeting + pd.Timedelta(days=1)
        if not (lo <= pit < hi):
            continue
        event = pd.Timestamp(row.event_date, tz="UTC")
        if pit > event:
            raise GoodinfoDividendError(
                f"{company_id}: conservative PIT availability is after event date"
            )
        projected.append(
            {
                "date": event,
                "timestamp": int(event.timestamp()),
                "symbol": company_id,
                "timeframe": "event",
                "announce_date": pit,
                "cash_dividend_earnings_per_share": row.cash_dividend_earnings_per_share,
                "cash_dividend_capital_reserve_per_share": (
                    row.cash_dividend_capital_reserve_per_share
                ),
                "cash_dividend_total_per_share": row.cash_dividend_total_per_share,
                "stock_dividend_earnings_per_share": row.stock_dividend_earnings_per_share,
                "stock_dividend_capital_reserve_per_share": (
                    row.stock_dividend_capital_reserve_per_share
                ),
                "stock_dividend_total_per_share": row.stock_dividend_total_per_share,
                "ex_dividend_date": pd.Timestamp(row.ex_dividend_date, tz="UTC")
                if row.ex_dividend_date
                else pd.NaT,
                "ex_rights_date": pd.Timestamp(row.ex_rights_date, tz="UTC")
                if row.ex_rights_date
                else pd.NaT,
                "shareholders_meeting_date": meeting,
                "dividend_period_raw": str(row.earnings_year)
                if row.earnings_year is not None
                else None,
                "source_provider": "goodinfo",
                "source_url": url,
                "source_sha256": raw_sha256,
                "pit_basis": "shareholders_meeting_date_plus_one_day",
            }
        )
    frame = pd.DataFrame(projected)
    if frame.empty:
        frame = pd.DataFrame(
            {
                "date": pd.Series([], dtype="datetime64[ns, UTC]"),
                "timestamp": pd.Series([], dtype="int64"),
                "symbol": pd.Series([], dtype="str"),
                "timeframe": pd.Series([], dtype="str"),
                "announce_date": pd.Series([], dtype="datetime64[ns, UTC]"),
                "cash_dividend_earnings_per_share": pd.Series([], dtype="float64"),
                "source_provider": pd.Series([], dtype="str"),
                "source_url": pd.Series([], dtype="str"),
                "source_sha256": pd.Series([], dtype="str"),
                "pit_basis": pd.Series([], dtype="str"),
            }
        )
    else:
        frame = frame.sort_values(["date", "announce_date"]).reset_index(drop=True)
        if frame["date"].duplicated().any():
            raise GoodinfoDividendError(f"{company_id}: duplicate canonical event date")
    return frame


def build_manifest(
    *,
    symbol: str,
    source_path: Path,
    raw_sha256: str,
    page: ParsedGoodinfoPage,
    frame: pd.DataFrame,
    retrieved_at: datetime,
    capture: CapturedHtml,
    window: tuple[str, str] = FIXED_WINDOW,
) -> dict[str, Any]:
    company_id = validate_symbol(symbol)
    if retrieved_at.tzinfo is None:
        raise GoodinfoDividendError("retrieved_at must be timezone-aware")
    event_projection = [
        {
            "date": pd.Timestamp(item.date).date().isoformat(),
            "announce_date": pd.Timestamp(item.announce_date).date().isoformat(),
            "cash_dividend_earnings_per_share": float(
                item.cash_dividend_earnings_per_share
            ),
        }
        for item in frame.itertuples(index=False)
    ]
    manifest: dict[str, Any] = {
        "schema": SCHEMA,
        "parser_version": PARSER_VERSION,
        "company_id": company_id,
        "source_url": source_url(company_id),
        "source_file": str(source_path),
        "source_sha256": raw_sha256,
        "retrieved_at": retrieved_at.astimezone(timezone.utc).isoformat(),
        "acquisition": {
            "method": capture.acquisition_method,
            "http_status": capture.http_status,
            "final_url": capture.final_url,
            "content_type": capture.content_type,
            "original_path": str(capture.source_path) if capture.source_path else None,
        },
        "page": {
            "title": page.title,
            "issuer_name": page.issuer_name,
            "headers": list(page.headers),
            "raw_row_count": len(page.raw_rows),
            "raw_rows": [list(row) for row in page.raw_rows],
            "semantic_selector": (
                "unique table containing 現金股利 and 除息交易日 with two leading year columns"
            ),
            "header_mapping": dict(page.header_mapping),
        },
        "parser": {
            "version": PARSER_VERSION,
            "source_sha256": file_sha256(Path(__file__)),
            "git_sha": _git_head(),
            "accepted_encodings": ["utf-8-sig", "big5", "cp950"],
        },
        "window": list(window),
        "clock_basis": "shareholders_meeting_date_plus_one_day",
        "parsed_history_rows": len(page.rows),
        "event_count": len(frame),
        "zero_events": frame.empty,
        "event_projection_sha256": canonical_sha256(event_projection),
        "challenge_bypassed": False,
    }
    manifest["manifest_sha256"] = canonical_sha256(manifest)
    validate_manifest(manifest, expected_symbol=company_id, verify_source=False)
    return manifest


def validate_manifest(
    manifest: Mapping[str, Any],
    *,
    expected_symbol: str | None = None,
    verify_source: bool = True,
) -> None:
    if manifest.get("schema") != SCHEMA or manifest.get("parser_version") != PARSER_VERSION:
        raise GoodinfoDividendError("Goodinfo manifest schema/version mismatch")
    symbol = validate_symbol(str(manifest.get("company_id", "")))
    if expected_symbol is not None and symbol != validate_symbol(expected_symbol):
        raise GoodinfoDividendError("Goodinfo manifest company_id mismatch")
    if manifest.get("source_url") != source_url(symbol):
        raise GoodinfoDividendError("Goodinfo manifest URL mismatch")
    if manifest.get("window") != list(FIXED_WINDOW):
        raise GoodinfoDividendError("Goodinfo manifest window mismatch")
    if manifest.get("clock_basis") != "shareholders_meeting_date_plus_one_day":
        raise GoodinfoDividendError("Goodinfo manifest PIT basis mismatch")
    if manifest.get("challenge_bypassed") is not False:
        raise GoodinfoDividendError("Goodinfo challenge boundary changed")
    digest = manifest.get("manifest_sha256")
    payload = {key: value for key, value in manifest.items() if key != "manifest_sha256"}
    if digest != canonical_sha256(payload):
        raise GoodinfoDividendError("Goodinfo manifest digest mismatch")
    for key in ("source_sha256", "event_projection_sha256"):
        if not re.fullmatch(r"[0-9a-f]{64}", str(manifest.get(key, ""))):
            raise GoodinfoDividendError(f"Goodinfo manifest {key} is invalid")
    if verify_source:
        source_file = Path(str(manifest.get("source_file", "")))
        if not source_file.is_file():
            raise GoodinfoDividendError(
                f"Goodinfo raw source is missing: {source_file}"
            )
        if file_sha256(source_file) != manifest["source_sha256"]:
            raise GoodinfoDividendError("Goodinfo raw source digest mismatch")
    event_count = manifest.get("event_count")
    if not isinstance(event_count, int) or event_count < 0:
        raise GoodinfoDividendError("Goodinfo manifest event_count is invalid")
    if manifest.get("zero_events") is not (event_count == 0):
        raise GoodinfoDividendError("Goodinfo zero-event state is inconsistent")
    acquisition = manifest.get("acquisition")
    if not isinstance(acquisition, Mapping) or acquisition.get("method") not in {
        "manual_browser_save",
        "direct_http",
        "direct_http_with_operator_cookies",
    }:
        raise GoodinfoDividendError("Goodinfo acquisition provenance is invalid")
    if acquisition.get("final_url") != source_url(symbol):
        raise GoodinfoDividendError("Goodinfo final URL mismatch")
    if acquisition.get("method").startswith("direct_http") and acquisition.get(
        "http_status"
    ) != 200:
        raise GoodinfoDividendError("Goodinfo direct HTTP status is not 200")
    page = manifest.get("page")
    if (
        not isinstance(page, Mapping)
        or not page.get("title")
        or not page.get("issuer_name")
        or not isinstance(page.get("headers"), list)
        or not isinstance(page.get("header_mapping"), Mapping)
        or not isinstance(page.get("raw_rows"), list)
        or page.get("raw_row_count") != len(page.get("raw_rows"))
    ):
        raise GoodinfoDividendError("Goodinfo page provenance is incomplete")


def zero_event_attestation(
    manifest: Mapping[str, Any], *, locator: str | None = None
) -> dict[str, Any]:
    validate_manifest(manifest)
    if manifest["zero_events"] is not True:
        raise GoodinfoDividendError("positive Goodinfo manifest is not a zero attestation")
    return {
        "locator": locator or f"goodinfo://{manifest['company_id']}",
        "sha256": manifest["manifest_sha256"],
        "zero_events": True,
        "window": list(FIXED_WINDOW),
        "attestation": dict(manifest),
    }


def _write_exclusive_bytes(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as handle:
            handle.write(payload)
    except FileExistsError as exc:
        raise GoodinfoDividendError(f"refusing to overwrite: {path}") from exc


def _write_exclusive_json(path: Path, value: Mapping[str, Any]) -> None:
    _write_exclusive_bytes(path, _canonical_bytes(value) + b"\n")


def stage_symbol(
    symbol: str,
    *,
    capture: CapturedHtml,
    output_dir: Path,
    retrieved_at: datetime,
    expected_issuer_name: str | None = None,
) -> dict[str, Any]:
    company_id = validate_symbol(symbol)
    digest = hashlib.sha256(capture.payload).hexdigest()
    page = parse_page(
        capture.payload,
        company_id,
        expected_issuer_name=expected_issuer_name,
    )
    frame = build_feather(
        page.rows,
        symbol=company_id,
        raw_sha256=digest,
        url=source_url(company_id),
    )
    if frame.empty and not page.rows:
        raise GoodinfoParseError(
            f"{company_id}: an empty/unsupported page is not zero-event evidence"
        )
    raw_path = output_dir / "raw" / f"{company_id}.html"
    manifest = build_manifest(
        symbol=company_id,
        source_path=raw_path.resolve(),
        raw_sha256=digest,
        page=page,
        frame=frame,
        retrieved_at=retrieved_at,
        capture=capture,
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    feather_path = output_dir / f"{company_id}.feather"
    manifest_path = output_dir / f"{company_id}.goodinfo.json"
    if raw_path.exists() or feather_path.exists() or manifest_path.exists():
        raise GoodinfoDividendError(f"staged output already exists for {company_id}")
    written: list[Path] = []
    try:
        _write_exclusive_bytes(raw_path, capture.payload)
        written.append(raw_path)
        validate_manifest(manifest, expected_symbol=company_id)
        frame.to_feather(feather_path)
        written.append(feather_path)
        _write_exclusive_json(manifest_path, manifest)
        written.append(manifest_path)
    except Exception:
        for path in written:
            path.unlink(missing_ok=True)
        raise
    return manifest


def publish_staged(
    symbols: Sequence[str], *, stage_dir: Path, data_root: Path
) -> list[Path]:
    """Publish gap-only feather/sidecar pairs; existing targets fail closed."""
    target_dir = data_root / "dividends"
    targets: list[Path] = []
    staged: list[tuple[Path, Path]] = []
    for raw_symbol in symbols:
        symbol = validate_symbol(raw_symbol)
        source_feather = stage_dir / f"{symbol}.feather"
        source_manifest = stage_dir / f"{symbol}.goodinfo.json"
        if not source_feather.is_file() or not source_manifest.is_file():
            raise GoodinfoDividendError(f"staged pair is incomplete for {symbol}")
        manifest = json.loads(source_manifest.read_text(encoding="utf-8"))
        validate_manifest(manifest, expected_symbol=symbol)
        frame = pd.read_feather(source_feather)
        if len(frame) != manifest["event_count"]:
            raise GoodinfoDividendError(f"staged event count mismatch for {symbol}")
        for target in (
            target_dir / f"{symbol}.feather",
            target_dir / f"{symbol}.goodinfo.json",
        ):
            if target.exists():
                raise GoodinfoDividendError(f"refusing to overwrite existing target: {target}")
        staged.append((source_feather, target_dir / f"{symbol}.feather"))
        staged.append((source_manifest, target_dir / f"{symbol}.goodinfo.json"))
    written: list[Path] = []
    try:
        for source, target in staged:
            _write_exclusive_bytes(target, source.read_bytes())
            written.append(target)
    except Exception:
        for target in written:
            target.unlink(missing_ok=True)
        raise
    targets.extend(written)
    return targets


def _load_capture(
    symbol: str, html_dir: Path | None, cookie_jar: Path | None
) -> CapturedHtml:
    if html_dir is not None:
        path = html_dir / f"{symbol}.html"
        if not path.is_file():
            raise GoodinfoDividendError(f"captured HTML is missing: {path}")
        payload = path.read_bytes()
        _reject_challenge(_decode_html(payload))
        return CapturedHtml(
            payload=payload,
            acquisition_method="manual_browser_save",
            http_status=None,
            final_url=source_url(symbol),
            content_type="text/html (browser-saved)",
            source_path=path,
        )
    return fetch_capture(symbol, cookie_jar=cookie_jar)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", nargs="+", default=list(DEFAULT_SYMBOLS))
    parser.add_argument("--html-dir", type=Path)
    parser.add_argument("--cookie-jar", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--data-root", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--fetch-delay", type=float, default=MIN_FETCH_DELAY_SECONDS)
    args = parser.parse_args(argv)
    symbols = tuple(validate_symbol(value) for value in args.symbols)
    if len(symbols) != len(set(symbols)):
        raise GoodinfoDividendError("duplicate company_id in --symbols")
    if args.apply and args.data_root is None:
        raise GoodinfoDividendError("--apply requires --data-root")
    if args.html_dir is None and args.fetch_delay < MIN_FETCH_DELAY_SECONDS:
        raise GoodinfoDividendError(
            f"live fetch delay must be at least {MIN_FETCH_DELAY_SECONDS:g} seconds"
        )

    results: list[dict[str, Any]] = []
    for position, symbol in enumerate(symbols):
        if position and args.html_dir is None:
            time.sleep(args.fetch_delay)
        capture = _load_capture(symbol, args.html_dir, args.cookie_jar)
        results.append(
            stage_symbol(
                symbol,
                capture=capture,
                output_dir=args.output_dir,
                retrieved_at=datetime.now(timezone.utc),
                expected_issuer_name=EXPECTED_ISSUERS.get(symbol),
            )
        )
    published: list[str] = []
    if args.apply:
        assert args.data_root is not None
        published = [
            str(path)
            for path in publish_staged(symbols, stage_dir=args.output_dir, data_root=args.data_root)
        ]
    print(
        json.dumps(
            {
                "decision": "staged",
                "symbols": list(symbols),
                "event_counts": {
                    item["company_id"]: item["event_count"] for item in results
                },
                "published": published,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
