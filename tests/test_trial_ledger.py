"""invest_ml.train T6 TrialLedger."""

from __future__ import annotations

import pytest

from invest_ml.feature.build import default_feature_spec
from invest_ml.train.ledger import (
    LedgerError,
    Trial,
    TrialLedger,
    feature_spec_id,
)


def _eligible_result(signal_id="m1", p=0.01, eligible=True):
    return {
        "signal_id": signal_id,
        "p_value": p,
        "horizon": "10D",
        "direction": "long",
        "n": 20,
        "observed_mean": 0.01,
        "null_mean": 0.0,
        "null_std": 0.02,
        "metrics": {"profit_factor": 1.5},
        "exit_managed": False,
        "fdr_eligible": eligible,
        "reproducible": eligible,
        "manifest": {"model": {"sha256": "deadbeef"}},
    }


# ── local counting ──────────────────────────────────────────────────────────


def test_record_counts_every_trial(tmp_path) -> None:
    led = TrialLedger(tmp_path / "trials.jsonl")
    for i in range(3):
        led.record(model_class="LGBM", feature_spec="specA", params={"lr": i})
    assert led.summary()["tried"] == 3
    assert len(led.all()) == 3
    assert set(led.to_frame().columns) >= {"model_class", "status", "booked"}


def test_persistence_across_instances(tmp_path) -> None:
    p = tmp_path / "trials.jsonl"
    TrialLedger(p).record(model_class="A", feature_spec="s", trial_id="t1")
    # A fresh handle on the same file sees the prior trial.
    assert TrialLedger(p).get("t1").model_class == "A"


def test_promote_then_verdict_is_last_write_wins(tmp_path) -> None:
    p = tmp_path / "trials.jsonl"
    led = TrialLedger(p)
    led.record(model_class="A", feature_spec="s", trial_id="t1")
    led.promote("t1", signal_id="sig1")
    led.attach_verdict("t1", _eligible_result(signal_id="sig1"))
    t = led.get("t1")
    assert t.status == "adjudicated" and t.signal_id == "sig1"
    assert t.verdict["p_value"] == 0.01 and t.verdict["fdr_eligible"] is True
    # Full history stays on disk (3 snapshots for t1) for audit.
    assert len([ln for ln in p.read_text().splitlines() if ln.strip()]) == 3


def test_feature_spec_id_hash_and_passthrough() -> None:
    spec = default_feature_spec()
    sid = feature_spec_id(spec)
    assert len(sid) == 12 and sid == feature_spec_id(spec)  # stable
    assert feature_spec_id("literal") == "literal"


def test_corrupt_line_fails_loud(tmp_path) -> None:
    p = tmp_path / "trials.jsonl"
    led = TrialLedger(p)
    led.record(model_class="A", feature_spec="s", trial_id="t1")
    with p.open("a") as fh:
        fh.write("{not valid json\n")
    with pytest.raises(LedgerError, match="corrupt ledger line"):
        led.all()


def test_unknown_trial_raises(tmp_path) -> None:
    with pytest.raises(LedgerError, match="unknown trial_id"):
        TrialLedger(tmp_path / "l.jsonl").promote("nope", signal_id="x")


# ── FDR accounting ──────────────────────────────────────────────────────────


def test_assert_fdr_accounted_flags_unbooked_eligible(tmp_path) -> None:
    led = TrialLedger(tmp_path / "l.jsonl")
    led.record(model_class="A", feature_spec="s", trial_id="t1")
    led.attach_verdict("t1", _eligible_result())
    # An eligible verdict left unbooked is silent multiple testing.
    with pytest.raises(LedgerError, match="not booked into"):
        led.assert_fdr_accounted()


def test_assert_fdr_accounted_ignores_dry_verdicts(tmp_path) -> None:
    led = TrialLedger(tmp_path / "l.jsonl")
    led.record(model_class="A", feature_spec="s", trial_id="t1")
    led.attach_verdict("t1", _eligible_result(eligible=False))  # dry
    led.assert_fdr_accounted()  # dry verdicts are counted, not booked → OK


def test_book_refuses_ineligible_verdict(tmp_path) -> None:
    led = TrialLedger(tmp_path / "l.jsonl")
    led.record(model_class="A", feature_spec="s", trial_id="t1")
    led.attach_verdict("t1", _eligible_result(eligible=False))
    with pytest.raises(LedgerError, match="not fdr_eligible"):
        led.book("t1", target="ret10", holdout="2021-2022", timeframe="1d")


def test_book_routes_to_invest_lab_and_marks_booked(tmp_path, monkeypatch) -> None:
    import research_workflow_v3.external_signal_ledger as esl

    captured = {}

    def fake_book(result, *, research_line, target, timeframe, **kw):
        captured["research_line"] = research_line
        captured["p_value"] = result["p_value"]
        captured["fdr_eligible"] = kw.get("fdr_eligible")
        return {"fdr_reject": True, "denominator": 1}

    monkeypatch.setattr(esl, "book_external_signal", fake_book)

    led = TrialLedger(tmp_path / "l.jsonl")
    led.record(model_class="A", feature_spec="s", trial_id="t1")
    led.attach_verdict("t1", _eligible_result())
    out = led.book("t1", target="ret10", holdout="2021-2022", timeframe="1d")

    assert out["fdr_reject"] is True
    assert captured["research_line"] == "ext::ret10::2021-2022"  # real helper
    assert captured["fdr_eligible"] is True
    t = led.get("t1")
    assert t.booked is True and t.fdr_result["fdr_reject"] is True
    # Now the accounting guard passes.
    led.assert_fdr_accounted()
    assert led.summary()["booked"] == 1 and led.summary()["eligible_unbooked"] == 0
