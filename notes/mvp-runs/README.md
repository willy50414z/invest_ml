# `notes/mvp-runs/` — MVP 篩選的留存紀錄

## 這裡放什麼

每一次 `invest_ml.train.mvp_run` 的執行各留一份 JSON。**這不是裁決紀錄。**
每份都帶 `not_a_verdict: true`，裡面沒有 p 值、沒有 null pool、沒有 FDR 欄位，
而且測試會斷言這些字串不得出現。

## 為什麼一定要留

上一版 runner 與它的 9 份紀錄只寫在 session scratchpad，該目錄被清空後**兩者都沒了**。
後果不只是「要重跑一次」——那 9 次試模**再也無法被計數**，
而試模次數正是日後要正式裁決時 FDR 的分母。

所以留存的用途有兩個，第二個更重要：

1. 讓某一次結果可以被重放；
2. 讓**「我們到底試了幾次」成為可查的事實**，而不是靠記憶。

## 檔名

```
<compact UTC>-<arm>-<config_sha256_8>.json
20260903T095314Z-mid_small_q99_s10-0bbd038b.json
```

同一個 config 跑兩次會產生兩份（時戳不同）。**這是刻意的**：
第二次執行就是第二次試模，覆蓋掉第一份等於少算一次。

## 每份紀錄的內容

| 欄位 | 為什麼在這裡 |
|---|---|
| `code.sha` ＋ `code.dirty` | 綁到程式碼版本。`dirty=true` 表示跑在未提交的工作樹上——**不可完全重放**，誠實記著 |
| `data.sha256` ＋ `rows`／`columns`／`symbols` | 綁到實際餵進模型的特徵矩陣，不是綁到「應該是什麼」 |
| `config` ＋ `config_sha256_8` | 完整設定與短雜湊；同一 config 必得同一雜湊（有測試釘住） |
| `threshold_value` | select 段實際算出的門檻值 |
| `gates` | **逐條**門檻判定，含門檻值與觀測值 |
| `result` ／ `result_at_stress_fee` | 主成本與 1% 壓力成本兩組結果 |

## 時戳為什麼是 compact UTC

`holdout_audit` 的 `SCAN_GLOBS` 含 `notes/**/*`，而 `notes` 面是**逐行掃 ISO 日期**的
（不是 `artifacts` 面的 `mechanical_non_overlap` 自動放行）。實測：
`"2026-09-03T12:00:00+00:00"` → `unclassified=1`、`notes=unverifiable`；
改成 `"20260903T120000Z"` → `unclassified=0`、`notes=clean`。

所以：**時戳一律 compact UTC；窗口欄位一律結構化 ISO pair**
（`{"start": ..., "end": ...}`，不要寫成 `"a~b"`）。
否則每跑一輪就要重新人工具結一次。

## 門檻（2026-09-03 預註冊，看到任何結果之前）

1. 年化（扣成本）**≥ 10%**
2. 日曆最大回撤 **≤ 20%**
3. **1.0% 來回成本下仍為正**

寫在 `invest_ml/train/mvp_run.py` 的 `GATES` 常數裡，並有測試釘住數值。
**跑出難看的數字時不得搬動門檻**——那是本專案最嚴重的失敗模式。

## ⚠️ 20260904Z：既有 11 份紀錄為 legacy clock-invalid

本目錄下 `20260903T*` 那 11 份（步驟 ①、MVP-L 兩批）是在一個**有 outcome leakage 的
execution clock** 上產生的：labels 以 `close[t]` 定 barrier 求出 `exit_offset`，
但 runner 把進場位移到 `t+1` 卻沿用同一個 offset，於是出場日是用**未來資訊預先排定**的。
詳見 [`preregistration-step2-robustness.md`](./preregistration-step2-robustness.md)
的 Amendment A2 與
[`../reviews/20260904Z-step2-year-split-codex-consult.md`](../reviews/20260904Z-step2-year-split-codex-consult.md)。

**這 11 份一字不改、不刪除**——留存的意義就是不能事後修飾，而且它們花掉的 19 次試模
仍然算數（它們產生的選擇知識是真的，即使數字不可信）。

但是：

