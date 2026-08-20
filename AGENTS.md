# invest_ml — Agent 指南

本專案的完整說明在 [`CLAUDE.md`](./CLAUDE.md)，啟動時請先讀它。

一句話：`invest_ml` 是 `invest_lab` 的平行 data-driven 研究子項目 —— 用 ML 模型產生進出場
訊號（生成），交給 `invest_lab` 的純裁決入口 `adjudicate_external_signal` 做誠實裁決（裁決）。
**生成歸 ML、裁決歸 invest_lab；train 段與 hold-out 段必須切開。**

## 文件維護（後續任何變更都要同步）

專案文件在 [`docs/`](./docs/)（主索引 [`docs/README.md`](./docs/README.md)）＋ `notes/`（研究流水帳）。
**任何後續變更都必須同步更新相關文件**：

- 改程式碼/模組 → 更新對應 `docs/`（提案→`01`、資料→`02`、指標→`03`、特徵→`04`、模型→`05`、測試→`06`）。
- 新的未解問題／缺料／既有問題進展 → 記到 [`docs/07-缺料與阻塞問題.md`](./docs/07-缺料與阻塞問題.md)
  （**未解問題的唯一權威來源**），並同步 `docs/README.md` 的**待辦 TODO list**；**已解決的直接移除、不留存**（歷史見 git log）。
- 跑完實驗/裁決 → 更新該支線 `notes/**/results.md` 與 `docs/06`。
- 文件與程式碼/`notes/` 有出入時，以程式碼 + `notes/` 為準。

<!-- task-relay:start -->
## Task Relay Delegation

- primary: codex
- scope: project
- features: apply
- apply-chain: deepseek=deepseek-v4-flash

Delegation: codex orchestrates — apply via deepseek=deepseek-v4-flash.

Primary model (codex) owns:
- Architecture, security, data migration, destructive operations, credentials.
- OpenSpec artifact interpretation, scope, and state changes.
- Integration of delegated output and final verification.

## Apply Workflow (implementation phase)

When apply is enabled, OpenSpec propose workflows SHALL prepare delegate-ready
work before implementation begins: tasks must be sized as delegation units (see
Delegation Sizing & Conventions), ordered, tagged for delegation, and written so
the context packer can map each task to the relevant design sections, specs, repo
references, and verification command.
Do not run implementation delegates during propose; only prepare the work queue
and context boundaries that apply will consume.

Foreground delegation is the default: `trly run` and `trly apply` wait until
the delegated subprocess completes, fails, or times out before returning. Only
explicit raw `trly run --background` returns immediately with a job id; review
and apply orchestration must not silently become background-only.
Apply parallelism is planned during propose: only independent tasks should be
tagged as parallelizable delegation units. Current raw `trly run --background`
cannot be combined with `--isolate` or fallback targets, so use it only for
manual diagnostics or analysis/draft fan-out, not for mutating apply branches.
Formal apply work should still fan out through isolated task branches and fan
back in only after primary review.

When implementation is ready, codex SHALL:
1. Use the `trly-apply` skill automatically from OpenSpec apply workflows.
2. Package the apply request using implementation-draft or test-draft templates.
3. For multi-task apply, open one change worktree `chg/<change-name>` from HEAD as   the integration sandbox; single trivial delegations may skip this and use one   isolated task branch directly.
4. Delegate each implementation or test task to apply chain (primary: deepseek)   with `trly apply --change <change-name> --task <task-id> --base <ref>`.
5. `trly apply` reads the task from tasks.md, packs its context, and runs the   delegate in an ephemeral git worktree on a throwaway branch with `git push`   disabled; `--base` points at the change branch tip so dependent tasks see   previously accepted work.
6. Apply is phased: develop and commit onto task branches, merge accepted task   branches back into `chg/<change-name>`, then run primary integration tests in   the change worktree before a single final merge to the real branch.
7. codex reviews each branch diff before merge and marks tasks complete   only after the accepted work is integrated and its tests pass. An empty branch   fails loudly (no silent success).

## Apply Review Cadence

This project delegates apply `per-subtask`.

One delegation = one `N.M` sub-item. codex reviews, fixes, merges, and
ticks each sub-item before delegating the next.

After each review, append any repo idiom the delegate got wrong to this change's
`openspec/changes/<change>/conventions.md`, so the next sub-item inherits it.

Override per change with `--cadence` when the default does not fit: prefer `once` for a
change of roughly three tasks or fewer, or one that only touches docs; prefer
`per-subtask` when a change is security-, migration-, or data-sensitive, or when the
delegate has already produced a rejected diff for it.

Every delegate subprocess is recorded as a local job session under
`.task_relay/jobs/`. While a delegate is running or after an interruption, inspect
it with `trly jobs status <job-id>` and `trly jobs logs <job-id> --tail 200`.
If an isolated worktree or `tr/<task-id>` branch remains, inspect the diff before
rerunning; useful partial work can be continued or integrated after primary review.
Use `trly jobs cleanup` only for old job metadata/logs. Do not delete a delegated
branch until it is reviewed as unusable or already integrated.

Apply agent non-goals: do not modify OpenSpec state, mark tasks checkboxes,
or make architecture/security/migration decisions.

## Delegation Sizing & Conventions

Task granularity (decided at propose):
- Size each delegate task as one "file-cluster + single verify command" unit, not
  one atomic action. Merge actions that touch the same file(s), share one verify
  command, and need no primary review between them.
- Split only across: parallelizable work (unrelated files), a hard dependency
  (backend API before its frontend consumer), or a different verify boundary
  (e.g. pytest vs npm build).
- Never merge across owners: `[codex-only]` work (migration / S3 / security)
  stays a separate task even within one feature.
- Keep two levels: one delegation unit with acceptance sub-bullets under it.

Repo conventions (per change, primary-owned):
- Repo idioms discovered while working a change live in
  `openspec/changes/<change>/conventions.md` (append-only, edited only by
  primary). `trly apply` auto-injects that change's file into its packets as
  core context, so budget trimming never drops it.
- Delegates cannot read `CLAUDE.md`; conventions reach them via that auto-inject,
  so do NOT duplicate conventions into `design.md` — keep one source of truth.
- Feed-forward: when review reveals a repo-specific idiom a delegate got wrong (or
  would likely get wrong), append the rule + an exemplar pointer to that change's
  `conventions.md` before delegating the next task, so later tasks in the same
  change inherit the fix. Conventions are scoped to their change: they exist to
  teach the next delegation group, so a change delegated in one group needs none.

## Task Tags

- `[delegate:deepseek]` — route implementation to apply chain.
- `[delegate:test]` — route test authoring.
- `[codex-only]` — keep in primary agent; also use for convention-sensitive small
  edits where a delegate would likely mis-guess the repo idiom (fix cost > writing it).

Use `trly apply --change <change> --task <task-id>` for delegated implementation
and test tasks: it reads tasks.md, packs the task's context, and injects repo
conventions automatically. Raw `trly run --target <agent> --prompt-file <packet>`
is for delegation outside the OpenSpec task flow (diagnostics, analysis, ad-hoc
drafts); it reads neither tasks.md nor conventions.

<!-- task-relay:end -->
