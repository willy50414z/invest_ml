## Why

T1-v2 的 outcome-blind preflight 目前因來源證據不完整而 NO-GO：舊 186 筆 remediation ledger 尚有 61 筆 unresolved，temporal applicability 則有 62 筆 `missing_or_incomplete`，兩者不是同一份集合。若只補財報，holding、chip、lending 與 broker 仍會阻止已授權的 300 檔 canonical T1-v2，也無法合法解除財報模型與 Trial 28 的前置封鎖。

## What Changes

- 建立 outcome-blind、exact-set-bound 的來源補齊流程，分開處理 financial statements／ratios、holding、chip、lending 與 broker，不以共同 whitelist、插值或推測日期洗白缺口。
- 為外部原始資料定義 immutable snapshot、自然鍵、PIT 時鐘、來源範圍、hash 與可重放性契約；財報 `announce_date` 不得由 period end、法定期限、抓取時間或無公告欄位的 FinMind `date` 推導。
- 以既有 T1-v2 producer 重新產生 source reconciliation、temporal applicability、186 筆 remediation 與 preflight，分別驗證 61／62 兩套集合守恆並禁止 outcome access。
- 來源充分且 preflight GO 時，依既有授權只執行一次 frozen 300 T1-v2 canonical run；否則輸出單一 machine-readable blocker 並停止，不消耗 Trial 28。
- canonical 通過後只解除 `reopen-mvp-pit-financials` 至既定 7.4／8.1 resume point；模型欄位、四個基本成功條件與 Trial 28 仍由 parent change 管理，本 change 不新增 gate、不訓練新模型。

## Capabilities

### New Capabilities

- `t1-v2-source-closure`: 規範多來源 exact-set 取得、PIT／自然鍵證據驗證、materialization 對帳、T1-v2 preflight/canonical 分流，以及對 parent 財報研究線的 fail-closed handoff。

### Modified Capabilities

無。

## Impact

- 主要影響 `invest_ml/train/` 的來源稽核、T1-v2 reconciliation/remediation/preflight producer 與其測試。
- 新增的 manifest、blocker、run report 與 hash-bound evidence 僅寫入本 repo 的 `evidence/t1_v2_source_closure/`／notes 路徑；OpenSpec change 內保留歸檔快照，runtime active index 不依賴可移動的 change 目錄。可再散布的公開 raw snapshot 可隨 evidence 保存，授權 raw 檔則留在權限控管的 immutable 外部位置並只記 locator/hash。既有 T1-v1、legacy T3、trial ledger 與舊 artifacts 不覆寫。
- 可能需要使用者提供具合法存取權的既有 TEJ export，或經驗證的官方 filing metadata snapshot；憑證與授權資料不得寫入 repo。來源拿不到時，本 change 仍可完成可重放診斷與 blocker，但不得降低證據標準。
- 不修改 `invest_lab` 原始碼；必要時只透過既有 loader／ingest 介面讀取或 materialize 經驗證資料。
