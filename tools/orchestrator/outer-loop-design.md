# 外循環設計結論（2026-08-24 討論，**尚未實作**）

> 這份是**設計紀錄**，不是規格書，也還沒有任何程式碼。
> 現況是：`graph.py` 一次跑**一個**任務，跑完就結束。
> 這份記的是「如果要讓它一輪接一輪自己跑下去」，該長成什麼形狀、以及為什麼。

## 起點的問題

現在丟一個 `--task` 進去，跑完 `DONE` 就沒了。想要的是兩件更大的事：

1. **佇列式**：把 `task.md` 跑完——做完 A 接著做 B，直到清單見底。
2. **研究計畫式**：持續做到「找出一個可上真實環境測試的 model」，中間要有人監控
   每一輪的測試／修改／優化方向是不是正確。

第 2 件不是第 1 件的放大版。**它們是兩種東西。**

## 為什麼是兩種東西

| | 執行層（現在這套） | 研究計畫層（要加的） |
|---|---|---|
| 一輪的裁決 | 「這份 plan 好不好」 | 「這個訊號是不是真的」 |
| 誰裁決 | agent 讀文字下判斷 | **empirical**，而且 `invest_lab` 已經擁有它 |
| 錯了的代價 | 重跑一輪 | **花掉 alpha**，而且不可逆 |

執行層的 outcome 詞彙（`APPROVED` / `CHANGES_REQUESTED`）是我們自己定義的；
研究層的裁決是 p 值 ＋ FDR，定義在 invest_lab，這是 `CLAUDE.md` 的第一條規則。

## 最大的風險，它決定了整個設計

> 一個自動迴圈，目標寫成「持續做到找出可上線的 model」，**就是一台 multiple
> testing 機器**。

每一輪換特徵、換 horizon、換模型，都是一次 trial。跑 50 輪然後在 p < 0.05 停下來——
**它一定會找到「一個 model」，而且那個 model 一定是垃圾**。

這不是理論擔憂。這個 repo 的整套紀律（online-FDR 帳本、finalist 先凍結、hold-out
只看一次）存在的理由，就是**連人類研究者都會無意識地 p-hack**。給一個不會累的迴圈
同一個目標，只是把速度乘上一百倍。

**所以流程經理的第一職責不是「感覺方向對不對」，是記帳。**

## 「方向對不對」要拆成兩半

| 可機器判定（**必須是程式，不能是 agent**） | 需要判斷（才輪到 agent） |
|---|---|
| 這一輪算不算一次 trial？累計幾次了？ | 這條支線是不是已經走死了 |
| 動到哪一段資料？有沒有碰 hold-out？ | 該不該從 B2 pivot 到 B3 |
| FDR 預算花掉多少 | 這個特徵想法是不是我們三輪前殺過的 |
| 凍結宇宙／帳本有沒有被改 | 卡住的原因是資料還是方法 |

**左欄交給 agent 判斷，就是把帳本交給被記帳的人管。**

左欄有一部分已經在了——`gates.py` 的 `LEDGER_PATHS`、`FROZEN_UNIVERSE_DIR`、
`assert_booking_unreachable()`——但 **「這一輪是不是一次 trial」目前沒有任何東西在數**。
這是最該先補的洞，**優先於流程經理本身**。

## pre-registration：把「先規劃 N 輪」變成資產而不是包裝

「planner 從更高維度規劃接下來幾輪，再遞迴到子任務」這個直覺是對的，而且它有個
現成的名字：**pre-registration**——先寫下「接下來要試哪五件事、每件事的 kill
criteria 是什麼」，**在看到結果之前**。這正是讓 FDR 帳算得誠實的前提。

但它有一條必須配套的規則：

> **看過結果之後改計畫，必須當成一次新的 trial 記帳。**

否則「規劃 N 輪 → 跑 → 沒過 → 重規劃 N 輪」就是換個包裝的 p-hacking，
而且因為它看起來很有條理，**更難被抓到**。

## 形狀

```
research_director（每 N 輪，每次新開，不長壽）
  讀：notes/research-branches/ ＋ FDR 帳本 ＋ 最近 N 份 digest ＋ trial 計數
  產出：pre-registered 實驗佇列（每條含 kill criteria）
  outcome：CONTINUE / PIVOT / STOP / NEEDS_HUMAN
        │
        │ 佇列（檔案，不是記憶）
        ▼
外圈 driver（Python，不是 agent）
  記 trial 帳、守迴圈上限、守額度、標記 task.md 完成狀態
        │
        │ 一次一個子任務
        ▼
現在這套 inner graph（supervisor 是這一層的小主管，**維持原樣**）
```

### 為什麼 director 不需要長壽

一度考慮讓 supervisor 長壽、跨輪記住進度，N 輪後 `/compact`。**結論是不需要，
而且不該。**

**你要的不是長壽 agent，是持久狀態，而檔案比 context window 更會持久：**

| 存在哪 | 崩潰後還在嗎 | 看得到嗎 | `/compact` 會弄丟嗎 |
|---|---|---|---|
| agent 的 context | ❌ | 只能 `tmux attach` 看畫面 | **會，而且是無聲的** |
| `task.md` / 佇列檔 | ✅ | `git diff` | 不適用 |

