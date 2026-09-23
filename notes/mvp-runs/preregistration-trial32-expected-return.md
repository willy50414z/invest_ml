# Trial 32 預期淨報酬迴歸預註冊

狀態：已凍結、尚未開始 training。試模計數固定為 `31 -> 32`。

本 trial 唯一候選為 Trial 31 的固定 28 欄搭配五 seed Huber LightGBM regression ensemble；target、walk-forward folds、每日 top-1% policy、select promotion gates、screen gates 與成本均不得在開始後更改。

Select gate 未全過前不得讀取 2022–2023 diagnostic outcome。即使 screen 通過，結果仍永久是 `not_a_formal_verdict=true`、`independent_confirmation=false`、`promotion_eligible=false`、`fdr_eligible=false`，不得替換 prospective T3-v2 serial 1。

Machine preregistration SHA-256：`3ab5d03fcdccb1855a58407a6b440e90739be31ad0e1a98ec2076914378fe9ad`。