- 它們的 `result`／`gates`／`pass` **不得**再被引用為可執行策略的證據；
- 步驟 ① 的「勝率門檻主效果 +7.80pp」與「是門檻在起作用、不是倉位」的歸因，
  **效力已撤回**，需在修正後的 clock 上重做才能重新主張；
- **不得**與 `execution_policy = "entry_next_bar_first_passage/v2"` 的新紀錄混算、
  合併或對比——兩者描述的是不同的交易。

新紀錄的 `config` 帶 `execution_policy` 欄位，因此 `config_sha256_8` 與舊紀錄天然不同；
沒有該欄位就是 legacy。

## ⚠️ 20260908Z：既有 35 份 screen 全部為 pre-purge（H-10）

`prepare_arm` 原本只用 **decision date** 切 train/select/evaluate，而 `make_labels`
是在整個 panel 上建的，全檔沒有 purge。因此 2020 年 12 月底的訓練列，其 first-passage
路徑會走進 2021 年初——**select 段**。這與 A2 execution clock 是同一族的錯誤：
訓練目標伸進了後一段。

已修：三段 mask 現在要求「decision date 在段內**且** label path 也收在段內」，
purge 寬度是固定的 `horizon + entry_delay = 21` bars（不因提早觸障礙而縮短，
否則邊界會取決於結果）。新紀錄的 `config` 帶 `split_policy = "purged_segments/v1"`；
**沒有該欄位就是 pre-purge**。`build_batch_manifest` 已把它列入 `BATCH_SHARED_FIELDS`，
所以混合新舊的批次會判 incomplete。

**這是第二個讓既有紀錄成為 legacy 的理由**（第一個是 A2 clock），兩者**分開追蹤**：
`run_index` 有 `clock_valid` 與 `split_valid` 兩欄，以及 `tiers_fully_current`
（兩軸都當代的 tier）。目前 `tiers_fully_current` 是 **none**。

**這 35 份一字不改、不刪除**，它們花掉的試模仍然算數。但：

- 其 `result`／`gates`／`pass` **不得**再被引用為可執行策略的證據；
- **不得**與帶 `split_policy` 的新紀錄混算、合併或對比。

**不使既有結論失效**：② 判 FAIL、trial 26 判 absent，而洩漏的方向是讓結果**偏好**
而非偏差，結果本來就是負的。詳見 [`../../docs/07-缺料與阻塞問題.md`](../../docs/07-缺料與阻塞問題.md) 的 H-10。

## 曝光紀錄（exposure log）——與試模計數是兩本不同的帳

試模計數控制的是 multiple testing，分母只算「每個實跑並寫下紀錄的 config」。
曝光紀錄控制的是另一件事：**哪些（特徵組 × 資料窗）組合已經不是未見資料。**

一次不進計數的探索性執行，仍然會永久燒掉那個組合作為確認樣本的資格。
兩者都要記，而且不可互相抵充。

| 時點 | 組合 | 進計數？ | 效果 |
|---|---|---|---|
| `20260906Z` | `price_chip` × 評估窗 2022-2023 | **否**（維持 24） | 該組合不再是未見資料；**永遠不得**再把同一評估窗上的正式 paired 實驗當成確認 |
| `20260906Z` | trial 25 預註冊（稀缺度機制檢定）——F2021 這個 fold | **是**（24 → 25） | 診斷已公布 2021 的高分列佔比 1.00% 與 lift +17.67pp，故五個資料點中有一個的方向事前已知 |
| `20260907Z` | trial 26（rank alignment）——評估窗 2022-2023 | **是**（25 → 26） | 該窗**已燒第三次**（② ／price_chip 探針／本次）。重擬合五個模型並讀取已燒 outcome 上的新統計，實質是一次 model-design look，不因「診斷」之名而免費 |
| `20260908Z` | trial 27（rank target）——評估窗 2022-2023 | **是**（26 → 27） | 該窗**已燒第四次**。兩臂 × 五 seeds × 四格事前封閉、只有一個 GO/NO-GO 出口，故整批記 1 次；baseline 是預先指定的 control arm，不另計 |

