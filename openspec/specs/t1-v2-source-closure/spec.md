# T1-v2 Source Closure 規格

## Purpose

定義 T1-v2 在外部來源補齊、PIT 驗證、隔離 materialization、雙 inventory 守恆與一次性 canonical 執行前必須滿足的 fail-closed 契約，確保來源關閉流程不讀取 outcome、不改寫既有研究證據，也不越權啟動 Trial 28。
## Requirements
### Requirement: Source closure 必須保存雙 exact-set 守恆
系統 SHALL 從既有 hash-bound T1-v2 evidence 分別建立 remediation 與 temporal applicability inventory；前者 MUST 保存 v1 的 186 個 `(symbol, source, reason)` identity，後者 MUST 保存 frozen 300 與 required-source applicability identity，且不得以其中一份取代另一份。

#### Scenario: Baseline 重建成功
- **WHEN** baseline、frozen universe、source reconciliation、applicability 與 remediation artifacts 的 schema、路徑及 SHA-256 均符合既有契約
- **THEN** 系統輸出兩份獨立 inventory、各自的 exact-set digest、分類統計與交集／差集，並能重現當前 remediation 61 筆與 applicability 62 筆 blocker

#### Scenario: 兩份集合被錯誤合併
- **WHEN** producer 遺失只存在於 applicability 的 identity、把既有 holding residual 自動當 applicability exemption，或只以 blocker 總數判斷完成
- **THEN** validator MUST fail closed，且 source acquisition、materialization 與 canonical lane 不得開始

### Requirement: 外部來源 bundle 必須 immutable、可重放且不含秘密
系統 SHALL 將每次外部來源取得封裝為 append-only bundle，至少包含 source kind/version、exact query set、自然鍵、event/PIT 時鐘、credential-free request metadata、acquisition time、raw locator、row count、date range 與 content SHA-256；secret、token、cookie、連線字串及授權檔 MUST NOT 寫入 artifact。

#### Scenario: 合格的外部 snapshot
- **WHEN** raw response 或使用者提供的合法 export 能由 manifest 獨立定位、hash 驗證並以固定 adapter 重放
- **THEN** 系統接受該 bundle 進入 source-specific schema validation，但尚不得因檔案存在就視為 coverage 已修復

#### Scenario: 來源不可重放或洩漏憑證
- **WHEN** bundle 缺 exact query、自然鍵、時間語義或 content hash，或 artifact 內出現 credential material
- **THEN** 系統拒絕 bundle、不得 materialize，並輸出 `source_bundle_invalid` blocker

### Requirement: 財報資料必須保留來源提供的 PIT 公告時鐘
系統 SHALL 對 financial statements 與 financial ratios 分開驗證 exact 24 檔 acquisition set 與 lifecycle 後各 23 檔 applicable set；合格 row MUST 以 `(company_id, period_end_date)` 為既有自然鍵，並具有來源直接提供且非空的 `announce_date`。

#### Scenario: 財報 export 含公告日
- **WHEN** 合法來源 snapshot 對 exact set 提供可驗證的 period、數值與原始公告日，且轉換後兩張表的自然鍵唯一
- **THEN** 系統分別產生 statements／ratios projection、PIT ordering checks、coverage interval 與 SHA-256，並允許進入隔離 staging

#### Scenario: 只有 FinMind date 或財報期間
- **WHEN** 候選資料沒有公告欄位，或只能取得 API retrieval time、period end、法定期限或推估發布日
- **THEN** 系統 MUST NOT 合成 `announce_date`，該 symbol/source 維持 `schema_insufficient` 或 `pit_clock_unavailable`

#### Scenario: 重編資料無法還原當時可見值
- **WHEN** 同一 period 的歷史 revision 無法依公告時間排序，且來源只留下目前最新值
- **THEN** 系統標記 `revision_history_unknown` 並 fail closed，不得把最新值視為歷史時點可見值

