---
name: director-loop
description: 以 director 身分把 task.md 的非阻塞待辦逐項交給 tools/orchestrator/graph.py（LangGraph×CAO）執行，驗收後 commit 並同步文件，遇到需要判斷的爭議就找常駐 codex 討論，碰到被 G0（或其他外部資料）阻塞的項目就停下來回報。使用者說「當 director 跑下去」「把 task.md 清到卡住為止」「逐項跑 langgraph」時使用。
---

# director-loop — 逐項驅動 inner graph，直到只剩阻塞項

## 你是誰

**你是 director，不是 developer。** 這條迴圈裡你不寫產品程式碼——程式碼由 inner graph
的 developer 寫。你做的是四件事，而且只有這四件：

1. **選任務**（從 `task.md` 待辦總表，跳過被阻塞的）
2. **寫 task brief**（缺口的形狀、邊界、DoD——brief 的品質直接決定 run 的品質）
3. **驗收**（自己跑測試、自己讀 diff、逐條核對 DoD——**不採信 agent 的自我回報**）
4. **記帳**（commit、`task.md`／`docs/` 同步、digest）

`HUMAN_REQUIRED` 停下來時，判斷權在你；但**有一類決定不是你的**（見〈三種結局〉(c)）。

> 你唯一會親手寫的檔案：`task.md`、`docs/**`、`notes/**`、task brief。
> 產品程式碼（`invest_ml/**`、`tools/**`）一律經由 inner graph。

## 分工原則：**Claude 是大腦，codex 是手**

**2026-08-30 使用者裁示。** 目標是**額度平衡**——不要出現「Claude 燒乾了、codex 還滿著」
這種狀況，因為那會讓整條迴圈停擺，而閒置的額度救不了它。

| | 誰做 | 內容 |
|---|---|---|
| **判斷** | **Claude（director）** | 選任務、寫 brief、裁決的採納與否、驗收的**結論**、commit 與記帳 |
| **執行** | **codex** | 寫程式、跑調查、查資料庫、大量掃檔、重複性的機械工作 |

### 具體怎麼做

- **能發 run 就不要自己動手。** 產品程式碼本來就該走 inner graph；
  但**調查類**的工作（掃全宇宙 feather、查 DB、統計分布、盤點缺檔）也一樣——
  那些是「手」的工作，丟給常駐 codex 或一個 run，不要用 director 自己的 tool call 硬做。
- **大量讀檔／grep 交給 codex。** director 需要的是結論與 `file:line`，
  不是把整個檔案讀進自己的 context。
- **保留給 Claude 的**：brief 的內容、裁決要不要採納、驗收判斷（尤其是變異測試的**設計**
  與「這個綠燈有沒有道理」的判斷）、以及所有 commit／`task.md`／`docs/` 的維護。

### 界線：**獨立驗證的職責不會因此轉移**

「盡量用 codex」**不是**「驗收也丟給 codex」。director 不採信 agent 自我回報這條沒有變。
可以委派的是驗證裡**機械的部分**（跑腳本、蒐集數字、產出對照表），
不能委派的是**判斷**（這個數字對不對、這道 gate 是不是假的、要不要 commit）。

實務上的分界：**「跑」可以外包，「信不信」不行。**

### 檢查額度平衡

`python3 ~/.claude/skills/account-switch/bin/quota.py status` 兩邊都看。
如果 Claude 這側吃緊而 codex 還有，就把手上還沒做的機械工作往 codex 推；
反過來也一樣。**別讓任何一邊獨自燒乾。**

## 迴圈的終止條件（先想清楚再開始）

這條迴圈**不是**跑到 `task.md` 清空，是跑到**只剩阻塞項**。停下來的四種理由：

| 停 | 情況 | 做什麼 |
|---|---|---|
| **正常收工** | 待辦總表裡剩下的每一項都阻塞於 G0／外部資料 | 寫總結報告，`cao shutdown`，回報使用者 |
| **使用者決定** | `HUMAN_REQUIRED` 屬於「花 alpha／花額度／不可逆」那一類 | 停，把選項與建議攤給使用者，**不要替他決定** |
| **run FAILED** | inner graph 判 `FAILED`（多半是生死線第 1 層 import 違規） | 停，讀 digest，回報是什麼被擋住 |
| **額度用完** | `limits.py` 把升級原因標成額度 | 停，**不要重跑**（重跑只是再燒一次）。回報重置時間，並**問使用者要交接還是等重置**——見下方〈額度用完＝交接決定〉 |

