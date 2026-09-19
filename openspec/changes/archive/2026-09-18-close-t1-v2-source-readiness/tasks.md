## 1. 基線與雙 exact-set 契約

- [x] 1.1 讀取並 hash 驗證 T1-v1 baseline、frozen 300 universe、20260910Z source blocker／preflight、既有 applicability／remediation evidence 與 trial ledger，建立本 change 的 immutable baseline manifest。
- [x] 1.2 寫雙 inventory schema 與 validator tests：remediation 必須守恆 186 個 `(symbol, source, reason)` identity，applicability 必須守恆 frozen member × required source identity，禁止只比較總數。
- [x] 1.3 實作 outcome-blind inventory producer，輸出兩份 exact-set digest、當前 61／62 blocker、交集／差集與 evidence backlinks；測試明確涵蓋 `1342/lending`、`1592/broker`、`1757/holding` 的差異。
- [x] 1.4 加入 legacy immutability 與 outcome-boundary tests，證明 source closure 不讀 outcome/model metrics、不覆寫 v1、20260910Z NO-GO artifacts 或 `runs/trials.jsonl`，且 trial count 維持 27。

## 2. Source bundle 與資格階梯

- [x] 2.1 建立 closed source-bundle schema，固定 source/version、exact query、自然鍵、PIT/event clock、credential-free request metadata、raw locator、row/date summary、acquisition time 與 content SHA-256。
- [x] 2.2 實作 bundle validator 與 mutation tests，拒絕缺欄、hash drift、重複自然鍵、窗外混入、不可重放 locator、secret/token/cookie/connection string 或授權 raw bytes 進 repo。
- [x] 2.3 建立外部輸入 discovery／drop contract：優先使用既有合法 TEJ-compatible export，其次才是 exact-set 官方 snapshot qualification；不要求使用者逐步確認，只有外部輸入確實不存在時才輸出單一 blocker。
- [x] 2.4 實作 closed disposition taxonomy 與 blocker schema，固定 `resolved_positive_data`、`resolved_negative_attestation`、`not_applicable` 及 `source_unavailable`／`schema_insufficient`／`pit_clock_unavailable`／`revision_history_unknown` 等 fail-closed 終態。

## 3. Financial statements／ratios 來源關閉

- [x] 3.1 從 baseline 機械固定財報 24 檔 acquisition set、兩源各 23 檔 applicable set 與 digest，測試禁止 lifecycle 後的 23 被誤寫成原始 24 或兩張表互相代替。
- [x] 3.2 建立 TEJ-compatible 財報 adapter，驗證原始 `財報發布日`、`period_end_date`、quarter、數值欄位與 `(company_id, period_end_date)` 唯一性，並分別輸出 statements／ratios projection。
- [x] 3.3 建立候選來源拒絕測試：FinMind 無公告欄位的 `date`、API retrieval time、period end、法定期限與推估日期一律不得生成 `announce_date`。
- [x] 3.4 驗證 announcement ordering、適用期間事件密度與 revision history；同 period 重編無法還原當時可見值時記 `revision_history_unknown`，不得 keep-last 後當成 clean PIT。
- [x] 3.5 對 exact 24 執行 source discovery／qualification 並產生 immutable manifest；若合格來源不足，記錄 exact response/export evidence、缺少欄位與唯一合法下一輸入，不進 materialization。

## 4. Holding／chip／lending／broker 來源關閉

- [x] 4.1 為 holding 建立雙集合 reconciliation：14 個 applicability symbols、13 個 remediation blockers 與既有 42 筆 residual manifest 各自守恆，禁止 residual disposition 自動成為 applicability exemption。
- [x] 4.2 對 holding exact effective intervals 取得或驗證 positive rows、cadence／揭露義務或 source-side negative evidence；禁止擴 `HOLDING_KNOWN_ABSENT` 與 gap whitelist。
- [x] 4.3 對 chip `1585/1814` 查驗 authoritative raw non-null values 與 `(company_id, date)` identity；只有可重放 positive data 才建立 exact backfill，否則維持來源缺口。
- [x] 4.4 對 lending `1342` 的 2020-11-24 起 tradable overlap 建立 window-bound row reconciliation／zero-activity attestation；測試禁止以 2017-12-18 窗外 row 外推。
- [x] 4.5 對 broker `1592` 的 2021-06-30 至 2021-12-31 交集建立 row reconciliation／source-side negative attestation；測試禁止擴既有 26 檔 structural absence allowlist。
- [x] 4.6 若任一來源證據有解釋爭議，以帶 raw locator/hash 的唯讀 consultant packet 取得裁決；consultant 不可用或 ruling 無法機械化時直接保留 blocker，不降低標準或反覆重試。

