"""Resolve training/evaluation universes through one frozen default (U3)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from invest_ml.feature.universe import (
    build_universe_members,
    load_universe,
    load_universe_artifact,
)

FROZEN_UNIVERSE_FILE = (
    Path(__file__).resolve().parents[2] / "universe" / "tw_long_tb_v1.json"
)


@dataclass(frozen=True)
class UniverseSelection:
    """The universe chosen for a train/eval entry point."""

    members: list[str]
    source: str
    name: str
    combined_sha256: str
    path: str | None
    verified: bool
    members_sha256: str = ""

    def banner(self) -> str:
        if self.source == "dynamic":
            return (
                f"[universe] WARNING: DIAGNOSTIC universe "
                f"(dynamic n={len(self.members)}); results are not comparable "
                f"with frozen-universe branch results"
            )
        return (
            f"[universe] frozen {self.name} ({len(self.members)} names, "
            f"combined_sha256={self.combined_sha256[:12]}..., "
            f"verified={self.verified})"
        )


def env_symbol_list(name: str) -> tuple[str, ...]:
    """Parse comma-separated symbol allowlists from environment variables."""
    return tuple(s.strip() for s in os.environ.get(name, "").split(",") if s.strip())


def _env_int(name: str) -> int | None:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return None
    try:
        return int(raw)
    except ValueError as exc:
        raise SystemExit(f"{name} must be an integer, got {raw!r}") from exc


def resolve_universe(
    *,
    context: str,
    universe_file: str | Path | None = None,
    dynamic_size: int | None = None,
    data_root: str | Path | None = None,
) -> UniverseSelection:
    """Return the frozen universe, unless diagnostic dynamic mode is explicit.

    The frozen path always calls ``load_universe(..., verify_data=True)``.
    ``ALLOW_DATA_DRIFT`` is deliberately ignored here: these train/eval entry
    points either see the same bytes as the frozen artifact or fail loudly.
    """
    del context  # included in the public API for caller-side diagnostics.

    size = dynamic_size if dynamic_size is not None else _env_int("UNIVERSE_DYNAMIC_N")
    if size is not None:
        members = build_universe_members(size=size, data_root=data_root)
        return UniverseSelection(
            members=members,
            source="dynamic",
            name="dynamic",
            combined_sha256="",
            path=None,
            verified=False,
        )

    path = Path(universe_file or os.environ.get("UNIVERSE_FILE") or FROZEN_UNIVERSE_FILE)
    payload = load_universe_artifact(path)
    members = load_universe(path, verify_data=True, data_root=data_root)
    return UniverseSelection(
        members=members,
        source="frozen",
        name=str(payload.get("name") or path.stem),
        combined_sha256=str(payload.get("combined_sha256") or ""),
        path=str(path),
        verified=True,
        members_sha256=str(payload.get("members_sha256") or ""),
    )


__all__ = [
    "FROZEN_UNIVERSE_FILE",
    "UniverseSelection",
    "env_symbol_list",
    "resolve_universe",
]