**絕對不要**為了讓迴圈繼續而降低 DoD、跳過測試、或把 `HUMAN_REQUIRED` 當成「換下一項做」。

### 停下來就要通知使用者（`telegram-notify`）

上面四種停法**都不是**你關掉 terminal 就結束的事——它們都在等人。使用者不會盯著這個視窗，
一個停住的迴圈跟一個還在跑的迴圈，在外面**長得一模一樣**。所以：**每一次停，都要用
`telegram-notify` skill 發一則通知。** 除了停，下面這幾種也要發：

| 情況 | `--event` | 內文一定要有 |
|---|---|---|
| 需要使用者裁示（花 alpha／花錢／不可逆） | `human_required` | 選項、**你的建議**、為什麼你不能代決 |
| 額度用完擋住流程 | `quota_blocked` | 哪個角色缺席、**重置時間**（抄自橫幅，不要推估）、交接還是等 |
| run `FAILED`、或卡住不動 | `run_finished` | run id、digest 路徑、被什麼擋住 |
| 一項待辦驗收通過並 commit | `manual` | commit sha、測試數字、下一項是什麼 |
| 收工 | `run_finished` | 做完幾項、停在哪一項、還需要什麼決定 |

**不要重複 graph 已經發過的。** `graph.py` 會在 run 起跑／額度命中／問答階梯用盡／
`escalate_node()`／run 結束時各自發一則——那些說的是「**run 停了**」。你要發的是**你看過
之後**的結論：「**輪到你了**，要決定的是這個」。你自己解得掉的（讀 repo 就有答案、或問常駐
codex 就能定案的）**不要發**；一天響五次的通道，第六次就沒人看了。

這是**單向**通道：發完不要等回覆，該停還是要停在 terminal 裡等使用者。憑證沒設定時
`notify.py` 是 no-op、exit 0——**不算錯誤，但要在回報裡註明「通知沒發出去」**，
否則使用者會以為他已經被通知過了。

## 開跑前的 preflight

```bash
cd /home/willy/code/invest_ml
curl -s -m 5 localhost:9889/health          # 不通 → 先跑 cao-server（必須從 source tree）
curl -s -m 5 localhost:2024/ok              # 不通 → 先起 langgraph dev（背景）：
                                            #   .venv/bin/langgraph dev --allow-blocking --no-reload
                                            #   （2026-08-28 裁示：run 一律透過 Studio 觸發，這是 preflight 必備）
                                            #   --allow-blocking 是必需的：圖是同步設計（os.mkdir/tmux/subprocess），
                                            #   不帶的話 run 會在 triage 被 BlockingError 打死
                                            #   --no-reload 也是必需的：watchfiles 會每 ~10s 重載（12 changes
                                            #   detected 迴圈），把 in-process terminal map 清掉 → 跑到一半
                                            #   冒 "planner has no terminal" 假 escalation（graph.py:1211-1219）
cao profile list                            # 七個角色都要在
git status --short                          # 必須乾淨；髒的話先問使用者
.venv/bin/python -m pytest -q 2>&1 | tail -3   # 記下基線數字，brief 的 DoD 要引用它

# 額度：兩邊都要看，並記下「還剩幾個帳號」——它決定這一趟能跑幾輪
python3 ~/.claude/skills/account-switch/bin/quota.py status
python3 ~/.claude/skills/account-switch/bin/quota.py live --json   # 見下方警告

# 孤兒 session：開跑前先清乾淨，否則會跟本趟自己開的混在一起分不出來
tmux list-sessions | grep cao-invest-ml-studio- || echo "無殘留"
free -h | sed -n 2p                         # 記下基線；每個 session 約 8-9 個 agent 行程

# 通知通道：確認發得出去（只印狀態，不發訊息）
python3 tools/orchestrator/notify.py check   # configured: False → 不擋開跑，但整趟的通知都會是 no-op，
                                             #   要在開跑回報裡先講一句，別讓使用者以為他會收到
```

