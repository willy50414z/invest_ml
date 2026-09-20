# Apply Debug Summary

## Overview

- generated_at: 2026-09-19T04:51:49.713677+00:00
- change: `scope-trial28-financial-eligibility`
- task: `5.1`
- mode: `implementation-draft`
- base: `HEAD`
- target_override: `codex`
- branch: `scope-trial28-financial-eligibility_task5.1`
- delegate_target: `codex`
- delegate_job_id: `codex-20260919-123944-8f7bf3bd`
- delegate_log_path: `/home/willy/code/invest_ml/.task_relay/worktrees/scope-trial28-financial-eligibility_task5.1/.task_relay/jobs/codex-20260919-123944-8f7bf3bd/combined.log`
- verification_status: `passed`
- next_action: `primary_review`
- ready_for_primary_review: `True`
- overall_status: `warn`

## Observation Checklist

| Item | Expected | Status | Detail |
| --- | --- | --- | --- |
| input | valid mode and task id | ok | mode=implementation-draft, task=5.1 |
| apply cadence | cadence resolved | ok | per-subtask |
| apply target resolution | at least one delegate target is available | ok | codex |
| context-packer | packet context is bounded, relevant, and within budget | warn | selection_mode=deterministic, bytes=18900, budget_status=within_budget, sections=6, repo_refs=0, missing_signals=2, repo_context_gap=0, trimmed_sections=0 |
| repo conventions context | repo conventions are packed | ok | openspec/changes/scope-trial28-financial-eligibility/conventions.md |
| delegate isolated execution | delegate creates a non-empty isolated branch | ok | target=codex, branch=scope-trial28-financial-eligibility_task5.1, job_id=codex-20260919-123944-8f7bf3bd, log=/home/willy/code/invest_ml/.task_relay/worktrees/scope-trial28-financial-eligibility_task5.1/.task_relay/jobs/codex-20260919-123944-8f7bf3bd/combined.log, retries=0, stdout_chars=1152 |
| branch diff summary | branch diff is available for primary review | ok | invest_ml/train/financial_workflow.py            \| 319 ++++++++++++++++++++++-<br> invest_ml/train/trial28_financial_eligibility.py \| 291 +++++++++++++++++++++<br> tests/test_financial_workflow.py                 \| 173 ++++++++++++<br> tests/test_trial28_financial_eligibility.py      \| 108 ++++++++<br> 4 files changed, 890 insertions(+), 1 deletion(-) |
| verification | verification command exits 0 | ok | returncode=0, command=/home/willy/code/invest_ml/.venv/bin/python -m pytest -q tests/test_trial28_financial_eligibility.py tests/test_financial_workflow.py |

## Recovery Handoff

- next_action: `primary_review`
- ready_for_primary_review: `True`
- base: `HEAD`
- branch: `scope-trial28-financial-eligibility_task5.1`
- delegate_job_id: `codex-20260919-123944-8f7bf3bd`
- delegate_log_path: `/home/willy/code/invest_ml/.task_relay/worktrees/scope-trial28-financial-eligibility_task5.1/.task_relay/jobs/codex-20260919-123944-8f7bf3bd/combined.log`
- verification_status: `passed`

Inspection commands:
- `trly jobs status codex-20260919-123944-8f7bf3bd`
- `trly jobs logs codex-20260919-123944-8f7bf3bd --tail 200`
- `git diff --stat HEAD...scope-trial28-financial-eligibility_task5.1`
- `git diff HEAD...scope-trial28-financial-eligibility_task5.1`
- `sed -n '1,220p' /home/willy/code/invest_ml/openspec/changes/scope-trial28-financial-eligibility/apply/task-5.1-debug-summary.md`

Cleanup guidance:
- `trly jobs cleanup` removes old job session files only; it does not delete delegated branches.
- Use `git worktree list` to inspect leftover `.task_relay/worktrees/` directories before removing them.
- Delete a `tr/<id>` branch only after primary review decides the work is unusable or already integrated.
- Do not mark OpenSpec tasks complete until the accepted branch is integrated and verified.

## Tool Optimization Notes

- context-packer: warning; verify whether the behavior is expected for this task.
- context-packer: enrich task/spec/design signals for more deterministic context selection.

## Context Packer Report

