# financial-candidate-signal-replay Specification

## Purpose
規範 Trial 29 frozen ensemble 的 outcome-free PIT 重放、未來 universe membership 與 canonical offered-score
payload，使正式候選可在不 refit、不重選 threshold、不讀未來報酬的前提下精確重現。
## Requirements
### Requirement: Ensemble loader 必須精確重放 frozen policy
系統 SHALL 依 Trial 29 manifest順序載入五個 LightGBM text models，對固定 16-column matrix取 probability arithmetic mean，並使用 frozen numeric threshold `0.4984018225671295`。不得以單一seed、median、vote、重新估 threshold或新模型取代。

#### Scenario: 模型順序或 feature 順序改變
- **WHEN** loader發現model exact-set、seed順序、feature欄序、threshold或LightGBM bytes不符seal
- **THEN** 系統 MUST 在 scoring前失敗，不得自動排序、刪欄、補欄或 refit

### Requirement: Producer output 必須 outcome-free
producer SHALL 只輸出每個 candidate row的 decision time、next execution time、symbol、ensemble score、threshold pass、membership/tradability/source dispositions與evidence hashes。production path MUST NOT import或讀取label、`exit_offset`、realised return、portfolio result、outcome、CAGR、勝率、期望值、報酬率或回撤。

#### Scenario: 未來 follow-up 不可用
- **WHEN** producer處理一個合法decision row但其未來20 bars尚不存在
- **THEN** producer MUST 仍只依當時可得feature與frozen policy決定offered狀態，不得先看未來再刪除該row

#### Scenario: Outcome dependency 被注入
- **WHEN** mutation test讓producer能取得`make_labels`、`exit_offset`或future return
- **THEN** import boundary或behavioral guard MUST 失敗，證明正式producer無法以該資訊改變payload

### Requirement: Future universe 必須沿用 frozen PIT rule
每年membership SHALL 由 frozen `mid_small` year-1 liquidity ranking rule導出，再與frozen 861-symbol financial eligibility set相交。系統不得加入新上市標的、從large或下一順位補位、依future feature coverage換成員或因結果刪除成員。

#### Scenario: Future member不在frozen eligibility set
- **WHEN** year-1 liquidity rule選到一個不在861-symbol set的symbol
- **THEN** 系統 MUST 排除並記錄`outside_frozen_eligibility`，不得補入排名下一檔維持固定數量

#### Scenario: Frozen member缺PIT來源
- **WHEN** retained member在future source-range沒有符合契約的statement/ratio/dividend disposition
- **THEN** readiness MUST fail closed；不得填0/median、刪feature、刪symbol或改用另一來源

### Requirement: Offered-score payload 必須可重放且exact-set封閉
payload SHALL 使用canonical schema、穩定排序與逐檔SHA-256，綁定candidate seal、source snapshot、universe membership、decision window rule與producer commit。consumer MUST 雙向驗證declared rows/files exact-set，拒絕undeclared、missing、duplicate或nonfinite score。

#### Scenario: 重放相同 input
- **WHEN** 在同一commit、bundle、source snapshot與calendar rule重放producer
- **THEN** payload bytes與SHA-256 MUST 完全相同

### Requirement: Burned parity 必須是單一路徑工程驗證
cutover前 SHALL 以既有2022–2023 screen建立canonical legacy oracle，再要求portfolio-aware judge對同一offered payload精確重現212 trades、每筆symbol/entry/exit/notional、daily equity bytes與四個raw metrics。parity不計新trial，不得產生confirmation宣稱，也不得比較替代政策。

#### Scenario: Parity 完全相同
- **WHEN** trade-ledger、equity與metrics hashes全部等於oracle
- **THEN** 系統 MAY append `parity_passed`並繼續infrastructure preflight

#### Scenario: 任一 parity 欄位不同
- **WHEN** trade數、任一trade欄位、equity point或raw metric不同
- **THEN** 系統 MUST append terminal `candidate_identity_mismatch`並停止；不得調fee、tie-break、terminal policy、threshold或window追平

### Requirement: Composite policy 必須涵蓋所有可執行 bytes
系統 SHALL 將五模型文字、threshold、feature spec、source/universe rules與portfolio policy封成單一hash root或具等價transitive hash closure的composite policy。原Trial29 bundle保持read-only；新artifact MUST 反向引用其commit與manifest。

#### Scenario: 遠端只存到manifest而漏model bytes
- **WHEN** candidate remote exact-set缺任一transitively declared policy file
- **THEN** durability gate MUST FAIL，即使本機manifest hash本身正確也不得seal