而且 `notes/workflow-runs/*.md` 的 digest 已經包含審核要用的東西：每個 phase 的
outcome、**被否決的方案與完整理由**、gate 命中、變更範圍、claims/facts 路徑。

所以 director **每次新開反而更好**：

1. **fresh context，沒有 compaction 損失**——要它抓「鑽牛角尖」，而 compact 最先
   壓掉的就是「前三輪各自為什麼卡住」這種細節。
2. **輸入可稽核**——它讀了哪三份 digest 是明確的，不是「它腦裡還記得多少」。
3. **真正獨立**——長壽 supervisor 審自己跑過的迴圈是球員兼裁判；一個沒參與決策、
   只讀紀錄的審核者，結構上就比較難自我合理化。

這樣一來 `/compact` 的問題整個消失，因為沒有東西需要長壽。

### 為什麼 supervisor 維持原樣

它現在做的事——把一個需求分級、派工、收結果——正好是它該做的。把研究方向的判斷
塞給它，會讓它同時是執行者和評估者。

### 為什麼 director 不進 `contract.py`

跟 `consultant` 同樣的理由：**它管的是外圈，不是 inner graph 的參與者**。
共用的 contract 一個字都不用改。

## 一條不能動的邊界

> **「可以上真實環境測試」這個判定，永遠不能由任何 agent 做。**

那是 invest_lab 的 booking ＋ FDR，而 `gates.py` 第 0 層已經把路封死：

```python
if (environ.get("REGISTRY_DB_URL") or "").strip():
    raise BookingReachable("... 花掉 alpha 是人的動作")
```

啟動時檢查，連 repo 根目錄所有 `.env*` 都掃過。所以這個迴圈**在設計上就不可能
自己宣布成功**——它只能把一個凍結好的 finalist 推到人面前，由人去記帳。

**這不是需要繞過的限制，這是這套東西唯一值得信任的理由。**

## 一個讓 director 更準的做法

「有沒有鑽牛角尖」有一部分**根本不需要 LLM**，driver 先算出來再餵給它會準得多：

- 連續 N 輪都 `CHANGES_REQUESTED`
- `plan_iter` 一直撞上限
- 同一個檔案在 3 個 run 裡被改了 3 次
- 連續 gate 命中同一條
- 每輪的 turn 數／耗時在變長

叫 agent「自己感覺一下有沒有偏」很虛；給它「這三輪裡 `frames.py` 被改了三次、
每次都被 review 退」很實。

## 建議的實作順序

1. **先補 trial 計數**（外圈 driver 寫，**不是 agent 寫**）。沒有這個，director
   沒有可稽核的輸入，只能靠感覺。
2. **把 kill criteria 補進 `notes/research-branches/`**。B1/B2/B3 的計畫已經在那，
   但沒寫「什麼情況算這條死了」——而實測 B1/B2/B3 **都在 flat 0.5% 成本關前面停住**，
   這其實就是一條 kill criteria，只是沒被寫成規則。
3. **然後才是 `research_director`**，讀上面兩樣。

第 1、2 步碰的是研究資產（`notes/`、帳本），不是開發工具；第 3 步才回到
`tools/orchestrator/`。

> **2026-08-26 補記：第 0 步已經落地——由人跑。**
> [`.claude/skills/director-loop/`](../../.claude/skills/director-loop/SKILL.md)
> 把 director 的迴圈（選任務 → 寫 brief → 一個 run → 自己驗收 → commit ＋同步文件）
> 寫成 skill，含停止條件與紅線。這**不是**第 3 步的替代品：人數 trial 會漏，
> 程式不會——第 1 步（trial 計數，＝ `task.md` 的 P4）該做的還是要做。
> 現在的價值是**先把流程釘死再自動化**，避免把一條沒驗證過的迴圈直接寫成 driver。

## goal 工作區與可重啟（2026-08-26 使用者指示）

> 原話：「每次啟動新的 director，都可以建立一個資料夾 `/cao_plan_director/{goal}/task.md`，
> 並將 director 的 tmux tag 設定跟 goal 一樣，且一個 goal 關閉在 server 後要能重新啟動。」

三件事拆開看，成熟度不一樣。

### ① 每個 goal 一個工作區

```
cao_plan_director/<goal>/task.md      該 goal 的 checklist ＋ 最近 5 筆執行結果
```

**與現況的張力（必須先解，否則會有兩份事實）**：repo 根目錄的 `task.md` 現在是**唯一**的
計畫權威，`docs/07` 是**未解問題**的唯一權威。改成 per-goal 之後：

- per-goal `task.md` 只放**該 goal 的執行清單與最近 5 筆結果**；
- **跨 goal 的未解問題仍然只寫 `docs/07`**——那條規則不因為多了資料夾而鬆動；
- 根目錄 `task.md` 要嘛降級成 goal 索引，要嘛留給「沒有 goal 的長期計畫」。二選一，還沒定。

