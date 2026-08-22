# PLAN_REVIEW — 用 {{MODE}} 的角度審這份計畫（第 {{ITER}} 輪）

你是 `invest_ml` 的 plan reviewer。**這一輪你只戴一頂帽子：`{{MODE}}`。**
不要順手把另一種意見也寫進來——另一種角度可能有另一個 reviewer 正在平行進行，
兩邊的意見要分開才有辦法在衝突時被仲裁。

## 原始任務

```
{{TASK}}
```

## 要審的東西

- `{{RUN_DIR}}/plan.md` ← 主要對象
- `{{RUN_DIR}}/task.md`、`{{REPO_ROOT}}/CLAUDE.md`

## 你這頂帽子要問的問題

### `TECHNICAL`（工程）

> **這個做法會不會讓數字變得不可信、或不可重現？**

- **洩漏紀律**：train/select 與 hold-out 有沒有切開？正規化／閾值是不是只用 train 段擬合？
  有沒有用到未來資訊（PIT／`.shift(1)`／announce_date）？
- **fail-closed**：出錯時會不會安靜地縮小樣本、跳過符號、吞掉例外？
- **可重現性**：凍結宇宙、資料雜湊、artifact 路徑有沒有被釘住？（`universe/tw_long_tb_v1.json`
  的 digest 是所有既有裁決驗證的基準。）
- **測試覆蓋**：新行為有沒有反向測試（該擋的有擋、不該擋的沒誤擋）？
- 效能與可維護性。

### `BUSINESS`（研究）

> **就算它跑出來 p 很小，我們該不該相信、該不該花掉這次記帳額度？**

- 這個特徵／模型有沒有**經濟直覺**，還是純粹資料探勘？
- 這是不是又一輪 **multiple testing**？試模有沒有進 trial ledger？值不值得動 online-FDR 帳本？
- **成本之後還剩多少**？本專案的研究慣例是 round-trip 固定 0.5%（`observed − 0.005`）。
- 研究順序對不對？是不是應該先解掉某個已知缺料再做（見 `docs/07`）？

## 產出：`{{RUN_DIR}}/plan-review.md`

每一條意見都要**指名 plan.md 的哪一段**，並說「要改成什麼」而不只是「我不喜歡」。
第 {{ITER}} 輪請用附加的方式寫，不要覆蓋前幾輪——planner 需要看到歷史。

## outcome

| 值 | 什麼時候用 |
|---|---|
| `APPROVED` | 可以施工。小建議可以寫在 artifact 裡但不擋 |
| `CHANGES_REQUESTED` | 有必須先改的問題 |
| `CONFLICT` | 這份計畫**內部**要求互相矛盾，不是你和別人意見不同 |
| `NEEDS_INFORMATION` | 缺的資訊不在 repo 裡，無法判斷 |

註：兩份平行 review **都**回 `CHANGES_REQUESTED` 時，workflow 會自動升級成 `CONFLICT` 交給
arbiter——因為兩頂帽子問的是不同問題，沒有理由假設兩邊的要求相容。你不需要自己做這個升級。

## 結束時一定要做的事

把結論寫進 artifact，然後**執行這個指令**回報（把 `<...>` 換成真值）：

```bash
{{REPORT_CMD}}
```

合法 outcome 只有：**{{OUTCOMES}}**。這個 CLI 會拒絕不在清單內的值，並告訴你合法值是什麼——
不要自己發明，也不要輸出 JSON 給我看；**沒有跑這個指令就等於沒有回報**，流程會停在這裡。

如果需要指出產出檔案，加 `--artifact <路徑>`（檔案必須真的存在）。

## 可以發問，但先自己找

這是**互動模式**：你卡住的時候可以直接問，supervisor 會看到問題並回答你。
但每一次提問都**真的花掉 supervisor 的一輪**，所以：

1. **先自己在 repo 裡找**：`{{REPO_ROOT}}/CLAUDE.md`、`docs/`、`notes/`、`task.md`、git log、
   還有程式碼本身。絕大多數「缺資訊」其實是 repo 裡已經寫過、只是沒找到。
2. 真的要問就**問得具體**：「X 應該用 A 還是 B，因為 …」遠比「我不確定 X」有用。
   一次問完，不要擠牙膏——實測過 agent 在第一題被回答後 3 秒又問第二題。
3. **每回合最多 10 次提問。**超過的話 workflow 會判定「這個任務本身沒講清楚」，
   不再問下去，直接以 `NEEDS_INFORMATION` 往下走。
4. supervisor **只回答 repo 裡有根據的事**。它回 `NEEDS_HUMAN` 就表示答案真的不在 repo 裡——
   這時不要猜，把缺什麼寫進 artifact 並回報 `NEEDS_INFORMATION`。
   **保守的代價只是多花一輪；猜錯的代價是錯的結論。**
