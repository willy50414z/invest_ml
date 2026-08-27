"""Reproducibility gate + provenance manifest tests.

Git-state tests run against a hermetic temp repo, and verdict-grade run() tests
inject clean RepoStates (the ambient dev repos are dirty), so these never
depend on the working tree's cleanliness.
"""

from __future__ import annotations

import subprocess

import numpy as np
import pandas as pd
import pytest

from invest_ml.adjudicate import provenance
from invest_ml.adjudicate import run as run_mod
from invest_ml.adjudicate.provenance import (
    AdjudicationManifest,
    RepoState,
    ReproducibilityError,
    build_manifest,
    enforce_gate,
    hash_holdout,
    hash_holdout_pooled,
    repo_state,
    sha256_file,
)
from invest_ml.adjudicate.run import (
    adjudicate_masks,
    adjudicate_masks_pooled,
    assert_fdr_eligible,
)

HORIZON = "4h"
ADJ_RANGE = ("2024-01-05", "2024-01-25")


def _ohlcv(periods: int = 700, seed: int = 3) -> pd.DataFrame:
    idx = pd.date_range("2024-01-01", periods=periods, freq="1h", tz="UTC")
    rng = np.random.default_rng(seed)
    close = pd.Series(100 * np.cumprod(1 + rng.normal(0, 0.003, periods)), index=idx)
    return pd.DataFrame(
        {"open": close, "high": close * 1.002, "low": close * 0.998,
         "close": close, "volume": 1.0}
    )


def _entry(df: pd.DataFrame, every: int = 17) -> pd.Series:
    m = pd.Series(False, index=df.index)
    m.iloc[::every] = True
    return m


def _clean(name: str) -> RepoState:
    return RepoState(name, f"/repo/{name}", "a" * 40, "main", dirty=False)


def _dirty(name: str) -> RepoState:
    return RepoState(name, f"/repo/{name}", "b" * 40, "main", dirty=True)


# ---- git state ----------------------------------------------------------

class TestRepoState:
    def test_clean_then_dirty(self, tmp_path) -> None:
        def git(*a):
            subprocess.run(["git", "-C", str(tmp_path), *a], check=True,
                           capture_output=True)
        git("init")
        git("config", "user.email", "t@t")
        git("config", "user.name", "t")
        (tmp_path / "f.txt").write_text("hi", encoding="utf-8")
        git("add", "-A")
        git("commit", "-m", "init")
        st = repo_state("x", tmp_path)
        assert st.dirty is False and len(st.head_sha) == 40

        (tmp_path / "f.txt").write_text("changed", encoding="utf-8")
        assert repo_state("x", tmp_path).dirty is True


# ---- gate ---------------------------------------------------------------

class TestGate:
    def test_verdict_clean_ok(self) -> None:
        enforce_gate([_clean("invest_ml"), _clean("invest_lab")], "verdict")

    def test_verdict_dirty_raises(self) -> None:
        with pytest.raises(ReproducibilityError, match="clean git trees"):
            enforce_gate([_clean("invest_ml"), _dirty("invest_lab")], "verdict")

    def test_dry_dirty_ok(self) -> None:
        enforce_gate([_dirty("invest_ml"), _dirty("invest_lab")], "dry")

    def test_bad_mode_raises(self) -> None:
        with pytest.raises(ValueError, match="mode must be"):
            enforce_gate([_clean("invest_ml")], "whatever")


# ---- hashing ------------------------------------------------------------

class TestHashing:
    def test_sha256_file_stable(self, tmp_path) -> None:
        p = tmp_path / "m.bin"
        p.write_bytes(b"model-bytes")
        assert sha256_file(p) == sha256_file(p)

    def test_holdout_hash_changes_with_data(self) -> None:
        a = hash_holdout(_ohlcv(seed=1), ADJ_RANGE)
        b = hash_holdout(_ohlcv(seed=2), ADJ_RANGE)
        assert a["sha256"] != b["sha256"]
        assert a["n_bars"] > 0 and a["range"] == list(ADJ_RANGE)

    def test_holdout_hash_deterministic(self) -> None:
        df = _ohlcv(seed=5)
        assert hash_holdout(df, ADJ_RANGE) == hash_holdout(df, ADJ_RANGE)


# ---- manifest -----------------------------------------------------------

class TestManifest:
    def _params(self) -> dict:
        return {"horizon": HORIZON, "direction": "long", "seed": 7, "b": 2000,
                "fee_rate": 0.0005, "take_profit": None, "stop_loss": None,
                "exit_managed": False}

    def test_verdict_needs_model_artifact(self) -> None:
        with pytest.raises(ReproducibilityError, match="model_artifact_path"):
            build_manifest(
                signal_id="m", mode="verdict",
                states=[_clean("invest_ml"), _clean("invest_lab")],
                model_class="M", model_artifact_path=None,
                df=_ohlcv(), adjudicate_range=ADJ_RANGE, params=self._params(),
            )

    def test_verdict_grade_is_reproducible(self, tmp_path) -> None:
        art = tmp_path / "model.pkl"
        art.write_bytes(b"frozen")
        man = build_manifest(
            signal_id="m", mode="verdict",
            states=[_clean("invest_ml"), _clean("invest_lab")],
            model_class="M", model_artifact_path=art,
            df=_ohlcv(), adjudicate_range=ADJ_RANGE, params=self._params(),
        )
        assert man.reproducible is True and man.fdr_eligible is True
        assert man.model["sha256"] == sha256_file(art)
        assert man.manifest_hash() == man.manifest_hash()

    def test_dirty_repo_not_reproducible_even_in_verdict(self, tmp_path) -> None:
        art = tmp_path / "model.pkl"
        art.write_bytes(b"frozen")
        # enforce_gate would have blocked this; build_manifest still records
        # non-reproducible if a state is dirty (defense in depth).
        man = build_manifest(
            signal_id="m", mode="verdict",
            states=[_clean("invest_ml"), _dirty("invest_lab")],
            model_class="M", model_artifact_path=art,
            df=_ohlcv(), adjudicate_range=ADJ_RANGE, params=self._params(),
        )
        assert man.reproducible is False and man.fdr_eligible is False

    def test_dry_is_never_fdr_eligible(self) -> None:
        man = build_manifest(
            signal_id="m", mode="dry",
            states=[_clean("invest_ml"), _clean("invest_lab")],
            model_class="M", model_artifact_path=None,
            df=_ohlcv(), adjudicate_range=ADJ_RANGE, params=self._params(),
        )
        assert man.reproducible is False and man.fdr_eligible is False


