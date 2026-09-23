## Why

Trial 31 在固定 28 欄 PIT 特徵上仍使用二元目標 `1{label > 0}`，新增財務動態後雖通過開發性 screen，卻沒有明顯提高報酬天花板，且既有診斷顯示分類分數與實現報酬幅度、q99 內部排序及有限倉位配置並未對齊。下一步需要在不再擴張欄位自由度的前提下，直接訓練預測扣成本後報酬幅度的模型，驗證目標函數與每日選股政策是否能改善經濟結果。

## What Changes

- 新增 Trial 32 的單一、預註冊 LightGBM 預期淨報酬迴歸 ensemble，固定沿用 Trial 31 的 28 欄特徵與 native-NaN 政策。
- 以 next-bar、20-session、TP 10%、SL 5% 的 inner-loop `label_return` 扣除 0.5% 來回成本作連續訓練目標；裁決報酬仍只由 `invest_lab` 計算。
- 新增只使用 train 段的年度 walk-forward 診斷，最終模型在 2015–2020 重訓，2021 只用於固定每日橫斷面 entry policy。
- 以每日 eligible 股票的預測分數排名產生固定 top-1% offers，取代容易受年度分數分布漂移影響的全域 q99 門檻。
- 對 2022–2023 只允許一次 burned-window diagnostic screen；結果不得宣稱為獨立確認、正式 verdict 或 T3-v2 promotion 證據。
- 凍結五個 model bytes、feature order、資料與 row identity、target/policy、scores、entry masks、交易與診斷結果，並把本次正式模型計入 trial ledger。
- 不新增未稽核的估值、月營收、財報 statement、chip-extension 欄位，不改動 Trial 29 candidate、prospective T3-v2 seal、cutover 或 execution runtime。

## Capabilities

### New Capabilities

- `trial32-expected-return-evaluation`: 定義 Trial 32 的固定特徵、連續淨報酬目標、walk-forward／select／burned-screen 邊界、每日排名政策、一次性執行與耐久證據契約。

### Modified Capabilities

無。

## Impact

- 主要新增或修改 `invest_ml/feature/` 的 Trial-32 專屬 target／feature identity 接線，以及 `invest_ml/train/` 的 audit、fit、ranking policy、screen、artifact 與 CLI driver。
- 新增對應測試，涵蓋 PIT/shift、train-only fit、purge/embargo、每日 top-1% 決定性、ledger exactly-once、artifact exact-set 與 T3-v2 隔離。
- 同步更新 `docs/04-特徵.md`、`docs/05-模型.md`、`docs/06-測試與裁決摘要.md`；正式執行後才更新 `notes/mvp-runs/` 結果與必要的 `docs/07`／`docs/README.md` 未解事項。
- 沿用既有 LightGBM、pandas 與 invest_lab 依賴，不新增外部服務或跨 repo 寫入。
