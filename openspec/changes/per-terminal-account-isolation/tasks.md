## 1. `account_rotation.json` schema 調整

- [x] 1.1 依 design.md D2 定案的 schema（`{tool: {cursor, accounts: [{name, dir}]}}`）
      調整 `tools/orchestrator/account_rotation.json`——沿用現有的 `cursor` 欄位，
      直接照 `accounts.json` 現有清單全部收進池子（不排除 `codex-mz`／`claude-hank`，
      使用者已裁示不預先處理這個問題）。**實作偏離**：`accounts` 清單改成每次
      `next_account()` 呼叫時從 `~/.hasna/accounts/accounts.json` 即時重讀（`_resolve_pool()`），
      只有 `cursor` 是這個模組真正擁有、持久化的狀態；寫回 `account_rotation.json` 的
      `accounts` 只是最近一次讀到的快照（除錯用），不是下次讀取的來源。理由：D2 rationale
      本身就在提防「記錄跟實際狀態脫鉤」，若把清單當持久化來源，`accounts.json` 新增/移除
      profile 後這裡會靜默過期——跟 `quota.py` 的 `profiles()`（不寫死清單，讀 accounts.json）
      同一個理由。`tools/orchestrator/tests/test_account_rotate.py` 13 條測試涵蓋 cursor
      循環、跨呼叫持久化、pool 增減時的 resync、壞掉的 state 檔 fail-closed。
- [x] 1.2 確認 `.gitignore` 仍涵蓋這個檔案（machine-local，不進版控——目前規則已經在，
      只需驗證 schema 調整沒有意外引入需要版控的內容，如 email 或 token）。已確認：
      `.gitignore` 的條目在，且新 schema 的 `accounts` 快照只含 `name`/`dir`（本機絕對路徑），
      不含 email/token（那些留在各帳號自己的憑證檔裡，這個模組不讀寫）。

## 2. quit／重啟／就緒偵測 helper

> **HUMAN_REQUIRED（2026-08-29，implementation-time）——2.2–2.4／§4 卡在這裡，未動工**：
> design.md D1/D4 只講「用指定 env 重啟」，組出 `CODEX_HOME=<dir> codex` /
> `CLAUDE_CONFIG_DIR=<dir> claude` 這種**裸指令**，沒有處理一件事——原本這個 terminal
> 是 CAO 的 `spawn()`/`initialize()` 起的，帶了完整 `_build_codex_command()`（或
> claude 對應版本）算出來的旗標：agent profile 的 system prompt（透過
> `-c developer_instructions=...`）、MCP servers（`cao-mcp-server` 等）、`--yolo`／
> `allowed_tools` 限制、`--model`。`account_rotate.py` 這個模組刻意不 import
> `cli_agent_orchestrator`（`cao_client.py` 自己的 docstring 講得很清楚：「must run
> without CAO's package on the path」，`TerminalStatus` 是複製不是 import），所以無法
> 呼叫 CAO 內部的 `_build_codex_command()` 去重建同一份指令。裸指令重啟等於把這個角色
> 打回一個沒有 system prompt、沒有 MCP 工具、沒有 `--yolo` 的原生 CLI——對 developer／
> reviewer／planner 這些真的要做事的角色，這不是「換帳號」，是「這個 terminal 這輪
> 開始就不再是它原本該扮演的角色」，而且不會有任何錯誤訊息，是靜默的行為劣化。
>
> 三個選項，都需要人裁決（不是 director 能單方面選的設計取捨）：
> 1. **接受降級**：重啟後的 terminal 只是「一個乾淨的 codex/claude CLI」，不重新
>    priming／不重新掛 MCP，仰賴 `reconcile.py` Pass 3 既有的 rehydrate 機制事後補上
>    system-prompt 等價的上下文（rehydrate 目前只補「先前對話脈絡」，不補 MCP/旗標，
>    需要確認這樣夠不夠）。
> 2. **重建正確指令**：`account_rotate.py` 依賴 CAO 套件（打破 `cao_client.py` 立下的
>    「這層只講 HTTP，不 import CAO 內部」邊界），或是把「組指令」這件事整個交回
>    CAO（例如新增一個 CAO 端點：用指定 env 重跑同一個 terminal 的原始 spawn 參數）。
> 3. **换個時機點**：不在 terminal 活著之後才切換帳號，而是接受 D1 否決過的「spawn
>    前先決定帳號」（design.md D1 的「替代方案考慮過」段——當時因為 `defer_init=True`
>    時序不可觀測而否決；若後續 CAO 版本讓這個時序變可觀測，這個選項可能重新可行）。
>
> 在人裁決之前，2.2/2.3/2.4／§4／§6 都不動工——寧可先把已經正確、已測試的部分
> （§1/§3/§7 進度）落地，也不要蓋一個會靜默改變角色行為的重啟機制。

- [x] 2.1 在 `account_rotate.py` 新增 `QUIT_COMMAND: Dict[str, str]`
      （`codex` → `/quit`，`claude_code` → `/exit`）。
- [ ] 2.2 實作「送出 quit 指令並確認 process 已結束」：透過 `CaoAgent.press()` 送出 quit
      指令，接著 poll pane 內容／`status()` 直到確認回到 shell prompt（而非 provider
      介面殘留畫面），有逾時、逾時即回傳失敗而非強行繼續（對應 spec 的
      「重啟流程逾時或畫面不符預期時回報」需求）。
- [ ] 2.3 實作「用指定 env 重啟並等待真正就緒」：組出
      `CODEX_HOME=<dir> codex` / `CLAUDE_CONFIG_DIR=<dir> claude` 指令，透過
      `press()` 逐段送出文字＋`Enter`，之後 poll 直到畫面符合該 provider 的就緒樣式；
      若畫面呈現非預期內容（如信任對話框），視為失敗、不自動按鍵確認。
