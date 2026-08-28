## Why

`tools/orchestrator/config.py` 讓三個角色（`plan_reviewer`／`reviewer`／`developer`）共用
`codex` 這個 provider；`reconcile.py` Pass 2 用 `asyncio.gather` 併發重建它們的 terminal
時，三個 process 共用同一份 `~/.codex` OAuth 憑證，併發 refresh token 觸發了 provider 的
reuse-detection，整組帳號被撤銷（2026-08-28 當晚 `codex-netflix`、`codex-mz` 各中一次）。
已經試過的緩解（`account_rotate.py`：掛在 `graph.py::_turn()`，每次送 prompt 前把共用憑證
檔案 round-robin 到下一個帳號）對 codex 有效，但對 `claude`（`code_supervisor`／`planner`）
是致命的——這兩個角色跟操作者本人互動用的 Claude Code session 共用同一個預設目錄
`~/.claude`，rotate 一觸發就覆寫了使用者自己的登入憑證，造成真實事故（被迫重新 `/login`
兩次，原本帳號的 token 沒有備份、直接遺失）。`account_rotate.py` 已停用
（`ENABLED = False`）。現在需要一個不共用任何憑證檔案的機制。

## What Changes

- 新增「per-terminal 獨立帳號」機制：`reconcile.py` Pass 2 對每一個需要重建的角色
  （`to_rebuild`，即 FRESH／REBUILT verdict），在 `wait_ready()` 之後、priming 之前，
  指派一個目前沒被佔用的帳號，關掉 CAO 用預設帳號起的 provider process，改用該帳號專屬的
  `CODEX_HOME`／`CLAUDE_CONFIG_DIR` 重新啟動——之後這個 terminal 的生命週期內固定用這個
  帳號，不再輪換。
- `REUSED`（Pass 1 判定有活對話、直接留用）的角色不受影響，維持現狀。
- `account_rotation.json` 從「一份共用帳號清單 + 輪換 cursor」改成「帳號池 +
  目前每個帳號被哪個 terminal 佔用」的記錄方式；事實來源沿用 hash-based 判斷精神（不新增
  一個可能跟實際狀態脫鉤的獨立指標檔——這是 2026-08-28 當晚已經踩過兩次的坑）。
- `account_rotate.py` 的既有邏輯（帳號池結構、hash-based owner 判斷）評估是否重構沿用，
  或整個檔案廢棄、邏輯併入 `reconcile.py`——由 design.md 決定並記錄理由。
- **BREAKING**：拿掉 round-robin 輪換行為；任何依賴「同一個 terminal 生命週期內帳號會變」
  的假設（目前沒有已知使用者依賴這點）不再成立。

## Capabilities

### New Capabilities
- `terminal-account-isolation`：CAO terminal 重建時，如何指派一個獨立、不與其他 terminal
  或操作者本人 session 共用的帳號憑證目錄，並讓該 terminal 在其生命週期內穩定使用它。

### Modified Capabilities
（無既有 spec，這是本專案第一個 OpenSpec capability。）

## Impact

- `tools/orchestrator/reconcile.py`：Pass 2 新增指派帳號＋重啟 provider 的步驟。
- `tools/orchestrator/account_rotate.py`：重構或廢棄（design.md 決定）。
- `tools/orchestrator/account_rotation.json`：schema 改造（machine-local，不進版控，
  `.gitignore` 已涵蓋）。
- `tools/orchestrator/cao_client.py`：可能新增/沿用 `CaoAgent.press()` 之外的 helper
  （送 quit 指令、判斷 process 是否已結束、等待重啟後的 ready 狀態）。
- 不碰 `invest_ml/train/**`、v3 生死線、任何 verdict／adjudicate／online-FDR 邏輯——
  全部限定在 `tools/orchestrator/`。
- 不影響 `invest_lab` 或任何裁決入口。
