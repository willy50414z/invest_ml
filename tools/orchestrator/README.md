# tools/orchestrator — LangGraph × CAO 開發工作流

**這是開發工具，不是研究程式。** `invest_ml/` 裡的任何東西都不准 import 這裡
（`tests/test_dependency_boundary.py` 會擋）。

LangGraph 擁有**流程**（state、gate、迴圈上限、retry、escalation），
CAO 擁有**身分與權限**（agent profile、provider 啟動、tmux 生命週期）。
核心原則：**Agent 決定內容，Workflow 決定流程。**「請你完成後交給 reviewer」是祈求，不是控制。

規格書：`~/.claude/skills/cao-external-orchestration/`（`references/langgraph.md` 是同形的 worked example）。

## 安裝與前置

```bash
uv pip install --python .venv/bin/python "langgraph>=0.2" "langgraph-checkpoint-sqlite>=2.0" "httpx>=0.27"
cao-server                                   # 必須從 source tree 跑
curl -s localhost:9889/health
cao profile list                             # 六個角色都要在
```

## 跑一個 run

```bash
cd /home/willy/code/invest_ml
.venv/bin/python tools/orchestrator/graph.py --task "把六支 train script 接上凍結宇宙…"
.venv/bin/python tools/orchestrator/graph.py --task path/to/task.md     # 也吃檔案
```

停在 `HUMAN_REQUIRED` 時，畫面會印出完整的 escalation payload 與 resume 指令：

```bash
.venv/bin/python tools/orchestrator/graph.py --run-id 20260822-140000 \
    --resume '{"next": "planning", "note": "宇宙我自己重凍了，digest 已更新"}'
```

`--resume` 的 `next` 只接受 `triage` / `planning` / `implementation` / `code_review` /
`done` / `failed`，其餘一律當 `failed`。

其他旗標：`--interactive`（讓 supervisor 自動回答 worker 的提問；預設關閉，
未顧人的 run 應該維持關閉）、`--code-review`（強制開啟 code review）。

## 流程

```
                         ┌── SMALL ───────────────┐
task                     │                        ↓
 │                       │                   IMPLEMENTATION ──► [gates] ──► CODE_REVIEW*──► DONE
 ▼                       │                        │                │
TRIAGE ──────────────────┤                 PLAN_DEVIATION      gate hit
 │  (size, nature)       │                 / BLOCKED / FAILED      │
 └── MEDIUM / LARGE      │                        ↓                ↓
          ↓              │                  ADJUDICATION ──► HUMAN_REQUIRED ──(resume)──►
      PLANNING ◄─────────┴──────────────────────┘                  ▲
          ↓                                                        │
     PLAN_REVIEW   TECHNICAL → 工程 review ┐                        │
     （fan-out）   BUSINESS  → 研究 review ┼─► aggregate ───────────┤
                  BOTH      → 兩個平行     ┘        │               │
                                                    ├ APPROVED           → IMPLEMENTATION
                                                    ├ CHANGES_REQUESTED  → PLANNING（有上限）
                                                    ├ CONFLICT           → ARBITRATION
                                                    └ NEEDS_INFORMATION  → ADJUDICATION
* CODE_REVIEW 由 diff 決定是否開啟（見下）
```

`RECONCILE` 是**每一次**（含 resume）的 entry point。它只蒐集事實；
`NEEDS_DECISION`（terminal 還在 PROCESSING 或卡在舊問題上）一律 escalate，不猜。

## 生死線 gate（`gates.py`）

| 層 | 內容 | 強度 |
|---|---|---|
| **0 環境** | agent 的環境沒有 `REGISTRY_DB_URL` → 無法把結論記進 online-FDR 帳本。啟動時就檢查（含 repo 的 `.env`） | agent 繞不過 |
| **1 差異掃描** | 見下表，developer 每次回報後執行 | 事後攔截 |
| **2 測試** | `pytest -q`（`testpaths=["tests"]`，含 leakage 與 fail-closed 測試）必須綠 | 事後攔截 |

第 1 層的規則：

| 命中 | 判定 |
|---|---|
| `universe/*.json` | HUMAN_REQUIRED |
| `invest_ml/train/ledger.py` | HUMAN_REQUIRED |
| `invest_ml/**` 內 `def compute_outcomes\|compute_metrics\|build_return_pool\|matched_n_pvalue\|adjudicate_external_signal` | HUMAN_REQUIRED |
| `../invest_lab/` 工作區在 run 期間變動 | HUMAN_REQUIRED |
| `invest_ml/**` import `langgraph\|httpx\|cao_client\|cao_state\|reconcile` | **FAILED** |
| 觸及 `invest_ml/feature/` 或 `invest_ml/train/` | 自動開啟 CODE_REVIEW |

