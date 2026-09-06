# 預註冊 — trial 25：型態稀缺度與失效的年度單調關係

> 立約時點 **20260906Z**。**本檔必須在執行之前 commit**，否則「判準先於執行」不成立，
> 而 `code.sha` 的先後是唯一能證明這件事的證據。
> 依據：codex 諮詢 `E1`–`E7`／`F1`–`F4`／`G1`–`G3`／`H1`–`H2`，director 已逐條回檔案驗證。
> 本檔刻意不寫展開式 ISO 日期於 hold-out 區間，理由見 [`README.md`](./README.md)。

## 定位（機器可讀）

```
purpose            = mechanism_diagnostic
not_a_verdict      = true
promotion_eligible = false
decision_use       = kill_or_authorize_policy_preregistration
schema             = invest_ml.scarcity_mechanism/v1
trial_count        = 24 -> 25
```

**任何正式 consumer 必須拒收這個 schema。** 它不是 `invest_ml.mvp_screen/v1`，
不得被 `build_batch_manifest`／`evaluate_step2_gates` 或任何裁決路徑讀取。

**通過最多只授權另寫一份 trial 26 的 point-in-time policy 預註冊。**
它本身**不**取得正式 hold-out 的入場券，也不凍結任何 finalist。

## 要檢定什麼

診斷 [`../reviews/20260905Z-why-the-2023-edge-inverted.md`](../reviews/20260905Z-why-the-2023-edge-inverted.md)
在 `:36-42` 觀察到：

| 年 | 高分列佔比 | 高分成功率 | 全體 | lift |
|---|---|---|---|---|
| 2021 | 1.00% | 48.6% | 31.0% | +17.67pp |
| 2022 | 0.99% | 43.4% | 23.7% | +19.76pp |
| 2023 | **0.10%** | 27.0% | 26.8% | **+0.25pp** |

並在 `:90-104` 提出假說：**「當這個型態變稀有時，它同時失去效力——稀有本身就是逆向選擇的證據。」**
原文同時載明該假說「尚未驗證，驗證需要新的試模」。這份預註冊就是那次試模。

檢定的命題只有一句：

> **price-only 高分型態的年度稀缺度，是否與該型態的年度失效單調相伴。**

不是「稀缺度過濾器有效」，不是「找到可交易的 regime」。

## 為什麼不是先跑 D3（市場 context）

顧問 D3 原本建議的方向是加入 lagged `Y9999` 20 日報酬與相對報酬
`stock_ret_20 − market_ret_20`。**這個方向被延後，不是被否決**，理由是機制對不上：

- `market_ret_20` 告訴模型近期大盤方向；
- `relative_ret_20` 告訴模型單一股票相對大盤的落後幅度；
- **兩者都沒有告訴逐列模型「今天全市場有多少股票呈現這種型態」。**

而診斷直接觀察到的辨識量正是 breadth 從 1.00% 崩到 0.10%。

更關鍵的是 **多頭並不是失效條件**：`:90-100` 記載 2021（+15.4% 多頭）高分組佔比 1.00%、
lift +17.67pp、**有效**；2023（+21.1% 多頭）佔比 0.10%、lift +0.25pp、失效。
原文結論是「兩年都是多頭，差別在型態的稀缺度」。
因此任何以「多頭與否」分層的設計，都會在**沒有壞的年份**要求修復。

D3 並非原理上不可能有效（2021 的中途回檔與 2023 的持續墊高，可能在 20 日大盤報酬上
留下不同訊號，使 D3 成為 scarcity 的間接 proxy）。但只能先花一個 trial，就該測直接機制。
**D3 日後若仍要跑，另計 `25 → 26`，不得併入本次計數。**

## 固定設計（執行前封閉）

```
evaluation folds = {2017, 2018, 2019, 2020, 2021}
seeds            = {1, 2, 3, 4, 5}
primary q        = 0.99
secondary q      = 0.95   僅揭露，不得影響判定
```

### fold 排程

