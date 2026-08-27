"""Trial ledger (T6) — count every model tried, account every verdict.

CLAUDE.md's fourth 生死線 clause: *every* model/feature-set tried privately in
the inner loop must be recorded, and any that cross to adjudication must be
booked into invest_lab's online-FDR family — otherwise reporting only the winners
is silent multiple testing.

Division of labour (the repo boundary):

- **Counting trials is invest_ml's job.**  The inner loop tries dozens of
  model × feature combinations that never reach a verdict; invest_lab never sees
  them, so their multiple-comparison pressure is invisible unless *this* ledger
  records it.  That is what :class:`TrialLedger` is — a local, append-only JSONL
  record of every trial.
- **Online-FDR is invest_lab's job.**  A verdict that spends alpha is booked with
  ``research_workflow_v3.external_signal_ledger.book_external_signal`` (DB-backed,
  fail-closed, requires ``fdr_eligible``).  :meth:`TrialLedger.book` is a thin
  lazy wrapper over it — invest_ml never reimplements the FDR maths.

The file is an append-only event log: each mutation appends a full snapshot of
the trial, and current state is last-write-wins per ``trial_id`` (the full
history stays on disk for audit).  Reads fail loud on a corrupt line — the ledger
IS the record.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from ..adjudicate.provenance import ranges_overlap, sha256_file
from .artifact import _spec_description

# Keys copied out of an adjudicate.run() result — exactly what
# book_external_signal needs, plus the eligibility flags, kept small so the
# JSONL file does not swell with per-trade outcome arrays.
_VERDICT_KEYS = (
    "signal_id",
    "p_value",
    "horizon",
    "direction",
    "n",
    "observed_mean",
    "null_mean",
    "null_std",
    "metrics",
    "exit_managed",
)

_TRIAL_TAXONOMY = (
    "readiness",
    "select",
    "holdout",
    "booked",
    "unclassified",
)

_RECORDABLE_KINDS = {"readiness", "select", "holdout"}
_AUDIT_DISPOSITIONS = {"holdout_look_legacy"}
_S3_GATE_DECIDED_AT = pd.Timestamp("2026-08-27T00:00:00+00:00")


class LedgerError(RuntimeError):
    """The ledger is inconsistent or misused.  Fail-closed."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def feature_spec_id(spec: Any) -> str:
    """Short content hash identifying a FeatureSpec (or pass a str through)."""
    if isinstance(spec, str):
        return spec
    import hashlib

    blob = json.dumps(_spec_description(spec), sort_keys=True).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:12]


def _component_ref(
    artifact_manifest: dict[str, Any],
    component: str,
    *,
    required: bool,
    trial_id: str,
) -> dict[str, str] | None:
    ref = artifact_manifest.get(component)
    if ref is None:
        if required:
            raise LedgerError(
                f"trial {trial_id!r} artifact manifest is missing required "
                f"{component!r} entry — freeze the finalist with "
                "invest_ml.train.artifact.freeze_artifact() so the bytes "
                "needed to reconstruct the model are declared before booking"
            )
        return None
    if (
        not isinstance(ref, dict)
        or not isinstance(ref.get("path"), str)
        or not ref["path"]
        or not isinstance(ref.get("sha256"), str)
        or not ref["sha256"]
    ):
        raise LedgerError(
            f"trial {trial_id!r} artifact manifest {component} entry is "
            f"malformed: {ref!r} — expected a dict with non-empty "
            "'path'/'sha256'"
        )
    return {"path": ref["path"], "sha256": ref["sha256"]}


def _verify_component_file(
    *,
    trial_id: str,
    artifact_file: Path,
    component: str,
    ref: dict[str, str],
) -> dict[str, str]:
    ref_path = Path(ref["path"])
    if ref_path.is_absolute():
        raise LedgerError(
            f"trial {trial_id!r} {component} path is absolute: "
            f"{ref['path']!r}. Frozen artifact components must live inside "
            "the artifact directory so the directory is self-contained."
        )
    artifact_dir = artifact_file.parent.resolve()
    component_file = (artifact_file.parent / ref_path).resolve()
    try:
        component_file.relative_to(artifact_dir)
    except ValueError as exc:
        raise LedgerError(
            f"trial {trial_id!r} {component} path escapes the artifact "
            f"directory: {ref['path']!r} resolves to {component_file}, "
            f"outside {artifact_dir}. Frozen artifact components must be "
            "contained in the artifact directory."
        ) from exc
    if not component_file.is_file():
        raise LedgerError(
            f"trial {trial_id!r} manifest claims {component} at "
            f"{component_file} but the file is missing — refusing to book a "
            "verdict whose model bytes cannot be reconstructed"
        )
    actual_sha256 = sha256_file(component_file)
    if actual_sha256 != ref["sha256"]:
        raise LedgerError(
            f"trial {trial_id!r} {component} sha256 mismatch: manifest says "
            f"{ref['sha256']!r}, file is {actual_sha256!r} — artifact "
            "directory may be corrupted or tampered; refusing to book"
        )
    return {
        "path": ref["path"],
        "sha256": ref["sha256"],
        "file": str(component_file),
    }


