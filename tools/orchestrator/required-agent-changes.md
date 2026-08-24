# 本 repo 這一側的環境事實與決策

**要交給 CAO 開發者的建議清單，全部在
[`cao-upstream-requests.md`](./cao-upstream-requests.md)。** 這份文件留下的是
「我們這邊查到的環境事實」與「我們自己的設定決策」——不是請求，不需要 upstream 動作。

以下每一條都是讀 gate 設計或改 provider 分配時需要知道的背景。

## 1. 三個 built-in profile 沒有 outcome 詞彙表

→ 已移到 [`cao-upstream-requests.md` §C1](./cao-upstream-requests.md)。

留在這裡的重點：`planner` / `plan_reviewer` / `arbiter`（local profile）**有**自己的詞彙表，
`contract.py` 是逐字抄過來的——**那三組以 profile 為準，永遠不要在這裡改名**。

## 2. 每個角色都需要 `execute_bash`，包括「唯讀」的 reviewer

→ 已移到 [`cao-upstream-requests.md` §C2](./cao-upstream-requests.md)。

留在這裡的重點（改 gate 或改 provider 分配前必讀）：因為六個流程角色都被 per-call
`allowed_tools` 補上了 shell，**沒有一個是真的唯讀**——有 shell 就能寫任何檔案。
這不是疏漏，而是 `gates.py` 存在的理由：**保護凍結宇宙的是差異掃描，不是工具清單。**

唯一的例外是 `consultant`（見 §3）：它不回報 outcome，所以不需要 shell，
`allowedTools` 只有 `fs_read`/`fs_list`，而且它的沙箱是實測過會擋的。

## 3. codex 的 tool restriction 是 prompt-level（已查證）

- `terminal_service.py::SOFT_ENFORCEMENT_PROVIDERS` 含 `codex`；受限時 CAO 只是把
  `SECURITY_PROMPT` ＋ `"You only have access to these tools: …"` 前綴進 `developer_instructions`。
- 真正的硬機制在 codex 自己：`codex.py` 在 profile 有 `codexProfile` **且** `allowed_tools`
  不含 `"*"` 時，會改用 `codex --profile <name>` 啟動（否則是 `codex --yolo`
  ＝ `--dangerously-bypass-approvals-and-sandbox`），那個 `[profiles.<name>]` 可以設 `sandbox_mode`。

**對六個流程角色沒有用**：`sandbox_mode = "read-only"` 會同時擋掉 reviewer 寫
`plan-review.md` 和跑 `cao_state.py`，也就是擋掉回報本身；而 `workspace-write` 的
可寫範圍是 workspace，run 目錄卻在 `~/.aws/cli-agent-orchestrator/workflow-runs/` 之下。
若日後要走這條路，前置條件是把 run 目錄搬進 repo（gitignore）讓它落在 workspace 內。

**但對 `consultant` 是可用的，而且已經接上了**（2026-08-22）：它不回報、不寫檔，
所以上面兩個阻礙都不成立。

```
~/.aws/cli-agent-orchestrator/agent-store/consultant.md   codexProfile: consultant_ro
~/.codex/consultant_ro.config.toml                        sandbox_mode = "read-only"
```

⚠️ 這個 codex 版本**不接受 `~/.codex/config.toml` 裡的 `[profiles.<name>]`**，
會直接報錯要求把設定移到 `~/.codex/<name>.config.toml`。第一次嘗試就是踩到這個。

實測（`codex exec --profile consultant_ro`）：session banner 顯示 `sandbox: read-only`，
讀 `invest_ml` 與 `../invest_lab` 正常，要求建檔時被 OS 沙箱拒絕且檔案沒出現。
**profile 層的 `sandbox_mode` 壓得過全域的 `danger-full-access` 與 `trust_level = "trusted"`。**

驗證方式只能用 `codex exec`：`codex sandbox` 子指令在本機起不來
（`bwrap: loopback: Failed RTM_NEWADDR`，Ubuntu `kernel.apparmor_restrict_unprivileged_userns=1`），
但那是它自己的程式路徑，不代表沙箱失效。

## 4. `consultant` 不在 `contract.py` 裡，這是刻意的

它沒有 outcome 詞彙表、不在 `ACTOR`、不在 `TRANSITIONS`、不是 `Role`。
它是 `on_question` 的第二層 handler ——**資訊來源，不是流程參與者**。
角色名與 provider 放在 `config.py`（`CONSULTANT_ROLE` / `CONSULTANT_PROVIDER` /
`CONSULTANT_TOOLS`），共用的 `contract.py` 一個字都不用改。

如果哪天它要 file outcome，那才需要進 contract——但那也表示它變成流程的一部分，
唯讀的性質會跟著消失。

## 5. `~/.codex/config.toml` 目前是全權限

頂層 `sandbox_mode = "danger-full-access"`，且 `/home/willy/code/invest_ml` 標了
`trust_level = "trusted"`。所有 codex 角色都是無沙箱執行。這是環境現況，不是本 workflow 造成的，
但讀 gate 設計時要知道：**第 1 層差異掃描是唯一在守 repo 的東西**。

## 6. `cao_client.ask()` 的 `settle_when` callback

→ 已移到 [`cao-upstream-requests.md` §B2](./cao-upstream-requests.md)，且**優先序已下降**：
我們改用 `run_step()` + `phase.py` 之後，`ask()` 不再是 turn 的主要路徑。

## 7. httpx 例外沒有被包成 `CaoError`

→ 已移到 [`cao-upstream-requests.md` §B1](./cao-upstream-requests.md)。

留在這裡的重點：在 upstream 修好之前，**呼叫端的 `except CaoError` 要一併接
`httpx.HTTPError`**，否則 cao-server 一個 500 會讓例外逃出 node，
整個 run 以 traceback 收場——沒有 escalation payload、沒有 digest。

## 8. 上游已經走在前面（2026-08-23）

CAO repo 的 `orchestrator/cao_client.py` 新增了 `StepFailed`／`StepCrashed`／
`StepRanLong`／`StepHalted` 與 `/output/range`（28KB → 50KB）。`ask()` 簽章沒變，
本 repo 這份仍相容。那幾個 `kind` 判別正是「crashed 還是 ran long」的**結構化**答案，
做介面層失敗復原時應該**先重新同步這個檔案**，而不是自己再推導一次。