| Fold | Train | Select | Evaluate |
|---|---|---|---|
| F2017 | 2015 | 2016 | 2017 |
| F2018 | 2015–2016 | 2017 | 2018 |
| F2019 | 2015–2017 | 2018 | 2019 |
| F2020 | 2015–2018 | 2019 | 2020 |
| F2021 | 2015–2019 | 2020 | 2021 |

1. **五個 fold 無條件全部執行**，不得先看任何結果再決定跑哪些。
2. 每個 fold 各自 fit；q95／q99 threshold **只能由該 fold 的 select 年**計算。
3. 每個 train／select／evaluate segment 的最後 `L = label_horizon + entry_delay` 個
   per-symbol eligible decision bar 排除。等價機械條件：只有完整 label path 與實際
   entry／exit 都落在該 segment 內的 row 才能供該 segment 使用。
4. 母體、標籤、execution clock（`entry_delay=1`）、共用 eligibility 列規則一字不動。

## Estimand（逐 seed、逐 fold）

```
eligible_rows[s,y]
    := 該 fold evaluate 段的 common eligible raw rows 數

signal_rows[s,y]
    := price-only score 通過該 fold select-year q99 threshold 的
       unique raw (decision_date, symbol) rows 數

annual_breadth[s,y]
    := signal_rows[s,y] / eligible_rows[s,y]

high_score_success[s,y]
    := mean(label > 0 over signal_rows[s,y])

base_success[s,y]
    := mean(label > 0 over all eligible_rows[s,y])

annual_lift[s,y]
    := high_score_success[s,y] - base_success[s,y]
```

**不得**使用 portfolio allocation、slots、executed trades 或 portfolio win rate
計算上述任何一個量。

理由：診斷量的就是 raw row 的 `label > 0` 成功率（`:36-43`），不是組合成交勝率。
組合層會引入與分層變數共線的混淆——**稀缺日訊號少、幾乎全被填；充足日有倉位競爭、
只填分數最高的那幾筆**——拿它量機制會把「型態失效」與「填單動態」綁在一起。
探針也已證明訊號稀疏時 `s10`／`s40` 可能是同一本帳。

### seed 聚合

```
breadth_year[y] := median_s annual_breadth[s,y]
lift_year[y]    := median_s annual_lift[s,y]
```

seed 等權；使用**未四捨五入**值；**不得** pooled、不得按 rows 加權、不得挑 seed、
不得先四捨五入再取中位數。

## Support gate

每一個 `seed × fold` 必須有 `signal_rows[s,y] >= 30`。

任一未達：

```
mechanism_status = "not_testable"
go = false
```

`30` 只控制**比例的刻度**（一筆最多移動 3.33pp，而探針的五筆是一筆移動約 20pp）。
它**不是** 30 個獨立樣本：同日個股、相鄰日期與相同市場狀態高度相關，
**不得**據此做未校正的 binomial independence 推論。

## Primary test — 年度單調性

在五個固定年度上配對 `(breadth_year[y], lift_year[y])`，計算 one-sided Spearman
rank correlation：

```
H1: breadth 越高，lift 越高
    （等價於：breadth 越稀缺，lift 越差）

ties 使用 midranks

p_exact := count(rho_permuted >= rho_observed) / 120
           （五個 lift_year 對年度的全部 5! = 120 個 permutation）
```

**不得**使用 asymptotic p-value，**不得**刪除任何年度。

### 判定

```
mechanism_pass iff
    1. support gate 通過
    2. rho_observed > 0
    3. p_exact <= 0.05

否則 go = false
```

五個年度單位下，`p_exact <= 0.05` 實質要求近乎完美的排序一致性。
**這很嚴，是刻意的**：trial 25 的任務是判斷值不值得再花一次 trial 建立
point-in-time policy，不是替假說找容易過的門。
只有五個獨立年度單位、power 低，那是現有證據真正提供的解析度；
**不得**為了保證 power 而把年度觀察拆成幾百個事前沒有理論的每日 pseudo-replicate。

## 本次**沒有**經濟 gate，也沒有 PS 臂

