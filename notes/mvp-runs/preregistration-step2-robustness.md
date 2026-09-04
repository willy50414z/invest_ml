# MVP-L 步驟 ② 穩健性檢定 — 預註冊

> 預註冊時點：**20260904Z**（compact UTC；本檔刻意不寫展開式 ISO 日期，理由見
> [`README.md`](./README.md)〈時戳為什麼是 compact UTC〉）。
> **本檔在任何 ② 執行紀錄產生之前 commit。** 判準的 commit sha 早於每一份 ② 紀錄的
> `code.sha`——那是「預先」成立的唯一證據。
> 核可：使用者，20260904Z。實作方式裁示：由 director 直接實作，不走 inner graph。

## 這份檢定在問什麼

步驟 ① 量到**勝率的門檻主效果 +7.80pp**，且該效果在兩個獨立倉位設定下各自成立：

| | `q95` | `q99` | lift |
|---|---|---|---|
| `slots=10` | 43.2% | 52.3% | **+9.1pp** |
| `slots=40` | 45.0% | 51.6% | **+6.6pp** |
| | | 主效果 | **+7.80pp** |

② 問的是：**這個效果是真的，還是模型隨機性與單一年度運氣的產物？**

### ② 不是在問「有沒有通過 MVP」

```
q99_s10  CAGR +9.36%   ← 差預註冊門檻 10% 只有 0.64pp
q99_s40  CAGR +5.34%
兩格都 FAIL
```

**② 全過不代表 MVP 通過。** ② 通過只代表「這個效果是真的、往門檻與訊號品質方向繼續推有依據」。
判準若寫成「CAGR 要達到多少」，那是在偷偷放寬 ① 的門檻——本檔一律不那樣寫。

## 檢定對象：門檻主效果，不是任何單一格

每個 seed 重跑**完整 2×2**（`threshold_q` ∈ {0.95, 0.99} × `slots` ∈ {10, 40}），
主效果以與步驟 ① 相同的算法求得：

```
主效果 = ((q99_s10 − q95_s10) + (q99_s40 − q95_s40)) / 2      （勝率，單位 pp）
```

某個 seed 的四格若有任一格缺漏或執行失敗，該 seed 不計入 R1／R2 的分母，
且整批判為**不完整**而非部分通過。

## 四道 gate（合取；全過才算 ② 通過）

| # | Gate | 判準 | 為什麼是這個數字 |
|---|---|---|---|
| **R1** | 方向一致性 | 5 個 seed 的勝率門檻主效果**全部為正（5/5）** | 方向比幅度基本：任一 seed 翻負，效果就不存在。虛無下 5/5 同號 = 1/32 ≈ 3.1%；放寬到 4/5 是 18.75%，太鬆 |
| **R2** | 幅度保留 | 5 個 seed 的主效果**中位數 ≥ 5.0pp** | ① 實測 +7.80pp，要求至少保留約 2/3。只有方向沒有幅度，等於承認效果可以無限小 |
| **R3** | 年度一致性 | 評估窗拆兩段，**兩段的主效果皆為正** | ① 的結論若只存在於其中一年就是運氣 |
| **R4** | 成本 | **沿用**既有 `stress_fee`，不新增也不放寬 | 成本判準 ① 已預註冊，② 不動它 |

### R3 為什麼要的是 lift 為正，而不是 CAGR 為正

2022 是台股空頭年。要求兩年**絕對報酬**都正，測到的是市場環境而不是「訊號是不是真的」,
會讓 ② 因為與假設無關的理由失敗。lift 是同一年內 `q99` 對 `q95` 的相對比較，
市場環境對兩者同時作用，會被差分掉。

### 本次**不納入**的選配 gate

草案曾提「較弱年至少是較強年的 1/3」以防「一年 +15pp、一年 +0.5pp」這種名義通過。
**本次不納入。** 代價已知並在此記明：若真的出現那種形狀，屆時**只能記為觀察，不得追加 gate
判 fail**——那會是 post-result 改判準。

## seed 集合

