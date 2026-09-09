## ADDED Requirements

### Requirement: P13 guards are test-protected before T1

系統 SHALL 在正式 T1 run 前加入能因移除下列任一行為而失敗的測試：呼叫 `validate_enrich_window`、拒絕 manifest `symbol_count != 300`、拒絕 panel 日期達到或越過 `READINESS_WINDOW` 尾界。

#### Scenario: A guard is mutated away

- **WHEN** 三個 guard 任一被移除或改成 fail-open
- **THEN** 對應測試 MUST fail

### Requirement: Authorized T1 run is executed safely

系統 SHALL 對 verified frozen 300-member universe 執行一次 canonical `t1_full`，執行前保存 plain JSONL ledger 備份，執行後核對 atomic report、run id、report sha256、ledger trial id、300-member accounting 與 `holdout_look=false`。

#### Scenario: Known holding residual matches exactly

- **WHEN** 除既有 committed holding residual 外所有 gate 通過，且 live residual identity exact-match
- **THEN** T1 MAY 記 `qualified_pass`，但 coverage/holding `ok` MUST 保持 false，financial screen MAY 繼續

#### Scenario: Unexpected residual appears

- **WHEN** 出現 financial/PIT、fingerprint、leakage、未知 holding identity 或其它未預期 failure
- **THEN** T1 MUST fail closed、立即寫 blocking artifact 並停止；不得擴 whitelist、把 gate 改綠、自行重新詮釋或自動重跑 canonical T1

#### Scenario: Implementation bug is found before the canonical run

- **WHEN** pre-run test 在首次 canonical T1 前揭露 implementation bug
- **THEN** 系統 MAY 修復並重跑測試；此權限 MUST NOT 延伸至 canonical run 後的資料、fingerprint、PIT 或結果問題

### Requirement: MinIO listener and uploader readiness are separate states

系統 SHALL 分別記錄 9090 health endpoint、9091 Console endpoint 與 Python uploader dependency。9090/9091 HTTP 200 只關閉 listener 故障，不得在 `minio` client 缺席時宣稱 A-2 全部解決。

#### Scenario: Endpoints pass but client is absent

- **WHEN** 9090/9091 回 HTTP 200，且 venv 無法 import `minio`
- **THEN** 文件 MUST 記 listener 已恢復、A-2 client/uploader 仍待 T3-v2，且不得阻塞本輪 inner screen 或 T1

### Requirement: Preflight continues without repeated user prompts

已知 holding exact residual、diagnostic null 與 A-2 client 缺口 SHALL 依本 change 的固定處置自動繼續；資料/PIT integrity 錯誤 SHALL fail closed 並產生阻塞 artifact。只有會改變實驗 identity 或證實 PIT leakage 的問題 MUST 升級給 consultant。

#### Scenario: Non-gating diagnostic is unavailable

- **WHEN** 某個非四條件 diagnostic 無法計算
- **THEN** 系統 MUST 記為 null/undefined 並繼續，不得詢問使用者是否新增 gate 或替代資料
