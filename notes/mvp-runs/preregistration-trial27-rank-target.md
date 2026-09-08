# 預註冊 — trial 27：把訓練目標從「先觸停利」換成「當日報酬排名的上半部」

> 立約時點 **20260908Z**。**本檔必須在執行之前 commit**。
> 依據：codex 諮詢 `J4`、`K1`–`K5`，director 已逐條回檔案驗證。
> 本檔刻意不寫展開式 ISO 日期於 hold-out 區間，理由見 [`README.md`](./README.md)。

## 定位（機器可讀）

```
purpose            = objective_change_screen
not_a_verdict      = true
promotion_eligible = false
decision_use       = kill_or_motivate_new_preregistration
schema             = invest_ml.rank_target/v1
trial_count        = 26 -> 27
counts_as_trial    = true
```

## 由來

trial 26 判 `rank_alignment = absent`（`U = 0.4612`）：**通過 q99 門檻並不會讓一列
站上當日實現報酬的中位數**；同一批訊號、同一個窗的 `label > 0` lift 卻有
+16.09 ~ +17.68pp。兩個統計量方向相反，這支持（但**未證明**）
objective-mismatch：模型很擅長預測「先觸停利」，那不等於選到夠肥的交易。

trial 27 只改**一個維度**測這件事。

## ⚠️ 這不是「只改一個位元」——baseline 也被修正了

發現 H-10 之前，正式管線的三段切分沒有 purge，訓練標籤會伸進 select 段。
該洩漏已在 `b8c6198` 修好（`split_policy = "purged_segments/v1"`）。

**因此本 trial 比的是「共同修正後的 baseline」對「新目標」，不是「既有 baseline」對「新目標」。**
既有 35 份 screen 全部 pre-purge，**不得**拿來當本 trial 的 control。

## 唯一改變的維度

```
Baseline  (role = paired_control)
    target = 1{label > 0}          既有的「先觸停利而非停損」

Challenger
    target = 1{outcome_rank_pct > 0.5}
```

**其餘一律不動**：同一組 price feature spec 與 `shift=1`、同一個 LightGBM 與**完全
相同的超參數**、seeds `{1,2,3,4,5}`、2×2 格點、clock、membership、simulator、費用、
凍結的共用訓練列遮罩。

**不得**同時新增 class weights、日期權重、超參數搜尋、重選 `q`、或改早停規則。
兩臂的 common-row digest 與 model config hash 事前鎖死並輸出。

## 訓練目標的 exact 定義

```
特徵沿用既有 price feature spec，維持 shift=1。
Outcome 沿用既有 horizon=20 / tp=10% / sl=5% / entry_delay=1 產生的
realized_return，不另定義 forward return。

一個 decision row (signal_date = t, symbol = i) 只有在下列**全部**成立時，
才進入 train ranking denominator：

1. t 位於 train segment，且所有既有模型特徵皆為 finite complete case；
2. 該訊號可依正式 clock shift 至下一個可交易 open bar o；
3. i 屬於 open bar o 所在年份的 frozen point-in-time tier membership；
4. entry price、outcome path 與 realized_return 均可解析；
5. 從 o 起完整 20-bar follow-up 全部位於 train segment；
   因此 train 尾端固定 purge horizon + entry_delay = 21 bars，
   **不因是否提早觸及 barrier 而縮短**；
6. **不套** q95/q99 threshold、**不套** model score、**不經** portfolio allocation，
   也**不因** slots／cash／既有持倉而刪列。

令 D[o] 為某個實際 open bar 日期 o 內的全部 eligible rows。
以 gross realized_return 由差至好取 average-tie percentile rank，最好者為 1.0；
若 |D[o]| < 2，整日自 target construction 排除並揭露其數量。

outcome_rank_pct[o,i] = average-tie percentile rank of realized_return[o,i] within D[o]
target[o,i]           = 1{outcome_rank_pct[o,i] > 0.5}

所有 rank **只用同一 train segment 內**的 outcomes 建立；
不得使用 select 或 evaluate 的 outcome 分布、分位點或 class balance。
baseline 與 challenger 使用**完全相同**的 frozen training-row mask；
兩臂唯一允許不同的是 target value。
```

固定費率對同日每列相同時不改變排序，所以 target 用既有 **gross** `realized_return`；
含費用的經濟判定仍交給 simulator。

## Primary 決策：原封不動的三道 MVP `GATES`

```
GO    iff challenger 滿足既有三道 MVP GATES 的原判定契約
NO-GO otherwise
```

`GATES` 是 `invest_ml/train/mvp_run.py` 的凍結常數，**一字不動**。