```json
{
  "mode": "implementation-draft",
  "change": "scope-trial28-financial-eligibility",
  "task": "5.1",
  "full_change_context": false,
  "cache_layout_enabled": true,
  "static_byte_count": 16575,
  "dynamic_byte_count": 2480,
  "selection_mode": "deterministic",
  "scope_note": null,
  "fallback_reason": null,
  "byte_estimate": 18900,
  "budget_status": "within_budget",
  "budget_limit_bytes": 24000,
  "trimmed_sections": [],
  "spec_candidates": [
    {
      "path": "specs/trial28-financial-eligibility/spec.md",
      "score": 25,
      "selected": true,
      "source": "deterministic"
    },
    {
      "path": "specs/t1-v2-source-closure/spec.md",
      "score": 16,
      "selected": false,
      "source": "deterministic"
    }
  ],
  "missing_signals": [
    "sidecar_absent",
    "task:5.1"
  ],
  "repo_context_gap": [],
  "dynamic_diff_source": null,
  "model_resolution": null,
  "resolver_cache_key": "bc2190c1d45cf8f3355cf35ad3fc414a0532ed52f4fd869749ae74c91cfc9303",
  "sections": [
    {
      "label": "tasks.md :: 5. Readiness、Amendment 與獨立 Handoff",
      "source": "tasks.md",
      "bytes": 708
    },
    {
      "label": "design.md :: Decisions",
      "source": "design.md",
      "bytes": 5243
    },
    {
      "label": "design.md :: Risks / Trade-offs",
      "source": "design.md",
      "bytes": 1034
    },
    {
      "label": "design.md :: Open Questions",
      "source": "design.md",
      "bytes": 238
    },
    {
      "label": "specs/trial28-financial-eligibility/spec.md",
      "source": "specs/trial28-financial-eligibility/spec.md",
      "bytes": 8595
    },
    {
      "label": "openspec/changes/scope-trial28-financial-eligibility/conventions.md",
      "source": "conventions",
      "bytes": 1605
    }
  ],
  "repo_references": []
}
```

## Delegate Output

- target: `codex`
- model: `None`
- retries: `0`
- job_id: `codex-20260919-123944-8f7bf3bd`
- log_path: `/home/willy/code/invest_ml/.task_relay/worktrees/scope-trial28-financial-eligibility_task5.1/.task_relay/jobs/codex-20260919-123944-8f7bf3bd/combined.log`
- tokens_in: `None`
- tokens_out: `None`
- cost_usd: `None`
- stdout_chars: 1152

```text
已完成 Task 5.1 implementation draft，未修改 OpenSpec 或 `tasks.md` checkbox。

主要變更：

- 在 [trial28_financial_eligibility.py](/home/willy/code/invest_ml/.task_relay/worktrees/scope-trial28-financial-eligibility_task5.1/invest_ml/train/trial28_financial_eligibility.py:2576) 新增 canonical readiness audit、單一聚合 NO-GO blocker、輸入重放驗證與排他 writer。
- 在 [financial_workflow.py](/home/willy/code/invest_ml/.task_relay/worktrees/scope-trial28-financial-eligibility_task5.1/invest_ml/train/financial_workflow.py:174) 新增 amendment/handoff guard：
  - ledger lock 內確認 trial count 仍為 27。
  - 拒絕既有 started event 或 fit marker。
  - 重驗 dependency、eligibility、DB reconciliation、dividend、machine config 與 full-T1 evidence hashes。
  - NO-GO 不建立 amendment 或 handoff。
  - GO 產物固定帶 `target_population="TEJ source-covered mid_small"` 與 `full_t1_status="no_go_unchanged"`。
- `execute_once()` 現在會在 started／fit 前重新驗證 handoff。
- 新增 readiness、來源漂移、NO-GO 無寫入、fit/started fail-closed 與 canonical serialization 測試。

驗證結果：

```text
47 passed in 3.12s
git diff --check: passed
```

worktree 本身沒有 `.venv`，因此使用主工作區同一虛擬環境執行測試。OpenSpec CLI registry 也未列出此 change；依 implementation packet 內嵌規格完成草稿，未因此擴張範圍。
```

## Diff Summary

```text
invest_ml/train/financial_workflow.py            | 319 ++++++++++++++++++++++-
 invest_ml/train/trial28_financial_eligibility.py | 291 +++++++++++++++++++++
 tests/test_financial_workflow.py                 | 173 ++++++++++++
 tests/test_trial28_financial_eligibility.py      | 108 ++++++++
 4 files changed, 890 insertions(+), 1 deletion(-)
```

## Verification

```json
{
  "ok": true,
  "returncode": 0,
  "detail": ".......................................                                  [100%]\n39 passed in 3.32s"
}
```
