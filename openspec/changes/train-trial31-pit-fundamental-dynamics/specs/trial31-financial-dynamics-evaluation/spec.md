## ADDED Requirements

### Requirement: Outcome-blind 財務動態可行性稽核
系統 SHALL 在任何 Trial 31 label、score 或 outcome access 前，對固定 eligibility set 的 `financial_statements` 與 `financial_ratios` 執行唯讀稽核，驗證必要欄位、自然鍵、`announce_date`、季度連續性、有限值、DB／Feather 投影與來源 hash；稽核不得依 return、label、score、trade 或策略績效選欄或排除標的。

#### Scenario: 稽核通過後自動繼續
- **WHEN** 固定欄位與 PIT/source 契約全部成立，且只有契約允許的原生缺值
- **THEN** 系統 SHALL 寫出 `go` audit artifact 並自動進入預註冊與正式執行，不等待逐步人工確認

#### Scenario: 契約性問題 fail closed
- **WHEN** 必要欄位缺少、自然鍵重複、公告時鐘不合法、DB／Feather 不一致或 feature order 漂移
- **THEN** 系統 SHALL 寫出單一 `no_go` blocker 並在 outcome access 前停止，且不得增加 Trial 31 計數

### Requirement: 固定的 28 欄 PIT feature contract
系統 MUST 依序使用 Trial 29 的 16 欄，加上 `fund_roa`、`fund_gross_margin`、`fund_operating_margin`、`fund_op_income_growth`、`fund_net_income_growth`、`fund_cash_flow_ratio`、`fund_debt_ratio`、`fund_interest_coverage`、`fund_roe_qoq_delta`、`fund_gross_margin_qoq_delta`、`fund_operating_margin_qoq_delta`、`fund_debt_ratio_qoq_delta`，不得在開始執行後新增、刪除、重排或替換。

#### Scenario: 財務水準的因果對齊
- **WHEN** 系統為任一 decision row 建立前八個新增水準特徵
- **THEN** 只可 backward as-of 使用 `announce_date <= decision_time` 的最新季度列，之後再套全域 `shift=1`

#### Scenario: 相鄰季度差分
- **WHEN** period end 嚴格遞增、相鄰間隔為 60～120 日且前期公告日不晚於本期公告日
- **THEN** 四個 delta MUST 等於本期比率減前期比率，並以本期 `announce_date` 作 availability clock

#### Scenario: 缺季與缺值
- **WHEN** 相鄰季度條件不成立或任一 operand 不可用
- **THEN** 對應 delta MUST 保持 native NaN，不得補 0、補中位數、加入 coverage indicator 或逐段排除個股

### Requirement: Trial 31 封閉身份與預註冊
系統 SHALL 使用唯一 trial ID `financial-dynamics-trial31` 與計數 `30 -> 31`，並在正式執行前凍結資料／來源／universe／欄位／模型／日期／成本／交易政策與四個成功條件的 preregistration hash。

#### Scenario: 預註冊與實作不一致
- **WHEN** driver 常數、資料 manifest、eligibility SHA、feature order、模型參數、日期、成本或交易政策與已 commit 預註冊不同
- **THEN** 系統 MUST 在 `outcome_access_started` 前拒絕執行

#### Scenario: 禁止執行後搜尋
- **WHEN** Trial 31 已寫入 `outcome_access_started`
- **THEN** 系統 MUST 禁止換欄、調參、換 seed、換模型、換 universe、換日期或以新 identity 重跑相同假說

### Requirement: 固定訓練與組合模擬
系統 SHALL 固定 train 2015-01-01～2020-12-31、select 2021-01-01～2021-12-31、diagnostic screen 2022-02-01～2023-12-31，沿用 Trial 29 的 mid-small PIT membership、financial eligibility、20-session TP 10%／SL 5% target、LightGBM 參數、seeds 1～5、select q99 threshold、10 slots、next-bar entry 與 0.5% round-trip fee。

