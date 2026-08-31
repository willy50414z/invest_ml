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
cao profile list                             # 八個角色都要在（六個 workflow 角色 + consultant + adjudicator）
```

## 跑一個 run

```bash
cd /home/willy/code/invest_ml
.venv/bin/python tools/orchestrator/graph.py --task "把六支 train script 接上凍結宇宙…"
.venv/bin/python tools/orchestrator/graph.py --task path/to/task.md     # 也吃檔案
.venv/bin/python tools/orchestrator/graph.py --task ... --no-code-review  # 跳過 code review
```

停在 `HUMAN_REQUIRED` 時，畫面會印出完整的 escalation payload 與 resume 指令：

```bash
.venv/bin/python tools/orchestrator/graph.py --run-id 20260822-140000 \
    --resume '{"next": "planning", "note": "宇宙我自己重凍了，digest 已更新"}'
```

`--resume` 的 `next` 只接受 `triage` / `planning` / `implementation` / `code_review` /
`done` / `failed`，其餘一律當 `failed`。

其他旗標：`--no-interactive`（把 worker 的提問變成硬失敗；**預設是開啟互動**，
見〈互動模式〉）、`--code-review`（強制開啟 code review）、`--no-adjudicator`
（codex 額度用完時關掉最後一格唯讀裁決）、`--no-gate-factcheck`（deterministic gate
payload 不附 advisory 查核）、`--keep-terminals`（CLI 旗標：`DONE` 後仍保留 terminal
供事後檢查；Studio 路徑若要保留 terminal，設 `WorkflowConfig.teardown_on_done=False`）。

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
  只是打開網頁不會生出六個 agent terminal；terminal 也只會在 run time 由
  `done` node 拆掉，不會在 `make_graph()` 裡做任何清理或建立動作。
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

## 誰跑在哪個 model 上

**codex 與 claude_code 是這條流程的雙大腦；deepseek 拿低門檻高勞動的活。**

| provider | 角色 | 為什麼 |
|---|---|---|
| `claude_code` | `code_supervisor`、`planner` | 大腦一。supervisor 在**每一個** worker 提問的關鍵路徑上，又負責 triage／adjudication |
| `codex` | `plan_reviewer`、`reviewer`、`developer`、`adjudicator` | 大腦二。**review 與裁決都是判斷不是勞動**；`adjudicator` 是唯讀答問階梯最後一格，不是 workflow role |
| `deepseek` | `arbiter`、`consultant` | arbiter 在這裡是因為 `arbiter.md` 自己的 Provider/Integration Boundary 一節就這樣寫，不是因為仲裁是勞動；consultant 才是唯一真正低門檻高勞動的角色——它的契約明文禁止判斷，工作就是搜尋＋引用 `file:line` |

這三個是**三個不同的額度池**（deepseek 是 Claude Code binary 打 DeepSeek 端點），
所以一個池用完只會卡住流程的一部分，不會讓整個 run 停掉。

設定在 [`config.py`](./config.py) 的 `PROVIDER_OVERRIDES`，**不是** `contract.py`——
那個檔是從 CAO repo 逐字複製的共用契約，改它就會變成兩份事實來源。
要換誰跑在哪，改 `PROVIDER_OVERRIDES` 一行就好，有測試釘住上游預設值沒被動到。

## 額度用完了會怎樣

**CAO 完全沒有 quota 概念**，而且 `claude_code`／`deepseek` 的狀態判定**沒有 ERROR 路徑**
（只分得出 PROCESSING／WAITING_USER_ANSWER／COMPLETED／IDLE）。所以額度用完時，
CLI 印出它的提示、回到 prompt，CAO 看到的是一個**健康的、已結束的** terminal。

沒有處理的話會發生兩件事，第二件比較嚴重：

1. 那一輪沒有控制檔也沒有 sentinel → 以「finished without a readable outcome」升級給人。
   **是真的，但指錯方向**：人會去查 prompt 或 agent，然後重跑——把剛用完的額度再燒一次。
2. **問答階梯裡根本沒有 outcome 可以少**：supervisor 回什麼，worker 就當答案用。
   一段 rate-limit 橫幅會被當成問題的答案交下去，**什麼都不會失敗**，worker 就照著它做。

[`limits.py`](./limits.py) 處理這兩件事：

- **一輪沒有 outcome 時**才檢查（有 outcome 就代表沒被卡），所以「agent 在討論 API rate limit」
  永遠不可能被誤判成「agent 被 rate limit」。命中就把升級原因改成額度，附上 CLI 印的重置時間。
- **答問階梯**上偵測到就當成「沒答出來」→ 往下試 consultant（deepseek，另一個額度池）
  → 若 consultant 拒答，再試 adjudicator（codex，判斷池）→ 還是不行才停給人。codex 額度用完時
  adjudicator 的 banner 也會被轉成 `NEEDS_HUMAN`，不會被當成裁決。
- **不自動重試、不睡等**：五小時的上限就是五小時的睡覺 graph。checkpointer 已經讓
  「等重置後 `--resume` 同一個 run」很便宜，所以誠實的做法是停下來講清楚等什麼。
  escalation payload 會直接寫：這是額度不是壞掉，重跑只會燒更多，另一條路是把角色換到別的 provider。

比對規則是打在會變的 CLI 文案上，所以刻意**失敗往安全的方向倒**：沒比中的額度上限一樣會升級
（只是原因比較模糊），比中了也只會讓流程更保守，**永遠不會讓一個 run 繼續下去**。

## Telegram 通知（`notify.py`）

一個 run 會停下來等人，但**沒有人會一直盯著 terminal**。這條通道就是為了讓「現在輪到人了」
這件事自己找上門，而不是等人回來發現流程已經停了兩小時。

**單向、只發不收**：沒有 bot polling、沒有 webhook、沒有任何從 Telegram 回寫流程的路徑。
要回答 agent 的問題或恢復流程，還是回到 terminal 跑 `--resume`。這是刻意的——
一條能改流程的手機通道，等於把生死線 gate 開了一個後門。

### 設定（憑證放這裡，不進 repo）

```jsonc
// ~/.config/invest_ml/telegram.json
{
  "bot_token": "123456789:AA...",   // BotFather 給的
  "chat_id":   "987654321",         // 你的 user id，或群組／頻道 id
  "enabled":   true,                // 總開關，預設 true
  "events":    ["run_start", "quota_blocked", "question_escalated",
                "human_required", "run_finished", "manual"],  // 選填，省略就是這組預設
  "timeout":   10.0
}
```

- 路徑可用 `INVEST_ML_TELEGRAM_CONFIG` 換掉；`TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID`
  可蓋過檔案內容（一次性的 shell 或 CI 用）。
- **沒設定就是整組 no-op**：不會 raise、不會影響流程、不會在 facts 留噪音。
  這是刻意的——沒有憑證的 checkout 行為要跟加這個功能之前一模一樣。
- 檢查與測試：

```bash
.venv/bin/python tools/orchestrator/notify.py check   # 只印狀態，不發訊息
.venv/bin/python tools/orchestrator/notify.py test    # 發一則測試訊息
```

### 什麼時候會響

| event | 觸發點 | 為什麼值得響 |
|---|---|---|
| `run_start` | `new_workflow()`——CLI 與 Studio 的**共同**入口 | 知道 run 真的起來了；同一個 run `--resume` 不會再響（以 run id 去重） |
| `quota_blocked` | `limits.detect_quota_block()` 在 worker 一輪或問答階梯任一階命中 | 這是唯一「人只能等」的失敗，該做的事跟其他升級不同 |
| `question_escalated` | supervisor → consultant → adjudicator **三階全部答不出來** | agent 還熱著的時候人就知道了，而不是等它已經回報保守 outcome 之後 |
| `human_required` | `escalate_node()`，**在 `interrupt()` 之前** | 主線：gate 擋下、迴圈上限、契約違反……訊息帶 reason／gate hits／`--resume` 指令 |
| `run_finished` | `_finish()`，DONE 或 FAILED | 帶 digest 路徑與變更檔案 |
| `manual` | 人在 shell 裡手動跑 `notify.py send` | 跟流程無關，純粹是這條管道的手動入口 |
| `node_enter` | 每進一個 node | **預設關閉**，要的話在 `events` 加上它 |

`node_enter` 預設關掉不是省事：一個 run 會走十幾個 node 而且會在其中幾個之間繞圈，
一輪響十幾次的頻道，人不會讀第十三則。**震動要有意義**，這條通道才有用。
關掉時 `_announced()` 直接回傳沒包裝的 node function，所以連一次被略過的呼叫都不會有。

去重是必要的而不是體貼：`escalate_node()` 呼叫 `interrupt()`，而 LangGraph 在 resume 時
**會從 node body 的開頭重跑**——沒有標記的話，每次 `--resume` 都會把剛處理完的升級再發一次。
標記寫在 run 目錄的 `.notified/` 裡（不是記憶體裡），因為 resume 是另一個 process。

### 掛在對的層：不碰 role prompt

這整條通道**完全在 orchestrator 端**：node 進入走 `_announced()` 包一層、升級走
`escalate_node()`、額度走 `limits.detect_quota_block()` 已有的命中點。**七個 role prompt 一個字都沒改**，
agent 也不知道有這件事——通知是流程對人講的話，不是 agent 的工作內容。

`notify.py` 仍然是**純 stdlib**（跟 `cao_state.py` 同一個理由：它要能在任何地方跑），
所以人在任何 shell、venv 之外也能直接發一則：

```bash
python tools/orchestrator/notify.py send --title '<一行>' --text '<細節>'
```

### 外圈（director）怎麼用：`telegram-notify` skill

graph.py 發的是「**run 停了**」；director 看過之後要發的是「**輪到你了**」。後者走
`.claude/skills/telegram-notify/`（何時該發、event 怎麼選、訊息要帶什麼、什麼時候**不要**發），
`director-loop` skill 在四種終止條件、額度交接、`FAILED`、驗收 commit 與收工各處都指向它。
兩層都用同一支 `notify.py`，所以憑證、去重與 no-op 行為完全一致。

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
                  BOTH      → 兩頂帽子依序 ┘        │               │
                                                    ├ APPROVED           → IMPLEMENTATION
                                                    ├ CHANGES_REQUESTED  → PLANNING（有上限）
                                                    ├ CONFLICT           → ARBITRATION
                                                    └ NEEDS_INFORMATION  → ADJUDICATION
* CODE_REVIEW 由 diff 決定是否開啟（見下）
```

