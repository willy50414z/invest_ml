# trial32-expected-return-evaluation Specification

## Purpose

規範 Trial 32 預期淨報酬迴歸實驗的 outcome-blind preflight、固定特徵與模型身份、
walk-forward/select 門檻、burned diagnostic screen 隔離，以及不可變結果證據要求。

## Requirements

### Requirement: Outcome-blind preflight
系統 SHALL 在任何 Trial 32 model fit、select 評估或 2022–2023 diagnostic outcome access 前，唯讀驗證 committed preregistration、clean worktree、source/data/universe manifests、frozen eligibility SHA、28 欄 feature identity、日期、target、模型參數、ranking policy、成本、gate 與 Trial 29／31 comparison artifacts。Preflight MUST NOT 讀取 2022–2023 的 target values、scores、offers、trades、returns 或績效。

#### Scenario: Preflight 通過
- **WHEN** 所有 committed identity、資料來源、PIT、feature、policy 與 artifact 契約一致
- **THEN** 系統 SHALL 寫出 `go` preflight artifact，且尚不得增加 trial count 或讀取 diagnostic outcomes

#### Scenario: Preflight fail closed
- **WHEN** 任一必要 artifact 缺失、hash 漂移、工作樹不乾淨、feature order 不符、資料 identity 不符或設定可由 CLI 改寫
- **THEN** 系統 MUST 寫出 blocker 並在 `training_started` 前停止，不得 fit、評估 select 或讀取 burned screen

### Requirement: Trial 32 封閉身份與 exactly-once 計數
系統 SHALL 使用唯一 trial ID `expected-return-trial32` 與模型試模計數 `31 -> 32`，並以 append-only hash-chain ledger 管理 `preregistered -> training_started -> select_rejected | diagnostic_access_started -> completed_pass | completed_fail | execution_failed` 的封閉狀態轉移。

#### Scenario: Training 正式開始
- **WHEN** preflight 通過且 driver 寫入 `training_started`
- **THEN** Trial 32 MUST 計為一次模型試模，且同一 identity 或改名後的相同假說不得重跑

#### Scenario: 開始後發生錯誤
- **WHEN** `training_started` 後任一 fit、select、screen、package 或發布步驟失敗
- **THEN** 系統 MUST 保存 terminal incident；若尚未讀 screen 則不得假稱 screen 結果，且不得用 retry 消除該次失敗

### Requirement: 固定的 28 欄 PIT feature contract
系統 MUST 完整沿用 Trial 31 `financial_dynamics_feature_spec()` 的 28 欄順序、`shift=1`、公告日 backward as-of、相鄰季度差分與 native financial NaN 政策，並驗證 feature spec ID 與 committed identity 相同。系統 MUST NOT 為 Trial 32 修改 Trial 31 feature producer 或加入其它現有原始欄位。

#### Scenario: 建立訓練 feature matrix
- **WHEN** 系統在 train、walk-forward 或 select 段建立 X
- **THEN** X SHALL 僅含 committed 28 欄且順序完全一致，11 個價格特徵必須 finite，財務欄可為 native NaN 但不得含 infinity

#### Scenario: 未稽核欄位被加入
- **WHEN** 設定或程式嘗試加入估值、月營收、statement、chip、lending、holding、broker、sector、regime 或任何第 29 欄
- **THEN** 系統 MUST 在 model fit 前拒絕執行

#### Scenario: 預測列不得依 outcome 篩選
- **WHEN** 系統為 select 或 diagnostic date 產生 prediction eligibility
- **THEN** eligibility MUST 只由當時可得 features、年度 PIT membership 與 frozen symbol set 決定，不得依該列 label 或 exit 是否可見決定是否發訊號

### Requirement: 固定的連續淨報酬 target
系統 SHALL 以 `make_labels(entry_delay=1, horizon=20, tp=0.10, sl=0.05)` 產生 inner-loop `label_return`，且每個有限訓練 target MUST 精確等於 `label_return - 0.005`。Target MUST NOT 被 winsorize、rank-transform、standardize、補值或依年度重新定義。

#### Scenario: TP、SL 與 timeout target
- **WHEN** hypothetical trade 分別以 TP、SL 或 timeout 結束
- **THEN** target SHALL 分別以 `0.10 - 0.005`、`-0.05 - 0.005` 或 direction-adjusted terminal return `- 0.005` 計算

