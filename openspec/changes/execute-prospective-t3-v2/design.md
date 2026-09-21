## Context

Preparation change 已把 Trial 29 candidate、successor parity、judge v2、MinIO exact-set、registry
reservation 與 cutover 封存完成。不可變根為：

- candidate SHA-256 `0d78e28f514e1a5db597d1033be1f9b64adb2665e50dfbdad1a4b3b64be2dd27`；
- cutover SHA-256 `4eead46fa3180d19b01e44f272433d3213834fed0040a3a992c29e716da80a5d`；
- reservation `extpf::trial29::prospective-t3-v2::r1`（serial 1）；
- boundary `2026-10-21`、decision sessions `447`、tail `20`；
- judge `invest_lab@e7daef9c08901e851b32c80fd87c98b356713c9d`、B=10,000、seed=29。

目前 `start/end/tail_end` 尚未具體化，因未來正式交易日尚未自然形成。既有 preparation driver 故意
沒有正式執行入口；本 change 要先把未來執行路徑做好，但不能讓「程式已完成」等同「可以提前裁決」。

## Goals / Non-Goals

**Goals:**

- 以 outcome-blind readiness 把 sealed calendar rule 機械具體化，未滿 window/tail 時保持無副作用等待。
- 只讓單一 coordinator、既有 reservation 與一次 judge call 進入正式執行。
- 將 causal offered-score production 與 forward market outcome materialization 分隔，先驗證前者，再留下
  `outcome_access_started` durable event 才讀後者。
- judge 結果先原子落盤並鎖定 hash，再做遠端上傳與 booking；中斷後只能重送相同 bytes。
- 同時保留四個基礎策略條件、online-FDR 與 promotion 三種不同語義。

**Non-Goals:**

- 不重新訓練、refit、調 threshold、改 feature、補另一個模型或比較任何變體。
- 不把 2022–2023 parity、legacy T3 或等待期間資料當成新的正式證據。
- 不因 zero signal、coverage、績效、例外或作業延遲改窗、延長窗、換 seed 或建立新 family。
- 不在 readiness 工具中讀取 forward return、label、trade ledger、equity、p-value 或績效指標。

## Decisions

### 1. Readiness 與 execution 使用兩個明確入口

`status`／`preflight` 只讀 sealed artifacts、remote metadata、registry identity與 date-only calendar。它每次從
同一 boundary、N 與 tail 重算 concrete window，但只有在第 467 個正式 session 已存在時才可產生一次
immutable `window-materialization.json`，並建立 future ledger 的首筆 `ready` event。未滿時只輸出暫存
status，不改既有 seal、state ledger 或 reservation。

`execute` 必須讀到已提交、hash 正確的 materialization 與 `ready` event，否則在載入任何 outcome source
前停止。選擇兩入口而非單一自動命令，是為了讓日常監看無法誤觸正式 judge。

替代方案是用資料庫最大日期直接判定；這不能證明中間沒有休市／缺日，也無法保存 calendar identity，
因此不採用。

### 2. Calendar 只接受 date-only、可追溯的正式 TWSE session snapshot

新增 calendar adapter，輸入必須是遞增、唯一的正式 TWSE session dates，並保存來源契約、取得時間、
raw/normalized SHA-256 與涵蓋範圍。materialization 以 boundary 起第一個 session為 start、第447個為 end、
第467個為 tail_end；不得以 signal 或價格 row 存在與否補／刪 session。calendar snapshot 本身不得包含
OHLCV、return 或 label。

若當下沒有符合 `TWSE_official_sessions/v1` 的來源，preflight 回具名 calendar blocker並繼續等待；不得
fallback成個股資料日期 union。

### 3. Offered payload 在 outcome access 前封存

sealed producer 只可讀每個 decision timestamp 當時可得的 price/chip/financial PIT inputs，使用原始五個
LightGBM bytes、16-feature順序、missing policy、threshold、universe與 tie-break，輸出完整 447-session
offered-score payload及 source/PIT/universe fingerprints。它不能輸出 realised return或挑選績效較佳的日子。

payload 與 execution request 通過 closed-schema、causal cutoff、exact window、hash與 remote candidate
identity驗證後才可繼續。零訊號或 source/PIT gap 會產生 terminal incident並消費此 lineage 的執行機會，
而不是打開另一個模型或窗。

