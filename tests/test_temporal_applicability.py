from __future__ import annotations

import copy
import hashlib
from pathlib import Path

import pytest

from invest_ml.train import temporal_applicability as A


def _members() -> list[str]:
    return [str(value) for value in range(1000, 1300)]


def _digest_members(members: list[str]) -> str:
    return hashlib.sha256("\n".join(sorted(members)).encode("utf-8")).hexdigest()


def _fixture(tmp_path: Path):
    members = _members()
    evidence = tmp_path / "listing-source.csv"
    evidence.write_text("symbol,event\n1000,listed\n", encoding="utf-8")
    evidence_sha = hashlib.sha256(evidence.read_bytes()).hexdigest()
    windowed = {
        symbol: {
            "price": {"first": "2014-06-02", "last": "2021-12-31", "rows": 10},
            "financial_statements": {
                "first": "2014-08-15",
                "last": "2021-11-15",
                "rows": 20,
            },
        }
        for symbol in members
    }
    payload = A.build_manifest(
        universe={
            "name": "fixture",
            "members": members,
            "members_sha256": _digest_members(members),
            "artifact_path": "universe/fixture.json",
            "artifact_sha256": "a" * 64,
        },
        windows={
            "readiness": ["2014-06-01", "2022-01-01"],
            "train": ["2015-01-01", "2021-01-01"],
            "select": ["2021-02-01", "2022-01-01"],
        },
        sources=["financial_statements"],
        windowed_sources=windowed,
        source_availability={"financial_statements": ["2008-04-22", "2026-07-21"]},
        listing_events=[],
        evidence_files=[
            {
                "path": evidence.relative_to(tmp_path).as_posix(),
                "locator": "row[2]",
                "sha256": evidence_sha,
                "provenance": "fixture",
            }
        ],
        created_at="2026-09-10T00:00:00Z",
    )
    return members, payload


def test_lifecycle_statuses_are_closed_and_price_absence_does_not_prove_nonexistence() -> None:
    window = ["2014-06-01", "2022-01-01"]
    cases = {
        "pre_window_delisted": A.classify_lifecycle(
            "1000",
            evaluation_window=window,
            price_entry=None,
            listing_events=[{"symbol": "1000", "event_type": "delisted", "event_date": "2012-01-01"}],
        ),
        "post_window_listed": A.classify_lifecycle(
            "1001",
            evaluation_window=window,
            price_entry=None,
            listing_events=[{"symbol": "1001", "event_type": "listed", "event_date": "2023-01-01"}],
        ),
        "listed_during_window": A.classify_lifecycle(
            "1002",
            evaluation_window=window,
            price_entry=None,
            listing_events=[{"symbol": "1002", "event_type": "listed", "event_date": "2021-03-01"}],
        ),
        "tradable_overlap": A.classify_lifecycle(
            "1003",
            evaluation_window=window,
            price_entry={"first": "2016-01-01", "last": "2019-01-01"},
            listing_events=[],
        ),
        "unverifiable": A.classify_lifecycle(
            "1004", evaluation_window=window, price_entry=None, listing_events=[]
        ),
    }

    assert {row["status"] for row in cases.values()} == A.LIFECYCLE_STATUSES
    assert cases["unverifiable"]["effective_interval"] is None


