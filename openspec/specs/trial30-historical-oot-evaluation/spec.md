# trial30-historical-oot-evaluation Specification

## Purpose

規範 Trial 30 使用 frozen Trial 29 policy 執行一次性 historical OOT 的預註冊、PIT 母體、四個基礎門檻、
exactly-once ledger、不可變證據與 prospective T3-v2 隔離要求。

## Requirements

### Requirement: Trial 30必須在outcome access前完整預註冊
系統 SHALL 建立`financial-levels-trial30-historical-oot`、trial count `29 -> 30`的machine-readable
preregistration，固定候選bundle、日期、PIT universe、feature order、threshold、交易政策、成本、四個成功條件、
evidence level與輸出exact-set。該artifact及實作必須先commit，正式執行只允許clean worktree。

#### Scenario: 預註冊或工作樹不符合
- **WHEN** preregistration缺欄位、hash與程式常數不符、尚未commit或工作樹不乾淨
- **THEN** preflight MUST在讀取2024–2026 outcome前fail closed且不得寫started event

### Requirement: 執行器必須使用精確的frozen Trial 29 policy
系統 SHALL 只載入committed Trial 29五個model bytes，依封存順序對16欄features作算術平均，使用原始
threshold `0.4984018225671295`、native-NaN policy與既定long portfolio policy。執行路徑 MUST NOT呼叫fit、
改threshold、改feature、換模型或加入ensemble member。

#### Scenario: Bundle或policy identity漂移
- **WHEN** 任一model、manifest、feature order、threshold、missing policy、eligibility set或portfolio policy與seal不符
- **THEN** 系統 MUST在outcome access前拒絕執行且不得以重新訓練修復

### Requirement: Historical OOT window與PIT population必須固定
系統 SHALL 只評估`2024-04-01～2026-07-27`，依前一完整年度turnover排名151–450與frozen financial
eligibility交集建立每年membership，不沿用2023名單、不補位。Feature與財務資料 MUST滿足
`announce_date <= decision_time`；offer必須有下一個可交易bar與完整20-session follow-up。

#### Scenario: 右界offer沒有完整follow-up
- **WHEN** threshold-passing offer在`2026-07-27`前沒有下一個entry bar及完整20-session outcome
- **THEN** 系統 MUST依預註冊funnel排除該offer並記錄原因，不得縮短horizon、延長window或terminal-fill

#### Scenario: PIT、membership或coverage缺口
- **WHEN** 任一使用列含未來announce資料、年度membership無法依sealed rule推導或必要來源coverage不完整
- **THEN** 系統 MUST fail closed；outcome access後發現時應terminal `execution_failed`且不得補資料重跑

### Requirement: Trial 30必須只消費一次outcome
系統 SHALL 使用append-only chain記錄`preregistered -> outcome_access_started ->
completed_pass|completed_fail|execution_failed`。`outcome_access_started`必須在首次開啟2024–2026市場結果前
durable寫入；該event存在後，任何一般execute MUST拒絕第二次計算。

#### Scenario: 重複或並行執行
- **WHEN** ledger已有`outcome_access_started`、terminal event或另一process持有single-writer lock
- **THEN** 系統 MUST拒絕新的score、simulation或metric計算，且不得建立替代Trial 30 identity

#### Scenario: Outcome access後發生例外
- **WHEN** score production、simulation或package publish在outcome access後失敗
- **THEN** 系統 MUST append唯一`execution_failed` terminal evidence並禁止修正後重跑同一window

### Requirement: 四個基礎條件必須是唯一成敗判準
系統 SHALL從未四捨五入raw metrics嚴格計算`win_rate > 0.40`、`expectancy > 0`、
`net_total_return > 0.20`及`max_drawdown_magnitude < 0.30`。四項全真時terminal為`completed_pass`，否則為
`completed_fail`。CAGR、逐年績效、壓力成本、trade count、fill ratio與rank diagnostics MUST NOT改變決策。

#### Scenario: 門檻等號
- **WHEN** 任一raw metric恰等於40%、0、20%或30%的對應邊界
- **THEN** 該條件 MUST判FAIL，不得以顯示值四捨五入後改判

#### Scenario: Diagnostics與基本條件方向不同
- **WHEN** 四個基礎條件全過但任一diagnostic不佳，或diagnostics良好但至少一個基礎條件失敗
- **THEN** terminal decision MUST只依四個基礎條件，並將diagnostics標記為`cannot_change_decision=true`

### Requirement: Result package必須不可變且可重驗
系統 SHALL在terminal event前原子發布closed exact-set package，至少包含preregistration、candidate/source/
universe identities、offered scores、funnel、trade ledger、daily equity、raw metrics、四gate與manifest。所有member
MUST有SHA-256，package不得覆寫或包含undeclared file。

#### Scenario: Package完整發布
- **WHEN** 唯一simulation完成且所有schema、finite-value與hash檢查通過
- **THEN** 系統 MUST先fsync並atomic publish package，再append對應PASS或FAIL terminal event

#### Scenario: Package bytes不一致
- **WHEN** 目的路徑已存在不同bytes、member缺失、hash不符或出現undeclared file
- **THEN** 系統 MUST拒絕發布與文件宣告，並依outcome access狀態fail closed或terminal failure

### Requirement: Trial 30不得干擾prospective T3-v2
系統 SHALL在執行前後比較`evidence/t3-v2-prospective/`完整relative-path、size與SHA-256 exact-set，要求完全
相同。Trial 30 MUST NOT修改T3-v2 candidate、cutover、reservation、state、future execution目錄、remote
namespace或registry family，亦不得被宣稱為prospective verdict或promotion。

#### Scenario: T3-v2 exact-set保持不變
- **WHEN** Trial 30以PASS、FAIL或execution failure終止
- **THEN** before/after T3-v2 manifest MUST byte-identical，結果文件必須標示`historical_oot`、
  `audit_status_at_preregistration=unverifiable`、`legacy_window_consumed=true`、
  `not_a_formal_verdict=true`與`promotion_eligible=false`

#### Scenario: 偵測到T3-v2副作用
- **WHEN** before/after manifest不同或Trial 30嘗試呼叫prospective booking／execution入口
- **THEN** 系統 MUST terminal fail closed，不得覆寫、刪除或自動回復任何T3-v2 evidence

### Requirement: Trial 30結果必須同步文件且不誇大證據
系統 SHALL保存具日期結果紀錄並更新`notes/mvp-runs/`與`docs/06-測試與裁決摘要.md`，同列四個raw
metrics、每項gate、逐年trade分布、funnel、audit限制與package hashes。Outcome access後 MUST重凍legacy
holdout audit並如實記錄該窗已被Trial 30消費，不得將真實data-load或selection-use人工分類為clean；同時同步
`docs/07`與`docs/README.md`既有H-1說明。只有出現新的未解缺料或阻塞時才可新增TODO，已解項不得留存。

#### Scenario: Trial 30完成
- **WHEN** terminal為`completed_pass`或`completed_fail`
- **THEN** 文件 MUST稱為一次性historical OOT結果，不得稱為clean hold-out、FDR verdict、T3通過或實盤核准

#### Scenario: Legacy audit反映window已消費
- **WHEN** Trial 30已寫入`outcome_access_started`並讀取2024–2026資料
- **THEN** legacy audit MUST保留或新增對應violation／consumption evidence，且不得為維持舊測試期待而放寬gate
