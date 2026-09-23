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

## Postmortem

### 失敗定義

Trial 32 是「未通過 select promotion」，不是執行事故，也不是證明預期淨報酬迴歸完全沒有訊號。
唯一失敗條件是 F2018 的 top-1% mean `y_net` 為 −0.28350%，使預註冊要求的三個 folds
全部嚴格大於零不成立。系統因此正確停在 `select_rejected`，未接觸 2022–2023 burned screen。

### 根因判讀

1. **極端尾端排序跨年度不穩定。** F2018 的 daily Spearman 仍為正（0.06042），但 top-1%
   `y_net` 為負；這表示模型可能掌握到微弱的整體相對排序，卻無法穩定辨識最值得交易的極端尾端。
   F2019、F2020 的尾端為正不能抵銷這個跨 regime 失敗。
2. **經濟邊際偏薄。** 2021 在 0.5% 成本後 expectancy 為 +0.5703%，成本提高至 1% 後只剩
   +0.0703%。雖然 stress expectancy 通過門檻，但緩衝很小，不足以支持把 select 的正結果視為穩健優勢。
3. **訊號到成交有明顯收縮，但不是 gate 失敗主因。** 2,007 個 positive daily-ranked rows 最終只有
   564 個可執行 entries、221 筆 filled trades。容量與持倉限制會影響組合表現；然而失敗發生在
   walk-forward top-tail gate，早於 2021 portfolio，因此不能把失敗歸因為單純成交率問題。
4. **現有 28 欄資訊較適合方向判別，不足以穩定估計報酬幅度尾端。** 這是由跨 fold 表現推導的
   工作假說，不是已證實的因果結論；Trial 32 沒有解鎖 screen，也沒有新增 outcome 證據可進一步確認。

### 哪些部分有效

- Outcome-blind preflight、exactly-once ledger、purged walk-forward 與 select gate 都依設計運作。
- 2021 select 的交易數與兩個成本 expectancy 條件均通過，顯示此方向不是零訊號。
- Fail-closed 成功保護 burned screen：`diagnostic_outcome_accessed=false`，沒有為了救結果事後調整
  top fraction、Huber 參數、seed、feature 或門檻。

### 決策與下一步

- 封存 Trial 32；不得在相同資料、特徵與 target 上事後 sweep top fraction、模型參數或 gate，亦不得
  以改名方式重跑同一假說。
- Trial 31 保留為目前最強的 development baseline，但它仍是 burned-screen candidate，並非獨立確認、
  正式 booked verdict 或可靠的 production model。
- 下一個模型 trial 只有在加入真正新增的 PIT 資訊時才合理，例如月營收 surprise／acceleration、
  財報 surprise，或同業相對 revision。屆時應固定既有 target、ranking 與 gates，以便將差異歸因於
  information gain，而不是事後調參。
- 若沒有足夠的新 PIT 資料，正確動作是等待 prospective T3-v2 的新資料與正式裁決，不繼續消耗
  已使用過的 development／burned windows。

### 證據限制

Trial 31 與 Trial 32 的已觀察績效來自不同時間窗與不同決策階段，不能直接用 headline return
做同窗勝負比較。此 postmortem 只支持「Trial 32 未達 promotion robustness」與「Trial 31 仍是目前
最強 development baseline」；不支持任何模型已取得獨立、可上線的可靠性。