## 5. 隔離 materialization 與回復

- [x] 5.1 建立 source-scoped staging validator，逐來源檢查 schema、自然鍵、時間窗、PIT、duplicate、row identity 與 exact-set containment，未全綠不得寫 live DB／feather。
- [x] 5.2 為每個可能寫入的 source 產生 before projection 與 SHA-256；使用既有 ingest/materialize 介面在 transaction／prospective generation 內只處理 manifest exact keys。
- [x] 5.3 產生 after projection，驗證 DB／feather canonical rows、date ranges 與 hashes 一致，並以 mutation tests 證明集合外或既有合格 rows 沒有漂移。
- [x] 5.4 實作 failed/partial materialization rollback 與 active pointer 原子切換；失敗 generation 保留稽核 evidence，但不得被 T1-v2 consumer 讀取。

## 6. Applicability／remediation 重建

- [x] 6.1 以新 source generation 重跑 source reconciliation 與 temporal applicability，逐筆輸出 disposition、effective denominator、evidence locator/hash 與雙向 exact-set diff。
- [x] 6.2 重跑 186 筆 remediation ledger，驗證 input/output multiset 完全相等、每筆唯一 disposition，並分開統計 financial／holding／chip／lending 等來源。
- [x] 6.3 建立 combined closure verdict：只有兩份 inventory 均無未允許 blocker、source/materialization hashes 皆通過才可為 GO；任何新增、消失但無證據或 taxonomy 外狀態均 NO-GO。
- [x] 6.4 發布新的 append-only source-closure generation 與 active index，backlink baseline／舊 NO-GO hashes；不得改寫既有 evidence。

## 7. T1-v2 preflight 與 canonical lane

- [x] 7.1 執行 focused tests、完整 research pytest、run-index/audit、artifact-storage health、UTF-8/BOM、OpenSpec strict validation與 worktree/input fingerprint 檢查，再以新 generation 跑 outcome-blind T1-v2 preflight。
- [x] 7.2 依 preflight 結果自動收口：NO-GO 時寫單一 machine-readable blocker並驗證未 fit／publish／寫 ledger；GO 時保存 canonical fingerprint、trial ledger backup SHA-256/line count 與一次性 checkpoint。
- [x] 7.3 只有 GO 分支才執行已授權的 frozen 300 T1-v2 canonical 一次；若 run id/fingerprint/worktree/storage 漂移或 checkpoint 已消耗，在 fit/publish/ledger 前停止。
- [x] 7.4 驗證 canonical 或停止分支：成功時核對 atomic report、provenance、300 accounting、`holdout_look=false`、readiness outcome、ledger intent/append 與 backup；失敗時只寫 blocker，不自動 retry。

## 8. Parent handoff 與研究邊界

- [x] 8.1 canonical 為 `clean_pass`／`qualified_pass` 時，發布 machine-readable handoff 將 `reopen-mvp-pit-financials` resume point 設為既定 7.4／8.1；否則發布 blocked handoff 並保持 parent trial lane 關閉。
- [x] 8.2 新增 cross-change contract tests，證明本 change 不執行 financial screen、preregistration、model fit 或 Trial 28，且 trial count before/after 仍為 27。
- [x] 8.3 驗證 parent 的單一封閉模型變體與四個基本成功條件未被改寫：勝率 >40%、淨期望值 >0、淨總報酬率 >20%、最大回撤絕對值 <30%；其它指標只能是 diagnostics。

## 9. 文件與最終驗收

- [x] 9.1 更新 source/data 文件與模型前置契約（`docs/02`、`docs/05`），說明 source bundle、PIT clock、staging/materialization 與 parent 邊界。
- [x] 9.2 更新測試／裁決與 run notes（`docs/06`、`notes/t1-runs/`），記錄實際 source closure、preflight/canonical 分支、artifact hashes 與 `holdout_look=false`。
- [x] 9.3 更新未解問題唯一權威 `docs/07-缺料與阻塞問題.md`、`docs/README.md` TODO 與 `task.md`；只移除已由 evidence 真正解決的項目，外部 source blocker 保留 exact next action。
- [x] 9.4 最終重跑 focused/full tests、strict OpenSpec validation、run-evidence/index consistency、UTF-8 無 BOM與 git diff review，確認 legacy artifacts、trial ledger、FDR/booking、模型與 outcome 均未被越權改寫。
- [x] 9.5 將 operational source-closure generation 固定於 `evidence/t1_v2_source_closure/`，並以回歸測試證明 OpenSpec change 歸檔後 active index 仍可驗證；change 內 evidence 保留為歸檔快照。