**預註冊 seeds = {1, 2, 3, 4, 5}。** 選這組的理由是明顯不可能是挑出來的，審計時一眼可判。

**seed 7 不計入 R1／R2 的統計。** 它是 ① 的發現用 seed；以同一次抽樣既發現又驗證不構成獨立
證據。但把它藏起來也不誠實——**seed 7 的結果須並列呈現，並標示其為發現用 seed 而非驗證樣本**。

## 分年評估的做法（已定，不得改用另一種）

**做法：單一 fit ＋ 事後按年切分。** 不得以「分別用 2022、2023 當評估窗各跑一次
`prepare_arm`」的方式取得分年結果。

理由是 `build_panel` 的尾端等於評估窗結束，而 `joined` 要求 label 解得出來：

```
prepare_arm(evaluate.end = 2022-12-31)
  → panel 尾端 = 2022-12-31
  → 該年最後約一個 horizon 長度的列，label 解不出 → dropna() 丟掉
  → 2022 段少掉年底約一個月的訊號，而 2023 段沒有這個問題
  → 分年比較最不該有的不對稱
```

配套三條：

1. **分年沿用同一個門檻**（來自 2021 select 段），不得按年重算。按年重算等於每年重新選一次模,
   引入 ② 明確要避免的選擇自由度。
2. **跨年持倉依進場日歸屬年度**，`closes` 切片延伸尾端緩衝讓該年最後一筆完成出場。
   在年底硬切會讓 12 月進場的訊號只計入一半，使該年勝率失真。
3. **每段各自從 `initial_equity = 1.0` 起算**，否則後段的 CAGR 會被前段結果放大或縮小。

## 試模計數

**整個 ② 記為 1 次試模（累計 19 → 20）。**

理由是 multiple testing 的來源是**選擇自由度**，不是計算次數：seed 集合、格點、四道 gate 與
決策規則全部事先固定，輸出只有「過／不過」一個 bit，因此是一個複合估計量而非 20 個檢定。

### 硬約束：不得事後挑 seed

**跑完不得回頭引用表現最好的單一 seed 作為結論。** 5 個 seed 必然有一個最好看，這個誘惑必須先用
契約擋住。一旦事後挑選，② 即退化為 **20 次 retroactive 試模**，計數相應改記，且結果失去
pre-registered 地位。

## 這批紀錄的性質

- 沿用既有 `invest_ml.mvp_screen/v1` schema，帶 `not_a_verdict: true`。
- **不產生 verdict**、不進 online-FDR 帳本、不消耗 hold-out `{"start": "2024-04-01",
  "end": "2026-07-27"}`。
- ② 使用的評估窗 `{"start": "2022-02-01", "end": "2023-12-31"}` 是**已燒掉的舊 hold-out**,
  現為延長 embargo——再看不花成本，且結果是樂觀上界。

## 修改本檔的規則

判準一旦 commit，**不得因為看到執行結果而修改**。要改只能以 amendment 形式**追加**，
並明確標示為 post-result。原判準逐字保留——預註冊的意義就是不能事後修飾。

---

## Amendment A1 — R3 seed 聚合（post-commit、pre-result）

> **兩個時鐘要分開讀**：本檔在 `ea28624` 已 commit（那是「判準先於執行」的證據），
> 但**此刻尚未存在任何步驟 ② 的執行結果**。上一節「修改本檔的規則」把所有 post-commit
> amendment 一律稱為 post-result，**在本次事實下會構成假記載**，故本 amendment 明確
> 標示為 pre-result clarification，並以下方 `result_exposure` 欄位留下機械可查的聲明。

- **amendment_at**: 20260904Z
- **classification**: pre-result clarification（post-commit，但先於任何結果）
- **trigger**: 獨立 review 發現原 R3 缺少 seed 聚合運算子
  （`notes/reviews/20260904Z-step2-year-split-codex-consult.md` 第二輪 B1／B2）
- **result_exposure**: none —— 本 amendment commit 之前，不存在任何步驟 ② 的 record、
  batch manifest 或彙總結果
