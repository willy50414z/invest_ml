# 本 change 的實作慣例

- 所有文字檔以 UTF-8 無 BOM 寫入；繁體中文文件維持繁體中文。
- Outcome-blind 模組不得 import 或呼叫 labels、exit、realised return、portfolio、CAGR、model fit、score 或 Trial 28 outcome。
- Eligibility 只排除適用 membership/lifecycle span 內完全沒有合法 statements/ratios matched period 的 symbol；partial-quarter 或 partial-field NaN 必須保留。
- Full T1/T3 artifacts、雙 inventory、NO-GO 與既有 evidence bytes 不得改寫；Trial-28-specific artifacts 使用不同 schema 與路徑。
- Licensed raw TEJ 檔留在 repo 外；不得以 `drop_duplicates(keep="last")` 或未驗證 upsert 處理衝突。
- 任何 producer artifact 都採 canonical JSON（`ensure_ascii=False`、`sort_keys=True`、緊密 separators）計算 SHA-256；自身 digest 欄位計算時先排除自身欄位。
- 測試使用小型 in-memory/temporary fixtures；mock DB/IO 測試不能宣稱 live DB 整合已通過。
- Delegate 不修改 OpenSpec checkbox、`conventions.md`、DB、ledger、active pointer 或正式 evidence；這些由 primary 審核與執行。
- 優先沿用 `invest_ml/train/financial_audit.py`、`financial_workflow.py`、`financial_events.py` 與 `t1_v2_source_closure.py` 的既有例外、日期與序列化慣例。
- TEJ schema validator 必須逐欄對齊 `/home/willy/code/invest_lab/lib/invest_lab/tw_data_ingest/tej.py` 的 `FINANCIAL_COLUMNS` 36 欄與 `FINANCIAL_RATIO_COLUMNS` 29 欄（兩者包含年月、財報發布日、季別三個 identity 欄），不能只驗模型使用的 1／4 欄。