> **`quota.py status` 的「現在用」不是權威。** 它是帳本的信念；真正的 live 帳號只有
> `quota.py live --json` 的 `name` 能回答，兩者會不一致。2026-08-31 實踩：帳本說
> `codex-netflix`，實際 live 是 `codex-willy50414z`，於是把封鎖記到無辜的帳號上，
> 接著開的 terminal 一啟動就是 `5h 0% left`。**`handle-terminal <profile>` 的 profile
> 一律取自 `live --json`，不要取自 `status` 的「現在用」。**

同時確認**阻塞源現在的狀態**（現在是 G0 的 broker 回補）：進度、ETA、錯誤性質。
這決定哪些項目要跳過，也是最後回報給使用者的內容之一。

## 一輪的流程

### 1. 選任務

讀 `task.md` 的〈待辦總表〉。取**第一個**滿足這兩條的項目：

- 狀態不是 ✅
- 「阻塞於」欄位是 `—`，或所指的前置項**這一趟已經完成**

`阻塞於` 寫著 G0／FinMind／外部資料的 → 跳過，記進最後的報告。
`⏸️ 刻意不排程` 的 → **永遠跳過**，那是裁示過的，不是待辦。

### 2. 寫 task brief

寫到 scratchpad（不進版控）：`<scratchpad>/brief-<slug>.md`。
格式與必備條款見 [`references/task-brief.md`](./references/task-brief.md)。

**brief 是這條迴圈裡你唯一能施力的地方。** inner graph 的 planner／developer 看不到
你腦袋裡的脈絡，只看得到這份檔案。三件事每次都要寫進去，漏一件就會被 agent 用
「合理但錯誤」的方式補完：

- **缺口的實際形狀**（帶 `file:line`，講清楚現在的行為錯在哪、為什麼危險）
- **邊界**（不得碰什麼；違反就是失敗）
- **DoD**（可機器驗證；含 pytest 基線數字與 docs 同步）

### 3. 跑 run

run-id 慣例：`<項目代號小寫><序>-<YYYYMMDD>`，例如 `p1-20260826`。同一天重跑加尾碼 `b`/`c`。

**2026-08-28 起，run 一律透過 Studio 觸發**（使用者裁示：要在網頁上即時看到執行進度與
context）。CLI（`graph.py --run-id ...`）是 Studio 之前的舊路徑，不再使用——CLI 的
checkpointer 與 Studio 的 store 分離，兩邊的 thread 互不相見，混用只會製造
「網頁上看不到進度」的困惑。

```bash
.venv/bin/python - <<'PYEOF'
import asyncio, sys
sys.path.insert(0, "tools/orchestrator")
from langgraph_sdk import get_client
from studio import initial_state

async def main():
    c = get_client(url="http://127.0.0.1:2024")
    state = initial_state(open("<scratchpad>/brief-p1.md").read())
    state["run_id"] = "p1-20260828"          # 沿用 <代號>-<日期> 慣例
    thread = await c.threads.create()
    run = await c.runs.create(
        thread_id=thread["thread_id"],
        assistant_id="invest_ml_dev_workflow",
        input=state,
        config={"configurable": {"run_id": "p1-20260828"}},  # studio.py 用它建 run 目錄
    )
    print("thread:", thread["thread_id"], "run:", run["run_id"])
    await c.runs.join(thread["thread_id"], run["run_id"])
    st = await c.threads.get_state(thread["thread_id"])
    print("next:", st["next"], "status:", st["tasks"])

asyncio.run(main())
PYEOF
```

用 **`run_in_background: true`** 跑這段，`runs.join` 等 run 結束後 harness 會叫醒你——
**不要用 sleep 輪詢**。中途看進度：Studio 網頁（`http://127.0.0.1:2024` 的 thread 視圖）
或 tmux 六窗格；要盯節點流就短 poll `c.threads.get_state(thread_id)`。

code review 開關與 CLI 時代相同：碰 `invest_ml/feature|train` 會自動開
（`code_review_on_research_diff` 預設 True），不需要也沒必要傳 `enable_code_review`。

**啟動後把角色對照表印給使用者**（`graph.py` 目前不印，這是 director 補的）。
Studio 路徑的 tmux session 叫 **`cao-invest-ml-studio-<thread 前 32 字元>`**（不是 CLI 時代的
`cao-invest-ml-<run-id>`）；同一天多個失敗嘗試會各留一個，用
`tmux list-sessions | grep studio` 認最新那一個：