判定用 AST 不用 grep：docstring 裡提到 `compute_metrics` 不該觸發。
**誤報的代價高於漏報**——一個會亂叫的 gate 會被關掉，關掉之後它什麼都不保護。

> **第 1 層不是「這段訓練沒有洩漏」的證明。**沒有任何靜態規則能決定那件事。
> 真正的檢查是 runtime 的 `invest_ml.feature.leakage.leakage_audit` 加上人守的帳本；
> 第 1 層只是針對「代價不可逆」那幾種編輯的 lint。

## Artifact 與紀錄

```
~/.aws/cli-agent-orchestrator/workflow-runs/<run-id>/     ← 工作區，不進版控
    task.md  plan.md  plan-review.md  arbitration.md  implementation.md  code-review.md
    prompts/<label>.md          每一輪實際送出的 prompt
    claims.jsonl                agent 說了什麼（cao_state.py 寫）
    facts.jsonl                 介面觀察到什麼（FactLog 寫）
    <phase>.<role>[.label].json 控制檔，權威來源
    checkpoint.sqlite           LangGraph checkpointer

notes/workflow-runs/<run-id>.md                           ← 進版控的摘要
```

claims 與 facts **一定分開兩個檔**；合在一起，事後就回答不了「到底是誰錯了」。
摘要裡最重要的一段是**被否決過的方案與理由**——少了它，重建的 planner 會很開心地
重新提出 reviewer 剛剛拒絕的東西。

## 測試

```bash
.venv/bin/python -m pytest -q                          # 研究套件（testpaths=["tests"]）
.venv/bin/python -m pytest tools/orchestrator/tests -q # 本工具（91 passed, 1 skipped）
.venv/bin/python tools/orchestrator/smoke_live.py      # 真 CAO 七步診斷
```

⚠️ **那個 skip 是有意義的**：`test_contract_matches_cao.py` 用 `pytest.importorskip`
把 `contract.PROVIDER` / `TerminalStatus` 釘在 CAO 本體上，但 `cli_agent_orchestrator`
在 invest_ml 的 venv 裡 import 不到，所以它在這裡永遠 skip。
**CAO 升版後要到 CAO checkout 內另跑一次**，否則 drift 是靜默的。

## live smoke 實測結果（2026-08-22，`claude_code`）

`smoke_live.py` 是**診斷腳本，不是 pass/fail**。這次實跑的結論：

| 步驟 | 結果 |
|---|---|
| spawn | ok |
| CAO 偵測到互動提問 | ok（`waiting_user_answer`，3 秒內） |
| **用純文字回答選單** | **有效** —— Claude Code 的 Ink 選單接受 `POST /terminals/{id}/input` 送的純文字，不需要方向鍵 |
| 該回合有沒有走完 | **沒有** —— 答完第一題後，agent 在幾秒內又問了第二題，腳本的第 6 步是線性的、不會再答一次，於是等到 180s timeout |
| 同一 terminal 的第二輪 | 因為還停在第二個提問上，CAO 以 409 拒絕派工 |

第 4、5 兩列就是 skill 記載的兩個陷阱在這台機器上重現：**`WAITING_USER_ANSWER` 是工作中狀態**、
以及**提問迴圈必須有上限**。兩者 `ask()` 都已經處理：`on_question=None` 時**立刻**
raise `AgentTimeout`（不會空轉到 `turn_timeout` 的 1800 秒），有 handler 時則以
`max_questions=5` 收斂，超過改丟 `TooManyQuestions`（呼叫端當成 `NEEDS_INFORMATION`）。

**實務結論**：預設的 `interactive=False` 是對的設定，而 prompt 裡那段「不要發問，
資訊不足就回報 `NEEDS_INFORMATION`」不是客套話，是這條路徑唯一的防線。
要開 `--interactive` 之前，先接受「每一輪提問都要花掉一次真的 supervisor turn」。

## 已知邊界

- 沒有任何角色是真的唯讀（回報契約需要 shell）。理由與可能的解法見
  [`required-agent-changes.md`](./required-agent-changes.md)。
- 換掉 CAO 只需要改 `cao_client.py`：上層只認 agent handle 與 outcome，不認 URL。
