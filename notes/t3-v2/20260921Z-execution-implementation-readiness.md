# Prospective T3-v2 execution implementation readiness

日期：2026-09-21

## 結論

Future execution程式已備妥，但future holdout尚未ready。真實status仍為
`waiting_for_future_holdout`、`outcome_access_permitted=false`；正式`execute`會在開啟任何outcome source前
exit 2。沒有讀prospective outcome、沒有呼叫正式judge、沒有新p-value、沒有booking，Trial count仍為29。

## 已完成

- 逐一重驗candidate、cutover、handoff、preparation ledger、remote exact-set與serial 1 identity。
- 只接受`TWSE_official_sessions/v1` date-only calendar；467個sessions未滿不得materialize ready window。
- Future membership依sealed prior-year turnover 151–450名規則推導，再與固定財務eligibility set交集；不沿用
  2023名單。
- Outcome-blind producer只讀到decision end；先append`outcome_access_started`與judge-call receipt，才載入
  forward market/tail。
- 正式judge硬鎖B=10,000、seed=29、one-sided `net_total_return`及Trial 29 portfolio policy，最多一次。
- Raw result先形成fsync＋atomic rename的closed verdict package，再做MinIO exact-set與registry booking；
  reconcile沒有judge入口。
- 四個基礎策略條件與online-FDR／promotion分開保存；outcome後例外寫不可重試terminal incident。

## 驗證結果

- 聚焦套件：`299 passed`（含`booked_pass`／`booked_fail`終態不可互換的回歸測試）。
- 完整研究套件：`1494 passed`。
- OpenSpec strict validation通過；所有本輪文字檔可用UTF-8解碼且無BOM。
- Holdout audit：`notes=clean`、`code_windows=clean`、`unclassified_count=0`；四個legacy面仍維持
  `unverifiable`，沒有被本次實作洗白。
- 真實`execute`在目前狀態於讀取outcome前exit 2；沒有新增judge call、p-value或booking。

## 目前唯一下一步

等待boundary `2026-10-21`起447個decision sessions加20個tail sessions自然形成。平時只執行：

```bash
.venv/bin/python -m invest_ml.train.t3_v2_execution status
```

不得人工猜end、用個股價格日期union取代官方calendar、縮窗、換seed／model或建立第二個family。