```bash
tmux list-windows -t "cao-invest-ml-studio-<thread 前 32 字元>" -F '#{window_index}  #{window_name}'
```

七個視窗的順序是固定的：`0 code_supervisor`／`1 planner`／`2 plan_reviewer`／`3 arbiter`／
`4 developer`／`5 reviewer`／`6 consultant`（窗名帶隨機尾碼，認前綴）。使用者要即時看某個角色就
`tmux attach -t <該 session>` 再 `Ctrl-b <視窗號>`；
只想看一眼不進去就 `tmux capture-pane -p -t <該 session>:4 | tail -20`。

**失敗的 submit 會留孤兒 session**：submit 後伺服器掛掉、或 run 在 triage 前就被打死
（如 BlockingError）時，graph 永遠走不到 `DONE` → P7 的 teardown 不會跑 →
`cao-invest-ml-studio-*` session 連同七個 terminal 留在 cao-server 與 tmux 裡。
run 收工時要 `cao session list` 檢查，把殘留的用 `cao shutdown --session <name>` 清掉
（只清本趟自己開的，別碰別人的）。

### Studio UI（`langgraph dev`）與本迴圈的關係

**2026-08-28 裁示：director-loop 的 run 一律透過 Studio 觸發**（SDK submit，見「3. 跑 run」），
Studio 就是本迴圈的執行入口：

- `.venv/bin/langgraph dev`（port 2024）是 preflight 必備。它與 cao-server 無依賴，
  但**觸發 run 前兩者都要在**：Studio 跑圖、cao 開六個 agent terminal。
  **用 `run_in_background: true` 起它**（stdout 重導到檔案）：直接掛在互動終端／SSH PTY
  上跑，PTY 不排水時 log 寫入會塞滿 buffer、整個伺服器卡在 tty write，`/ok` 都不回應
  （2026-08-28 實踩，run 建立時把伺服器打死）。
- 網頁 `http://127.0.0.1:2024` 即時顯示節點進度、state、context——這是換到 Studio 的目的。
  同一 thread 也可以從網頁的 interrupt 編輯框 resume（與 SDK 的 `runs.create(...,
  command={"resume": decision})` 等價，同一個 store、同一份 decision JSON；**不是**
  `update_state`，見「4.(b) resume」的 2026-08-29 修正）。
- CLI（`graph.py --run-id`）不再使用：它的 checkpointer 與 Studio store 分離，
  CLI 的 thread 在網頁上永遠看不到。
- **同一 repo 不可並行兩個 run**（CLI 或 Studio 都算）：reconcile 開的 terminal 與
  工作樹會互相汙染。一 run 未完不開下一 run。

### 4. 三種結局

#### (a) `DONE` → 你自己驗收，不採信回報

```bash
git status --short                     # 只該有預期中的檔案
git diff --stat
.venv/bin/python -m pytest -q 2>&1 | tail -3
```

逐條核對 brief 的 DoD。**特別檢查**（這幾條都被實際踩過）：

- **`AGENTS.md` 有沒有被塞進 CAO memory 區塊** —— 反覆發生。有就 `git checkout -- AGENTS.md`。
- 測試數字**只增不減**；減少代表有測試被刪或被 skip 掉。
- docs 有沒有真的同步（改程式碼 → 對應 `docs/`；新未解問題 → `docs/07`＋`docs/README` TODO；
  **已解決的直接移除、不留存**）。
- 新測試是不是**真的會失敗**——看它有沒有釘住行為，還是只是 `assert True` 等級的裝飾。
- **如果這一輪做的是「加一道 gate」，去看那道 gate 的判準輸入是怎麼來的。**
  P5 踩過：`coverage_table()` 的 `ok` 從寫死的 `True` 改成真的評估器了，但五個 daily 來源
  裡有三個的判準欄位 `missing_bars_in_span` **在上游被寫死成 0**——gate 換了一層皮，
  結構上依然不可能 fail。code review 不但沒抓到，還在 Residual Risk 裡把它描述成
  「能抓長期 NaN」。**便宜的驗法**：拿真實輸出，找一個「應該要有問題」的 row，
  看它的判準欄位是不是常數；或直接問「什麼樣的輸入會讓這道 gate 判 fail？」，
  答不出具體輸入就是假 gate。

