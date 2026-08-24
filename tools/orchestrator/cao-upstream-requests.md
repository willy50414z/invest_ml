# 給 CAO 開發者的建議清單

這份文件是**單向的**：它只包含「建議改在 CAO repo 裡」的東西。我們自己這邊怎麼繞、
繞得多醜，只在每一條的「我們現在怎麼繞」欄裡交代一句，不需要你們處理。

想直接開始的話，看下面那張摘要表；**A1 是唯一一條我會主動催的**，因為機制已經寫完了、
只差沒接出來，而且它是唯一一條在客戶端沒有替代方案的。

## 我們是誰、用哪一種模式接

`invest_ml` 是一個量化研究 repo，用 **external orchestrator** 模式接 CAO
（就是 `skills/cao-external-orchestration` 那條路）：LangGraph 擁有流程，CAO 擁有 agent。

具體是**直驅**而不是委派：

```
LangGraph
  │ POST /terminals/run-step  (reuse_terminal_id, teardown=False)
  ├──▶ code_supervisor   claude_code
  ├──▶ planner           claude_code
  ├──▶ plan_reviewer     codex
  ├──▶ reviewer          codex
  ├──▶ developer         codex
  ├──▶ arbiter           deepseek
  └──▶ consultant        deepseek   (唯讀，回答其他 agent 的問題)
```

七個長命 terminal，全部由 Python 直接驅動；**沒有用 `handoff` / `assign` 做流程控制**。

