## Why

2026-09-09 的唯一 canonical T1 300 檔 run 已依法 fail closed：已知 holding residual 完全吻合，但仍有 186 筆非 holding-only coverage violations、30/30 個 boundary warm-up failure，並使新增 run evidence 衍生一批尚未收口的 audit candidates。舊 run 不得重跑或事後改判；在準備財報新模型資料與 trial 28 前，必須先修復時間適用性、資料覆蓋與證據 freshness 契約，建立一條新的 prospective T1-v2 路徑。

## What Changes

- 新增 hash-bound temporal applicability manifest：保留 frozen 300/300 accounting，優先以 `exchange_listing_master`，並僅對 2026-09-02 使用者已裁示的 7 筆上市／10 筆下市 exact set 使用 `price_breakpoint`，判定每檔、每來源、每時窗是否適用；集合外不得用 price feather 循環證明未上市或已下市。
- 將 186 筆 violations 機械拆成「無交易時窗交集」、「來源尚未開始」、「窗內零活動」、「可回補缺料」、「已知 holding residual」與「不可驗證」；只有有證據的非適用範圍可退出 coverage denominator，未知仍維持紅燈。
- **BREAKING**：T1 boundary warm-up 改為逐 `(symbol, decision_date, feature)` 驗證 eligibility；晚上市標的在完成 warm-up 前不得 score/entry，但不再用全 universe 的最小 bars 將全部 30 個 feature 一次判死。
- 保留 `invest_ml.t1_full/v1` 與 20260909Z report 為不可變歷史；新增 `t1_full/v2` schema、獨立 run root 與一次性 prospective 執行契約。T1-v2 仍只允許既有 holding exact residual 導出 `qualified_pass`，不得產生假 `clean_pass`。
- 先解釋阻塞 artifact 所記「28 筆」與目前 fresh scan「31 筆」的計數漂移，再以刷新 export 的雙向 exact set 為唯一權威：15 筆 backup 與 1 筆 T1 report 維持 `unverifiable`、11 筆行號漂移重綁既有 clean 理由、4 筆 spanning file-hash drift 重新具結；不得補造 phantom classification。另補上 T1-full report 新出現的 4 個 shape-first closed paths，刷新 audit generation，但永久保留歷史 T3 六面 `unverifiable`，不藉分類取得 clean certification。
- T1-v2 通過後才解除 `reopen-mvp-pit-financials` 的下游封鎖，將執行權交回該 change 的 7.4/8.1；若 listing/source 證據、coverage 回補或 evidence exact-set 不足，自動寫 blocking artifact、停止且不花 trial 28，僅在需要改變既定證據標準時交 consultant。
- 同步修正 `docs/07`、`docs/README.md`、`task.md` 與 T1/result notes 中目前互相矛盾的 lending、T1 執行狀態與 blocker 描述。

## Capabilities

### New Capabilities

- `temporal-universe-applicability`: 定義獨立、可重驗、fail-closed 的 symbol/source/window 適用性證據與 coverage denominator 契約。
- `t1-v2-readiness`: 定義 eligibility-aware coverage、boundary warm-up、既有 holding residual 與一次性 prospective T1-v2 執行語義。
- `t3-run-evidence-refresh`: 定義舊稱 28／fresh scan 31 筆 candidates 的 exact-set reconciliation、4 筆 shape-first paths、immutable generation freshness 與 legacy-unverifiable 保留規則。

### Modified Capabilities

無。此 repo 尚無已發佈的 `openspec/specs/` capability；既有 change 的規格不回寫，由本 change 建立前置修復契約。

## Impact

- 主要影響 `invest_ml/train/t1_full.py`、`t1_smoke.py`、`coverage_gate.py`、新的 temporal applicability 產生／驗證器、`holdout_audit.py`、run-evidence export、對應測試與研究文件。
- 先驗證 repo 既有 listing-master 四份來源與已匯入 DB snapshot；只有所需 exact set 仍有缺口時才查已核准公開來源。產物必須本地 hash-bound，祕密與查詢憑證不得寫入 repo。若資料仍無法涵蓋所需 exact set，結果是明確 blocker，不是放寬 gate。
- 不讀 outcome、不訓練新模型、不執行 trial 28、不觸碰正式 T3 hold-out、不改 FDR/booking，也不刪除舊 T1 report、ledger backup 或原始研究證據。新 audit generation 驗證成功後，只依既有 generation 契約 GC 非 active 的衍生副本。
