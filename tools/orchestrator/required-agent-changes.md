# CAO 端建議的永久性修改

這個 workflow 目前用 **prompt template + `contract.py`** 補上 CAO agent profile 缺的東西。
prompt 是本 workflow 的資產、profile 是共用的，所以缺口記在這裡而不是偷偷改別人的 profile。
以下每一條都是「現在能跑，但 upstream 補了會更乾淨」。

## 1. 三個 built-in profile 沒有 outcome 詞彙表

`code_supervisor.md`、`developer.md`、`reviewer.md`（CAO 內建）本身沒有定義合法 outcome，
於是 `contract.py::OUTCOMES` 替它們補了一組，並在註解標明「NOT in <profile>.md」。

| role | 本 workflow 使用的詞彙 | 出處 |
|---|---|---|
| `code_supervisor` | `SMALL` `MEDIUM` `LARGE`（TRIAGE）／`RESOLVED_IN_REPO` `NEEDS_REPLAN` `NEEDS_HUMAN`（ADJUDICATION） | 本 workflow 定義 |
| `developer` | `IMPLEMENTATION_COMPLETE` `PLAN_DEVIATION` `IMPLEMENTATION_BLOCKED` `FAILED` | 本 workflow 定義 |
| `reviewer` | `APPROVED` `CHANGES_REQUESTED` | 本 workflow 定義 |

`planner` / `plan_reviewer` / `arbiter`（local profile）**有**自己的詞彙表，`contract.py`
是逐字抄過來的——那三組以 profile 為準，永遠不要在這裡改名。

**建議 upstream**：在三個 built-in profile 的 body 補一節 "Standardized Outcomes"。
補了之後把 `contract.py` 的註解從「NOT in …」改成 provenance 指向。

## 2. 每個角色都需要 `execute_bash`，包括「唯讀」的 reviewer

回報契約是一支 CLI（`cao_state.py report`），所以**任何角色沒有 shell 就無法回報**。
`plan_reviewer.md` 與 `arbiter.md` 的 `allowedTools` 只有 `fs_read/fs_list/fs_write/@cao-mcp-server`，
而 arbiter 跑在 `deepseek` 上——那是**硬性**阻擋的 provider，照 profile 啟動的 arbiter
會物理上無法提交自己的裁決。

本 workflow 的處理：在 terminal 建立時用 per-call `allowed_tools` 覆蓋
（`config.py::ALLOWED_TOOLS`，`terminal_service.py` 只有在 per-call 值為 None 時才回頭讀 profile）。

**推論，要講清楚**：因此**本 workflow 沒有任何角色是真的唯讀**——有 shell 就能寫任何檔案。
這不是疏漏，而是 `gates.py` 存在的理由：保護凍結宇宙的是**差異掃描**，不是工具清單。

## 3. codex 的 tool restriction 是 prompt-level（已查證）

- `terminal_service.py::SOFT_ENFORCEMENT_PROVIDERS` 含 `codex`；受限時 CAO 只是把
  `SECURITY_PROMPT` ＋ `"You only have access to these tools: …"` 前綴進 `developer_instructions`。
- 真正的硬機制在 codex 自己：`codex.py` 在 profile 有 `codexProfile` **且** `allowed_tools`
  不含 `"*"` 時，會改用 `codex --profile <name>` 啟動（否則是 `codex --yolo`
  ＝ `--dangerously-bypass-approvals-and-sandbox`），那個 `[profiles.<name>]` 可以設 `sandbox_mode`。

**但對這個 workflow 沒有用**：`sandbox_mode = "read-only"` 會同時擋掉 reviewer 寫
`plan-review.md` 和跑 `cao_state.py`，也就是擋掉回報本身；而 `workspace-write` 的
可寫範圍是 workspace，run 目錄卻在 `~/.aws/cli-agent-orchestrator/workflow-runs/` 之下。

**若日後要走這條路**，前置條件是把 run 目錄搬進 repo（gitignore）讓它落在 workspace 內。
在那之前，越權寫檔由 `gates.py` 的差異掃描事後攔截。

## 4. `~/.codex/config.toml` 目前是全權限

頂層 `sandbox_mode = "danger-full-access"`，且 `/home/willy/code/invest_ml` 標了
`trust_level = "trusted"`。所有 codex 角色都是無沙箱執行。這是環境現況，不是本 workflow 造成的，
但讀 gate 設計時要知道：**第 1 層差異掃描是唯一在守 repo 的東西**。