`RECONCILE` 是**每一次**（含 resume）的 entry point。它只蒐集事實；
`NEEDS_DECISION`（terminal 還在 PROCESSING 或卡在舊問題上）一律 escalate，不猜。

## 十三個 node 各自在做什麼

上面那張圖畫的是 **state**（11 個），實際的 LangGraph 有 **13 個 node**。差額全部來自
兩件事，沒有一個是額外的流程步驟：

- **兩頂帽子共用一個 terminal，所以是依序不是平行。** `review_eng` 與 `review_ceo`
  都以 `Role.PLAN_REVIEWER` 發turn，而一個 role 只有一個 tmux pane。**真的平行跑會壞掉**：
  2026-08-27 的 `p6-20260827`（第一個 `nature=BOTH` 的 run）兩份 prompt 進同一個 pane
  `7cb68146`，兩個 turn 讀回**同樣的 223 字元**輸出，只有 `review.ceo.iter-0.json` 被寫出來，
  eng 那頂帽子的 outcome 是 `via: status`（畫面狀態，不是控制檔）——**一個從沒跑過的 turn
  被記成 `CHANGES_REQUESTED`**，接著 join 把兩個 `CHANGES_REQUESTED` 併成 `CONFLICT`，
  花掉一個 arbiter turn 去仲裁一個不存在的分歧（arbiter 自己的摘要寫「ENG 帽無產出」）。
  `_plan_reviewer_lock` 把兩者序列化。**代價是慢一輪，換到的是兩份真 review 而不是
  一份真的加一個幽靈。**
