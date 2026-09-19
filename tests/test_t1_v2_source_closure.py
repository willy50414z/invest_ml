from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest

from invest_ml.train import t1_v2_source_closure as closure


def _resign(payload):
    unsigned = dict(payload)
    unsigned.pop("sha256", None)
    payload["sha256"] = closure._digest(unsigned)


def _raw(path: Path, *, rows: int = 1, storage: str = "repo_public"):
    return {
        "locator": f"file://{path}",
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "row_count": rows,
        "date_range": ["2019-01-01", "2020-01-01"],
        "immutable": True,
        "storage": storage,
    }


def _bundle(tmp_path: Path, *, source: str = "financial_statements"):
    raw_path = tmp_path / "raw.json"
    raw_path.write_text('{"ok":true}\n', encoding="utf-8")
    return closure.make_source_bundle(
        bundle_id="fixture-1",
        source=source,
        source_version="fixture/v1",
        symbols=["1592"],
        window=["2019-01-01", "2020-01-01"],
        disposition="resolved_positive_data",
        redistribution="public",
        request={"method": "operator_export", "locator": "fixture://financial"},
        raw=_raw(raw_path),
        created_at="2026-09-11T00:00:00Z",
    )


def test_live_baseline_conserves_two_independent_inventories() -> None:
    payload = closure.build_baseline_manifest(created_at="2026-09-11T00:00:00Z")

    closure.validate_baseline_manifest(payload, verify_artifacts=True)
    assert payload["universe"]["member_count"] == 300
    assert payload["remediation_inventory"]["identity_count"] == 186
    assert payload["remediation_inventory"]["blocker_count"] == 61
    assert payload["applicability_inventory"]["blocker_count"] == 62
    assert ["1342", "lending"] in payload["pair_diff"]["applicability_only"]
    assert ["1592", "broker"] in payload["pair_diff"]["applicability_only"]
    assert len(payload["source_scope_inventory"]["holding"]["applicability_symbols"]) == 14
    assert len(payload["source_scope_inventory"]["holding"]["remediation_symbols"]) == 13
    assert payload["source_scope_inventory"]["holding"]["residual_identity_count"] == 42
    assert payload["source_scope_inventory"]["chip"]["remediation_symbols"] == [
        "1585",
        "1814",
    ]
    assert payload["holdout_look"] is False
    assert payload["trial_count_before"] == payload["trial_count_after"] == 27


def test_baseline_rejects_count_only_or_exact_set_mutation() -> None:
    payload = closure.build_baseline_manifest(created_at="2026-09-11T00:00:00Z")
    payload["applicability_inventory"]["blocker_exact_set"][0] = copy.deepcopy(
        payload["applicability_inventory"]["blocker_exact_set"][1]
    )
    _resign(payload)

    with pytest.raises(closure.SourceClosureError, match="exact-set digest"):
        closure.validate_baseline_manifest(payload)


def test_source_bundle_contract_and_locator_are_replayable(tmp_path: Path) -> None:
    payload = _bundle(tmp_path)

    closure.validate_source_bundle(payload, verify_locator=True)
    assert payload["contract"] == {
        "natural_key": ["company_id", "period_end_date"],
        "event_time": "period_end_date",
        "pit_time": "announce_date",
    }


@pytest.mark.parametrize(
    ("mutation", "match"),
    [
        ("secret", "credential-shaped"),
        ("natural_key", "contract mismatch"),
        ("raw_shape", "open shape"),
        ("hash", "sha256 mismatch"),
    ],
)
def test_source_bundle_mutations_fail_closed(
    tmp_path: Path, mutation: str, match: str
) -> None:
    payload = _bundle(tmp_path)
    if mutation == "secret":
        payload["request"]["token"] = "abc"
        _resign(payload)
    elif mutation == "natural_key":
        payload["contract"]["natural_key"] = ["company_id"]
        _resign(payload)
    elif mutation == "raw_shape":
        payload["raw"]["content"] = "licensed bytes"
        _resign(payload)
    else:
        payload["bundle_id"] = "changed"

    with pytest.raises(closure.SourceClosureError, match=match):
        closure.validate_source_bundle(payload)


def test_licensed_bundle_cannot_claim_repo_storage(tmp_path: Path) -> None:
    payload = _bundle(tmp_path)
    payload["redistribution"] = "licensed"
    _resign(payload)

    with pytest.raises(closure.SourceClosureError, match="outside the repo"):
        closure.validate_source_bundle(payload)


