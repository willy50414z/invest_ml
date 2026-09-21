## ADDED Requirements

### Requirement: Readiness 必須 outcome-blind 且綁定既有 seal
系統 SHALL 在任何 prospective outcome access前驗證 candidate、cutover、future handoff、remote exact-set、
reservation、judge/producer commits與 append-only preparation ledger皆與既有 sealed hashes完全相符。
readiness只可讀 date-only calendar與資料來源 metadata，不得讀 realised return、label、trade、equity、
p-value或績效。

#### Scenario: Sealed identity 漂移
- **WHEN** 任一 local/remote artifact、reservation、commit或 ledger chain與 cutover seal不符
- **THEN** preflight MUST fail closed且不得建立`ready`、讀 outcome、呼叫judge或建立第二個reservation

#### Scenario: 重複執行等待狀態檢查
- **WHEN** operator在future window尚未完整時多次執行status或preflight
- **THEN** 系統 MUST 只回報相同sealed identity與目前calendar進度，不得修改seal、正式state或family

### Requirement: Prospective window 必須由正式 calendar 機械具體化一次
系統 SHALL 只接受可追溯、遞增唯一且不含市場結果欄位的`TWSE_official_sessions/v1` date-only snapshot，
從 sealed boundary `2026-10-21`起取第一個session為start、第447個為end、第467個為tail_end。calendar
materialization MUST 保存來源、涵蓋範圍、raw/normalized hashes與sealed rule identity，且不得依signal、
coverage、價格row或結果改變日期。

#### Scenario: Decision window 或 tail 不完整
- **WHEN** boundary起可驗證的正式sessions少於467個
- **THEN** 狀態 MUST 維持`waiting_for_future_holdout`且`outcome_access_permitted=false`，不得猜end/tail_end

#### Scenario: Window 首次完整
- **WHEN** boundary起已有至少467個正式sessions且sealed identity全部通過
- **THEN** 系統 MUST 原子發布唯一`window-materialization`並append首筆`ready` event；後續執行只能接受相同bytes

#### Scenario: Calendar來源不符契約
- **WHEN** calendar含重複／逆序日期、缺來源hash、混入OHLCV/outcome欄位或只是個股價格日期union
- **THEN** 系統 MUST 回具名calendar blocker且不得進入`ready`

### Requirement: Offered-score payload 必須先以 causal sealed producer封存
系統 SHALL 只用 sealed Trial 29模型bytes、16-feature順序、threshold、missing policy、universe、direction與
portfolio policy，對具體化的447-session decision window產生offered scores。每列feature cutoff不得晚於該
decision timestamp，payload MUST 保存完整date coverage、source/PIT/universe fingerprints與closed-schema hash，
且不得包含realised return或依未來績效篩選資料。

#### Scenario: Producer identity或PIT coverage不符
- **WHEN** 模型／規則漂移、feature使用未來announce資料、source缺口或payload未涵蓋精確decision sessions
- **THEN** 系統 MUST 在judge前停止並留下terminal incident，不得改模型、補另一窗或另建family

#### Scenario: 正式窗沒有任何offered signal
- **WHEN** sealed producer對完整decision window輸出零列offered scores
- **THEN** 系統 MUST 記錄`zero_signal` terminal incident並封存此serial，不得放寬threshold或自動重跑

### Requirement: Outcome access 與 judge 必須 exactly-once
正式執行 SHALL 由單一coordinator持有跨程序lock，先驗證`ready`與reservation後 durable append
`outcome_access_started`，才可materialize forward market data並呼叫sealed
`adjudicate_external_portfolio_v2`。正式call MUST 固定B=10,000、seed=29、one-sided greater、statistic
`net_total_return`及sealed portfolio policy，且同一reservation最多呼叫一次。

#### Scenario: 一般執行在window未ready
- **WHEN** operator呼叫execute但缺少有效materialization或`ready` event
- **THEN** 系統 MUST 在任何outcome source讀取前拒絕

#### Scenario: 重複或並行執行
- **WHEN** 第二個process競爭lock，或ledger已有`outcome_access_started`／judge-call receipt
- **THEN** 第二次正式judge MUST 被拒絕；系統只能指向既有incident、package或reconciliation狀態