### Requirement: Daily 與 cadence source 必須使用來源專屬證據
系統 SHALL 對 holding、chip、lending 與 broker 各自使用既有自然鍵、effective interval 與 negative-attestation 規則；不得擴共同 whitelist、插值、前後填值或以另一來源的缺席證據代替。

#### Scenario: Holding closure
- **WHEN** 系統處理 14 個 applicability symbol 與 13 個 remediation blocker
- **THEN** 系統分別核對 positive rows、cadence／揭露義務與 exact effective interval，並保留既有 42 筆 holding residual manifest 的原始語義

#### Scenario: Chip authoritative backfill
- **WHEN** `1585` 或 `1814` 的 authoritative raw source 提供可綁定 `(company_id, date)` 的 non-null 值
- **THEN** 系統只回補 exact keys 並驗證 DB／feather projection；現有 raw 與 feather 同為 NULL 不得單獨構成 backfill 證據

#### Scenario: Lending window-zero activity
- **WHEN** `1342` 在其 tradable overlap 沒有 lending rows，但 raw source 能證明該 exact window 為零活動
- **THEN** 系統產生 window-bound negative attestation；2017 年窗外單筆資料不得被當成該 attestation

#### Scenario: Broker source-side absence
- **WHEN** `1592` 在 2021-06-30 至 2021-12-31 的適用交集沒有 broker rows
- **THEN** 系統只接受該 symbol/window 的 source-side negative attestation，且 MUST NOT 擴充既有 structural absence allowlist

### Requirement: Materialization 必須隔離、限縮且可回復
系統 SHALL 先在隔離 staging 驗證 validated rows，再以 source-scoped transaction 或 generation 寫入；before/after evidence MUST 證明只有 manifest exact keys 被改變，DB 與 feather 的 canonical projection 完全一致。

#### Scenario: Exact-set materialization 成功
- **WHEN** staging 通過 schema、自然鍵、時間範圍、row identity、PIT 與 duplicate checks
- **THEN** 系統記錄 before/after projection hash、transaction/generation identity 與 materialized output hash，完成後才允許 active pointer 指向新資料

#### Scenario: 發生集合外漂移或部分寫入
- **WHEN** 300 檔以外、manifest 以外或既有合格 row 發生未宣告變更，或 DB／feather projection 不一致
- **THEN** 系統回復前一 active generation／transaction、保留失敗 evidence，且不得重建 GO preflight

### Requirement: Source closure 必須 outcome-blind 且 prospective
系統 MUST 在 source acquisition、qualification、materialization、applicability、remediation 與 preflight 全程維持 `holdout_look=false`，不得讀 screen outcome、模型分數、CAGR、勝率、期望值、報酬率或回撤來選來源、欄位或 disposition；所有新產物 SHALL 使用獨立 prospective generation 並 backlink 既有 hashes。

#### Scenario: Outcome-blind closure
- **WHEN** source closure 完成或仍有 blocker
- **THEN** artifact 明示 `holdout_look=false`、trial count before/after 均為 27，且舊 T1-v1、20260910Z NO-GO 與 trial ledger bytes 未被覆寫

#### Scenario: 程序嘗試讀取 outcome
- **WHEN** 任一 closure step 載入 outcome 欄位、strategy metric 或 model result 來決定 source/disposition
- **THEN** 系統 MUST 在 publish 前停止並記錄 `outcome_boundary_violation`

### Requirement: 不確定來源證據必須 fail closed
系統 SHALL 使用封閉 disposition taxonomy 區分 `resolved_positive_data`、`resolved_negative_attestation`、`not_applicable` 與各類 blocker；證據爭議可交 consultant 唯讀審核，但 consultant 無法使用或無法維持既有標準時 MUST 保留 blocker。

#### Scenario: 外部來源不可取得
- **WHEN** exact set 的合格 export／官方 snapshot 在既有授權與公開端點下不可取得
- **THEN** 系統輸出單一 machine-readable blocker，列出 exact symbols/sources、已嘗試來源、回應 hash、缺少的契約欄位與下一個合法輸入，不得反覆重試或降低證據門檻

