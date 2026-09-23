from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

import invest_ml.train.freeze_run_evidence_export as exporter
from invest_ml.train.freeze_run_evidence_export import (
    EXPECTED_HOLDOUT,
    apply_export,
    check_export,
    gc_export,
)
from invest_ml.train.holdout_audit import (
    HOLDOUT_AUDIT_PATH,
    RUN_EVIDENCE_EXPORT_PATH,
    RUN_EVIDENCE_ROOT,
    _commit_index_map,
    _mechanical_container_match,
    _producer_identity,
    _repo_state_is_valid,
    _usage_windows,
    _valid_run_logical_path,
    audit_payload_sha256,
)


def _repo_state(
    name: str = "invest_ml",
    sha: str = "a" * 40,
    *,
    dirty: bool = False,
) -> dict[str, object]:
    return {
        "name": name,
        "root": "/repo",
        "head_sha": sha,
        "branch": "main",
        "dirty": dirty,
    }


def _identity_payload(*states: dict[str, object]) -> dict[str, object]:
    return {"manifest": {"repos": list(states)}}


@pytest.mark.parametrize(
    "path",
    [
        "/runs/a",
        "runs/../a",
        "runs/./a",
        "runs//a",
        "runs\\a",
        "other/a",
        "runs/a\x00b",
    ],
)
def test_run_logical_path_rejects_noncanonical_forms(path: str) -> None:
    assert _valid_run_logical_path(path) is False


def test_run_logical_path_accepts_canonical_posix_relative_path() -> None:
    assert _valid_run_logical_path("runs/job/report.json") is True


def test_repo_state_schema_is_exact() -> None:
    state = _repo_state()
    assert _repo_state_is_valid(state)
    assert not _repo_state_is_valid({**state, "unexpected": True})
    invalid = dict(state)
    invalid.pop("branch")
    assert not _repo_state_is_valid(invalid)


def test_identity_all_entries_proven_is_proven() -> None:
    one, two = _repo_state("invest_ml", "a" * 40), _repo_state("invest_lab", "b" * 40)
    index = {
        ("invest_ml", "a" * 40): {"committer_epoch": 100},
        ("invest_lab", "b" * 40): {"committer_epoch": 100},
    }
    result = _producer_identity(
        "runs/job/report.json",
        _identity_payload(one, two),
        {"recorded_mtime": 200},
        index,
    )
    assert result["verdict"] == "identity_proven"


def test_identity_proven_plus_dirty_is_absent() -> None:
    clean = _repo_state("invest_ml", "a" * 40)
    dirty = _repo_state("invest_lab", "b" * 40, dirty=True)
    index = {
        ("invest_ml", "a" * 40): {"committer_epoch": 100},
        ("invest_lab", "b" * 40): {"committer_epoch": 100},
    }
    result = _producer_identity(
        "runs/job/report.json",
        _identity_payload(clean, dirty),
        {"recorded_mtime": 200},
        index,
    )
    assert (result["verdict"], result["reason"]) == (
        "identity_absent",
        "working_tree_dirty",
    )


def test_producer_identity_record_predating_declared_commit_is_contradicted() -> None:
    state = _repo_state()
    result = _producer_identity(
        "runs/job/report.json",
        _identity_payload(state),
        {"recorded_mtime": 99},
        {("invest_ml", "a" * 40): {"committer_epoch": 100}},
    )
    assert (result["verdict"], result["reason"]) == (
        "identity_contradicted",
        "record_precedes_commit",
    )
    detail = result["producer_identity_declarations"][0]
    assert detail["time_source"] == "export_recorded_mtime"
    assert detail["contradiction_strength"] == "mutable_recorded_time"


def test_mtime_alone_never_proves_identity() -> None:
    early = _producer_identity("runs/a.log", {}, {"recorded_mtime": 1}, {})
    late = _producer_identity("runs/a.log", {}, {"recorded_mtime": 10**12}, {})
    assert early["verdict"] == late["verdict"] == "identity_absent"
    assert early["reason"] == late["reason"] == "no_declaration"


def test_family_token_is_explicitly_excluded_from_range_evidence() -> None:
    result = _producer_identity(
        "runs/a.log",
        {"family_for_booking": "ext::tw_short_tb::2022-2023"},
        {"recorded_mtime": 1},
        {},
    )
    assert (result["verdict"], result["reason"]) == (
        "identity_absent",
        "no_declaration",
    )
    assert result["excluded_identifier_fields"] == ["family_for_booking"]
    assert result["identifier_rule"] == "family_token_is_not_range_evidence"


def test_identity_duplicate_repo_name_is_declaration_invalid() -> None:
    result = _producer_identity(
        "runs/job/report.json",
        _identity_payload(_repo_state(), _repo_state(sha="b" * 40)),
        {"recorded_mtime": 200},
        {},
    )
    assert (result["verdict"], result["reason"]) == (
        "identity_absent",
        "declaration_invalid",
    )


