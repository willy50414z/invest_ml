"""Frozen research-universe list (U1).

The universe every cross-sectional experiment pools over used to be recomputed
on the fly as ``sorted(price ∩ chip, no ETF)[:size]`` inside each training
script.  That is *time-varying*: when the chip backfill grew the feather set
(2303 → 3304 as delisted names were added), the sorted-first-``size`` membership
silently shifted — a new low-coded delisted ticker sorting ahead of the old
boundary changes *which* names the model and the matched-N null see.  A verdict
booked against a drifting universe is not reproducible.

This module freezes that membership once into a content-addressed artifact
(``freeze_universe``) and hands every downstream run the same pinned list
(``load_universe``).  The ``combined_sha256`` fingerprints the exact feather
bytes behind the members (via :func:`audit.build_data_manifest`), so a rerun six
months later either sees identical data or fails loudly on the hash.

Freezing the list here does NOT touch the 生死線: the universe is *who* we pool
over, orthogonal to the train/adjudicate time split.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from invest_lab.market_data.tw_stock import resolve_data_root

from .audit import build_data_manifest
from .panel import available_symbols, is_etf

SCHEMA = "invest_ml.universe/v1"
DEFAULT_SOURCES = ("price", "chip")


def build_universe_members(
    size: int = 300,
    *,
    data_root: str | Path | None = None,
    exclude_etf: bool = True,
    sources: tuple[str, ...] = DEFAULT_SOURCES,
) -> list[str]:
    """Deterministic ``sorted(∩ sources, [no ETF])[:size]`` membership.

    Factored out of the per-script ``build_universe()`` copies so the freeze and
    every consumer share one definition.  ``sources`` are intersected (a name is
    eligible only if it has a feather in *all* of them — a price+chip model needs
    both).  ``size <= 0`` means "every eligible name" (no truncation).
    """
    if not sources:
        raise ValueError("sources must be non-empty")
    common: set[str] | None = None
    for source in sources:
        present = set(available_symbols(source=source, data_root=data_root))
        common = present if common is None else (common & present)
    eligible = sorted(
        s for s in (common or set()) if not (exclude_etf and is_etf(s))
    )
    return eligible if size <= 0 else eligible[:size]


@dataclass(frozen=True)
class UniverseArtifact:
    """A frozen universe: the pinned member list + its data fingerprint."""

    name: str
    research_line: str
    size: int
    members: list[str]
    combined_sha256: str
    sources: list[str]
    exclude_etf: bool
    data_root: str
    created_at: str
    selection: str = "sorted(intersection(sources), no ETF)[:size]"
    schema: str = SCHEMA
    note: str = ""
    member_count: int = field(default=0)

    def __post_init__(self) -> None:  # keep member_count honest
        object.__setattr__(self, "member_count", len(self.members))


def _members_sha256(members: list[str]) -> str:
    """Hash of the *membership* alone (order-independent, newline-joined sorted)."""
    digest = hashlib.sha256()
    digest.update("\n".join(sorted(members)).encode("utf-8"))
    return digest.hexdigest()


def freeze_universe(
    out_path: str | Path,
    *,
    size: int = 300,
    name: str = "tw_long_tb_v1",
    research_line: str = "ext::tw_long_tb",
    data_root: str | Path | None = None,
    exclude_etf: bool = True,
    sources: tuple[str, ...] = DEFAULT_SOURCES,
    note: str = "",
) -> UniverseArtifact:
    """Build the membership, fingerprint its feathers, and write the artifact.

    ``combined_sha256`` comes from :func:`audit.build_data_manifest` over the
    members (price+chip feather bytes) — the same digest an experiment pins for
    reproducibility.  Returns the :class:`UniverseArtifact`; also writes it as
    UTF-8 JSON to *out_path*.
    """
    members = build_universe_members(
        size, data_root=data_root, exclude_etf=exclude_etf, sources=sources
    )
    manifest = build_data_manifest(members, data_root=data_root)
    artifact = UniverseArtifact(
        name=name,
        research_line=research_line,
        size=size,
        members=members,
        combined_sha256=manifest["combined_sha256"],
        sources=list(sources),
        exclude_etf=exclude_etf,
        data_root=str(resolve_data_root(data_root)),
        created_at=datetime.now(timezone.utc).isoformat(),
        note=note,
    )
    payload = asdict(artifact)
    payload["members_sha256"] = _members_sha256(members)
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return artifact


def load_universe_artifact(path: str | Path) -> dict[str, Any]:
    """Read a frozen universe artifact; validate schema + membership integrity."""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    schema = payload.get("schema")
    if schema != SCHEMA:
        raise ValueError(f"unexpected universe schema {schema!r} (want {SCHEMA!r})")
    members = payload.get("members") or []
    if payload.get("member_count") != len(members):
        raise ValueError("universe member_count disagrees with members length")
    stamped = payload.get("members_sha256")
    if stamped is not None and stamped != _members_sha256(members):
        raise ValueError("universe members_sha256 mismatch — file tampered/corrupt")
    return payload


def load_universe(path: str | Path) -> list[str]:
    """Return the pinned member list from a frozen universe artifact."""
    return list(load_universe_artifact(path)["members"])


__all__ = [
    "SCHEMA",
    "DEFAULT_SOURCES",
    "UniverseArtifact",
    "build_universe_members",
    "freeze_universe",
    "load_universe",
    "load_universe_artifact",
]
