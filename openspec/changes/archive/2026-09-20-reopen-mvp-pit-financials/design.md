## Context

現行 `invest_ml.train.mvp_run` 使用 `default_feature_spec()` 的 11 個 price 特徵、`h20/tp10/sl5`、下一可交易 bar 進場、2021 select q99 與 10 slots 建立組合。既有 35 份 screen 因舊時計或未 purge 而屬 legacy，但其負面結論仍支持停止同資訊集搜尋。`financial_statements`、`financial_ratios`、`dividends` 已有 loader、`announce_date → pit_date` 對齊與五個 feature transform，尚未進入這條 portfolio screen。

本 change 是內圈重開，不是正式裁決。2022-02-01～2023-12-31 已被舊線反覆觀察，故只能作 screening window；即使四條件全過，也只能產生 prospective T3-v2 的候選。現行 T3 window 因 H-1 永久不能取得 clean certification。

## Goals / Non-Goals

**Goals:**

- 先用不讀 outcome 的稽核證明財務三源在固定 `mid_small` 母體上可因果使用，並把 `large` 只作 availability sidecar。
- 固定一個候選：11 個既有 price 特徵加五個現成財務水準特徵，以五模型 score ensemble 形成唯一 portfolio。
- 只用使用者指定的四個基礎條件判斷成功，所有比較都使用未四捨五入的原始值與 0.5% 來回成本。
- 完成 P13 測試、T1 300 檔正式 run、run index 修補、研究留存與文件同步，使後續 apply 可一路執行到明確的 success、failure 或資料阻塞結論。

**Non-Goals:**

- 不建立或執行 T3-v2、online-FDR、六面 hold-out audit、P16 range contract 或正式 verdict。
- 不改 universe、模型家族、target、label、q、slots、成本、missing policy，亦不新增 announcement delta、ratio、lag、interaction 或 normalization 變體。
- 不比較 baseline/challenger 的增量、不跑 `large` portfolio、不挑 seed、不增加最小樣本、CAGR、1% stress、年度穩健性或 q99 rank gate。
- 不在本 change 安裝 MinIO client 或引入 `invest-lab[langgraph]`；9090/9091 listener 已恢復，剩餘 A-2 uploader dependency 延至需要 booking 時處理。

## Decisions

### 1. 四個績效條件是唯一且嚴格的成功 gate

唯一成功位元為四條件 AND，皆從同一條 cash-constrained、逐日 mark-to-market、`fee=0.005` 的 equity curve 計算，並以未四捨五入值比較：

| 條件 | 機器定義 | 邊界 |
|---|---|---|
| 勝率 | `count(trade.net_return > 0) / count(closed_trade)` | `> 0.40`；零報酬不算勝 |
| 期望值 | `mean(trade.net_return)`，每筆交易等權、已扣成本 | `> 0` |
| 淨報酬率 | `final_equity / initial_equity - 1` | `> 0.20`；是整段累積值，不是 CAGR |
| 最大回撤 | `-min(signed_max_drawdown, 0)` | `< 0.30`；剛好 30% 失敗 |

零交易、未定義或非有限值一律是 incomplete/FAIL。`CAGR`、1% stress、交易數、fill ratio、年度切片、`U_offered` 與 q99 內 daily Spearman 可報告，但不能改變成功位元。這取代 `mvp_run.GATES` 在新 schema 的語義；舊 JSON 不回寫。

### 2. 五個固定模型只形成一個 score 與一個 portfolio

固定 seeds `(1,2,3,4,5)`，用相同 train rows 與 LightGBM 參數各 fit 一次；對每個 row 的五個 predicted probabilities 做 arithmetic mean，然後只在 select 段對 ensemble score 算一次 q99，再以 s10 跑一次 portfolio。這是一個封閉 trial（預期 27→28），不是五個 trial。每個新 event 共用一個事前決定且不可重用的 `trial_id`；只有在獨立 MVP experiment-event ledger `notes/mvp-runs/financial-screen-events.jsonl` 的 advisory lock 內確認權威 predecessor 是唯一的 `invest_ml.rank_target/v1` trial 27（`trial_count="26 -> 27"`）、其後沒有 MVP spending record、由 legacy MVP spending records 加上 distinct 新 event `trial_id` 投影出的 current count 為 27，且該 `trial_id` 不存在時，才可原子 append `started` 並花一次計數。T1 的 readiness `runs/trials.jsonl` 不屬於 MVP 試模計數。任一條件不符即 fail closed 並交 consultant，不得猜測下一號或覆寫。中途失敗仍保留。

