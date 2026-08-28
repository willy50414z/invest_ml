"""Turn a finished run into a version-controlled digest.

The run directory under ``~/.aws/cli-agent-orchestrator/workflow-runs/`` is a
working area: prompts, control files, two jsonl logs, whatever the agents left
behind.  None of that belongs in a research commit, and all of it disappears the
day someone cleans the directory — which is exactly how A-1 happened.

What survives here is the part a future reader needs, and one item in it is the
reason this module exists at all:

    **the plans that were REJECTED, and why.**

A digest that records only the accepted plan produces a planner that cheerfully
re-proposes what the reviewer just refused. The rejections are the memory.

Two channels are kept apart on purpose, as the skill requires: ``claims.jsonl``
is what agents SAID, ``facts.jsonl`` is what the interface OBSERVED. Merging
them makes "who was wrong?" unanswerable afterwards, so the digest labels every
line with which channel it came from.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional

from config import NOTES_RUNS_DIR


def _read_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    rows: List[Dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            rows.append({"_unparsable": line[:200]})
    return rows


def _rejections(claims: Iterable[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """Every review/arbitration turn that did NOT approve, with its summary."""
    out: List[Dict[str, Any]] = []
    for c in claims:
        outcome = c.get("outcome")
        if outcome in {
            "CHANGES_REQUESTED",
            "CONFLICT",
            "NEEDS_INFORMATION",
            "RETURN_TO_PLANNER",
            "APPROVE_WITH_CHANGES",
            "PLAN_DEVIATION",
        }:
            out.append(
                {
                    "phase": c.get("phase"),
                    "role": c.get("role"),
                    "outcome": outcome,
                    "summary": (c.get("summary") or "").strip(),
                    "artifact": c.get("artifact"),
                }
            )
    return out


def _vetoed(facts: Iterable[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    return [f for f in facts if f.get("event") == "proposal_vetoed"]


def _last_gate_fact(facts: Iterable[Mapping[str, Any]]) -> Optional[Mapping[str, Any]]:
    found: Optional[Mapping[str, Any]] = None
    for fact in facts:
        if fact.get("event") == "gates":
            found = fact
    return found


def write_digest(
    *,
    run_id: str,
    run_dir: Path,
    task: str,
    final_state: str,
    state: Mapping[str, Any],
    out_dir: Optional[Path] = None,
) -> Path:
    """Write ``notes/workflow-runs/<run-id>.md``.  Returns the path."""
    target_dir = Path(out_dir) if out_dir is not None else NOTES_RUNS_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / f"{run_id}.md"

    claims = _read_jsonl(run_dir / "claims.jsonl")
    facts = _read_jsonl(run_dir / "facts.jsonl")
    rejections = _rejections(claims)
    vetoes = _vetoed(facts)
    gate_fact = _last_gate_fact(facts)

    lines: List[str] = [
        f"# workflow run `{run_id}`",
        "",
        f"- 結束狀態：**{final_state}**",
        f"- 產生時間：{datetime.now(timezone.utc).isoformat()}",
        f"- 工作目錄（未版控）：`{run_dir}`",
        f"- triage：size=`{state.get('size') or '—'}` nature=`{state.get('nature') or '—'}`",
        f"- 迴圈：plan_review×{state.get('plan_iter', 0)}、"
        f"code_review×{state.get('code_review_iter', 0)}、retry×{state.get('retry', 0)}",
        "",
        "## 任務",
        "",
        "```",
        task.strip() or "(empty)",
        "```",
        "",
        "## 被否決的方案（重建 planner 時最重要的一段）",
        "",
    ]

    if rejections:
        lines += ["| phase | role | outcome | 摘要 |", "|---|---|---|---|"]
        for r in rejections:
            summary = r["summary"].replace("\n", " ").replace("|", "\\|")
            lines.append(
                f"| {r['phase']} | {r['role']} | **{r['outcome']}** | {summary[:400]} |"
            )
    else:
        lines.append("（本次沒有任何 review 要求修改——第一版就通過。）")

    lines += ["", "## Gate 命中", ""]
    hits = list(state.get("gate_hits") or [])
    if hits:
        lines += [f"- {h}" for h in hits]
    else:
        lines.append("（無）")

    if gate_fact and gate_fact.get("needs_independent_review"):
        lines += ["", "## 需要獨立覆核", ""]
        reasons = list(gate_fact.get("independent_review_reasons") or [])
        if reasons:
            lines += [f"- {reason}" for reason in reasons]
        else:
            lines.append("（gate 標記需要覆核，但未留下理由。）")

    lines += ["", "## 變更範圍", ""]
    changed = list(state.get("changed_files") or [])
    if changed:
        lines += ["```", *changed, "```"]
    else:
        lines.append("（未偵測到變更，或本次未走到 implementation。）")

    if vetoes:
        lines += ["", "## 被否決的 supervisor proposal（facts 通道）", ""]
        for v in vetoes:
            lines.append(
                f"- 在 `{v.get('state')}`／`{v.get('outcome')}` 提議 "
                f"`{v.get('proposed')}` → 退回 `{v.get('taken')}`（{v.get('why')}）"
            )

    lines += [
        "",
        "## 通道摘要",
        "",
        f"- claims（agent 說了什麼）：{len(claims)} 筆，`{run_dir / 'claims.jsonl'}`",
        f"- facts（介面觀察到什麼）：{len(facts)} 筆，`{run_dir / 'facts.jsonl'}`",
        "",
    ]

    if state.get("escalation"):
        lines += [
            "## 交給人的原因",
            "",
            "```json",
            json.dumps(state["escalation"], ensure_ascii=False, indent=2),
            "```",
            "",
        ]

    path.write_text("\n".join(lines), encoding="utf-8")
    return path


__all__ = ["write_digest"]