- **`PLAN_REVIEW` 一個 state 用三個 node 實作。** LangGraph 的扇出只能這樣表達：
  兩個 review node 同時跑，第三個 node 等它們都回來再收斂成一個 outcome。
- **收尾狀態各佔一個 node。** `escalate` / `done` / `failed` 都不呼叫 agent，
  只是把結果寫下來然後停。

真正會叫 agent、會花錢花時間的只有 **8 個**：

| node | 誰做 | 職責 | 出口 |
|---|---|---|---|
| `done` / `failed` | — | 寫 digest。terminal lifecycle 的觸發點在圖的終點：`Workflow._finish()` 寫完 digest 後呼叫 `_release_terminals()`，CLI 與 Studio 共用同一個觸發點；CLI `run()` 尾端不再額外 teardown，只負責串流 graph updates 與關閉 HTTP client。**`DONE` 會拆掉這個 run 的 terminal**（`CaoSession.teardown()`：先關自己擁有的，roster 空了才刪 tmux session）；`FAILED` 與 `HUMAN_REQUIRED` **刻意不拆**——前者的 pane 是證據，後者要 resume 且 reconcile 只能對活著的 terminal 回 `REUSED`。`--keep-terminals` 仍透過 `WorkflowConfig.teardown_on_done=False` 對 `DONE` 關掉 teardown；teardown 失敗只記 fact，不改 run 的終局狀態。 | → `__end__` |
| `reconcile` | — | 每次啟動與 resume 的入口。盤點七個 terminal 還在不在、是不是還是原來那個角色，不在的重建。**只蒐集事實，不做決定**。乾淨收場時會**清掉自己上一輪留下的 escalation**——不清會閂鎖（`route_after_reconcile` 先讀 `escalation.roles`，任何 `--resume` 都會被彈回 escalate；2026-08-26 p5b 實際踩到） | 有 `NEEDS_DECISION` → escalate；否則 → `triage` |
| `triage` | supervisor | 判 `SMALL/MEDIUM/LARGE` ＋ `TECHNICAL/BUSINESS/BOTH`。後者同時決定 planner 的技能軌**和**要跑幾份 review | SMALL → 直接 `implementation`；其餘 → `planning` |
| `planning` | planner | 寫 `plan.md` | `PLAN_READY` → `plan_review` |
| `review_eng` | plan_reviewer | 工程角度的 plan review | → `plan_review`（join） |
| `review_ceo` | plan_reviewer | 研究/商業角度的 plan review。`nature=BOTH` 時與 `review_eng` **同時**跑 | → `plan_review`（join） |
| `plan_review` | — | join node。把這一輪的一或兩份 review 收斂成 router 要的單一 outcome | APPROVED→實作／CHANGES_REQUESTED→重規劃／CONFLICT→仲裁／NEEDS_INFORMATION→裁示 |
| `arbitration` | arbiter | 兩份 review 互相矛盾時才會走到，裁定採哪一邊 | 回 `planning` 或 `implementation` |
| `adjudication` | supervisor | 「資訊不足／被擋住」的處理站。supervisor 回頭在 repo 裡找答案 | `RESOLVED_IN_REPO`／`NEEDS_REPLAN`／`NEEDS_HUMAN` |
| `implementation` | developer | 唯一會寫 repo 的角色（single writer）。**四層生死線 gate 跑在這個 node 裡面**，而且是 agent 回報後**無論成敗都跑**——一個被擋住的 developer 如果順手改了凍結宇宙，一樣要攔 | gate 命中 → escalate；否則看 diff 決定要不要 `code_review` |
| `code_review` | reviewer | 只在 diff 碰到觸發路徑時才開（或 `--code-review` 強制） | APPROVED → `done` |
| `escalate` | — | `interrupt()`，把 payload 交給人，等 `--resume` | 人指定的下一個 state |
| `done` / `failed` | — | 寫 digest 到 `notes/workflow-runs/`，結束 | END |