#### Scenario: Outcome access後計算失敗
- **WHEN** market materialization或judge在durable verdict發布前例外
- **THEN** 系統 MUST append terminal incident並保留既有serial，且不得換window/seed/model或自動重呼judge

### Requirement: Judge結果必須先形成不可變本機verdict package
系統 SHALL 在任何verdict upload或booking前，以closed exact-set原子發布request、offered payload、market
fingerprints、raw judge result、trade ledger、daily equity、null configuration/iterations、raw metrics、
source/universe fingerprints、sealed identities與manifest。manifest及所有member hashes MUST 先fsync並綁入
`adjudicated_unbooked` event。

#### Scenario: Durable publish完成
- **WHEN** judge成功回傳且每個artifact通過closed-schema與hash驗證
- **THEN** 系統 MUST 原子發布唯一package並進入`adjudicated_unbooked`，後續不得重算任何member

#### Scenario: Package不完整
- **WHEN** 任一核心檔案缺失、未fsync、hash不符或package目錄含undeclared member
- **THEN** 系統 MUST 拒絕upload與booking，留下terminal incident且不得重呼judge

### Requirement: 四個基礎策略條件與FDR必須分開裁決
系統 SHALL 以未四捨五入raw values嚴格計算`win_rate > 0.40`、`expectancy > 0`、
`net_total_return > 0.20`與`max_drawdown_magnitude < 0.30`，四項全真才令
`basic_strategy_success=true`。online-FDR SHALL 獨立決定`booked_pass|booked_fail`；promotion只有
basic success與FDR pass同時成立才為true。

#### Scenario: 經濟通過但FDR失敗
- **WHEN** 四個基礎條件全過且online-FDR不拒絕null
- **THEN** terminal record MUST 同時保存`basic_strategy_success=true`、`booked_fail`與`promotion=false`

#### Scenario: FDR通過但經濟失敗
- **WHEN** online-FDR通過但至少一個基礎條件失敗
- **THEN** terminal record MUST 保存FDR pass、`basic_strategy_success=false`與`promotion=false`

### Requirement: Upload與booking只能重送相同bytes
系統 SHALL 將immutable verdict package逐檔上傳到sealed namespace，並以remote exact-set、size與downloaded
SHA-256驗證後才呼叫既有reservation的`book_external_portfolio`。中斷後只可從已發布package執行upload或
booking reconciliation；不得重新materialize outcome或呼叫judge。

#### Scenario: Upload後booking中斷
- **WHEN** remote exact-set已驗證但registry booking尚未完成
- **THEN** reconcile MUST 以相同manifest與raw-result hashes重試booking，registry若已用相同bytes終結則回傳既有response

#### Scenario: Remote或registry已有不同bytes
- **WHEN** expected namespace或reservation已綁定不同manifest、raw result或booking input hash
- **THEN** 系統 MUST fail closed並記錄`family_conflict` incident，不得覆寫或建立新serial

### Requirement: Future evidence必須append-only且文件同步
系統 SHALL 將future state、window materialization、one-shot receipt、terminal incident、remote attestation與
booking response保存在新的execution evidence子命名空間，反向引用cutover SHA與reservation。任何正式
terminal結果 MUST 同步更新`notes/t3-v2/results.md`、具日期結果紀錄、`docs/06`，並依專案規則在`docs/07`
與`docs/README.md`移除已解等待項或記錄仍未解阻塞；legacy T3證據保持不變。

#### Scenario: 正式booking完成
- **WHEN** registry以既有serial回傳`booked_pass`或`booked_fail`
- **THEN** 系統 MUST append相同terminal state、保存response與remote hashes並同步文件，不得把booking pass單獨宣稱為策略成功

#### Scenario: Terminal incident完成
- **WHEN** execution依規格因zero signal、source/PIT gap、family conflict或outcome access exception終止
- **THEN** incident MUST 保存最後合法state、原因、已知hash與`automatic_retry_permitted=false`，文件不得宣稱已有正式verdict
