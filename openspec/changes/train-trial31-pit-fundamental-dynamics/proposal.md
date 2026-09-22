## Why

Trial 29 證明「11 個價量欄＋4 個財務水準＋股利殖利率」在已燒過的 2022–2023 screen 可通過四個基礎條件，但它不是獨立確認；Trial 30 又在讀取 historical OOT 後因執行錯誤終止，因此既沒有新的績效，也不能重跑。另一方面，資料庫與 Feather 已有 66 個 PIT 財報欄位，Trial 29 實際只消費其中 4 個比率，仍可用事前封閉的財務動態欄位檢驗「公告後獲利品質／成長／現金與負債變化」是否能形成另一個模型，而不必停到約 2028 年。

## What Changes

- 新建獨立的 `financial-dynamics-trial31` 研究身份；不修改、不重訓 Trial 29，也不更換已封存的 T3-v2 候選。
- 先做 outcome-blind 欄位與 PIT 可行性稽核，核對 DB／Feather、`announce_date`、季度鍵、有限值與缺值率；沒有資料缺口即自動繼續，只有契約性問題才 fail closed。
- 固定 Trial 31 為單一 LightGBM 五 seed ensemble，沿用 Trial 29 的 16 欄，再加入 12 個事前指定的財務動態欄；禁止執行後換欄、調參、改 universe 或重跑。
- 固定新增欄位為 `roa`、`gross_margin`、`operating_margin`、`op_income_growth`、`net_income_growth`、`cash_flow_ratio`、`debt_ratio`、`interest_coverage` 八個 PIT 水準，以及 `roe`、`gross_margin`、`operating_margin`、`debt_ratio` 四個相鄰季度差分。
- 沿用 Trial 29 的 train／select／screen、mid-small PIT universe、成本與交易政策，讓結果可比較；2022–2023 明確標為 burned diagnostic screen，不得宣稱獨立確認或正式 verdict。
- 成功判斷只使用四個基礎條件：勝率 >40%、每筆淨期望值 >0、累積淨報酬率 >20%、最大回撤幅度 <30%；其它統計只作診斷，不增設 gate。
- 排除已在 2026-09-02 內圈 A/B 測過且無可分辨增益的借券／集保／分點欄位；分點在 2015–2020 的有效覆蓋為 0%，不得混入本 trial。
- 產出預註冊、append-only 執行事件、模型／資料／欄位 manifest、績效結果與繁體中文研究文件；任何開始 outcome access 後的錯誤均記為 terminal，禁止原 identity 重跑。

## Capabilities

### New Capabilities

- `trial31-financial-dynamics-evaluation`: 規範 Trial 31 的欄位稽核、PIT 特徵、封閉訓練、一次性 diagnostic screen、四條件判斷與耐久證據。

### Modified Capabilities

- 無。

## Impact

- 主要影響新的 `invest_ml/feature/trial31_financial.py`、Trial 31 train driver、對應測試、`notes/mvp-runs/` 與 `docs/02`、`docs/04`、`docs/05`、`docs/06`；已封存的共用 `enrich.py` 保持逐 byte 不變。
- 唯讀使用既有 `public.financial_statements`、`public.financial_ratios` 及其 Feather；不回補、不改寫 DB，也不依賴 FinMind、Goodinfo 或 TEJ CSV。
- Trial 31 是新的研究試模，不能補救 Trial 30，也不改變 prospective T3-v2 約在 2028 年才具備完整 future hold-out 的時程。
