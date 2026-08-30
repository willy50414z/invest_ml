# T1 readiness gate 正式規格（P5）

最後整理：2026-08-30。

本文件釘住正式 T1 的資料 readiness gate。T1 只看 train/select readiness，不產生 verdict、不呼叫
`adjudicate_*`、不 `book()`，報告必須維持 `holdout_look=false`。

## 一、來源分類法

| 類別 | 來源 | 判準形式 | 理由 |
|---|---|---|---|
| daily continuous | `price`、`chip`、`holding`、`lending`、`broker` | `missing_bars_in_span == 0` | 門檻看 in-span 覆蓋，不看 raw coverage rate；來源起始日前的空白是結構性缺席。`lending`/`broker` 的 `*_observed==0.0` 是零活動，另列 `zero_activity_bars_in_span`，不算 in-span missing；span 內 `NaN` 才是真缺列。broker 另無條件套用 `BROKER_KNOWN_ABSENT`：清單內 symbol 是有證據記錄的排除，不是通過 coverage 判準。lending 缺整份 feather 只有在已凍結 audit 證明該檔全期 raw count 為 0、沒有 materialize gap 且 DB 全表沒有 `volume=0` row 時，才可走逐檔零活動判準。 |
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

## 二、broker 274/274 hard gate

正式 T1 的 frozen universe 成員扣除 `BROKER_KNOWN_ABSENT` 後，必須全數有 broker coverage：

- `required = 274`
- `available = 274`
- 扣除已裁示排除的 26 檔後，少任一 symbol 就 fail
- 錯誤明細必須列出缺的 symbol

可執行入口是 `coverage_gate.evaluate_broker_hard_gate(universe_members, available_members)`。這條 gate
獨立於 daily in-span 門檻：前者問「274 檔可達成員有沒有 source file」，後者問「進入覆蓋 span 後有沒有日缺列」。
2026-08-30 起，daily in-span coverage 判準也套用同一張 `BROKER_KNOWN_ABSENT` 表與同一種無條件排除語義；
排除項會列在 `coverage.excluded_known_absent`，且應與 hard gate 的 `excluded_known_absent` 集合相同。

## 二之一、lending 全期零活動 audit

frozen universe 中 38 檔在 `finmind.securities_lending` 全期沒有 row，不能只因 feather 缺失就直接
補 0；正式放行需要 committed artifact
`invest_ml/train/t1_lending_zero_activity_audit.json`，並由
`invest_ml.train.lending_zero_activity.resolve_audit()` 完整驗證。artifact 的產生入口是
`invest_ml.train.freeze_lending_zero_activity_audit`，必須在同一個唯讀、`repeatable read` 交易中完成
所有 DB SELECT，再對本機 materialize 結果做 decision-relevant 對帳；寫入 sibling temp 後由消費端
自驗，只有 `ok=true` 才原子發布。

證據契約包括：

- `db_snapshot.zero_volume_rows == 0`：這是把「沒有 row」解讀成零活動的共同地基；一旦 DB 出現
  `volume=0` row，所有豁免立即 fail-closed。
- `applies_to.universe.members_sha256` 必須和本次 frozen membership 相同；`combined_sha256` 只記在
  provenance，不把無關來源 bytes 納入判定。
- `scan.candidates_scanned == 300`、有 row 與零 row 的 partition 必須覆蓋 300 檔，且
  `materialize_gap_candidates == []`，從而分清上游零活動與漏 materialize。
- 每個允許 symbol 的全期 raw count 與其 price tradable span 內 raw count都必須為 0，且必須有可交易
  price history；runtime 只採用 audit 掃出的集合，不使用手寫 symbol 清單。
- 38 檔中 35 檔另見於 `holding_shares_per`（3 檔沒有）；這是來源側存在性的強佐證，但
  `other_finmind_presence` **不參與 pass/fail**。

