# Trial 30：frozen Trial 29 的一次性 historical OOT

狀態：已預註冊、尚未讀取 outcome。Trial ID 為
`financial-levels-trial30-historical-oot`，試模計數固定為 `29 -> 30`。

本次只回答一個問題：Trial 29 已凍結的五模型算術平均 policy，在較晚的
`2024-04-01～2026-07-27` 是否仍同時通過四個基礎經濟條件。正式執行直接驗證並載入 committed
bundle，不得重新 fit、不得重算 q99、不得改模型、feature、日期、tier、slots 或成本。

唯一成功條件使用未四捨五入 raw values：

1. 勝率 `> 40%`；
2. 每筆淨報酬期望值 `> 0`；
3. 組合淨總報酬 `> 20%`；
4. 最大回撤 magnitude `< 30%`。

四項全過才是 `completed_pass`。CAGR、逐年結果、1% 壓力成本、fill ratio、trade count 與 rank
diagnostics 只供解釋，不能改判。執行政策固定為 long、next-tradeable-bar、10 slots、0.5%
round-trip fee、5% stop、10% take-profit、20 sessions；右界不足完整 follow-up 的 offer 必須排除。

Universe 每年以前年完整年度 `price.value` 日均值排名 151–450，再與 frozen 861 檔財務 eligibility
交集；不沿用 2023 名單、不補位。財務資料依 `announce_date <= decision_time` backward as-of，並再套
單一 shift=1。Price panel warm-up 從 `2023-10-01` 開始；PIT source 另從 `2022-11-17` 載入，滿足
財報 500 天與股利 400 天的既有最低 warm-up。模型輸入固定 16 欄，label 永不進入模型輸入。

證據限制：預註冊時 legacy audit 為 `unverifiable`。本次是 `historical_oot`，開始後會使該 legacy
window 成為 `legacy_window_consumed=true`；它不是 clean certified hold-out、不是 p-value／online-FDR
verdict、不是正式 T3，亦不構成實盤 promotion。Prospective T3-v2 evidence 必須在執行前後逐 byte
相同，Trial 30 沒有寫入其 namespace 的權限。

正式執行上限為一次。ledger 必須依序形成
`preregistered -> outcome_access_started -> completed_pass|completed_fail|execution_failed`；一旦 durable
寫入 `outcome_access_started`，任何成功、失敗或例外皆不可修正後重跑同一期間。

Machine preregistration：`notes/mvp-runs/preregistration-trial30-historical-oot.json`，self SHA-256
`4165cbb7151b329b76965835e6ec43fe75da06abb22abe53ff3d554967b2d856`。
