# prospective-t3-v2-seal Specification

## Purpose
規範 T3-v2 prospective candidate、family reservation 與 calendar-only cutover seal，將新證據與 legacy T3
隔離，並在未來 decision window 與 outcome tail 完整前禁止 outcome access 與正式裁決。
## Requirements
### Requirement: T3-v2 必須與 legacy T3 證據隔離
系統 SHALL 為 T3-v2 使用新的 evidence namespace、schema 與 append-only state ledger，並保留 legacy T3 audit、window、H-1 `unverifiable` 結論及原始檔案不變。新 namespace 不得以移除歷史檔、縮小 audit scope、人工 clean classification 或改 gate 的方式繼承 clean 狀態。

#### Scenario: Legacy audit 仍不可驗證
- **WHEN** T3-v2 seal 已建立
- **THEN** 現行 `invest_ml.t3_holdout_2024_audit/v1` 仍 MUST 報告原六面狀態與 `ok=false`，T3-v2 readiness 只能從新 namespace 的 exact-set 證據判定

### Requirement: Candidate seal 必須綁定 Trial 29 原始 bytes
系統 MUST 驗證並封存 Trial 29 bundle commit、manifest SHA-256、所有 declared file hashes、五個 LightGBM model bytes、固定 threshold、16-feature 順序、missing policy、universe rule、direction、entry delay、exit policy、slots、sizing 與 fee。seal 不得 refit、重算 q99、改模型文字或覆寫原 bundle。

#### Scenario: 任一 model byte 漂移
- **WHEN** 現地 Trial 29 bundle 任一 model 或 manifest hash 與 seal 輸入不符
- **THEN** 系統 MUST 在 cutover 與 future-data access 前 fail closed，寫 `candidate_identity_mismatch` 且不得產生替代 artifact

### Requirement: Cutover 必須來自已提交的 family reservation
系統 SHALL 先完成 judge dependency、parity、infrastructure、candidate remote durability 與 registry family reservation，才以 reservation committed timestamp 產生唯一 cutover seal。family SHALL 綁定穩定的 Trial 29 prospective lineage，不得把不同日期字串當成重設 denominator 的新 family。

#### Scenario: 尚未預約 family serial
- **WHEN** operator 嘗試產生 cutover 但 registry 尚無該 lineage 的唯一 committed reservation
- **THEN** 系統 MUST 拒絕產生 seal，且不得自行以本機時間或檔案 mtime 代替 reservation timestamp

#### Scenario: 已存在相同 lineage reservation
- **WHEN** registry 已有相同 candidate/window-rule lineage 的 active 或 terminal serial
- **THEN** 系統 MUST 對帳並沿用該 serial 或 fail closed，不得建立第二個 family/serial 來取得新 alpha

### Requirement: Prospective window 必須以 calendar-only 規則推導一次
seal MUST 固定 embargo boundary、TWSE session calendar identity、decision-session count與 20-session outcome tail。start SHALL 為 cutover UTC date次日加一個 calendar month後的第一個正式 TWSE session；decision-session count SHALL 等於 burned screen中具有完整 20-bar follow-up的正式 session數；end SHALL 是從 start起第 N個 session。日期不得依 signal count、coverage、result或人工作業改變。

#### Scenario: Future end 尚不能具體化
- **WHEN** cutover時未來完整交易日曆尚不存在
- **THEN** seal MUST 保存 start boundary、calendar source contract與固定 N，而不是猜測 end date；實際 end只能在第 N個session出現後機械具體化

#### Scenario: Window 或 tail 尚未完整
- **WHEN** decision sessions少於 N或end後正式sessions少於20
- **THEN**狀態 MUST 維持 `waiting_for_future_holdout`，不得讀 outcome、執行 judge或 booking

### Requirement: Preparation state machine 必須 append-only 且不可跳級
系統 SHALL 僅允許 `draft -> dependency_ready -> parity_passed -> infrastructure_ready -> family_reserved -> sealed -> waiting_for_future_holdout`。每個轉移 MUST 綁定 input/output hashes；失敗寫 terminal blocker，不得覆寫舊 event。

#### Scenario: Preflight 次序不完整
- **WHEN** 上一步狀態或 evidence hash 缺失、重複、衝突或無法驗證
- **THEN** 下一步 MUST 在任何有副作用的操作前拒絕，且 ledger 保留原狀或只追加具名 blocker

### Requirement: 本 change 不得存取 prospective outcome
本 change SHALL 只完成 preparation 並停在 `waiting_for_future_holdout`。除了明載為 burned parity oracle 的 2022–2023 資料外，程式、測試與 artifact producer不得讀 prospective decision window或tail的 realised return、label、outcome或績效。

#### Scenario: 實作嘗試執行 future judge
- **WHEN** 本 change 的 driver被要求進入 `outcome_access_started`或產生正式 p-value
- **THEN** 系統 MUST 拒絕並指向未來獨立 execution change，不得以 CLI flag繞過

### Requirement: 並行工作不得產生多個正式執行者
composite-policy、signal producer、schema/tests與storage preflight MAY 在不同 worktree並行；seal、family reservation與state ledger MUST 由單一 coordinator序列化。任何 worktree不得執行正式 judge或預約同一 lineage的第二個serial。

#### Scenario: 兩個 worktree 競爭 reservation
- **WHEN** 第二個 process發現相同 lineage已有 reservation或 advisory lock
- **THEN** 第二個 process MUST fail closed並只報告既有 identity，不得另取 trial/family id