我們是在讀完 `orchestrator/workflow-design.md`（它示範的是委派）之後**刻意選了另一條**，
所以把兩者的比較也寫進來了，見 **[§F](#f-委派-vs-直驅供產品決策參考)**——那不是請求，
是回饋。§F 的結論也解釋了為什麼 A1 / A2 對我們優先序最高：**那兩條如果補了，
委派模式對我們就會重新變成一個可考慮的選項。**

## 摘要

| # | 層 | 一句話 | 建議優先序 | 我們現在怎麼繞 |
|---|---|---|---|---|
| **A1** | Server API | `run_agent_step` 的 `cancel_event` 已實作但 HTTP 路由不傳；C-c **實測會偽裝成 `completed`** | **高**（低成本） | **繞不掉** |
| **A2** | Server API | 完成判定全靠 TUI 畫面 regex，缺一個 provider 無關的覆核訊號。**實測一整個 run 7/7 個 turn 全部提早喊完成** | **高**（原評中，實測後上調） | 客戶端自己讀 `/output/range` 當 byte cursor |
| **A3** | Server API | session 名稱的 `cao-` 前綴，建立時會補、加 terminal 時不補 → 同一個名字只能用一次 | **高**（低成本，純 bug） | 呼叫端自己帶前綴 |
| **B1** | client lib | `cao_client.py` 七處裸 `raise_for_status()`，httpx 例外不是 `CaoError` | 中（低成本） | 呼叫端多接一個 `httpx.HTTPError` |
| **B2** | client lib | `ask()` 沒有 `settle_when` callback | 低（已降級） | 改用 `run_step()`，這條對我們已不急 |
| **C1** | profile | 三個 built-in profile 沒有 outcome 詞彙表 | 中 | `contract.py::OUTCOMES` 代填 |
| **C2** | profile | `plan_reviewer` / `arbiter` 沒有 `execute_bash` → **物理上無法回報** | **高** | per-call `allowed_tools` 覆蓋 |
| **C3** | 文件 | `codexProfile` 的設定檔位置沒寫，踩了才知道 | 低 | 已知道了 |
| **D1** | provider | `claude_code` / `deepseek` 沒有 ERROR 路徑 | **建議不要修** | 等逾時 |

---

# A. Server API 層

## A1. 把已經實作好的 `cancel_event` 接到 HTTP 路由上

**這是整份文件裡我最想要的一條**，因為機制已經寫完了。

### 現況

`services/agent_step.py` 的取消支援是完整的：

```
147:  cancel_event: Optional["asyncio.Event"] = None,
167:  """Interruptibility (issue #409b): if ``cancel_event`` fires mid-wait, raises
182:      if cancel_event is not None and cancel_event.is_set():
233:      if cancel_event is not None:
235:          await asyncio.wait_for(cancel_event.wait(), timeout=_COMPLETION_POLL_INTERVAL)
              # 立刻醒 — 取消延遲不受 poll 節奏拖累
329:  cancel_event: Optional[asyncio.Event] = None,      # run_agent_step 本體
444:  StepCancelledError: ``cancel_event`` fired during the completion wait
```

有專屬例外、會立刻喚醒、註解寫明設計意圖。**workflow engine（N5）會傳它。**

但 `api/main.py:3496` 那個 `await run_agent_step(...)` 的參數列裡**沒有 `cancel_event`**
（我從 `provider=` 一路看到 `use_worktree=`，確認不在裡面）。所以
`POST /terminals/run-step` 這條路徑上，取消能力等於不存在。

### 影響

`POST /terminals/run-step` 一旦送出就無法中止。呼叫端放掉連線只是放掉連線，
server 端的 step 會**繼續跑到自然結束**。

對我們的具體後果：LangGraph 的 `interrupt()`（人工升級）發生時，agent 還活著、
可能還在寫檔——而我們的生死線 gate 下一步就要跑 `git diff` 去掃它改了什麼。
「人已經接手了，但 agent 還在動」是一個我們沒有辦法關掉的視窗。

### 送 C-c 不是替代方案（已實測，2026-08-24）

`POST /terminals/{id}/key?key=C-c` 送得進去（`TMUX_KEY_PATTERN` 允許 `C-c`），
但它碰不到 server 端的 `_wait_for_step_settled()` 迴圈。我們實測了一次，
`claude_code` / `developer` profile，turn 進行中第 20 秒送 C-c：

```
t+20s   status=processing   log=18579     >>> 送 C-c
t+36s   status=idle         log=19801     log 停止成長
t+38s   POST /terminals/run-step 回傳
        status      : completed        ← 沒有例外、沒有 kind、沒有任何異常訊號
        terminal_id : bdc53a4b
        output      : 4107 字元 —— TUI banner + prompt echo + footer
                      （尾端 12 行全是畫面 chrome，沒有任何工作內容）
```

**取消偽裝成成功。** 而且比「被截斷的輸出」更糟：C-c 之後 claude_code 把畫面清回輸入框，
`mode=last` 抽到的是那個畫面，不是做到一半的工作。

**還有第二層後果，這條比第一層更麻煩。** 呼叫端拿到一個 `completed` 但裡面找不到 outcome，
按照 `orchestrator/phase.py::run_phase` 的政策，這會被歸類成「agent 忘記回報」而觸發
`_reask()`——也就是**對一個我們剛剛才刻意打斷的 terminal 再送一個 turn**。
取消被重試政策撤銷了。

**而 byte cursor 擋不住這一條。** C-c 之後 log 確實停止成長（19801 之後不再變），
所以 `confirm_settled()` 會回 `moved=False, quiet=True`——覆核通過。
這是唯一一種 A2 的覆核訊號解決不了的情況：**agent 真的停了，只是不是因為它做完了。**
只有「呼叫端知道是自己送的 C-c」這個資訊能區分，而那個資訊在 CAO 這邊不存在。

（未測：`deepseek` / `codex` 上 C-c 是否同樣導致 IDLE。機制本身
——`_wait_for_step_settled` 看到 IDLE 連續三次——是 provider 無關的，
但「C-c 會不會產生 IDLE」是 TUI 行為，逐 provider 可能不同。）

### 建議

把既有的 `cancel_event` 接出來就好，不需要新機制。形狀我們沒有意見，例如：

- `run-step` 的 request 收一個 caller 提供的 idempotency / step id，
  再開一條 `DELETE /terminals/{id}/step`（或 `POST .../step/cancel`）去 set 那個 event；
- 或者更簡單：`DELETE /terminals/{id}` 時，若該 terminal 上有進行中的 step，
  順手 set 它的 cancel event。

回應語意上，`StepCancelledError` 最好也走 `{message, kind, terminal_id}` 那個結構化契約，
給一個新的 `kind="cancelled"`——這樣呼叫端能跟 `error`（崩潰）／`timeout`（跑太久）分開處理。
對我們來說這三種的處置完全不同：崩潰可以重試、逾時**絕不重試**、取消則是要**丟棄** outcome。

### 為什麼優先序最高

它是我們清單上**唯一一條在客戶端沒有替代方案的**。其他每一條我們都能在自己這邊繞過去，
只有這條不行。而修法看起來是這份文件裡最便宜的。

---

## A2. 完成判定需要一個 provider 無關的覆核訊號

### 現況

`run_agent_step` 判斷「turn 結束了沒」的唯一依據是 `status_monitor.get_status()`，
也就是**對 TUI 畫面跑 regex**（`agent_step.py:340` 的 docstring 就寫著
"Wait until COMPLETED (in-process status poll)"）。

我們知道你們很清楚這件事的難度，而且已經在補：`providers/claude_code.py:872-884`
就是一個針對「中途摘要被判成完成」的防護——

```python
# The summary only marks the turn finished if no LIVE spinner
# renders after it. Claude prints interim summaries mid-turn
# ("✻ Pondered for 8s") and then keeps working — e.g. a handoff
# MCP call shows "● Calling cao-mcp-server…" with a fresh
# "✢ Misting… (33s · ↑ 332 tokens)" spinner below the interim
# summary. Treating that tail as completed mis-reports an active
# MCP call as COMPLETED (and the StatusMonitor ready-latch then
# pins it until the next input).
```

`providers/deepseek.py` 也有同一段。**所以我們不是在報一個沒被處理的 bug。**

### 但論點站在別的地方

三件事讓我們認為還需要一個獨立訊號：

1. **這是一場逐個 provider、逐個 CLI 版本的追逐。** 上面那個防護是為了一個具體樣式
   （摘要後面有沒有 live spinner）寫的。CLI 換一次渲染方式，就要再補一次。
2. **ready-latch 會放大誤判。** 你們自己的註解就指出了：一旦判成 COMPLETED，
   `StatusMonitor` 的 latch 會把它**釘到下一次 input 為止**。所以誤判不是「一次讀錯」，
   是「這一輪從此讀不對」。
3. **`handoff` 和 workflow tier 完全沒有補救機會。** 這一條是關鍵。
   外部編排器可以在 `run-step` 回來之後自己覆核（我們就是這樣做的），
   但 `handoff` 的 worker 在判定完成的當下就被 `/exit` 掉了——沒有東西可以重讀。

### 實測資料（2026-08-24，一整個真實 run）

上面三點原本是推論。跑完一個完整的七輪開發流程之後，它們變成量測：

| turn | 角色 | provider | 秒 | CAO 說 | log 在那之後**還在動** |
|---|---|---|---|---|---|
| triage | supervisor | claude_code | 137.6 | `idle` | ✅ |
| plan.iter-0 | planner | claude_code | 462.8 | `completed` | ✅ |
| review.eng.iter-0 | plan_reviewer | codex | 323.0 | `completed` | ✅ |
| plan.iter-1 | planner | claude_code | 354.2 | `completed` | ✅ |
| review.eng.iter-1 | plan_reviewer | codex | 154.3 | `completed` | ✅ |
| impl.attempt-0 | developer | codex | 856.9 | `completed` | ✅ |
| code-review.iter-0 | reviewer | codex | 287.8 | `completed` | ✅ |

**七分之七。** 跨兩個 provider、跨五種角色、從 2 分鐘到 14 分鐘的 turn，沒有一次
是「狀態說完成的當下真的完成了」。這不是偶發誤判，是常態——只是每次提早的幅度不同。

在加上 byte cursor 之前，同一個 task 連續三次都在第一個 turn 就死掉：
CAO 在 `send()` 之後**一秒**回報 `idle`（TUI 還沒畫出 spinner），
或在 110 秒時因為一句中途摘要（"258 tests confirmed as baseline. Now writing the
triage artifact."）回報 `completed`，而 agent 還在寫。拿回來的是畫面碎片，
不是工作成果。

還有一筆更極端的：**triage 那一輪 137 秒裡，CAO 一次都沒有回報過 `PROCESSING`。**
不是誤判成完成，是整輪沒有任何有效訊號——只有 `idle`。這對任何「先看到工作中、
再看到閒置才算數」的客戶端邏輯都是致命的，因為前提永遠不成立。

### 我們現在怎麼繞

在 `run-step` 回來之後，用 `GET /terminals/{id}/output/range` 讀 log 長度當游標：

```
run-step 說完成
   ↓
連續 poll log 長度（2s 一次，連續 3 次不變才算安靜，上限 900s）
   ↓
還在長 → 否決那個「完成」，等安靜之後重讀一次 output
```

不對稱性是刻意的，這點我們認為很重要：

- **還在長 ⇒ 一定沒結束**（結論性的，可以否決）
- **沒在長 ⇏ 已經結束**（EventBus 在爆量時會丟 chunk，安靜可能是 writer 卡住）

所以它只能**否決**一個「完成」的宣稱，永遠不能自己宣稱完成。它是覆核，不是替代——
`run_agent_step` 那套「IDLE 要觀察到工作過＋連續三次」的啟發式仍然是主訊號，我們沒有重寫它。

### 建議

把上面這個覆核放進 `run_agent_step` 本身，在宣告 COMPLETED 之前跑一次。好處：

- 對**所有**呼叫端一次生效，包括 `handoff` 和 workflow tier——那正是外部編排器補不到的地方；
- 訊號是 provider 無關的（log 長度沒有 regex、沒有 latch、單調遞增），
  不必為每個 provider 各寫一次；
- 每個外部編排器不用各自重寫一遍 `confirm_settled()`。

我們的實作可以直接參考 `orchestrator/phase.py::confirm_settled()`——那本來就是你們的檔案，
只是活在客戶端。搬進 server 端的話，`settle_quiet_polls` / `settle_poll_interval` /
`settle_max_wait` 三個參數建議保留成可調的，並且**耗盡 `settle_max_wait` 不該算失敗**：
一個真的還在工作的 agent 也可能早就把報告寫好了。

---

## A3. session 前綴：建立時會補，加 terminal 時不補

### 現況（實測 2026-08-24）

`SESSION_PREFIX = "cao-"` 只在**建立**那條路徑補上：

```python
# terminal_service.py:378-380 —— 只有 new_session=True 這一支
if new_session:
    if not session_name.startswith(SESSION_PREFIX):
        session_name = f"{SESSION_PREFIX}{session_name}"
    ...
else:
    # 加 window 到現有 session —— 拿「原始字串」去比對
    if not get_backend().session_exists(session_name):
        raise ValueError(f"Session '{session_name}' not found")
```

`POST /sessions` 走上面那支（而且 `api/main.py:2528-2538` 還特地算了 effective
名字來做長度驗證，可見這個正規化是有意的）；
`POST /sessions/{name}/terminals` 一律 `new_session=False`，走下面那支。

### 後果

用同一個名字先建 session、再加 terminal，**第二步一定失敗**：

```
POST /sessions?session_name=invest-ml-u3       → 201，tmux session = cao-invest-ml-u3
POST /sessions/invest-ml-u3/terminals          → ERROR Session 'invest-ml-u3' not found
```

我們第一次真實啟動就是這樣：session 開起來、第一個 terminal 在裡面，
接下來六個角色全部 spawn 失敗，整個 run 在 reconcile 就停了。錯誤訊息裡的名字
（不帶前綴）和實際 tmux session 的名字（帶前綴）不一樣，所以第一眼會以為是自己
記錯了 session 名。

### 建議

在 `else` 那一支做同樣的正規化，兩條路徑對名字的處理就一致了。

### 我們現在怎麼繞

呼叫端自己把前綴寫進名字（`cao-invest-ml-<run>`）。兩條路徑都接受已帶前綴的名字，
所以這樣兩邊都對——但那是因為我們讀了 CAO 的原始碼才知道要這樣做。

---

# B. `orchestrator/cao_client.py` 層

## B1. httpx 例外沒有被包成 `CaoError`

`cao_client.py` 只有 `close()` 一處捕捉 `httpx.HTTPError`，其餘七處都是裸的
`raise_for_status()`。於是 cao-server 回一個 500、或 server 重啟，會拋
`httpx.HTTPStatusError` / `httpx.ConnectError`——**兩個都不是 `CaoError`**。

呼叫端寫 `except CaoError` 是完全合理的（那是這個 lib 唯一有文件的例外基底），
但接不到，例外會直接逃出 node。對我們的後果是：**整個 run 以 traceback 收場**，
沒有 escalation payload、沒有 digest、沒有可以 resume 的檢查點。

**建議**：把傳輸層例外包成 `CaoError` 的子型別（例如 `CaoUnreachable`），
讓「CAO 本身出問題」跟「agent 出問題」可以被同一個 `except` 接住，
呼叫端再依型別決定要不要重試。

## B2. `ask()` 的 `settle_when` callback（優先序已下降，記錄用）

`ask()` 只在 CAO 的**狀態**說 settled 時才返回。對一個有自己權威成功訊號的呼叫端
（我們是 agent 寫出的控制檔）來說，這代表一輪已經做完並登記的工作，
可能因為狀態漏判而被當成失敗。

原本我們想建議 `ask(..., settle_when: Optional[Callable[[], Awaitable[bool]]] = None)`，
每輪輪詢呼叫一次，回 `True` 就當這一輪結束。

**但我們改用 `run_step()` 之後這條就不急了**，照實說明以免浪費你們的時間。
對還在用 `ask()` 的呼叫端仍然成立，優先序放低。

---

# C. Agent profile 層

## C1. 三個 built-in profile 沒有 outcome 詞彙表

`code_supervisor.md`、`developer.md`、`reviewer.md`（CAO 內建）本身沒有定義合法 outcome。
`planner` / `plan_reviewer` / `arbiter`（agent-store 的 local profile）**有**。

於是 `orchestrator/contract.py::OUTCOMES` 替那三個代填了一組，並在註解標明
「NOT in `<profile>`.md」。能跑，但表示同一份契約有兩個來源。

**建議**：在三個 built-in profile 的 body 補一節 "Standardized Outcomes"，
之後 `contract.py` 的註解就能從「NOT in …」改成指向 profile 的 provenance。

## C2. `plan_reviewer` / `arbiter` 沒有 `execute_bash` — 物理上無法回報

這條的優先序跟 A1 一樣高，因為它是**照 profile 啟動就一定壞**。

回報契約是一支 CLI（`orchestrator/cao_state.py report`）。**任何角色沒有 shell 就無法回報。**

而 `plan_reviewer.md` 與 `arbiter.md` 的 `allowedTools` 只有
`fs_read` / `fs_list` / `fs_write` / `@cao-mcp-server`——沒有 `execute_bash`。
`arbiter` 又跑在 `deepseek` 上，那是**硬性阻擋**的 provider
（`terminal_service.py::SOFT_ENFORCEMENT_PROVIDERS` 不含它），
所以照 profile 啟動的 arbiter 會**物理上無法提交自己的裁決**。

**我們現在怎麼繞**：terminal 建立時用 per-call `allowed_tools` 覆蓋
（`terminal_service.py` 只在 per-call 值為 `None` 時才回頭讀 profile）。

**建議**：兩個 profile 的 `allowedTools` 補上 `execute_bash`。

順帶一提一個由此推出的結論，寫在這裡是因為它會影響別人怎麼理解這些 profile 的安全性：
**加了 shell 之後，這些角色就沒有一個是真的唯讀了**——有 shell 就能寫任何檔案。
我們不認為這是問題（我們自己是靠差異掃描 gate 在守 repo，不是靠工具清單），
但如果 profile 的 `allowedTools` 被讀成一個安全邊界，那個理解是錯的。

## C3. `codexProfile` 的設定檔位置沒有文件

CAO 的 `codexProfile:` 欄位會讓 codex 用 `codex --profile <name>` 啟動
（否則是 `codex --yolo` ＝ `--dangerously-bypass-approvals-and-sandbox`）。

我們照直覺把 `[profiles.consultant_ro]` 寫進 `~/.codex/config.toml`，**codex 直接報錯**，
要求把它移到獨立檔 `~/.codex/consultant_ro.config.toml`。第一次嘗試就踩到。

**建議**：`codexProfile` 的文件註明設定檔位置（並註明它是 codex 版本相依的）。

值得一提的是，接對之後這是我們手上**唯一一個真的 OS 級唯讀**的角色：
實測 `codex exec --profile consultant_ro`，session banner 顯示 `sandbox: read-only`，
讀檔正常、建檔被 OS 沙箱拒絕且檔案沒出現——**profile 層的 `sandbox_mode`
壓得過全域的 `danger-full-access` 與 `trust_level = "trusted"`**。這個行為很好，值得寫進文件。

---

# D. 我們查過，但**建議不要修**的

## D1. `claude_code` / `deepseek` 沒有 ERROR 路徑

實測：`providers/claude_code.py` 與 `providers/deepseek.py` 裡
`TerminalStatus.ERROR` 出現次數都是 **0**；`codex.py` 是 3。
後果是這兩個 provider 上的 agent 死掉時，呼叫端要燒滿整個 `step_timeout` 才會發現。

**但我們建議不要為此加偵測**，理由是誤判的代價不對稱：
一個誤判的 ERROR 會被 `StatusMonitor` 的 ready-latch **永久釘住**，
`send_input` 會在 latch 重新武裝之前就拒絕，於是一個進程完全健康的 terminal 變成不可用，
而且只能重建——重建就失去記憶，那是外部編排器最貴的東西。

**「慢慢發現」比「錯誤地宣告死亡」便宜。** 沒有硬證據之前我們寧願等逾時。

如果之後真的要做，A2 的 log 游標會是比畫面 regex 更好的基礎：
**log 很久沒長 ＋ 狀態不是 waiting_user_answer** 是一個比任何錯誤訊息樣式都更穩的線索。

---

# E. 我們照實接受、不需要你們動的

記在這裡只是為了讓清單完整，**這幾條我們沒有請求**：

| | |
|---|---|
| `GET /sessions/{s}/terminals` 沒有 live status | 純 DB row，row 會活得比 tmux window 久。要 liveness 就一個一個打 `GET /terminals/{id}`。七個 terminal 七次 GET，不痛。 |
| `mode=last` 會回 500 而 agent 好好的 | 擷取不到回覆標記時回 500（issue #570 改的，不是 404）。我們當「說不出結論」處理，不當「死了」。 |
| auth 預設關閉 | 我們不走 MCP `handoff`，所以不受「handoff 不帶 auth header」那條限制。 |
| `/events` 預設 404 | 要 `CAO_MCP_APPS_ENABLED`。我們有自己的 `facts.jsonl`，不缺。 |

---

# F. 委派 vs 直驅，供產品決策參考

這一節**不是請求**，是使用回饋。你們同時出貨兩種模式，而 `workflow-design.md`
示範的是委派、`skills/cao-external-orchestration/SKILL.md` 的決策樹指向直驅——
我們兩份都讀了、選了直驅，把判斷過程寫下來給你們參考。

**先講清楚：我們不認為直驅比較好。** 它們解決的是不同形狀的問題，而我們的問題形狀
剛好落在直驅那一邊。下面的表想說的是「什麼時候該選哪個」。

## 兩者的差別，一張圖

```
委派                                    直驅
────────────────────────────────        ────────────────────────────────
Python                                  Python
  │ run-step(supervisor)                  │ run-step(planner)      ← 覆核得到
  ▼                                       │ run-step(reviewer)     ← 覆核得到
supervisor  (長命、有記憶)                 │ run-step(developer)    ← 覆核得到
  │ handoff(worker)                       ▼
  ▼                                     七個長命 terminal
worker  (臨時、乾淨、做完 /exit)          Python 持有每一個的 terminal_id
Python 看不到 worker 的 terminal_id
```

## 比較表

| | 委派（supervisor + handoff） | 直驅（Python 驅動每個角色） |
|---|---|---|
| **完成判定的覆核點** | 只在 supervisor 的邊界。worker 的 turn 由 `run_agent_step` 在 handoff 內部判定，**外面沒有機會否決** | 每一個 agent 都有。`run-step` 回來後可讀 `/output/range` 覆核 |
| **判定錯了能不能救** | ❌ 判定完成當下 worker 就被 `/exit`，**沒有東西可以重讀** | ✅ terminal 還活著，等 log 安靜後重讀 `mode=last` |
| **worker 中途提問** | ❌ supervisor 正 block 在 handoff 裡，沒有人能答，燒滿 timeout | ✅ `waiting_user_answer` 偵測得到（實測 3–6 秒），可由另一個 agent 回答 |
| **worker 記憶** | ❌ 每輪重建。planner 被退件後不記得自己上一版的理由 | ✅ 跨 phase 保留 |
| **「不被自己前意見錨定」** | ✅ 這是委派的**優點**，reviewer 尤其 | ❌ 要靠 prompt 提醒，效果較弱 |
| **每輪的 LLM turn 數** | 2（supervisor 判讀 ＋ worker 做事），且 supervisor 那次跑在大 context 上 | 1 |
| **resume / reconcile** | ✅ 一個 handle | ❌ 七個 handle 都要對帳 |
| **啟動成本** | ✅ 一個 terminal | ❌ 七個（`defer_init` 併發後約 30 秒，可接受） |
| **誰記得整個 run** | ✅ supervisor，天然的單一所在 | ❌ 分散在七個 terminal，跨 phase 整合靠 artifact |
| **Python 這一層的厚度** | ✅ 薄 | ❌ 要管 per-role 的 provider / tool / 生命週期 |
| **流程 gate 的位置** | prompt 裡（「做完交給 reviewer」） | 程式碼裡（轉換表 ＋ 差異掃描） |
| **auth** | ❌ 必須關閉（MCP handoff 不帶 auth header） | ✅ 不受限制 |
| **並行扇出** | ❌ `handoff` 阻塞，一個 supervisor 只能一個接一個 | ✅ `asyncio.gather` 兩個 `run-step` |
| **巢狀 timeout** | ❌ `step_timeout` 必須大於 supervisor 的 handoff timeout（上限 3600s），設錯就 Python 先放棄 | ✅ 只有一層 |
| **工作樹隔離** | `use_worktree` | `use_worktree`（`POST /sessions/{s}/terminals` 也收）——**兩邊都有** |

## 決定我們的是哪兩格

老實說，表上大多數格子我們都可以妥協。真正決定的是這兩格，而它們是同一件事的兩面：

**1. 覆核點離開了需要被覆核的地方。**
外部編排器唯一能對抗「完成判定不準」的手段，是在 `run-step` 回來之後自己再看一眼。
委派模式下 worker 的那次判定發生在 handoff 內部，Python 連 worker 的 `terminal_id`
都拿不到——**不是我們懶得覆核，是沒有東西可以覆核**。

**2. 判定錯了沒有第二次機會。**
直驅模式判定錯的時候，terminal 還活著、log 還在長，等它安靜再讀一次就拿到真答案。
委派模式判定錯的當下 worker 就 `/exit` 了，那段工作**不是沒被回報，是被殺掉了**。

supervisor 當然會收到回覆、也會檢查——但它檢查的是**「這段文字好不好」**，
不是**「這段文字完不完整」**，而後者它沒有任何獨立證據。明顯的半成品
（`"I'll start by reading the task file. Thinking for 22s…"`）它讀得出來，
代價是整份工作從零重做；不明顯的（結論寫完了但 `cao_state.py report` 還沒跑到、
或 review 寫到第三段被截斷而前兩段完整合理）它沒有理由懷疑。

**byte cursor 對這兩種一視同仁：log 還在長就是沒結束，跟文字讀起來像不像答案無關。**

## 我們認為的選擇準則

如果要寫進文件，我們會這樣說：

| 你的情況 | 建議 |
|---|---|
| agent 可以決定下一步 | **委派**。這是它唯一正確的用法 |
| 流程要 gate，但 agent 之間不需要互相答問，且 artifact 品質夠高 | **委派**。少一個 terminal、少一半的對帳，很划算 |
| 需要一個 agent 回答另一個 agent 的中途提問 | **直驅**（SKILL.md 的決策樹 Q3 已經這樣寫了） |
| 某個角色重入同一個 phase 時必須記得自己上一輪的理由 | **直驅** |
| 有「違反就前功盡棄」的硬約束，要在某個 agent 的 turn 結束後**立即**跑檢查 | **直驅**。委派模式下那個時點在 supervisor 的 turn 裡面，抓不準 |

## 兩個具體的產品建議

**F-1. `prompts.py::_delegate_block` 沒有提醒委派的代價。**
它把「寫 task 檔 → handoff → 判讀 → 回報」寫得很清楚，但沒有提到選了這條就
**同時放棄了 worker 的覆核、答問與記憶**。SKILL.md 的決策樹有講（Q2 記憶、Q3 答問），
`workflow-design.md` 卻是直接示範委派——一個照著 design doc 起步的人不會走到那個決策樹。
建議在 `workflow-design.md` 的架構圖旁加一段「什麼時候不要用委派」，並指回 SKILL.md 的決策樹。

**F-2. 如果 A2 補了，這張表會大幅改寫。**
把 settle 覆核放進 `run_agent_step` 本身之後，「覆核點」和「判定錯了能不能救」
兩格對委派模式就不再是 ❌ ——因為判定本身變準了，不需要事後補救。
那時委派模式對我們會重新變成可考慮的選項，剩下的只有「答問」與「記憶」兩格，
而那兩格是可以用 artifact 品質換的。

**這就是為什麼 A2 在我們清單上是「中優先序、高影響」：它不只是修一個 bug，
它決定了你們兩種模式之間的取捨長什麼樣子。**

---

# 附錄：這些是怎麼查的

全部對著 `/home/willy/code/cli-agent-orchestrator`（`56cbc2e`）的原始碼，
以及本機跑著的 `cao-server`（`GET /openapi.json`）核對過。行號以該 commit 為準。

**A1 的 C-c 行為已於 2026-08-24 實測**（`claude_code` / `developer`，turn 第 20 秒送 C-c），
結果與數據在 §A1 內。唯一未測的是 `deepseek` / `codex` 上 C-c 是否同樣導致 IDLE，已在該節標明。

其餘每一條都是靜態查證（原始碼 ＋ `openapi.json`），沒有推測。
