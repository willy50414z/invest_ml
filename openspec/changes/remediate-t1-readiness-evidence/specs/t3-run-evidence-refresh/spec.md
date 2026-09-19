## ADDED Requirements

### Requirement: Candidate inventory 必須以 fresh export exact set 為準
系統 SHALL 在分類前刷新 run-evidence export，依 canonical classification key 去重並輸出雙向 exact set；舊 blocking artifact 的候選數只作歷史 observation，不得用來補造或刪減分類。

#### Scenario: 舊記錄 28 與 fresh scan 不同
- **WHEN** fresh scan 得到 31 筆候選而舊 blocker 記 28
- **THEN** 系統記錄計數差異與組成，以 fresh 31 筆 exact set 驗收，且不得建立 phantom rows

### Requirement: Backup 與 T1 report 候選必須保留 unverifiable
系統 SHALL 將 backup 的 15 筆 unique report-window candidates 與 T1 report 的 1 筆 boolean window candidate 綁定 path/locator/digest/source-file SHA-256，並分類為 `unverifiable/unverifiable`；byte-identical 或人工理解不得賦予 producer identity。

#### Scenario: Backup 等於 trial ledger
- **WHEN** backup bytes 與 `runs/trials.jsonl` 完全相同
- **THEN** reports face 仍將 backup 視為沒有 producer declaration 的獨立來源，且 trials face 的 unverifiable 狀態不變

#### Scenario: T1 boolean applicability candidate
- **WHEN** scanner 遇到 `coverage.lending_zero_activity_audit.checks.applies_to.panel_window=true`
- **THEN** 在 closed producer schema 能機械排除其時間語義前，該候選保持 unverifiable

### Requirement: 文件 relocation 與 spanning drift 必須重新綁定
系統 SHALL 對 11 筆 line relocation 驗證 line bytes/hash 與既有 reason，並以新 locator 取代舊 row；對 4 筆 spanning file drift 重新掃描同列日期語義後，才可綁新 file hash。

#### Scenario: 純行號漂移
- **WHEN** line content hash 與既有 classification 完全相同但 line number 改變
- **THEN** 系統以新 locator 重建 classification 並移除 stale locator，不得同時保留兩列

#### Scenario: Spanning file 內容改變
- **WHEN** file SHA-256 改變
- **THEN** 舊 spanning attestation 失效；只有逐行重驗無 selection/load interval 才可建立新 `no_spanning_interval/clean`

### Requirement: T1 report shape-first paths 必須由封閉 schema 處理
系統 SHALL 對兩筆 `budget_understated_symbols` 使用 symbol-list schema、對 `manifest.repos` 使用 mechanical container 且繼續掃 descendants、對 `residual_gate.allowed_for` 使用 closed enum-list；不得以人工 classification 或忽略 locator 消除 finding。

#### Scenario: 合法封閉值
- **WHEN** path、container type、symbol list 與 enum values 全部符合 producer schema
- **THEN** 4 個 shape-first paths 完成機械 reconciliation，且 descendants 仍被正常掃描

#### Scenario: 未知型別或 enum
- **WHEN** 任一路徑出現非預期型別、未知 enum、非 symbol token 或未處理 descendant
- **THEN** reports face 必須保留 shape-first unresolved finding

### Requirement: Refresh 不得改變 legacy T3 裁決
系統 SHALL 保留 reports/trials 與 global audit 的 `unverifiable` 結論；classification、schema reconciliation 或 generation GC 都不得使 H-1 變成 clean certification。

#### Scenario: 所有新候選已收口
- **WHEN** unclassified 與 shape-first new findings 都完成 reconciliation
- **THEN** freshness 可通過，但 audit `ok` 仍為 false、legacy T3 不得執行正式裁決

### Requirement: Generation 發布與 GC 必須分兩階段
系統 SHALL 先原子發布並驗證新 immutable generation、active index、hash 與 `--check`，之後才在 generation lock 內 GC 非 active 衍生 generation，再次執行 `--check`；原始 run、ledger、backup 與 active generation MUST NOT 被刪除。

#### Scenario: 新 generation 尚未驗證
- **WHEN** active index、generation hash 或 freshness check 尚未通過
- **THEN** GC 不得執行，舊 generation 保留

#### Scenario: GC 後驗證
- **WHEN** 非 active generation 已依契約移除
- **THEN** 系統再次驗證 active generation 與來源 inventory，任一不一致即 fail closed
