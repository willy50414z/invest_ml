# price_chip 機制探針 — charter（執行前契約）

> 立約時點 **20260906Z**。**本檔必須在探針執行之前 commit**，否則其約束力不成立。
> 依據：codex 諮詢 `D1`–`D4`（`/scratchpad/codex_d.md`，director 已逐條回檔案驗證），
> 與前置設計諮詢 `C1`–`C7`。
> 本檔刻意不寫展開式 ISO 日期，理由見 [`../mvp-runs/README.md`](../mvp-runs/README.md)。

## charter 欄位（機器可讀的定位）

```
purpose            = mechanism_diagnostic
not_a_verdict      = true
promotion_eligible = false
decision_use       = kill_only
schema             = invest_ml.mechanism_probe/v1
```

**任何正式 consumer 必須拒收這個 schema。** 它不是 `invest_ml.mvp_screen/v1`，
不得被 `build_batch_manifest`／`evaluate_step2_gates` 或任何裁決路徑讀取。

## 為什麼是探針而不是正式實驗

顧問裁決（D1）：正式 paired 實驗要先蓋一整套契約——`prepare_arm()` 寫死
`require_chip=False` 與 `default_feature_spec()`；`build_batch_manifest` 的唯一鍵是
`(seed, q, slots)` 不含 arm，且要求所有 record 的 feature-matrix digest 相同——
**而它跑的仍是已燒掉、只能給樂觀上界的評估窗**。回測層面既有 24 格 0 通過。
這個組合足以支持便宜的機制探針，**不足以支持先蓋正式基礎設施**。

同時 price_chip 並非零先驗（前期 common-row 點估計高於 price-only），
使用者也已指定此方向，所以連最低成本的證偽都不做是放棄得太早。

## 要問的問題（只有一個）

> **籌碼特徵能不能讓那個「大盤漲、模型仍挑到重挫個股」的方向性失效，連方向都救不起來？**

不是「price_chip 有沒有通過 MVP」，也不是「籌碼有沒有增量」。

## 執行形狀

| | |
|---|---|
| seed | **只跑 seed 7**（discovery seed），不跑多 seed |
| arms | `price_only`（11 特徵）／`price_chip`（18 特徵） |
| 列 | **兩臂共用同一組 eligibility 列**（以 18 特徵 ＋ label 凍結），記 `row_mask_sha256` |
| 母體／窗／標籤／clock | 與既有一致，一字不改 |
| 格點 | q95／q99 × s10／s40，並分年 |
| 輸出 | 單一 JSON，`schema = invest_ml.mechanism_probe/v1` |

**兩臂共用列是必要的**（顧問 C3）：runner 先 `features.dropna()` 再 join label，
所以訓練、校準與評估母體都會隨特徵集改變；門檻又是各模型在自己 select 列上取 quantile。
只比較總列數差幾個百分點遠遠不夠——既有 2023 的 q99 每 seed 僅 27–29 筆交易，
**遠低於任何容忍值的選擇性列差都可能翻轉尾端結果**。

（我原本草案裡「差異 > 10% 才標記不對等」的門檻**已刪除**：那只是隨手容忍值，
不是可辨識性的界線。）

## 這個探針**不得**產生的東西

- `pass`／`verdict`／`gates`／`P1` 欄位
- 「有效」「穩健」「通過」「顯著」等結論性字樣
- 任何可被讀成策略績效主張的數字表述

它只輸出 **raw paired summaries**：逐 arm、逐 cell、逐年的勝率、交易數、
主效果與兩臂差值，以及 provenance。判讀由人做，且判讀結果只能是 kill 或
「提出一個在未見資料上的新預註冊」。

## 留存要求（不可只留在 scratchpad）

步驟 ① 的 runner 與九份紀錄只存在於 session scratchpad，目錄清空後兩者皆失，
導致那些試模無法重放、母體定義最後要靠 hash 反解。**同樣的事不得再發生。**

必須進版控：

- one-shot script 本身
- `code.sha` ＋ dirty 狀態
- 兩個 feature spec 的 identity（名稱與特徵欄清單）
- `row_mask_sha256`（共用列的指紋）
- 完整 config
- raw output JSON

## exposure log

探針**不增加**正式試模計數（維持 24），但**必須留下曝光紀錄**：

> `price_chip × 評估窗 2022-2023` 已於 20260906Z 被看過。

理由：計數是為了控制 multiple testing，而曝光是為了讓未來的人知道**這個組合已經不是
未見資料**。兩者是不同的帳，都要記。

## 三條硬線

### 1. 不可升格

**看過這次結果後，永遠不得再把同一評估窗上的正式 paired 實驗當成確認。**
那個窗已經被這個探針看過第二次了。

結果好看的唯一合法後續，是**在未見資料上**提出新的預註冊。
不得回頭補跑同一個窗的正式版然後宣稱「已驗證」。

### 2. 只能用於 kill

- 結果差 → 停止把這組籌碼當修復方向，記進 kill 紀錄
- 結果好 → **不是**「籌碼修好了」，只是一個值得在新資料上驗證的線索

### 3. 文件記載的措辭限制

`task.md`／`docs/06` 只能記「探索觀察、不可作為證據」，
**不得**把數字抄成專案結論，不得衍生出「因此下一步該如何」的正式決定。

## 明確否決的做法（顧問 D4）

**先跑 1 個 seed 看差值再決定要不要跑滿 —— 否決。**

> 「先看 seed 1 再決定是否買其餘計算，正是在用結果決定 stopping。」
> 「一旦人看見任何 seed 的差值，它就是一次 look。」

工程 pre-flight 只能用合成資料，或在真實資料上**只檢查 panel／coverage／row identity，
且不計算、不保存、不顯示任何差值或績效**。

## 先驗（立約時記下，避免事後調整期待）

顧問 C7 的評估，逐字保留：

> 「籌碼有一個合理但偏弱的修復機制，然而『修好 2023 逆向選擇』的先驗仍低；
> 我預期較可能是失敗或小幅不穩定改善，pass 應視為值得未來驗證的驚喜，不是預期結果。」

機制上籌碼欄涵蓋法人淨流、外資持股變化、融資變化與券資比，**理論上可以把「下跌但有人
承接」與「下跌且資金撤退」分開**——所以不是毫無機制。但診斷的真正問題是**相對市場狀態**，
而 `price_chip_feature_spec()` 刻意是純單標的、沒有市場／產業相對訊號，只能間接猜 regime。

前期 A/B 的證據**不足以支持「籌碼已被證明有效」**：它只給了兩者各自對 0 的信賴區間，
沒有給 paired 差值的區間；「一個顯著、另一個不顯著，所以兩者有差異」是統計謬誤。
且該報告用的是舊母體、seed 7、h10/tp6/sl3、q95，與本問題差距很大。

## 若這條線被 kill，下一個方向（顧問 D3，尚未執行、非本 charter 範圍）

加入**全市場 context** 的 price-only challenger：lagged `Y9999` 20 日報酬與相對報酬
`stock_ret_20 − market_ret_20`，其餘一律不動。理由是失效條件正是「全市場上漲但高分股
更極端地下跌」，模型缺的不是另一個單標的震盪指標，而是判斷同一個 `ret_20 = −19%`
在普跌與普漲環境中的不同含義。

顧問同時警告**不要**重跑現成的 sector bundle——該線已有負面結果
（select 段輸 price+chip 0.074pp、Jaccard 僅 marginal）。