event schema 固定為：`run_status ∈ {started, completed, execution_failed}`、`decision ∈ {not_evaluated, screen_pass_not_verdict, screen_fail}`、`basic_strategy_success ∈ {true, false, null}`。合法轉移只有 `started → completed` 或 `started → execution_failed`；零交易或非有限 gate 值是 `completed + screen_fail + false`，執行例外才是 `execution_failed + not_evaluated + null`。

不採「每 seed 各跑 portfolio 再取 median」；那會產生五個 pass/fail 機會，也讓 seed aggregation 成為事後選擇自由度。

### 3. 唯一特徵變更是五個現成財務水準值

新增明確命名的 feature spec，在 `default_feature_spec()` 之後依序加入：

1. `fund_roe`
2. `fund_net_margin`
3. `fund_revenue_growth`
4. `fund_debt_to_equity`
5. `div_cash_yield`

三源角色需精確表述：四個 fundamental 欄主要由 financial ratios 提供，financial statements 是 `load_financials` 的合併基底／identity，dividends 提供一欄；不得宣稱三源各自貢獻可識別 alpha。全 spec 維持 `shift=1`。財務 missing 保持 native NaN，不補 0、不補 median、不加入 coverage indicator；價格特徵 warm-up 仍須完整。tree 直接讀 raw levels，不加 scaler。

不採公告對公告 delta，因為它會新增季度配對、restatement、首筆公告與 gap policy 等尚未預註冊的自由度。若水準值候選先通過四條件，再另案研究 catalyst surprise。

### 4. 實驗 identity 全部凍結

本輪固定：

- universe：PIT liquidity `mid_small`（每年 rank 151–450，沿用既有 descriptor 與 fingerprint）；
- direction：long；
- windows：train 2015-01-01～2020-12-31、select 2021-01-01～2021-12-31、screen 2022-02-01～2023-12-31；
- enrich input window：半開區間 `[2013-08-19, 2024-01-01)`，audit 與 screen 必須共用，且以 boundary test 鎖定；
- label：`horizon=20, tp=0.10, sl=0.05`；binary target `1{label > 0}`；
- execution：`entry_delay=1`、`entry_next_bar_first_passage/v2`、`purged_segments/v1`；
- threshold／portfolio：select q99、10 slots、fee 0.005；
- model：現行 `_fit_predict` LightGBM 參數與 seeds 1–5；
- missing：只有五個新增財務欄允許 native NaN；不得因完整案例篩選改變 price/label population。

上述任一 identity 變動都必須停下交 consultant 裁定，不得由 driver fallback。

### 5. Outcome-blind audit 是程式隔離的獨立階段

Audit driver 不得 import 或呼叫 labels、exit、realised returns、portfolio simulator、CAGR 或任何 outcome 欄位。它對 `mid_small` 與 `large` 共用同一套檢查，輸出 descriptor/fingerprint、source file identity、schema/required columns、`announce_date`/`pit_date` null 與範圍、每段 eligible/non-null/missing 統計、announcement distribution、tradability counts 與資料 sha256。

Audit 的 eligible denominator 固定為「該 decision year 的 descriptor membership ∩ price feature warm-up 已完整 ∩ decision bar 與下一個可交易/open bar 均有效」；不得要求 label、exit、realised return 或完整 follow-up window。`financial_statements` 與 `financial_ratios` 的 natural key 固定為 `(symbol, period_end_date)`，`dividends` 固定為 `(symbol, ex_date, announce_date)`；任一 source 發現重複 natural key 都 fail closed，不做 dedupe fallback。

PIT clock 固定為：`announce_date` 先映射到該 symbol 在公告日當天或之後的第一個 trading bar，再由 `FeatureSpec.shift=1` 使數值最早於下一個 trading bar 可用；任何更早出現皆 fail。Audit 與 screen 都只可讀半開 enrich window `[2013-08-19, 2024-01-01)`。

因現行 `load_financials()` 會以 period-end join 兩表並只保留 statements 的公告日，audit 必須在合併前保留並核對兩個 source clock：同一 `(symbol, period_end_date)` matched key 的 statements/ratios `announce_date` 都必須 non-null 且完全相等。不相等即 NO-GO；不得取較早日、取較晚日、由 loader 靜默覆蓋或事後 dedupe。

