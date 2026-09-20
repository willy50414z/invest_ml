## ADDED Requirements

### Requirement: Successor必須逐byte沿用Trial 29 policy
successor candidate SHALL 驗證並沿用Trial 29 commit `406fb029c0b4b357df5105004c858a4aada85825`的五個LightGBM model files、manifest、16-feature order、threshold `0.4984018225671295`、native financial NaN policy、861-symbol eligibility、`mid_small` membership rule、direction、entry clock、exit policy、slots、sizing與fee。任何ML executable byte或policy value不同都 MUST 在scoring前fail closed。

#### Scenario: Model或threshold漂移
- **WHEN** successor loader發現任一model hash、feature order或threshold與Trial 29 bundle不同
- **THEN** 系統 MUST 拒絕建立candidate，不得refit、重算q99或產生替代artifact

### Requirement: Successor不得增加ML trial count
successor SHALL 標記為既有Trial 29的deployment/evidence identity更新，`counts_as_trial=false`、`refit_performed=false`且trial count維持29。系統不得追加新的financial screen started/completed事件。

#### Scenario: 建立successor candidate
- **WHEN** frozen bundle與全部policy identity驗證通過
- **THEN** artifact MUST 反向引用Trial 29且不得宣稱Trial 30或新的模型實驗

### Requirement: 舊terminal identity必須永久保留
successor SHALL 綁定原candidate SHA、v1 parity result SHA、terminal blocker SHA與其committed path，並要求舊namespace exact-set與bytes不變。新artifact不得覆寫、刪除或把舊`candidate_identity_mismatch`改判為pass。

#### Scenario: 舊blocker缺失或內容改變
- **WHEN** successor preflight無法驗證既有terminal blocker及其result backlink
- **THEN** 系統 MUST fail closed且不得呼叫judge v2

### Requirement: Successor必須使用隔離namespace與schema
successor SHALL 使用`evidence/t3-v2-successor/`下的新schema、state ledger與artifact names；consumer MUST 雙向驗證declared/physical exact-set、拒絕symlink、path escape、missing、undeclared與hash mismatch。

#### Scenario: 新artifact嘗試寫入舊parity目錄
- **WHEN** destination位於`evidence/t3-v2/trial29-burned-parity/`或會覆寫既有v1 evidence
- **THEN** publisher MUST 在寫入前拒絕

### Requirement: Judge v2 dependency必須commit-pinned且完整
successor SHALL 只接受invest_lab提供的獨立v2 API/schema、byte-order contract、v1 immutability、observed/null共用simulator及version-bound reservation/booking全部通過的clean commit。不得fallback v1、pooled API或本repo simulator。

#### Scenario: Judge v2 capability不完整
- **WHEN** dependency preflight缺少任一required symbol/schema/test或commit與seal不符
- **THEN** 系統 MUST 發布`invest_lab_byte_stable_judge_v2_unavailable` blocker並停止

### Requirement: Engineering version不得重設statistical family
successor SHALL 保存`base_research_lineage=trial29::prospective-t3-v2`並在reservation前查核所有candidate/judge version alias。若相同base lineage已有reservation或terminal booking，只能exact-match reconcile或fail closed，不得建立新的denominator。

#### Scenario: v1 alias已有serial
- **WHEN** registry發現同一base research lineage下已有v1 reservation
- **THEN** successor MUST 沿用可證明相同的serial或停止，不得以v2名稱另發serial

### Requirement: Successor準備不得存取prospective outcome
本change SHALL 僅建立candidate、engineering parity、infrastructure、reservation與cutover seal；除既有burned parity oracle外，不得讀prospective label、return、outcome或績效，也不得執行正式judge／p-value／booking。

#### Scenario: CLI要求正式execution
- **WHEN** operator在本change要求進入`outcome_access_started`或產生正式p-value
- **THEN** driver MUST 拒絕並指向未來獨立execution change