- [ ] 2.4 組合以上為單一函式 `assign_isolated_account(role, provider, cwd) ->
      AssignResult`——依 `account_rotation.json` 的 cursor 依序取下一個帳號（不查佔用
      狀態，純循環），成功回傳帳號名稱＋terminal 已重啟就緒；失敗（逾時／畫面不符預期）
      回傳明確原因，供 reconcile 轉成 `NEEDS_DECISION`。

## 3. 移除舊的 round-robin 機制

- [x] 3.1 從 `account_rotate.py` 移除 `rotate_before_prompt`、`ENABLED` 開關、
      `PROVIDER_TO_TOOL` 的 `_turn()` 掛點語意（round-robin 邏輯整段拿掉），保留並改造
      `_hash`／owner 判斷邏輯供新用途沿用（若還用得到；純依序循環不一定需要 hash 判斷，
      實作時視情況精簡）。原檔案在磁碟上已不存在（只剩 stale `.pyc`，見 director 驗收 L-2b
      checkpoint 時的發現），從 `.pyc` 反組譯回原始邏輯後整檔重寫：`_hash()` 保留，重新命名
      用途為 `account_has_login(tool, dir)`——現在判斷的是「這個帳號自己的目錄有沒有登入」，
      不是「共用 live 檔現在是誰」；`_swap()`（共用檔複製邏輯）整個拿掉，這個模組現在完全
      不碰 `~/.codex`／`~/.claude` 以外的任何共用即時檔案。`PROVIDER_TO_TOOL` 保留但語意改為
      純粹的 schema key 對照，不再是 `_turn()` 掛點的一部分。
- [x] 3.2 從 `tools/orchestrator/graph.py::_turn()` 移除 `rotate_before_prompt` 呼叫與
      相關 `facts.record("account_rotated"/"account_rotate_blocked", ...)` 邏輯
      （這段狀態現在該記在 `reconcile()` 的 Pass 2，不是 `_turn()`）。連帶移除失效的
      `from account_rotate import NoAccountAvailable, rotate_before_prompt`——這一行在
      L-2b checkpoint 驗收時發現會讓 `import graph` 直接 `ModuleNotFoundError`（模組檔案已
      不存在），連帶讓 `tools/orchestrator/tests/test_graph.py` collection 失敗；`.venv/bin/python
      -m pytest tools/orchestrator/tests -q` 現在 235 passed, 1 skipped（無 collection error）。

## 4. `reconcile.py` Pass 2 整合

- [ ] 4.1 在 `to_rebuild` 迴圈的 `wait_ready()` 成功之後、進入 Pass 3 之前，對每個
      provider 屬於 `codex` 或 `claude_code` 的角色呼叫 `assign_isolated_account`；
      失敗則將該角色的 verdict 改為 `NEEDS_DECISION`（沿用 `_mark_failed` 或等效邏輯），
      並記錄清楚的 `detail`。`REUSED` 角色不消耗 cursor、不呼叫此函式。
- [ ] 4.2 `deepseek` provider 的角色（`arbiter`/`consultant`）不受影響，跳過此步驟。
- [ ] 4.3 在 `ReconcileReport`／`facts.record` 中記錄每個角色最終被指派的帳號名稱
      （不記錄目錄路徑或任何憑證內容），方便事後追查是哪個帳號跑了哪一輪。

## 5. 測試

- [ ] 5.1 `tools/orchestrator/tests` 新增 `account_rotate.py` 新函式的單元測試
      （cursor 循環選擇邏輯、`REUSED` 角色不消耗 cursor）——quit/重啟/press() 這段需要
      真實 tmux/CAO，單元測試用 mock 或 fake session 覆蓋判斷邏輯本身，不要求跑真實
      provider process。**部分完成**：`test_account_rotate.py`（13 條）覆蓋 cursor 循環/
      持久化/resync/fail-closed；`REUSED` 不消耗 cursor 那一半屬於 §4 reconcile.py 整合，
      §2.2–2.4／§4 卡在下面記錄的設計缺口，未動工，這條測試留待那之後補。
- [ ] 5.2 確認既有 `reconcile.py` 測試（Pass 1/Pass 2/Pass 3/Pass 4）在新增這段邏輯後
      仍全數通過，且新增涵蓋「codex 角色重建時觸發帳號指派」與「claude_code 角色重建時
      觸發帳號指派」兩條路徑的測試。
- [ ] 5.3 pytest 基線數字：記錄變更前後的通過測試數（只能增加，不能減少）。

## 6. 真實環境驗證

- [ ] 6.1 用一個小型、非正式 run（不是正式的裁決/研究 run）手動觸發 `reconcile.py` 的
      多角色併發重建，實際觀察多個 codex terminal 是否真的落在 cursor 依序指派的帳號目錄
      （用 `sha256sum`／目錄路徑比對，不印憑證內容）。
- [ ] 6.2 觀察一次「trust dialog 導致重啟失敗」的情境是否如預期轉成 `NEEDS_DECISION`，
      而不是卡死或誤動作。

## 7. 文件同步

- [ ] 7.1 更新 `.claude/skills/director-loop/SKILL.md`（若涉及 preflight 或 resume
      流程的說明變更）。
- [ ] 7.2 更新 `~/.claude/skills/account-switch/SKILL.md`，把「per-terminal 獨立帳號」
      這個新機制記錄進去，並註明 `account_rotate.py` 的 round-robin 部分已移除、原因。
- [ ] 7.3 `task.md` / `docs/07`（若因此關閉了既有的未解問題項目）同步更新。