驗收過了才 commit（**直接 commit 到 `main`，不開 feature branch，不 auto-push**），
然後更新 `task.md`（劃掉該項、補一句話結論＋commit sha＋測試數字），
並發一則 `manual` 通知（commit sha、測試數字、下一項要做什麼）——這是「重要進度」那一類，
讓使用者不必回來翻 log 也知道迴圈推進到哪裡。

驗收沒過怎麼辦，**取決於這個 run 現在停在哪裡**——這一點踩過坑：

- run **停在 `HUMAN_REQUIRED`**（graph 卡在 `interrupt()`）→ SDK `command={"resume":
  decision}` 回 `implementation`（見下 (b) 的 resume 範例），`note` 寫清楚差在哪。
- run **已經走到 `DONE`** → **resume 對它無效**。resume 只吃 escalation 的決定
  （`graph.py:1282`：「JSON decision for a HUMAN_REQUIRED interrupt」），checkpoint 裡沒有
  待決的 `interrupt()` 時，`Command(resume=...)` 會**什麼都不做、靜默 exit 0**——
  看起來像成功，實際上一個 node 都沒跑。這種情況要**開新 run**（`<代號>b-<日期>`），
  brief 只寫要補的那幾條，並在開頭明講「前一輪已 commit `<sha>`，不要重做」。

已經 `DONE` 但驗收沒過的那一輪要不要先 commit？**看它有沒有讓 main 變好。**
只要測試綠、且缺口是「還不夠嚴」而不是「比原本更糟」，就 commit 並在 message 裡
**逐條寫出你發現但還沒補的東西**，然後開修正輪；把已知缺口寫進 commit message，
比讓它躺在未追蹤的工作區裡安全。反之若它讓既有行為退步，不要 commit。

#### (b) `HUMAN_REQUIRED` → 先分類，再決定要不要找人

log 尾巴會印完整 escalation payload 與 resume 指令。分三類：

| 類 | 樣子 | 處置 |
|---|---|---|
| **(a) 我知道答案** | 資訊不足、agent 沒找到 repo 裡本來就有的事實、路徑選擇有明確前例 | 直接 `--resume`，`note` 寫清楚裁示與理由 |
| **(b) 需要討論** | 設計取捨、兩個方案都說得通、agent 提的反對意見我判斷不了 | 開／複用**常駐 codex** 討論（見下），得到結論後 `--resume` |
| **(c) 使用者的決定** | 花 alpha、花額度、任何不可逆的事、**任何額度導致的角色缺席** | **停**。攤選項＋建議給使用者，不要替他決定，並發一則 `human_required` 通知（見〈停下來就要通知使用者〉） |

> **常設指示（2026-08-26，使用者）：「所有裁決都問 codex」。**
> 所以預設路徑是 **(b)**——遇到要裁決的事（gate 命中、設計取捨、語義變更），
> **先問常駐 codex，拿到帶 `file:line` 的判斷後由 director 回檔案驗證再執行**，
> 不是每一項都停下來問使用者。仍然要停給使用者的只剩「花 alpha／花錢／不可逆」那一類，
> 以及 codex 自己說「這需要人決定」的時候。
> **codex 的判斷不是免驗證的**——它報的問題大多成立但嚴重程度常抓不準，驗證仍是 director 的職責。

resume（SDK，對應 CLI 時代的 `--resume`）：

**2026-08-29 修正（T1 run 實踩）**：`escalate_node`（`graph.py:924-964`）用的是 LangGraph
原生 `interrupt()`。`threads.update_state(values=decision, as_node=...)` 只是把值寫進
state，**不會被 `interrupt()` 消費**——用它 resume 會讓 graph 從 checkpoint 重新進
`escalate_node`、`interrupt()` 帶著同一份 payload 再暫停一次（看起來像沒生效，其實是
從沒被正確 resume 過）。正確做法是 `runs.create` 帶 `command={"resume": decision}`：