#### Scenario: 唯一候選完成訓練
- **WHEN** audit 與 preregistration validation 通過且正式 run 開始
- **THEN** 系統 SHALL fit 五個固定 seed model、以機率算術平均定分數、只從 select 段決定 q99 numeric threshold，並在 screen 產生唯一 trade ledger 與 daily equity

#### Scenario: 不重跑 Trial 29 baseline
- **WHEN** 結果需要與 Trial 29 比較
- **THEN** 系統 SHALL 讀取並 hash 驗證 Trial 29 frozen result，而不得重新 fit 或重新模擬 baseline

### Requirement: 四個且僅四個 screen 成功條件
系統 MUST 只依 `win_rate > 0.40`、`expectancy > 0`、`net_total_return > 0.20`、`max_drawdown_magnitude < 0.30` 判定 Trial 31 diagnostic screen 是否成功。

#### Scenario: 四條件全過
- **WHEN** 四個 strict inequality 全部為真
- **THEN** terminal decision SHALL 為 `screen_pass_not_verdict` 且 `basic_strategy_success=true`

#### Scenario: 任一條件失敗
- **WHEN** 至少一個 strict inequality 不成立、等於門檻或不可計算
- **THEN** terminal decision SHALL 為 `screen_fail_not_verdict` 且 `basic_strategy_success=false`

#### Scenario: 診斷值不能改決策
- **WHEN** CAGR、年度切片、trade count、fill ratio、stress cost、score alignment 或 Trial 29 delta 與四條件方向不一致
- **THEN** 這些值 MUST 標示 `diagnostic_only`，不得新增、翻轉或否決成功位元

### Requirement: Burned-window 與 T3-v2 隔離
系統 MUST 將 Trial 31 標示為 `independent_confirmation=false`、`not_a_formal_verdict=true`、`promotion_eligible=false`，且不得讀寫 prospective T3-v2 state、候選 bytes、remote verdict 或 registry family。

#### Scenario: Trial 31 screen 通過
- **WHEN** Trial 31 通過四個基礎條件
- **THEN** 系統 SHALL 只報告新的開發候選，不得稱為 booked verdict、Trial 29 確認、或替換 T3-v2 serial 1

#### Scenario: 嘗試使用 Trial 30 historical OOT
- **WHEN** driver 或設定引用 2024-04-01～2026-07-27 作 Trial 31 的確認、選模或門檻調整
- **THEN** 系統 MUST fail closed，因該 legacy window 已由 Trial 30 消費

### Requirement: Exactly-once 終態與耐久證據
系統 SHALL 使用 append-only hash-chain event ledger，正式生命週期只允許 `preregistered -> outcome_access_started -> completed_pass | completed_fail | execution_failed`，並在 terminal event 前原子發布且 hash 驗證完整結果 package。

#### Scenario: 正常完成
- **WHEN** 訓練、模擬、四條件判斷與 package 驗證全部成功
- **THEN** package MUST 包含 preregistration、code/source/data/eligibility/feature hashes、五個 model bytes、threshold、trade ledger、daily equity、raw metrics 與 decision，之後才可 append completed terminal event

#### Scenario: Outcome access 後失敗
- **WHEN** `outcome_access_started` 後任一步驟拋錯或耐久化不完整
- **THEN** 系統 MUST append `execution_failed` 與 incident evidence，禁止同一 identity 或替代 identity 重跑

### Requirement: 繁體中文研究文件同步
系統 SHALL 保存一份 Trial 29、Trial 30、T3-v2 與 Trial 31 的繁體中文狀態摘要，並在 Trial 31 完成或阻塞時同步相關 `notes` 與 `docs/02`、`docs/04`、`docs/05`、`docs/06`。

#### Scenario: 提案完成
- **WHEN** 本 change 已達 apply-ready
- **THEN** 摘要 MUST 清楚說明約 2028 只限制 prospective 正式驗證，Trial 31 可立即開發，並列出各模型的證據等級與下一步

#### Scenario: Trial 31 形成終態
- **WHEN** Trial 31 completed 或 execution_failed
- **THEN** 結果、限制、artifact 路徑與下一個合法動作 MUST 寫入研究結果與測試裁決文件
