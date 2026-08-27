# 常駐 codex：開、問、讀、關

用途只有一個：**director 判斷不了的設計取捨**。不是拿來寫程式（那是 inner graph 的
developer），也不是拿來查事實（那是 consultant／你自己 grep）。

一整趟迴圈**共用同一個 session**。重開＝重新載入脈絡＝白燒額度。

## 開

```bash
cao launch --agents plan_reviewer --provider codex \
    --session-name cao-invest-ml-director-20260826 \
    --working-directory /home/willy/code/invest_ml \
    --headless --async --auto-approve "$(cat <scratchpad>/q1.md)"
```

`--headless --async` 是必要的：不 detach 會佔住你的終端，不 async 會 block 到它回完。

拿 terminal id：

```bash
curl -s localhost:9889/sessions/cao-invest-ml-director-20260826/terminals \
  | python3 -c "import json,sys; [print(t['terminal_id'], t.get('agent_profile')) for t in json.load(sys.stdin)]"
```

## 問

`POST /terminals/{id}/input` 的 `message` 是 **query 參數**，長問題塞 URL 會爆。
所以問題永遠寫成檔案，訊息只丟路徑：

```bash
curl -s -X POST -G "localhost:9889/terminals/$TID/input" \
     --data-urlencode "message=請讀 <scratchpad>/q2.md 並依它的格式回答" \
     --data-urlencode "sender_id=director"
```

問題檔的三個要件：

1. **範圍**：要它看哪些檔案、哪一段 commit、哪份設計文件。
2. **禁區**：已經裁決過的事情明寫「這條已定案，不要重新討論」。
   不寫的話它會很認真地把昨天的結論再吵一遍，而且吵得很有說服力。
3. **輸出格式**：明確編號的小節（A/B/C…），每一條要求附 `file:line`。
   沒有格式要求時，回來的是一篇散文，你沒辦法逐條核。

## 讀

它在跑的時候 pane 會顯示 `Working (`。**idle 偵測用「連續三次、每次間隔 30 秒都沒有
`Working (`」**，不要用「出現某個字串」——`Esc to interrupt`、`▌` 這些在**工作中**
就會出現，拿來當完成訊號會立刻誤判（踩過一次）。

```bash
tmux capture-pane -p -t cao-invest-ml-director-20260826:0 | tail -60
```

或走 API 拿 provider 抽出來的最後一則回覆：

```bash
curl -s "localhost:9889/terminals/$TID/output?mode=last"
```

一次 xhigh 的深度 review 實測約 **7–8 分鐘**。用背景 job 等，不要前景 sleep。

## 用

**它說的每一條都回檔案驗證，不照抄。**

實測：codex 報的問題**大多成立**，但**嚴重程度常常抓不準**。有一次它說某個上傳函式
「只上傳兩個 JSON」，實際讀 code 才發現是 `shutil.copy2` 對目錄直接
`IsADirectoryError`——根本上傳不了，比它說的嚴重一級；同一輪我還找到反向事實
（裁判端的 `upload_run_artifacts` 是 `rglob("*")` 遞迴上傳），把修補範圍縮小到一側。

**驗證是 director 的職責**：採納哪幾條、駁回哪幾條、哪一條要加重，都要寫下理由。
排序也是你的——它主張 A 先做，你有理由改成 D 先做就改，但**理由要留在檔案裡**
（例：「先修不可逆的」——資源洩漏可以等，花掉的 alpha 不能退）。

結論落地到 `notes/reviews/<date>-<topic>.md`，或該 run 的 digest。
只存在於 tmux pane 裡的結論，下一個 context window 就沒了。

## 關

```bash
cao shutdown --session cao-invest-ml-director-20260826
tmux list-sessions | grep cao-        # 確認沒有殘留
```

inner graph 走到 `DONE` 時**會**自己拆 terminal（P7，`ec2c189`），但 `FAILED` 與
`HUMAN_REQUIRED` 刻意留著——後者要 resume，重建會丟掉 agent 的記憶。所以收工時
仍要檢查 `graph.py` 開的那些，只是要拆的通常只剩停在 escalation 的那幾個。