```python
st = await c.threads.get_state(thread_id)          # st["next"] = 停住的節點（僅供確認）
decision = {"next": "implementation", "note": "裁示：… 理由：…"}
run = await c.runs.create(
    thread_id,
    "invest_ml_dev_workflow",
    command={"resume": decision},
    config={"configurable": {"run_id": "<原 run_id>"}},
)
await c.runs.join(thread_id, run["run_id"])
```

**每次 resume 之後，立刻清掉上一個 session。** 這是 P15 未修之前的固定動作，不是收工才做：
每次 `runs.create(command={"resume": ...})` 都會**新開一個 `cao-invest-ml-studio-*` session**
（各 8-9 個 terminal），而 teardown 只拆最後一個。2026-08-31 `r1a-20260830` 因 review 反覆
迭代 resume 了六次，留下五個孤兒／44 個 tmux 視窗／51 個 codex ＋ 31 個 claude 行程，
把 15Gi 記憶體吃到只剩 2.0Gi——**那會拖垮同時還在跑的 run**，不是單純佔位。

```bash
# 等新 session 起來（約 60-90 秒的 reconcile）再清掉舊的，只清本趟自己開的
NEW=$(tmux list-sessions -F '#{session_name}' | grep '^cao-invest-ml-studio-' | grep -v "$OLD" | head -1)
[ -n "$NEW" ] && cao shutdown --session "$OLD"
```

`next` 只吃 `triage`／`planning`／`implementation`／`code_review`／`done`／`failed`，
其餘一律當 `failed`——**別打錯字**。resume 的形狀以實際 interrupt payload 為準
（Studio 網頁的 interrupt 編輯框用同一份 decision JSON，網頁操作與 SDK 是同一 thread，
網頁那邊走的是同一個 `command={"resume": ...}` 機制，不是 `update_state`）。

### 額度用完＝**交接決定**，那是使用者的，不是你的

**2026-08-30 使用者裁示。** 觸發條件：escalation 的 reason 以
`provider quota/rate limit:` 開頭（`limits.py:70`），或任何**因額度而缺席的角色**。

**先做分類，再談交接。** 分類走 account-switch 的 SOP，**不要用眼睛讀 banner**：

```bash
Q=~/.claude/skills/account-switch/bin/quota.py
COND="$HOME/.hasna/accounts/last-terminal-condition.json"
LIVE=$(python3 $Q live --json | python3 -c "import json,sys; print(json.load(sys.stdin)['name'])")
tmux capture-pane -p -e -t <session>:<window> | tail -40 > /tmp/term.txt   # 原始輸出即可
python3 $Q handle-terminal --file /tmp/term.txt --dry-run "$LIVE" > "$COND"
```

`quota.py` 自 2026-08-31 起會自行剝除 ANSI／OSC 逃逸序列，**原始 tmux capture 或
CAO terminal log 可以直接餵**，不需要先用 sed 清理（在那之前 raw 輸入一律回
`quota_without_safe_reset_time`，會把人推上 SOP 明文禁止的人工路徑）。
`reset_time` 只能來自 condition file；`--at` 手打會被 hook 擋下，而且擋得對。

**如果還有其他帳號可用，切帳號不等於交接**——角色沒有缺席，迴圈可以繼續。
只有在**所有帳號都被擋**、該角色真的無人執行時，才是下面這個必須問使用者的岔路。

#### 還有帳號可用時：**在那個 agent 的 tmux window 裡就地救活，不要用 LangGraph resume**

**2026-09-03 使用者裁示。** 額度打死某個 agent 時，正確處置是**就地**：

1. `tmux list-windows -t <session>` 認出是哪個角色的 window（`0 code_supervisor`／`1 planner`／
   `2 plan_reviewer`／`3 arbiter`／`4 developer`／`5 reviewer`／`6 consultant`／`7 adjudicator`）
2. 照上面的 SOP 用 `handle-terminal` 判讀並記帳，切到可用帳號
3. **在那個 window 內重啟 agent**
4. 送 `continue`

agent 會把被打斷的那一步做完、吐出 outcome，**graph 自己就往下走了**——不需要
`runs.create(command={"resume": ...})`。

**為什麼不要用 resume（根因已從程式碼查證）**：

- `Command(resume=...)` 在**全新 process** 裡從中斷的 node 內部重啟，那個 `Workflow`
  的 terminal map 是空的，所以 graph 特意把 `ESCALATE → RECONCILE` 連起來
  （`graph.py:1512`，註解就寫在那裡），否則直接跳 `planning` 會噴
  "planner has no terminal"。
