"""T2 preregistration matrix is mechanically auditable before execution."""

from __future__ import annotations

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MATRIX_PATH = REPO_ROOT / "notes" / "t2-preregistration.matrix.json"
DOC_PATH = REPO_ROOT / "notes" / "t2-preregistration.md"


def _matrix() -> dict:
    return json.loads(MATRIX_PATH.read_text(encoding="utf-8"))


def _walk(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def test_matrix_cells_are_select_only_and_do_not_touch_holdout() -> None:
    matrix = _matrix()
    cells = matrix["cells"]

    assert matrix["status"] == "superseded_not_executed"
    assert matrix["superseded_by"] == "openspec/changes/reopen-mvp-pit-financials"
    assert Path(REPO_ROOT / matrix["supersession_amendment"]).is_file()
    assert [cell["cell_id"] for cell in cells] == [
        "B1_label_21d_equiv",
        "A0_sector",
        "A1_dividends",
        "A2_fundamentals",
        "A3_chip_ext",
        "C1_timeout_exit",
    ]
    assert matrix["ranges"]["holdout_reserved_for_t3"] == [
        "2022-02-01",
        "2023-12-31",
    ]
    for cell in cells:
        assert cell["inner_metric_kind"] == "select"
        assert cell["holdout_touched"] is False
        assert "train_range" in cell and "select_range" in cell
        assert "holdout_range" not in cell
        assert "HOLDOUT" not in json.dumps(cell)


def test_gate_thresholds_are_explicit_and_common_to_every_cell() -> None:
    matrix = _matrix()
    assert matrix["gates"] == {
        "select_p_lt": 0.05,
        "select_n_gte": 1000,
        "select_net_at_0.5_gt": 0.0,
        "select_net_lift_gte_pp": 0.10,
    }
    expected = [
        "select_p < 0.05",
        "select_n >= 1000",
        "select_net_at_0.5 > 0",
        "select_net_lift >= 0.10pp",
    ]
    assert all(cell["kill_criteria"] == expected for cell in matrix["cells"])


def test_conditional_transitions_encode_a0_and_unconditional_c_axis() -> None:
    matrix = _matrix()
    by_id = {cell["cell_id"]: cell for cell in matrix["cells"]}

    assert by_id["A0_sector"]["on_fail"]["next_feature_state"] == "pc"
    assert by_id["A0_sector"]["on_fail"]["sector_status"] == "permanently_dropped"
    assert by_id["A0_sector"]["on_pass"]["next_feature_state"] == "pc_sector"
    assert by_id["A1_dividends"]["challenger_by_current_feature_state"]["pc"] == "pc_div"
    assert (
        by_id["A1_dividends"]["challenger_by_current_feature_state"]["pc_sector"]
        == "pc_sector_div"
    )
    assert by_id["A3_chip_ext"]["on_fail"]["next_cell"] == "C1_timeout_exit"
    assert "runs even if all B/A challengers fail" in by_id["C1_timeout_exit"]["active_when"]


def test_feature_states_are_hash_pinned_and_referenced_states_exist() -> None:
    matrix = _matrix()
    states = matrix["feature_states"]
    assert states["pc"]["feature_spec_id"] == "8a0fe70383c6"
    assert states["pc_sector"]["feature_spec_id"] == "b68ce0055ca1"
    assert all(state.get("feature_spec_id") for state in states.values())
    assert all(state.get("feature_spec_id") != "pending" for state in states.values())

    referenced = set()
    for node in _walk(matrix["cells"]):
        for key in (
            "feature_state",
            "next_feature_state",
            "finalist_feature_state",
        ):
            value = node.get(key)
            if isinstance(value, str) and value not in {"current", "challenger"}:
                referenced.add(value)
        mapping = node.get("challenger_by_current_feature_state")
        if isinstance(mapping, dict):
            referenced.update(mapping.keys())
            referenced.update(mapping.values())

    assert referenced <= set(states)


def test_every_cell_id_is_described_in_markdown() -> None:
    matrix = _matrix()
    doc = DOC_PATH.read_text(encoding="utf-8")
    for cell in matrix["cells"]:
        assert f"`{cell['cell_id']}`" in doc