### 4. `outcome_access_started` 必須先於 market payload

coordinator 取得單一 writer lock並再次驗證 registry reservation仍是同一 serial後，原子 append
`outcome_access_started`，才可 materialize forward market frames、trade outcomes與呼叫 judge。正式 judge
函式封裝為 one-shot guard；ledger 已有該 event或 judge-call receipt 時，任何一般 execute 都拒絕。

測試使用 synthetic fixture與明確 diagnostic injection，不使用 prospective window真實 outcome，也不能把
測試 iteration count的結果送進正式 artifact／booking。

### 5. Local immutable verdict 先於 upload 與 booking

judge 完成後，coordinator 在暫存目錄建立 closed exact-set：request、offered scores、market fingerprints、
raw result、trade ledger、daily equity、null configuration/iterations、metrics與manifest。所有檔案 fsync後以
atomic rename發布，manifest hash寫入 `adjudicated_unbooked` event。只有這個發布成功才可連線 MinIO 或
registry booking。

若 judge 開始後在 durable package前失敗，寫獨立 append-only terminal incident；future state不偽造下一個
合法狀態，reservation也不得另建或重用來重算。

### 6. Upload 與 booking 是可冪等的兩段 reconciliation

remote verdict prefix固定使用 seal中的 expected namespace加 manifest SHA；上傳後逐檔 list/stat/download
驗 hash並要求 exact-set。`book_external_portfolio`只接受已落盤 raw result、既有 reservation與 sealed
window hash。booking成功後保存 final response並依 online-FDR append `booked_pass`或`booked_fail`。

中斷重啟只能讀 immutable package重試 upload或 booking；若 local、remote或 registry任一 hash不一致，
fail closed並寫 incident，絕不重呼 judge。

### 7. 裁決語義保持分離

`basic_strategy_success`只由 raw values嚴格判斷：win rate > 40%、expectancy > 0、net total return > 20%、
max drawdown magnitude < 30%。online-FDR獨立決定 `booked_pass|booked_fail`；promotion只有兩者皆真。
報告必須同列 raw metrics、四個布林、p-value、FDR與promotion，避免把統計 gate誤稱第五個基本條件。

## Risks / Trade-offs

- [正式 calendar 來源尚未涵蓋完整 tail] → preflight只回等待／具名 blocker，不猜日期、不使用價格資料補日。
- [兩年後 runtime 或 DB schema漂移] → 所有 pinned identity與 closed-schema在 outcome access前重驗；不相等即
  terminal incident，不臨時升級後重跑。
- [B=10,000 portfolio replay耗時或中途中斷] → outcome access前做 synthetic full-contract測試與容量估算；
  正式 call仍只允許一次，不能用 checkpoint改變統計 identity。
- [judge完成但上傳／booking失敗] → local immutable package先落盤，reconcile只傳相同 bytes。
- [zero signal或PIT缺口使 reservation無正式 p-value] → 保存 terminal incident與 serial，不用新窗／family
  「補考」；這是 prospective discipline 的必要成本。

## Migration Plan

1. 先實作並測試 calendar adapter、readiness、future ledger與所有 sealed identity checks；此階段正式入口仍
   fail closed。
2. 實作 offered producer、v2 request/result validators、one-shot coordinator、immutable package、storage與
   booking reconciliation，全部以 synthetic／burned parity fixtures驗證。
3. 更新操作文件與 outcome-blind status命令；在 window/tail 未完整期間只允許執行 status/preflight。
4. 第467個正式 session形成後，提交唯一 materialization與 `ready` evidence，再由 clean committed repo執行
   一次正式 run。
5. 若結果已落盤但外部副作用未完成，只執行 reconcile；若出現 terminal incident，保留既有 serial並停止。

Rollback只適用於 outcome access前尚未發布的暫存檔。`ready`、`outcome_access_started`、verdict package、
remote objects與 registry terminal record一經提交均不可刪除或覆寫。

## Open Questions

無。實作時若正式 TWSE date-only來源無法滿足契約，依規格回 calendar blocker，不以人工選擇替代來源。
