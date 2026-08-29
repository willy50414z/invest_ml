from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import factcheck  # noqa: E402


def _git(repo: Path, *args: str) -> None:
    subprocess.run(("git", *args), cwd=repo, check=True, capture_output=True, text=True)


def test_diff_evidence_reports_non_git_without_raising(tmp_path: Path) -> None:
    evidence = factcheck.diff_evidence("HEAD", repo_root=tmp_path)
    assert "error" in evidence
    assert evidence["ran"] is not True if "ran" in evidence else True


def test_diff_evidence_reports_bad_base_without_raising(tmp_path: Path) -> None:
    _git(tmp_path, "init")
    evidence = factcheck.diff_evidence("missing-ref", repo_root=tmp_path)
    assert "error" in evidence
    assert evidence["patch"] == ""


def test_diff_evidence_truncates_large_patch(tmp_path: Path) -> None:
    _git(tmp_path, "init")
    _git(tmp_path, "config", "user.email", "test@example.com")
    _git(tmp_path, "config", "user.name", "Test")
    path = tmp_path / "data.txt"
    path.write_text("base\n", encoding="utf-8")
    _git(tmp_path, "add", "data.txt")
    _git(tmp_path, "commit", "-m", "base")

    path.write_text("base\n" + ("x" * 1000) + "\n", encoding="utf-8")
    evidence = factcheck.diff_evidence("HEAD", repo_root=tmp_path, patch_limit=80)
    assert evidence["truncated"] is True
    assert len(evidence["patch"]) == 80
    assert "data.txt" in evidence["name_status"]
