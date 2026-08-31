---
name: telegram-notify
description: 用 tools/orchestrator/notify.py 發 Telegram 通知給使用者。當流程因錯誤、額度用完、gate 擋下、FAILED 而停住或卡住，或有需要使用者裁示的事、或有值得知道的重要進度（一項待辦完成／收工總結）時使用。使用者說「通知我」「發 telegram」「卡住要跟我講」「跑完叫我」時也用這個。
---

# telegram-notify — 讓「現在輪到人了」自己找上門

## 為什麼有這個 skill

長流程（director-loop、inner graph 的 run）會**停下來等人**，但沒有人會一直盯著 terminal。
一個停在 `HUMAN_REQUIRED` 的 run 跟一個還在跑的 run，在關掉的視窗外面**長得一模一樣**。
這條通道就是把那個差別推到使用者手機上。

判準只有一條：**接下來要動的人是使用者嗎？** 是就發，不是就不要發。

## 怎麼發

```bash
python3 /home/willy/code/invest_ml/tools/orchestrator/notify.py send \
    --event <event> \
    --title '<一行：發生什麼事>' \
    --text  '<細節：他要做什麼決定、要等什麼、去哪看>'
```

`notify.py` 是**純 stdlib**，所以用系統 `python3` 就好，不需要 venv、不需要在 repo 目錄下。

先確認通道是通的（**只印狀態，不發訊息**）：

```bash
python3 /home/willy/code/invest_ml/tools/orchestrator/notify.py check
```

`configured: False` 就是使用者還沒補 `~/.config/invest_ml/telegram.json`
（`bot_token` ＋ `chat_id`）。這種情況下**發送是 no-op、exit 0**——不要把它當錯誤處理，
但**要在回報裡講一句**「通知沒發出去，因為通道未設定」，否則使用者會以為你發了。

### 選 `--event`

| event | 什麼時候用 |
|---|---|
| `human_required` | **需要使用者裁示**：花 alpha／花錢／不可逆、額度交接、兩個方案都說得通而你不能替他決定 |
| `quota_blocked` | 額度／rate limit 把流程擋住，附**重置時間**（從 CLI 橫幅抄，不要推估） |
| `question_escalated` | agent 的問題你答不出來、也問不到答案 |
| `run_finished` | 一個 run／一趟迴圈結束（DONE、FAILED、收工總結） |
| `manual` | 上面都不像的重要進度（一項待辦驗收通過並 commit 了） |

省略 `--event` 就是 `manual`。事件分類會出現在訊息開頭，使用者不必讀完就知道要不要現在處理。

## 寫訊息：標題是「發生什麼事」，內文是「你要做什麼」

一則沒有行動指示的通知，只會讓人打開 terminal 從頭查一次——那就等於沒發。

**內文必須回答**：他要做什麼決定／要等到什麼時候／去哪裡看細節。

```bash
# 好：知道是什麼、知道要決定什麼、知道去哪看
--title 'r1a-20260901 停在 HUMAN_REQUIRED：要不要花一次 alpha'
--text  '模型已凍結，pooled p=0.0002。要不要記進 online-FDR family
ext::tw_long_tb::2022-2023 是花 alpha 的決定，我不能代決。
建議：先跑 U2 重驗再記。digest: notes/workflow-runs/r1a-20260901.md'

# 壞：他只知道有事發生，然後還是得自己去查
--title '流程停了'
--text  '需要處理'
```

三件事一定要帶到：**run id／commit sha**（他要能定位）、**你的建議**（不是只丟問題）、
**去哪看**（digest 路徑、log 位置）。

長度以手機讀得完為準；超過 3800 字元會被截斷，細節本來就該留在 digest 裡。

## 什麼時候**不要**發

- **inner graph 自己已經會發的，不要重發。** `graph.py` 已經在 run 起跑、額度命中、
  問答階梯用盡、`escalate_node()`（`interrupt()` 之前）、run 結束時各發一則。
  你要發的是**那之後**的事：「我看過了，這件事需要你決定」。
  分工是——**graph 說的是「run 停了」，你說的是「輪到你了」。**
- **你自己解得掉的不要發。** 資訊在 repo 裡、有明確前例、找 codex 討論就能定案的，
  發通知只是把人叫起來看你自己會處理的事。一天響五次的通道，第六次就沒人看了。
- **不要用它問問題然後等回覆。** 這是**單向通道**：沒有 polling、沒有 webhook，
  Telegram 那邊回什麼你都收不到。要使用者回答就得停下來、把選項攤在 terminal 裡等。

## 失敗了怎麼辦：不要為了通知卡住

| exit code | 意思 | 你該做的 |
|---|---|---|
| 0 + `SENT` | 發出去了 | 繼續 |
| 0 + `SKIPPED` | 通道未設定或該事件被過濾掉 | 繼續，但在回報裡註明沒發成 |
| 1 + `FAILED` | 憑證錯、Telegram 拒收、網路不通 | **試一次就好**，然後繼續做本來的事並在回報裡註明 |

通知是遙測，不是任務。**它永遠不該變成你停下來處理的事**——一則沒發出去的通知，
代價是使用者晚一點才知道；為了它反覆重試，代價是流程真的卡住。
