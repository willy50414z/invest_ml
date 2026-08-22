# tools/orchestrator — LangGraph × CAO 開發工作流

**這是開發工具，不是研究程式。** `invest_ml/` 裡的任何東西都不准 import 這裡
（`tests/test_dependency_boundary.py` 會擋）。

LangGraph 擁有**流程**（state、gate、迴圈上限、retry、escalation），
CAO 擁有**身分與權限**（agent profile、provider 啟動、tmux 生命週期）。
核心原則：**Agent 決定內容，Workflow 決定流程。**「請你完成後交給 reviewer」是祈求，不是控制。

規格書：`~/.claude/skills/cao-external-orchestration/`（`references/langgraph.md` 是同形的 worked example）。

## 安裝與前置

```bash
uv pip install --python .venv/bin/python "langgraph>=0.2" "langgraph-checkpoint-sqlite>=2.0" "httpx>=0.27"
cao-server                                   # 必須從 source tree 跑
curl -s localhost:9889/health
cao profile list                             # 七個角色都要在（六個 workflow 角色 + consultant）
```

## 跑一個 run

```bash
cd /home/willy/code/invest_ml
.venv/bin/python tools/orchestrator/graph.py --task "把六支 train script 接上凍結宇宙…"
.venv/bin/python tools/orchestrator/graph.py --task path/to/task.md     # 也吃檔案
```

停在 `HUMAN_REQUIRED` 時，畫面會印出完整的 escalation payload 與 resume 指令：

```bash
.venv/bin/python tools/orchestrator/graph.py --run-id 20260822-140000 \
    --resume '{"next": "planning", "note": "宇宙我自己重凍了，digest 已更新"}'
```

`--resume` 的 `next` 只接受 `triage` / `planning` / `implementation` / `code_review` /
`done` / `failed`，其餘一律當 `failed`。

其他旗標：`--no-interactive`（把 worker 的提問變成硬失敗；**預設是開啟互動**，
見〈互動模式〉）、`--code-review`（強制開啟 code review）。

## LangGraph Studio（web 介面）

```bash
cd /home/willy/code/invest_ml
.venv/bin/langgraph dev --allow-blocking          # http://127.0.0.1:2024，Studio 會自動開
```

設定在 repo 根目錄的 [`langgraph.json`](../../langgraph.json)，graph 工廠是
[`studio.py:make_graph`](./studio.py)。輸入用 `{"task": "..."}`；要完整的初始 state
可以用 `studio.initial_state("你的任務")` 產。

三件跟 CLI 不一樣、而且是刻意的：

- **回傳的是「未 compile」的 `StateGraph`。** Studio server 自己管持久化，
  再塞一個 checkpointer 進去會變成同一個 thread 有兩個互相不知道的 store。
- **建 graph 沒有任何副作用。** Studio 光是要畫節點圖就會建一次 graph，
  所以開 terminal 的動作全部移到 `reconcile` node（本來也該在那裡）。
  只是打開網頁不會生出六個 agent terminal。
- **`--allow-blocking` 是需要的。** `langgraph dev` 內建 blockbuster，
  任何同步檔案 I/O 都會直接讓 run 失敗，而讀控制檔（`<phase>.<role>.json`）
  本來就是同步的小讀取。真正**值得**搬離 event loop 的兩個地方已經用
  `asyncio.to_thread` 包好了：**跑 pytest 的 gate** 和**寫 digest** ——
  那兩個各要好幾十秒到幾分鐘，卡在 loop 上會讓平行的 review 分支一起停住。

每個 Studio thread 對應一個 run 目錄（`studio-<thread_id>`），所以在 UI 裡
resume 一條 thread 會落回同一份 `claims.jsonl` / `facts.jsonl`。

> 每一條 conditional edge 都有明確的 **path map**（從 `contract.TRANSITIONS` 推導）。
> 沒有 path map 的話 LangGraph 不知道分支會去哪，Studio 就只畫得出
> `reconcile → __end__` 一條線；有了之後是 15 個節點 44 條邊。附帶好處是
> router 回傳了沒宣告的節點會直接報錯，而且有測試把「表 → map → router」三者釘在一起。

