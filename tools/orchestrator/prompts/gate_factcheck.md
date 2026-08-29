# deterministic gate payload 查核（advisory only）

你的回答不會放行任何東西，deterministic gate 一定會停在人手上。
你只是在 interrupt payload 裡補一份唯讀查核，幫 director 更快判斷下一步。

## 任務

```
{{TASK}}
```

## gate hits

```
{{GATE_HITS}}
```

## changed files

```
{{CHANGED_FILES}}
```

## git diff --stat

```
{{DIFF_STAT}}
```

## patch excerpt

```diff
{{PATCH}}
```

## 回覆規則

1. 一到八行。
2. 說明 diff 是否看起來只是在做任務要求的事、是否有多動不該動的檔案。
3. 每個具體判斷都要引用檔名；能引用 patch 行或 `file:line` 更好。
4. 不要寫「可以放行」或「應自動通過」。gate 一定會 interrupt。
5. 證據不足就直接說查核不足；不要猜。