即使 artifact 合法，coverage row 仍必須同時滿足七個窄條件：source 是 lending、symbol 在已驗證集合、
`source_file_absent=true`、`present=false`、`rows=0`、`first/last=null`，且原狀態是
`unknown_no_representative_column_or_observed_flag`，才改判
`lending_zero_activity_full_period`。通過的 symbol 必須留痕在
`coverage.lending_zero_activity_passed`；artifact 缺失、過期、竄改或任一 row 條件不足都維持 violation。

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

### 正式 driver 的雙 window 與全宇宙契約

正式入口是 `invest_ml.train.t1_full`，schema 為 `invest_ml.t1_full/v1`。它與歷史 15 檔
`t1_smoke` 分開，必須把 frozen universe 的 300 位成員原封不動交給 loader、windowed manifest 與
holding cadence audit，不得呼叫 subset selector。`ALLOW_MISSING` 非空、動態 universe 或非 frozen
`UNIVERSE_FILE` override 都在下游 stage 前拒絕；frame load 必須滿足
`loaded + out_of_window + missing == 300`，任何未授權 missing 在 enrich、training、report、ledger 前
直接 raise。

`READINESS_WINDOW=("2014-06-01","2022-01-01")` 供 panel、manifest、coverage、lending audit 與
holding audit；`ENRICH_WINDOW=("2013-08-19","2022-01-01")` 只供 `enrich_panel()` 載入 PIT warm-up。
manifest 必須回報前者，混用時 fail-closed。broker hard gate 放在既有 `coverage` block 的
`broker_hard_gate`，不新增第六張 gate table；hard gate 失敗要在 `coverage.violations` 留下 broker
violation，避免被 holding-only qualified-pass 誤放行。hard gate 與 daily coverage 的
`excluded_known_absent` 必須 exact-set 相等，不一致直接 raise。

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

`readiness_outcome` 是 T1 workflow 的通行結果，不改寫任何 gate：

- `clean_pass`：`all_ok=true`，五張 gate table 全部通過，照舊寫入 `TrialLedger`。
- `qualified_pass`：`all_ok=false`，但唯一失敗來源完全等於已裁決的 T1/holding/2026-08-29
  residual manifest（`invest_ml/train/t1_holding_residual_manifest.json`）與 live
  `holding_cadence_audit` exact-set match；`coverage.ok`、`holding` row、`all_ok` 與
  violation 明細都維持 false/原樣，只在 report 與 ledger 額外記錄 manifest id/hash、42 筆
  residual、21 個 affected symbols 與 `allowed_for=["T2_select_only","T3_single_holdout_verdict"]`。

其他情況 `readiness_outcome=null`，不寫 readiness ledger；不得新增第三種 outcome（例如
`not_ready`），也不得用 subset/count-only match 取代 exact-set match。

### 原子發布、run-id 與 readiness ledger

正式報告路徑固定為 `runs/t1_full/<run_id>/report.json`。`run_id` 只接受 canonical UTC
`YYYYMMDDTHHMMSSZ`；發布時以 `mkdir(exist_ok=False)` 排他建立 run dir，寫入唯一 sibling temp，成功
flush/fsync 後才 atomic rename。已存在的 run dir 或 report 都不可覆寫；序列化／寫入失敗時 final
report 不存在且 temp 必須清除。一般 pre-report exception 原樣外傳，不建立 blocked report、status、
receipt 或 recovery scanner。

report 發布前先固定 `ledger_intent`：`will_record`、原因、ledger path 與 caller-specified `trial_id`。
只有 `clean_pass`、`qualified_pass` 令 `will_record=true`，並在 report 發布後直接呼叫
`TrialLedger.record(..., trial_id=...)`；`null` 一律不寫。report 的 canonical `provenance` 包含 universe
name/member_count/members_sha256、windowed manifest hash、兩個 window、train/select split、label 與
cost spec、run_id、`inner_metric.kind="readiness"`、`holdout_look=false`、`booked=false`。ledger 從同一份
projection 建立，並在 report bytes 固定後補上實算 `report_sha256`；report 不能內嵌自身檔案 hash，否則
會形成循環定義。