## 流程

```
                         ┌── SMALL ───────────────┐
task                     │                        ↓
 │                       │                   IMPLEMENTATION ──► [gates] ──► CODE_REVIEW*──► DONE
 ▼                       │                        │                │
TRIAGE ──────────────────┤                 PLAN_DEVIATION      gate hit
 │  (size, nature)       │                 / BLOCKED / FAILED      │
 └── MEDIUM / LARGE      │                        ↓                ↓
          ↓              │                  ADJUDICATION ──► HUMAN_REQUIRED ──(resume)──►
      PLANNING ◄─────────┴──────────────────────┘                  ▲
          ↓                                                        │
     PLAN_REVIEW   TECHNICAL → 工程 review ┐                        │
     （fan-out）   BUSINESS  → 研究 review ┼─► aggregate ───────────┤
                  BOTH      → 兩個平行     ┘        │               │
                                                    ├ APPROVED           → IMPLEMENTATION
                                                    ├ CHANGES_REQUESTED  → PLANNING（有上限）
                                                    ├ CONFLICT           → ARBITRATION
                                                    └ NEEDS_INFORMATION  → ADJUDICATION
* CODE_REVIEW 由 diff 決定是否開啟（見下）
```

`RECONCILE` 是**每一次**（含 resume）的 entry point。它只蒐集事實；
`NEEDS_DECISION`（terminal 還在 PROCESSING 或卡在舊問題上）一律 escalate，不猜。

## 生死線 gate（`gates.py`）

| 層 | 內容 | 強度 |
|---|---|---|
| **0 環境** | agent 的環境沒有 `REGISTRY_DB_URL` → 無法把結論記進 online-FDR 帳本。啟動時就檢查（含 repo 的 `.env`） | agent 繞不過 |
| **1 差異掃描** | 見下表，developer 每次回報後執行 | 事後攔截 |
| **2 測試** | `pytest -q`（`testpaths=["tests"]`，含 leakage 與 fail-closed 測試）必須綠 | 事後攔截 |

第 1 層的規則：

| 命中 | 判定 |
|---|---|
| `universe/*.json` | HUMAN_REQUIRED |
| `invest_ml/train/ledger.py` | HUMAN_REQUIRED |
| `invest_ml/**` 內 `def compute_outcomes\|compute_metrics\|build_return_pool\|matched_n_pvalue\|adjudicate_external_signal` | HUMAN_REQUIRED |
| `../invest_lab/` 工作區在 run 期間變動 | HUMAN_REQUIRED |
| `invest_ml/**` import `langgraph\|httpx\|cao_client\|cao_state\|reconcile` | **FAILED** |
| 觸及 `invest_ml/feature/` 或 `invest_ml/train/` | 自動開啟 CODE_REVIEW |

判定用 AST 不用 grep：docstring 裡提到 `compute_metrics` 不該觸發。
**誤報的代價高於漏報**——一個會亂叫的 gate 會被關掉，關掉之後它什麼都不保護。

> **第 1 層不是「這段訓練沒有洩漏」的證明。**沒有任何靜態規則能決定那件事。
> 真正的檢查是 runtime 的 `invest_ml.feature.leakage.leakage_audit` 加上人守的帳本；
> 第 1 層只是針對「代價不可逆」那幾種編輯的 lint。

## 互動模式：worker 發問，supervisor 回答（預設開啟）

這是選這一層（而不是 CAO 自己的 workflow script tier）**唯一能拿到的能力**：
`step()` 是 blocking POST，永遠拿不到 `terminal_id`，所以 script tier 連 mid-turn 的提問
都看不到，更別說解掉。這裡是 `ask(on_question=...)` 一個普通 callback。

規則：

- **supervisor 自己沒有 handler**（`_turn` 對 `Role.SUPERVISOR` 一律傳 `None`）——
  它要是問自己問題就會卡死在自己的 terminal 上。
