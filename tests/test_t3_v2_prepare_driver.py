"""The cutover driver exposes preparation phases, never formal execution."""

from __future__ import annotations

import pytest

from invest_ml.train import t3_v2_prepare_driver as driver


def test_cli_has_no_formal_execution_phase(capsys) -> None:
    with pytest.raises(SystemExit):
        driver.main(["formal-execution"])
    message = capsys.readouterr().err
    assert "invalid choice" in message
    assert "infrastructure" in message
    assert "reserve" in message
    assert "publish" in message


def test_driver_refuses_dirty_repository(monkeypatch) -> None:
    monkeypatch.setattr(driver, "_git", lambda *args: "dirty" if args[0] == "status" else "1" * 40)
    with pytest.raises(driver.T3V2CutoverError, match="clean committed"):
        driver._clean_commit()
