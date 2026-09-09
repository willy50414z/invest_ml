"""Audit must gate preregistration and fitting before trial 28 is spent."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from invest_ml.train import financial_workflow as workflow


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

    paths = workflow.preregister(audit_path)

    assert paths == (markdown, config)
    assert "勝率大於 40%" in markdown.read_text(encoding="utf-8")
    payload = json.loads(config.read_text(encoding="utf-8"))
    assert payload["trial_count"] == "27 -> 28"
    assert payload["not_a_formal_verdict"] is True


def test_execute_rejects_no_go_before_worktree_or_fit(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        workflow,
        "prepare_context",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("must not fit")),
    )

    with pytest.raises(workflow.FinancialWorkflowError, match="fitting is forbidden"):
        workflow.execute_once(_audit(tmp_path / "audit.json", "data_feasibility_fail"))