- **回答是序列化的**：`nature=BOTH` 時兩個 review 平行跑，兩邊都可能同時發問，
  而 supervisor 只有一個 terminal。沒有 lock 的話兩串按鍵會交錯進同一個 tmux pane，
  而且各自讀到對方的答案。lock 只擋「回答」，不擋 review 本身。
- **每回合最多 `max_questions=10` 次**。超過不是當機，是 agent 在告訴你這個任務沒講清楚：
  workflow 會替它記一個保守 outcome 往下走 ——

  | role | 超過上限時 | 走到 |
  |---|---|---|
  | planner / plan_reviewer | `NEEDS_INFORMATION` | ADJUDICATION（supervisor 先去 repo 找） |
  | developer | `IMPLEMENTATION_BLOCKED` | ADJUDICATION |
  | arbiter | `NEEDS_HUMAN_DECISION` | HUMAN_REQUIRED |
  | reviewer | （沒有對應的 outcome） | HUMAN_REQUIRED |

  reviewer 沒有對應項是刻意的：`APPROVED` / `CHANGES_REQUESTED` 都不表示「我判斷不了」，
  把提問洪水包裝成一份 review 是在說謊。

- **那個 outcome 是 workflow 說的，不是 agent 說的。**所以它只寫進 `facts.jsonl`
  （帶 `outcome_synthesised=true`），**不會**進 `claims.jsonl`。兩個通道分開的意義就在這裡：
  事後還分得出「agent 講了什麼」和「介面替它決定了什麼」。

### 問答階梯

```
worker 發問
   ↓
supervisor  翻 CLAUDE.md / docs / notes / task.md / 測試 / git log，引用 檔案:行號
   ↓ 答不出來 → NEEDS_HUMAN
consultant  唯讀顧問：讀實作本身、讀 ../invest_lab（裁判端）、git log -S、測試
   ↓ 還是答不出來，或這根本是「決策」 → NEEDS_HUMAN
worker 收到 NEEDS_HUMAN → 回報保守 outcome → ADJUDICATION → HUMAN_REQUIRED
```

**consultant 為什麼存在**：多數「repo 裡沒有」其實是「沒人認真找」。
**為什麼只有一階、而且有上限**（`max_consultations=10`）：階梯一直加下去，
等於讓「找人」變得更難——而 human escalation 存在的理由，正是擋住
「**無法回答的判斷題被一個很有自信的瞎掰回答掉**」。

consultant 的拒答契約寫死在 prompt 裡：**它回答「這是什麼」，不回答「我們該怎麼做」。**
要不要花 alpha、要不要相信某個結果、要不要重凍宇宙、兩個方案選哪個——一律回
`NEEDS_HUMAN`，escalation 路徑不會因為多了這一階而消失。

它的答案是 **advice**：寫 `facts.jsonl`，永遠不進 `claims.jsonl`（它從不 file outcome）。

### consultant 是系統裡唯一「真的」唯讀的角色

而且理由很精確：**它不需要跑 `cao_state.py`**（不回報 outcome，只回答），所以不需要 shell。
其他每個角色都因為回報契約而必須有 `execute_bash`，有 shell 就能寫任何檔案。

因此 codex 自己的沙箱對它是可用的：

```
~/.aws/cli-agent-orchestrator/agent-store/consultant.md   codexProfile: consultant_ro
                                                          allowedTools: fs_read, fs_list
~/.codex/consultant_ro.config.toml                        sandbox_mode = "read-only"
```

兩個檔都在 repo 外面，所以 [`agents/`](./agents/) 留了可重建的副本與安裝步驟。

CAO 在 profile 有 `codexProfile` **且** allowedTools 不含 `"*"` 時，會用
`codex --profile consultant_ro` 啟動而不是 `codex --yolo`。

**這是實測過的，不是推論**（2026-08-22，本機）：session 顯示 `sandbox: read-only`；
讀 `invest_ml` 與 `../invest_lab` 都正常；要求它建檔時回
「無法建立，因為目前檔案系統沙盒是唯讀且不允許寫入」而且檔案確實沒出現。
它壓過了 `~/.codex/config.toml` 的全域 `sandbox_mode = "danger-full-access"`
與本 repo 的 `trust_level = "trusted"`。