#### Scenario: Target 洩漏到 X
- **WHEN** feature matrix 包含 `label`、`label_return`、`exit_offset`、`exit_reason` 或任何未來 outcome 衍生欄
- **THEN** 系統 MUST fail closed，且不得 fit 模型

### Requirement: 單一固定 LightGBM regression ensemble
系統 SHALL fit seeds `(1,2,3,4,5)` 的五個 `LGBMRegressor`，使用 `objective=huber`、`alpha=0.9`、`n_estimators=300`、`learning_rate=0.05`、`num_leaves=31`、`min_child_samples=200`、`subsample=0.8`、`subsample_freq=1`、`colsample_bytree=0.8`、`n_jobs=-1`、`verbose=-1`，並以五個 predictions 的算術平均作唯一 score。

#### Scenario: 最終 ensemble 訓練
- **WHEN** driver 完成固定 train rows 的準備
- **THEN** 五個 models MUST 使用完全相同 rows、feature order 與參數，只允許 random seed 不同，且最終 fit range 為 2015-01-01～2020-12-31

#### Scenario: 禁止模型搜尋
- **WHEN** driver 嘗試 early stopping、參數 sweep、objective 比較、best-seed selection、第二模型家族或 seed-specific portfolio
- **THEN** 系統 MUST 拒絕執行，因 Trial 32 只有一個候選 identity

### Requirement: Purged expanding walk-forward 診斷
系統 SHALL 在 train 範圍內固定產生 F2018、F2019、F2020 三個 expanding folds，分別以 2015–2017、2015–2018、2015–2019 fit 並評估下一個日曆年；所有 fit rows 的 label resolution date MUST 嚴格早於 evaluation 起點。

#### Scenario: Fold outcome 不跨界
- **WHEN** 某 fit row 的 20-session outcome 在該 fold evaluation 起點當日或之後才完整解析
- **THEN** 該 row MUST 從 fold fit set purge，不能靠日期標籤仍在前一年而保留

#### Scenario: Fold 只作固定診斷
- **WHEN** 三個 folds 產出 support、daily Spearman 與 top-1% mean net target
- **THEN** 系統 SHALL 保存全部結果，但 MUST NOT 依 folds 選參數、seed、feature、objective 或 final-fit rows

### Requirement: 決定性的每日 top-1% ranking policy
系統 SHALL 對每個 decision date 的 `N` 個 scoreable eligible rows 計算 `k=max(1, ceil(0.01*N))`，依 ensemble predicted net return 降冪、symbol 字串升冪排序，只對前 `k` 且 score 嚴格大於 0 的 rows 產生 offers。

#### Scenario: 同分決定性
- **WHEN** 多個 eligible symbols 的 ensemble score 完全相同且跨過第 k 名邊界
- **THEN** 系統 MUST 以 symbol 升冪唯一決定 offers，使相同輸入產生 byte-identical masks

#### Scenario: 當日所有預測非正
- **WHEN** 當日 top-k rows 的 predicted net return 均小於或等於 0
- **THEN** 系統 SHALL 產生零 offers，不得為維持訊號數而放寬為負分數

#### Scenario: 禁止 threshold sweep
- **WHEN** 實作者嘗試比較 q95、q99、多個 top-k、其它百分比或以 screen breadth 調整 1%
- **THEN** 系統 MUST 拒絕把該結果納入 Trial 32 identity

### Requirement: Select promotion gate 保護 burned screen
系統 MUST 在任何 2022–2023 outcome access 前驗證：三個 walk-forward folds 的 top-1% mean `y_net` 均嚴格大於 0、2021 select filled trades 至少 100、select 0.5% 成本後 expectancy 嚴格大於 0、且 1.0% stress cost expectancy 不小於 0。任一條件失敗或不可計算即不得讀取 burned screen。

#### Scenario: Select gate 失敗
- **WHEN** 四個 promotion 條件至少一個不成立、等於 strict 門檻或不可計算
- **THEN** terminal state SHALL 為 `select_rejected`，`diagnostic_access_started` MUST NOT 出現，且結果不得包含 2022–2023 scores、trades 或績效

#### Scenario: Select gate 全部通過
- **WHEN** 四個 promotion 條件全部成立且 identity 再驗證成功
- **THEN** 系統 MAY append `diagnostic_access_started`，之後只允許一次固定的 2022–2023 diagnostic screen