#### Scenario: Consultant 支持現有證據
- **WHEN** consultant 對具 hash-bound raw evidence 的爭議作出可機械化、符合既有標準的 disposition
- **THEN** 系統記錄 ruling locator/hash 與 consumer rule，並以 mutation test 證明範圍只限該 exact identity

### Requirement: T1-v2 preflight 與 canonical 執行必須維持一次性邊界
系統 SHALL 在雙 inventory 重建、source/materialization reconciliation 及完整測試通過後執行可重跑的 outcome-blind full T1-v2 preflight；只有 GO preflight 的完全相同 fingerprint、clean worktree 與可用 artifact storage 才能啟動唯一一次 canonical T1-v2。Full T1-v2 的 preflight／canonical 狀態與 Trial-28-specific readiness SHALL 使用不同 schema、artifact 與 consumer；full T1 NO-GO 不得被改寫為 GO，也不得將未被 Trial 28 使用的 source blocker傳播成 Trial 28 的否決條件。

#### Scenario: Full T1 preflight 仍為 NO-GO
- **WHEN** 任一 full T1 remediation blocker、applicability blocker、hash drift、coverage、warm-up、NaN、leakage、training feasibility 或 storage prerequisite 未通過
- **THEN** 系統寫入單一 full T1 preflight blocker並停止該 lane，不 fit、不 publish、不寫 readiness ledger，也不啟動 full T1 canonical；獨立的 Trial-28-specific lane MUST 只依自己的 dependency report判斷，不得藉此重解釋 full T1 結果

#### Scenario: Full T1 preflight GO 後 canonical 成功
- **WHEN** canonical input fingerprint 等於最後一次 full T1 GO preflight、ledger backup 已驗證且一次性 checkpoint 尚未消耗
- **THEN** 系統執行 frozen 300 canonical run，原子發布 v2 report/provenance/readiness outcome，並驗證 `holdout_look=false`、300 accounting、backup 與 ledger intent

#### Scenario: Canonical 前後出現漂移或失敗
- **WHEN** fingerprint 漂移、run id 已存在、publish 不完整、ledger 不一致或 canonical process 失敗
- **THEN** 系統停止並寫 blocker，MUST NOT 自動 retry、覆寫 run 或重解釋舊結果；Trial-28-specific artifact MUST NOT 被冒充為 full T1 修復證據

### Requirement: Canonical 通過只能解除既定 parent 前置封鎖
系統 SHALL 只在 full T1-v2 canonical 為 `clean_pass` 或 `qualified_pass` 且 report、provenance、ledger、backup 全部驗證成功後，發布該 full T1 lane 原有、指向 `reopen-mvp-pit-financials` 7.4／8.1 的 machine-readable handoff。另行建立的 Trial-28-specific readiness MAY 在沒有此 handoff時依其實際 dependency closure獨立解鎖 Trial 28，但 MUST backlink並保留 full T1 NO-GO，不得冒充此 canonical handoff。

#### Scenario: Full T1 parent handoff 成功
- **WHEN** full T1-v2 canonical 通過且 MVP trial count 仍為 27
- **THEN** full T1 handoff 解鎖原 parent 的 MinIO recheck 與 outcome-blind financial audit，但不自動執行 audit、preregistration、model fit 或 Trial 28

#### Scenario: Trial-28-specific readiness 獨立通過
- **WHEN** full T1 canonical 未通過，但 Trial 28 的實際依賴、固定 financial eligibility、audit與 started 前 guard 全部通過
- **THEN** Trial 28 MAY 依獨立 handoff繼續；full T1/T3 artifacts、雙 inventory、blockers與 status MUST 維持原值

#### Scenario: 禁止改寫 parent 研究契約
- **WHEN** 任一 full T1 或 Trial-28-specific handoff 產生
- **THEN** 系統保留 parent 已固定的單一模型變體與四個基本成功條件：勝率 >40%、淨期望值 >0、淨總報酬率 >20%、最大回撤絕對值 <30%，不得新增 gate 或以診斷指標取代它們
