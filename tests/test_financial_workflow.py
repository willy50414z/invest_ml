"""Audit must gate preregistration and fitting before trial 28 is spent."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from invest_ml.train import financial_workflow as workflow
from invest_ml.train import trial28_financial_eligibility as eligibility


def _audit(path: Path, decision: str) -> Path:
    path.write_text(
        json.dumps(
            {
                "schema": "invest_ml.financial_feasibility/v1",
                "decision": decision,
                "source_sha256": "source",
            }
        ),
        encoding="utf-8",
    )
    return path


def _readiness(path: Path, decision: str) -> Path:
    schemas = {
        "dependency_report": eligibility.DEPENDENCY_SCHEMA,
        "eligibility_artifact": eligibility.ELIGIBILITY_SCHEMA,
        "financial_reconciliation": eligibility.DB_RECONCILIATION_SCHEMA,
        "dividend_source_report": eligibility.DIVIDEND_SOURCE_SCHEMA,
    }
    blocker = None
    if decision == "no_go":
        blocker = {
            "code": "trial28_financial_readiness_not_established",
            "checks": ["fixture_no_go"],
        }
    audit = {
        "schema": eligibility.READINESS_SCHEMA,
        "producer": dict(eligibility.PRODUCER),
        "holdout_look": False,
        "outcome_blind": True,
        "target_population": eligibility.TARGET_POPULATION,
        "full_t1_status": eligibility.FULL_T1_STATUS,
        "trial_id": "financial-levels-trial28",
        "trial_count": "27 -> 28",
        "counts_as_trial": False,
        "full_t1_evidence": {"locator": "fixture://full-t1", "sha256": "9" * 64},
        "artifacts": {
            name: {"schema": schema, "sha256": character * 64}
            for (name, schema), character in zip(
                schemas.items(), "abcd", strict=True
            )
        },
        "eligibility_set_sha256": "e" * 64,
        "decision": decision,
        "blocker": blocker,
    }
    audit["audit_sha256"] = eligibility.canonical_sha256(audit)
    path.write_bytes(eligibility.canonical_json_bytes(audit) + b"\n")
    return path


def _predecessor(records: Path) -> None:
    records.mkdir(parents=True, exist_ok=True)
    (records / "trial27.json").write_text(
        json.dumps(
            {
                "schema": "invest_ml.rank_target/v1",
                "trial_count": "26 -> 27",
                "counts_as_trial": True,
            }
        ),
        encoding="utf-8",
    )


def test_no_go_forbids_preregistration_before_descriptor_work(
    tmp_path: Path, monkeypatch
) -> None:
    called = False

    def forbidden(*_args, **_kwargs):
        nonlocal called
        called = True
        raise AssertionError("descriptor must not be built")

    monkeypatch.setattr(workflow, "build_descriptor", forbidden)

    with pytest.raises(workflow.FinancialWorkflowError, match="not GO"):
        workflow.preregister(_audit(tmp_path / "audit.json", "data_feasibility_fail"))

    assert called is False


def test_go_writes_traditional_chinese_prereg_and_machine_config(
    tmp_path: Path, monkeypatch
) -> None:
    audit_path = _audit(tmp_path / "audit.json", "go")
    markdown = tmp_path / "prereg.md"
    config = tmp_path / "prereg.json"
    monkeypatch.setattr(workflow, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(workflow, "PREREGISTRATION", markdown)
    monkeypatch.setattr(workflow, "MACHINE_CONFIG", config)
    monkeypatch.setattr(workflow, "build_descriptor", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(workflow, "frozen_identity", lambda _descriptor: {"tier": "mid_small"})
    monkeypatch.chdir(tmp_path.parent)

    paths = workflow.preregister(audit_path.relative_to(tmp_path.parent))

    assert paths == (markdown, config)
    assert "勝率大於 40%" in markdown.read_text(encoding="utf-8")
    payload = json.loads(config.read_text(encoding="utf-8"))
    assert payload["trial_count"] == "27 -> 28"
    assert payload["not_a_formal_verdict"] is True
    assert payload["target_population"] == "TEJ source-covered mid_small"
    assert payload["full_t1_status"] == "no_go_unchanged"
    assert payload["eligibility_set_sha256"] is None


def test_execute_rejects_no_go_before_worktree_or_fit(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        workflow,
        "prepare_context",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("must not fit")),
    )

    with pytest.raises(workflow.FinancialWorkflowError, match="fitting is forbidden"):
        workflow.execute_once(_audit(tmp_path / "audit.json", "data_feasibility_fail"))


def test_execute_resolves_relative_audit_and_repo_paths_before_read(
    tmp_path: Path, monkeypatch
) -> None:
    audit = _audit(tmp_path / "audit.json", "data_feasibility_fail")
    monkeypatch.chdir(tmp_path)

    with pytest.raises(workflow.FinancialWorkflowError, match="fitting is forbidden"):
        workflow.execute_once(
            audit.relative_to(tmp_path),
            repo_root=Path("."),
        )


def test_no_go_readiness_writes_neither_amendment_nor_handoff(tmp_path: Path) -> None:
    amendment = tmp_path / "amendment.json"
    handoff = tmp_path / "handoff.json"

    with pytest.raises(
        workflow.FinancialWorkflowError, match="amendment/handoff is forbidden"
    ):
        workflow.write_trial28_amendment_handoff(
            _readiness(tmp_path / "readiness.json", "no_go"),
            tmp_path / "dependency.json",
            tmp_path / "eligibility.json",
            tmp_path / "reconciliation.json",
            tmp_path / "dividends.json",
            tmp_path / "full-t1.json",
            amendment_path=amendment,
            handoff_path=handoff,
        )

    assert not amendment.exists()
    assert not handoff.exists()


def test_fit_marker_blocks_amendment_and_handoff_under_ledger_lock(
    tmp_path: Path,
) -> None:
    records = tmp_path / "records"
    ledger = tmp_path / "events.jsonl"
    fit_marker = tmp_path / "fit.started"
    fit_marker.touch()
    _predecessor(records)
    amendment = tmp_path / "amendment.json"
    handoff = tmp_path / "handoff.json"

    with pytest.raises(workflow.FinancialWorkflowError, match="fit marker"):
        workflow.write_trial28_amendment_handoff(
            _readiness(tmp_path / "readiness.json", "go"),
            tmp_path / "dependency.json",
            tmp_path / "eligibility.json",
            tmp_path / "reconciliation.json",
            tmp_path / "dividends.json",
            tmp_path / "full-t1.json",
            amendment_path=amendment,
            handoff_path=handoff,
            records_root=records,
            event_ledger=ledger,
            fit_marker_paths=(fit_marker,),
        )

    assert not amendment.exists()
    assert not handoff.exists()


def test_started_event_blocks_new_amendment_before_input_validation(
    tmp_path: Path, monkeypatch
) -> None:
    records = tmp_path / "records"
    ledger = tmp_path / "events.jsonl"
    amendment = tmp_path / "amendment.json"
    handoff = tmp_path / "handoff.json"
    _predecessor(records)
    ledger.write_text(
        json.dumps(
            {
                "trial_id": workflow.TRIAL_ID,
                "run_status": "started",
                "identity": {"eligibility_set_sha256": "e" * 64},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        workflow,
        "_validate_handoff_inputs",
        lambda **_kwargs: (_ for _ in ()).throw(
            AssertionError("started state must fail before artifact replay")
        ),
    )

    with pytest.raises(workflow.FinancialWorkflowError, match="already has an event"):
        workflow.write_trial28_amendment_handoff(
            _readiness(tmp_path / "readiness.json", "go"),
            tmp_path / "dependency.json",
            tmp_path / "eligibility.json",
            tmp_path / "reconciliation.json",
            tmp_path / "dividends.json",
            tmp_path / "full-t1.json",
            amendment_path=amendment,
            handoff_path=handoff,
            records_root=records,
            event_ledger=ledger,
        )

    assert not amendment.exists()
    assert not handoff.exists()


def test_go_writes_hash_bound_amendment_and_handoff(
    tmp_path: Path, monkeypatch
) -> None:
    readiness_path = _readiness(tmp_path / "readiness.json", "go")
    audit = json.loads(readiness_path.read_text(encoding="utf-8"))
    config_path = tmp_path / "config.json"
    config_path.write_text("{}", encoding="utf-8")
    full_t1_path = tmp_path / "full-t1.json"
    full_t1_path.write_text("old evidence", encoding="utf-8")
    amendment = tmp_path / "amendment.json"
    handoff = tmp_path / "handoff.json"
    _predecessor(tmp_path)
    monkeypatch.setattr(
        workflow,
        "_validate_handoff_inputs",
        lambda **_kwargs: (audit, {}),
    )

    paths = workflow.write_trial28_amendment_handoff(
        readiness_path,
        tmp_path / "dependency.json",
        tmp_path / "eligibility.json",
        tmp_path / "reconciliation.json",
        tmp_path / "dividends.json",
        full_t1_path,
        machine_config_path=config_path,
        amendment_path=amendment,
        handoff_path=handoff,
        records_root=tmp_path,
        event_ledger=tmp_path / "events.jsonl",
    )

    assert paths == (amendment, handoff)
    amendment_payload = json.loads(amendment.read_text(encoding="utf-8"))
    handoff_payload = json.loads(handoff.read_text(encoding="utf-8"))
    assert amendment_payload["target_population"] == (
        "TEJ source-covered mid_small"
    )
    assert handoff_payload["full_t1_status"] == "no_go_unchanged"
    assert handoff_payload["amendment_sha256"] == amendment_payload[
        "amendment_sha256"
    ]
    assert amendment.read_bytes() == eligibility.canonical_json_bytes(
        amendment_payload
    ) + b"\n"

    (tmp_path / "events.jsonl").write_text(
        json.dumps(
            {
                "trial_id": workflow.TRIAL_ID,
                "run_status": "started",
                "identity": {"handoff_sha256": handoff_payload["handoff_sha256"]},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(workflow.FinancialWorkflowError, match="already has an event"):
        workflow.validate_trial28_handoff_for_start(
            handoff,
            records_root=tmp_path,
            event_ledger=tmp_path / "events.jsonl",
        )


def test_scoped_descriptor_uses_exact_annual_eligibility_set(monkeypatch) -> None:
    source = {
        "tier": "mid_small",
        "rank_lo": 151,
        "rank_hi": 450,
        "min_bars": 60,
        "sources": ["price", "chip"],
        "ranking_rule": "fixture",
        "membership": {str(year): ["A", "B"] for year in eligibility.TIER_YEARS},
        "members_sha256": "f" * 64,
    }
    artifact = {
        "annual_candidates": {
            str(year): (["A", "B"] if year == 2021 else ["A"])
            for year in eligibility.TIER_YEARS
        },
        "set_sha256": "e" * 64,
    }
    monkeypatch.setattr(workflow, "validate_eligibility_artifact", lambda _value: None)

    scoped = workflow._eligibility_scoped_descriptor(source, artifact)

    assert scoped["membership"] == artifact["annual_candidates"]
    assert scoped["source_members_sha256"] == "f" * 64
    assert scoped["financial_eligibility_set_sha256"] == artifact["set_sha256"]
    assert scoped["members_sha256"] != source["members_sha256"]


def test_trial28_handoff_rejects_full_t1_parent_schema(tmp_path: Path) -> None:
    handoff = tmp_path / "full-t1-parent-handoff.json"
    handoff.write_text(
        json.dumps(
            {
                "schema": "invest_ml.t1_v2_parent_handoff/v1",
                "trial_id": workflow.TRIAL_ID,
                "trial_count": workflow.TRIAL_COUNT,
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(workflow.FinancialWorkflowError, match="identity is invalid"):
        workflow.validate_trial28_handoff_for_start(
            handoff,
            records_root=tmp_path,
            event_ledger=tmp_path / "events.jsonl",
        )
