## ADDED Requirements

### Requirement: The financial candidate has one frozen identity

系統 SHALL 只執行一個 long-only financial candidate：既有 `default_feature_spec()` 加 `fund_roe`、`fund_net_margin`、`fund_revenue_growth`、`fund_debt_to_equity`、`div_cash_yield`，固定 `mid_small`、半開 enrich input window `[2013-08-19, 2024-01-01)`、train 2015-01-01～2020-12-31、select 2021-01-01～2021-12-31、screen 2022-02-01～2023-12-31、`h20/tp10/sl5`、`1{label>0}`、entry delay 1、purged segments、q99、10 slots 與 fee 0.005。

#### Scenario: Driver is invoked with a different identity

- **WHEN** caller 嘗試改 feature、universe、window、target、label、execution、q、slots、fee、model parameter、seed 或 missing policy
- **THEN** driver MUST fail closed，不得執行替代變體

### Requirement: Missing financial values remain native NaN

五個新增財務欄 SHALL 保持 native NaN；系統 MUST NOT 補 0、median、超出 PIT alignment 的 forward value、coverage flag 或其它 imputation。價格 warm-up/label 的 eligible population MUST 固定，財務 NaN 不得因完整案例 `dropna()` 使列集改變。

#### Scenario: Some eligible rows lack a financial value

- **WHEN** price/label row 合法但任一財務欄缺值
- **THEN** 該 row MUST 保留並將 NaN 交給 LightGBM 原生處理

### Requirement: Five fixed seeds form one ensemble score

系統 SHALL 以 seeds `(1,2,3,4,5)` 在相同 train rows 與參數各 fit 一次，對每個 row 的五個 probability 取 arithmetic mean；select q99 SHALL 只從 ensemble score 計算一次，且只產生一條 s10 portfolio equity curve。

#### Scenario: A seed has the best standalone performance

- **WHEN** 任一 seed 單獨計算會優於 ensemble
- **THEN** 系統 MUST 忽略該選擇機會，不得以 seed-specific portfolio、median 或 best seed 取代 ensemble

### Requirement: Strategy success uses exactly four strict gates

系統 SHALL 從同一條 fee=0.005 equity curve、以未四捨五入值計算且 AND 以下四條：`win_rate > 0.40`、`mean(trade.net_return) > 0`、`final_equity/initial_equity - 1 > 0.20`、`max_drawdown_magnitude < 0.30`。零交易、undefined 或 nonfinite MUST 判 incomplete/FAIL。

#### Scenario: All four conditions pass

- **WHEN** 四個 strict comparison 全為 true
- **THEN** 結果 MUST 為 `run_status="completed"`、`decision="screen_pass_not_verdict"`、`basic_strategy_success=true`，並同時標記 `not_a_formal_verdict=true`

#### Scenario: A value is exactly on the boundary

- **WHEN** 勝率等於 0.40、期望值等於 0、淨報酬率等於 0.20 或回撤幅度等於 0.30
- **THEN** 對應條件 MUST fail

#### Scenario: One condition fails

- **WHEN** 任一條件為 false、undefined 或 nonfinite
- **THEN** 結果 MUST 為 `run_status="completed"`、`decision="screen_fail"`、`basic_strategy_success=false`

### Requirement: Additional metrics cannot veto the result

系統 MAY 報告 CAGR、1% stress、交易數、fill ratio、年度切片、`U_offered` 與 q99 內 daily score↔outcome Spearman，但這些欄位 MUST 標記為 diagnostic，且 MUST NOT 參與策略成功位元。

#### Scenario: Rank diagnostic is weak but four gates pass

- **WHEN** q99 內部 Spearman 為零或負值，但四個基礎條件全過
- **THEN** 策略結果 MUST 維持 `decision="screen_pass_not_verdict"` 與 `basic_strategy_success=true`

### Requirement: The run is replayable and counted once

系統 SHALL 只在 audit GO 後、fit 前凍結 preregistration/config/data/code identity。每個 event MUST 共用唯一且不可重用的 `trial_id`，並使用 `run_status ∈ {started, completed, execution_failed}`、`decision ∈ {not_evaluated, screen_pass_not_verdict, screen_fail}`、`basic_strategy_success ∈ {true, false, null}`。合法狀態轉移只有 `started → completed` 或 `started → execution_failed`。

在原子 append `started` 前，系統 SHALL 於獨立 MVP experiment-event ledger `notes/mvp-runs/financial-screen-events.jsonl` 的 advisory lock 內，以 legacy MVP spending records 加上 distinct 新 event `trial_id` 推導目前權威計數，並驗證 predecessor 是唯一的 `invest_ml.rank_target/v1` trial 27（`trial_count="26 -> 27"`）、其後沒有 MVP spending record、current count 恰為 27 且新 `trial_id` 尚不存在。T1 readiness 寫入的 `runs/trials.jsonl` MUST NOT 改變 MVP 試模計數。任何不符 MUST fail closed 並交 consultant，不得覆寫、猜號或 fit。五個 model fits、後續 terminal event、audit rows 與 diagnostics MUST NOT 重複增加 trial count。

#### Scenario: Execution fails after fitting starts

