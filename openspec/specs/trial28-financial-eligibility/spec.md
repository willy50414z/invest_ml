# trial28-financial-eligibility Specification

## Purpose
規範 Trial 28 依實際模型依賴建立 outcome-blind、固定且可重放的 TEJ source-covered mid_small
財務資格集合，同時維持 full T1-v2 NO-GO、PIT 時鐘、來源對帳與 started-before-fit 邊界。
## Requirements
### Requirement: Trial 28 readiness 必須只包含實際依賴
系統 SHALL 從 frozen financial candidate config 產生封閉 dependency report，且 GO 判斷只能包含 price、既有 frozen liquidity descriptor、financial statements、financial ratios、dividends 與 execution/tradability clock。Holding、broker 與 lending MUST 標記 `not_applicable_to_trial28`；raw chip 只有在 descriptor 需重建時才是依賴，否則只能驗證既有 descriptor bytes 與 SHA。

#### Scenario: 未使用來源仍有 blocker
- **WHEN** holding、broker、lending 或不需重建的 raw chip 維持 missing／NO-GO
- **THEN** Trial 28 dependency readiness MUST NOT 因該 blocker 失敗，且該 blocker MUST 繼續保留在 full T1/T3 inventory

#### Scenario: 實際依賴發生漂移
- **WHEN** price、descriptor、financial statements、financial ratios、dividends 或 execution clock 的已凍結 fingerprint 改變
- **THEN** Trial 28 readiness MUST fail closed，舊 GO artifact 不得重用

### Requirement: 財務來源資格集合必須 outcome-blind 且固定
系統 SHALL 在 Trial 28 `started` 前產生 `financial_source_eligible_symbols/v1`。每年候選集合 MUST 等於該年 frozen `mid_small` membership 與同一份 frozen retained symbols 的交集；retained/excluded exact set MUST 一致套用於 train、select、screen、五個 seeds、q99 與 portfolio。

只有在 symbol 已上市且屬 descriptor membership 的適用期間內完全不存在任何同時通過 statements/ratios natural key、公告日時鐘一致、window 與一-bar causal alignment 的財報 period，才可標記 `structural_zero_coverage` 並排除。系統 MUST NOT 補入下一順位標的、維持固定檔數、依 segment/seed 重算或使用 outcome 排除。

#### Scenario: 整檔財報結構性零覆蓋
- **WHEN** symbol 在所有適用 membership span 內都沒有合法 statements/ratios matched period
- **THEN** artifact MUST 將其列入 excluded exact set、reason=`structural_zero_coverage`，且所有實驗段均不得使用該 symbol

#### Scenario: Symbol 只有部分季度或欄位缺值
- **WHEN** symbol 至少有一個合法 matched period，但部分季度或必要比率為 NaN
- **THEN** symbol MUST 保留，缺值 MUST 維持 native NaN，不得 complete-case drop 或轉列 structural exclusion

#### Scenario: 排除集合被替換或分段重算
- **WHEN** caller 補入下一順位股票、使 train/select/screen 使用不同 retained set，或在任一 seed 改變集合
- **THEN** validator MUST fail closed，且不得寫 Trial 28 `started`

### Requirement: Eligibility artifact 必須完整綁定來源與母體
Eligibility artifact SHALL 至少包含 schema/producer version、`holdout_look=false`、enrich window、descriptor locator/SHA、source locator/SHA、retained/excluded exact sets、每檔 reason與 effective membership span、每年及每 segment counts、set SHA、dependency report SHA、full T1 狀態 backlink 與自身 SHA。任何輸入或集合變更 MUST 改變 artifact digest。

#### Scenario: Artifact 可重放
- **WHEN** 相同 descriptor、source bytes、window 與 producer 重跑
- **THEN** retained/excluded sets、reason、counts 與 canonical projection SHA MUST 完全相同

#### Scenario: Artifact 缺少排除原因或來源 hash
- **WHEN** 任一 excluded symbol 沒有封閉 reason/effective span，或 source/descriptor 無法 hash 驗證
- **THEN** artifact MUST 被拒絕，Trial 28 readiness 不得為 GO

### Requirement: 現有 DB 財報必須先做雙表 reconciliation
系統 SHALL 在唯讀 repeatable-read snapshot 中，對 `public.financial_statements` 與 `public.financial_ratios` 驗證 `(company_id, period_end_date)` 唯一性、`announce_date` 非空、兩表 matched key 完整性、公告日一致性、研究窗範圍及四個必要比率的 finite/null 統計，再與 materialized feather projection 對帳。單有 table row count MUST NOT 構成 GO。

#### Scenario: 雙表鍵與公告日一致
- **WHEN** 每個使用中的 statements key 都有唯一 ratio key、兩者公告日相同且來源 projection 可重放
- **THEN** 系統 MAY 將該 period 計入 symbol 的合法 coverage，並記錄 row/key/projection SHA

