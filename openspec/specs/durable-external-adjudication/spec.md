# durable-external-adjudication Specification

## Purpose
規範 T3-v2 使用外部 portfolio-aware judge、遠端 artifact 耐久性、統計 family 預約與正式裁決的
fail-closed 邊界，確保經濟條件與 FDR verdict 分開記錄，且 outcome access 後不得重跑。
## Requirements
### Requirement: Portfolio-aware judge 是正式裁決的必要外部依賴
正式T3-v2 SHALL 只使用invest_lab提供、版本與commit已封存的portfolio-aware pure adjudication API。該API MUST 同時對observed與null重放first-passage exit、10 slots、cash、position uniqueness、sizing與calendar equity；現有independent-event pooled API不得標記`fdr_eligible=true`。

#### Scenario: 姊妹 repo 尚未提供合格 API
- **WHEN** preflight找不到seal指定的portfolio judge schema/version或contract tests未通過
- **THEN** 系統 MUST 停在dependency blocker，不得在invest_ml重寫裁判或fallback到`adjudicate_external_signal_pooled`

### Requirement: Portfolio policy 必須與 Trial 29 identity 相同
judge SHALL 固定long、10 slots、initial equity 1.0、exit-before-entry、daily mark-to-market、score descending/symbol ascending stable tie-break、一檔一倉、`equity/10` sizing、cash constraint、next-bar close entry、20-bar timeout、TP 10%、SL 5%、same-bar stop-first與round-trip fee 0.005。terminal/missing-price政策 MUST 事前封存且observed/null相同。

#### Scenario: 同日 offered signals 超過可用 slots
- **WHEN** 當日通過threshold的候選多於free slots
- **THEN** judge MUST 只依sealed score/tie-break填倉，不得讀該筆未來return或以symbol事後挑選

### Requirement: Null 必須重放完整 portfolio state machine
唯一正式statistic SHALL 為fee後`net_total_return`。每個null iteration MUST 保留各decision day的offered count與score-rank multiset，在當日frozen eligible/tradable universe無放回抽樣symbol並隨機配置rank，再完整重跑與observed相同的portfolio policy。B與seed MUST 在cutover前封存，預設B=10,000且採one-sided p-value。

#### Scenario: Null 只抽 n 個獨立事件
- **WHEN** judge輸出沒有逐iteration portfolio replay identity或仍使用matched-N independent-event pool
- **THEN** 結果 MUST 標記`diagnostic_only`與`fdr_eligible=false`，不得booking

#### Scenario: 平行計算 null
- **WHEN** 相同sealed seed/B在不同worker count執行
- **THEN** iteration seed partition、合併順序、statistic與p-value MUST byte-stable

### Requirement: Economic success 與 formal verdict 必須分開記錄
judge SHALL 以raw values計算且只用`win_rate > 0.40`、`expectancy > 0`、`net_total_return > 0.20`、`max_drawdown_magnitude < 0.30`產生`basic_strategy_success`。p-value與online-FDR SHALL 另記formal verdict；不得成為第五個basic gate。正式run無論economic或FDR pass/fail都 MUST 使用已預約serial留下terminal record。

#### Scenario: 經濟通過但FDR未拒絕
- **WHEN**四個basic conditions全true但online-FDR為fail
- **THEN** record MUST 同時保存`basic_strategy_success=true`與formal `booked_fail`，且不得宣稱promotion

#### Scenario: 經濟失敗但統計顯著
- **WHEN** online-FDR為pass但任一basic condition為false
- **THEN** record MUST 保存formal pass與`basic_strategy_success=false`兩個事實，promotion MUST 為false

### Requirement: Storage preflight 必須驗證真實遠端 bytes
preflight SHALL 分別驗證9090 health、9091 Console、lazy MinIO client、credential/env存在性、bucket access與disposable put/stat/read-back/cleanup。candidate與未來verdict artifact MUST 逐檔upload，並以remote exact-set、size與downloaded SHA-256或等價cryptographic attestation驗證；只信本機uploader回傳dict不構成GO。

#### Scenario: Listener 正常但 client 或 env 缺失
- **WHEN** 9090/9091回200但MinIO import、credentials、bucket或upload flag任一不完整
- **THEN** infrastructure status MUST 為NO-GO，且文件不得宣稱A-2已解

#### Scenario: Remote object 漏傳或內容不同
- **WHEN** HEAD/read-back發現missing、undeclared、size/hash mismatch
- **THEN** 系統 MUST 拒絕`infrastructure_ready`或`sealed`，不得booking

### Requirement: Secret 與依賴邊界不得被破壞
系統 SHALL 以獨立`storage` optional extra提供MinIO client，不得安裝`invest-lab[langgraph]`或把langgraph/httpx加入research runtime。env只從operator-controlled來源載入；secret、token、cookie、connection string與`.env`內容不得寫入repo、artifact、stdout或錯誤訊息。

#### Scenario: 產生 preflight evidence
- **WHEN** preflight成功或失敗
- **THEN** evidence只能保存bool/status、非敏感endpoint、bucket/prefix與hash，MUST NOT保存credential value或完整DB URL

### Requirement: Family booking 必須序列化且不可用換窗重設分母
registry SHALL 在cutover前為stable Trial29 prospective lineage預約唯一serial，保存prior exact-set與denominator identity。未來booking MUST 使用該reservation並檢查prior verdict無flip；相同lineage不得因實際end date、事故或重跑建立新family。

#### Scenario: Family 存在未終結前序
- **WHEN** reservation或booking preflight發現同family有NULL/active/conflicting prior
- **THEN** 系統 MUST fail closed並交由registry reconciliation，不能平行booking

### Requirement: Pre-holdout seal 與 post-run verdict artifact 必須雙向綁定
candidate seal SHALL 在outcome access前commit並remote verify。未來verdict artifact SHALL 保存offered scores、trade ledger、daily equity、null configuration/result、raw metrics、data/source/universe fingerprints、judge commit與adjudication manifest，並反向引用seal SHA；seal亦須以不可變reservation紀錄預期verdict namespace。

#### Scenario: Verdict artifact缺少任一核心元件
- **WHEN** offered payload、trade ledger、equity、null、metrics、source fingerprint或storage attestation任一缺失或hash不符
- **THEN** result MUST NOT標記reproducible/FDR-eligible，也不得booking

### Requirement: Outcome access 後不得自動重跑
未來execution SHALL 使用append-only狀態`ready -> outcome_access_started -> adjudicated_unbooked -> booked_pass|booked_fail`。outcome access後任何計算失敗 MUST 留下terminal incident與已預約serial；不得換窗、換seed、換model或自動重算statistic。只有hash-identical artifact upload或booking reconciliation可在證明遠端/registry狀態後冪等續作。

#### Scenario: Adjudication後upload失敗
- **WHEN** local adjudication payload已原子落盤且hash固定，但remote upload失敗
- **THEN** 系統 MAY 重試同一bytes的upload；MUST NOT重新執行judge或產生第二份p-value

#### Scenario: Outcome access後payload未能落盤
- **WHEN** judge在durable result產生前例外終止
- **THEN** 系統 MUST append terminal incident並保留serial，不得自動重跑或以新family補做
