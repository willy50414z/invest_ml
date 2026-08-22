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

from .audit import ALL_SOURCES, GLOBAL_FILES, SOURCES, build_data_manifest
from .panel import available_symbols, is_etf

SCHEMA = "invest_ml.universe/v1"
DEFAULT_SOURCES = ("price", "chip")


class UniverseDataMismatch(RuntimeError):
    """The feathers behind a frozen universe no longer hash to its manifest."""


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
    manifest_sources: list[str] = field(default_factory=list)
    manifest_global_files: list[str] = field(default_factory=list)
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
    manifest_sources: tuple[str, ...] = SOURCES,
    manifest_global_files: tuple[str, ...] = (),
    note: str = "",
) -> UniverseArtifact:
    """Build the membership, fingerprint its feathers, and write the artifact.

    ``combined_sha256`` comes from :func:`audit.build_data_manifest` over the
    members — the same digest an experiment pins for reproducibility.  *sources*
    decides *membership* (who is eligible); *manifest_sources* decides *what is
    fingerprinted*, and the two need not agree: a price+chip membership whose
    models read the enriched spec should be frozen with
    ``manifest_sources=ALL_SOURCES`` (plus ``manifest_global_files=GLOBAL_FILES``)
    so a rebuilt financials/broker feather is caught by
    :func:`verify_universe_data`.  The default stays price+chip so artifacts
    frozen before the extra sources existed still re-verify byte-identically.

    Returns the :class:`UniverseArtifact`; also writes it as UTF-8 JSON to
    *out_path*.
    """
    members = build_universe_members(
        size, data_root=data_root, exclude_etf=exclude_etf, sources=sources
    )
    manifest = build_data_manifest(
        members,
        data_root=data_root,
        sources=tuple(manifest_sources),
        global_files=tuple(manifest_global_files),
    )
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
        manifest_sources=list(manifest_sources),
        manifest_global_files=list(manifest_global_files),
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


def _manifest_scope(payload: dict[str, Any]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Which sources/files the artifact's ``combined_sha256`` was taken over.

    Artifacts frozen before ``manifest_sources`` existed carry only ``sources``
    (price+chip), which is exactly what was hashed back then — so falling back to
    it keeps their digest reproducible.
    """
    sources = payload.get("manifest_sources") or payload.get("sources") or list(SOURCES)
    return tuple(sources), tuple(payload.get("manifest_global_files") or ())


def verify_universe_data(
    path: str | Path,
    *,
    data_root: str | Path | None = None,
    sources: tuple[str, ...] | None = None,
    global_files: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Re-hash the feathers behind a frozen universe; raise if they moved (C1-5).

    The member list alone does not pin an experiment: the same 300 names read
    from a rebuilt ``financials``/``broker`` feather give a *different* feature
    matrix, and nothing failed.  This recomputes the manifest over the artifact's
    own scope (or an explicit wider *sources*/*global_files*) and compares
    ``combined_sha256``.

    Returns the freshly built manifest on success; raises
    :class:`UniverseDataMismatch` — naming the sources whose bytes changed — on
    drift.  Fail-closed: call it before any run whose output is meant to be
    reproducible.
    """
    payload = load_universe_artifact(path)
    art_sources, art_globals = _manifest_scope(payload)
    use_sources = tuple(sources) if sources is not None else art_sources
    use_globals = tuple(global_files) if global_files is not None else art_globals
    manifest = build_data_manifest(
        payload["members"],
        data_root=data_root,
        sources=use_sources,
        global_files=use_globals,
    )
    widened = use_sources != art_sources or use_globals != art_globals
    if widened:
        # Nothing to compare against — the frozen digest never covered this
        # scope.  Hand the manifest back so the caller can pin it themselves.
        manifest["expected_sha256"] = None
        manifest["frozen_scope"] = {
            "sources": list(art_sources),
            "global_files": list(art_globals),
        }
        return manifest
    if manifest["combined_sha256"] != payload["combined_sha256"]:
        changed = _changed_sources(payload, manifest, use_sources)
        raise UniverseDataMismatch(
            f"data behind universe {payload.get('name')!r} changed since freeze "
            f"({payload['combined_sha256'][:12]}… → "
            f"{manifest['combined_sha256'][:12]}…); "
            f"sources with differing bytes: {changed or 'unknown (root moved?)'}. "
            "Re-freeze the universe (and re-verify any verdict pinned to it) "
            "instead of silently training on different bars."
        )
    manifest["expected_sha256"] = payload["combined_sha256"]
    return manifest


def _changed_sources(
    payload: dict[str, Any], manifest: dict[str, Any], sources: tuple[str, ...]
) -> list[str]:
    """Best-effort blame list — needs a stored per-file manifest to be exact.

    The artifact keeps only the combined digest, so when the freeze happened
    against a different data root we cannot attribute the change; the sources
    whose files are missing *now* are still worth naming.
    """
    missing: list[str] = []
    for source in sources:
        absent = sum(
            1 for sym in manifest["symbols"] if manifest["symbols"][sym][source] is None
        )
        if absent:
            missing.append(f"{source}(missing {absent})")
    return missing


def load_universe(
    path: str | Path,
    *,
    verify_data: bool = False,
    data_root: str | Path | None = None,
) -> list[str]:
    """Return the pinned member list from a frozen universe artifact.

    ``verify_data=True`` additionally re-hashes the feathers behind the members
    (:func:`verify_universe_data`) and raises :class:`UniverseDataMismatch` if
    they moved — what a formal train/adjudicate entry point should pass.
    """
    payload = load_universe_artifact(path)
    if verify_data:
        verify_universe_data(path, data_root=data_root)
    return list(payload["members"])


__all__ = [
    "ALL_SOURCES",
    "GLOBAL_FILES",
    "SCHEMA",
    "DEFAULT_SOURCES",
    "UniverseArtifact",
    "UniverseDataMismatch",
    "build_universe_members",
    "freeze_universe",
    "load_universe",
    "load_universe_artifact",
    "verify_universe_data",
]