### router 不是 node

每個箭頭旁邊的判斷都在 `route_after_*` 這些**純函式**裡，它們不呼叫 agent、不做判斷，
只做一件事：拿 outcome 去查 `contract.py::TRANSITIONS` 表，再套上迴圈上限。

這就是「**Agent 決定內容，Workflow 決定流程**」那條線的實體位置。agent 說
`CHANGES_REQUESTED`，它**不能**說「所以回去重規劃」——那是 `TRANSITIONS` 決定的。
supervisor 只在表格裡那一格有兩個合法目標時才有提案權（`is_forkable`），而且提案
會被 `classify_proposal` 檢查是不是往保守方向走，不是就否決。

### 所以流程其實比看起來直

扣掉收尾，真正的分支只有兩處：**plan review 的四種 outcome**，以及 **gate 命中**。
其餘全是直線。這次 U3 的實跑走的就是最典型的一條：

```
reconcile → triage(MEDIUM) → planning → review_eng(CHANGES_REQUESTED)
          → planning → review_eng(APPROVED) → implementation → [gates 綠]
          → code_review(APPROVED) → done
```

## 一輪結束的判定：控制檔，不是 CAO 的狀態

**只有控制檔算成功。** `<run_dir>/<phase>.<role>[.label].json` 由 `cao_state.py` 寫入，
而那支 CLI 在寫之前就驗過角色、階段、outcome 是否在該角色的封閉詞彙表內。
agent 的自由文字永遠不算成功訊號。