- **unchanged**: R1 = 5/5、R2 median ≥ 5.0pp、R3 兩年皆正、R4 = 既有 `stress_fee`；
  seed 集合 `{1,2,3,4,5}`、seed 7 的發現用身分、MVP `GATES` **全部不變**

### exact_rule

1. 對每個 seed `s`、年度 `y`，以**四個完整且非零交易**的 cell 的**未四捨五入** `win_rate`
   計算既定 2×2 主效果
   `E[s,y] = ((q99_s10 − q95_s10) + (q99_s40 − q95_s40)) / 2`。
2. 任一 cell **缺漏、失敗、重複或 `trades == 0`**，整批判為 **incomplete**，
   不得以剩餘值聚合。
3. `E_year[y] = median(E[1,y], …, E[5,y])`——**五個 seed 等權**，
   **不得** pooled、**不得**按交易數加權、**不得**改用 mean、**不得**挑 seed，
   **不得**先四捨五入再取中位數。
4. **R3 pass** iff `E_year[2022] > 0` **且** `E_year[2023] > 0`。

### 為什麼是 median，不是 mean 或每年 5/5

- **mean**：留下「單一幅度極大的 seed 救回一整年」的自由度。
- **每年 5/5**：把 R3 升格成十個 seed-year 全同號的更強命題。年度樣本較小、估計更離散，
  會大幅增加假陰性。與 R1 形式一致只有審計易讀性的價值，**沒有獨立統計價值**——
  R1 與 R3 的 estimand 不同，不應只為表面對稱而加嚴。
- **median**：n=5 時直接回答「典型 seed 在該年是否為正」，且單一極端 seed 無法翻轉年度符號。

三道 gate 的分工因此是：**R1 管全窗每-seed 方向、R2 管典型幅度、R3 管典型 seed 的跨年方向。**

### provenance 要求

所有步驟 ② 的 record 與 closed batch manifest **必須釘住本檔的 sha256**，
以及包含本 amendment 的 git commit。判定「預先」成立的機械證據，是
**本 amendment 的 commit 早於所有 record**。

---

## Amendment A2 — execution clock 修正與試模計數（post-commit、pre-result）

- **amendment_at**: 20260904Z
- **classification**: pre-result clarification
- **trigger**: 同一份 review 的 B4–B6：現行 execution clock 為 outcome look-ahead
- **result_exposure**: none

### 事實

`make_labels` 以 `close[t]` 定 barrier、掃 `t+1..t+horizon` 求首次觸及，寫成 `exit_offset`
（相對進場當根）。但 `screen_config` 把 entry 位移到 `t+1` 後**沿用同一個 offset**，
`simulate` 因而在 `t+1+offset` 出場、以 `close[t+1]` 為進場價。

**在 `t+1` 進場當下無法知道該 offset**（那要求知道未來哪一根首次觸及以 `close[t]` 為基準的
barrier），也不能解釋成「盯著 barrier 實作」（barrier 基準不是實際進場價）。
兩種解釋都不成立，故為 **outcome leakage**——把 future-derived 的出場 metadata 當成交易指令。
這不是 feature leakage：entry score 仍由當下 features 產生。

### 後果

- 既有 11 份 `notes/mvp-runs/*.json` **一字不改、不刪除**，但標示為 **legacy clock-invalid**,
  不得再當 corrected baseline。
- 步驟 ① 的 `+7.80pp` 主效果與「門檻在起作用、不是倉位」的歸因，
  **撤回其作為可執行策略證據的效力**。

### 試模計數

既有 **19 次全部已花掉，不得因 simulator 有 bug 而回溯刪除**——即使數字不再可信，
它們產生的選擇知識仍然存在。新的執行序為：

```
19  →  23   corrected ① 的四個 config（每個實跑 config 計 1 次，
            依 notes/mvp-runs/README.md 的既有計數單位）
23  →  24   預先鎖定的整批 ②（事前封閉、只有一個過／不過 bit 的複合估計量）
```

原文 `19 → 20` 是**修 bug 前的歷史基線**，逐字保留不改寫。
② 的「整批記 1 次」是事前封閉的特例，**不得回溯套用到 corrected ①** 以節省分母。