（`codex sandbox` 這個子指令在本機跑不起來——`bwrap: loopback: Failed RTM_NEWADDR`，
Ubuntu 的 `kernel.apparmor_restrict_unprivileged_userns=1`。但 `codex exec` 走的是另一條路徑，
沙箱確實生效。要重驗就用 `codex exec --profile consultant_ro`，不要用 `codex sandbox`。）

## Artifact 與紀錄

```
~/.aws/cli-agent-orchestrator/workflow-runs/<run-id>/     ← 工作區，不進版控
    task.md  plan.md  plan-review.md  arbitration.md  implementation.md  code-review.md
    prompts/<label>.md          每一輪實際送出的 prompt
    claims.jsonl                agent 說了什麼（cao_state.py 寫）
    facts.jsonl                 介面觀察到什麼（FactLog 寫）
    <phase>.<role>[.label].json 控制檔，權威來源
    checkpoint.sqlite           LangGraph checkpointer

notes/workflow-runs/<run-id>.md                           ← 進版控的摘要
```

claims 與 facts **一定分開兩個檔**；合在一起，事後就回答不了「到底是誰錯了」。
摘要裡最重要的一段是**被否決過的方案與理由**——少了它，重建的 planner 會很開心地
重新提出 reviewer 剛剛拒絕的東西。

## 測試

```bash
.venv/bin/python -m pytest -q                          # 研究套件（testpaths=["tests"]）
.venv/bin/python -m pytest tools/orchestrator/tests -q # 本工具（126 passed, 1 skipped）
.venv/bin/python tools/orchestrator/smoke_live.py      # 真 CAO 七步診斷
```

⚠️ **那個 skip 是有意義的**：`test_contract_matches_cao.py` 用 `pytest.importorskip`
把 `contract.PROVIDER` / `TerminalStatus` 釘在 CAO 本體上，但 `cli_agent_orchestrator`
在 invest_ml 的 venv 裡 import 不到，所以它在這裡永遠 skip。
**CAO 升版後要到 CAO checkout 內另跑一次**，否則 drift 是靜默的。

## live smoke 實測結果（2026-08-22，`claude_code`）

`smoke_live.py` 是**診斷腳本，不是 pass/fail**。這次實跑的結論：

| 步驟 | 結果 |
|---|---|
| spawn | ok |
| CAO 偵測到互動提問 | ok（`waiting_user_answer`，3 秒內） |
| **用純文字回答選單** | **有效** —— Claude Code 的 Ink 選單接受 `POST /terminals/{id}/input` 送的純文字，不需要方向鍵 |
| 該回合有沒有走完 | **沒有** —— 答完第一題後，agent 在幾秒內又問了第二題，腳本的第 6 步是線性的、不會再答一次，於是等到 180s timeout |
| 同一 terminal 的第二輪 | 因為還停在第二個提問上，CAO 以 409 拒絕派工 |

第 4、5 兩列就是 skill 記載的兩個陷阱在這台機器上重現：**`WAITING_USER_ANSWER` 是工作中狀態**、
以及**提問迴圈必須有上限**。兩者 `ask()` 都已經處理：`on_question=None` 時**立刻**
raise `AgentTimeout`（不會空轉到 `turn_timeout` 的 1800 秒），有 handler 時則以
`max_questions=5` 收斂，超過改丟 `TooManyQuestions`（呼叫端當成 `NEEDS_INFORMATION`）。

**這次實測直接決定了互動模式怎麼設計**（見上面〈互動模式〉一節）：文字回答有效 → `on_question`
回傳字串就夠，不需要送方向鍵；第二題來得那麼快 → `max_questions` 不是理論上的保險，
是一定會用到的東西。

## 已知邊界

- 除了 consultant，沒有任何角色是真的唯讀——回報契約（`cao_state.py`）需要 shell，
  而有 shell 就能寫任何檔案。守 repo 的是差異掃描，不是工具清單。
  細節見 [`required-agent-changes.md`](./required-agent-changes.md)。
- 換掉 CAO 只需要改 `cao_client.py`：上層只認 agent handle 與 outcome，不認 URL。