- **WHEN** 任一 model fit 已開始但 run 未完成
- **THEN** 系統 MUST append `run_status="execution_failed"`、`decision="not_evaluated"`、`basic_strategy_success=null`，且 distinct trial count 仍為 28，不得覆蓋或假裝未試

#### Scenario: Zero trades or nonfinite gate value

- **WHEN** 執行流程正常完成，但零交易或任一 gate 值 undefined/nonfinite
- **THEN** 系統 MUST append `run_status="completed"`、`decision="screen_fail"`、`basic_strategy_success=false`，不得誤記為 execution failure

#### Scenario: Trial count changed after planning

- **WHEN** lock 內推導的 current count 不等於 27，或預定 `trial_id` 已存在
- **THEN** 系統 MUST 在寫 started 與 fit 前 fail closed 並交 consultant

### Requirement: Run index recognizes all relevant schemas

`run_index` SHALL 將 `invest_ml.rank_target/v1` 辨識為 spending trial，將 financial feasibility schema 辨識為 non-trial，並將新 financial screen event 依 distinct `trial_id` 分組後投影終態。每組 MUST 有唯一 started、至多一個 terminal event 且狀態轉移合法；同組只計一個 spending trial。重複 terminal、缺 started、identity 衝突、unreadable 或 unrecognised record MUST 顯示，不得靜默跳過或重複計數。

#### Scenario: Existing trial 27 is indexed

- **WHEN** index 讀取 `invest_ml.rank_target/v1`
- **THEN** status MUST NOT 為 `unrecognised`，且 `counts_as_trial` MUST 為 true

#### Scenario: One trial has started and completed events

- **WHEN** 同一 `trial_id` 有合法 started 與 completed events
- **THEN** index MUST 投影 completed 終態並只增加一個 spending trial

### Requirement: Passing candidate bytes are durably frozen

四條件通過時，系統 SHALL 先在 staging 建立 git-tracked `notes/mvp-artifacts/financial-levels-trial28/`，保存五個 LightGBM text model、ensemble q99 threshold、feature spec、machine config、data/source/universe manifests 與逐檔 sha256 bundle manifest。manifest MUST 反向綁定 `trial_id` 與不含 bundle locator 的 decision payload sha256；系統 MUST 完成逐檔 hash 與 ensemble score replay 並先 commit bundle，之後才能 append `completed + screen_pass_not_verdict + true`。completed event MUST 帶 bundle path、manifest sha256 與 bundle commit sha。不得用 pickle，也不得以僅能重新 fit 的 recipe 代替模型位元組。此 bundle MUST 標記為 candidate freeze，非 booking 或正式 verdict。

#### Scenario: Screen passes

- **WHEN** 四個基礎條件全部通過
- **THEN** 五個已實際產生 ensemble score 的 model bytes 與完整 manifest MUST 先通過 hash/replay 並 commit，terminal completed event 才可 append 並引用 bundle path、manifest sha256 與 commit sha

#### Scenario: Passing bundle cannot be made durable

- **WHEN** bundle build、hash、replay 或 git commit 任一步失敗
- **THEN** 系統 MUST append `execution_failed + not_evaluated + null`，不得 append completed 或宣稱 candidate 已凍結

#### Scenario: Screen does not pass

- **WHEN** decision 是 `screen_fail` 或 run_status 是 `execution_failed`
- **THEN** 系統 MUST NOT 宣稱 candidate 已凍結或可直接進入 T3-v2

### Requirement: Legacy T2 plan is superseded without history rewriting

系統 SHALL 保留舊 T2 Markdown/JSON 的候選、門檻與順序，另以 amendment/狀態記錄本 change 已取代其執行路徑。系統 MUST 先檢查是否已有 T2 cell 結果，再決定 `superseded_not_executed` 或實際已執行狀態。

#### Scenario: No T2 cell was ever run

- **WHEN** ledger 與 artifacts 都找不到 T2 cell 結果
- **THEN** amendment MUST 記為 `superseded_not_executed`，且不得增加 trial count

### Requirement: Trial 29 exactly reproduces the failed Trial 28 candidate

Trial 28 已為 `execution_failed` 且不可重跑。經使用者明確授權後，系統 SHALL 以唯一新 `trial_id=financial-levels-trial29-reproduction` 記 `28 -> 29`。除 trial metadata 與 exposure disclosure 外，候選 identity MUST 與 Trial 28 的 started identity 相同，並沿用同一 handoff、eligibility set、audit/source identity、16 features、參數、seeds 與資料窗口。

#### Scenario: Trial 29 starts legally

- **WHEN** event ledger 只有合法終止為 `execution_failed` 的 Trial 28、Trial 29 尚不存在，且 frozen artifacts 未變
- **THEN** 系統 MUST append Trial 29 started，並標記 `independent_confirmation=false` 與 `prior_result_exposure=pass_only_branch_reached`

#### Scenario: Reproduction changes the candidate

- **WHEN** 任一資料契約、eligibility、feature、模型參數、seed、窗口或 portfolio 設定與 Trial 28 不同
- **THEN** 系統 MUST 在 started 與 fit 前 fail closed，不得把變體稱為 Trial 29 reproduction
