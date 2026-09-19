# Trial 28：PIT 財務水準單一候選預註冊

狀態：已凍結、尚未 fit。試模計數固定為 `27 -> 28`。

本候選只在已燒過的 2022-02-01 至 2023-12-31 進行內圈篩選；無論結果如何，均不是正式裁決、clean hold-out 或 T3-v2 啟動授權。

目標母體固定為 `TEJ source-covered mid_small`；full T1 狀態固定為 `no_go_unchanged`，不得把本支線 GO 解讀成 full T1 已通過。

唯一 identity 由同路徑 machine config 完整保存：`mid_small` long、11 個價格特徵加五個 PIT 財務水準、五個 seed 的機率算術平均、select q99、10 slots、來回成本 0.5%。財務缺值維持 native NaN，不補值、不刪列、不建立替代變體。

成功必須由同一條 portfolio equity curve 同時嚴格通過：勝率大於 40%、每筆淨報酬期望值大於 0、整段淨報酬率大於 20%、最大回撤幅度小於 30%。CAGR、1% stress、交易數、fill ratio、年度切片與 rank 統計只作診斷。

Outcome-blind audit：`evidence/trial28_financial_eligibility_user_ruling/readiness.json`，sha256 `d59f10349c64b8d87a6af20a23ad52b291f2f98054c720181a01c2c02e3acae0`。
