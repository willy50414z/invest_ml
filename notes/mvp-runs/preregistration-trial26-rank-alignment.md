# 預註冊 — trial 26：模型訊號在「當日實現報酬排名」中的位置

> 立約時點 **20260907Z**。**本檔必須在執行之前 commit**，否則「判準先於執行」不成立。
> 依據：codex 諮詢 `J1`–`J5`，director 已逐條回檔案驗證。
> 本檔刻意不寫展開式 ISO 日期於 hold-out 區間，理由見 [`README.md`](./README.md)。

## 定位（機器可讀）

```
purpose            = rank_alignment_diagnostic
not_a_verdict      = true
promotion_eligible = false
decision_use       = kill_or_motivate_objective_change
schema             = invest_ml.rank_alignment/v1
trial_count        = 25 -> 26
counts_as_trial    = true
```

**這不是免費的診斷。** 它會重新擬合五個模型、讀取它們在**已燒**評估窗上的新統計、
並用結果決定要不要改訓練目標——**實質上是一次 model-design look**，
`decision_use = kill_only` 那類標籤不能讓它變免費。

**因此本檔的封閉性是計數為 1 的前提**：五 seeds、estimand、聚合與解讀規則
全部在重跑之前鎖死。**若未先封閉就逐 seed 邊看邊決定，依
[`README.md`](./README.md) 的既有規則應記五次（25 → 30）。**

## 要問的問題

上界分析已確立兩件事：

1. gate **不是**數學上不可達——完美預知的上界超出門檻 2~3 個數量級；
2. 清掉 gate 的「前 50%」band 是**完美排除當日所有中位數以下的候選**
   （outcome percentile 期望約 0.75、下半部佔比 0），**是強要求不是低標**。

而 `fill_ratio` 已排除「資金使用率是瓶頸」：24 格的 fill 只有 13.7%~49.7%，
**倉位是滿的**，所以「吃哪一批訊號」由模型自己的分數排序完全決定。

於是要問的只有一句：

> **模型的 q99 訊號，在「當日所有它本來可以選的股票」之中，實現報酬排到哪裡？**

## 為什麼要重跑，不能沿用既有數字

分級曲線用的是 `entry_delay = 0`、不套逐年 tier membership、候選池是全部可解析列；
正式篩選是 `entry_delay = 1`、有套 membership、候選池是 q99 之後。
**三個差異都對曲線的隨機錨點有利**，其中 clock 一項在步驟 ① 上曾值 **57%** 的效果。

在重算之前，「模型有沒有達到 50% band」這個比較**根本還沒有被正確地做出來**。

## 固定設計（執行前封閉）

### 模型（與正式 runner 一字不差）

```
seeds        = {1, 2, 3, 4, 5}
train        = 2015-01-01 ~ 2020-12-31
select       = 2021-01-01 ~ 2021-12-31
evaluate     = 2022-02-01 ~ 2023-12-31
entry_delay  = 1
label        = h20 / tp10 / sl5
threshold    = 各 seed 在自己 select 段的 q99 分位
membership   = 逐年 tier membership，以**開倉那根 bar 的年份**判定
```

### 分位的分母（這一條是關鍵）

```
對每個 decision date t：

eligible[t] := 在正式 membership、tradability、完整 outcome path 與
               common-row 規則下，當日**所有本來可供模型選擇**的 rows。

u[s,t,i]    := q99 raw signal i 的實現報酬，在 eligible[t] 中的 percentile，
               average ties，1.0 = 當日最佳。
```

**只在 q99 訊號內互排是錯的**——那只回答「q99 訊號彼此誰比較好」，
不回答「模型的訊號相對於當日可選股票在哪裡」。

分位在 **allocation 之前**計算；CAGR／回撤／交易數則由既有 simulator 在 allocation 之後計算。

### Primary estimand

```
daily_mean[s,t] := mean_i u[s,t,i]
seed_mean[s]    := mean_t daily_mean[s,t]

PRIMARY  U := median_s seed_mean[s]
```

**日期等權、seed 等權、使用未四捨五入值。**
沒有 q99 signal 的日期不進 daily mean，但必須另行揭露其數量。

選日期等權而非訊號等權，是因為每天的決策是一次「從當日候選中挑」的選擇；
訊號等權會讓訊號密集的日子支配整個統計量。

### 為什麼不用中位數、也不用 KS

- **中位數**會丟掉大量排序資訊。
- **KS** 對任何形狀差異都敏感，包含與「偏向高報酬」無關的雙尾差異；
  且 raw rows 有同日與跨日依賴，直接套 iid KS p-value **不成立**。