def test_tej_projection_requires_source_announce_date() -> None:
    rows = [
        {
            "公司": "1592 英特磊",
            "年月": "2019-12-31",
            "財報發布日": "2020-03-20",
            "季別": 4,
            "營業收入淨額": 123,
        }
    ]
    result = closure.adapt_tej_financial_projection(
        rows, source="financial_statements"
    )

    assert result == [
        {
            "company_id": "1592",
            "period_end_date": "2019-12-31",
            "announce_date": "2020-03-20",
            "quarter": 4,
            "value_columns_sha256": closure._digest({"營業收入淨額": 123}),
        }
    ]
    no_clock = [{key: value for key, value in rows[0].items() if key != "財報發布日"}]
    with pytest.raises(closure.SourceClosureError, match="pit_clock_unavailable"):
        closure.adapt_tej_financial_projection(
            no_clock, source="financial_statements"
        )


def test_tej_projection_rejects_unknown_revision_history() -> None:
    base = {
        "公司": "1592 英特磊",
        "年月": "2019-12-31",
        "財報發布日": "2020-03-20",
        "季別": 4,
        "ROE(A)－稅後": 1.0,
    }
    revised = dict(base, 財報發布日="2020-04-01", **{"ROE(A)－稅後": 2.0})

    with pytest.raises(closure.SourceClosureError, match="revision_history_unknown"):
        closure.adapt_tej_financial_projection(
            [base, revised], source="financial_ratios"
        )


def test_staging_rejects_outside_symbol_and_inferred_pit() -> None:
    row = {
        "company_id": "1592",
        "period_end_date": "2019-12-31",
        "announce_date": "2020-03-20",
    }
    result = closure.validate_staging_rows(
        [row],
        source="financial_statements",
        exact_symbols=["1592"],
        window=["2019-01-01", "2020-01-01"],
    )
    assert result["status"] == "validated"
    assert result["row_count"] == 1

    escaped = dict(row, company_id="2330")
    with pytest.raises(closure.SourceClosureError, match="escaped"):
        closure.validate_staging_rows(
            [escaped],
            source="financial_statements",
            exact_symbols=["1592"],
            window=["2019-01-01", "2020-01-01"],
        )
    missing_clock = {key: value for key, value in row.items() if key != "announce_date"}
    with pytest.raises(closure.SourceClosureError, match="announce_date"):
        closure.validate_staging_rows(
            [missing_clock],
            source="financial_statements",
            exact_symbols=["1592"],
            window=["2019-01-01", "2020-01-01"],
        )


def test_materialization_requires_db_feather_identity_and_exact_changes() -> None:
    before = [
        {"company_id": "1592", "date": "2021-06-30", "foreign_net_chg": None}
    ]
    after = [
        {"company_id": "1592", "date": "2021-06-30", "foreign_net_chg": 10}
    ]
    result = closure.reconcile_materialization(
        source="chip",
        before=before,
        database_after=after,
        feather_after=after,
        allowed_keys=[("1592", "2021-06-30")],
    )
    assert result["status"] == "passed"
    assert result["changed_keys"] == [["1592", "2021-06-30"]]

    with pytest.raises(closure.SourceClosureError, match="DB/feather"):
        closure.reconcile_materialization(
            source="chip",
            before=before,
            database_after=after,
            feather_after=before,
            allowed_keys=[("1592", "2021-06-30")],
        )
    with pytest.raises(closure.SourceClosureError, match="outside"):
        closure.reconcile_materialization(
            source="chip",
            before=before,
            database_after=after,
            feather_after=after,
            allowed_keys=[("1814", "2021-06-30")],
        )


def test_discovery_keeps_financial_24_and_23_sets_distinct(tmp_path: Path) -> None:
    baseline = closure.build_baseline_manifest(created_at="2026-09-11T00:00:00Z")
    discovery = closure.discover_source_bundles(
        baseline=baseline, source_dir=tmp_path / "missing"
    )

    assert len(discovery["financial_sets"]["acquisition"]) == 24
    assert all(
        len(symbols) == 23
        for symbols in discovery["financial_sets"]["applicable"].values()
    )
    assert discovery["qualified_bundles"] == []
    assert discovery["attempts"][1]["status"] == "pit_clock_unavailable"