而且它不只是**權威**，它是**主訊號**——這一輪能不能結束，不取決於 CAO 猜對沒有：

```
        ┌─ 控制檔出現且 outcome 合法 → 這一輪成功
輪詢 ───┤     └─ 再等 terminal settled，但最多 settle_grace（預設 60s），然後往下走
        └─ CAO 說 settled / ERROR / 404 / 逾時 → 才進入「為什麼沒有 outcome」的流程
```

**為什麼**：CAO 的狀態是對 tmux 畫面跑 regex。`claude_code` 與 `deepseek` **完全沒有
ERROR 路徑**（兩個檔案裡 `TerminalStatus.ERROR` 出現 0 次），`GET /terminals/{id}`
**從不檢查 tmux window 還在不在**，codex 的 ERROR 又被 `if not assistant_after_last_user`
閘住。漏判一次 settled，就會讓一輪**已經做完而且已經登記**的工作被判成失敗。

**為什麼還要寬限期**：agent 可能先跑 `cao_state.py` 回報，**然後才**補最後一個檔案或改文件。
控制檔一到就立刻跑 gate 的 `git diff`，會讀到一個做到一半的工作樹。所以等，但有上限——
狀態猜錯最多損失 60 秒，而不是整輪被判失敗。`facts.jsonl` 會記 `settled_by_control_file`，
那是「CAO 的狀態偵測到底漂移多少」的長期量測。

順帶：**回報之後才崩潰不算這一輪的失敗**（工作做完也登記了），控制檔仍然算數。

狀態偵測退居備位，只回答它實測擅長的三件事：`WAITING_USER_ANSWER`（有人在提問，
smoke test 實測 3 秒內偵測到）、還在 `PROCESSING`（分辨卡住／死了）、`ERROR`／404（死了）。

### 為什麼不用 CAO 的 supervisor tier

考慮過改成「讓 CAO supervisor 用 `handoff` 監控 subagent」來繞開狀態問題。**繞不開**：

- `handoff` → `POST /terminals/run-step` → `run_agent_step`，其 docstring 第 4 步就是
  **「Wait until COMPLETED (in-process status poll)」**。同一套偵測，只是移到看不見的地方，
  外面再多包一個 LLM turn。
- `handoff` 預設 **`teardown=True`**：每次結束就拆掉 worker terminal → agent 跨輪失憶。
  「planner 被退件後還記得自己上一版的理由」會消失。
- `handoff`／`assign`／`send_message` 是 **MCP 工具不是 HTTP**，外部編排器叫不動。
- 而且 `roles.md` 講得很直白：agent 一開始互相委派，「誰下一步做」就由 prompt 決定，
  **gate 就沒了**。

（agent 在**單一 phase 內部**用 handoff 協作沒有被禁止——被禁止的是 agent 決定 phase 轉換。）

## 生死線 gate（`gates.py`）

| 層 | 內容 | 強度 |
|---|---|---|
| **0 環境** | agent 的環境沒有 `REGISTRY_DB_URL` → 無法把結論記進 online-FDR 帳本。啟動時就檢查（含 repo 的 `.env`） | agent 繞不過 |
| **1 差異掃描** | 見下表，developer 每次回報後執行 | 事後攔截 |
| **2 測試** | `pytest -q`（`testpaths=["tests"]`，含 leakage 與 fail-closed 測試）必須綠 | 事後攔截 |
| **3 director 驗收** | 把每輪結束後原本靠人眼抓的確定性問題變成 gate：`AGENTS.md` 污染、測試數下降、未追蹤檔、文件未同步、trial 記帳 | 事後攔截 |