def test_identity_valid_plus_malformed_retains_valid_entry() -> None:
    valid = _repo_state()
    result = _producer_identity(
        "runs/job/report.json",
        _identity_payload(valid, {"name": "broken"}),
        {"recorded_mtime": 200},
        {("invest_ml", "a" * 40): {"committer_epoch": 100}},
    )
    assert (result["verdict"], result["reason"]) == (
        "identity_absent",
        "declaration_invalid",
    )
    assert [row["repo"] for row in result["producer_identity_declarations"]] == [
        "invest_ml"
    ]


def test_identity_declaration_invalid_precedes_contradiction() -> None:
    valid = _repo_state()
    result = _producer_identity(
        "runs/job/report.json",
        _identity_payload(valid, {"name": "broken"}),
        {"recorded_mtime": 50},
        {("invest_ml", "a" * 40): {"committer_epoch": 100}},
    )
    assert result["producer_identity_declarations"][0]["verdict"] == "identity_contradicted"
    assert (result["verdict"], result["reason"]) == (
        "identity_absent",
        "declaration_invalid",
    )


def test_duplicate_repo_names_with_different_sha_are_indexed_but_invalid(
    tmp_path: Path,
) -> None:
    (tmp_path / "runs/job").mkdir(parents=True)
    (tmp_path / "runs/trials.jsonl").write_text("{}\n", encoding="utf-8")
    states = [
        _repo_state("invest_lab", "a" * 40),
        _repo_state("invest_lab", "b" * 40),
    ]
    (tmp_path / "runs/job/report.json").write_text(
        json.dumps(_identity_payload(*states)) + "\n", encoding="utf-8"
    )
    payload = apply_export(tmp_path, EXPECTED_HOLDOUT)
    assert {(row["repo"], row["head_sha"]) for row in payload["commit_index"]} == {
        ("invest_lab", "a" * 40),
        ("invest_lab", "b" * 40),
    }
    report = next(row for row in payload["logical_sources"] if row["path"].endswith("report.json"))
    assert report["declaration_invalid"] is True
    assert len(report["declarations"]) == 2


def test_commit_index_rejects_duplicate_and_malformed_entries() -> None:
    row = {"repo": "invest_ml", "head_sha": "a" * 40, "committer_epoch": 1}
    _, duplicate_valid = _commit_index_map([row, row])
    _, malformed_valid = _commit_index_map(
        [{"repo": "invest_ml", "head_sha": "a" * 40, "committer_epoch": "1"}]
    )
    assert duplicate_valid is False
    assert malformed_valid is False


def test_mechanical_container_accepts_all_list_lengths_without_shape_guessing() -> None:
    path = (("key", "symbols"), ("index", "0"), ("key", "violations"))
    scope = "runs/holding_cadence_audit/20260829T032957Z/report.json"
    row = {
        "kind": "unclassified_gap",
        "symbol": "1101",
        "prev_release": "2017-12-29",
        "next_release": "2018-01-19",
        "gap_days": 21,
        "classification": "unclassified",
    }
    for length in range(4):
        match = _mechanical_container_match(path, [row] * length, scope)
        assert match is not None and match.valid


def test_mechanical_container_rejects_unknown_violation_shape() -> None:
    path = (("key", "symbols"), ("index", "0"), ("key", "violations"))
    scope = "runs/holding_cadence_audit/20260829T032957Z/report.json"
    match = _mechanical_container_match(path, [{"kind": "weird_gap"}], scope)
    assert match is not None and not match.valid


@pytest.mark.parametrize("length", [0, 1, 3])
def test_usage_windows_applies_closed_container_schema_to_every_length(
    length: int,
) -> None:
    """The product walk must not inherit the historical two-item heuristic."""
    path = (("key", "symbols"), ("index", "0"), ("key", "violations"))
    scope = "runs/holding_cadence_audit/20260829T032957Z/report.json"
    row = {
        "kind": "unclassified_gap",
        "symbol": "1101",
        "prev_release": "2017-12-29",
        "next_release": "2018-01-19",
        "gap_days": 21,
        "classification": "unclassified",
    }
    findings: list[object] = []

    _usage_windows(
        {"symbols": [{"violations": [row] * length}]},
        findings=findings,
        schema_scope=scope,
    )

    parent = next(finding for finding in findings if finding.typed_path == path)
    assert parent.kind == "mechanical_container"
    assert parent.schema_match is not None and parent.schema_match.valid


