"""The research package must not depend on the development orchestrator.

CLAUDE.md's dependency boundary is that ``invest-lab[adjudication]`` — and by
extension anything ``invest_ml`` pulls into the same process — stays free of
langgraph and of HTTP clients.  ``tools/orchestrator/`` is a DEV TOOL that
drives CAO agents; it happens to live in this repo, and the failure mode is
someone importing a helper from it into a feature or training module because it
was convenient.  That would put langgraph into the install closure of the
research path, silently.

A grep in a README is not a boundary.  This is, and it runs in the default
suite (``testpaths = ["tests"]``) so it fails the same run a verdict is
supposed to be green in.
"""

from __future__ import annotations

import ast
import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGE = REPO_ROOT / "invest_ml"

# Top-level module names invest_ml may never import.  The orchestrator's own
# modules are flat (`from cao_client import ...`), which is exactly why they are
# easy to import by accident once tools/orchestrator is on sys.path.
FORBIDDEN = {
    "langgraph",
    "langgraph_checkpoint",
    "httpx",
    "cao_client",
    "cao_state",
    "contract",
    "reconcile",
}


def _imported_roots(path: Path) -> set[str]:
    """Top-level module names imported by *path*, via AST (not text matching).

    Text matching would flag the word ``contract`` in a docstring; only real
    import statements are a dependency.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # relative import — always inside invest_ml
                continue
            if node.module:
                roots.add(node.module.split(".")[0])
    return roots


def _package_sources() -> list[Path]:
    return sorted(p for p in PACKAGE.rglob("*.py") if "__pycache__" not in p.parts)


def test_the_package_has_sources_to_check() -> None:
    # Guards against the scan silently passing because the glob found nothing.
    assert len(_package_sources()) > 10


@pytest.mark.parametrize("path", _package_sources(), ids=lambda p: p.name)
def test_no_orchestrator_imports_in_invest_ml(path: Path) -> None:
    offending = sorted(_imported_roots(path) & FORBIDDEN)
    assert not offending, (
        f"{path.relative_to(REPO_ROOT)} imports {offending}. "
        "tools/orchestrator/ is a development tool: nothing in the research "
        "package may depend on it, or langgraph lands in the install closure "
        "of the adjudication path (CLAUDE.md boundary)."
    )


def test_langgraph_is_not_a_runtime_dependency() -> None:
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    runtime = " ".join(pyproject["project"]["dependencies"]).lower()
    assert "langgraph" not in runtime and "httpx" not in runtime
    # …and it IS declared somewhere, so the extra cannot quietly disappear.
    extras = pyproject["project"]["optional-dependencies"]
    assert any("langgraph" in dep for dep in extras["orchestration"])


def test_storage_extra_contains_only_the_minio_client() -> None:
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    extras = pyproject["project"]["optional-dependencies"]
    storage = extras["storage"]
    assert len(storage) == 1
    assert storage[0].lower().startswith("minio")
    forbidden = {"langgraph", "httpx", "psycopg", "invest-lab"}
    assert not any(token in storage[0].lower() for token in forbidden)


def test_orchestrator_is_not_inside_the_packaged_tree() -> None:
    # `[tool.setuptools.packages.find] include = ["invest_ml*"]` — a directory
    # named invest_ml_orchestrator WOULD be packaged.  tools/ is not.
    assert (REPO_ROOT / "tools" / "orchestrator" / "contract.py").exists()
    assert not list(PACKAGE.rglob("cao_client.py"))
