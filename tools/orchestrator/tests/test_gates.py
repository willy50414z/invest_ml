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
