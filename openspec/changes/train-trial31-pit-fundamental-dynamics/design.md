## Context

Trial 29 的 16 欄模型在 burned 2022–2023 screen 通過四個基礎條件，但不是獨立確認；Trial 30 已消費 2024-04-01～2026-07-27 並 terminal failure。Prospective T3-v2 從 boundary `2026-10-21` 起需要 447 個 decision sessions 加 20 個 outcome-tail sessions，完整正式裁決約落在 2028 年，但這個時間閘只限制 Trial 29 候選的獨立 prospective verdict，不限制建立不同假說、不同 trial identity 的開發模型。

現有財報 Feather 已驗證與 DB 在 2013-08-19～2024-01-01 的 Trial 29 投影一致，兩表各 119,211 rows、自然鍵無重複、`announce_date` 無空值。實體 schema 有 40 個財報數值欄與 26 個比率欄；Trial 29 只使用 `roe`、`net_margin`、`revenue_growth`、`debt_to_equity`，另加股利殖利率。2026-09-02 的內圈 A/B 已經測過 lending／holding／broker block，沒有可分辨增益，且 broker 在 2015–2020 覆蓋為 0%，所以它們不屬於本變更的未測新資訊。

## Goals / Non-Goals

**Goals:**

- 建立一個與 Trial 29/T3-v2 隔離、只跑一次的 Trial 31 財務動態模型。
- 使用事前鎖定的 12 個新財務欄位，回答公告後獲利品質、成長、現金償債與槓桿變化是否能改善可交易績效。
- 先以 outcome-blind audit 證明欄位與季度差分能合法生成，再自動完成預註冊、fit、screen、耐久化與文件同步。
- 仍只以使用者指定的四個基礎條件判斷策略 screen 是否成功。

**Non-Goals:**

- 不把 Trial 31 稱為 Trial 29 的獨立確認，也不替換 prospective T3-v2 serial 1。
- 不使用或重跑 Trial 30 的 2024–2026 historical OOT。
- 不掃描 66 欄後依 outcome 挑欄，不做超參數搜尋、模型家族競賽、universe search 或多 worktree 平行試模。
- 不加入 lending、holding、broker、sector、regime、breadth、月營收或更多 price/chip lag/ratio。
- 不改寫 DB／Feather，不把少數缺值補 0，也不因缺值臨時排除個股。

## Decisions

### 1. Trial identity 與計數

Trial ID 固定為 `financial-dynamics-trial31`，試模計數 `30 -> 31`。它使用獨立 append-only event ledger，狀態只允許：

`preregistered -> outcome_access_started -> completed_pass | completed_fail | execution_failed`

正式執行前可以重做 outcome-blind preflight；寫入 `outcome_access_started` 後，不論資料、程式、訓練或發布錯誤，該 identity 均不得重跑。這沿用 Trial 30 的 one-shot 教訓，避免工程錯誤被包裝成重抽樣機會。

### 2. 唯一候選欄位

基底完整沿用 Trial 29 的 16 欄與順序，再依下列順序加入 12 欄，總數固定為 28：

1. `fund_roa`
2. `fund_gross_margin`
3. `fund_operating_margin`
4. `fund_op_income_growth`
5. `fund_net_income_growth`
6. `fund_cash_flow_ratio`
7. `fund_debt_ratio`
8. `fund_interest_coverage`
9. `fund_roe_qoq_delta`
10. `fund_gross_margin_qoq_delta`
11. `fund_operating_margin_qoq_delta`
12. `fund_debt_ratio_qoq_delta`

前八欄是原始 ratio 的 numeric pass-through。後四欄先在每檔季度事件序列計算「本期－前一個連續季度」，再讓衍生列繼承本期 `announce_date`；只有 period end 嚴格遞增、間隔 60～120 日、且前期 `announce_date <=` 本期 `announce_date` 時可產值，否則保留 NaN。之後全部以 backward as-of `announce_date <= decision_time` 對齊日線，再由 `build_features` 統一 `shift=1`。

不做補值、coverage indicator、額外 scaler 或 winsorization；LightGBM 直接消費 native NaN，無限值必須先轉 NaN 並在 audit 留痕。此設計讓 row population 仍由 price completeness 與既有 eligibility 決定，不讓新欄位的 complete-case filter 改變樣本。

實作放在 Trial 31 專屬 `feature/trial31_financial.py`；不修改 T3-v2 已釘住來源 hash 的共用 `feature/enrich.py`。專屬 enricher 重用既有股利 PIT 路徑，財報則以相同 `announce_date` backward as-of 契約獨立對齊，避免開發性 Trial 31 改變已封存的 prospective producer bytes。