探針的依據與原始輸出見
[`../research-branches/20260906Z-price-chip-mechanism-probe-charter.md`](../research-branches/20260906Z-price-chip-mechanism-probe-charter.md)
與 [`../research-branches/20260906Z-price-chip-mechanism-probe-results.md`](../research-branches/20260906Z-price-chip-mechanism-probe-results.md)；
trial 25 見 [`preregistration-trial25-scarcity-mechanism.md`](./preregistration-trial25-scarcity-mechanism.md)；
trial 26 見 [`preregistration-trial26-rank-alignment.md`](./preregistration-trial26-rank-alignment.md)；
trial 27 見 [`preregistration-trial27-rank-target.md`](./preregistration-trial27-rank-target.md)。

該次探針的輸出 schema 是 `invest_ml.mechanism_probe/v1`，**不是** `invest_ml.mvp_screen/v1`：
它不在本目錄下，`build_batch_manifest`／`evaluate_step2_gates` 與任何裁決路徑都必須拒收。

## 🛑 KILL_CURRENT_MVP_LINE（20260908Z）

顧問 M2 裁決，director 採納。**試模計數停在 27。**

> 截至 trial 27，在**凍結的中小型母體、既有 price／chip／sector 資訊集、既有模型家族**與
> `h20/tp10/sl5`、`entry_delay=1`、固定成本／倉位契約下，**所有已預註冊候選皆未通過
> MVP `GATES`**；可用的機制假說亦未產生可轉化成 portfolio performance 的排序能力。
> 因此**停止同一資訊集內的所有特徵增刪、目標微調與門檻變體**。
>
> **這是研究資源的停止裁決，不是「不存在任何可預測訊號」的數學證明。**

### 為什麼是資源裁決而不是不可能定理

可行性上界已經**排除**「執行框架本身不可能」：正式條件下的 top-half oracle 有 **+107% CAGR**，
遠過三道 gate。所以框架不是問題。

真正的依據是 trial 27 給出的乾淨鏈條——**操作成功、經濟失敗**：

```
target 改對  →  U_offered 0.4450 → 0.5978  →  q99 內部排序仍 ≈ 0
             →  coverage 惡化（scored ×2.4、fill 42.5%→12.7%）  →  GATES 全敗
```

繼續在同一資訊集內改模型，已接近**用更多自由度追逐已燒掉的 outcome**。

**不是**依據「現實 IC 不可能」——那個推算已於同日撤回（見
[`20260906Z-feasibility-ceiling-results.md`](./20260906Z-feasibility-ceiling-results.md) 的更正節）。
把 kill 寫成資源裁決比寫成不可能定理更誠實，也更難被未來的反例推翻。

### 重開的門檻（顧問 M3）

**只有新增一個真正不同、point-in-time 且直接攜帶報酬幅度或 catalyst 資訊的資料來源**
才足以重開，且必須同時滿足：

1. **新增資訊，不是重編碼**——不得是 price/chip 的更多 lag、ratio、sector、regime、breadth 或 interaction。
2. **機制直接指向報酬幅度或 catalyst**——例如嚴格 PIT 的財報／月營收 surprise、公告事件強度、
   可驗證的訂單流或流動性失衡；不是只解釋「會不會先碰 TP」。
3. **來源與 2022-2023 診斷獨立**——先驗來自經濟機制或外部研究，**不是從已燒窗再看一張圖挑出來**。
4. **只允許一個封閉變體**——欄位、lag、normalization、missing policy 與方向全部先鎖。
5. **成功鏈必須雙層**——除原 `GATES` 外，事前要求它提高 **q99 內部**的 score↔outcome 排序，
   而不只是提高 `U_offered` 或訊號數。

先驗最高的是 **PIT catalyst surprise** 類資料，因為它帶來的是新資訊；
D3（市場 context）、更多技術指標、sector interaction 都只是同一段價格歷史的重新表達。

### `large` tier 不是救援母體（顧問 M4）

舊時鐘（灌水）下最高僅 5.48%；沒有證據顯示「q99 內排序約零」是中小型特有；
而且**在看到 mid_small 全敗之後改母體，本身就是一次 outcome-driven 的選擇自由度**。
可以免費做的只有**不讀 outcome** 的 feasibility audit（PIT membership、eligible rows、
缺失率、signal-bearing days、可交易性、資料指紋）——**不得**比較各 tier 的 CAGR 再挑一個，
那是 universe search。
