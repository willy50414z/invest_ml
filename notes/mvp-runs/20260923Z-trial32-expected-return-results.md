# Trial 32 預期淨報酬迴歸結果

## 結論

Trial 32 的唯一正式 run 終態為 `select_rejected`。2021 select 的交易數、0.5% 成本期望值與
1% 壓力成本期望值均通過預註冊門檻，但三個 expanding walk-forward folds 並非全部具有正的
top-1% mean `y_net`：F2018 為負，因此不得解鎖 2022–2023 burned diagnostic screen。

本結果不是正式裁決，沒有 p-value、online FDR 或 booking；`independent_confirmation=false`、
`not_a_formal_verdict=true`、`promotion_eligible=false`、`fdr_eligible=false`。

## 固定身份與執行

- trial ID：`expected-return-trial32`
- 試模計數：`31 -> 32`
- 執行 commit：`c19018547dd9bf53b2c16ea97fb5074eff1ba65f`
- preregistration SHA-256：`3ab5d03fcdccb1855a58407a6b440e90739be31ad0e1a98ec2076914378fe9ad`
- preflight SHA-256：`e11bb91635d1cd2e6bae63c9cfd2da95b4ff5a1b140dab1214bbde075ba7566b`
- 執行狀態：`preregistered -> training_started -> select_rejected`
- 正式服務：`MemoryHigh=8G`、`MemoryMax=10G`、`OOMScoreAdjust=300`
- 執行時間：約 1 小時 58 分；memory peak 3.9G

## Walk-forward diagnostics

| Fold | Fit rows | Evaluation rows | Offered rows | Daily Spearman | Top-1% mean `y_net` | Gate |
|---|---:|---:|---:|---:|---:|---|
| F2018 | 579,968 | 189,747 | 2,034 | 0.06042 | **−0.28350%** | FAIL |
| F2019 | 787,226 | 187,119 | 1,989 | 0.06866 | +1.66629% | PASS |
| F2020 | 992,032 | 190,429 | 2,016 | 0.02424 | +0.76770% | PASS |

所有 fold 指標都是 development diagnostics；失敗條件是預註冊的「三個 folds 全部 `> 0`」，不得以
二比一多數、平均值或事後改門檻取代。

## 2021 select

| 指標 | 結果 | Gate |
|---|---:|---|
| Filled trades | 221 | `>= 100`，PASS |
| 0.5% 成本 expectancy | +0.5703% | `> 0`，PASS |
| 1% 壓力成本 expectancy | +0.0703% | `>= 0`，PASS |
| 三 folds top-1% mean `y_net` | 2/3 為正 | 必須 3/3，FAIL |

其他 select diagnostics：勝率 44.7964%、累積淨報酬 +11.3831%、CAGR 10.7103%、最大回撤幅度
17.0558%。Funnel 為 scoreable 190,799、positive daily-ranked 2,007、next-bar/full-followup entries
564、filled 221。

這些 select 數字不能取代 screen gates；因 promotion 失敗，沒有 screen scores、offers、entry masks、
trades、equity、raw screen metrics 或 gate evaluation 檔案。

## 耐久證據

- 結果 package manifest SHA-256：`325796618eaf803eda37f2e926c0934ccf3e282b549143cf66c5422f04438c0f`
- closed exact-set：22 個檔案，包含五個 LightGBM model bytes、walk-forward、select evaluation、
  preflight、資料／來源／universe identity 與 Trial 29/31 comparison；明確排除所有 screen-only 檔案。
- terminal event SHA-256：`6bc0f1aad3fbe83c76de7ee386a1628f9b7adff1f140971b3e38f81e31f3af0a`
- T3-v2 before/after artifact SHA-256 皆為
  `4872a775fa4c9bcb44e272b207953cfa682379743468d41715b77840d635deae`；tree root identity 皆為
  `be2965998fccf34ad214a98ebadc4faa8efc5299cb52c3e0063ae048f064ea79`。
- `diagnostic_outcome_accessed=false`，且 ledger 沒有 `diagnostic_access_started`。

完整機器證據在
[`../../evidence/trial32-expected-return/execution/`](../../evidence/trial32-expected-return/execution/)。