Audit GO 只表示可執行候選，不是策略 gate。GO 要求：

- financial statements/ratios 通過既有 listing-age-aware PIT density 規則；
- 所有使用列滿足 `feature_time >= pit_date` 並經一 bar shift；
- 五欄在 train/select/screen 各有至少一筆有限值，資料與 descriptor fingerprint 完整；
- 沒有 schema、重複鍵未封閉、時區、window 越界或不可重放錯誤。

Dividends 的零事件是可報告稀疏性，不等同缺檔。Audit NO-GO 時，自動寫 `data_feasibility_fail` 並停止模型；不詢問、不切 large、不補值、不縮減欄位。

### 6. 執行順序與停止語義

Apply 依序完成：

1. 完成實作、補 P13 三個 mutation-sensitive tests、執行全套測試，建立 pre-run 乾淨 checkpoint；此時不讀本輪 outcome，也不產生 candidate preregistration。
2. 備份 `runs/trials.jsonl`，執行已授權的正式 T1 300 檔 run；接受既有 holding exact residual 所導出的 `qualified_pass`，不得把 coverage 改綠。若出現 financial/PIT、資料 fingerprint、leakage、未知 holding identity 或其它未知 residual，立即形成 blocking artifact 並停止；canonical run 後不得自行修正、重新詮釋或重跑。只有首次 canonical run 前由測試揭露的 implementation bug 可以修復。
3. 重驗 9090 health 與 9091 Console 的 HTTP 200，修正舊文件所載 listener 故障。A-2 因 venv 缺 `minio` 仍 open，但不阻塞 inner screen/T1。
4. 修 `run_index` schema/event projection 及測試。
5. 執行 outcome-blind audit；NO-GO 自動留存並停止，不產生 candidate preregistration。
6. 只有 audit GO 後才產生 preregistration 與 machine-readable config，並在首次 model fit 前建立乾淨 git checkpoint。
7. 在 MVP event-ledger lock 內驗證 current count=27 與新 `trial_id` 不存在，原子 append `started` 後執行唯一 trial。screen fail 可直接 append `completed`；若四條件通過，先建立、hash、重放驗證並 commit durable candidate bundle，最後才 append `completed`。執行或 bundle 任一步驟例外都 append `execution_failed`。
8. 寫 JSON、results.md、run index 與所有受影響文件。

這裡「自動繼續」不等於忽略錯誤：資料/PIT integrity 失敗會 fail closed，但不會逐步詢問使用者。只有 identity 改動或 PIT leakage 交 consultant。

### 7. Legacy 紀錄與舊 T2 預註冊不可改寫

舊 T2 Markdown/JSON 保留原矩陣與數字，新增 amendment/狀態指出它被本 change supersede。先機械確認尚無任何 T2 cell 結果；若為零，記 `preregistered_not_executed → superseded_not_executed`，不花 trial。若找到結果，改記實際狀態並保留所有計數，禁止假設為零。

`run_index` 將 `invest_ml.rank_target/v1` 登錄為 spending diagnostic；新 audit 是 non-trial。新 financial screen 的 event records 必須先依 `trial_id` 分組，驗證唯一 started、至多一個 terminal event 與合法狀態轉移，再投影 terminal state；同一 trial 的兩個 event 只算一個 spending trial。legacy record 仍依既有單筆語義計數。重複 terminal、缺 started、非法轉移或衝突 identity 必須顯示為 invalid，不可靜默跳過或重複計數。Unreadable/unrecognised 仍顯示。

### 8. 通過後保存可重現的候選位元組

四條件通過後，先在 staging 建立 `notes/mvp-artifacts/financial-levels-trial28/`：五個以 LightGBM text format 匯出的 model、ensemble q99 threshold、feature spec、machine config、data/source/universe manifests，以及列出每一檔 sha256 的 bundle manifest。bundle manifest 必須反向綁定 `trial_id` 與不含 bundle locator 的 decision payload sha256；完成逐檔 hash 與 ensemble score 重放後，先 commit bundle。最後才 append `completed + screen_pass_not_verdict + true`，event 必須帶 bundle path、manifest sha256 與 bundle commit sha，形成可驗的雙向引用。不得使用 pickle，也不得只留下可重新訓練的 recipe。bundle build、hash、replay 或 commit 任一步失敗，都 append `execution_failed + not_evaluated + null`，不得留下 completed。bundle 只凍結未來 T3-v2 可評估的 candidate，不是正式 booking；screen fail 或 execution failed 不得宣稱已凍結 candidate。

