"""U3 entrypoint checks for frozen-universe train/eval scripts.

These are intentionally a mix of behavior and structure checks.  The six driver
``main()`` functions run heavy training/evaluation, so tests import them, call
their shared universe resolver, and then AST-scan the source to prove the old
dynamic-universe and swallowed-exception load loops are gone.
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pandas as pd
import pytest

from invest_ml.feature.universe import UniverseDataMismatch, freeze_universe

REPO_ROOT = Path(__file__).resolve().parents[1]

ENTRYPOINTS = [
    "rl_train",
    "b2_xgb_pc_v0",
    "b2_sector_redo_v0",
    "b2_short_side_v0",
    "b3_m4_hybrid",
    "revenue_signal",
]

ENTRYPOINT_FILES = [
    REPO_ROOT / "invest_ml" / "train" / f"{name}.py" for name in ENTRYPOINTS
]


def _price(symbol: str) -> pd.DataFrame:
    idx = pd.to_datetime(["2020-01-01", "2020-01-02", "2020-01-03"], utc=True)
    return pd.DataFrame(
        {
            "date": idx,
            "symbol": [symbol] * len(idx),
            "close": [10.5] * len(idx),
            "volume": range(len(idx)),
        }
    )


def _chip(symbol: str) -> pd.DataFrame:
    idx = pd.to_datetime(["2020-01-01", "2020-01-02", "2020-01-03"], utc=True)
    return pd.DataFrame(
        {
            "date": idx,
            "symbol": [symbol] * len(idx),
            "foreign_net_chg": range(len(idx)),
        }
    )


@pytest.fixture()
def frozen_universe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "price").mkdir()
    (tmp_path / "chip").mkdir()
    for sym in ("1111", "2222", "3333", "0050"):
        _price(sym).to_feather(tmp_path / "price" / f"{sym}.feather")
    for sym in ("1111", "2222", "0050"):
        _chip(sym).to_feather(tmp_path / "chip" / f"{sym}.feather")
    monkeypatch.setenv("INVEST_LAB_TW_STOCK_ROOT", str(tmp_path))
    monkeypatch.delenv("UNIVERSE_DYNAMIC_N", raising=False)
    monkeypatch.delenv("ALLOW_DATA_DRIFT", raising=False)

    out = tmp_path / "univ.json"
    freeze_universe(out, size=0, name="test_v1")
    monkeypatch.setenv("UNIVERSE_FILE", str(out))
    return out


def _entrypoint_module(name: str):
    return importlib.import_module(f"invest_ml.train.{name}")


@pytest.mark.parametrize("entrypoint", ENTRYPOINTS)
def test_default_path_reads_frozen_list(
    entrypoint: str,
    frozen_universe: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_available_symbols(*args, **kwargs):
        raise AssertionError("default path must not build a dynamic universe")

    import invest_ml.feature.universe as universe_mod

    monkeypatch.setattr(universe_mod, "available_symbols", fail_available_symbols)
    selected = _entrypoint_module(entrypoint).resolve_universe(context=entrypoint)
    assert selected.source == "frozen"
    assert selected.name == "test_v1"
    assert selected.members == ["1111", "2222"]
    assert selected.path == str(frozen_universe)
    assert selected.verified is True


@pytest.mark.parametrize("entrypoint", ENTRYPOINTS)
def test_default_path_verifies_data_hash(
    entrypoint: str, frozen_universe: Path
) -> None:
    data_root = frozen_universe.parent
    df = _price("1111")
    df.loc[len(df)] = [pd.Timestamp("2020-01-06", tz="UTC"), "1111", 10.5, 99]
    df.to_feather(data_root / "price" / "1111.feather")

    with pytest.raises(UniverseDataMismatch):
        _entrypoint_module(entrypoint).resolve_universe(context=entrypoint)


@pytest.mark.parametrize("entrypoint", ENTRYPOINTS)
def test_allow_data_drift_env_does_not_disable_verification(
    entrypoint: str,
    frozen_universe: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ALLOW_DATA_DRIFT", "1")
    data_root = frozen_universe.parent
    df = _price("1111")
    df.loc[len(df)] = [pd.Timestamp("2020-01-06", tz="UTC"), "1111", 10.5, 99]
    df.to_feather(data_root / "price" / "1111.feather")

    with pytest.raises(UniverseDataMismatch):
        _entrypoint_module(entrypoint).resolve_universe(context=entrypoint)


@pytest.mark.parametrize("entrypoint", ENTRYPOINTS)
def test_dynamic_universe_only_when_explicitly_asked(
    entrypoint: str,
    frozen_universe: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("UNIVERSE_DYNAMIC_N", "1")
    selected = _entrypoint_module(entrypoint).resolve_universe(context=entrypoint)
    assert selected.source == "dynamic"
    assert selected.members == ["1111"]
    assert selected.verified is False
    assert selected.combined_sha256 == ""


def test_no_swallowed_exception_or_dynamic_universe_loops() -> None:
    for path in ENTRYPOINT_FILES:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            assert not (
                isinstance(node, ast.FunctionDef) and node.name == "build_universe"
            ), f"{path} still defines build_universe()"
            if isinstance(node, ast.ExceptHandler):
                assert node.type is not None, f"{path} has a bare except"
                assert not (
                    isinstance(node.type, ast.Name)
                    and node.type.id in {"Exception", "BaseException"}
                ), f"{path} still swallows {node.type.id}"
            if isinstance(node, ast.Call):
                func = node.func
                assert not (
                    isinstance(func, ast.Name) and func.id == "available_symbols"
                ), f"{path} still calls available_symbols()"
                assert not (
                    isinstance(func, ast.Attribute)
                    and func.attr == "available_symbols"
                ), f"{path} still calls available_symbols()"
