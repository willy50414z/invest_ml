"""The 生死線 gates (layer 0/1/2).

Both directions matter here, and the negative cases matter more: a gate that
fires on innocent work gets switched off by the first person it blocks, and
then it protects nothing. So every rule is pinned with a near-miss that must
NOT fire alongside the hit that must.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gates  # noqa: E402
import runlog  # noqa: E402
from contract import State  # noqa: E402


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    """A throwaway git repo shaped like invest_ml, with one base commit."""
    (tmp_path / "invest_ml" / "feature").mkdir(parents=True)
    (tmp_path / "invest_ml" / "train").mkdir(parents=True)
    (tmp_path / "universe").mkdir()
    (tmp_path / "docs").mkdir()
    (tmp_path / "invest_ml" / "feature" / "build.py").write_text("X = 1\n", encoding="utf-8")
    (tmp_path / "universe" / "tw_long_tb_v1.json").write_text("{}\n", encoding="utf-8")
    for args in (
        ("init", "-q"),
        ("add", "-A"),
        ("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base"),
    ):
        subprocess.run(("git", *args), cwd=tmp_path, check=True, capture_output=True)
    return tmp_path


def _write(repo: Path, rel: str, body: str) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


# ── layer 0 ──────────────────────────────────────────────────────────


def test_booking_credential_in_the_environment_refuses_to_start(tmp_path: Path) -> None:
    with pytest.raises(gates.BookingReachable, match="REGISTRY_DB_URL"):
        gates.assert_booking_unreachable(
            {"REGISTRY_DB_URL": "postgres://x"}, repo_root=tmp_path
        )


def test_booking_credential_in_a_dotenv_also_refuses(tmp_path: Path) -> None:
    # A shell-capable agent can source it, so "not in os.environ" is not enough.
    (tmp_path / ".env").write_text("REGISTRY_DB_URL=postgres://x\n", encoding="utf-8")
    with pytest.raises(gates.BookingReachable, match=".env"):
        gates.assert_booking_unreachable({}, repo_root=tmp_path)


def test_no_credential_anywhere_is_fine(tmp_path: Path) -> None:
    gates.assert_booking_unreachable({}, repo_root=tmp_path)


def test_any_dotenv_is_checked_not_just_dot_env(tmp_path: Path) -> None:
    # `langgraph dev` loads the file named by langgraph.json (.env.langgraph).
    (tmp_path / ".env.langgraph").write_text("REGISTRY_DB_URL=postgres://x\n", encoding="utf-8")
    with pytest.raises(gates.BookingReachable, match=r"\.env\.langgraph:1"):
        gates.assert_booking_unreachable({}, repo_root=tmp_path)


@pytest.mark.parametrize(
    "body",
    [
        "# REGISTRY_DB_URL is deliberately absent — it is the layer-0 gate\n",
        "  #REGISTRY_DB_URL=postgres://x\n",
        "REGISTRY_DB_URL=\n",
        'REGISTRY_DB_URL=""\n',
        "OTHER_REGISTRY_DB_URL_NOTE=see the readme\n",
    ],
)
def test_documenting_the_variable_is_not_defining_it(tmp_path: Path, body: str) -> None:
    # The false positive that actually happened: .env.langgraph explains in a
    # COMMENT that the credential is deliberately absent, and a substring check
    # fired on its own documentation. A gate that cries wolf gets switched off.
    (tmp_path / ".env.langgraph").write_text(body, encoding="utf-8")
    gates.assert_booking_unreachable({}, repo_root=tmp_path)


def test_an_exported_assignment_still_counts(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(
        "# notes\nexport REGISTRY_DB_URL='postgres://x'\n", encoding="utf-8"
    )
    with pytest.raises(gates.BookingReachable, match=r"\.env:2"):
        gates.assert_booking_unreachable({}, repo_root=tmp_path)


# ── layer 1: what must fire ──────────────────────────────────────────


def test_touching_the_frozen_universe_needs_a_human(repo: Path) -> None:
    hits, _ = gates.scan_diff(["universe/tw_long_tb_v1.json"], repo_root=repo)
    assert [h.gate for h in hits] == ["frozen-universe"]
    assert hits[0].severity == gates.HUMAN_REQUIRED


def test_touching_the_trial_ledger_needs_a_human(repo: Path) -> None:
    hits, _ = gates.scan_diff(["invest_ml/train/ledger.py"], repo_root=repo)
    assert [h.gate for h in hits] == ["trial-ledger"]


def test_reimplementing_the_judge_needs_a_human(repo: Path) -> None:
    _write(repo, "invest_ml/train/mine.py", "def compute_metrics(x):\n    return x\n")
    hits, _ = gates.scan_diff(["invest_ml/train/mine.py"], repo_root=repo)
    assert [h.gate for h in hits] == ["judge-reimplemented"]
    assert "compute_metrics" in hits[0].detail


def test_orchestrator_import_in_the_package_is_fatal_not_escalated(repo: Path) -> None:
    _write(repo, "invest_ml/feature/oops.py", "import httpx\n")
    hits, _ = gates.scan_diff(["invest_ml/feature/oops.py"], repo_root=repo)
    assert [h.gate for h in hits] == ["dependency-boundary"]
    assert hits[0].severity == gates.FAILED
    assert gates.GateReport(hits=hits).redirect is State.FAILED


def test_failed_outranks_human_required(repo: Path) -> None:
    _write(repo, "invest_ml/feature/oops.py", "import langgraph\n")
    hits, _ = gates.scan_diff(
        ["invest_ml/feature/oops.py", "universe/tw_long_tb_v1.json"], repo_root=repo
    )
    assert {h.gate for h in hits} == {"dependency-boundary", "frozen-universe"}
    assert gates.GateReport(hits=hits).redirect is State.FAILED


def test_sibling_repo_moving_during_the_run_needs_a_human(repo: Path) -> None:
    hits, _ = gates.scan_diff([], repo_root=repo, invest_lab_baseline="was-clean")
    # the live fingerprint will not equal this fabricated baseline
    assert [h.gate for h in hits] == ["sibling-repo"]


# ── layer 1: what must NOT fire ──────────────────────────────────────


def test_a_docstring_naming_the_judge_is_not_a_reimplementation(repo: Path) -> None:
    _write(
        repo,
        "invest_ml/feature/notes.py",
        '"""compute_metrics and matched_n_pvalue belong to invest_lab."""\n'
        "from invest_lab.indicators import rsi\n"
        "compute_outcomes = None  # a name, not a definition\n",
    )
    hits, _ = gates.scan_diff(["invest_ml/feature/notes.py"], repo_root=repo)
    assert hits == ()


def test_calling_the_judge_is_the_point_and_must_pass(repo: Path) -> None:
    _write(
        repo,
        "invest_ml/adjudicate/run.py",
        "from research_workflow_v3.engine import adjudicate_external_signal\n"
        "def go(df, mask):\n    return adjudicate_external_signal(df, mask)\n",
    )
    hits, _ = gates.scan_diff(["invest_ml/adjudicate/run.py"], repo_root=repo)
    assert hits == ()


def test_docs_only_change_is_clean_and_earns_no_code_review(repo: Path) -> None:
    hits, needs_review = gates.scan_diff(["docs/README.md", "task.md"], repo_root=repo)
    assert hits == () and needs_review is False


def test_deleted_file_does_not_crash_the_scan(repo: Path) -> None:
    hits, _ = gates.scan_diff(["invest_ml/feature/gone.py"], repo_root=repo)
    assert hits == ()


# ── code-review trigger ──────────────────────────────────────────────


@pytest.mark.parametrize(
    "path,expected",
    [
        ("invest_ml/feature/build.py", True),
        ("invest_ml/train/frames.py", True),
        ("invest_ml/adjudicate/run.py", False),
        ("notes/x.md", False),
    ],
)
def test_code_review_is_turned_on_by_the_diff(repo: Path, path: str, expected: bool) -> None:
    _, needs_review = gates.scan_diff([path], repo_root=repo)
    assert needs_review is expected


def test_editing_gates_py_turns_on_code_review(repo: Path) -> None:
    _, needs_review = gates.scan_diff(["tools/orchestrator/gates.py"], repo_root=repo)
    assert needs_review is True


# ── layer 2: pytest count ────────────────────────────────────────────


def test_parse_passed_count_uses_the_last_pytest_summary() -> None:
    out = "old note: 12 passed\n================ 466 passed in 1.23s ================"
    assert gates.parse_passed_count(out) == 466


def test_parse_passed_count_returns_none_when_summary_is_absent() -> None:
    assert gates.parse_passed_count("collection failed before pytest summary") is None


def test_pytest_count_dropping_needs_a_human() -> None:
    hits = gates.scan_test_regression(current=465, baseline=466)
    assert [h.gate for h in hits] == ["test-count-regression"]


def test_startup_baseline_capture_failure_sentinel_fails_closed() -> None:
    hits = gates.scan_test_regression(current=466, baseline=gates.INVALID_TEST_BASELINE)
    assert [h.gate for h in hits] == ["test-count-regression"]
    assert "Startup" in hits[0].detail


def test_unparseable_pytest_output_fails_closed_not_zero_or_infinite() -> None:
    hits = gates.scan_test_regression(current=None, baseline=466)
    assert [h.gate for h in hits] == ["test-count-regression"]
    assert "parseable" in hits[0].detail


def test_pytest_count_holding_steady_is_clean() -> None:
    assert gates.scan_test_regression(current=466, baseline=466) == ()


def test_evaluate_compares_the_current_pytest_count(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gates, "run_research_suite", lambda **kw: (True, "465 passed", 465))
    report = gates.evaluate("HEAD", repo_root=repo, test_baseline=466)
    assert "test-count-regression" in {h.gate for h in report.hits}


# ── layer 3: AGENTS.md memory blocks ─────────────────────────────────


def test_agents_md_with_cao_memory_marker_needs_a_human(repo: Path) -> None:
    _write(repo, "AGENTS.md", "<!-- cao-memory:begin -->\n<cao-memory>\n")
    hits = gates.scan_agents_md(["AGENTS.md"], repo_root=repo, base_ref="HEAD")
    assert [h.gate for h in hits] == ["agents-md-cao-memory"]


def test_agents_md_marker_already_in_base_ref_is_not_this_diffs_fault(repo: Path) -> None:
    _write(repo, "AGENTS.md", "<!-- cao-memory:begin -->\n<cao-memory>\n")
    subprocess.run(("git", "add", "AGENTS.md"), cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ("git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "agents"),
        cwd=repo,
        check=True,
        capture_output=True,
    )
    _write(repo, "AGENTS.md", "<!-- cao-memory:begin -->\n<cao-memory>\n# unrelated\n")
    assert gates.scan_agents_md(["AGENTS.md"], repo_root=repo, base_ref="HEAD") == ()


def test_agents_md_removing_the_marker_is_clean(repo: Path) -> None:
    _write(repo, "AGENTS.md", "<!-- cao-memory:begin -->\n<cao-memory>\n")
    subprocess.run(("git", "add", "AGENTS.md"), cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ("git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "agents"),
        cwd=repo,
        check=True,
        capture_output=True,
    )
    _write(repo, "AGENTS.md", "# clean contract\n")
    assert gates.scan_agents_md(["AGENTS.md"], repo_root=repo, base_ref="HEAD") == ()


def test_agents_md_new_file_with_marker_needs_a_human(repo: Path) -> None:
    _write(repo, "AGENTS.md", "<cao-memory>\n")
    hits = gates.scan_agents_md(["AGENTS.md"], repo_root=repo, base_ref="HEAD")
    assert [h.gate for h in hits] == ["agents-md-cao-memory"]


# ── layer 3: untracked files and docs sync ───────────────────────────


def test_untracked_scratch_file_needs_a_human(repo: Path) -> None:
    _write(repo, "scratch.txt", "debug\n")
    hits = gates.scan_untracked_files(repo_root=repo)
    assert [h.gate for h in hits] == ["unexpected-untracked-files"]
    assert "scratch.txt" in hits[0].detail


def test_untracked_file_under_notes_workflow_runs_is_exempt(repo: Path) -> None:
    _write(repo, "notes/workflow-runs/run.md", "digest\n")
    assert gates.scan_untracked_files(repo_root=repo) == ()


def test_staged_new_file_is_not_untracked(repo: Path) -> None:
    _write(repo, "tools/orchestrator/new_gate_test.py", "X = 1\n")
    subprocess.run(
        ("git", "add", "tools/orchestrator/new_gate_test.py"),
        cwd=repo,
        check=True,
        capture_output=True,
    )
    assert gates.scan_untracked_files(repo_root=repo) == ()


def test_invest_ml_change_without_docs_needs_a_human() -> None:
    hits = gates.scan_docs_sync(["invest_ml/feature/build.py"])
    assert [h.gate for h in hits] == ["docs-sync"]


def test_invest_ml_change_with_docs_change_is_clean() -> None:
    assert gates.scan_docs_sync(["invest_ml/feature/build.py", "docs/04-feature.md"]) == ()


# ── independent review flag ──────────────────────────────────────────


def test_frozen_universe_hit_also_flags_independent_review(repo: Path) -> None:
    hit = gates.GateHit("frozen-universe", gates.HUMAN_REQUIRED, "x")
    reasons = gates.independent_review_reasons(
        ["universe/x.json"],
        [hit],
        repo_root=repo,
        base_ref="HEAD",
        current_passed=466,
        test_baseline=466,
    )
    assert reasons == ("layer 1 touched frozen universe or trial ledger",)


def test_judge_reimplemented_hit_does_not_flag_independent_review(repo: Path) -> None:
    hit = gates.GateHit("judge-reimplemented", gates.HUMAN_REQUIRED, "x")
    reasons = gates.independent_review_reasons(
        ["invest_ml/train/x.py"],
        [hit],
        repo_root=repo,
        base_ref="HEAD",
        current_passed=466,
        test_baseline=466,
    )
    assert reasons == ()


def test_gates_py_self_edit_flags_independent_review(repo: Path) -> None:
    reasons = gates.independent_review_reasons(
        ["tools/orchestrator/gates.py"],
        [],
        repo_root=repo,
        base_ref="HEAD",
        current_passed=466,
        test_baseline=466,
    )
    assert reasons == ("tools/orchestrator/gates.py changed",)


def test_new_fake_gate_function_without_new_tests_flags_independent_review(repo: Path) -> None:
    _write(repo, "tools/orchestrator/gates_extra.py", "def enforce_new_gate():\n    pass\n")
    reasons = gates.independent_review_reasons(
        ["tools/orchestrator/gates_extra.py"],
        [],
        repo_root=repo,
        base_ref="HEAD",
        current_passed=466,
        test_baseline=466,
    )
    assert any("enforce_new_gate" in reason for reason in reasons)


def test_new_gate_named_function_with_matching_new_tests_does_not_flag(repo: Path) -> None:
    _write(repo, "tools/orchestrator/gates_extra.py", "def enforce_new_gate():\n    pass\n")
    reasons = gates.independent_review_reasons(
        ["tools/orchestrator/gates_extra.py"],
        [],
        repo_root=repo,
        base_ref="HEAD",
        current_passed=467,
        test_baseline=466,
    )
    assert reasons == ()


@pytest.mark.parametrize("current,baseline", [(None, 466), (466, None), (466, -1)])
def test_independent_review_flag_does_not_misfire_when_baseline_is_invalid(
    repo: Path, current: int | None, baseline: int | None
) -> None:
    _write(repo, "tools/orchestrator/gates_extra.py", "def assert_new_gate():\n    pass\n")
    reasons = gates.independent_review_reasons(
        ["tools/orchestrator/gates_extra.py"],
        [],
        repo_root=repo,
        base_ref="HEAD",
        current_passed=current,
        test_baseline=baseline,
    )
    assert reasons == ()


# ── trial ledger accounting ──────────────────────────────────────────


def test_trial_ledger_gate_is_noop_without_a_baseline(repo: Path) -> None:
    hits = gates.scan_trial_ledger(
        ["invest_ml/train/model.py"], repo_root=repo, experiment_ran=True
    )
    assert hits == ()


def test_trial_ledger_gate_is_noop_when_experiment_did_not_run(repo: Path) -> None:
    hits = gates.scan_trial_ledger(
        ["invest_ml/train/model.py"],
        repo_root=repo,
        experiment_ran=False,
        trials_baseline_count=1,
    )
    assert hits == ()


def test_trial_ledger_gate_fires_when_experiment_ran_and_ledger_flat(repo: Path) -> None:
    _write(repo, "runs/trials.jsonl", '{"trial": 1}\n')
    hits = gates.scan_trial_ledger(
        ["invest_ml/train/model.py"],
        repo_root=repo,
        experiment_ran=True,
        trials_baseline_count=1,
    )
    assert [h.gate for h in hits] == ["trial-not-recorded"]


def test_trial_ledger_gate_passes_when_ledger_grew(repo: Path) -> None:
    _write(repo, "runs/trials.jsonl", '{"trial": 1}\n{"trial": 2}\n')
    hits = gates.scan_trial_ledger(
        ["invest_ml/train/model.py"],
        repo_root=repo,
        experiment_ran=True,
        trials_baseline_count=1,
    )
    assert hits == ()


# ── CLI and digest plumbing ──────────────────────────────────────────


def test_cli_help_imports_cleanly_via_dash_m() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "tools.orchestrator.gates", "--help"],
        cwd=Path(__file__).resolve().parents[3],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0
    assert "--base-ref" in proc.stdout


def test_cli_reports_clean_repo_with_zero_exit(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = gates.main(["--base-ref", "HEAD", "--repo-root", str(repo), "--no-suite"])
    captured = capsys.readouterr()
    assert code == 0
    assert "no gate hits" in captured.out


def test_cli_prints_hit_list_for_humans(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "scratch.txt", "debug\n")
    code = gates.main(["--base-ref", "HEAD", "--repo-root", str(repo), "--no-suite"])
    captured = capsys.readouterr()
    assert code == 1
    assert "gate hits:" in captured.out
    assert "unexpected-untracked-files" in captured.out


def test_changed_files_raises_on_unknown_base_ref(repo: Path) -> None:
    # A broken baseline must not come back as "zero files changed": that is
    # the fail-open the CLI used to have, and the whole point of layer 3 is
    # that the gate fails closed instead.
    with pytest.raises(ValueError, match="does not resolve to a commit"):
        gates.changed_files("NOT_A_REAL_SHA", repo_root=repo)


def test_cli_fails_closed_on_unknown_base_ref(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = gates.main(
        ["--base-ref", "NOT_A_REAL_SHA", "--repo-root", str(repo), "--no-suite"]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "NOT_A_REAL_SHA" in captured.err
    assert "no gate hits" not in captured.out


def test_digest_shows_independent_review_reasons_from_facts(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "claims.jsonl").write_text("", encoding="utf-8")
    (run_dir / "facts.jsonl").write_text(
        '{"event":"gates","needs_independent_review":true,'
        '"independent_review_reasons":["tools/orchestrator/gates.py changed"]}\n',
        encoding="utf-8",
    )
    path = runlog.write_digest(
        run_id="r1",
        run_dir=run_dir,
        task="task",
        final_state="DONE",
        state={"gate_hits": [], "changed_files": []},
        out_dir=tmp_path / "notes",
    )
    text = path.read_text(encoding="utf-8")
    assert "## 需要獨立覆核" in text
    assert "tools/orchestrator/gates.py changed" in text


# ── plumbing ─────────────────────────────────────────────────────────


def test_changed_files_includes_untracked(repo: Path) -> None:
    _write(repo, "invest_ml/train/brand_new.py", "X = 2\n")
    _write(repo, "invest_ml/feature/build.py", "X = 3\n")
    changed = gates.changed_files("HEAD", repo_root=repo)
    # a NEW module reimplementing the judge has no diff against the base; the
    # scan would be worthless without untracked files in it
    assert "invest_ml/train/brand_new.py" in changed
    assert "invest_ml/feature/build.py" in changed


def test_clean_report_routes_normally() -> None:
    assert gates.GateReport().redirect is None
    assert "no gate hits" in gates.GateReport().summary()
