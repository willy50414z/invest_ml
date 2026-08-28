## Context

`tools/orchestrator/reconcile.py` 的 Pass 2（`asyncio.gather` 併發 `spawn()` +
`wait_ready()`）會讓多個同 provider 的角色（今天是三個 `codex` 角色）共用機器上同一份憑證
目錄（`~/.codex`、`~/.claude`）。這份目錄是 process 啟動時的預設，CAO 沒有 API 能在 spawn
時指定別的目錄：

- `cao launch --env` 明確擋掉 `CLAUDE`/`CODEX_` 前綴
  （`cli-agent-orchestrator/src/cli_agent_orchestrator/cli/commands/launch.py:43`，issue #248）。
- `graph.py` 實際在用的 `POST /terminals` API 有 `env_vars`，但是嚴格三 key 白名單
  （`CAO_WORKFLOW_RUN_ID/STEP_ID/GENERATION`，`constants.py:769-771`），明講擴充需要
  「constants.py + gate 決策」，不是路由層可以就地改的事。

兩條路都是刻意的安全邊界，不是還沒測。已驗證過的繞道：CAO 認一個 terminal 靠
`(tmux_session, tmux_window)` 座標＋畫面 scrape 判斷狀態，不追蹤特定 PID
（`terminal_service.py` 全部用 `metadata["tmux_window"]`）。所以可以在 terminal 已經
存在、還沒送出任何真正 prompt 之前，用 `CaoAgent.press()`（底層 `pane.send_keys()`，
tmux 原生 send-keys，可送任意 literal 字串）在 pane 裡手動關閉 CAO 用預設帳號起的
provider process，換成指定 `CODEX_HOME`/`CLAUDE_CONFIG_DIR` 重新啟動——terminal_id／
角色綁定不受影響（2026-08-27 s3 那次已有先例，那次是帶著對話 resume；這次是全新 spawn，
不需要保對話，直接關掉重開即可，比 s3 那次更簡單）。

`account_rotate.py`（round-robin 輪換共用憑證檔案，掛在 `_turn()`）已停用：它對 claude 是
不安全的，因為 `code_supervisor`/`planner` 這兩個角色跟操作者本人的互動 Claude Code
session 共用同一個預設目錄 `~/.claude`，輪換一觸發就覆寫了使用者自己的登入憑證。

## Goals / Non-Goals

**Goals:**
- `reconcile.py` Pass 2 重建的每個角色（FRESH／REBUILT verdict）取得一個獨立的帳號憑證
  目錄，不再透過覆寫共用 live 檔案的方式換帳號。
- 帳號指派在 terminal 建立當下決定一次，之後這個 terminal 生命週期內不變。
- 分派順序依固定順序輪流（round-robin by order），單純把負載盡量平分到整個池子，
  降低任何單一帳號被榨到碰到 quota limit 的機率——這是「盡量平分」，不是「保證互斥」。
- 涵蓋 `codex`（三個角色的併發撞車）與 `claude`（跟操作者本人 session 共用目錄）兩邊。

**Non-Goals:**
- 不處理 `REUSED`（Pass 1 判定有活對話、直接留用）的角色——這些終身待在它們原本啟動時的
  目錄，不重新指派。
- 不自動處理「全新帳號第一次使用觸發 trust dialog」——使用者裁示這種情況直接交還 director
  處理（走 `NEEDS_DECISION`／`HUMAN_REQUIRED`），不寫自動按確認的邏輯。
- **不做帳號佔用狀態追蹤**（不查 `roster()`、不記錄「誰正在用哪個帳號」）——使用者
  2026-08-28 明確裁示「先做依順序決定就好，不用做太複雜，剩下等碰到 quota limited
  再說」：池子不夠、角色數超過帳號數時，順序循環就自然造成共用，這是接受的，
  不是要防的錯誤狀態。真的因為共用碰到 quota limit 或撞車，屆時再處理，不預先設計。
- 不解決「該不該把 `codex-mz`／`claude-hank` 這種等於 machine-default 目錄的帳號排除
  在池外」——同上，先照 `accounts.json` 現有清單全部收進池子，之後真的有問題再調整。
- 不改動 `deepseek` provider（`arbiter`/`consultant`）——它們今天就沒有共用憑證目錄的問題。

## Decisions

### D1：帳號指派時機與位置——`reconcile.py` Pass 2，`wait_ready()` 之後、Pass 3 priming 之前

**選擇**：在 Pass 2 迴圈裡，每個角色 `wait_ready()` 成功後、進入 Pass 3 rehydrate 之前，
插入「查表選帳號 → quit → 用指定 env 重啟 → 再次 wait_ready()」的步驟。

**理由**：這個時間點該 terminal 已經是活的（tmux window 存在、provider process 已啟動），
但還沒被送過任何真正的 prompt（priming 訊息也還沒送），關掉重開不會遺失任何有意義的狀態。
比在 spawn 之前處理更可靠——因為 spawn 本身是 `defer_init=True`，process 真正啟動、讀憑證
的時間點不可觀測（已在探索階段驗證過）；等 `wait_ready()` 回來，process 已經確定settle，
關閉重啟的時序才是確定的。

**替代方案考慮過**：在 `session.spawn()` 呼叫前先切換共用目錄（即最初設想的「啟動前切換」）
——否決，因為 `defer_init=True` 讓啟動時序不可觀測，且併發 spawn 時多個角色會競爭同一份
共用檔案，等於是 `account_rotate.py` 已經失敗過的模式，只是換了個時機點。