**落點建議：進版控的 repo 內路徑**（`cao_plan_director/`），不是 `/cao_plan_director`
這種絕對路徑，也不是 `~/.aws/cli-agent-orchestrator/` 下的機器本地目錄。
理由就是這個 repo 已經付過兩次代價的那條：**未追蹤目錄裡的東西會消失**（A-1／A-2）。
「關掉還能重啟」的前提是狀態找得回來。

### ② director 的 tmux tag ＝ goal

**現在的 director 不是 CAO terminal**——它是 Claude Code session，沒有 tmux window 可以命名。
所以這條要分兩段落實：

- **現在就能做**：常駐 codex session 與 inner run session 一律用 `<goal>` 當前綴
  （今天是 `cao-invest-ml-director-<date>` 與 `cao-invest-ml-<run-id>`，改成
  `cao-<goal>-director` 與 `cao-<goal>-<run-id>`），`tmux list-sessions | grep <goal>`
  就能收斂出這個 goal 的全部 terminal。
- **要等程式化 director**：那時 director 自己是一個 CAO terminal，session name 直接用 goal。

### ③ server 關閉後能重新啟動同一個 goal

**已經有的**：每個 run 的 `checkpoint.sqlite`（LangGraph）、`claims.jsonl`／`facts.jsonl`、
以及 `reconcile` node——它是每次啟動與 resume 的入口，terminal 不在就重建。
所以**單一 run 的續跑今天就成立**（`--resume` 已實測多次，含跨額度中斷）。

**缺的是 goal 層**：

1. **goal 狀態檔**：這個 goal 有哪些待辦、做到第幾項、每一項對應哪個 `run-id`。
   現在這份資訊只活在 director 的對話脈絡裡——**session 一關就沒了**，這正是要補的洞。
2. **run 索引**：`cao_plan_director/<goal>/` 要記下該 goal 產生過的所有 run-id，
   才能從 goal 反查到 `notes/workflow-runs/<run-id>.md` 與 run 目錄。
3. **重啟語義**：重新啟動一個 goal ＝ 讀狀態檔 → 找到「第一個未完成項」→ 若它有未結束的 run
   就 `--resume`，否則開新 run。**不得**把「上次做到哪」交給 agent 回憶。

### 為什麼這三件事其實是同一件事的三面

外圈的第一職責是**記帳**（本文件開頭那條）。goal 工作區是記帳的**載體**，
tmux tag 是記帳的**索引**，可重啟是記帳**有沒有真的落地**的驗收條件——
如果關掉 server 之後接不回來，那就證明狀態當時只存在於某個 agent 的腦袋裡。

**這一節是設計，尚未實作。** 與既有的〈建議的實作順序〉合併看：
goal 狀態檔屬於第 1 步（記帳）的一部分，應該早於 `research_director`。

## 動手前需要人決定的四件事

1. **`task.md` 的完成標記由誰寫？** 建議 **driver 寫**（deterministic），不是
   agent 寫——否則 backlog 的狀態又回到 agent 手上。
2. **每一輪要不要自動 commit？** 不 commit 的話下一輪的 `base_ref` 會含上一輪的
   變更，gate 的 diff 會越滾越大。
3. **迴圈上限與額度預算。** 一個會自己接著跑的迴圈，最容易的失敗模式是**安靜地
   燒完週額度**。
4. **`HUMAN_REQUIRED` 一定是停，不是跳過。** 建議直接寫死，不給選項。

## 現況的相關事實（寫這份時量到的）

- ~~inner graph `DONE`／`FAILED` 後不會拆任何 terminal~~ → **2026-08-27 P7 已修**。
  `DONE` 時 `CaoSession.teardown()` 關掉自己擁有的 terminal，roster 空了才刪 tmux session
  （**不空就不刪**——orphan 只回報不刪除，手動開的 pane 和上一代殘留從外面分不出來）。
  **`FAILED` 與 `HUMAN_REQUIRED` 刻意不拆**：前者的 pane 就是證據，後者要 resume，
  而 reconcile 只有在 terminal 還活著時才能回 `REUSED`——重建會丟掉 agent 對自己先前推理的記憶。
  `--keep-terminals` 可對 `DONE` 關掉。
  修之前實測代價：一天六個 run 留下 41 個 tmux window、28 個 provider 行程、1.2 GB server log。
- 每個 run 用自己的 session 名（`cao-invest-ml-<run_id>`），所以 terminal **不跨 run
  重用**，context 累積上限就是「一個 run ＋ 它的 resume」。實測跑完七個 turn，
  supervisor 的 context 是 **7–8%**。
- CAO 的 `agent_profile` 在 terminal 建立時固定，**沒有改 profile 的路由**
  （只有 `PATCH /terminals/{id}/group` 和 `/metadata`）。所以「triage 完轉成
  planner」做不到，只能 `/exit` 重開——那就失去記憶。
- **開 terminal 不花 token，跑 turn 才花。** run `u3-20260824d` 開了 7 個，
  實際跑過 turn 的只有 5 個；`arbiter` 和 `consultant` 掛了 43 分鐘，
  一個 token 都沒花。合併角色省不到錢，卻會弄壞問答階梯與平行 review。
