## Context

Trial 29 與 successor candidate 已凍結；attempt 1 的 candidate SHA 為
`c193cf78cd40dbcf8e88b46fcd2924294f42b8233ed94f6998c318086a4b80da`，terminal incident SHA 為
`c9676cd9c094aeb753a275583b961cc3aea3479cf9c2d1dfce2934433cc00f98`。Attempt 1 在不可逆 state 後因
DataFrame columns order mismatch 停止，沒有 parity result，已於 commit `9c46989` 封存。使用者之後明確
授權建立新的 successor parity attempt。

本次不是模型研究，而是對同一 frozen candidate、同一 burned engineering oracle與同一 judge v2 的另一次
單次可重現性驗證。最重要的限制是：新 identity 必須和 attempt 1 隔離，且所有能在 judge call 前發現的錯誤
都應在不可逆 boundary 前發現。

## Goals / Non-Goals

**Goals:**

- 以新 namespace 與 authorization-bound identity 封存 attempt 2。
- 在 irreversible marker 前完成 predecessor、dependency、column order、market payload、request schema與
  canonical serialization 的全部驗證。
- 對 judge v2 最多呼叫一次，並以零 tolerance 比較 legacy golden bytes。
- 將 pass、mismatch或execution exception封存成唯一 terminal evidence。

**Non-Goals:**

- 不重新 fit、score或產生新 threshold，不變更資料、features、membership或 portfolio policy。
- 不重放 attempt 1，不改寫其 `parity_execution_ambiguous`。
- 不把 engineering parity 當策略績效、confirmation或正式 verdict。
- 不執行 storage、registry reservation、cutover或 prospective outcome access。

## Decisions

### 1. Attempt identity 與 candidate identity 分離

Attempt 2 使用 `evidence/t3-v2-successor-attempt-2/`，保存 `attempt_id`、使用者授權文字 digest、
attempt-1 incident/state hashes、同一 candidate SHA、judge commit與執行程式 commit。Candidate 的 ML bytes與
base research lineage不變；只有 execution-attempt identity 改變。拒絕複製成 Trial 30 或新 FDR family。

### 2. Pre-call seal 在不可逆 boundary 之前完成

Driver 先在記憶體完成以下工作：驗 predecessor exact-set、dependency、golden offered columns恢復為
`ROW_COLUMNS`、closed-schema validation、frozen panel/source/universe/calendar重建、judge market frame、v2
request validation與 canonical bytes。接著 no-clobber 發布 `precall/` exact-set，重新讀回逐檔驗 hash，最後才
append `preflight_passed`。

替代方案「append started後再驗 request」已在 attempt 1 證明會留下不必要的 ambiguous state，因此拒絕。

### 3. Durable call intent 是一次性邊界

在 pre-call exact-set 通過後，driver append `judge_call_committed`，其 evidence 綁定 request hash、dependency
commit與執行 commit，然後在同一 coordinator lock 中呼叫 judge v2。若 process 在 marker 後中斷，後續 invocation
只能封存或回報 terminal `judge_call_interrupted`，不得再次呼叫 judge。這不宣稱 marker 能證明函式已進入；它的
用途是讓 once-only 決策不依賴無法復原的 runtime 推測。

### 4. Byte-exact gate完全沿用

Pass 必須同時滿足 212 trades、trade rows canonical bytes、daily equity canonical bytes與四個 raw metrics bytes
全等。不得新增 tolerance、rounding、Decimal或欄位重排後的語義比較。不同即 terminal
`candidate_identity_mismatch`。

### 5. Result出版與state順序固定

Judge 回傳後，driver先建立完整 result/blocker exact-set並驗證，再發布，最後 append
`parity_passed`或`candidate_identity_mismatch`。Judge exception則發布 redacted exception evidence並 append
`judge_execution_failed`。任何既有 terminal/pass只允許 hash reconciliation。

### 6. 成功也只解除下一階段阻塞

Attempt 2 pass 只表示 byte-stable engineering parity成立。它不得自動進行 infrastructure side effects；原
successor change可在另一次 apply 中引用 pass evidence繼續 storage/registry/cutover準備。

## Risks / Trade-offs

- [Pre-call artifact 很大] → 只保存 canonical request envelope與每個大型 payload的hash/count/range；實際
  payload仍由 frozen source重建，避免複製市場資料。
- [Marker後process中斷] → attempt 2 terminal停止，不能再申請隱式 retry；任何 attempt 3 都需新的明確授權。
- [Dependency或repo dirty] → 在建立 attempt artifacts前 fail closed，不消耗一次性 call。
- [文件更新使legacy audit stale] → 結果文件完成後重發 audit，要求 `unclassified_count=0` 且 H-1四面維持
  `unverifiable`。
- [Parity pass被誤報成策略成功] → schema固定 `engineering_oracle_only=true`、`counts_as_trial=false`、
  `confirmation=false`、`formal_verdict=false`。

## Migration Plan

1. 建立 attempt-2 code、tests、charter與 authorization identity，完整測試後 commit clean checkpoint。
2. 從 clean checkpoint 執行唯一一次 driver。
3. 封存 result/terminal、同步 docs與 legacy audit，再 commit結果。
4. Pass時只回報下一個合法動作是原 successor infrastructure preparation；fail時停止。

## Open Questions

無。使用者已明確授權 attempt 2；模型、oracle、judge與判準均已固定。