def test_usage_windows_rejects_three_unknown_container_rows() -> None:
    """Unknown producer rows stay visible even when the container is not length two."""
    path = (("key", "symbols"), ("index", "0"), ("key", "violations"))
    scope = "runs/holding_cadence_audit/20260829T032957Z/report.json"
    findings: list[object] = []

    _usage_windows(
        {"symbols": [{"violations": [{"kind": "weird_gap"}] * 3}]},
        findings=findings,
        schema_scope=scope,
    )

    parent = next(finding for finding in findings if finding.typed_path == path)
    assert parent.kind == "unresolved"
    assert parent.schema_match is not None
    assert parent.schema_match.reason == "violation_row_outside_closed_union"


@pytest.mark.parametrize("symbols", [[], ["1101"], ["1101", "1102", "1103"]])
def test_usage_windows_accepts_all_legal_tw_symbol_list_lengths(
    symbols: list[str],
) -> None:
    """A closed set field remains observable for empty and non-two lengths."""
    path = (
        ("key", "boundary_warmup"),
        ("key", "rows"),
        ("index", "0"),
        ("key", "budget_understated_symbols"),
    )
    scope = "runs/t1_smoke/20260825T094608Z/report.json"
    findings: list[object] = []

    _usage_windows(
        {"boundary_warmup": {"rows": [{"budget_understated_symbols": symbols}]}},
        findings=findings,
        schema_scope=scope,
    )

    field = next(finding for finding in findings if finding.typed_path == path)
    assert field.kind == "mechanical_non_temporal"
    assert field.schema_match is not None and field.schema_match.valid


def test_usage_windows_rejects_duplicate_tw_symbol_list() -> None:
    path = (
        ("key", "boundary_warmup"),
        ("key", "rows"),
        ("index", "0"),
        ("key", "budget_understated_symbols"),
    )
    findings: list[object] = []

    _usage_windows(
        {"boundary_warmup": {"rows": [{"budget_understated_symbols": ["1101", "1101"]}]}},
        findings=findings,
        schema_scope="runs/t1_smoke/20260825T094608Z/report.json",
    )

    field = next(finding for finding in findings if finding.typed_path == path)
    assert field.kind == "unresolved"
    assert field.schema_match is not None
    assert field.schema_match.reason == "not_a_unique_tw_symbol_list"


def test_real_report_shape_first_findings_are_all_reconciled() -> None:
    """The frozen result comes from full producer reports, not a narrowed fixture."""
    payload = json.loads(HOLDOUT_AUDIT_PATH.read_text(encoding="utf-8"))
    reports = payload["faces"]["reports"]
    assert not any(
        row["classification"] == "shape_first_candidates_unreconciled"
        for row in reports["unverifiable_hits"]
    )
    # Trial 31 contributes four exact-scope source declarations; Trial 32 adds
    # six source declarations plus its ranking tie-break contract. Keep the
    # count exact so a future producer-shape drift remains visible.
    assert reports["counts"]["mechanical_non_temporal"] == 348
    assert reports["counts"]["mechanical_container"] == 908


def _minimal_run_tree(root: Path) -> None:
    (root / "runs/job").mkdir(parents=True)
    (root / "runs/trials.jsonl").write_text("{}\n", encoding="utf-8")
    (root / "runs/job/report.json").write_text(
        json.dumps({"result": "ok"}) + "\n", encoding="utf-8"
    )


def test_apply_keeps_old_generation_until_explicit_gc(tmp_path: Path) -> None:
    _minimal_run_tree(tmp_path)
    first = apply_export(tmp_path, EXPECTED_HOLDOUT)
    first_root = tmp_path / RUN_EVIDENCE_ROOT / first["generation_id"]
    first_bytes = {
        path.relative_to(first_root): path.read_bytes()
        for path in first_root.rglob("*")
        if path.is_file()
    }
    (tmp_path / "runs/job/report.json").write_text(
        json.dumps({"result": "changed"}) + "\n", encoding="utf-8"
    )
    second = apply_export(tmp_path, EXPECTED_HOLDOUT)
    assert second["generation_id"] != first["generation_id"]
    assert first_root.is_dir()
    assert all((first_root / path).read_bytes() == data for path, data in first_bytes.items())
    ok, reason = check_export(tmp_path, EXPECTED_HOLDOUT)
    assert not ok and "--gc" in reason
    gc_export(tmp_path, EXPECTED_HOLDOUT)
    assert not first_root.exists()
    assert (tmp_path / RUN_EVIDENCE_ROOT / second["generation_id"]).is_dir()


def test_derived_only_source_change_rotates_generation(tmp_path: Path) -> None:
    """The content address includes source bytes even when only a summary is committed."""
    _minimal_run_tree(tmp_path)
    derived = tmp_path / "runs/job/large.log"
    derived.write_text("a" * (exporter.COPY_LIMIT_BYTES + 1), encoding="utf-8")
    first = apply_export(tmp_path, EXPECTED_HOLDOUT)

    derived.write_text("b" * (exporter.COPY_LIMIT_BYTES + 1), encoding="utf-8")
    second = apply_export(tmp_path, EXPECTED_HOLDOUT)

    assert second["generation_id"] != first["generation_id"]


