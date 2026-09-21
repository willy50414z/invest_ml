## Why

Trial 29 雖在 2022–2023 screen 通過四個基礎績效條件，但該區間已被多輪研究與 Trial 28
事故後資訊反覆暴露，不能回答模型在較晚、未由本候選跑過的行情是否仍有效。現有資料已覆蓋
`2024-04-01～2026-07-27`，因此應在不重訓、不調參且不影響 prospective T3-v2 的前提下，立即做一次
historical out-of-time 評估，而非只等待約兩年的未來資料。

## What Changes

- 新增 Trial 30 單次 historical OOT 執行契約，固定使用已封存的 Trial 29 五模型、16 個 features、
  threshold、missing policy、PIT universe、成本與交易政策。
- 固定資料區間為 `2024-04-01～2026-07-27`；在 outcome access 前凍結日期、模型與四個成功條件，
  不得依結果移動日期、補跑變體或 refit。
- 只以未四捨五入的 raw metrics 判斷：勝率 > 40%、期望值 > 0、淨總報酬 > 20%、最大回撤幅度 < 30%。
- 建立獨立 Trial 30 append-only ledger、immutable result package與結果文件；明確標記為
  `historical_oot`，不是 clean certified T3 verdict、online-FDR booking或實盤 promotion。
- Trial 30 outcome access後，將legacy `2024-04-01～2026-07-27` audit明確更新為已消費／不得再作
  confirmatory holdout；不得用人工分類把新的真實讀取簽成clean。
- 保留既有 prospective T3-v2 candidate、reservation、future window與 evidence bytes 不變；Trial 30
  無論成功或失敗都不得修改、消耗或取代該 future experiment。

## Capabilities

### New Capabilities

- `trial30-historical-oot-evaluation`: 定義 frozen Trial 29 candidate 在 2024–2026 固定歷史區間上的
  單次、無 refit、四條件 OOT 評估與耐久證據契約。

### Modified Capabilities

無。

## Impact

- `invest_ml/train/`：新增 Trial 30 preflight、single-run driver、outcome-access guard與結果封裝。
- `invest_ml/adjudicate/`：重用既有 portfolio simulator／raw metric validator，但不呼叫正式 booking。
- `notes/mvp-runs/`、`runs/`：新增預註冊、append-only事件、result package與結果摘要。
- `tests/`：新增 frozen identity、window隔離、PIT cutoff、one-shot、四門檻與 T3-v2 non-interference測試。
- `docs/06-測試與裁決摘要.md`與legacy holdout audit：記錄 Trial 30 的實際結果、證據等級及該窗已被
  消費；同步`docs/07-缺料與阻塞問題.md`及`docs/README.md`既有H-1說明，不新增假的待修項。
