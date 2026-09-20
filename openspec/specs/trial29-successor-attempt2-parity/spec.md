# trial29-successor-attempt2-parity Specification

## Purpose
規範經明確授權的 Trial 29 successor parity attempt 2，以獨立 identity 對 frozen candidate 與 judge v2
執行至多一次 byte-exact engineering replay，且不增加試模數、不改研究候選或觸發 prospective 副作用。
## Requirements
### Requirement: Attempt 2 必須由明確授權與舊 terminal 共同定義
系統 SHALL 建立獨立 attempt identity，綁定使用者明確授權、attempt 1 candidate／incident／terminal state hashes、
Trial 29 bundle與 judge v2 commit。Attempt 2 MUST 使用新 namespace，且不得覆寫或 resume attempt 1。

#### Scenario: Attempt 1 evidence漂移
- **WHEN** attempt 1 candidate、incident、state或封存 commit任一不符
- **THEN** 系統 MUST 在建立 attempt-2 pre-call artifact前fail closed

### Requirement: Attempt 2 不得改變研究候選
系統 SHALL 逐 byte 沿用 Trial 29五模型、16-feature order、threshold、native-NaN、eligibility、membership、
portfolio policy與burned golden oracle，並標記 `counts_as_trial=false`、`refit_performed=false`、
`confirmation=false`。

#### Scenario: Candidate executable identity漂移
- **WHEN** 任一模型hash、feature order、threshold、policy或golden hash不同
- **THEN** 系統 MUST 停止且不得重新fit、score、重算q99或呼叫judge

### Requirement: 所有可預先驗證項目必須在judge-call boundary前完成
系統 SHALL 在不可逆 state 前完成golden columns恢復、closed-schema validation、market payload重建、source／
universe／calendar驗證、v2 request validation、canonical serialization與pre-call exact-set read-back。

#### Scenario: Offered columns order錯誤
- **WHEN** golden offered frame無法精確恢復為sealed `ROW_COLUMNS`
- **THEN** 系統 MUST 在append durable judge-call marker前停止，且不消耗attempt 2的judge call

### Requirement: Judge v2最多呼叫一次
系統 SHALL 在pre-call seal通過後append `judge_call_committed`，再呼叫commit-pinned
`adjudicate_external_portfolio_v2`至多一次。Marker已存在時，任何後續invocation MUST 禁止再次呼叫judge。

#### Scenario: Marker後process中斷
- **WHEN** state終止於`judge_call_committed`且沒有完整result
- **THEN** 系統 MUST 回報或封存`judge_call_interrupted` terminal，不得重放judge

### Requirement: Attempt 2 parity必須byte-exact
系統 SHALL 嚴格比較212 trades、每筆trade canonical bytes、daily equity canonical bytes與四個raw metrics bytes；
不得以epsilon、ULP、rounding、Decimal或display equality通過。

#### Scenario: 所有bytes相同
- **WHEN** trades、equity與raw metrics exact-set全部等於legacy golden
- **THEN** 系統 MUST 發布唯一`parity_passed` result並append terminal pass state

#### Scenario: 任一byte不同
- **WHEN** 任一trade、equity或raw metric canonical bytes不同
- **THEN** 系統 MUST 發布`candidate_identity_mismatch` terminal並停止

### Requirement: Attempt 2不得執行prospective或infrastructure副作用
本change SHALL 僅執行burned engineering parity；不得讀prospective outcome、執行正式judge／p-value／booking，
亦不得進行storage upload、family reservation或cutover。

#### Scenario: Engineering parity通過
- **WHEN** attempt 2結果為`parity_passed`
- **THEN** 系統只能宣稱engineering parity通過並指出後續另行恢復preparation，不得宣稱正式策略成功