第 1 層的規則：

| 命中 | 判定 |
|---|---|
| `universe/*.json` | HUMAN_REQUIRED |
| `invest_ml/train/ledger.py` | HUMAN_REQUIRED |
| `invest_ml/**` 內 `def compute_outcomes\|compute_metrics\|build_return_pool\|matched_n_pvalue\|adjudicate_external_signal` | HUMAN_REQUIRED |
| `../invest_lab/` 工作區在 run 期間變動 | HUMAN_REQUIRED |
| `invest_ml/**` import `langgraph\|httpx\|cao_client\|cao_state\|reconcile` | **FAILED** |
| 觸及 `invest_ml/feature/`、`invest_ml/train/` 或 `tools/orchestrator/gates.py` | 自動開啟 CODE_REVIEW |

判定用 AST 不用 grep：docstring 裡提到 `compute_metrics` 不該觸發。
**誤報的代價高於漏報**——一個會亂叫的 gate 會被關掉，關掉之後它什麼都不保護。

> **第 1 層不是「這段訓練沒有洩漏」的證明。**沒有任何靜態規則能決定那件事。
> 真正的檢查是 runtime 的 `invest_ml.feature.leakage.leakage_audit` 加上人守的帳本；
> 第 1 層只是針對「代價不可逆」那幾種編輯的 lint。

第 3 層的規則：

| 命中 | 判定 |
|---|---|
| `AGENTS.md` 的這次 diff 引進 `cao-memory` 標記 | HUMAN_REQUIRED |
| `pytest` passed 數低於 run 開始時的基線，或輸出解析不到 passed 數 | HUMAN_REQUIRED |
| `git status --porcelain` 有未追蹤檔，且不在 `notes/workflow-runs/` | HUMAN_REQUIRED |
| 動到 `invest_ml/**` 但沒有任何 `docs/**` 變更 | HUMAN_REQUIRED |
| 動到 `invest_ml/train/**`、本輪明確執行過實驗、且 `runs/trials.jsonl` 行數沒有增加 | HUMAN_REQUIRED |

trial 記帳 gate 目前是預先裝好的濾網：現行 graph 不會傳 `experiment_ran=True` 或
`trials_baseline_count`，所以它在現在排隊的純程式碼 run 裡不會觸發；T2 第一輪必須確認
它接上真實實驗訊號後真的會擋漏記 trial 的情境。

`GateReport` 另有 `needs_independent_review` 旗標。它不改 routing、不 redirect，只寫進
`facts.jsonl`、digest，若同時有 gate hit 也會進 escalation payload。命中條件是：layer 1
碰到 `universe/*.json` 或 ledger、diff 動到 `tools/orchestrator/gates.py`、或新增
`assert_*` / `enforce_*` / `*_gate` 函式但 pytest passed 數沒有增加。

驗收時可以直接跑跟 graph 同一份 gate 程式：

```bash
.venv/bin/python -m tools.orchestrator.gates --base-ref <sha> [--test-baseline N]
```

`gates.py` 內部會把 `tools/orchestrator/` 加進 `sys.path`，原因跟 `studio.py` 一樣：
這個目錄的既有模組使用 sibling import，而 `python -m tools.orchestrator.gates` 只會自動
把 repo root 放進 import path。

CLI 的 exit code 契約：`0` = 乾淨、`1` = 有 gate hit、`2` = gate 無法執行（例如
`--base-ref` 不是任何 commit）。最後一項 fail closed——壞掉的基線不得回報成
「0 files changed; no gate hits」。

## 互動模式：worker 發問，supervisor 回答（預設開啟）

這是選這一層（而不是 CAO 自己的 workflow script tier）**唯一能拿到的能力**：
`step()` 是 blocking POST，永遠拿不到 `terminal_id`，所以 script tier 連 mid-turn 的提問
都看不到，更別說解掉。這裡是 `ask(on_question=...)` 一個普通 callback。