def test_source_statuses_and_interval_intersection_are_closed() -> None:
    base = {
        "symbol": "1000",
        "status": "tradable_overlap",
        "evaluation_window": ["2014-06-01", "2022-01-01"],
        "effective_interval": ["2015-01-01", "2020-01-01"],
    }
    applicable = A.classify_source(
        base,
        source="x",
        source_entry={"first": "2016-01-01", "last": "2018-12-31", "rows": 3},
        source_availability=["2014-01-01", "2021-01-01"],
    )
    zero = A.classify_source(
        base,
        source="x",
        source_entry=None,
        source_availability=["2014-01-01", "2021-01-01"],
        zero_activity_attested=True,
    )
    missing = A.classify_source(
        base,
        source="x",
        source_entry=None,
        source_availability=["2014-01-01", "2021-01-01"],
    )
    unknown = A.classify_source(
        base, source="x", source_entry=None, source_availability=None
    )
    no_life = dict(base, status="pre_window_delisted", effective_interval=None)
    not_started = A.classify_source(
        no_life,
        source="x",
        source_entry=None,
        source_availability=["2014-01-01", "2021-01-01"],
    )

    assert {row["status"] for row in [applicable, zero, missing, unknown, not_started]} == A.SOURCE_STATUSES
    assert applicable["effective_interval"] == ["2015-01-01", "2020-01-01"]
    assert not_started["effective_interval"] is None


def test_financial_activation_lag_delays_late_listing_denominator() -> None:
    lifecycle = A.classify_lifecycle(
        "1000",
        evaluation_window=["2014-06-01", "2022-01-01"],
        price_entry={"first": "2021-03-25", "last": "2021-12-31"},
        listing_events=[
            {
                "symbol": "1000",
                "event_type": "listed",
                "event_date": "2021-03-25",
                "provenance": "exchange_listing_master",
            }
        ],
    )
    source = A.classify_source(
        lifecycle,
        source="financial_statements",
        source_entry=None,
        source_availability=["2008-04-22", "2026-07-21"],
        activation_lag_days=500,
    )

    assert source["eligible_from"] == "2022-08-07"
    assert source["effective_interval"] is None
    assert source["status"] == "source_not_started"


def test_manifest_validates_frozen_product_hashes_and_evidence(tmp_path: Path) -> None:
    members, payload = _fixture(tmp_path)
    A.validate_manifest(payload, expected_members=members, repo_root=tmp_path)
    result = A.evaluate_manifest(payload, expected_members=members, repo_root=tmp_path)

    assert result["ok"] is True
    assert result["pass_ceiling"] == "qualified_pass"
    assert len(payload["lifecycle"]) == 300
    assert len(payload["source_applicability"]) == 300


@pytest.mark.parametrize("mutation", ["member", "hash", "status", "source_row", "evidence"])
def test_manifest_mutations_fail_closed(tmp_path: Path, mutation: str) -> None:
    members, payload = _fixture(tmp_path)
    changed = copy.deepcopy(payload)
    if mutation == "member":
        changed["universe"]["members"].pop()
    elif mutation == "hash":
        changed["candidate_symbols_sha256"] = "0" * 64
    elif mutation == "status":
        changed["lifecycle"][0]["status"] = "excluded"
    elif mutation == "source_row":
        changed["source_applicability"].pop()
    else:
        changed["evidence_files"][0]["sha256"] = "0" * 64
    changed["sha256"] = A._payload_sha256(changed)

    with pytest.raises(A.ApplicabilityError):
        A.validate_manifest(changed, expected_members=members, repo_root=tmp_path)


def test_price_breakpoint_exact_set_cannot_be_extended(tmp_path: Path) -> None:
    members, payload = _fixture(tmp_path)
    payload["listing_events"] = [
        {
            "symbol": "1000",
            "event_type": "listed",
            "event_date": "2015-01-01",
            "provenance": "price_breakpoint",
        }
    ]
    payload["approved_price_breakpoints"] = [["1000", "listed", "2015-01-01"]]
    payload["approved_price_breakpoints_sha256"] = hashlib.sha256(
        b'[["1000","listed","2015-01-01"]]'
    ).hexdigest()
    payload["sha256"] = A._payload_sha256(payload)

    with pytest.raises(A.ApplicabilityError, match="exact set"):
        A.validate_manifest(payload, expected_members=members, repo_root=tmp_path)


def test_publish_is_append_only(tmp_path: Path) -> None:
    _, payload = _fixture(tmp_path)
    path = tmp_path / "manifest.json"
    A.publish_manifest(path, payload)

    with pytest.raises(FileExistsError):
        A.publish_manifest(path, payload)