### 3. Outcome-blind audit

Audit 只可讀 schema、日期、自然鍵、數值有限性、缺值、季度連續性、DB／Feather 投影與 source hashes，不得讀 label、score、trade、return 或四個績效值。必要欄位不存在、自然鍵重複、合法 announce clock 無法建立、DB／Feather 不一致或 feature order 漂移時判 `no_go`；單列原生 NaN 與不連續季度則依固定 missing policy 保留，不構成補值或逐檔排除理由。

Audit `go` 後 driver 自動進入預註冊與正式執行，不等待人工逐步確認。`no_go` 則輸出單一 blocker artifact 並停止，不花 Trial 31 計數。

### 4. 固定訓練與交易政策

為與 Trial 29 做描述性比較，Trial 31 固定沿用：

- train：2015-01-01～2020-12-31；select：2021-01-01～2021-12-31；diagnostic screen：2022-02-01～2023-12-31；
- mid-small 年度 PIT membership（前一年成交值排名 151～450）與 Trial 29 frozen financial eligibility set；
- target `1{label > 0}`，20-session first-passage、TP 10%、SL 5%；
- LightGBM 參數與 seeds `1,2,3,4,5` 完全沿用 Trial 29，五模型機率算術平均；
- threshold 只從 select score 的 q99 得出；10 slots、next-bar entry、round-trip fee 0.5%。

不重跑 Trial 29 baseline；比較值直接引用它的 frozen result artifact。Trial 31 只有一個 candidate，因此沒有執行後模型選擇。

### 5. 結果語義

唯一決策條件是：

- `win_rate > 0.40`
- `expectancy > 0`
- `net_total_return > 0.20`
- `max_drawdown_magnitude < 0.30`

四者全過才記 `screen_pass_not_verdict`，否則記 `screen_fail_not_verdict`。交易數、年度切片、CAGR、fill ratio、score/outcome alignment 與相對 Trial 29 的差值都只能標成 diagnostics，不能增加或推翻成功位元。

因 2021 select 與 2022–2023 screen 都已被既有研究觀察，結果必須永久標示 `independent_confirmation=false`、`not_a_formal_verdict=true`、`promotion_eligible=false`。即使通過，也只能成為另一個待未來確認的候選，不能挪用 T3-v2 已封存視窗。

### 6. 耐久化與摘要

正式執行需凍結 preregistration、code commit/dirty state、source manifests、eligibility SHA、28 欄順序、feature matrix SHA、五個 model bytes、threshold、trade ledger、daily equity、raw metrics 與 decision payload。結果 package 必須先原子發布並逐檔 hash 驗證，才可寫 terminal event。

本變更同時新增一份模型狀態摘要，清楚分開 Trial 29 screen、Trial 30 failure、T3-v2 等待與 Trial 31 新研究；完成實驗後再更新結果文件與 `docs/02`、`docs/04`、`docs/05`、`docs/06`。

## Risks / Trade-offs

- **[Burned screen 會高估可信度]** → 結果永久限制為 diagnostic，不允許 booking 或升格成確認。
- **[28 欄比 Trial 29 更容易過擬合]** → 只准單一預註冊候選、相同模型參數，不做 feature/parameter sweep。
- **[季度差分遇到缺季或重述]** → 只有 60～120 日連續期且公告順序因果時產值，其餘 native NaN。
- **[跨產業財報比率可比性有限]** → 不做 outcome-driven 產業篩選；年度 PIT universe 與 eligibility 完全固定，將限制寫入結果。
- **[工程失敗再次消費 trial]** → outcome access 前完成 full dry preflight 與 regression tests；開始後仍嚴格 terminal，不事後放寬。
- **[約 2028 前仍無獨立 verdict]** → Trial 31 可立即回答開發性問題，但正式可信度仍需另立未來 hold-out，不能用更多舊日期取代。

## Migration Plan

1. 實作並測試 12 欄特徵及 outcome-blind audit，不讀任何 screen outcome。
2. 建立並 commit Trial 31 preregistration、driver 與測試，確認工作樹乾淨。
3. 執行 audit；`go` 時自動進入唯一正式 run，`no_go` 時發布 blocker 後停止。
4. 原子發布 result package、append terminal event、同步繁體中文文件。
5. 若尚未開始 outcome access，可回滾程式碼而不消費 trial；若已開始，只能保留 terminal evidence，禁止刪除或重跑。

## Open Questions

無。欄位、日期、模型、交易政策、missing policy、成功條件與 failure policy 均已封閉。