**升格格點事前寫死**：challenger 必須有**至少一格**通過三道 gate，且該格必須是
`q99_s10`、`q99_s40`、`q95_s10`、`q95_s40` 其中之一——**跑完不得挑過關的那一格
當作「就是它」**；輸出必須列出四格各自的判定。

## 唯一具名的 improvement estimand（不能救回 primary）

```
delta_cagr[s,c] = CAGR_challenger[s,c, fee=0.005] - CAGR_baseline[s,c, fee=0.005]
delta_seed[s]   = 四個 delta_cagr[s,c] 的等權平均
DELTA_CAGR      = 五個 delta_seed[s] 的中位數
```

固定揭露同構的 `DELTA_STRESS_CAGR`、`DELTA_MAX_DRAWDOWN` 與完整 20 個 paired differences。
但**唯一具名的 improvement estimand 是 `DELTA_CAGR`**——不事後挑最漂亮的 cell、seed 或 metric。

> **`DELTA_CAGR` 無論多大，都不得把 NO-GO 改成 GO。**
> 它只用來區分「沒有改善」與「改善但仍不夠」。

## 附屬揭露：offered vs filled（`allocation_disclosure_only`）

```
allocation_disclosure_only = true
promotion_eligible         = false

對每個 arm、seed、cell、開倉日 t：
    U_offered[t] = 當日所有 q99 offered signals 的 outcome percentile 平均
    U_filled[t]  = 當日實際 filled signals 的 outcome percentile 平均
    D_fill[t]    = U_filled[t] - U_offered[t]

D_fill 只在 offered > 0 且 filled > 0 的日期定義；
先對日期等權平均，再對五個 seed 取中位數。
同時揭露 offered、filled、無成交訊號日與可用日期數。
```

**這個量不得改變 GO/NO-GO。**

**顧問直接糾正過我一次，記在這裡**：offered-vs-filled **單獨分不清**
「目標對了」與「門檻位置對了」——filled 還同時受既有持倉、剩餘 slots、
同股不得重複持有與訊號到達順序影響。它是必要揭露，但**不足以完成識別**。

另固定揭露 q99 offered set 內 `score` 對 `outcome_percentile` 的
**date-wise Spearman**；否則 `D_fill > 0` 只能稱為 allocation-associated improvement，
不能歸因給分數。

## 其他固定揭露

1. 兩臂逐年 offered rate、signal-bearing days、每日訊號分布
   ——新目標若只是改變 calibration drift，改善可能來自 **coverage** 而非排序。
2. 兩臂的 common-row digest、model config hash、`split_policy`、`code.sha` ＋ dirty。
3. 兩臂在同窗的 `label > 0` lift 與 trial 26 定義的 `U`。
4. 四格 × 五 seed 的完整 paired 表。

## Baseline 的三條 fail-closed 約束

1. baseline 標記 `role = paired_control`，**不得**獨立產生 promotion。
2. baseline 與 challenger 共用 frozen row mask、seeds、2×2、clock、membership、
   simulator 與費用。
3. 舊的 35 份紀錄**只作 reproduction audit**；**不得**在舊值與本次重跑值之間擇優。
   若 config／hash 相同卻無法重現，本 trial 判 `incomplete`，先查原因。

## 計數

整批（兩臂 × 五 seeds × 四格 ＋ 上述全部揭露）事前封閉、只有一個 GO/NO-GO 出口，
故記 **1 次：26 → 27**。baseline 是預先指定的 control arm，**不另計**。

**若未先封閉就逐 seed／逐格邊看邊決定**，依 [`README.md`](./README.md) 的既有規則
應逐個追加，不得仍寫 27。

## 效力上限（事前寫死）

評估窗 2022-2023 **已燒第四次**。因此本 trial 最多只能說：

> **在一個已燒掉的窗上，這個事前封閉的新目標值得或不值得繼續。**

**不得**成為確認證據，**不得**直接取得正式 hold-out 入場權（其可用性仍受 H-1 阻擋）。

另有兩條解讀限制：

- `rank_pct > 0.5` **仍忽略上半部內的幅度與尾端**：第 51 與第 99 分位在新標籤中同為 1，
  但經濟價值可差數十倍，而少數跳空又能主導 CAGR。
  **因此即使分類指標改善而 `GATES` 仍失敗，也不能推論「方向正確、只差調參」。**
- 若 challenger 失敗，**不能**分辨是「目標假說錯」「特徵不可學」還是「訊號太少」
  ——J5 的第 3 項（模型容量／特徵可能根本不足）本 trial 不回答。

## 留存要求

driver 必須**在執行之前** commit（`code.dirty = false`），連同兩臂的 row mask、
完整 config 與 raw output JSON。
