"""Advisory evidence helpers for deterministic-gate interrupts.

Nothing here decides a route.  The graph already knows the deterministic gate
must stop; these helpers only gather readable diff context for the payload.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, Dict, Optional

from config import REPO_ROOT

PATCH_LIMIT = 20_000


def _git(repo_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ("git", *args),
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )


def diff_evidence(
    base_ref: Optional[str],
    *,
    repo_root: Path = REPO_ROOT,
    patch_limit: int = PATCH_LIMIT,
) -> Dict[str, Any]:
    """Return a bounded diff snapshot, never raising to the caller."""
    evidence: Dict[str, Any] = {
        "base_ref": base_ref or "",
        "name_status": "",
        "diff_stat": "",
        "patch": "",
        "truncated": False,
    }
    try:
        root = Path(repo_root)
        if not (root / ".git").exists():
            evidence["error"] = f"not a git repository: {root}"
            return evidence
        if not base_ref:
            evidence["error"] = "base_ref is empty"
            return evidence
        verify = _git(root, "rev-parse", "--verify", f"{base_ref}^{{commit}}")
        if verify.returncode != 0:
            evidence["error"] = (verify.stderr or verify.stdout).strip()
            return evidence

        name_status = _git(root, "diff", "--name-status", base_ref)
        stat = _git(root, "diff", "--stat", base_ref)
        patch = _git(root, "diff", "--no-ext-diff", "--unified=3", base_ref)
        for key, proc in (
            ("name_status", name_status),
            ("diff_stat", stat),
            ("patch", patch),
        ):
            if proc.returncode != 0:
                evidence["error"] = (proc.stderr or proc.stdout).strip()
                return evidence
            evidence[key] = proc.stdout
        if len(evidence["patch"]) > patch_limit:
            evidence["patch"] = evidence["patch"][:patch_limit]
            evidence["truncated"] = True
        return evidence
    except Exception as exc:  # pragma: no cover - exact subprocess failures vary
        evidence["error"] = f"{type(exc).__name__}: {exc}"
        return evidence