def test_apply_rejects_source_race_after_live_hash(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A producer rewrite during capture must not publish a mixed generation."""
    _minimal_run_tree(tmp_path)
    source = tmp_path / "runs/job/large.log"
    source.write_text("a" * (exporter.COPY_LIMIT_BYTES + 1), encoding="utf-8")
    original_sha256 = exporter._sha256_file
    mutated = False

    def mutate_after_hash(path: Path) -> str:
        nonlocal mutated
        digest = original_sha256(path)
        if path == source and not mutated:
            mutated = True
            source.write_text(
                "b" * (exporter.COPY_LIMIT_BYTES + 1),
                encoding="utf-8",
            )
        return digest

    monkeypatch.setattr(exporter, "_sha256_file", mutate_after_hash)

    with pytest.raises(exporter.RunEvidenceExportError, match="changed while snapshotting"):
        apply_export(tmp_path, EXPECTED_HOLDOUT)
    assert mutated is True
    assert not (tmp_path / RUN_EVIDENCE_EXPORT_PATH).exists()


def test_apply_fsync_and_rename_order(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pin the durability boundary: generation first, durable index switch last."""
    _minimal_run_tree(tmp_path)
    events: list[str] = []
    original_fsync = exporter.os.fsync
    original_replace = exporter.os.replace

    def observed_fsync(descriptor: int) -> None:
        events.append("fsync")
        original_fsync(descriptor)

    def observed_replace(source: str | Path, destination: str | Path) -> None:
        label = "generation_rename" if Path(source).is_dir() else "index_replace"
        events.append(label)
        original_replace(source, destination)

    monkeypatch.setattr(exporter.os, "fsync", observed_fsync)
    monkeypatch.setattr(exporter.os, "replace", observed_replace)
    apply_export(tmp_path, EXPECTED_HOLDOUT)

    generation_index = events.index("generation_rename")
    index_index = events.index("index_replace")
    assert "fsync" in events[:generation_index]
    assert "fsync" in events[generation_index + 1 : index_index]
    assert "fsync" in events[index_index + 1 :]


def test_export_rejects_generation_id_injection(tmp_path: Path) -> None:
    _minimal_run_tree(tmp_path)
    apply_export(tmp_path, EXPECTED_HOLDOUT)
    index = tmp_path / RUN_EVIDENCE_EXPORT_PATH
    payload = json.loads(index.read_text(encoding="utf-8"))
    payload["generation_id"] = "../escape"
    payload["sha256"] = audit_payload_sha256(payload)
    index.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    ok, _ = check_export(tmp_path, EXPECTED_HOLDOUT)
    assert ok is False


def test_export_rejects_rehashed_but_unbound_generation_id(tmp_path: Path) -> None:
    """A valid-looking ID is still rejected when it is not the descriptor digest."""
    _minimal_run_tree(tmp_path)
    apply_export(tmp_path, EXPECTED_HOLDOUT)
    index = tmp_path / RUN_EVIDENCE_EXPORT_PATH
    payload = json.loads(index.read_text(encoding="utf-8"))
    payload["generation_id"] = (
        "0" * 16 if payload["generation_id"] != "0" * 16 else "1" * 16
    )
    payload["sha256"] = audit_payload_sha256(payload)
    index.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    ok, reason = check_export(tmp_path, EXPECTED_HOLDOUT)

    assert ok is False
    assert reason == "export_schema_invalid"


def test_export_rejects_symlinked_copy(tmp_path: Path) -> None:
    _minimal_run_tree(tmp_path)
    payload = apply_export(tmp_path, EXPECTED_HOLDOUT)
    row = next(item for item in payload["logical_sources"] if item["storage"] == "copy")
    copy_path = tmp_path / RUN_EVIDENCE_ROOT / payload["generation_id"] / row["path"]
    original = copy_path.with_suffix(copy_path.suffix + ".original")
    copy_path.rename(original)
    copy_path.symlink_to(original.name)
    ok, _ = check_export(tmp_path, EXPECTED_HOLDOUT)
    assert ok is False


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFO is not available")
def test_export_rejects_fifo_copy(tmp_path: Path) -> None:
    _minimal_run_tree(tmp_path)
    payload = apply_export(tmp_path, EXPECTED_HOLDOUT)
    row = next(item for item in payload["logical_sources"] if item["storage"] == "copy")
    copy_path = tmp_path / RUN_EVIDENCE_ROOT / payload["generation_id"] / row["path"]
    copy_path.unlink()
    os.mkfifo(copy_path)
    ok, _ = check_export(tmp_path, EXPECTED_HOLDOUT)
    assert ok is False