def test_live_closure_is_no_go_and_preserves_parent_boundary() -> None:
    baseline = closure.build_baseline_manifest(created_at="2026-09-11T00:00:00Z")
    discovery = closure.discover_source_bundles(baseline=baseline)
    payload = closure.build_closure_payload(
        baseline=baseline,
        discovery=discovery,
        run_id="20260911T000000Z",
        created_at="2026-09-11T00:00:00Z",
    )

    closure.validate_closure_payload(payload)
    assert payload["decision"] == "no_go"
    assert payload["materialization"]["database_mutated"] is False
    assert payload["preflight"]["canonical_run_permitted"] is False
    assert payload["preflight"]["canonical_run_started"] is False
    assert payload["parent_handoff"]["trial_lane_open"] is False
    assert {row["source"] for row in payload["source_results"]} == {
        "financial_statements",
        "financial_ratios",
        "holding",
        "chip",
        "lending",
        "broker",
    }
    assert payload["parent_handoff"]["resume_point"] == ["7.4", "8.1"]
    assert payload["parent_handoff"]["basic_gates"] == {
        "win_rate": "> 0.40",
        "net_expectancy": "> 0",
        "net_total_return": "> 0.20",
        "max_drawdown_magnitude": "< 0.30",
    }
    assert payload["trial_count_before"] == payload["trial_count_after"] == 27


def test_no_go_closure_cannot_open_canonical_or_trial_lane() -> None:
    baseline = closure.build_baseline_manifest(created_at="2026-09-11T00:00:00Z")
    payload = closure.build_closure_payload(
        baseline=baseline,
        discovery=closure.discover_source_bundles(baseline=baseline),
        run_id="20260911T000000Z",
        created_at="2026-09-11T00:00:00Z",
    )
    payload["preflight"]["canonical_run_permitted"] = True
    payload["parent_handoff"]["trial_lane_open"] = True
    payload.pop("sha256")
    generation_input = dict(payload)
    generation_input.pop("generation_id")
    payload["generation_id"] = closure._digest(generation_input)[:16]
    _resign(payload)

    with pytest.raises(closure.SourceClosureError, match="permitted canonical"):
        closure.validate_closure_payload(payload)


def test_publish_generation_is_append_only_and_moves_index_last(tmp_path: Path) -> None:
    baseline = closure.build_baseline_manifest(created_at="2026-09-11T00:00:00Z")
    payload = closure.build_closure_payload(
        baseline=baseline,
        discovery=closure.discover_source_bundles(baseline=baseline),
        run_id="20260911T000000Z",
        created_at="2026-09-11T00:00:00Z",
    )
    root = closure.publish_generation(
        payload=payload, baseline=baseline, evidence_root=tmp_path
    )

    assert (root / "baseline-manifest.json").exists()
    assert (root / "closure.json").exists()
    assert (root / "blocker.json").exists()
    active = json.loads((tmp_path / "active-index.json").read_text(encoding="utf-8"))
    assert active["generation_id"] == payload["generation_id"]
    assert active["decision"] == "no_go"
    assert closure.check_generation(evidence_root=tmp_path) == {
        "ok": True,
        "generation_id": payload["generation_id"],
        "decision": "no_go",
        "holdout_look": False,
        "trial_count": 27,
        "canonical_run_permitted": False,
    }
    with pytest.raises(FileExistsError):
        closure.publish_generation(
            payload=payload, baseline=baseline, evidence_root=tmp_path
        )


def test_default_evidence_root_survives_openspec_archive() -> None:
    assert closure.EVIDENCE_ROOT == closure.REPO_ROOT / "evidence/t1_v2_source_closure"
    assert closure.ACTIVE_INDEX_PATH == closure.EVIDENCE_ROOT / "active-index.json"
    assert "openspec/changes" not in closure.EVIDENCE_ROOT.as_posix()


def test_generation_check_rejects_tampered_file(tmp_path: Path) -> None:
    baseline = closure.build_baseline_manifest(created_at="2026-09-11T00:00:00Z")
    payload = closure.build_closure_payload(
        baseline=baseline,
        discovery=closure.discover_source_bundles(baseline=baseline),
        run_id="20260911T000000Z",
        created_at="2026-09-11T00:00:00Z",
    )
    root = closure.publish_generation(
        payload=payload, baseline=baseline, evidence_root=tmp_path
    )
    with (root / "closure.json").open("a", encoding="utf-8") as handle:
        handle.write(" \n")

    with pytest.raises(closure.SourceClosureError, match="file hash drifted"):
        closure.check_generation(evidence_root=tmp_path)


def test_parent_contract_is_single_variant_four_gate_trial_28() -> None:
    payload = closure.validate_parent_contract()

    assert payload["single_closed_variant"] is True
    assert payload["trial_count"] == "27 -> 28"
    assert len(payload["basic_gates"]) == 4


def test_full_t1_handoff_rejects_trial28_specific_schema() -> None:
    with pytest.raises(closure.SourceClosureError, match="cannot masquerade"):
        closure.validate_parent_handoff(
            {
                "schema": "invest_ml.trial28_financial_handoff/v1",
                "change": "reopen-mvp-pit-financials",
                "resume_point": ["7.4", "8.1"],
                "trial_count": "27 -> 28",
                "single_closed_variant": True,
            }
        )
