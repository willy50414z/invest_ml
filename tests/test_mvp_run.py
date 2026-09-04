"""MVP screen: retention contract, pre-registered gates, not-a-verdict."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from invest_ml.train import mvp_run
from invest_ml.train.mvp_run import GATES, Window, write_record

COMPACT_UTC = re.compile(r"\A\d{8}T\d{6}Z\Z")
EXPANDED_ISO = re.compile(r"\d{4}-\d{2}-\d{2}T")


def _record(**overrides):
    base = {
        "schema": "invest_ml.mvp_screen/v1",
        "not_a_verdict": True,
        "created_at": "20260903T120000Z",
        "code": {"sha": "0" * 40, "dirty": False},
        "data": {"sha256": "a" * 64, "rows": 10, "columns": 3, "symbols": 2},
        "config": {"arm": "large_q95_s20", "slots": 20},
        "config_sha256_8": "deadbeef",
        "result": {"cagr": 0.01},
        "gates": {},
        "pass": False,
    }
    base.update(overrides)
    return base


def test_gates_are_the_pre_registered_values() -> None:
    """Pinned so a disappointing run cannot be rescued by moving the bar."""
    assert GATES == {"min_cagr": 0.10, "max_drawdown": -0.20, "stress_fee": 0.010}


def test_window_serialises_as_a_structured_pair_not_a_range_string() -> None:
    """A "a~b" string becomes an unclassified candidate in holdout_audit."""
    window = Window("2022-02-01", "2023-12-31")

    assert window.as_dict() == {"start": "2022-02-01", "end": "2023-12-31"}
    assert "~" not in json.dumps(window.as_dict())


def test_record_carries_everything_needed_to_replay_it(tmp_path: Path) -> None:
    path = write_record(_record(), root=tmp_path)
    landed = json.loads(path.read_text(encoding="utf-8"))

    # The three identities that make a run replayable and countable.
    assert landed["code"]["sha"]
    assert "dirty" in landed["code"]
    assert landed["data"]["sha256"]
    assert landed["config_sha256_8"]


def test_record_is_marked_not_a_verdict_and_carries_no_adjudication_fields(
    tmp_path: Path,
) -> None:
    landed = json.loads(
        write_record(_record(), root=tmp_path).read_text(encoding="utf-8")
    )

    assert landed["not_a_verdict"] is True
    flat = json.dumps(landed)
    for forbidden in ("p_value", "pvalue", "fdr", "null_mean", "booked"):
        assert forbidden not in flat


def test_timestamps_are_compact_utc_so_the_audit_stays_clean(tmp_path: Path) -> None:
    """`holdout_audit` scans notes/** line by line for ISO dates; an expanded
    timestamp turns every record into a candidate needing human attestation."""
    path = write_record(_record(), root=tmp_path)
    landed = json.loads(path.read_text(encoding="utf-8"))

    assert COMPACT_UTC.match(landed["created_at"])
    assert not EXPANDED_ISO.search(path.read_text(encoding="utf-8"))


def test_filename_identifies_the_arm_and_the_config(tmp_path: Path) -> None:
    path = write_record(_record(), root=tmp_path)

    assert path.name == "20260903T120000Z-large_q95_s20-deadbeef.json"


def test_two_records_from_different_configs_do_not_collide(tmp_path: Path) -> None:
    a = write_record(_record(), root=tmp_path)
    b = write_record(
        _record(config_sha256_8="cafef00d", config={"arm": "large_q95_s20"}),
        root=tmp_path,
    )

    assert a != b
    assert len(list(tmp_path.glob("*.json"))) == 2


def test_window_mask_is_inclusive_on_both_ends() -> None:
    import pandas as pd

    dates = pd.DatetimeIndex(
        ["2022-01-31", "2022-02-01", "2023-12-31", "2024-01-01"], tz="UTC"
    )

    mask = Window("2022-02-01", "2023-12-31").mask(dates)

    assert list(mask) == [False, True, True, False]


def _git_repo(root: Path) -> None:
    for args in (
        ("init", "-q"),
        ("config", "user.email", "t@t"),
        ("config", "user.name", "t"),
    ):
        subprocess.run(("git", *args), cwd=root, check=True, capture_output=True)


def test_writing_a_record_does_not_make_the_next_record_look_dirty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The batch-position bug: an unscoped ``git status`` sees the untracked
    record the previous config just wrote, so every record after the first
    claimed the code was modified when nothing had been.  A provenance flag
    that flips on its own sibling is not provenance."""
    _git_repo(tmp_path)
    (tmp_path / "invest_ml").mkdir()
    (tmp_path / "invest_ml" / "m.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(("git", "add", "-A"), cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ("git", "commit", "-qm", "c"), cwd=tmp_path, check=True, capture_output=True
    )
    monkeypatch.setattr(mvp_run, "REPO_ROOT", tmp_path)

    assert mvp_run._git_state()["dirty"] is False

    # What a previous config in the same batch leaves behind.
    records = tmp_path / "notes" / "mvp-runs"
    records.mkdir(parents=True)
    (records / "20260903T000000Z-arm-deadbeef.json").write_text("{}", encoding="utf-8")
    assert mvp_run._git_state()["dirty"] is False

    # Counter-example: touching the code that computes the result must show.
    (tmp_path / "invest_ml" / "m.py").write_text("x = 2\n", encoding="utf-8")
    assert mvp_run._git_state()["dirty"] is True