#### Scenario: 只有一表或公告日衝突
- **WHEN** key 只存在於一表、公告日為 null／早於 period end／兩表不相等，或 feather 與 DB projection 不符
- **THEN** 該 period MUST 不得計入合法 coverage；若影響 retained identity，readiness MUST fail closed

### Requirement: TEJ licensed CSV 必須先驗證再限縮 materialize
系統 MAY 接受 repo 外的 TEJ licensed CSV 作為 gap-only source bundle。Adapter MUST 保留 raw bytes 不變，以 UTF-8/UTF-8-BOM 讀取並正規化欄名空白與日期表示；必須驗證 source/query/version metadata、`公司`、`年月`、`季別`、`財報發布日`、合併單季身分、required statement/ratio 欄、exact symbol/window、natural-key uniqueness 與同列雙 projection 公告日一致。Raw locator、row count、date range、SHA-256、license storage 與 credential-free request metadata MUST 寫入 manifest。

#### Scenario: 合格的歷史 TEJ export
- **WHEN** licensed export 涵蓋 manifest exact set/window，所有 row 通過 identity/PIT/duplicate checks，且 raw 位於 repo 外
- **THEN** 系統 MAY 建立 statements/ratios staging projection；只有 before/after 證明變更限於 manifest keys 且 DB/feather 相等後才可啟用

#### Scenario: TEJ export 有 duplicate 或 revision 衝突
- **WHEN** 同一 `(company_id, period_end_date)` 重複、公告日衝突，或 importer 需要 `drop_duplicates(keep="last")` 才能繼續
- **THEN** bundle MUST fail closed，不得 dedupe、upsert 覆蓋或 materialize

#### Scenario: 2026 schema sample 被當成 coverage
- **WHEN** `/data/tmp/TEJ_合併財務報表_單季.csv` 的 6 列 2026 Q1–Q2 被提交為凍結研究窗 coverage
- **THEN** validator MUST 拒絕其 window identity；該檔只能用於 schema/parser fixture，不得解除任何歷史 blocker

### Requirement: Dividend 零事件與缺少來源身分必須分離
系統 SHALL 將每個 retained membership symbol 的 dividend 狀態分類為 `positive_events`、`attested_zero_events` 或 `missing_source_identity`。前兩類 MAY 保留；`missing_source_identity` MUST 阻塞 readiness，且不得以補零或排除 symbol 規避。

#### Scenario: Issuer 確認沒有股利事件
- **WHEN** immutable source identity 或 negative attestation 證明 fixed window 內零事件
- **THEN** symbol MUST 保留，`div_cash_yield` 依既有 sparse-event/PIT 規則處理

#### Scenario: Dividend feather 不存在且無來源證據
- **WHEN** source file 不存在，且無法證明 fixed window 為零事件
- **THEN** readiness MUST NO-GO，不得把它自動分類為零事件或 structural financial exclusion

### Requirement: Preregistration amendment 必須先於 started 與 fit
系統 SHALL 在任何 model fit、score、outcome 讀取或 Trial 28 `started` 前，凍結 dependency report、eligibility artifact、audit GO、修訂後 preregistration、machine config與所有 SHA。Ledger lock 內 MUST 驗證 MVP current count=27、預定 trial id 不存在、沒有 financial screen started/fit marker、所有 fingerprint 相符且舊 full T1 evidence bytes 未改。

#### Scenario: Started 前完成 amendment
- **WHEN** 所有 outcome-blind artifacts 已凍結，MVP count 仍為 27 且無 started/fit marker
- **THEN** 系統 MAY 將同一封閉候選交回既有 Trial 28 lane；本 amendment 不增加 trial count，計數只在後續原子 started 時 27→28

#### Scenario: Started 後嘗試改 retained set
- **WHEN** Trial 28 已有 started、fit marker、score 或 outcome access 後又改 eligibility／dependency identity
- **THEN** 系統 MUST fail closed；該變更必須成為新 candidate／新 trial，不得覆寫或重跑 Trial 28

### Requirement: 報告必須誠實標示 estimand 與 full T1 狀態
所有 Trial 28 readiness、audit、run config 與後續結果 SHALL 將 target population 標為 `TEJ source-covered mid_small`，並包含 `full_t1_status="no_go_unchanged"` 及舊 evidence backlink。系統 MUST NOT 宣稱結果代表完整 mid_small、full T1 已通過或可直接形成正式 T3 verdict。

#### Scenario: Dependency-scoped readiness 通過
- **WHEN** Trial-28-specific audit 為 GO，但 full T1 source closure 仍為 NO-GO
- **THEN** Trial 28 lane MAY 繼續，所有產物 MUST 同時保留窄化 estimand 與 full T1 NO-GO 聲明
