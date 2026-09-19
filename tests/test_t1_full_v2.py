from __future__ import annotations

import json
from pathlib import Path

import pytest

from invest_ml.train import t1_full_v2 as v2


def _resign(payload):
    unsigned = dict(payload)
    unsigned.pop("sha256", None)
    payload["sha256"] = v2._digest(unsigned)


def test_live_preflight_is_no_go_without_readiness_outcome() -> None:
    payload = v2.build_preflight()

    v2.validate_preflight(payload)
    assert payload["decision"] == "no_go"
    assert payload["canonical_run_permitted"] is False
    assert payload["universe"]["member_count"] == 300
    assert payload["holdout_look"] is False
    assert payload["pass_ceiling"] == "qualified_pass"
    assert payload["remediation"]["unresolved_count"] == 61
    assert payload["source_closure"]["decision"] == "no_go"
    assert payload["stages"]["source_closure"] == "blocked"
    assert "readiness_outcome" not in payload
    assert payload["stages"]["boundary_warmup"] == "skipped_due_coverage"


def test_preflight_cannot_claim_clean_pass() -> None:
    payload = v2.build_preflight()
    payload["pass_ceiling"] = "clean_pass"
    _resign(payload)

    with pytest.raises(v2.T1V2Error, match="cap the pass"):
        v2.validate_preflight(payload)


def test_canonical_refuses_no_go_before_backup_or_fit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    payload = v2.build_preflight()
    path = tmp_path / "preflight.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(v2, "RUNS_ROOT", tmp_path / "runs")
    monkeypatch.setattr(v2, "LEDGER_PATH", tmp_path / "trials.jsonl")

    with pytest.raises(v2.T1V2Error, match="NO-GO"):
        v2.run_canonical(preflight_path=path, run_id="20260910T000000Z")

    assert not (tmp_path / "runs").exists()
    assert not (tmp_path / "trials.jsonl").exists()


def test_preflight_publish_is_no_clobber(tmp_path: Path) -> None:
    payload = v2.build_preflight()
    path = tmp_path / "preflight.json"

    v2.publish_preflight(payload, path=path)
    with pytest.raises(FileExistsError):
        v2.publish_preflight(payload, path=path)
