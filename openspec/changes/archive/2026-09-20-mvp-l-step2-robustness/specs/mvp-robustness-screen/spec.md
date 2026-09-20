## ADDED Requirements

### Requirement: 預註冊先於執行

系統 SHALL 要求 ② 的判準文件在任何 ② 執行紀錄產生**之前**已 commit 進版控。
判準一旦 commit，SHALL NOT 因為看到執行結果而修改;要改只能以 amendment 形式追加，
並明確標示為 post-result。

#### Scenario: 判準已先落地
- **WHEN** 預註冊文件已 commit，且其後才產生 ② 的執行紀錄
- **THEN** 該批紀錄具備 pre-registered 地位，判準的 commit sha 早於每一份紀錄的 `code.sha`

#### Scenario: 看到結果後才想改判準
- **WHEN** ② 已產生任何一份執行紀錄，之後有人要調整 R1–R4 的任一數值
- **THEN** 該調整 SHALL 記為 post-result amendment，且 SHALL NOT 覆寫原判準文件

### Requirement: 檢定對象為門檻主效果

系統 SHALL 以**勝率的門檻主效果**作為 ② 的檢定對象，而非任何單一組態的絕對績效。
每個 seed SHALL 重跑完整 2×2（`threshold_q` ∈ {0.95, 0.99} × `slots` ∈ {10, 40}），
主效果 SHALL 以與步驟 ① 相同的算法求得（兩個倉位設定下 q99 減 q95 的平均）。

#### Scenario: 單一 seed 的主效果
- **WHEN** 某個 seed 的四格結果齊備
- **THEN** 該 seed 的勝率門檻主效果 = ((q99_s10 − q95_s10) + (q99_s40 − q95_s40)) / 2

#### Scenario: 四格不齊
- **WHEN** 某個 seed 的 2×2 有任一格缺漏或執行失敗
- **THEN** 該 seed SHALL NOT 計入 R1／R2 的分母，且整批 SHALL 判為不完整而非部分通過

### Requirement: R1 方向一致性

系統 SHALL 要求 5 個預註冊 seed 的勝率門檻主效果**全部為正**（5/5）。

#### Scenario: 全部同號
- **WHEN** 5 個 seed 的主效果皆 > 0
- **THEN** R1 判定 pass

#### Scenario: 任一 seed 翻負
- **WHEN** 任一 seed 的主效果 ≤ 0
- **THEN** R1 判定 fail，且整個 ② 判定 fail（四道 gate 為合取）

### Requirement: R2 幅度保留

系統 SHALL 要求 5 個 seed 的勝率門檻主效果**中位數 ≥ 5.0 個百分點**。

#### Scenario: 幅度足夠
- **WHEN** 5 個主效果的中位數 ≥ 5.0pp
- **THEN** R2 判定 pass

#### Scenario: 方向對但幅度不足
- **WHEN** 5 個主效果皆為正但中位數 < 5.0pp
- **THEN** R2 判定 fail——只有方向沒有幅度等於承認效果可以無限小

### Requirement: R3 年度一致性

系統 SHALL 將評估窗拆成 2022 與 2023 兩段，並要求**兩段的勝率門檻主效果皆為正**。
判準 SHALL 針對 lift（同一年內 q99 對 q95 的相對差），SHALL NOT 要求兩年的絕對 CAGR 為正
——2022 為台股空頭年，要求絕對報酬會讓 ② 因與假設無關的市場環境理由失敗。

#### Scenario: 兩年皆有效果
- **WHEN** 2022 段與 2023 段的主效果皆 > 0
- **THEN** R3 判定 pass

#### Scenario: 效果只存在於單一年度
- **WHEN** 其中一年的主效果 ≤ 0
- **THEN** R3 判定 fail

### Requirement: R4 沿用既有成本 gate

系統 SHALL 沿用既有的 `stress_fee` 成本判準，SHALL NOT 為 ② 新增或放寬任何成本 gate。

#### Scenario: 成本判準未被更動
- **WHEN** ② 執行完畢
- **THEN** `GATES` 常數的 `min_cagr`／`max_drawdown`／`stress_fee` 三個值與步驟 ① 逐字相同

### Requirement: 分年評估不得引入截斷不對稱

系統 SHALL 以**單一 fit ＋ 事後按年切分結果**的方式取得分年績效。
SHALL NOT 以「分別用 2022、2023 當評估窗各跑一次 `prepare_arm`」的方式取得
——`build_panel` 的尾端等於評估窗結束，panel 尾端的列因 label 解不出而被 `dropna()` 丟棄，
會讓 2022 段少掉年底約一個 horizon 長度的訊號而 2023 段不會，形成分年比較最不該有的不對稱。

#### Scenario: 分年結果來自同一個 fit
- **WHEN** 取得 2022 段與 2023 段的組合績效
- **THEN** 兩段 SHALL 來自同一個 `ArmContext`，其 `evaluate` 涵蓋完整的 2022-02-01~2023-12-31

#### Scenario: 截斷不對稱的反例
- **WHEN** 以 `evaluate` 結束於 2022-12-31 的方式單獨建構 2022 段
- **THEN** 該做法 SHALL 被測試擋下或明確標示為不可用於 R3 判定

### Requirement: seed 集合預先固定且排除發現用 seed

系統 SHALL 使用預註冊的 seed 集合 `{1, 2, 3, 4, 5}`。
SHALL NOT 將步驟 ① 的發現用 seed `7` 計入 R1／R2 的統計
——以同一次抽樣既發現又驗證不構成獨立證據;seed 7 的結果 SHALL 作為發現實例單獨列出對照。

#### Scenario: 統計只用預註冊 seed
- **WHEN** 計算 R1 的 5/5 與 R2 的中位數
- **THEN** 分母為 seed 1–5，不含 seed 7

#### Scenario: 發現實例仍須可見
- **WHEN** 報告 ② 的結果
- **THEN** seed 7 的既有結果 SHALL 並列呈現，並標示其為發現用 seed 而非驗證樣本

### Requirement: 試模計數與事後挑選禁令

整個 ② SHALL 記為**一次**試模（累計 19 → 20），理由是 seed 集合、格點、四道 gate 與決策規則
全部事先固定，無選擇自由度。
執行後 SHALL NOT 以任何單一 seed 的表現作為結論——一旦挑選，② 即退化為 20 次 retroactive
試模，計數 SHALL 相應改記。

#### Scenario: 依複合估計量記帳
- **WHEN** ② 依預註冊協定完整執行且未事後挑選
- **THEN** 試模計數增加 1，總數為 20

#### Scenario: 事後挑選最佳 seed
- **WHEN** 結論改為引用某個表現最好的單一 seed
- **THEN** 該行為 SHALL 使計數改記為 20 次獨立試模，且結果失去 pre-registered 地位

### Requirement: ② 通過不等於 MVP 通過

系統 SHALL 在判準文件與結果報告中明確記載：② 的四道 gate 與 ① 的三道 MVP 門檻是
**不同層次的判準**。② 全過 SHALL NOT 被表述為 MVP 有通過的組態。

#### Scenario: 四道 gate 全過時的正確表述
- **WHEN** R1–R4 皆 pass
- **THEN** 結論 SHALL 表述為「門檻效果穩健」，且 SHALL 同時記載 q99 兩格仍 FAIL CAGR gate
  （+9.36%／+5.34% vs 預註冊的 10%）

#### Scenario: 紀錄仍非裁決
- **WHEN** ② 的任一份執行紀錄產生
- **THEN** 該紀錄 SHALL 帶 `not_a_verdict: true`，且不含 p 值、null pool 或 FDR 欄位
