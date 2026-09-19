## MODIFIED Requirements

### Requirement: T1-v2 preflight 與 canonical 執行必須維持一次性邊界
系統 SHALL 在雙 inventory 重建、source/materialization reconciliation 及完整測試通過後執行可重跑的 outcome-blind full T1-v2 preflight；只有 GO preflight 的完全相同 fingerprint、clean worktree 與可用 artifact storage 才能啟動唯一一次 canonical T1-v2。Full T1-v2 的 preflight／canonical 狀態與 Trial-28-specific readiness SHALL 使用不同 schema、artifact 與 consumer；full T1 NO-GO 不得被改寫為 GO，也不得將未被 Trial 28 使用的 source blocker傳播成 Trial 28 的否決條件。

#### Scenario: Full T1 preflight 仍為 NO-GO
- **WHEN** 任一 full T1 remediation blocker、applicability blocker、hash drift、coverage、warm-up、NaN、leakage、training feasibility 或 storage prerequisite 未通過
- **THEN** 系統寫入單一 full T1 preflight blocker並停止該 lane，不 fit、不 publish、不寫 readiness ledger，也不啟動 full T1 canonical；獨立的 Trial-28-specific lane MUST 只依自己的 dependency report判斷，不得藉此重解釋 full T1 結果

#### Scenario: Full T1 preflight GO 後 canonical 成功
- **WHEN** canonical input fingerprint 等於最後一次 full T1 GO preflight、ledger backup 已驗證且一次性 checkpoint 尚未消耗
- **THEN** 系統執行 frozen 300 canonical run，原子發布 v2 report/provenance/readiness outcome，並驗證 `holdout_look=false`、300 accounting、backup 與 ledger intent

#### Scenario: Canonical 前後出現漂移或失敗
- **WHEN** fingerprint 漂移、run id 已存在、publish 不完整、ledger 不一致或 canonical process 失敗
- **THEN** 系統停止並寫 blocker，MUST NOT 自動 retry、覆寫 run 或重解釋舊結果；Trial-28-specific artifact MUST NOT 被冒充為 full T1 修復證據

### Requirement: Canonical 通過只能解除既定 parent 前置封鎖
系統 SHALL 只在 full T1-v2 canonical 為 `clean_pass` 或 `qualified_pass` 且 report、provenance、ledger、backup 全部驗證成功後，發布該 full T1 lane 原有、指向 `reopen-mvp-pit-financials` 7.4／8.1 的 machine-readable handoff。另行建立的 Trial-28-specific readiness MAY 在沒有此 handoff時依其實際 dependency closure獨立解鎖 Trial 28，但 MUST backlink並保留 full T1 NO-GO，不得冒充此 canonical handoff。

#### Scenario: Full T1 parent handoff 成功
- **WHEN** full T1-v2 canonical 通過且 MVP trial count 仍為 27
- **THEN** full T1 handoff 解鎖原 parent 的 MinIO recheck 與 outcome-blind financial audit，但不自動執行 audit、preregistration、model fit 或 Trial 28

#### Scenario: Trial-28-specific readiness 獨立通過
- **WHEN** full T1 canonical 未通過，但 Trial 28 的實際依賴、固定 financial eligibility、audit與 started 前 guard 全部通過
- **THEN** Trial 28 MAY 依獨立 handoff繼續；full T1/T3 artifacts、雙 inventory、blockers與 status MUST 維持原值

#### Scenario: 禁止改寫 parent 研究契約
- **WHEN** 任一 full T1 或 Trial-28-specific handoff 產生
- **THEN** 系統保留 parent 已固定的單一模型變體與四個基本成功條件：勝率 >40%、淨期望值 >0、淨總報酬率 >20%、最大回撤絕對值 <30%，不得新增 gate 或以診斷指標取代它們
