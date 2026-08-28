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

> **暫停（2026-08-29，使用者裁示）——2.2 之後（含 §2.2-2.4／§4／§6／§7）全部不動工，
> 範圍維持在已落地的 §1／§3**。討論過程留底，供之後真的要動這塊時接續，不要重新踩一次：
>
> 1. **原始問題**：design.md D1/D4 的重啟指令（`CODEX_HOME=<dir> codex` /
>    `CLAUDE_CONFIG_DIR=<dir> claude`）是裸指令，遺失原本 CAO `spawn()`/`initialize()`
>    算出來的 profile 旗標（system prompt／MCP servers／`--yolo`／`--model`）——
>    `account_rotate.py` 刻意不 import `cli_agent_orchestrator`（架構邊界，見
>    `cao_client.py` 開頭），無法重建同一份指令。裸指令重啟 = 靜默把角色打回無 system
>    prompt、無 MCP 的原生 CLI，developer/reviewer/planner 這些角色會受影響且沒有錯誤訊息。
> 2. **改成「一次循環用一組帳號、下一輪再換」（使用者裁示）不能繞開上一點**：三個 codex
>    角色（plan_reviewer/reviewer/developer）換低頻率之後還是各自要 quit+重打指令，
>    裸指令遺失旗標的問題原封不動。這條裁示解決的是**濃度**問題（哪些角色共用同一個
>    帳號），不是**機制**問題（怎麼把一個 terminal 換到別的帳號目錄）。
> 3. **「循環開始前用 env var 換」被證實整條路死掉**：`cli_agent_orchestrator/clients/
>    tmux.py:296`——`_BLOCKED_ENV_PREFIXES = ("CLAUDE", "CODEX_", "__MISE_")`——CAO
>    建立任何 tmux pane 時，凡是 `CLAUDE`／`CODEX_` 開頭的 env var 一律過濾掉，不管是
>    process 繼承的還是 `cao launch --env` 明確帶入的，走同一道 filter。所以「重啟
>    cao-server 時帶 `CODEX_HOME`/`CLAUDE_CONFIG_DIR`」不管每個 terminal 各自做還是一次
>    循環只做一次，結果都一樣：這兩個變數永遠到不了任何 pane。這是 CAO 原始碼裡刻意寫死
>    的邊界，不是這個 repo 能繞的。
> 4. **「循環開始前直接置換預設目錄內容（`accounts apply`）」機制上可行，但有兩個前提沒
>    解**：
>    - codex／claude 的 CLI 不是啟動時讀一次憑證就不再讀——它們會在需要 refresh 或下次
>      請求時重新讀檔（`quota.py` 的 `swap`／`accounts switch-account` 都是靠這個機制
>      運作）。所以 apply 那一刻**若還有其他 process 在用同一個目錄**，會把它的憑證從
>      腳下抽掉，等於重演今晚的併發撞帳號事故（觸發者換了，機制一樣）。要安全，apply
>      前必須先確認目標目錄底下沒有其他活的 process（不只是清 CAO 自己記錄的 session，
>      也要顧到使用者手動開的 codex/claude）。
>    - 已實測確認：**這個互動 session 本身的憑證就活在 `~/.claude`**——`CLAUDE_CONFIG_DIR`
>      未設定（走預設），`~/.hasna/accounts/accounts.json` 的 `applied.claude` 現在是
>      `claude-netflix`。`code_supervisor`／`planner`（claude_code provider 的 CAO 角色）
>      預設也是走 `~/.claude`。所以對 `claude` 做「循環開始前 apply」= 直接覆寫操作者
>      本人正在用的登入——這正是最初那次事故的機制，只是換了個觸發時機。**回頭看最初的
>      事故描述，OAuth 併發撞帳號只發生在 codex（三個角色併發 refresh）；claude 那次是
>      輪換腳本自己覆寫操作者登入，不是 OAuth 併發問題**——也就是說 claude_code 角色
>      從一開始就不是「需要輪換」的那一半，只是「輪換機制不能誤傷到它」的那一半。
> 5. **使用者最終裁示**：先維持現狀，不繼續動這塊。§1／§3 已落地的部分（schema、
>    cursor 邏輯、graph.py 的 `ModuleNotFoundError` 修好）保留；§2.2 之後全部擱置，
>    沒有排入下一輪待辦。之後若要重啟，起點是上面第 4 點的兩個未解前提，而不是
>    重新從 §2 的裸指令方案想起。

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