- reconcile **本來應該重用**還活著的 terminal（`_maybe_teardown` 特意不在 interrupt 時拆，
  理由是「Rebuilding one costs its conversational memory」）。
- **但實際上每次都重開**，根因在 `tools/orchestrator/studio.py:44-47`：
  ```python
  thread = configurable.get("run_id") or configurable.get("thread_id")
  return f"studio-{str(thread)[:24]}"
  ```
  docstring 說「One run directory per Studio thread……resuming a thread lands in the
  **same** run directory」，但 **`run_id` 排在 `thread_id` 前面**，而 LangGraph 每次
  `runs.create` 都會往 `configurable` 塞一個**新的** `run_id`（連你自己傳的
  `configurable.run_id` 也會被蓋掉）。run_dir 換名 → `session_name =
  f"cao-invest-ml-{run_id}"`（`config.py:298`）換名 → reconcile 拿到空 roster → 全部重生。

於是一次 resume 的代價是**三件事同時發生**：

1. 全部 8-9 個 agent 的**對話記憶歸零**（只剩磁碟上的 artifact 可讀）
2. 新開 8-9 個 terminal，舊的變孤兒（P15 的記憶體黑洞）
3. `plan.md`／`plan-review.md`／`arbitration.md` 落在舊 run dir，agent 得自己跨目錄搬（P18）

**就地救活完全避開這三件事**，因為 terminal 沒死、session 沒換、run_dir 沒變。

實例（`mvpl-20260903`）：planner 寫完 801 行 `plan.md` 後被 session limit 打斷，
沒能吐出 outcome。走 resume 的代價是 planner 得重讀自己的 plan 才知道昨天想過什麼，
還多燒掉一輪 `plan_iter`（上限 3，用掉就 escalate）。**就地送 `continue` 就沒有這些成本。**

停下來，把兩個選項攤給使用者，**不要替他選**：

1. **交接給 director**——由你代行那個角色該做的事（例如 reviewer 掛了就由你做驗證），
   然後照常 commit。
2. **等額度重置**——回報確切重置時間（從 CLI 橫幅抄，**不要推估**），暫停這一項。

攤完選項**就發 `quota_blocked` 通知**：哪個角色缺席、重置時間、兩個選項與你的建議。
這種停法最需要通知——使用者不知道你在等他，就會以為迴圈還在跑，可能一等好幾個小時。

#### 為什麼這條要單獨寫

踩過四輪：`t1c`（planner 掛）／`t1d`（developer＋**reviewer** 掛）／`t1e`／`t1f`。
director 每次都把它歸成「(a) 我知道答案」然後自己接手驗證並 commit。

**最嚴重的是 reviewer 被額度打死那次**：director 用自己的變異測試「代行」了 code review。
那不是驗收，是**未經同意的交接**——而且 code review 連續四輪沒跑完之後，
這條防線實質上已經斷了，`t1f` 交付一半（產生端與測試全缺）卻沒被任何內建機制擋下，
就是後果。

**判準**：一個角色因為額度而沒有執行，它的職責就**不會自動落到 director 頭上**。
要不要落，是使用者的決定。director 可以建議，但不能自己決定。

#### 仍然可以自己做的

- 讀狀態、讀 diff、跑測試——**診斷**不需要授權。
- 把已知殘留寫進 commit message 與 `docs/07`。
- 但**「代行某個因額度缺席的角色、然後 commit」需要先問。**

#### (c) `FAILED` → 停，讀 digest，回報

digest 在 `notes/workflow-runs/<run-id>.md`。裡面最有價值的是**被否決過的方案與理由**；
重跑前一定要讀，否則重建的 planner 會很開心地重新提出剛被拒絕的東西。

讀完 digest、確認是什麼被擋住之後，發一則 `run_finished` 通知：run id、被什麼擋住、
digest 路徑、你判斷要不要重跑。**先讀再發**——只寫「跑掛了」的通知等於沒發。

### 5. 下一項

回到步驟 1。**每一項獨立一個 run**——不要把兩個待辦塞進同一個 brief，
那會讓 gate 與 code review 對不上該擋的東西。