規則：

- **supervisor 自己沒有 handler**（`_turn` 對 `Role.SUPERVISOR` 一律傳 `None`）——
  它要是問自己問題就會卡死在自己的 terminal 上。
- **回答是序列化的**：`nature=BOTH` 時兩個 review 由 `_plan_reviewer_lock` **依序**跑（見下方「兩頂帽子共用一個 terminal」），兩邊都可能發問，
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
adjudicator 唯讀裁決：只能從 `file:line` 證據選可逆 workflow 方案
   ↓ 花 alpha／花錢／不可逆／證據不足 → NEEDS_HUMAN
worker 收到 NEEDS_HUMAN → 回報保守 outcome → ADJUDICATION → HUMAN_REQUIRED
```

**consultant 為什麼存在**：多數「repo 裡沒有」其實是「沒人認真找」。
**為什麼階梯有上限**（`max_consultations=10`、`max_rulings=3`）：階梯一直加下去，
等於讓「找人」變得更難——而 human escalation 存在的理由，正是擋住
「**無法回答的判斷題被一個很有自信的瞎掰回答掉**」。

consultant 的拒答契約寫死在 prompt 裡：**它回答「這是什麼」，不回答「我們該怎麼做」。**
要不要花 alpha、要不要相信某個結果、要不要重凍宇宙、兩個方案選哪個——一律回
`NEEDS_HUMAN`，再交給 adjudicator 判斷是不是有 repo 證據足以選一個可逆 workflow 方案。

adjudicator 的拒答契約更窄：花 alpha（含 `universe/*.json`、產 verdict、online-FDR）、
花錢或 `book()`、不可逆或難回復、以及證據不足，一律只回 `NEEDS_HUMAN`。它必須讓每一句
判斷帶 `file:line` 或 `檔案:行號`；引不出來就不得回答。`--no-adjudicator` 會把流程退回
「consultant 拒答後直接停人」。

這兩格的答案都是 **advice**：寫 `facts.jsonl`，永遠不進 `claims.jsonl`
（它們都不 file outcome，也不在 `contract.py` 的 outcome vocabulary 裡）。

### consultant / adjudicator 是系統裡唯二「真的」唯讀的角色

而且理由很精確：**它不需要跑 `cao_state.py`**（不回報 outcome，只回答），所以不需要 shell。
其他每個 workflow 角色都因為回報契約而必須有 `execute_bash`，有 shell 就能寫任何檔案。

**現行強制手段（deepseek）**：`TOOL_MAPPING["deepseek"] = TOOL_MAPPING["claude_code"]`，
而 deepseek **不在** `SOFT_ENFORCEMENT_PROVIDERS`，所以 `fs_read`+`fs_list` 會被翻成
`--disallowedTools Bash BashOutput KillShell Task Agent Monitor Edit Write NotebookEdit
WebFetch WebSearch` 交給 Claude Code binary 原生阻擋——連 subagent 逃逸路徑都堵掉
（CAO 的註解記錄那是實測抓到的）。這是 **CLI 權限層**。

**codex 唯讀路徑（adjudicator 現行使用；consultant 的備案）**：codex 自己的 OS 沙箱。
adjudicator 現行跑在 codex，並沿用同一個 `consultant_ro` profile；把 `CONSULTANT_PROVIDER`
改回 `"codex"` 也會讓 consultant 啟用這條路：

```
~/.aws/cli-agent-orchestrator/agent-store/consultant.md   codexProfile: consultant_ro
                                                          allowedTools: fs_read, fs_list
~/.aws/cli-agent-orchestrator/agent-store/adjudicator.md  codexProfile: consultant_ro
                                                          allowedTools: fs_read, fs_list
~/.codex/consultant_ro.config.toml                        sandbox_mode = "read-only"
```

兩個檔都在 repo 外面，所以 [`agents/`](./agents/) 留了可重建的副本與安裝步驟。

CAO 在 profile 有 `codexProfile` **且** allowedTools 不含 `"*"` 時，會用
`codex --profile consultant_ro` 啟動而不是 `codex --yolo`。

**那條路是實測過的，不是推論**（2026-08-22，本機）：session 顯示 `sandbox: read-only`；
讀 `invest_ml` 與 `../invest_lab` 都正常；要求它建檔時回
「無法建立，因為目前檔案系統沙盒是唯讀且不允許寫入」而且檔案確實沒出現。
它壓過了 `~/.codex/config.toml` 的全域 `sandbox_mode = "danger-full-access"`
與本 repo 的 `trust_level = "trusted"`。

（`codex sandbox` 這個子指令在本機跑不起來——`bwrap: loopback: Failed RTM_NEWADDR`，
Ubuntu 的 `kernel.apparmor_restrict_unprivileged_userns=1`。但 `codex exec` 走的是另一條路徑，
沙箱確實生效。要重驗就用 `codex exec --profile consultant_ro`，不要用 `codex sandbox`。）

### deterministic gate 的 advisory factcheck

`universe/*.json` 或 `invest_ml/train/ledger.py` 這類 deterministic gate **仍然無條件**
進 `HUMAN_REQUIRED`。差別只是 `escalate_node` 在 `interrupt()` 前會嘗試跑一次唯讀查核，
把結果附在 payload 的 `factcheck`：

```json
{
  "ran": true,
  "advisory": true,
  "gate_hits": ["..."],
  "changed": ["universe/x.json"],
  "diff_stat": "...",
  "verdict": "agent 原文",
  "not_run_reason": null
}
```

查核逾時、quota、agent 不存在或本機 diff 蒐集失敗時，`ran` 會是 `false` 並填
`not_run_reason`；**照樣 interrupt**。沒有任何 router 讀 `factcheck`，它永遠不是放行條件。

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
.venv/bin/python -m pytest tools/orchestrator/tests -q # 本工具（284 passed, 1 skipped）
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

## 還沒做的：外循環

現在跑一次 `graph.py` 只處理**一個**任務。要讓它一輪接一輪自己跑下去（把 `task.md`
清完，或持續做到找出可上線的 model），設計結論記在
[`outer-loop-design.md`](./outer-loop-design.md)——**尚未實作**。

一句話總結那份文件：外圈的第一職責是**記帳**，不是判斷方向。一個以「找出可上線的
model」為目標的自動迴圈就是一台 multiple testing 機器，所以「這一輪算不算一次
trial」必須由程式數，不能由 agent 感覺；而「可以上真實環境」的判定永遠不能由任何
agent 做——`gates.py` 第 0 層已經把那條路封死了。

**在那之前，外圈由人（director）跑**，而那個跑法已經寫下來了：
[`.claude/skills/director-loop/`](../../.claude/skills/director-loop/SKILL.md)。
它把「選任務 → 寫 brief → 跑一個 run → 自己驗收 → commit ＋ 同步文件 → 下一項」
這條迴圈，連同停止條件（只剩阻塞項／使用者才能做的決定／`FAILED`／額度用完）
與紅線寫成 skill。**它不是 driver 的替代品**——差別正是設計文件講的那件事：
人數 trial 會漏，程式不會。所以 P4（trial taxonomy）該做的還是要做。

## 已知邊界

- **上游 `cao_client.py` 已經走在前面**（2026-08-23）：CAO repo 那份新增了
  `StepFailed`／`StepCrashed`／`StepRanLong`／`StepHalted` 與 `/output/range`。
  `ask()` 的簽章沒變，我們這份仍然相容，所以沒有急迫性——但那幾個 `kind` 判別
  正是「crashed 還是 ran long」的結構化答案，做 Part 2（介面層失敗復原）時應該
  先把這個檔案重新同步，而不是自己再推導一次。

- 除了 consultant，沒有任何角色是真的唯讀——回報契約（`cao_state.py`）需要 shell，
  而有 shell 就能寫任何檔案。守 repo 的是差異掃描，不是工具清單。
  細節見 [`required-agent-changes.md`](./required-agent-changes.md)（本 repo 這側的環境事實）
  與 [`cao-upstream-requests.md`](./cao-upstream-requests.md)（要交給 CAO 開發者的建議清單）。
- 換掉 CAO 只需要改 `cao_client.py`：上層只認 agent handle 與 outcome，不認 URL。
