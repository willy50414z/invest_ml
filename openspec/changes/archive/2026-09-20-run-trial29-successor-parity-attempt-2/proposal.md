## Why

第一次 successor parity attempt 已在 `parity_started` 後、judge 呼叫前因欄位順序驗證錯誤終止為
`parity_execution_ambiguous`，依契約不得原地重放。使用者已於 2026-09-20 明確授權建立另一個
事前註冊的 attempt identity，因此需要在不改 Trial 29 candidate、不增加試模數的前提下，執行一次新的
byte-exact judge v2 engineering parity。

## What Changes

- 建立獨立的 `successor-parity-attempt-2` identity、namespace、charter、append-only state 與 exact-set，
  反向綁定 attempt 1 的 terminal incident；不得覆寫或 resume attempt 1。
- 逐 byte 沿用 Trial 29 五個模型、16-feature order、threshold、native-NaN、eligibility、membership、
  portfolio policy、burned golden oracle與 `invest_lab@e7daef9` judge v2；不 refit、不重算 q99、不計新 trial。
- 把所有可失敗的 schema／欄位順序／market payload／canonical request 驗證移到不可逆狀態之前；只有
  pre-call exact-set 完整後才 append durable judge-call intent，之後最多呼叫 judge v2 一次。
- 嚴格比較 212 trades、trade ledger、daily equity 與四個 raw metrics canonical bytes；零 tolerance。
- parity 通過才允許回到既有 successor preparation 的 infrastructure preflight；失敗或例外即封存 attempt 2
  terminal，不換 judge、candidate、oracle、window 或規則。
- 本 change 只執行 engineering parity 並封存結果，不讀 prospective outcome、不做 storage upload、family
  reservation、cutover、正式 p-value 或 booking。

## Capabilities

### New Capabilities

- `trial29-successor-attempt2-parity`: 定義第二個且獲明確授權的單次 attempt identity、pre-call seal、
  judge v2 一次性執行、byte-exact gate與 terminal/pass evidence。

### Modified Capabilities

無。

## Impact

- `invest_ml/train/`：新增 attempt-2 driver或將既有 successor parity primitive 參數化，修正後的
  `ROW_COLUMNS` 還原是封閉 pre-call gate。
- `evidence/t3-v2-successor-attempt-2/`：保存 authorization、identity、pre-call request、state與 parity result。
- `notes/t3-v2-successor-attempt-2/`、`docs/`、`task.md`：記錄工程結果；Trial 29 績效與試模數不變。
- `invest_lab` 只作 commit-pinned read-only dependency，不修改裁判，不使用 v1 fallback。
