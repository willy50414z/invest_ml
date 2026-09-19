from __future__ import annotations

from datetime import date

from invest_ml.train.freeze_temporal_applicability import _availability


def test_source_availability_is_half_open_and_outcome_free() -> None:
    result = _availability(
        {
            "1000": {"x": {"first": "2014-01-03", "last": "2020-01-01", "rows": 2}},
            "1001": {"x": {"first": "2013-12-31", "last": "2021-12-31", "rows": 4}},
            "1002": {"x": None},
        },
        ["x", "missing"],
    )

    assert result == {
        "x": ["2013-12-31", "2022-01-01"],
        "missing": None,
    }
    assert date.fromisoformat(result["x"][0]) < date.fromisoformat(result["x"][1])
