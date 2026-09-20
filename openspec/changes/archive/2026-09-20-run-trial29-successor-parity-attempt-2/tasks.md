## 1. Attempt 2 identity 與前序封存

- [x] 1.1 新增mutation-sensitive tests，驗證Trial 29 bundle、successor candidate、attempt-1 incident／terminal state與commit `9c46989` exact-set，任一漂移在新artifact前fail closed。
- [x] 1.2 定義attempt-2 schema、authorization-bound identity、隔離namespace、no-clobber exact-set publisher與append-only state；禁止寫入或resume attempt 1。
- [x] 1.3 建立繁中charter，鎖定同一model/golden/judge/policy、`counts_as_trial=false`、零tolerance、一次judge call與不執行infrastructure/prospective side effects。

## 2. Pre-call seal 與一次性執行邊界

- [x] 2.1 把golden columns恢復、closed-schema、market/source/universe/calendar、v2 request與canonical serialization全部做成irreversible state前的preflight，並加入attempt-1錯誤的regression test。
- [x] 2.2 發布並read-back驗證`precall/` exact-set，保存request envelope、payload hashes/counts/ranges、dependency與producer commit，不複製或修改golden oracle。
- [x] 2.3 實作`preflight_passed -> judge_call_committed -> parity_passed|candidate_identity_mismatch|judge_execution_failed`狀態機；marker後再次啟動只能reconcile或terminal，不得再次呼叫judge。

## 3. 唯一一次 attempt-2 parity

- [x] 3.1 跑focused/full tests、invest_lab v1/v2 contract suite與OpenSpec strict validation，commit clean pre-call checkpoint並重新驗兩repo clean及dependency pin。
- [x] 3.2 從clean checkpoint執行唯一一次attempt-2 driver，只呼叫`adjudicate_external_portfolio_v2`一次，發布canonical trades/equity/metrics/result或具名terminal。
- [x] 3.3 驗證212 trades與legacy golden逐byte gate、state/result exact-set、`counts_as_trial=false`、trial count 29且無prospective outcome、storage、reservation或cutover side effect。

## 4. 結果、稽核與交付

- [x] 4.1 更新`notes/t3-v2-successor-attempt-2/results.md`、相關`docs/`、`docs/README.md`與`task.md`；只陳述engineering parity，不升格正式績效。
- [x] 4.2 重發legacy T3 holdout audit，要求`artifact_valid=true`、`unclassified_count=0`且trials/reports/artifacts/registry仍維持`unverifiable`。
- [x] 4.3 跑完整驗收、UTF-8無BOM與diff檢查，commit result evidence；最終只能是`parity_passed`或具名terminal，不得自動進入infrastructure preparation。