## 常駐 codex：討論用，一趟只開一次

**一整趟迴圈共用同一個 session**，不要每次爭議都重開（重開＝重新載入脈絡＝浪費額度與時間）。

```bash
cao launch --agents plan_reviewer --provider codex \
    --session-name cao-invest-ml-director-<YYYYMMDD> \
    --working-directory /home/willy/code/invest_ml \
    --headless --async --auto-approve "<第一個問題的 brief>"
```

後續追問與讀回覆的做法見 [`references/codex-consult.md`](./references/codex-consult.md)。

三條規矩：

1. **codex 說的話一律回檔案驗證**，不照抄。實測經驗：它報的問題大多成立，但**嚴重程度
   常常抓不準**——有一次它說「只上傳兩個 JSON」，實際是 `shutil.copy2` 對目錄直接
   `IsADirectoryError`，根本上傳不了。驗證是 director 的職責，不是禮貌。
2. **問題要能被證偽**。把已經裁決過的事情明寫「這條已定案，不要重新討論」，
   否則它會很認真地把你昨天的結論再吵一遍。
3. **結論要落地**：寫進 `notes/reviews/<date>-<topic>.md` 或該 run 的 digest。
   只存在於 tmux pane 裡的結論，下一個 context window 就沒了。

收工時 `cao shutdown --session <session-name>`。

## 紀錄紀律：讓 md 不要無限長大

四個地方各有各的職責，**不要重複**：

| 檔 | 放什麼 | 大小怎麼控 |
|---|---|---|
| `task.md` | 待辦總表 ＋ **最近 5 筆**完成項的結果摘要 | 第 6 筆起把結果段刪掉，總表那一行留 commit sha ＋ digest 連結 |
| `notes/workflow-runs/<run-id>.md` | graph.py 自動寫的 digest（進版控） | 不用管，一 run 一檔 |
| commit message | **為什麼這樣改、否決了什麼、殘留什麼** | 天然不會膨脹 |
| `docs/07` | 未解問題（唯一權威） | **已解決直接移除**，歷史見 git log |

判準是：**同一件事只寫在資訊密度最高的那個地方。** 詳細理由寫 commit message
（它天生綁在 diff 上，且永遠不需要清理）；`task.md` 只回答「現在該做什麼、上一批做完了什麼」。

## 收工

1. `cao shutdown --session <director codex session>`
2. `tmux list-sessions` 檢查 inner graph 留下的 terminal —— **`graph.py` 目前不會拆**
   （那正是 P7 要修的），沒人拆就會一直留著。手動 `cao shutdown` 掉。
3. 寫總結報告給使用者：做完哪幾項（各自 commit sha ＋ 測試數字）、
   停在哪一項／為什麼、剩下的阻塞項與阻塞源現況、**需要使用者決定的事**。
4. 用 `telegram-notify` 發一則 `run_finished`：總結報告的**濃縮版**——做完幾項、
   停在哪、有沒有等他決定的事。收工這則不能省：迴圈結束而使用者不知道，
   等於整趟的產出躺在那裡沒人接手。

## 紅線（違反就是這趟迴圈失敗）

- **不得**產生 verdict、呼叫 `adjudicate_*`／`book()`、動 online-FDR 帳本。
- **不得**碰 `universe/*.json`。
- `invest_ml/train/ledger.py` **可以改，但一定會命中生死線第 1 層**——那道 gate 的作用是
  讓「帳本被改了」這件事無法悄悄發生。照上面的常設指示走：問 codex、回檔案驗證、
  把裁決與理由寫進 commit message 與 `task.md`。**不要為了閃 gate 把邏輯搬去別的檔案**，
  那會讓保護跟被保護的東西分家。
- **不得**在本 repo 重寫 outcome／null／metrics——那是 invest_lab 的單一事實來源。
- **不得** auto-push、不得開 feature branch（本 repo 直接在 `main` 上開發）。
- **不得**把 `HUMAN_REQUIRED` 自動跳過或降級成「先做下一項」。
- **不得**在需要使用者決定、或迴圈停下來時**不通知**（見〈停下來就要通知使用者〉）——
  停了而沒人知道，跟沒做完是一樣的結果。
- 產出的 Markdown 一律**繁體中文**、UTF-8 無 BOM。
