# T3-v2 執行結果

最後更新：2026-09-21

## 最新狀態

下方 `candidate_identity_mismatch` 是 judge v1 的永久歷史結果，沒有被改判。Project owner 另行授權的
successor attempt 2 已用 judge v2 通過 byte-exact engineering parity；同一 frozen Trial 29 candidate
隨後完成 prospective preparation，現停在 `waiting_for_future_holdout`。Stable reservation為 serial 1，
boundary=`2026-10-21`、`N=447`、tail=20；尚無完整未來 session calendar，因此未讀 outcome、未執行
正式 judge或booking。最新 machine evidence見
[`../../evidence/t3-v2-prospective/`](../../evidence/t3-v2-prospective/)，摘要見
[`20260920Z-prospective-cutover-results.md`](./20260920Z-prospective-cutover-results.md)。

2026-09-21 已完成future execution implementation：官方date-only calendar、future membership、
outcome isolation、exactly-once judge、immutable verdict與reconciliation均已有程式及synthetic測試。真實狀態
仍是`waiting_for_future_holdout`，沒有正式outcome、p-value或booking；詳見
[`20260921Z-execution-implementation-readiness.md`](./20260921Z-execution-implementation-readiness.md)。

## judge v1 歷史結論

Trial 29 的 prospective T3-v2 preparation 已在 burned parity gate 終止，終態為
`candidate_identity_mismatch`。這不是資料缺口；新增或補抓資料無法解除。依事前章程，目前 candidate
不得進入 infrastructure preflight、storage upload、family reservation 或 cutover。

本次 replay 只使用已燒過的 2022–2023 screen 作工程 oracle，不計新 trial、不提供獨立確認、不形成正式
verdict，且未讀取 prospective outcome。

## 固定身份

- Trial 29 bundle commit：`406fb029c0b4b357df5105004c858a4aada85825`
- Candidate SHA-256：`969037d7b6af932df9b0af58137d97d7db20a7ad0d7c5a84504494655c959e04`
- Producer commit：`0c4c4fceb20d81822dddbcccef3df403e6a0b485`
- Judge commit：`28b0905bfc165cf9f0637123d982192e047d6d61`
- Parity result SHA-256：`22c1f2526cc0270cb2b563ac14ab8d64357dfed9dda706e9e3bfa46006fe5213`
- Terminal blocker SHA-256：`15c0f5d3c8075d631f78429eb0bc251f59cf62ee71e7f3f379982901dd2e2420`

## Replay 結果

| 項目 | Legacy | Judge | 嚴格 parity |
|---|---:|---:|---|
| offered rows | 1,025 | 同一 payload | — |
| trade count | 212 | 212 | 通過 |
| win rate | 0.4858490566037736 | 0.4858490566037736 | 相同 |
| expectancy | 0.013868144003286407 | 0.013868144003286405 | bytes 不同 |
| net total return | 0.291706934868887 | 0.29170693486888744 | bytes 不同 |
| max drawdown magnitude | 0.1186676128008749 | 0.11866761280087494 | bytes 不同 |

逐筆檢查顯示：symbol、entry time、exit time、gross return、net return 的差異筆數均為 0；notional 有
101／212 筆不同，最大絕對差為 `1.249000902703301e-16`。Daily equity 兩邊都是 467 筆，其中 357 筆
bytes 不同，最大絕對差為 `4.440892098500626e-16`。第一筆差異出現在 2022-02-09，legacy 為
`1.007359169361082`，judge 為 `1.0073591693610822`。

差異只反映 IEEE-754 浮點加總順序，沒有改變經濟語義；但事前章程明訂 trade ledger、daily equity 與
raw metrics 必須 byte-identical。因此 `trade_ledger=false`、`daily_equity=false`、`raw_metrics=false`，
不能在看到結果後改用 tolerance。

## 停止處置

- 已發布 hash-bound `result.json` 與 terminal `blocker.json`，並以 no-clobber 規則保護。
- 未 refit、未重算 q99、未改 threshold、fee、tie-break、window、membership 或 producer。
- 未執行 storage／registry preflight、candidate upload、family reservation 或 cutover。
- OpenSpec tasks 4.2～4.4 已完成；5.x～7.x 與 8.x 中依賴 cutover 的驗收不再執行；terminal evidence、文件與 legacy audit 收尾仍照規則完成。
- 若未來要採「數值等價」而非「byte-identical」，必須建立新的 OpenSpec change 與 candidate identity；
  本次結果永久維持失敗，不能回溯改判。

完整 machine evidence 位於 [`../../evidence/t3-v2/trial29-burned-parity/`](../../evidence/t3-v2/trial29-burned-parity/)。
