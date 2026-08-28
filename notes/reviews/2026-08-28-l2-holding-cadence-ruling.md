# L-2 holding cadence gap 裁決（2026-08-28，codex plan_reviewer，1m34s）

問題背景與證據見 `notes/l2-holding覆蓋缺口查因.md`；此檔是裁決與 director 覆核的落地紀錄。

## 裁決：H3（採 H1 的 feature 語義，不做 gate 例外）

- **不選 H2**：gate 層開「已知 cadence gap」例外表會讓 T1 gate 語義複雜化，且把
  2014/2015 月頻年代變成明顯的 NaN era 訊號——那不是資料缺，是 feature as-of policy
  沒對齊當時的揭露節奏，該修在 enrich 層。
- **不採原樣 H1**：H1 只放寬 2015-05-08 前的月頻段，**2016 春節 gap（2016-02-03 →
  2016-02-19，16 calendar days）落在週頻年代、仍超過 14D**，會留下 1 根 NaN
  （2016-02-18），T1 還是過不了。這是 codex 對 H1 的關鍵補強，成立。
- **H3 內容**：holding as-of tolerance 由來源 cadence policy 決定——
  - 月頻年代（2015-05-08 轉週頻之前）：tolerance 約 40D，覆蓋 27–38D 的月頻 gap
    （一般最大 33D；1104/1108/1201 特例 38D）。
  - 週頻年代（2015-05-08 起）：維持 14D。
  - 已驗證的長假發布停頓（2016 春節 2016-02-03 → 2016-02-19）列為**極窄日期界限的
    白名單**（codex 偏好此式，勝過把週頻 tolerance 放寬到 17/21D——後者要用測試證明
    不會吞掉真正多週缺列，較不 fail-closed）。
  - **gate 維持 `missing_bars_in_span == 0` fail-closed，不開例外表。**

## director 覆核（逐條回檔案）

| codex 主張 | 驗證 |
|---|---|
| 原樣 H1 過不了 gate（春節 1 根） | ✅ 查因筆記逐檔表：2016-02-18 (1)，2016-02-03→2016-02-19 = 16 天 > 14D |
| 40D 接得住所有已知 gap | ✅ 月頻 gap 27–33D、特例 38D ≤ 40D |
| 修在 enrich、gate 不動 | ✅ `invest_ml/feature/enrich.py:69` `_HOLD_TOLERANCE = pd.Timedelta("14D")`；`:376-377` holding join 單一 tolerance；gate `coverage_gate.py` 判準與此正交 |
| 現有測試需翻轉 | ✅ `tests/test_enrich.py` 釘住 2014-07-15 為 NaN——H3 下月頻段將有值，該斷言反向；2015-05-14 有值不變 |
| raw NaN 不得被 cadence 吞掉 | ✅ 防禦性要求；15 檔 raw `big_holder_pct` NaN = 0，目前無實例，仍要測試 |
| 不需再問使用者 | ✅ 不花 alpha／錢／不可逆，符合常設指示（裁決問 codex） |

## 落地必須處理的四個 fail-closed 缺口（codex 提出，director 採納）

1. **300 檔轉折日不一致**：cadence audit 必須先跑全宇宙；任何 symbol 的 release gap
   無法被 policy 分類 → fail，點名 symbol／prev/next release／gap days。
2. **月頻 gap 超過 policy**：>40D 不放行，除非有查因證據更新 policy。
3. **raw 值 NaN 不能被 cadence policy 吞掉**：release row 本身 `big_holder_pct=NaN`
   仍是資料缺，coverage 必須 fail。
4. **春節白名單不能變成一般週頻寬免**：只命中驗證過的那個 gap；放寬週頻 tolerance
   的替代方案被否決。

## 落地測試清單（進 l2b brief 的 DoD）

- enrich：月頻年代 31–38D gap 有值（舊 14D 行為下此測試失敗）
- enrich：月頻年代 41D gap 無值、gate 仍 fail
- enrich：2015-05-08 後 15D+ 非白名單週頻 gap 仍 NaN
- enrich：2016 春節白名單 gap 有值（2016-02-18）
- coverage：holding 只要仍有 in-span NaN，`missing_bars_in_span > 0` 且 gate fail
- cadence audit：fixture 放轉折日晚於 2015-05-08 或未分類 gap → audit fail 點名
- raw NaN：release row NaN 即使落在允許 cadence 內也產生 NaN 且 gate fail
- full-universe smoke：300 檔 holding `missing_bars_in_span == 0`＋cadence policy digest 輸出

## 執行

落地由 inner graph run `l2b-20260828`（Studio 觸發）執行，brief 另見該 run 的 digest。