def _load_artifact_manifest(artifact_file: Path, *, trial_id: str) -> dict[str, Any]:
    if not artifact_file.is_file():
        raise LedgerError(
            f"trial {trial_id!r} artifact_path is not readable: "
            f"{str(artifact_file)!r}; refusing to book into online-FDR"
        )
    try:
        artifact_manifest = json.loads(artifact_file.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise LedgerError(
            f"trial {trial_id!r} artifact manifest is not valid JSON: "
            f"{artifact_file}"
        ) from exc
    if not isinstance(artifact_manifest, dict):
        raise LedgerError(
            f"trial {trial_id!r} artifact manifest must be a JSON object: "
            f"{artifact_file}"
        )
    return artifact_manifest


def _missing_holdout_mask_error(trial_id: str) -> LedgerError:
    return LedgerError(
        f"trial {trial_id!r} artifact manifest is missing the required "
        "holdout_mask signal sequence. New FDR-eligible verdicts must freeze "
        "the exact entry/exit masks that were sent to the adjudicator; otherwise "
        "the verdict cannot be replayed bar-by-bar or audited for overlap. "
        "Freeze the finalist with freeze_artifact(holdout_masks=...) or attach "
        "the adjudicated masks afterward with attach_holdout_mask() before "
        "calling TrialLedger.book(). This is a reproducibility gate, not an "
        "optional metadata field."
    )


def holdout_mask_available(artifact_path: str | Path) -> bool:
    """Return whether an artifact declares a present, hash-verified hold-out mask.

    Missing ``holdout_mask`` is a clean ``False`` so callers can inspect a
    finalist before booking. A declared-but-broken mask still raises
    :class:`LedgerError`, matching :meth:`TrialLedger.book`'s fail-closed audit
    semantics.
    """
    artifact_file = Path(artifact_path)
    artifact_manifest = _load_artifact_manifest(
        artifact_file, trial_id=str(artifact_file)
    )
    mask_ref = _component_ref(
        artifact_manifest,
        "holdout_mask",
        required=False,
        trial_id=str(artifact_file),
    )
    if mask_ref is None:
        return False
    _verify_component_file(
        trial_id=str(artifact_file),
        artifact_file=artifact_file,
        component="holdout_mask",
        ref=mask_ref,
    )
    return True


def _storage_objects(storage: Any, *, trial_id: str) -> tuple[str, dict[str, dict[str, str]]]:
    if not isinstance(storage, dict):
        raise LedgerError(
            f"trial {trial_id!r} is missing artifact storage durability "
            "evidence. Run adjudication with upload=True and configured "
            "artifact storage so AdjudicationManifest.storage records "
            "per-file path/key/sha256 before booking."
        )
    bucket = storage.get("bucket")
    if not isinstance(bucket, str) or not bucket:
        raise LedgerError(
            f"trial {trial_id!r} artifact storage evidence is missing a "
            "non-empty bucket"
        )
    objects = storage.get("objects")
    if not isinstance(objects, list):
        raise LedgerError(
            f"trial {trial_id!r} artifact storage evidence is malformed: "
            "expected an 'objects' list with per-file path/key/sha256"
        )
    by_path: dict[str, dict[str, str]] = {}
    for obj in objects:
        if (
            not isinstance(obj, dict)
            or not isinstance(obj.get("path"), str)
            or not obj["path"]
            or not isinstance(obj.get("key"), str)
            or not obj["key"]
            or not isinstance(obj.get("sha256"), str)
            or not obj["sha256"]
        ):
            raise LedgerError(
                f"trial {trial_id!r} artifact storage evidence object is "
                f"malformed: {obj!r} — expected path/key/sha256"
            )
        by_path[obj["path"]] = {
            "path": obj["path"],
            "key": obj["key"],
            "sha256": obj["sha256"],
        }
    return bucket, by_path


def _verify_durability_evidence(
    *,
    trial_id: str,
    storage: Any,
    required: dict[str, dict[str, str]],
) -> dict[str, dict[str, str]]:
    bucket, by_path = _storage_objects(storage, trial_id=trial_id)
    verified: dict[str, dict[str, str]] = {}
    missing: list[str] = []
    for component, ref in required.items():
        obj = by_path.get(ref["path"])
        if obj is None:
            missing.append(f"{component} ({ref['path']})")
            continue
        if obj["sha256"] != ref["sha256"]:
            raise LedgerError(
                f"trial {trial_id!r} durability evidence sha256 mismatch for "
                f"{component} ({ref['path']}): storage says "
                f"{obj['sha256']!r}, artifact manifest says "
                f"{ref['sha256']!r}"
            )
        verified[component] = {
            "bucket": bucket,
            "path": obj["path"],
            "key": obj["key"],
            "sha256": obj["sha256"],
        }
    if missing:
        raise LedgerError(
            f"trial {trial_id!r} is missing durability evidence for "
            f"{', '.join(missing)}. Run adjudication with upload=True and "
            "configured artifact storage so the artifact directory is uploaded "
            "and AdjudicationManifest.storage records each file's path/key/"
            "sha256 before booking."
        )
    return verified


@dataclass(frozen=True)
class Trial:
    trial_id: str
    created_at: str
    model_class: str
    feature_spec_id: str
    params: dict[str, Any] = field(default_factory=dict)
    train_range: list[str] | None = None
    select_range: list[str] | None = None
    inner_metric: dict[str, Any] = field(default_factory=dict)
    status: str = "tried"  # tried → promoted → adjudicated
    signal_id: str = ""
    verdict: dict[str, Any] | None = None
    booked: bool = False
    fdr_result: dict[str, Any] | None = None
    notes: str = ""
    audit: dict[str, Any] | None = None


def trial_kind(trial: Trial) -> str:
    """Return the authoritative taxonomy bucket for one current trial snapshot.

    The taxonomy is intentionally conservative: only explicit markers classify
    an entry. Historical records with select-looking metric names but no
    ``inner_metric.kind`` stay ``unclassified`` instead of being guessed into a
    budget bucket.
    """
    if trial.booked:
        return "booked"
    if trial.status == "adjudicated" and (trial.verdict or {}).get("fdr_eligible"):
        return "holdout"

    metric = trial.inner_metric or {}
    kind = metric.get("kind")
    if kind in {"readiness", "select", "holdout"}:
        return str(kind)
    if metric.get("holdout_look") is True:
        return "holdout"
    return "unclassified"


def credibility_status(trial: Trial) -> str:
    """Return whether a booked verdict remains usable as clean evidence."""
    credibility = (trial.verdict or {}).get("credibility")
    if credibility is None:
        return "credible"
    if not isinstance(credibility, dict):
        raise LedgerError(f"trial {trial.trial_id!r} verdict.credibility is not a dict")
    status = credibility.get("status")
    if status == "not_credible":
        return "not_credible"
    if status in (None, "credible"):
        return "credible"
    raise LedgerError(
        f"trial {trial.trial_id!r} verdict.credibility has unknown status {status!r}"
    )


def _is_resolved_legacy_audit(trial: Trial) -> bool:
    """Return whether an unclassified historical row has a valid S-3 audit."""
    audit = trial.audit
    if not isinstance(audit, dict):
        return False
    if trial_kind(trial) != "unclassified":
        return False
    if audit.get("disposition") not in _AUDIT_DISPOSITIONS:
        return False
    required = ("reason", "evidence_ref", "decided_by", "decided_at")
    return all(isinstance(audit.get(k), str) and audit[k] for k in required)


def _assert_clean_select_trial(trial: Trial, *, context: str) -> None:
    if credibility_status(trial) == "not_credible":
        raise LedgerError(
            f"{context} includes {trial.trial_id!r} marked not_credible"
        )
    kind = trial_kind(trial)
    if kind != "select":
        raise LedgerError(
            f"{context} includes {trial.trial_id!r} with "
            f"trial_kind={kind!r}, not 'select'"
        )
    if (trial.inner_metric or {}).get("holdout_look") is True:
        raise LedgerError(
            f"{context} includes {trial.trial_id!r} whose holdout_look is True"
        )


class TrialLedger:
    """Append-only JSONL ledger of inner-loop trials + FDR accounting."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    # ── persistence ───────────────────────────────────────────────────────

    def _append(self, trial: Trial) -> Trial:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(asdict(trial), ensure_ascii=False) + "\n")
        return trial

    def _state(self) -> dict[str, Trial]:
        """Reduce the event log to current state (last snapshot per trial_id)."""
        state: dict[str, Trial] = {}
        if not self.path.exists():
            return state
        for i, line in enumerate(self.path.read_text("utf-8").splitlines(), 1):
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
                state[record["trial_id"]] = Trial(**record)
            except (json.JSONDecodeError, TypeError, KeyError) as exc:
                raise LedgerError(
                    f"corrupt ledger line {i} in {self.path}: {exc}"
                ) from exc
        return state

    def _require(self, trial_id: str) -> Trial:
        trial = self._state().get(trial_id)
        if trial is None:
            raise LedgerError(f"unknown trial_id {trial_id!r}")
        return trial

    # ── record / mutate ───────────────────────────────────────────────────

    def record(
        self,
        *,
        model_class: str,
        feature_spec: Any,
        params: dict[str, Any] | None = None,
        train_range: tuple[str, str] | None = None,
        select_range: tuple[str, str] | None = None,
        holdout_range: tuple[str, str] | None = None,
        inner_metric: dict[str, Any] | None = None,
        notes: str = "",
        trial_id: str | None = None,
    ) -> Trial:
        """Record one inner-loop trial (status ``tried``).  Call for EVERY model
        tried, not only the promising ones — that count is the whole point."""
        metric = inner_metric or {}
        kind = metric.get("kind")
        if kind not in _RECORDABLE_KINDS:
            raise LedgerError(
                "record requires inner_metric.kind to be one of "
                "'readiness', 'select', or 'holdout' (S-3 fail-closed gate)"
            )
        holdout_look = metric.get("holdout_look")
        if not isinstance(holdout_look, bool):
            raise LedgerError(
                "record requires inner_metric.holdout_look to be an explicit bool"
            )
        if holdout_look != (kind == "holdout"):
            raise LedgerError(
                "record inner_metric.kind and holdout_look disagree: only "
                "kind='holdout' may set holdout_look=True"
            )
        if kind == "select":
            if select_range is None or holdout_range is None:
                raise LedgerError(
                    "record kind='select' requires select_range and holdout_range"
                )
            if ranges_overlap(select_range, holdout_range):
                raise LedgerError(
                    "record kind='select' cannot overlap the reserved hold-out: "
                    f"select_range={select_range!r}, holdout_range={holdout_range!r}"
                )
        trial = Trial(
            trial_id=trial_id or uuid.uuid4().hex[:12],
            created_at=_now(),
            model_class=model_class,
            feature_spec_id=feature_spec_id(feature_spec),
            params=params or {},
            train_range=list(train_range) if train_range else None,
            select_range=list(select_range) if select_range else None,
            inner_metric=metric,
            notes=notes,
        )
        return self._append(trial)

    def promote(
        self,
        trial_id: str,
        *,
        signal_id: str,
        selection_trial_ids: list[str] | None = None,
        legacy_no_transcript_reason: str | None = None,
    ) -> Trial:
        """Mark a trial as chosen for adjudication (finalist)."""
        if not signal_id:
            raise LedgerError("promote requires a non-empty signal_id")
        trial = self._require(trial_id)
        if selection_trial_ids is None:
            if not legacy_no_transcript_reason:
                raise LedgerError(
                    "promote requires a non-empty selection_trial_ids transcript; "
                    "legacy_no_transcript_reason is reserved for historical or "
                    "test-fixture finalists that predate S-3"
                )
            created_at = pd.Timestamp(trial.created_at)
            if created_at >= _S3_GATE_DECIDED_AT:
                raise LedgerError(
                    "legacy_no_transcript_reason is only allowed for finalists "
                    "created before the S-3 gate decision"
                )
        elif not selection_trial_ids:
            raise LedgerError("promote requires a non-empty selection_trial_ids transcript")
        else:
            _assert_clean_select_trial(trial, context="promote target")
            for tid in selection_trial_ids:
                _assert_clean_select_trial(
                    self._require(tid), context="promote selection transcript"
                )
        trial = replace(trial, status="promoted", signal_id=signal_id)
        return self._append(trial)

    def attach_verdict(self, trial_id: str, result: dict[str, Any]) -> Trial:
        """Attach an ``adjudicate.run`` result (status ``adjudicated``).

        A curated subset is stored (p-value, direction, moments, metrics + the
        eligibility flags) — enough to book into online-FDR and to audit, without
        copying per-trade outcome arrays into the log.
        """
        verdict = {k: result.get(k) for k in _VERDICT_KEYS}
        verdict["fdr_eligible"] = bool(result.get("fdr_eligible"))
        verdict["reproducible"] = bool(result.get("reproducible"))
        manifest = result.get("manifest") or {}
        model = manifest.get("model") or {}
        verdict["model_sha256"] = model.get("sha256")
        verdict["artifact_path"] = model.get("artifact_path")
        verdict["repos"] = manifest.get("repos") or []
        verdict["data_hash"] = (manifest.get("data") or {}).get("sha256")
        verdict["storage"] = manifest.get("storage")
        trial = self._require(trial_id)
        trial = replace(
            trial,
            status="adjudicated",
            signal_id=trial.signal_id or verdict.get("signal_id") or "",
            verdict=verdict,
        )
        return self._append(trial)

    def annotate_provenance(
        self, trial_id: str, provenance: dict[str, Any]
    ) -> Trial:
        """Append an audit-only provenance snapshot for an existing verdict.

        Statistical verdict fields are left untouched.  The patch is merged
        into ``verdict["provenance"]`` so the JSONL schema stays append-only and
        backward compatible with existing :class:`Trial` snapshots.
        """
        if not provenance:
            raise LedgerError("annotate_provenance requires a non-empty patch")
        trial = self._require(trial_id)
        if trial.verdict is None:
            raise LedgerError(f"trial {trial_id!r} has no verdict to annotate")
        verdict = dict(trial.verdict)
        existing = verdict.get("provenance") or {}
        if not isinstance(existing, dict):
            raise LedgerError(
                f"trial {trial_id!r} verdict.provenance is not a dict"
            )
        verdict["provenance"] = {**existing, **provenance}
        return self._append(replace(trial, verdict=verdict))

    def mark_not_credible(
        self,
        trial_id: str,
        *,
        reason: str,
        evidence_ref: str,
        decided_by: str,
        decided_at: str | None = None,
    ) -> Trial:
        """Add a one-way credibility downgrade without changing FDR accounting."""
        if not reason or not evidence_ref or not decided_by:
            raise LedgerError("mark_not_credible requires reason/evidence_ref/decided_by")
        trial = self._require(trial_id)
        if trial.verdict is None:
            raise LedgerError(f"trial {trial_id!r} has no verdict to mark")
        verdict = dict(trial.verdict)
        if "credibility" in verdict:
            raise LedgerError(f"trial {trial_id!r} already has verdict.credibility")
        verdict["credibility"] = {
            "status": "not_credible",
            "reason": reason,
            "evidence_ref": evidence_ref,
            "decided_by": decided_by,
            "decided_at": decided_at or _now(),
        }
        return self._append(replace(trial, verdict=verdict))

    def annotate_audit(
        self,
        trial_id: str,
        *,
        disposition: str,
        reason: str,
        evidence_ref: str,
        decided_by: str,
        decided_at: str | None = None,
    ) -> Trial:
        """Add an audit disposition for legacy entries that stay unclassified."""
        if disposition not in _AUDIT_DISPOSITIONS:
            raise LedgerError(f"unknown audit disposition {disposition!r}")
        if not reason or not evidence_ref or not decided_by:
            raise LedgerError("annotate_audit requires reason/evidence_ref/decided_by")
        trial = self._require(trial_id)
        if (trial.inner_metric or {}).get("kind") is not None:
            raise LedgerError(
                f"trial {trial_id!r} already has inner_metric.kind; audit "
                "dispositions are only for legacy unclassified entries"
            )
        if trial_kind(trial) != "unclassified":
            raise LedgerError(
                f"trial {trial_id!r} is trial_kind={trial_kind(trial)!r}, not unclassified"
            )
        if trial.audit is not None:
            raise LedgerError(f"trial {trial_id!r} already has audit disposition")
        audit = {
            "disposition": disposition,
            "reason": reason,
            "evidence_ref": evidence_ref,
            "decided_by": decided_by,
            "decided_at": decided_at or _now(),
        }
        return self._append(replace(trial, audit=audit))

    # ── online-FDR booking (thin wrapper over invest_lab) ─────────────────

    def book(
        self,
        trial_id: str,
        *,
        target: str,
        holdout: str,
        timeframe: str,
        alpha: float = 0.05,
        seed: int | None = None,
        b: int | None = None,
    ) -> dict[str, Any]:
        """Book an adjudicated, eligible verdict into invest_lab's online-FDR
        family (``ext::<target>::<holdout>``).

        Lazy-imports the invest_lab ledger, so a purely-local TrialLedger never
        needs the registry DB.  Refuses to book a non-eligible (dry / dirty /
        unfrozen) verdict — those are counted here but must not spend alpha.
        """
        trial = self._require(trial_id)
        if trial.verdict is None:
            raise LedgerError(f"trial {trial_id!r} has no verdict to book")
        if not trial.verdict.get("fdr_eligible"):
            raise LedgerError(
                f"trial {trial_id!r} verdict is not fdr_eligible (dry / dirty / "
                "unfrozen) — it is counted here but must not spend alpha"
            )
        artifact_path = trial.verdict.get("artifact_path")
        if not artifact_path:
            raise LedgerError(
                f"trial {trial_id!r} verdict has no artifact_path; refusing to "
                "book a verdict whose frozen artifact cannot be audited"
            )
        artifact_file = Path(artifact_path)
        artifact_manifest = _load_artifact_manifest(
            artifact_file, trial_id=trial_id
        )

        mask_ref = _component_ref(
            artifact_manifest, "holdout_mask", required=False, trial_id=trial_id
        )
        if mask_ref is None:
            raise _missing_holdout_mask_error(trial_id)
        verified_mask = _verify_component_file(
            trial_id=trial_id,
            artifact_file=artifact_file,
            component="holdout_mask",
            ref=mask_ref,
        )
        mask_path = verified_mask["file"]
        mask_sha256 = verified_mask["sha256"]
        signal_sequence_available = True

        policy_ref = _component_ref(
            artifact_manifest, "policy", required=True, trial_id=trial_id
        )
        assert policy_ref is not None
        verified_components = {
            "policy": _verify_component_file(
                trial_id=trial_id,
                artifact_file=artifact_file,
                component="policy",
                ref=policy_ref,
            )
        }
        scaler_ref = _component_ref(
            artifact_manifest, "scaler", required=False, trial_id=trial_id
        )
        if scaler_ref is not None:
            verified_components["scaler"] = _verify_component_file(
                trial_id=trial_id,
                artifact_file=artifact_file,
                component="scaler",
                ref=scaler_ref,
            )
        verified_components["holdout_mask"] = verified_mask
        artifact_storage = _verify_durability_evidence(
            trial_id=trial_id,
            storage=trial.verdict.get("storage"),
            required=verified_components,
        )

        from research_workflow_v3.external_signal_ledger import (
            book_external_signal,
            external_research_line,
        )

        research_line = external_research_line(target, holdout)
        verdict = {
            **trial.verdict,
            "signal_sequence_available": signal_sequence_available,
            "mask_path": mask_path,
            "mask_sha256": mask_sha256,
            "artifact_storage": artifact_storage,
        }
        provenance = {
            "model_sha256": verdict.get("model_sha256"),
            "artifact_path": artifact_path,
            "artifact_available": True,
            "signal_sequence_available": signal_sequence_available,
            "mask_path": mask_path,
            "mask_sha256": mask_sha256,
            "repos": verdict.get("repos") or [],
            "data_hash": verdict.get("data_hash"),
            "artifact_storage": artifact_storage,
        }
        fdr_result = book_external_signal(
            verdict,
            research_line=research_line,
            target=target,
            timeframe=timeframe,
            alpha=alpha,
            fdr_eligible=True,
            provenance=provenance,
            b=b,
            seed=seed,
            spec_id=trial.feature_spec_id,
            run_id=trial.trial_id,
        )
        self._append(
            replace(trial, verdict=verdict, booked=True, fdr_result=fdr_result)
        )
        return fdr_result

    # ── queries / guards ──────────────────────────────────────────────────

    def all(self) -> list[Trial]:
        return list(self._state().values())

    def get(self, trial_id: str) -> Trial:
        return self._require(trial_id)

    def to_frame(self) -> pd.DataFrame:
        rows = [asdict(t) for t in self.all()]
        return pd.DataFrame(rows).set_index("trial_id") if rows else pd.DataFrame()

    def summary(self) -> dict[str, int]:
        """Return current ledger counts, including the trial taxonomy.

        ``tried`` is a legacy compatibility field: it remains the number of
        current ledger entries and includes readiness gates plus unclassified
        historical records. It must not be used as a budget semantic. The
        taxonomy fields show known lower bounds plus unknowns; use
        :meth:`multiple_testing_spent` for quota accounting only after every
        entry has an explicit ``inner_metric.kind``.
        """
        trials = self.all()
        adjudicated = [t for t in trials if t.status == "adjudicated"]
        eligible = [t for t in adjudicated if (t.verdict or {}).get("fdr_eligible")]
        taxonomy = {kind: 0 for kind in _TRIAL_TAXONOMY}
        for trial in trials:
            taxonomy[trial_kind(trial)] += 1
        booked_not_credible = sum(
            t.booked and credibility_status(t) == "not_credible" for t in trials
        )
        audited_unclassified = sum(
            trial_kind(t) == "unclassified" and _is_resolved_legacy_audit(t)
            for t in trials
        )
        unknown_unclassified = sum(
            trial_kind(t) == "unclassified" and not _is_resolved_legacy_audit(t)
            for t in trials
        )
        return {
            "tried": len(trials),
            "promoted": sum(t.status in ("promoted", "adjudicated") for t in trials),
            "adjudicated": len(adjudicated),
            "fdr_eligible": len(eligible),
            "readiness_trials": taxonomy["readiness"],
            "select_trials": taxonomy["select"],
            "holdout_trials": taxonomy["holdout"],
            "booked": taxonomy["booked"],
            "booked_credible": taxonomy["booked"] - booked_not_credible,
            "booked_not_credible": booked_not_credible,
            "unclassified_trials": taxonomy["unclassified"],
            "audited_unclassified_trials": audited_unclassified,
            "multiple_testing_spent_lower_bound": taxonomy["select"],
            "multiple_testing_unknown_trials": unknown_unclassified,
            "eligible_unbooked": sum(not t.booked for t in eligible),
        }

    def multiple_testing_spent(self) -> int:
        """Return classified select trials that spend inner-loop MT budget.

        Do not use ``summary()["tried"]`` for this: ``tried`` is a compatibility
        count of ledger entries, including readiness gates that spend nothing
        and unclassified records whose budget semantics are unknown. This query
        raises while any trial is unclassified; callers need an exact budget
        answer, not a lower bound that hides unknown historical entries.
        """
        trials = self.all()
        unclassified = [
            t.trial_id
            for t in trials
            if trial_kind(t) == "unclassified" and not _is_resolved_legacy_audit(t)
        ]
        if unclassified:
            raise LedgerError(
                "cannot compute multiple_testing_spent with unclassified "
                f"trial(s): {unclassified}. New entries must be recorded with "
                "inner_metric.kind='readiness', 'select', or 'holdout'; legacy "
                "entries need a valid annotate_audit() disposition before using "
                "this budget query."
            )
        return sum(trial_kind(t) == "select" for t in trials)

    def assert_fdr_accounted(self) -> None:
        """Fail-closed if any FDR-eligible verdict was left unbooked.

        A reproducible verdict spends alpha; leaving it out of the online-FDR
        family while booking only its rivals' winner is the exact silent
        multiple-testing CLAUDE.md forbids.
        """
        unbooked = [
            t.trial_id
            for t in self.all()
            if (t.verdict or {}).get("fdr_eligible") and not t.booked
        ]
        if unbooked:
            raise LedgerError(
                f"{len(unbooked)} FDR-eligible verdict(s) not booked into "
                f"online-FDR: {unbooked}. Book them (TrialLedger.book) or the "
                "reported verdicts understate the family's multiple testing."
            )


__all__ = [
    "LedgerError",
    "Trial",
    "TrialLedger",
    "credibility_status",
    "feature_spec_id",
    "holdout_mask_available",
    "trial_kind",
]
