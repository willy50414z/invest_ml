## ADDED Requirements

### Requirement: 重建的 terminal 依序取得帳號池中的獨立目錄
系統 SHALL 為 `reconcile.py` Pass 2 中每一個被判定為 `FRESH` 或 `REBUILT`
（`to_rebuild`）的角色，在 `wait_ready()` 成功、且在 Pass 3 priming 送出任何訊息之前，
依照該 provider 對應帳號池的固定循環順序（cursor 依序遞增、`% len(accounts)` 回捲）
指派下一個帳號，並將該角色的 provider process 以該帳號專屬的憑證目錄（`CODEX_HOME`
或 `CLAUDE_CONFIG_DIR`）重新啟動。系統 SHALL NOT 查詢或依賴任何「這個帳號目前是否有
其他 terminal 正在使用」的佔用狀態——分派純粹依序循環，允許同一輪或不同輪之間的角色
分到同一個帳號。

#### Scenario: 三個 codex 角色併發重建，依序分到帳號池
- **WHEN** `reconcile.py` Pass 2 同時重建 `plan_reviewer`、`reviewer`、`developer`
  三個 codex 角色的 terminal，帳號池中有 2 個 codex 帳號
- **THEN** 三者依 cursor 循環各自被指派一個帳號目錄（第三個角色會循環回到池中第一個
  帳號，與第一個角色共用），cursor 前進 3 步

#### Scenario: claude_code 角色改用帳號池中的目錄，不再固定共用操作者本人的登入目錄
- **WHEN** `reconcile.py` Pass 2 重建 `code_supervisor` 或 `planner`（provider 為
  `claude_code`）
- **THEN** 該角色依 cursor 循環被指派帳號池中的一個帳號（可能剛好輪到等於操作者本人
  預設目錄的帳號，這是允許的），不再是每次都固定使用該預設目錄

### Requirement: `REUSED` 角色不受帳號指派影響
系統 SHALL NOT 對 Pass 1 判定為 `REUSED`（既有 terminal 仍活著、狀態為 IDLE 或
COMPLETED，直接留用）的角色執行帳號指派或重啟流程；該角色沿用它原本啟動時就在用的
憑證目錄，也 SHALL NOT 因此角色而消耗帳號池的 cursor。

#### Scenario: resume 時既有 plan_reviewer 仍在等待，不被重新指派帳號
- **WHEN** graph resume，`reconcile.py` Pass 1 判定 `plan_reviewer` 的既有 terminal
  仍活著且處於 IDLE
- **THEN** 系統不對該 terminal 執行 quit／重啟／換帳號的任何操作，其對話脈絡與原本的
  憑證目錄維持不變，帳號池的 cursor 不因此角色而前進

### Requirement: 重啟流程逾時或畫面不符預期時回報而非強行繼續
系統 SHALL 在執行「quit → 用指定憑證目錄重啟 → 等待就緒」流程時，若在合理逾時內未能
觀察到 provider 回到預期的就緒畫面（包含但不限於：quit 指令未生效、重啟後卡在非預期
畫面如信任對話框），將該角色標記為 `NEEDS_DECISION` 並停止對該 terminal 的自動操作。
系統 SHALL NOT 自動代為確認任何互動對話框或無限重試。

#### Scenario: 全新帳號目錄第一次使用跳出信任對話框
- **WHEN** 某個角色第一次被指派一個從未在此工作目錄使用過的帳號憑證目錄，重啟後 provider
  顯示「是否信任此目錄」的對話框而非就緒畫面
- **THEN** 系統偵測到畫面不是預期的就緒狀態，標記該角色 `NEEDS_DECISION`，交由 director
  人工處理，不自動按下確認鍵