# ---- end to end through run() ------------------------------------------

class TestVerdictRun:
    def test_verdict_grade_run_with_injected_clean_repos(
        self, tmp_path, monkeypatch
    ) -> None:
        monkeypatch.setattr(
            provenance, "gather_repo_states",
            lambda: [_clean("invest_ml"), _clean("invest_lab")],
        )
        art = tmp_path / "model.pkl"
        art.write_bytes(b"frozen-finalist")
        df = _ohlcv()
        result = adjudicate_masks(
            df, _entry(df), horizon=HORIZON, adjudicate_range=ADJ_RANGE,
            seed=7, direction="long", signal_id="lgbm_v1",
            mode="verdict", model_artifact_path=art, model_class="LGBMModel",
            b=2000,
        )
        assert result["fdr_eligible"] is True
        assert result["manifest"]["model"]["sha256"] == sha256_file(art)
        assert result["manifest"]["reproducible"] is True
        assert 0.0 <= result["p_value"] <= 1.0
        assert_fdr_eligible(result)  # must not raise

    def test_verdict_run_blocks_on_dirty(self, monkeypatch) -> None:
        monkeypatch.setattr(
            provenance, "gather_repo_states",
            lambda: [_clean("invest_ml"), _dirty("invest_lab")],
        )
        df = _ohlcv()
        with pytest.raises(ReproducibilityError, match="clean git trees"):
            adjudicate_masks(
                df, _entry(df), horizon=HORIZON, adjudicate_range=ADJ_RANGE,
                seed=7, mode="verdict", b=2000,
            )

    def test_dry_result_fails_fdr_guard(self) -> None:
        df = _ohlcv()
        result = adjudicate_masks(
            df, _entry(df), horizon=HORIZON, adjudicate_range=ADJ_RANGE,
            seed=7, mode="dry", b=2000,
        )
        with pytest.raises(ReproducibilityError, match="not FDR-eligible"):
            assert_fdr_eligible(result)


# ---- pooled (basket) adjudication --------------------------------------

class TestPooledProvenance:
    def _frames(self) -> dict:
        return {"AAA": _ohlcv(seed=1), "BBB": _ohlcv(seed=2)}

    def test_pooled_hash_deterministic_and_order_independent(self) -> None:
        f = self._frames()
        h1 = hash_holdout_pooled(f, ADJ_RANGE)
        h2 = hash_holdout_pooled({"BBB": f["BBB"], "AAA": f["AAA"]}, ADJ_RANGE)
        assert h1["sha256"] == h2["sha256"]  # symbol-sorted → order-independent
        assert h1["n_symbols"] == 2 and h1["symbols"] == ["AAA", "BBB"]

    def test_pooled_hash_changes_with_data(self) -> None:
        a = hash_holdout_pooled(self._frames(), ADJ_RANGE)
        b = hash_holdout_pooled({"AAA": _ohlcv(seed=9), "BBB": _ohlcv(seed=2)}, ADJ_RANGE)
        assert a["sha256"] != b["sha256"]

    def test_build_manifest_needs_exactly_one_data_source(self) -> None:
        params = {"horizon": HORIZON, "direction": "long", "seed": 7, "b": 2000,
                  "fee_rate": 0.0005, "take_profit": None, "stop_loss": None,
                  "exit_managed": False}
        with pytest.raises(ValueError, match="exactly one of df / data_override"):
            build_manifest(signal_id="m", mode="dry",
                           states=[_clean("invest_ml")], model_class="M",
                           model_artifact_path=None, adjudicate_range=ADJ_RANGE,
                           params=params)  # neither df nor data_override

    def test_pooled_run_is_one_verdict_with_summed_n(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setattr(
            provenance, "gather_repo_states",
            lambda: [_clean("invest_ml"), _clean("invest_lab")],
        )
        art = tmp_path / "model.pkl"
        art.write_bytes(b"frozen-finalist")
        frames = self._frames()
        entry_masks = {s: _entry(df, 17) for s, df in frames.items()}
        result = adjudicate_masks_pooled(
            frames, entry_masks, horizon=HORIZON, adjudicate_range=ADJ_RANGE,
            seed=7, direction="long", signal_id="lgbm_basket",
            mode="verdict", phase="holdout", holdout_range=ADJ_RANGE,
            model_artifact_path=art, model_class="LGBMModel",
            b=2000,
        )
        assert result["fdr_eligible"] is True and result["reproducible"] is True
        assert result["n_symbols"] == 2
        assert sum(result["per_symbol_n"].values()) == result["n"]
        assert result["manifest"]["data"]["n_symbols"] == 2
        assert 0.0 <= result["p_value"] <= 1.0
        assert_fdr_eligible(result)
