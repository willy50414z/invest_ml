# L-2 holding 覆蓋缺口查因（2026-08-28）

## 範圍

- 子集：`1101,1102,1103,1104,1108,1110,1201,1210,1215,1216,1217,1218,1219,1220,1225`
- 視窗：`2014-06-01` 到 `2022-01-01`（右開），同 T1-smoke train/select-only window。
- 查法：用 `load_universe_frames()` 載入同一 15 檔 panel，`enrich_panel(window=...)` 做 point-in-time enrich，
  `build_windowed_data_manifest(..., sources=ALL_SOURCES, global_files=GLOBAL_FILES)` 建 manifest，再用
  `coverage_table()` 重算 coverage row；另以 `load_holding()` 逐檔讀原始 holding feather 對照發布日 gap。
- 本輪未跑訓練、未產生 verdict、未呼叫 `adjudicate_*` 或 `book()`，也未執行 broker materialize。

## coverage_table 重算結論

修正 `coverage_table()` 的 observed-flag 分支後，15 檔 coverage violations 只剩 `holding`：

- `lending`：所有 symbol 的 `missing_bars_in_span=0`；原先被判 in-span missing 的 502–1770 根是
  `lending_observed==0.0` 的零活動日，已改列 `zero_activity_bars_in_span`。span 內 `NaN` 仍會 fail-closed。
- `broker`：所有 symbol 的 `missing_bars_in_span=0`；15 檔子集的 broker span 是
  `2021-06-30` 到 `2021-12-30`，span 外 `NaN` 是 `out_of_coverage_bars=1733`。
- `holding`：15 檔仍 fail；12 檔 `missing_bars_in_span=103`，`1104/1108/1201` 為 108，
  `out_of_coverage_bars=19`。

## holding 根因

`big_holder_pct` 原始 feather 在本視窗內沒有系統性值缺失：15 檔 `big_holder_pct` 原始 NaN 皆為 0。
103 根共同缺列來自 TDCC 集保股權分散表在 2014-06-30 到 2015-04-30 的月頻揭露節奏，發布日間隔
27–33 天，超過 `enrich.py` 的 14 天 backward as-of tolerance；2015-05-08 起轉為週頻後，常態間隔為
3–7 天。另有共同的 2016 春節長假 gap（`2016-02-03` 到 `2016-02-19`，16 天）造成 1 根缺列。

`1104/1108/1201` 多出的 5 根缺列來自 2015-04-30 那期沒有發布列，因此 gap 從 `2015-03-31`
直接跳到 `2015-05-08`（38 天），而不是一般 symbol 的 `2015-03-31` 到 `2015-04-30`。

這對應任務假設 (b)「發布日間隙超過填充保留上限」，不是 (a) `big_holder_pct` 值本身系統性 NaN。

## 逐檔缺列日期

以下區段是 `big_holder_pct` 在 manifest `holding.first` 到 `holding.last` 之內、經 14 天 as-of tolerance
後仍為 NaN 的交易日區段；括號內為 bar 數。

| symbol | in-span NaN | 日期區段 |
|---|---:|---|
| 1101 | 103 | 2014-07-15..2014-07-30 (11); 2014-08-15..2014-08-28 (10); 2014-09-15..2014-09-29 (11); 2014-10-15..2014-10-30 (12); 2014-11-17..2014-11-27 (9); 2014-12-15..2014-12-30 (13); 2015-01-15..2015-01-29 (11); 2015-02-24..2015-02-25 (2); 2015-03-13..2015-03-30 (12); 2015-04-15..2015-04-29 (11); 2016-02-18 (1) |
| 1102 | 103 | 同 1101 |
| 1103 | 103 | 同 1101 |
| 1104 | 108 | 同 1101，但 2015-04 區段延長為 2015-04-15..2015-05-07 (16) |
| 1108 | 108 | 同 1101，但 2015-04 區段延長為 2015-04-15..2015-05-07 (16) |
| 1110 | 103 | 同 1101 |
| 1201 | 108 | 同 1101，但 2015-04 區段延長為 2015-04-15..2015-05-07 (16) |
| 1210 | 103 | 同 1101 |
| 1215 | 103 | 同 1101 |
| 1216 | 103 | 同 1101 |
| 1217 | 103 | 同 1101 |
| 1218 | 103 | 同 1101 |
| 1219 | 103 | 同 1101 |
| 1220 | 103 | 同 1101 |
| 1225 | 103 | 同 1101 |

## 對應發布日 gap

12 檔共同的 >14 天發布 gap：

| prev release | next release | calendar days | missing bars after 14D tolerance |
|---|---|---:|---:|
| 2014-06-30 | 2014-07-31 | 31 | 11 |
| 2014-07-31 | 2014-08-29 | 29 | 10 |
| 2014-08-29 | 2014-09-30 | 32 | 11 |
| 2014-09-30 | 2014-10-31 | 31 | 12 |
| 2014-10-31 | 2014-11-28 | 28 | 9 |
| 2014-11-28 | 2014-12-31 | 33 | 13 |
| 2014-12-31 | 2015-01-30 | 30 | 11 |
| 2015-01-30 | 2015-02-26 | 27 | 2 |
| 2015-02-26 | 2015-03-31 | 33 | 12 |
| 2015-03-31 | 2015-04-30 | 30 | 11 |
| 2016-02-03 | 2016-02-19 | 16 | 1 |

`1104/1108/1201` 的特例：

| prev release | next release | calendar days | missing bars after 14D tolerance |
|---|---|---:|---:|
| 2015-03-31 | 2015-05-08 | 38 | 16 |

## HUMAN_REQUIRED 選項

holding 的程式機制本輪不改。接下來要由人裁決 gate 應如何處理這種來源揭露節奏轉換：

- **H1：改 `enrich.py` holding tolerance**。2015-05-08 前用較寬 tolerance（例如 40 天），之後維持 14 天。
  優點是月頻年代也有 holding 特徵值；代價是舊值會被持有更久，會改變模型輸入特徵值。
- **H2：`enrich.py` 不動，在 gate 層加入有日期界限的已知 cadence gap 欄位/例外**。月頻年代的
  `big_holder_pct` 仍為 NaN，但這些缺列不再混入「未知資料缺口」；代價是 gate 語義要非常清楚，
  不能變成任意調高 limit。

兩個選項都應先驗證 frozen universe 300 檔的 holding 轉折日期是否一致，再進下一輪施工。

## H3 嘗試結果（2026-08-28）

Director 裁定採 H3（cadence-aware tolerance）後，L-2b 依最終施工計畫先新增
`invest_ml.train.holding_cadence` audit，並在啟用任何 enrich alignment 之前跑 frozen 300：
[`../runs/holding_cadence_audit/20260828T145613Z/report.json`](../runs/holding_cadence_audit/20260828T145613Z/report.json)。
結果 `ok=false`，`classification_counts` 為 `holiday_whitelisted=259`、`monthly_normal=2584`、
`weekly_normal=90550`、`unclassified=48`，另有 4 檔缺 holding feather（`1311/1523/1716/1757`），
總 violations=52。依施工計畫，這是停止條件：未啟用 cadence-aware enrich alignment，白名單也未擴大；
active holding join 仍維持 14D。