### D2：帳號池記帳方式——`account_rotation.json` 保留「清單＋cursor」，單純依序輪流

**選擇**新 schema（跟舊 `account_rotate.py` 的 schema 幾乎一樣，只是語意從「輪換共用
live 檔」改成「決定下一個 terminal 該用哪個獨立目錄」）：

```json
{
  "codex": {
    "cursor": 0,
    "accounts": [
      {"name": "codex-mz", "dir": "~/.codex"},
      {"name": "codex-netflix", "dir": "~/.hasna/accounts/profiles/codex/codex-netflix"}
    ]
  },
  "claude": {
    "cursor": 0,
    "accounts": [
      {"name": "claude-hank", "dir": "~/.claude"},
      {"name": "claude-netflix", "dir": "~/.hasna/accounts/profiles/claude/claude-netflix"}
    ]
  }
}
```

每次要幫一個 `to_rebuild` 角色指派帳號：取 `accounts[cursor % len(accounts)]`，
`cursor += 1`，寫回檔案。**不查任何人目前活不活著、不查 `roster()`、不做佔用狀態追蹤**
——2026-08-28 使用者裁示「先做依順序決定就好，不用做太複雜，剩下等碰到 quota limited
再說」。池子不夠、角色數超過帳號數時，循環自然讓某個帳號被兩個 terminal 同時分到；
這是接受的簡化，不是要防的錯誤狀態。

**理由**：上一版設計（run-scoped 佔用記錄 + `roster()` 交叉驗證）是在解決「絕對不共用」
這個目標，但使用者已經明確表示目標只是「盡量平分負載、避免 quota limit」，不是「保證
互斥」。絕對互斥需要的佔用追蹤機制，複雜度換來的保證使用者不需要——依序輪流已經足夠
把負載攤開，且遠比佔用追蹤簡單、沒有「記錄跟實際狀態脫鉤」這類新坑可踩。

### D3：`account_rotate.py` 的去留——保留檔案，改造成新機制的一部分

**選擇**：不刪除 `account_rotate.py`，把它改造：拿掉 `rotate_before_prompt`（`_turn()`
掛點、round-robin 邏輯整個移除），保留並重構 hash-based「這份檔案現在是哪個帳號」的判斷
邏輯（`_hash`、遍歷帳號池找 owner 的模式）——但這次是拿來判斷「一個帳號目錄本身是否已經
被登入、可用」，不是拿來判斷共用 live 檔案現在是誰。新的進入點（例如
`assign_isolated_account(tool, role) -> AccountHandle`）取代 `rotate_before_prompt`。

**理由**：檔案改名或整個重寫都會讓 git 歷史斷掉、也讓今晚事故的 docstring 教訓失去附著點；
沿用同一個檔案、把過時的部分整個移除、新增新的進入點，讓「這裡曾經做過 round-robin、
為什麼停用」的記錄自然留在同一份 blame 歷史裡。

### D4：quit 指令與重啟——`codex` 用 `/quit`，`claude` 用 `/exit`

**選擇**：直接使用者今晚確認過的指令，不做通用化猜測。若未來 CAO 支援其他 provider
（目前只有 codex/claude_code 有共用目錄問題），屆時再擴充對照表，不在這次先做泛化抽象。

## Risks / Trade-offs

- **[Risk] `press()` 送出 quit 指令後，process 結束的時序不可觀測，重啟指令可能打進殘留
  畫面** → Mitigation：重啟前 poll `status()` 或 pane 內容直到確認回到 shell prompt
  （例如比對 pane 內容是否符合 shell prompt 的樣式，或 `status()` 回傳非
  PROCESSING/WAITING_USER_ANSWER 且畫面不再含有該 provider 的介面元素），設一個合理逾時，
  逾時就整個判定失敗、走 `NEEDS_DECISION`，不猜測、不強送。
- **[Risk] 全新帳號目錄第一次使用會跳 trust dialog，自動化流程會卡住** → Mitigation：
  使用者已裁示不自動處理，偵測到重啟後畫面不是預期的 provider 就緒畫面時，直接標記
  `NEEDS_DECISION` 交還 director，不猜測按鍵。
- **[Risk] 帳號池数量不足以覆蓋所有需要重建的角色時，循環會讓同一帳號被兩個 terminal
  同時分到，重新打開今晚那個併發 refresh 撞車的風險窗口** → Mitigation：接受，這是
  使用者明確裁示的取捨（平分優先、殘留風險自己承擔）。若實際碰到 quota limit 或撞車，
  屆時再處理（擴充帳號池或補上佔用追蹤），不預先設計。
- **[Trade-off] 比純 round-robin 檔案輪換複雜**：多了「重啟 provider process」這個步驟，
  Pass 2 的耗時會增加（每個需要重建的角色多一次 quit+relaunch+wait_ready 循環）。可接受，
  因為這是用時間換取「不再覆寫操作者本人 session 的憑證」這個今晚已經真實發生過的事故
  類型，且只有 FRESH/REBUILT 角色才會經過這條路徑，`REUSED` 角色完全不受影響。

## Open Questions

（無——`codex-mz`／`claude-hank` 是否排除在池外、帳號池數量夠不夠的問題，使用者已裁示
不預先處理，照 `accounts.json` 現有清單全部收進池子，真的碰到 quota limit 再調整。）
