"""Fail-closed tests for the Trial 28 Goodinfo dividend gap batch."""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

from invest_ml.data import goodinfo_dividends as goodinfo
from invest_ml.train.run_trial28_financial_eligibility import (
    DIVIDEND_USER_RULING_PATH,
    _goodinfo_zero_dividend_attestations,
    _user_dividend_attestations,
)


def _html(*, year: int = 2021, meeting: str = "2021/06/15") -> bytes:
    earnings_year = year - 1
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><title>9105 泰金寶-DR 股利政策</title></head>
<body><h1>9105 泰金寶-DR</h1>
<table class="std_tbl" id="dividend-history">
  <tr>
    <th rowspan="2">盈餘所屬年度</th><th rowspan="2">股利發放年度</th>
    <th rowspan="2">股東會日期</th><th rowspan="2">除息交易日</th>
    <th rowspan="2">除權交易日</th>
    <th colspan="3">現金股利</th><th colspan="3">股票股利</th>
  </tr>
  <tr><th>盈餘</th><th>公積</th><th>合計</th><th>盈餘</th><th>公積</th><th>合計</th></tr>
  <tr><td>{earnings_year}</td><td>{year}</td><td>{meeting}</td>
      <td>{year}/07/01</td><td>-</td>
      <td>1.25</td><td>0</td><td>1.25</td>
      <td>0</td><td>0</td><td>0</td></tr>
</table>
<script src="/cdn-cgi/challenge-platform/scripts/precursor/main.js"></script>
</body></html>""".encode("utf-8")


def _capture(payload: bytes) -> goodinfo.CapturedHtml:
    return goodinfo.CapturedHtml(
        payload=payload,
        acquisition_method="manual_browser_save",
        http_status=None,
        final_url=goodinfo.source_url("9105"),
        content_type="text/html (browser-saved)",
        source_path=Path("/operator/9105.html"),
    )


def test_parse_goodinfo_semantic_headers_and_conservative_pit() -> None:
    page = goodinfo.parse_page(_html(), "9105")
    assert page.issuer_name == "泰金寶-DR"
    assert len(page.rows) == 1
    assert page.rows[0].cash_dividend_earnings_per_share == 1.25

    frame = goodinfo.build_feather(
        page.rows,
        symbol="9105",
        raw_sha256="a" * 64,
        url=goodinfo.source_url("9105"),
    )
    assert frame.loc[0, "date"] == pd.Timestamp("2021-07-01", tz="UTC")
    assert frame.loc[0, "announce_date"] == pd.Timestamp("2021-06-16", tz="UTC")
    assert frame.loc[0, "pit_basis"] == "shareholders_meeting_date_plus_one_day"


def test_parse_current_goodinfo_period_headers_and_short_dates() -> None:
    payload = (
        _html(meeting="'21/06/15")
        .replace("盈餘所屬年度".encode(), "股利所屬期間".encode())
        .replace("股利發放年度".encode(), "股利發放期間".encode())
        .replace(b"2021/07/01", b"'21/07/01")
    )
    page = goodinfo.parse_page(payload, "9105")
    assert page.rows[0].shareholders_meeting_date.isoformat() == "2021-06-15"
    assert page.rows[0].ex_dividend_date is not None
    assert page.rows[0].ex_dividend_date.isoformat() == "2021-07-01"


def test_parse_goodinfo_table_missing_closing_tag() -> None:
    payload = _html().replace(b"</table>", b"", 1)
    page = goodinfo.parse_page(payload, "9105")
    assert len(page.rows) == 1


def test_challenge_and_wrong_issuer_fail_closed() -> None:
    with pytest.raises(goodinfo.GoodinfoChallengeRequired):
        goodinfo.parse_html(b"<title>Just a moment...</title>cf-chl-", "9105")

    wrong = _html().replace("泰金寶-DR".encode(), "錯誤公司".encode())
    with pytest.raises(goodinfo.GoodinfoParseError, match="issuer name"):
        goodinfo.parse_html(wrong, "9105")


def test_missing_meeting_date_is_not_replaced_by_ex_date() -> None:
    with pytest.raises(
        goodinfo.GoodinfoParseError,
        match="positive dividend rows have no shareholders meeting date",
    ):
        goodinfo.parse_html(_html(meeting="-"), "9105")


def test_stage_preserves_raw_html_and_hash_bound_manifest(tmp_path: Path) -> None:
    payload = _html()
    manifest = goodinfo.stage_symbol(
        "9105",
        capture=_capture(payload),
        output_dir=tmp_path,
        retrieved_at=datetime(2026, 9, 19, tzinfo=timezone.utc),
    )

    assert (tmp_path / "raw/9105.html").read_bytes() == payload
    assert manifest["event_count"] == 1
    assert manifest["zero_events"] is False
    assert manifest["page"]["issuer_name"] == "泰金寶-DR"
    assert manifest["acquisition"]["method"] == "manual_browser_save"
    goodinfo.validate_manifest(manifest, expected_symbol="9105")

    changed = copy.deepcopy(manifest)
    changed["page"]["raw_rows"][0][0] = "tampered"
    with pytest.raises(goodinfo.GoodinfoDividendError, match="digest"):
        goodinfo.validate_manifest(changed, expected_symbol="9105")


def test_outside_window_history_can_attest_zero_but_empty_page_cannot(
    tmp_path: Path,
) -> None:
    manifest = goodinfo.stage_symbol(
        "9105",
        capture=_capture(_html(year=2012, meeting="2012/06/15")),
        output_dir=tmp_path,
        retrieved_at=datetime(2026, 9, 19, tzinfo=timezone.utc),
    )
    assert manifest["parsed_history_rows"] == 1
    assert manifest["event_count"] == 0
    attestation = goodinfo.zero_event_attestation(manifest)
    assert attestation["zero_events"] is True

    empty = _html().replace(b"1.25</td><td>0</td><td>1.25", b"0</td><td>0</td><td>0")
    with pytest.raises(goodinfo.GoodinfoParseError, match="not zero-event evidence"):
        goodinfo.stage_symbol(
            "9105",
            capture=_capture(empty),
            output_dir=tmp_path / "empty",
            retrieved_at=datetime(2026, 9, 19, tzinfo=timezone.utc),
        )


def test_publish_is_gap_only_and_runner_reads_zero_sidecar(tmp_path: Path) -> None:
    stage = tmp_path / "stage"
    data_root = tmp_path / "data"
    manifest = goodinfo.stage_symbol(
        "9105",
        capture=_capture(_html(year=2012, meeting="2012/06/15")),
        output_dir=stage,
        retrieved_at=datetime(2026, 9, 19, tzinfo=timezone.utc),
    )
    written = goodinfo.publish_staged(["9105"], stage_dir=stage, data_root=data_root)
    assert {path.name for path in written} == {"9105.feather", "9105.goodinfo.json"}
    attestations = _goodinfo_zero_dividend_attestations(data_root, ["9105"])
    assert attestations["9105"]["sha256"] == manifest["manifest_sha256"]

    with pytest.raises(goodinfo.GoodinfoDividendError, match="overwrite"):
        goodinfo.publish_staged(["9105"], stage_dir=stage, data_root=data_root)


def test_user_ruling_keeps_dr_symbols_as_nan_and_attests_2305_zero() -> None:
    zero, retained_nan = _user_dividend_attestations(
        DIVIDEND_USER_RULING_PATH, ["2305", "9103", "9105"]
    )
    assert set(zero) == {"2305"}
    assert zero["2305"]["zero_events"] is True
    assert set(retained_nan) == {"9103", "9105"}
    assert all(row["feature_value"] == "nan" for row in retained_nan.values())
