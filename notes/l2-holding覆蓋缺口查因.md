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

## 全宇宙查因（2026-08-29，使用者指示續做 L-2、裁示走 codex）

### 4 檔缺 holding feather —— 逐檔查證

`finmind.holding_shares_per` 全庫最早 `date=2010-01-29`（`select min(date) from
finmind.holding_shares_per`）。逐檔查 `stock_id`（含 like 前綴比對，排除欄位格式誤判）：

| symbol | 下市日（price 最後一筆） | 與 source floor 2010-01-29 的關係 | market | DB 內是否有任何列 |
|---|---|---|---|---|
| 1311 | 2008-04-10 | 完全早於 floor，零交集 | TSE | 0 |
| 1523 | 2010-08-19 | floor 後約 7 個月有交集窗 | TSE | 0 |
| 1716 | 2010-12-21 | floor 後約 11 個月有交集窗 | TSE | 0 |
| 1757 | 2016-03-21 | floor 後約 6 年有交集窗（遠超其他三檔） | **REG**（其餘三檔皆 TSE） | 0 |

`1311` 跟 G0 broker 那 25 檔同一種形狀（下市日早於來源起點，零交集）。`1523/1716/1757`
不是這麼乾淨——尤其 `1757` 有長達 6 年的理論交集窗、且是本子集唯一 `market=REG`（興櫃/其他
非 TSE 板別）的成員，遠比「單純下市早於資料起點」複雜，可能是集保週報對非 TSE 板別本來就沒有
揭露義務（未經外部資料源文件證實，本輪只查得到 codebase/DB 事實）。

### 48 個 unclassified gap —— 雙峰分布，非均勻雜訊

`prev_release < 2015-05-08`（月頻年代）且 gap 仍 unclassified 的只有 1 筆（`1538`，
2014-09-30→2014-11-28，59 天，> 40D 月頻 tolerance）。其餘 47 筆全在週頻年代
（`prev_release >= 2015-05-08`），gap 天數分布明顯雙峰：

- **32 筆 ≤28 天**（多數落在 15–23 天窗），其中 **17 筆（全部 48 筆的 35%）剛好是 21 天**——
  這個比例遠高於隨機分布，像是某個固定的「跳過一週、以三週為週期」節奏，而非雜訊。
- **14 筆 >60 天**（44–721 天），且其中多筆在**不同 symbol 之間共享完全相同的 `prev_release`／
  `next_release` 日期**：
  - `2019-04-03 → 2020-05-08`（401 天）同時命中 `1107/1469/1613/1729` 四檔；
  - `1606` 的 `2019-03-29 → 2020-05-08`（406 天）、`1342` 的
    `2020-05-08 → 2020-11-13`（189 天）與上述窗前後相接；
  - `1613`／`1729` 另各有一筆 `2017-04-07→2019-03-29`（721 天）／`2017-05-19→2019-03-29`
    （679 天），同樣收斂在 `2019-03-29` 這個日期。

  多檔在完全相同曆日同時中斷、又在完全相同曆日同時恢復，形狀不像個別公司各自的揭露延遲，
  更像是**上游（TDCC 或 FinMind 轉檔）對一批中小型/非主流股票的系統性揭露中斷**，
  集中在 2017–2020 之間、影響 22 檔（`1107/1213/1240/1333/1342/1456/1469/1538/1566/1587/
  1603/1606/1613/1704/1729/1742/1760/1785/1787/1905/2025/2028`）。

### 待裁決（走 codex，非 alpha/花錢/不可逆，符合常設指示）

H3 原裁決明確**否決**「把週頻 tolerance 從 14D 放寬到 17/21D」（理由：fail-closed，
沒把握不會吞掉真正的多週缺列）。新證據（17/48 剛好是 21 天）可能改變、也可能不改變這個判斷——
交給 codex 重新裁決，不由本輪自行放寬。四個選項見裁決請求本體。

## 落地結果（2026-08-29）

codex plan_reviewer 裁決見
[`reviews/2026-08-29-l2-holding-cadence-full-universe-ruling.md`](reviews/2026-08-29-l2-holding-cadence-full-universe-ruling.md)
（director 已逐條回檔案驗證：9 個 cluster entries、report.json line 引用皆核實無誤）。落地：

- `invest_ml/train/holding_cadence.py`：新增 `HOLDING_KNOWN_ABSENT = {"1311"}`（只排除
  這一檔，`1523/1716/1757` 維持 open failure，未加入）；`run_holding_cadence_audit()` 新增
  `known_absent` 參數與 `excluded_known_absent` 回傳欄位，比照
  `coverage_gate.evaluate_broker_hard_gate` 的排除慣例；`classify_gap()` 簽名改
  `classify_gap(symbol, prev, next)`，新增 `outage_whitelisted` 分類（與 `holiday_whitelisted`
  分開，語意不同：一個是市場級長假，一個是驗證過的 issuer-cluster 揭露中斷）。
- `invest_ml/feature/enrich.py`：`HOLD_WHITELIST_GAPS` 改成 4-tuple
  `(symbol_or_None, prev, next, tolerance)`，新增 9 筆 symbol-scoped 條目（裁決 Ruling 2 全文）；
  `_HOLD_TOLERANCE` **未動**，仍是 flat 14D——module docstring 明寫「audit 必須先 pass 才能改用」，
  而這次 audit 設計上不會轉綠（`1523/1716/1757` 與 39 筆 gap 是使用者/codex 裁定的既定 open
  failure，不是留待修的 bug），所以本輪不啟用 cadence-aware join。
- 重跑 frozen 300 全宇宙 audit（`runs/holding_cadence_audit/20260829T032957Z/report.json`）：
  `ok=false`（設計上如此，非迴歸）、`symbol_count=299`、`excluded_known_absent=["1311"]`、
  `classification_counts` 新增 `outage_whitelisted=9`、`unclassified` 從 48 降到 **39**、
  `missing_holding_feather` 從 4 降到 **3**（`1523/1716/1757`），總 violations 52→**42**，
  逐項與裁決預期完全吻合。
- 測試：`tests/test_holding_cadence.py` +6（`classify_gap` 新簽名/新分類、symbol-scoping 防呆、
  `known_absent` 排除與 override）、`tests/test_enrich.py` 更新既有常數斷言為 4-tuple。
  `pytest` 495 → 499 綠。

**L-2 現狀（非「已解決」，是「已裁決範圍內收斂」）**：全宇宙 300 檔已無未經查證/未裁決的缺口——
每一筆仍在 fail 的項目（`1523/1716/1757` 缺 feather、39 筆 unclassified gap）都已被本輪或
H3 原裁決明確記錄「為什麼還不能放行」與「需要什麼證據才能重開」。T1 仍被 L-2 擋住（audit 不會轉
`ok=true`），但擋住的理由現在是精確、可稽核的，不再是「有未分類的東西」。
