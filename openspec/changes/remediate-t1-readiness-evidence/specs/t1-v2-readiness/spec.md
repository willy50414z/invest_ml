## ADDED Requirements

### Requirement: Coverage remediation 必須逐筆守恆
系統 SHALL 以 v1 canonical report 的 186 筆 `(symbol, source, reason)` multiset 建立 remediation ledger；每筆恰有一個 disposition，輸入與輸出總數及 identity MUST 完全相等。

#### Scenario: 有證據的修復
- **WHEN** violation 具備通過驗證的 independent non-applicability、window zero-activity、backfill 或 known holding residual evidence
- **THEN** 系統記錄唯一 disposition、evidence hash 與 consumer rule，並保留原 v1 identity

#### Scenario: 未知或重複 disposition
- **WHEN** 任一 violation 缺 disposition、有多個 disposition、證據無法驗證或 exact multiset 不守恆
- **THEN** remediation 為 blocking，T1-v2 canonical 不得執行

### Requirement: 各來源缺口不得以共同 whitelist 洗白
系統 SHALL 分別處理 14 檔衍生 unknown、財報 48、holding 30、lending 18 與 chip 2，並沿用各來源的獨立證據規則；不得擴充既有 holding/broker allowlist 來涵蓋其它原因。

#### Scenario: Lending 檔案存在但窗內零活動
- **WHEN** lending source 在全期有檔案但 readiness window 沒有 row
- **THEN** 系統只在 window-bound raw attestation 驗證為零活動後標記通過，不得套用 `source_file_absent` 規則

#### Scenario: 財報零事件
- **WHEN** symbol 與 financial source 在 evaluation window 有適用交集但 statement/ratio event count 為零
- **THEN** 系統須查驗 natural key、announce clock、source coverage 與 materialization；沒有完整證據即維持 blocker

#### Scenario: Chip 窗內缺 bar
- **WHEN** chip 有 in-span missing bar
- **THEN** 系統須以原始來源對帳且只接受可重驗回補；無法回補則維持 blocker

### Requirement: Boundary warm-up 必須按可評分列驗證
系統 SHALL 為每個 `(symbol, feature)` 計算 source-relative `eligible_from`，並保證任何 score/entry row 不早於所有 required feature 的 eligibility；全 universe 最小 pre-select bars 與 mixed status 不得單獨決定 gate。

#### Scenario: Select 中途上市
- **WHEN** symbol 在 select window 才開始交易
- **THEN** 系統在其 warm-up 完成前禁止 score/entry，完成後允許正常 eligibility，不得整檔排除

#### Scenario: 任一提早評分列
- **WHEN** 任一 score/entry row 早於其 required warm-up budget
- **THEN** boundary gate 必須 fail，並列出 symbol、feature、decision date 與差額

### Requirement: v1 不可重跑且 v2 必須使用新 identity
系統 MUST 保留 `invest_ml.t1_full/v1` 及 20260909Z run 不變，並以 `invest_ml.t1_full/v2`、獨立 run root、v1/blocker hash 引用與新的 canonical authorization 執行修復後 readiness。

#### Scenario: 嘗試覆蓋或重跑 v1
- **WHEN** caller 指定 v1 run root、既有 run id 或企圖重新發布 20260909Z
- **THEN** 系統必須在載入/fit/ledger 前拒絕

### Requirement: T1-v2 preflight 與 canonical publish 必須分流
系統 SHALL 提供可重跑且不發布、不寫 ledger、不產 readiness outcome 的 outcome-blind preflight；只有最後一次 preflight 合格、worktree clean 且 canonical input fingerprint 完全相同時，才允許一次 canonical publish。

#### Scenario: 合格 preflight
- **WHEN** 除既有 holding exact residual 外所有 coverage、warm-up、leakage、training feasibility、applicability 與 fingerprint checks 都通過
- **THEN** 系統輸出可供 canonical mode 驗證的 preflight fingerprint，但不寫 readiness ledger

#### Scenario: Preflight 後輸入漂移
- **WHEN** canonical mode 的 code/data/config/universe/source fingerprint 與合格 preflight 不同
- **THEN** 系統在 fit/publish/ledger 前停止並寫 blocker

#### Scenario: Canonical v2 使用 applicability
- **WHEN** canonical v2 通過但消費 temporal applicability exemption 或 known holding residual
- **THEN** `readiness_outcome` 最多為 `qualified_pass`，不得為 `clean_pass`

### Requirement: T1-v2 通過前不得啟動財報 trial lane
系統 SHALL 在 T1-v2 `clean_pass` 或 `qualified_pass` 前阻止 `reopen-mvp-pit-financials` 的 outcome-blind audit、preregistration、model fit 與 trial 28 event。

#### Scenario: V2 仍有 blocker
- **WHEN** T1-v2 preflight 或 canonical run 回報未知/非允許 residual
- **THEN** 系統留下單一 blocking artifact，MVP trial count 保持 27，且不讀 screen outcome

#### Scenario: V2 正式通過
- **WHEN** canonical T1-v2 通過且 ledger/report/provenance 驗證完成
- **THEN** 系統只解除 parent change 到 7.4/8.1 的前置封鎖，不在本 change 自動 fit 財報模型
