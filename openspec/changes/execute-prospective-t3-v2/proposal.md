## Why

Prospective T3-v2 已完成不可變 candidate、family serial、cutover 與 future handoff，但目前仍停在
`waiting_for_future_holdout`；如果沒有獨立、可驗證且 fail-closed 的 execution 路徑，未來容易因人工
操作而提前讀取 outcome、重跑 judge，或讓 upload／booking 失敗變成另一個統計嘗試。現在先完成執行器、
測試與操作契約，才能在固定 447-session decision window 加 20-session tail 自然完成時一次執行，不再臨時
設計規則。

## What Changes

- 新增 outcome-blind readiness preflight：驗證 sealed candidate、cutover、handoff、remote exact-set、
  reservation、pinned commits 與正式 TWSE calendar；未滿固定 window/tail 時只回報
  `waiting_for_future_holdout`，不得讀 realised outcome。
- 新增單一 coordinator 的 prospective execution state machine，從既有 preparation ledger 與 reservation
  接續 `ready -> outcome_access_started -> adjudicated_unbooked -> booked_pass|booked_fail`，禁止第二個
  serial、換窗、換 seed、換模型或自動重跑 judge。
- 固定以 Trial 29 sealed producer 產生 decision-window offered scores 與 PIT/source/universe fingerprints，
  只呼叫一次 pinned `adjudicate_external_portfolio_v2`（B=10,000、seed=29、one-sided
  `net_total_return`）。
- 將勝率、期望值、淨總報酬與最大回撤四個基礎條件和 online-FDR verdict 分開記錄；兩者無論通過或
  失敗都消費既有 serial 並留下 terminal record。
- 在 judge 回傳後先原子落盤 immutable local verdict package，再做 remote exact-set read-back 與 registry
  booking；只有 hash-identical upload／booking reconciliation 可續作，不得再次計算 p-value。
- 對 zero signal、source/PIT gap、family conflict 或 outcome access 後例外建立 append-only terminal
  incident，並同步研究紀錄與專案文件。

## Capabilities

### New Capabilities

- `prospective-t3-v2-execution`: 定義 sealed future handoff 的 readiness、唯一一次 outcome access／judge、
  durable verdict、booking reconciliation 與 terminal evidence 契約。

### Modified Capabilities

無。

## Impact

- `invest_ml/train/`：新增正式 TWSE calendar 具體化、readiness preflight、single-writer execution driver
  與 append-only future ledger。
- `invest_ml/adjudicate/`：完成 v2 response／verdict package 驗證及既有 reservation booking adapter。
- `tests/`：新增 calendar boundary、outcome isolation、exactly-once、incident、durability 與 reconciliation
  測試；正式 outcome 不作為一般測試 fixture。
- `evidence/t3-v2-prospective/`、`notes/t3-v2/`、`docs/`：新增 future execution 與最終裁決證據，保留
  legacy T3 與既有 cutover bytes 不變。
- 外部依賴維持 sealed `invest_lab@e7daef9c08901e851b32c80fd87c98b356713c9d`、現有 MinIO 與
  registry；不新增模型、特徵、資料供應商或統計 family。
