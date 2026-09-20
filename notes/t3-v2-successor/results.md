# Trial 29 successor judge v2 parity 結果

日期：2026-09-20

## 結論

本次 successor attempt 已終止為 `parity_execution_ambiguous`，不得原地重放。

這不是新模型訓練，也沒有改動 Trial 29 的五個 LightGBM 模型、16 個特徵、threshold、
eligibility、missing policy 或 portfolio policy；`counts_as_trial=false`、`refit_performed=false`，
試模數維持 29。既有 Trial 29 仍只是 `screen_pass_not_verdict`。

## 發生經過

1. 前序 terminal exact-set、Trial 29 bundle commit `406fb02` 與新 judge v2 dependency
   `invest_lab@e7daef9c08901e851b32c80fd87c98b356713c9d` 均通過驗證。
2. Successor identity 已封存，candidate SHA-256 為
   `c193cf78cd40dbcf8e88b46fcd2924294f42b8233ed94f6998c318086a4b80da`。
3. Append-only state 已進入不可逆的 `parity_started`。
4. Golden JSON 因 canonical serialization 將 object keys 排序；重建 DataFrame 時未恢復 sealed
   producer column order，因此在 `judge_offered_frame()` 的 closed-schema validation 以
   `offered payload columns mismatch` 停止。
5. 例外發生在 judge v2 呼叫之前，但本 attempt 沒有 durable judge-call counter，故只能證明
   `result_absent=true`，不能把「沒有呼叫 judge」升格成可重放證據。

## 終止處置

依事前章程與顧問裁決，`parity_started` 後沒有完整 result 就必須 fail closed：

- 已追加唯一 terminal state `parity_execution_ambiguous`。
- 事故內部 SHA-256：`c9676cd9c094aeb753a275583b961cc3aea3479cf9c2d1dfce2934433cc00f98`。
- Terminal state event SHA-256：`5a07f1ffbee7ce3af185272dca2167d95de5a0b2b43905e8049a2ff08261c622`。
- 沒有 parity result、沒有新績效、沒有 prospective outcome access。
- 沒有執行 storage upload、family reservation、cutover 或正式裁決。
- 已修正未來 driver 會按 `ROW_COLUMNS` 恢復欄位順序，並新增 regression test；修正不會讓本次
  attempt 復活。

機器證據位於 [`../../evidence/t3-v2-successor/`](../../evidence/t3-v2-successor/)。若要繼續，唯一合法
動作是先取得明確授權，再建立「不同且事前註冊」的新 attempt identity；不得覆寫或 resume 本次 identity。

## 後繼與封存

使用者已另行授權 attempt 2；它在獨立 namespace 完成 byte-exact parity，詳見
[`run-trial29-successor-parity-attempt-2`](../../openspec/changes/archive/2026-09-20-run-trial29-successor-parity-attempt-2/proposal.md)。
其後的 remote durability、family reservation 與 cutover seal 由另一個獨立 change
[`prepare-prospective-t3-v2`](../../openspec/changes/archive/2026-09-20-prepare-prospective-t3-v2/proposal.md)
完成，狀態為 `waiting_for_future_holdout`。

這些後繼結果不改變本 attempt 的 terminal：本 identity 沒有 parity result、storage upload、family
reservation 或 cutover。原 OpenSpec change 保留 18 個未完成 task，以
`terminal-superseded incomplete archive` 保存，不同步其過時 delta specs。
