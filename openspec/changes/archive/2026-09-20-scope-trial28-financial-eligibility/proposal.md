## Why

Trial 28 的封閉候選只使用 11 個 price 特徵、四個財務比率與一個股利特徵，但現行前置流程沿用 full T1 的全來源 readiness，導致 holding、broker、lending 與 raw chip 等未被模型使用的缺口阻塞研究。Outcome-blind 實測也顯示現有 TEJ DB 的財報鍵值與公告時鐘品質良好，但 `mid_small` 2015–2023 聯集 931 檔中仍有 70 檔完全沒有財報檔；應在 Trial 28 尚未開始、計數仍為 27 時，先把實際依賴、來源資格母體與排除規則凍結清楚。

## What Changes

- **BREAKING**：Trial 28 改走獨立的 dependency-scoped readiness，只檢查實際依賴的 price、凍結 universe descriptor、financial statements、financial ratios、dividends 與 execution/tradability clock；holding、broker、lending 不再具有本 trial 的否決權，raw chip 只在需要重建 descriptor 時才重新成為依賴。
- 建立 `financial_source_eligible_symbols/v1`：候選母體固定為年度 `mid_small` membership 與 outcome-blind 財報來源合格集合的交集；只允許排除適用期間內完全沒有合法財報列的 `structural_zero_coverage` 標的。
- 同一份 retained/excluded exact set、reason code、來源 SHA 與 descriptor SHA 必須在 Trial 28 `started` 前凍結，並一致套用於 train、select、screen、五個 seeds、q99 threshold 與 portfolio；不得補入下一順位標的、依 segment 重算或用績效決定排除。
- 零星季度或單欄缺值繼續保留 native NaN，不做 complete-case drop；無股利事件屬合法稀疏性，必須與 source file 遺失分開判斷，不得據此排股。
- 將現有 `public.financial_statements`／`public.financial_ratios` 的 outcome-blind 對帳納入正式 evidence：研究窗內 10,784 個鍵一一配對、公告日零不一致，四個必要比率 10,701/10,784 列同時非空；完整 audit 目前為 `data_feasibility_fail`，mid_small 缺 statements/ratios 各 70 檔、dividend source file 4 檔。
- 支援 TEJ licensed CSV 作為可選的 gap-only source bundle：保留外部 raw 檔、query metadata 與 SHA-256，正規化 UTF-8 BOM、欄名空白與日期格式後，先驗 natural key、公告時鐘、合併單季身分與 exact window，再決定是否 staging；不得直接以既有 importer 的 `drop_duplicates(keep="last")` 或 upsert 覆蓋繞過 fail-closed 驗證。
- `/data/tmp/TEJ_合併財務報表_單季.csv` 只作 schema fixture/evidence：其 6 列僅涵蓋 1101／1102／1103 的 2026 Q1–Q2，全部位於凍結 enrich window 外，不得作為研究 coverage 或 GO 證據。
- Trial 28 的 estimand 改為並明載「TEJ source-covered mid_small」；full T1/T3 的既有雙 inventory、NO-GO、holding/chip/lending/broker blocker 與 prospective T3-v2 義務永久保留，不因本 change 被刪除、轉綠或重解釋。
- 在任何 model fit、score、outcome 讀取或 `started` event 前完成 preregistration amendment；若 `started` 已存在則 fail closed，改母體必須成為新 trial，不得覆寫或重跑。

## Capabilities

### New Capabilities

- `trial28-financial-eligibility`: 定義 Trial 28 的實際依賴閉包、outcome-blind 財報來源資格母體、TEJ bundle 驗證、固定排除集合與 started 前 amendment／handoff 契約。

### Modified Capabilities

- `t1-v2-source-closure`: 保留 full T1-v2 source closure 與 canonical NO-GO 語義，但明確允許不依賴其全來源 handoff 的 Trial-28-specific readiness；不得把未使用來源 blocker 傳播成 Trial 28 的否決條件。

## Impact

- 主要影響 `invest_ml/train/financial_audit.py`、`financial_screen.py`、`t1_v2_source_closure.py`、財務 source bundle／TEJ adapter、universe descriptor/eligibility artifact、event ledger guard 與相關測試。
- 需修訂 `reopen-mvp-pit-financials` 的 preregistration、design/spec/tasks handoff，但保留既有歷史 artifact 與未執行狀態，不回寫 Trial 27 或舊 T1 NO-GO。
- 實作會新增 outcome-blind eligibility/audit artifacts與文件；licensed TEJ raw 必須留在 repo 外，只在 repo 保存不含秘密的 manifest、projection 與 hash。
- 不新增模型變體、不改四個成功條件、不讀 outcome、不啟動 Trial 28、不自動採購 FinMind，也不將 2026 TEJ sample 寫入研究 DB。
