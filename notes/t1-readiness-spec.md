# T1 readiness gate 正式規格（P5）

最後整理：2026-08-28。

本文件釘住正式 T1 的資料 readiness gate。T1 只看 train/select readiness，不產生 verdict、不呼叫
`adjudicate_*`、不 `book()`，報告必須維持 `holdout_look=false`。

## 一、來源分類法

| 類別 | 來源 | 判準形式 | 理由 |
|---|---|---|---|
| daily continuous | `price`、`chip`、`holding`、`lending`、`broker` | `missing_bars_in_span == 0` | 門檻看 in-span 覆蓋，不看 raw coverage rate；來源起始日前的空白是結構性缺席。`lending`/`broker` 的 `*_observed==0.0` 是零活動，另列 `zero_activity_bars_in_span`，不算 in-span missing；span 內 `NaN` 才是真缺列。 |
| event | `short_suspension` | 資訊性，不參與 `coverage.ok` | 禁空是事件源；低密度或缺檔可代表沒有事件。ingest 對 0 筆事件的 symbol 不寫 feather，所以不能把缺檔直接判成資料缺口。 |
| PIT | `financial_statements`、`financial_ratios` | 對 window 內可見時間 `>=500` 天的 symbol，`pit_event_count > 0` | 財報/財比是季頻法定揭露；500 天沿用財報揭露延遲與 warm-up 推導，避免另設一組任意數字。 |
| PIT | `revenue`、`dividends` | 不套 daily rate；只保留資訊欄位 | 月營收不在 `enrich_panel()` 的來源 vocabulary；股利不是每年必然配發，不能用 0 事件硬判資料缺口。 |

可執行門檻在 `invest_ml.train.coverage_gate`：

- `DAILY_CONTINUOUS_SOURCES`
- `EVENT_SOURCES`
- `PIT_SOURCES`
- `DAILY_IN_SPAN_MISSING_LIMITS`
- `PIT_MIN_LISTING_AGE_DAYS`
- `evaluate_coverage_table(rows, window=...)`

任何 daily continuous row 若沒有代表欄也沒有 `*_observed` sidecar，必須標成
`unknown_no_representative_column_or_observed_flag` 並 fail-closed；不得用來源檔列數猜
`coverage_rate`。

## 二、broker 300/300 hard gate

正式 T1 的 frozen universe 成員必須全數有 broker coverage：

- `required = 300`
- `available = 300`
- 少任一 symbol 就 fail
- 錯誤明細必須列出缺的 symbol

可執行入口是 `coverage_gate.evaluate_broker_hard_gate(universe_members, available_members)`。這條 gate
獨立於 daily in-span 門檻：前者問「300 檔有沒有 source file」，後者問「進入覆蓋 span 後有沒有日缺列」。

## 三、`enrich_window` 語義

`enrich_window=(lo, hi)` 是 load/warm-up window，不是 hold-out window，也不等於 adjudicate range。
`_clip_window()` 的 `[lo, hi)` load-then-clip 機制維持不變。

- `hi` 必須精確等於訓練/選模 segment 的 end-exclusive 邊界。晚於 segment end 是漏看未來；早於 segment end
  會把 segment 內本來已可見的資料靜默丟掉。
- `lo` 必須早於 segment start，且至少涵蓋啟用 PIT enrich source 的 warm-up 下限。
- 目前 `enrich.py` vocabulary 的下限：`financials=500` 天、`dividends=400` 天。
- `financials` 對應 manifest 的 `financial_statements` + `financial_ratios`；`revenue` 不在
  `enrich_panel()` vocabulary 內，未來直接消費 revenue 的 driver 需另設 window 檢查。

可執行入口是 `invest_ml.feature.enrich.validate_enrich_window()`。把 window 直接設成 adjudicate range
會因 `lo` 暖身不足被擋下。

## 四、T1 報告語義

正式報告必須分清楚 gate 表與資訊表：

| 表 | 類型 | fail-closed 條件 |
|---|---|---|
| `manifest` | informational | 不參與 `all_ok`；它是內容指紋與 universe/provenance dump，不硬湊真假判準。 |
| `coverage` | gate | daily continuous in-span 缺列、unknown coverage、財報/財比達 500 天卻 0 事件。event row 只列狀態。 |
| `nan` | gate | feature NaN 有未分類缺值。 |
| `leakage` | gate | strict leakage audit 失敗會 raise / fail。 |
| `boundary_warmup` | gate | select boundary 前 warm-up 不足或 budget understated。 |
| `training` | gate | readiness fit 無可用 train/select row、label 單類或模型 fit 失敗。 |

`all_ok` 只聚合 `gate_tables`：`coverage`、`nan`、`leakage`、`boundary_warmup`、`training`。
`manifest` 保留在 `informational_tables`。

## 五、已知簡化與殘留

- `holding` 目前用代表欄 `big_holder_pct` 估覆蓋，沒有 `holding_observed` sidecar；實算後，
  in-span 缺列偵測抓得到的是超過 14 天 asof tolerance 的真實斷檔。L-2 查因確認 15 檔 smoke 子集的
  103–108 根 in-span NaN 來自 2014-06-30～2015-04-30 TDCC 集保月頻揭露轉 2015-05-08 起週頻揭露，
  月頻 gap 跨過現行 14 天 tolerance；`1104/1108/1201` 另因缺 2015-04-30 發布列多 5 根。
  這是 gate 是否容忍舊 cadence gap 的 HUMAN_REQUIRED 語義裁決，證據見
  [`l2-holding覆蓋缺口查因.md`](./l2-holding覆蓋缺口查因.md) 與 `docs/07` 的 L-2。
- PIT 財報密度 gate 只做最低限度 `pit_event_count > 0`，尚未檢查事件數是否符合完整季頻節奏。
- 2026-08-28 L-2 修正後，`lending`/`broker` 的 observed-flag 分支改用 manifest span 判準；
  15 檔 smoke 子集唯讀重算顯示 `lending`/`broker` 的 `missing_bars_in_span` 皆為 0，`lending` 的
  502–1770 根原缺列改歸類為零活動日，真缺列仍 fail-closed。
