## ADDED Requirements

### Requirement: Successor parity必須重用已提交的單一golden oracle
parity SHALL 先驗證commit `e034b22`中offered scores、legacy trade ledger、legacy daily equity、raw metrics、v1 result與terminal blocker的exact-set及hash，再以相同frozen source/universe/calendar重建judge market payload。不得重跑fit、legacy model selection或比較替代oracle。

#### Scenario: Golden artifact hash不符
- **WHEN** 任一既有offered、legacy ledger/equity、result或blocker bytes與sealed hash不同
- **THEN** successor MUST 在judge v2執行前fail closed

### Requirement: Successor parity仍必須byte-exact
judge v2 replay SHALL 精確重現212 trades、每筆symbol/entry/exit/notional/gross/net、每個daily equity point與四個raw metrics的canonical bytes。epsilon、ULP、rounding、Decimal量化或display equality不得構成pass。

#### Scenario: 所有bytes相同
- **WHEN** trade count、ledger、daily equity與raw metrics hashes全部等於legacy golden
- **THEN** 系統 MUST append唯一`parity_passed` event並允許進入infrastructure preflight

#### Scenario: 任一float byte不同
- **WHEN** 任一notional、equity point或raw metric canonical bytes不同
- **THEN** 系統 MUST append successor terminal `candidate_identity_mismatch`並停止，不得調整judge、producer、fee、threshold、window或parity規則追平

### Requirement: Successor parity只能執行一次
系統 SHALL 以單一coordinator lock、clean checkpoint與append-only state保證同一successor identity最多執行一次burned judge v2 replay。rerun不得建立新candidate id、family alias或第二份結果。

#### Scenario: 已存在terminal或pass result
- **WHEN** operator再次要求對同一candidate SHA執行parity
- **THEN** driver MUST 驗證既有bytes後回報既有終態，不得重新呼叫judge

### Requirement: Parity不計trial或confirmation
successor parity SHALL 標記`engineering_oracle_only=true`、`counts_as_trial=false`、`confirmation=false`、`prospective_outcome_accessed=false`與`diagnostic_only=true`。結果不得寫入正式FDR registry或宣稱策略已確認。

#### Scenario: Parity通過
- **WHEN** byte-exact gate全部通過
- **THEN** 文件只能宣稱engineering parity pass，不得宣稱formal verdict、FDR pass或prospective confirmation

### Requirement: 通過後才能恢復prospective preparation
只有successor parity passed後，系統 SHALL 依序完成MinIO/registry真實preflight、candidate remote exact-set read-back、同一base family唯一reservation、calendar-only cutover seal並停在`waiting_for_future_holdout`。任一步失敗只寫具名blocker，不得跳級。

#### Scenario: Storage preflight失敗
- **WHEN** client/env/bucket/put/stat/read-back/cleanup或candidate remote exact-set任一不通過
- **THEN** 系統 MUST 停止且不得建立family reservation或cutover

### Requirement: Future window不得依結果調整
cutover SHALL 沿用原calendar-only規則：reservation UTC date次日加一calendar month後第一個正式TWSE session為start；decision-session count等於burned screen中具有完整20-bar follow-up的session數；end後再要求20個正式sessions。signal count、coverage、績效或人工延誤不得改變window。

#### Scenario: Calendar尚未公布完整end或tail
- **WHEN** 未來session不足以具體化第N個decision session或20-session tail
- **THEN** seal/state MUST 維持`waiting_for_future_holdout`，不得讀outcome或執行正式judge
