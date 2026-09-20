## ADDED Requirements

### Requirement: Audit must be outcome-blind

系統 SHALL 以獨立 driver 稽核 `financial_statements`、`financial_ratios` 與 `dividends`，且該 driver MUST NOT import、讀取或呼叫 label、exit、realised return、portfolio、CAGR、gate verdict 或任何 outcome 欄位。

#### Scenario: Outcome dependency is introduced

- **WHEN** audit module 的 import graph 或執行路徑出現 outcome／portfolio dependency
- **THEN** 測試 MUST fail，audit artifact 不得產生 GO

#### Scenario: Audit completes without outcome data

- **WHEN** 只提供 universe、價格可交易性與三個 PIT source
- **THEN** audit MUST 能產生完整 machine-readable artifact

### Requirement: Both tiers are audited without universe selection

系統 SHALL 用同一規則報告既有 PIT liquidity descriptor 的 `mid_small` 與 `large`；`mid_small` MUST 固定為本輪候選 universe，`large` MUST 標記為 availability-only sidecar，且不得根據其稽核統計或任何績效改變候選 universe。

#### Scenario: Large coverage looks better

- **WHEN** `large` 的非缺失率高於 `mid_small`
- **THEN** 本輪 target universe MUST 仍為 `mid_small`

### Requirement: PIT causality and source identity are verified

系統 SHALL 驗證 source schema、required columns、UTC timestamp、`announce_date → pit_date`、natural-key uniqueness、window bounds 與 one-bar causal shift。`financial_statements` 與 `financial_ratios` 的 natural key MUST 為 `(symbol, period_end_date)`；`dividends` 的 natural key MUST 為 `(symbol, ex_date, announce_date)`。任一重複 natural key MUST fail closed，不得 dedupe 或以最後一筆覆蓋。所有 source、descriptor 與實際特徵矩陣 MUST 具有 sha256 fingerprint。

`announce_date` MUST 先映射至該 symbol 在公告日當天或之後的第一個 trading bar；`FeatureSpec.shift=1` 後，feature 才可從其下一個 trading bar 起使用。Audit 與 screen MUST 共用半開 enrich input window `[2013-08-19, 2024-01-01)`。

Audit MUST 在 `load_financials()` 合併前保留 statements 與 ratios 各自的 `announce_date`。每個 matched `(symbol, period_end_date)` 的兩個公告日都 MUST non-null 且完全相等；不相等 MUST NO-GO，不得選 min/max、由 join 靜默覆蓋或事後 dedupe。

#### Scenario: PIT date is missing or future information is used

- **WHEN** 任一使用列的 `pit_date` 為 null、晚於 feature availability time，或未套用一 bar shift
- **THEN** audit MUST fail closed 並輸出具體 source、symbol、timestamp 與 reason code

#### Scenario: Duplicate natural key exists

- **WHEN** 任一 source 出現重複 natural key
- **THEN** audit MUST fail closed，不得自動 dedupe、排序取末筆或繼續執行

#### Scenario: Announcement occurs on a non-trading day

- **WHEN** `announce_date` 落在休市日
- **THEN** 系統 MUST 先映射至下一個 trading bar，並再延後一個 trading bar 才允許 feature 可見

#### Scenario: Matched statements and ratios have different announcement dates

- **WHEN** 同一 `(symbol, period_end_date)` 的 statements 與 ratios `announce_date` 不相等或任一為 null
- **THEN** audit MUST 產生 NO-GO，且 screen MUST NOT fit；不得取較早者、較晚者或沿用 loader 合併後的單一公告日

#### Scenario: Input bytes change

- **WHEN** 任一 source 或 universe descriptor bytes 改變
- **THEN** 對應 fingerprint MUST 改變，舊 audit 不得被當成目前資料的通過證據

### Requirement: Availability is reported by segment and feature

系統 SHALL 對 train、select、screen 三段逐 tier 報告 source file membership、eligible rows、finite/non-null/missing counts、announcement distribution、tradability counts 與五個候選特徵的可用率；dividend 零事件 MUST 與 source file 缺失分開表示。每段 denominator MUST 固定為「該 decision year 的 descriptor membership ∩ price-feature warm-up 完整 ∩ decision bar 與下一個可交易/open bar 均有效」，且 MUST NOT 使用 label、exit、realised return 或完整 follow-up window 判斷 eligibility。

#### Scenario: Issuer has no dividend event

- **WHEN** issuer 在一段內沒有 dividend event 但 source identity 可驗
- **THEN** 系統 MUST 將其記為合法稀疏事件，不得自動判為 missing file 或補 0

#### Scenario: Row lacks a complete outcome follow-up

- **WHEN** row 符合固定 denominator，但沒有完整 label/exit follow-up
- **THEN** audit MUST 仍納入該 row，不得讀 outcome 後排除

### Requirement: GO and NO-GO are mechanical

Audit GO SHALL 要求 financial statements/ratios 通過既有 listing-age-aware PIT density、所有 PIT/identity 檢查通過，且五個候選特徵在 train/select/screen 每段各至少一筆有限值。任何 schema、PIT、fingerprint 或 replayability 錯誤 MUST 產生 NO-GO。

#### Scenario: Audit passes

- **WHEN** 所有 GO 條件成立
- **THEN** artifact MUST 記 `decision="go"` 並允許固定 financial screen 繼續

#### Scenario: Audit fails

- **WHEN** 任一 GO 條件不成立
- **THEN** artifact MUST 記 `decision="data_feasibility_fail"`，後續模型 fit MUST NOT 發生，系統不得改用 large、刪欄、補值或詢問使用者是否 fallback
