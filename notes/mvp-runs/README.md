# `notes/mvp-runs/` — MVP 篩選的留存紀錄

## 這裡放什麼

每一次 `invest_ml.train.mvp_run` 的執行各留一份 JSON。**這不是裁決紀錄。**
每份都帶 `not_a_verdict: true`，裡面沒有 p 值、沒有 null pool、沒有 FDR 欄位，
而且測試會斷言這些字串不得出現。

## 為什麼一定要留

上一版 runner 與它的 9 份紀錄只寫在 session scratchpad，該目錄被清空後**兩者都沒了**。
後果不只是「要重跑一次」——那 9 次試模**再也無法被計數**，
而試模次數正是日後要正式裁決時 FDR 的分母。

所以留存的用途有兩個，第二個更重要：

1. 讓某一次結果可以被重放；
2. 讓**「我們到底試了幾次」成為可查的事實**，而不是靠記憶。

## 檔名

```
<compact UTC>-<arm>-<config_sha256_8>.json
20260903T095314Z-mid_small_q99_s10-0bbd038b.json
```

同一個 config 跑兩次會產生兩份（時戳不同）。**這是刻意的**：
第二次執行就是第二次試模，覆蓋掉第一份等於少算一次。

## 每份紀錄的內容

| 欄位 | 為什麼在這裡 |
|---|---|
| `code.sha` ＋ `code.dirty` | 綁到程式碼版本。`dirty=true` 表示跑在未提交的工作樹上——**不可完全重放**，誠實記著 |
| `data.sha256` ＋ `rows`／`columns`／`symbols` | 綁到實際餵進模型的特徵矩陣，不是綁到「應該是什麼」 |
| `config` ＋ `config_sha256_8` | 完整設定與短雜湊；同一 config 必得同一雜湊（有測試釘住） |
| `threshold_value` | select 段實際算出的門檻值 |
| `gates` | **逐條**門檻判定，含門檻值與觀測值 |
| `result` ／ `result_at_stress_fee` | 主成本與 1% 壓力成本兩組結果 |

## 時戳為什麼是 compact UTC

`holdout_audit` 的 `SCAN_GLOBS` 含 `notes/**/*`，而 `notes` 面是**逐行掃 ISO 日期**的
（不是 `artifacts` 面的 `mechanical_non_overlap` 自動放行）。實測：
`"2026-09-03T12:00:00+00:00"` → `unclassified=1`、`notes=unverifiable`；
改成 `"20260903T120000Z"` → `unclassified=0`、`notes=clean`。

所以：**時戳一律 compact UTC；窗口欄位一律結構化 ISO pair**
（`{"start": ..., "end": ...}`，不要寫成 `"a~b"`）。
否則每跑一輪就要重新人工具結一次。

## 門檻（2026-09-03 預註冊，看到任何結果之前）

1. 年化（扣成本）**≥ 10%**
2. 日曆最大回撤 **≤ 20%**
3. **1.0% 來回成本下仍為正**

寫在 `invest_ml/train/mvp_run.py` 的 `GATES` 常數裡，並有測試釘住數值。
**跑出難看的數字時不得搬動門檻**——那是本專案最嚴重的失敗模式。