若 report 已發布而 ledger append 失敗，原例外外傳、程序非零結束且不得輸出成功結果；report 保留，
`ledger_intent.will_record=true` 與固定 trial_id 使孤兒狀態可直接查找。此路徑不做補償交易；JSONL
partial append 的已知耐久性降級見 `docs/07` 的 L-4。

### Holding residual manifest 的 universe 鎖定粒度

`t1-holding-residual-20260829-v1` 鎖的是被裁決的 holding residual 母體，而不是 frozen universe
artifact 的所有來源 bytes。`universe_digest.combined_sha256` 會繼續記錄在 `source_report.summary` 與
`refrozen.summary` 作 provenance，但不參與 `qualified_pass` 的 `exact_match`。真正參與比對的
locked projection 是：

- `universe_digest.name`
- `universe_digest.member_count`
- `universe_digest.members_sha256`

理由是 `holding_cadence_audit` 的輸出只由 universe membership、holding 資料與 cadence policy 決定；
`combined_sha256` 覆蓋 ALL_SOURCES/GLOBAL_FILES，包含 financials、dividends、lending、broker 等不會
影響 holding cadence audit 的 bytes。若把它納入 `exact_match`，任何無關來源刷新都會讓已裁決的
42 筆 residual manifest 立即失效。

這不是放寬 residual gate：42 筆 residual identity set 仍逐筆 exact-set match；`schema`、`ok`、
`window`、`symbol_count`、`classification_counts`、`excluded_known_absent`、
`cadence_policy_digest` 也必須和裁決基準一致。`refrozen` 區塊只保存目前 live audit 應比對的完整
summary 與 locked projection；`source_report` 永遠指向 A′ 裁決當下的基準報告，不被重凍工具改寫。
`freeze_residual_manifest.py` 是唯一重凍入口，只有在 residual set、非 universe summary 欄位、
universe name/member_count、baseline membership bootstrap 全部相符時才會寫入；residual 多、少或換
identity 一律 fail closed，要求新的 HUMAN_REQUIRED ruling。

## 五、已知簡化與殘留

- `holding` 目前用代表欄 `big_holder_pct` 估覆蓋，沒有 `holding_observed` sidecar；2026-08-29
  cadence-aware join 已啟用，只對 `monthly_normal`、`weekly_normal`、`holiday_whitelisted`、
  `outage_whitelisted` 等已分類 gap 延展 tolerance；`unclassified` 與最後一筆 release 後仍 flat
  14D fail-closed。全宇宙剩餘 39 筆 `unclassified_gap` 與 3 檔缺 holding feather
  `1523/1716/1757` 仍讓 holding coverage fail，細節見
  [`l2-holding覆蓋缺口查因.md`](./l2-holding覆蓋缺口查因.md)、`docs/07` 的 L-2 與
  [`reviews/2026-08-29-t1-pass-definition-ruling.md`](./reviews/2026-08-29-t1-pass-definition-ruling.md)。
- PIT 財報密度 gate 只做最低限度 `pit_event_count > 0`，尚未檢查事件數是否符合完整季頻節奏。
- 2026-08-28 L-2 修正後，`lending`/`broker` 的 observed-flag 分支改用 manifest span 判準；
  15 檔 smoke 子集唯讀重算顯示 `lending`/`broker` 的 `missing_bars_in_span` 皆為 0，`lending` 的
  502–1770 根原缺列改歸類為零活動日，真缺列仍 fail-closed。
- 2026-08-30 lending zero-activity audit 已凍結：真實 DB snapshot 與 300 檔 universe 對帳為
  262 檔有 row、38 檔全期 raw count 為 0，materialize gap 為空；38 檔均由 committed artifact
  通過 consumer checks，coverage 留痕完整。lending 已不再形成 violation，T1 coverage 的已知
  未解阻塞只剩 holding residual。