### 9. Trial 29 是已揭露 exposure 的精確 successor

Trial 28 已留下合法且不可改寫的 `started -> execution_failed`；控制流只證明曾進入 pass-only branch，數值 payload 與模型 bytes 均未耐久化。使用者於 2026-09-19 明確授權 Trial 29。Trial 29 必須使用新 `trial_id=financial-levels-trial29-reproduction`、計數 `28 -> 29` 與獨立 bundle 路徑；started 前必須機械驗證唯一 predecessor 正是 `financial-levels-trial28`、終態為 `execution_failed`，且事故 artifact SHA 未變。

除 trial metadata 與 reproduction disclosure 外，Trial 29 的 candidate identity 必須與 Trial 28 started identity 完全一致。原 handoff、eligibility set、audit/source hashes 與 machine config 持續作為資料契約；不得趁重現加入資料表、feature、參數或模型。所有 event 與 preregistration 必須標記 `independent_confirmation=false` 及 `prior_result_exposure=pass_only_branch_reached`。

## Risks / Trade-offs

- [2022–2023 是已燒 screen window] → 結果只作內圈策略篩選；成功也不得稱 clean hold-out 或正式 verdict。
- [財務水準不是預期差 surprise] → 先驗較弱，但避免引入大量未鎖定政策；通過後再另案研究 delta/surprise。
- [Native NaN 可能讓模型讀到 coverage regime] → 不提供 coverage indicator，audit 分段揭露缺失率，結果文件將其列為限制。
- [五模型 ensemble 增加執行成本] → panel 與 label 只建一次、共用凍結 rows；換來只有一條 portfolio 與較低 RNG 敏感度。
- [T1 是不可逆 ledger append] → 執行前保存 plain JSONL 備份、使用 canonical run id、核對 atomic report hash 與 ledger trial id；不覆蓋既有 run。
- [MinIO listener 綠但 uploader 仍不可用] → 文件拆開 listener 與 client dependency 兩種狀態；本 change 不假裝 A-2 已解，也不讓它阻塞內圈。

## Migration Plan

1. 先提交測試、metric/schema、audit/driver，不產生 outcome 或 candidate preregistration。
2. 驗證全套 pytest、run index、固定 enrich window 與 outcome-blind import boundary，建立 pre-run checkpoint。
3. 執行一次 T1 及 outcome-blind audit；保留每個 canonical artifact。T1 未知失敗直接阻塞，audit NO-GO 直接停止。
4. Audit GO 後才提交 preregistration 與 machine config，建立 pre-fit 乾淨 checkpoint。
5. 在 MVP event-ledger lock 內核對權威計數後 append started，執行一次 financial ensemble screen。screen fail 直接 append completed；screen pass 先完成 durable bundle 的 hash、重放與 commit，再 append 帶 bundle locator 的 completed。任一步例外則 append execution_failed；不得覆蓋或重跑。
6. 同步文件並保留舊 T2/legacy screen。若程式回滾，已產生的 ledger、trial 與 exposure 紀錄仍不可刪除或改寫。

## Open Questions

無。會改變實驗 identity 或發現 PIT leakage 時，依使用者指示交 consultant 裁定，不在 apply 中臨時改參數。

## Closure Note（2026-09-20）

原 lane 已在 T1 7.3 進入 NO-GO 終態，故 7.4 與原 8.1～8.8 永久不續跑。後來的
Trial-28-specific eligibility、owner ruling、Trial 28 事故與 Trial 29 exact reproduction 使用不同且明確授權的
scope／identity；Trial 29 的 pass 與 bundle freeze 保存在
[`20260919Z-trial29-financial-reproduction-results.md`](../../../../notes/mvp-runs/20260919Z-trial29-financial-reproduction-results.md)。
Prospective storage、reservation 與 cutover 則由獨立的
[`prepare-prospective-t3-v2`](../2026-09-20-prepare-prospective-t3-v2/design.md) 負責。

因此本 change 保留 9 個未完成 task，以 `terminal-superseded incomplete archive` 保存；其 delta specs
混有舊 T1／two-tier／Trial 28 identity，不同步主規格。後繼成功不得回填成原路徑已執行。