`U` 的解釋是 AUC-like 的：「隨機抽一筆模型訊號，它勝過同日隨機 eligible 候選的程度」。

## 固定的次要揭露（不得改變 primary 解讀）

1. signal-weighted mean percentile
2. median percentile
3. **lower-half share** = `mean(u <= 0.5)`
4. `q10 / q25 / q50 / q75 / q90`
5. 2022、2023 分年值
6. 每日 q99 signal 數、signal-bearing days、無訊號日數
7. 五個 seed 的全部個別值
8. 同一批訊號在同一窗上的 `label > 0` lift（與 trial 25 同定義）
9. `fill_ratio` 與 portfolio 轉換鏈（offered / filled / trades）

**不得**用任何 secondary statistic 改變 primary 的解讀，
**不得**跑完之後改挑 mean／median／lower-half share 當主要結論。

## 重算後的可比曲線

同一份執行另外重算分級曲線，**條件與模型完全相同**：
`entry_delay = 1`、逐年 membership、同 label、同窗、同 simulator、同 slots、同 fee、同 MTM，
且 outcome bands 建立在**同一組當日 eligible 全集**上。

它不另外擬合模型，比較契約與 skill levels 事前固定，因此併入本 trial。
**不得**看完重算曲線之後再改 primary estimand。

## Support gate

每個 seed 必須有 **≥ 30 個 signal-bearing days** 且 **≥ 100 筆 q99 raw signals**。
任一未達：

```
rank_alignment = "not_testable"
```

這是**刻度**下限，不是樣本數主張：同日個股、相鄰日期與相同市場狀態高度相關，
**不得**據此做未校正的 iid 推論。

## 事前鎖死的解讀（三態，**不是** pass/fail gate）

```
U <= 0.5
    rank_alignment = "absent"
    → 沒有正向的實現報酬排名技巧。

U > 0.5 且重算後的 portfolio 仍過不了三道 MVP GATES
    rank_alignment = "present_but_economically_insufficient"
    → 有某種正向排名技巧，但幅度不足以清 gate。

support 不足或資料缺漏
    rank_alignment = "not_testable"
```

**`U ≈ 0.75` 仍不等於 top-50% band**：相同平均可以有完全不同的下尾，
所以還要看 `lower-half share` 與整體 ECDF。

**無論結果如何，單靠本統計不得寫「已證明訓練目標是根因」。**
它只能支持或削弱 objective-mismatch 這個解釋。

## 仍未排除的並列解釋（顧問 J5，本 trial **不**回答）

`fill_ratio` 已排除「資金使用率是瓶頸」。**其餘五個仍然開著**：

1. **比較窗口不同**——trial 25 的 lift 來自 2017-2021 五個 fold，7.67% 來自 2022-2023。
   本 trial 的揭露項 8 正是為了把兩者放進同一窗、同一批訊號才可比。
2. **percentile 忽略報酬幅度**——第 51 與第 99 分位都算「上半部」，經濟價值天差地遠；
   反過來，少數巨大跳空可以讓 CAGR 很高而 rank 統計只小幅改善。
3. **模型容量／特徵可能根本不足**——若價格特徵無法事前區分上半部，換目標也不會成功。
4. **`label > 0` 的勝率優勢可能由大量剛好觸及障礙的交易構成**，未必提高期望報酬。
5. **q99 門檻、訊號聚集與倉位競爭**可能讓 raw rank skill 無法轉成實際成交 skill。

## 曝光與計數

評估窗 2022-2023 **已燒三次**（步驟 ②、price_chip 探針、本次）。
本 trial 的結果**只能**用於 kill 或提出新的預註冊，**不得**當成確認。

正式試模計數 `25 → 26`。曝光紀錄同步 [`README.md`](./README.md)。

## 留存要求

driver 必須**在執行之前** commit（使 `code.dirty = false` 且 `code.sha` 綁得住），
連同 `row_mask_sha256`、完整 config 與 raw output JSON。

## 通過與失敗各自授權什麼

| 結果 | 授權 |
|---|---|
| `absent` | 支持 objective-mismatch 解釋，可據此提出 **trial 27** 的預註冊（顧問 J4 首選：以「當日實現報酬分位是否 > 0.5」為目標的 balanced binary classifier，只改訓練目標一個維度）；**不是**「已證明訓練目標是根因」 |
| `present_but_economically_insufficient` | 削弱 objective-mismatch 解釋，應轉向上述其餘五個並列解釋 |
| `not_testable` | 證據不足，不得寫成任何一方成立 |

正式 hold-out 一根 bar 都不碰，其可用性仍受 H-1 阻擋。