年度 breadth 無法在年初決定該年交不交易。拿完整 evaluate 年的 annual breadth
回頭關掉該年交易，就是直接 look-ahead。因此：

- 本 trial **不**建立 scarcity-gated 臂；
- 本 trial **不**跑三道 MVP `GATES`；
- 可交易的 daily／rolling breadth 定義、校準窗與 cutoff，全部留給 trial 26 事前定義。

## 被明確否決的三個定義（記下來，避免日後重提）

| 方案 | 否決理由 |
|---|---|
| 每日 breadth ＋ 絕對門檻 `< 0.005` | **類別錯誤**。觀測到的 1.00%／0.10% 是**年度**高分列佔比；由它推不出每日 breadth 的分布，`0.005` 沒有經驗錨點 |
| 年度 breadth 二分成 rare／abundant | 只有五個 fold，切完幾乎沒有可比單位 |
| 每日 breadth ＋ evaluate 年最低五分位 | 需看完整年度分布才能判當日是否在最低五分位，**帶全年 look-ahead**，不是 point-in-time filter；且保證每年都有 20%「稀缺日」，**無法區分 2021 的絕對充足與 2023 的絕對枯竭** |

以「多頭與否」（年報酬中位數或 `market_regime(..., ma_period=200)["above_ma"]`）分層
亦已否決，理由見上節。MA200 結果可作 secondary disclosure，**不得**影響判定。

## 揭露要求

以下必須逐項寫進輸出，且**不改變 go bit**：

1. 五個 fold 的 `breadth_year[y]` 與 `lift_year[y]`，以及逐 seed 的未聚合值。
2. `rho_observed`、`p_exact`、以及 120 個 permutation 的 rho 分布摘要。
3. **`breadth_year` 的觀測全距。** 若五年的 breadth 幾乎沒有變異，
   則 `go = false` 的真正原因是「沒有變異可供檢定」而不是「假說被否證」——
   這個區別必須記成 `no_variation_observed` 的敘述性欄位。
   **它是揭露項不是 gate**：go bit 兩種情況下都一樣，因此不新增自由度。
4. q95 的同一組量（僅揭露）。
5. `code.sha` ＋ dirty、共用列的 `row_mask_sha256`、完整 config、raw output JSON。

## 曝光

**F2021 這個 fold 不是盲的。** 診斷 `:38-42` 已經公布 2021 的高分列佔比 1.00% 與
lift +17.67pp。本 fold 的模型與門檻不同（train 2015-2019／select 2020，而診斷那組是
step 2 的設定），數值不會相同，但「2021 = 充足且有效」這個定性事實已被看過。

這一點**不透過調整門檻進入設計**（本設計沒有任何稀缺度門檻可調），
但它讓五個資料點中有一個的方向是事前已知的，判讀時必須把這件事算進去。

正式試模計數 `24 → 25`。曝光紀錄另記於 [`README.md`](./README.md)。

## 留存要求

步驟 ① 的 runner 與九份紀錄只存在於 session scratchpad，目錄清空後兩者皆失，
母體定義最後要靠 hash 反解。**同樣的事不得再發生。** 必須進版控：

- driver 本身（**在執行之前**，使 `code.dirty=false` 且 `code.sha` 綁得住）
- 兩個 feature spec 的 identity
- `row_mask_sha256`
- 完整 config
- raw output JSON

## 通過與失敗各自授權什麼

| 結果 | 授權 |
|---|---|
| `mechanism_pass` | **只能**寫「年度高分型態 breadth 與年度 lift 呈預註冊的正向單調關係」，並據此另寫 trial 26 的 point-in-time policy 預註冊 |
| `not_testable` | 記為證據不足，**不得**寫成假說被否證，也不得取得任何入場券 |
| `go = false`（檢定未過） | 稀缺度假說在本解析度下不成立，記進 kill 紀錄 |

**任何結果都不得**寫成「daily scarcity filter 有效」「已找到可交易 regime」
「可以進 hold-out 裁決」。正式 hold-out 一根 bar 都不碰，且其可用性仍受 H-1 阻擋。