### Requirement: 固定的 burned diagnostic screen 決策
系統 SHALL 在允許進入 screen 時，固定使用 2022-02-01～2023-12-31、年度 PIT mid-small membership、10 slots、next-bar entry、20-session TP 10%／SL 5% exit 與 0.5% round-trip fee。Screen 成功 MUST 只依 `win_rate > 0.40`、`expectancy > 0`、`net_total_return > 0.20`、`max_drawdown_magnitude < 0.30` 四個 strict inequalities 判定。

#### Scenario: 四條件全過
- **WHEN** 四個 strict inequalities 全部為真
- **THEN** terminal decision SHALL 為 `screen_pass_not_verdict` 且 `basic_strategy_success=true`

#### Scenario: 任一條件不成立
- **WHEN** 任一條件失敗、等於門檻、交易為零或 metric 不可計算
- **THEN** terminal decision SHALL 為 `screen_fail_not_verdict` 且 `basic_strategy_success=false`

#### Scenario: 診斷值不得改變判定
- **WHEN** CAGR、年度切片、trade count、fill ratio、1% stress、Spearman、feature importance 或 Trial 29／31 delta 與四條件方向不一致
- **THEN** 這些值 MUST 標示為 `diagnostic_only`，不得新增、翻轉或否決成功位元

### Requirement: Burned-window 語義與 T3-v2 隔離
系統 MUST 將所有 Trial 32 結果固定標示為 `independent_confirmation=false`、`not_a_formal_verdict=true`、`promotion_eligible=false`、`fdr_eligible=false`，且不得讀寫 prospective T3-v2 candidate、cutover、reservation、remote verdict、registry family 或 execution state。

#### Scenario: Diagnostic screen 通過
- **WHEN** Trial 32 通過四個 screen 條件
- **THEN** 系統 SHALL 只報告 `screen_pass_not_verdict`，不得稱為 booked verdict、Trial 29/31 獨立確認或替換 T3-v2 serial 1

#### Scenario: T3-v2 identity 對帳
- **WHEN** driver 在執行前後讀取 T3-v2 identity
- **THEN** 只允許計算 before/after read-only digest，兩者 MUST 相同；任何 mutation 都使 Trial 32 fail closed

### Requirement: 耐久 closed exact-set result package
系統 SHALL 在 terminal event 前原子發布並 read-back 驗證一個 closed exact-set package，至少包含 preregistration、identity、preflight/source/data/universe manifests、feature/target/ranking specs、walk-forward、select evaluation、五個 model bytes、screen scores/offers/entry masks、trade ledger、daily equity、raw metrics、gate evaluation、Trial 29/31 comparison、T3-v2 before/after、result 與逐檔 SHA-256 manifest；不適用於 `select_rejected` 的 screen-only files MUST 明確排除於該 terminal schema，而非偽造空 outcome。

#### Scenario: Package 完整後才完成
- **WHEN** 所有該 terminal state 必要檔案均已 fsync、原子發布，且 path、size、SHA-256 與 exact-set read-back 全部相符
- **THEN** 系統 MAY append `completed_pass`、`completed_fail` 或 `select_rejected` terminal event

#### Scenario: Package 不完整
- **WHEN** 任一必要檔案缺失、多出未宣告檔案、hash 不符、model bytes 不可重播或 atomic publish 失敗
- **THEN** 系統 MUST 拒絕 completed event 並保存 `execution_failed` incident evidence

### Requirement: 繁體中文文件與未解問題同步
系統 SHALL 在實作與正式執行時同步相關繁體中文文件；程式／模組變更 MUST 更新 `docs/04-特徵.md`、`docs/05-模型.md`、`docs/06-測試與裁決摘要.md`，正式 trial 終態 MUST 更新 `notes/mvp-runs/`。只有形成新的未解問題或 blocker 時，才可同步新增 `docs/07-缺料與阻塞問題.md` 與 `docs/README.md` TODO。

#### Scenario: 實作完成但尚未正式執行
- **WHEN** producer、tests 與 preregistration 已完成但尚未寫入 `training_started`
- **THEN** 文件 SHALL 描述設計、可重播入口與尚無新績效結果，不得提前填寫 PASS/FAIL

#### Scenario: Trial 32 形成終態
- **WHEN** Trial 32 為 `select_rejected`、`completed_pass`、`completed_fail` 或 `execution_failed`
- **THEN** 結果文件 MUST 記錄證據等級、trial count、數值或事故、artifact locator、T3-v2 不變與下一個合法動作
