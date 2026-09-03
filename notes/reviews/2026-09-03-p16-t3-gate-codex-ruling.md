# 2026-09-03 — T3 六面 gate 與 P16 的裁決紀錄

## 這份檔案的來源（先講清楚）

原始 codex 對話的逐字稿**已遺失**（存放在 session scratchpad，該目錄已被清空）。
這份是 **director 依 `task.md` 的 T3-A 欄位重建**的紀錄，並在重建時把每一條可查證的
事實**重新回檔案驗證過一次**（見下方「驗證狀態」標記）。

- ✅ **已驗證** = 2026-09-03 重新對現行檔案／資料實測，數字與行號為當下實況。
- 📝 **重建** = 來自 task.md 的既有記載，無法再回原始對話核對逐字內容。

**不要**把本檔當成 codex 的逐字判斷引用；要引用請引用「已驗證」那幾條的**檔案本身**。

## 問題

T3 hold-out verdict 的放行條件是六面皆 clean。實務上它從未通過。
問題是：**這是暫時的資料缺口，還是結構上不可滿足？**

## 結論：結構上不可滿足，且不得靠放寬 gate 解決

### 1. gate 是六面合取 ✅ 已驗證

`invest_ml/train/holdout_audit.py:4639`

```python
"ok": all(face["status"] == "clean" for face in faces.values()),
```

六面（trials／reports／notes／code_windows／artifacts／registry）任何一面不是 `clean`，
`ok` 就是 `False`。三態契約裡 `unverifiable` **不折成** `clean`——這是 2026-09-01 的裁決，
本次未動。

### 2. `trials` 面無法靠 future-only append 修補 ✅ 已驗證

`holdout_audit.py:2584`（`_scan_trials()` 內）

```python
for line_number, line in enumerate(lines, 1):
```

**逐 event 掃描**：`runs/trials.jsonl` 的每一行都是獨立 record，各自具結。
之後再 append 一份更完整的 snapshot，**不會抵消既有 event 的缺證**——
舊行還在，還是會被掃到，還是缺 `holdout_range`。

實測（2026-09-03 重新計算）：

| 指標 | 值 |
|---|---|
| events（行數） | **15** |
| distinct `trial_id` | **7** |
| 缺 `holdout_range` 的列 | **15**（全部） |

> **更正**：P16 原記載的「12 列」是錯的。15 / 7 這兩個數字才是實況。

### 3. `reports` 面已定案終局 unverifiable 📝 重建

producer commit 證據不存在，且**不可補建**——兩份歷史 log 的原始 bytes 不得改寫、
不得移動（紅線）。R1a-3a-3 的 S4 已把 producer identity 分成
`identity_proven`／`identity_absent`／`identity_contradicted`，
其中 4 筆 B 類因無 exact producer identity **誠實維持 unverifiable**，
未把 `family_for_booking`／`research_line` 的 family 名稱當 range 證據。

## 四個選項與排序 📝 重建

| # | 選項 | 判斷 |
|---|---|---|
| ① | **接受現行 T3 不啟動** | **首選** |
| ② | 另立 prospective T3-v2（誠實 supersede） | 合法，但涉及新窗 ⇒ 使用者裁示 |
| ③ | 把歷史移出 scope | **僅在等同 ② 時合法**。同一個窗只把舊 event 移出範圍，**並不能讓同一批資料重新變成未見資料** |
| ④ | 改 gate 成「無 violation ＋ 具名 unverifiable」 | **＝放寬判準**，牴觸 2026-09-01 裁決——它沒有增加任何證據，只是把不合格改判合格 |

**2026-09-03 使用者裁示：採 ①，並以 MVP 暫代 T3。**
理由見 task.md 的 MVP 列：先確認有值得裁決的題目，再回頭補可靠性。

## 連帶裁示：cutover 日期應由機器推導 ✅ 已驗證

使用者質疑「cutover 不應該可以用程式直接探索資料處理嗎？為什麼需要我決定」——**這個質疑成立**，
director 原本把它誤分類成使用者決定。

先例在 R1a：`max_touched_date = 2024-02-29` → `earliest_clean_start = 2024-04-01`，
是**機器算出來的**，使用者當時只是核准那個數字。推導在
`holdout_audit.py:4602`：

```python
_plus_one_calendar_month(max_touched + timedelta(days=1))
```

**長期做法**：把 cutover 做成 `code_windows` 面的輸出，每次重凍自動更新，
避免一條假的分界線靜靜留在檔案裡而沒有人發現它已經過期。

## 未決

- **T3-B**（P16 future-only ＋ invest_ml 端 `range` passthrough）、
  **T3-C**（invest_lab 端最低證據契約）**均已降級 ⏸️**，等 MVP 通過再談。
- 動 `invest_ml/train/ledger.py` **必定命中生死線第 1 層 gate**，開始前須使用者明確授權。

## 相關

- [[2026-09-01-r1a3-codex-ruling]] — 三態契約與 `unverifiable` 不得折成 `clean`
- [[2026-09-02-non-temporal-gate-codex-ruling]] — 封閉正向 schema 取代黑名單
