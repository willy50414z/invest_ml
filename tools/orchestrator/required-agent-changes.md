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

**推論，要講清楚**：因此**本 workflow 的六個流程角色沒有一個是真的唯讀**——有 shell 就能寫
任何檔案。這不是疏漏，而是 `gates.py` 存在的理由：保護凍結宇宙的是**差異掃描**，不是工具清單。

**唯一的例外是 `consultant`**（見 §3）：它不回報 outcome，所以不需要 shell，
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

## 6. `cao_client.ask()` 需要一個 `settle_when` callback

`ask()` 只在 CAO 的**狀態**說 settled 時才返回。但這個 workflow 的權威成功訊號是
agent 寫出的控制檔，而 CAO 的狀態是對 tmux 畫面跑 regex（`claude_code`／`deepseek`
連 ERROR 路徑都沒有）。漏判一次 settled，就會讓一輪已經做完且已登記的工作被判失敗。

目前的處置：`graph.py::_ask_until_reported` 在外面同時輪詢控制檔，用
`asyncio.wait(FIRST_COMPLETED)`，控制檔先到就進入有上限的寬限期。**沒有改
`cao_client.py`**（那是要保持 byte-identical 的共用零件）。

**建議 upstream**：`ask(..., settle_when: Optional[Callable[[], Awaitable[bool]]] = None)`
——每輪輪詢時呼叫一次，回 True 就當這一輪已結束。這樣任何有自己成功訊號的呼叫端
都不必再包一層。

## 7. httpx 例外沒有被包成 `CaoError`

`cao_client` 只有 `close()` 一處捕捉 `httpx.HTTPError`，其餘七處都是裸
`raise_for_status()`。於是 `cao-server` 回一個 500、或 server 重啟，會拋
`httpx.HTTPStatusError`／`ConnectError`——**都不是 `CaoError`**，呼叫端的
`except CaoError` 接不到，例外直接逃出去。

**建議 upstream**：把傳輸層例外包成 `CaoError` 的子型別（例如 `CaoUnreachable`），
讓「CAO 本身出問題」跟「agent 出問題」一樣可以被同一個 except 接住。
（本 repo 會在 Part 2 於呼叫端先接住。）

## 8. 上游已經走在前面（2026-08-23）

CAO repo 的 `orchestrator/cao_client.py` 新增了 `StepFailed`／`StepCrashed`／
`StepRanLong`／`StepHalted` 與 `/output/range`（28KB → 50KB）。`ask()` 簽章沒變，
本 repo 這份仍相容。那幾個 `kind` 判別正是「crashed 還是 ran long」的**結構化**答案，
做介面層失敗復原時應該**先重新同步這個檔案**，而不是自己再推導一次。

