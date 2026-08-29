# T1 holding coverage gate 語義裁決（2026-08-29，codex plan_reviewer）

## Review metadata

- `review_mode`: ENGINEERING
- `outcome`: CHANGES_REQUESTED
- `blocking_findings`: 0（BLOCKER）；3 個 MAJOR 裁決要求需在進入 T1 通過判定前落地
- `artifact`: `notes/reviews/2026-08-29-t1-holding-coverage-gate-ruling.md`

## 裁決摘要

- **採選項 A。** T1 holding 的 `missing_bars_in_span` 應衡量「未被 cadence policy 解釋的 in-span 缺口」，不是衡量現行 flat 14D join policy 造成的假 NaN。`enrich.py` 應改為 cadence-aware holding join，只對 `holding_cadence.classify_gap(symbol, prev, next)` 已分類為 `monthly_normal`、`weekly_normal`、`holiday_whitelisted`、`outage_whitelisted` 的 gap 延展；`unclassified` 維持現行 14D fail-closed。
- **outage whitelist 使用該 exact release-pair 的實際 gap 天數，不設 800D 或其他統一寬鬆上限。** 這保留 L-2 裁決的 symbol-scoped exact-pair 證據邊界，避免把「同日但不同原因」或未來資料錯位納入。
- **不採選項 B，也不採 C。** 不新增 gate-only `HOLDING_CADENCE_EXEMPT` 之類排除表；gate 不應在 feature 仍大量 NaN 時宣稱 holding ready。也不接受讓 T1 對 holding 永久 fail 作為規格終局，因為 L-2 已提供足以驅動 join policy 的分類結果。
- **`1523/1716/1757` 與 39 個 `unclassified_gap` 不新增 coverage-gate exemption。** 除 `1311` 這類已裁決 source-side known-absent 外，殘留缺 feather 與未分類 gap 仍應讓該 symbol/source fail；在 full-universe T1 上，若這些缺口落在 coverage span 內，整體 `coverage.ok=false` 是正確結果。

## 證據

1. T1 規格把 `holding` 歸為 daily continuous source，判準是 `missing_bars_in_span == 0`，不是 raw coverage rate；span 內 `NaN` 才是真缺列（`notes/t1-readiness-spec.md:10-15`）。
2. 可執行門檻由 `coverage_gate` 的 shared rule table 定義，所有 daily continuous source 目前 `max_missing_bars_in_span=0`（`invest_ml/train/coverage_gate.py:16-26`），`evaluate_coverage_row()` 對超過 0 的 missing 直接回 `ok=false` / `reason="in_span_missing_bars"`（`invest_ml/train/coverage_gate.py:77-127`）。
3. T1 smoke 的 `coverage_table()` 直接在 enriched panel 上計算代表欄 NaN：`missing_mask = group[column].isna()`，再用 manifest 的 `[first, last]` span 算 `missing_bars_in_span`（`invest_ml/train/t1_smoke.py:346-389`）。因此 holding join policy 會直接改變 gate 看到的數字。
4. 現行 `enrich.py` 明示 TDCC holding 用 backward step-held join，active tolerance 是 14D；docstring 同時把 cadence policy 稱為 source disclosure cadence，不是 data quality threshold（`invest_ml/feature/enrich.py:16-20`）。實作上 `_HOLD_TOLERANCE = HOLD_TOLERANCE_WEEKLY`，也就是 14D（`invest_ml/feature/enrich.py:72-109`），join 呼叫仍只傳單一 `_HOLD_TOLERANCE`（`invest_ml/feature/enrich.py:409-420`）。
5. L-2 最新實作已有足夠的分類 surface：`classify_gap(symbol, prev_release, next_release)` 會先比對 `HOLD_WHITELIST_GAPS`，再回傳 `weekly_normal`、`monthly_normal` 或 `unclassified`（`invest_ml/train/holding_cadence.py:102-118`）；raw release-row NaN 另有獨立 violation path，不會被 cadence 分類吞掉（`invest_ml/train/holding_cadence.py:160-200`）。
6. 2026-08-29 full-universe L-2 裁決已明確採 strict G1：只允許大型 cluster 的 symbol-scoped exact release-pair whitelist，不放寬 17D/21D，不開一般 gate-level exception table（`notes/reviews/2026-08-29-l2-holding-cadence-full-universe-ruling.md:8-18`、`notes/reviews/2026-08-29-l2-holding-cadence-full-universe-ruling.md:118-125`）。
7. 最新 audit report 的 policy digest 已包含 `known_absent=["1311"]`、月頻 40D、週頻 14D、10 筆 whitelist（1 筆市場級春節、9 筆 symbol-scoped outage）（`runs/holding_cadence_audit/20260829T032957Z/report.json:2-72`）。同報告仍 `ok=false`、`symbol_count=299`、`classification_counts` 為 `holiday_whitelisted=259`、`monthly_normal=2584`、`outage_whitelisted=9`、`unclassified=39`、`weekly_normal=90550`（`runs/holding_cadence_audit/20260829T032957Z/report.json:73-85`）。
8. `1311` 的 source-side absence 已被裁決並落成 `HOLDING_KNOWN_ABSENT={"1311"}`；同註解明確排除 `1523/1716/1757`，因它們仍有 source floor 後的理論交集窗，需更多 source-side 證據（`invest_ml/train/holding_cadence.py:66-76`）。audit 的 known-absent 排除語義是從 audited set 移除並列在 `excluded_known_absent`，不是靜默通過（`invest_ml/train/holding_cadence.py:233-272`）。
9. 既有 broker precedent 也是「先證明 source-side absence，才排除 denominator」：`BROKER_KNOWN_ABSENT` 註解要求核對價格歷史與資料源起點，且 `evaluate_broker_hard_gate()` 把 known-absent 從 required/missing denominator 移除（`invest_ml/train/coverage_gate.py:263-317`）。這支持只排除 `1311`，不支持把 39 個 unclassified gap 或三個缺 feather 當作 gate exemption。

## Findings

### T1-HOLD-001（MAJOR）flat 14D join 會把已分類 cadence gap 誤報成 coverage missing

**Evidence:** T1 規格要求 holding in-span missing 為 0（`notes/t1-readiness-spec.md:10-15`），而 smoke gate 的 missing 直接來自 enriched panel 代表欄 NaN（`invest_ml/train/t1_smoke.py:346-389`）。現行 holding join 仍是單一 14D tolerance（`invest_ml/feature/enrich.py:409-420`），但 L-2 policy 已能分類月頻、週頻、holiday whitelist、outage whitelist 與 unclassified（`invest_ml/train/holding_cadence.py:102-118`）。

**Why it matters:** flat 14D 讓 2015-05-08 前月頻正常 cadence 與已裁決 outage cluster 變成 NaN，T1 gate 看到的是 join policy 假缺口，而非資料缺口。這會使 `missing_bars_in_span` 的業務語義失真。

**Requested change:** 採選項 A。`enrich.py` 的 holding join 必須改成 per-symbol / per-gap cadence-aware alignment：已分類 gap 用 cadence policy 允許的持有期間；`unclassified` 仍只允許 14D，讓 gap 中段保持 NaN 並由 coverage gate fail。module docstring 的「audit 必須先 pass」應改為「audit 必須先完整分類每個 gap；已分類者可用於 join policy，未分類者仍 fail-closed」。最新 audit 依設計仍不會 `ok=true`（`runs/holding_cadence_audit/20260829T032957Z/report.json:73-85`），所以不得把 `ok=true` 當作啟用 cadence-aware join 的前置條件。

### T1-HOLD-002（MAJOR）outage whitelist 不得用統一寬鬆上限

**Evidence:** L-2 裁決要求 whitelist 是 symbol-scoped exact release-pair，且不能降級成所有 symbol 的一般日期對通行證（`notes/reviews/2026-08-29-l2-holding-cadence-full-universe-ruling.md:118-125`）。`HOLD_WHITELIST_GAPS` 目前也已把每筆 whitelist 記成 `(symbol, prev_release, next_release, tolerance)`，各筆 tolerance 是該 gap 的實際天數（`invest_ml/feature/enrich.py:75-108`）；report digest 同樣逐筆列出實際 `tolerance_days`（`runs/holding_cadence_audit/20260829T032957Z/report.json:10-70`）。

**Why it matters:** 800D 之類統一上限會把「白名單 pair」從證據範圍擴成實作寬免，降低 future data / source drift 的防呆能力。即使目前 classifier 是 exact-pair，寬鬆上限也會讓後續維護者誤讀 policy，或在 clip/window 邊界上意外延展。

**Requested change:** outage_whitelisted 一律使用該 `(symbol, prev_release, next_release)` 的實際 gap 天數；若未來新增 whitelist，必須同時新增具體 symbol、prev、next、actual tolerance 與 ruling/evidence 引用。不得新增 800D global cap、per-symbol broad cap，或只看 recovery date 的 shortcut。

### T1-HOLD-003（MAJOR）殘留缺 feather 與 unclassified gap 不能在 coverage gate 層被排除

**Evidence:** 2026-08-29 L-2 裁決只允許 `1311` 作為 holding known-absent，`1523/1716/1757` 保持 open failure（`notes/reviews/2026-08-29-l2-holding-cadence-full-universe-ruling.md:19-49`）。同裁決也列出 39 個未放行 gap 類型並要求 fail-closed（`notes/reviews/2026-08-29-l2-holding-cadence-full-universe-ruling.md:127-160`）。最新 report 仍有 `unclassified=39` 且 `ok=false`（`runs/holding_cadence_audit/20260829T032957Z/report.json:73-85`），violations 明細從 `1213` 等 `unclassified_gap` 開始列出（`runs/holding_cadence_audit/20260829T032957Z/report.json:659177-659210`），尾端仍有更多 unclassified gap（`runs/holding_cadence_audit/20260829T032957Z/report.json:659391-659505`）。

**Why it matters:** 若在 `coverage_gate.py` 另外新增 `HOLDING_CADENCE_EXEMPT` 之類 gate-only 表，會重演選項 B 的問題：coverage gate 通過但 `big_holder_pct` 特徵本身仍是 policy-induced NaN，模型訓練與 gate 語義脫節。更嚴重的是，這會繞過 L-2 對 `1523/1716/1757` 與 39 個 unclassified gap 的 fail-closed 裁決。

**Requested change:** coverage gate 層只承認已具 source-side absence 證據的 denominator exclusion；目前 holding 只允許 `1311`。`1523/1716/1757` 缺 feather 以及 39 個 unclassified gap 應透過 enriched panel 的 NaN 反映為 `missing_bars_in_span > 0`，使該 row fail；full-universe T1 的 `coverage.ok` 應維持 false，直到補足外部/source-level 證據並取得新 ruling。

## 選項裁定

### A — 採用

採用，但加上三個約束：

1. cadence-aware join 只能使用 `holding_cadence.classify_gap(symbol, prev, next)` 的分類結果，不可另造平行分類邏輯。
2. `monthly_normal` 使用月頻 policy，`weekly_normal` 使用週頻 policy，`holiday_whitelisted` / `outage_whitelisted` 使用該 exact pair 記錄的實際 tolerance；`unclassified` 使用現行 14D。
3. raw release-row NaN 必須仍是資料缺；不得因所在 gap 被分類為正常 cadence 就 forward/backward fill 成非 NaN。

### B — 不採用

不動 join、只在 coverage gate 做 exemption，會讓 gate 與實際模型特徵分裂。T1 規格的 daily continuous gate 是要回答「span 內代表欄是否可用」（`notes/t1-readiness-spec.md:10-15`），而現行實算確實看 enriched panel 的欄位 NaN（`invest_ml/train/t1_smoke.py:346-389`）。若 feature 仍大量 NaN，coverage 不應宣稱 ready。

### C — 不採用

維持現狀會把已裁決的月頻 cadence 與 exact-pair outage cluster 永久當成缺列；這和 L-2 最新分類結果不一致。T1 應繼續 fail 在未解釋缺口上，而不是 fail 在已解釋的 source cadence 上。

## Implementation constraints for Supervisor / Developer

- 只能改動 holding alignment 與必要文件/測試；不得重新裁定 L-2 whitelist 內容。
- `coverage_gate.py` 的 `DAILY_IN_SPAN_MISSING_LIMITS["holding"]["max_missing_bars_in_span"]` 維持 0。
- 不新增 general gate-level exception table；若需要 denominator exclusion，只能沿用 `HOLDING_KNOWN_ABSENT` 的 source-side absence 證據門檻，目前只含 `1311`。
- 實作後需能觀測：已分類 cadence gap 不再製造 holding in-span missing；`unclassified_gap` 與缺 feather 仍產生 in-span missing 並讓 coverage fail；raw release-row NaN 仍 fail。

## Residual risks

- 若 `align_by_date()` 不支援 per-gap tolerance，Developer 需要以可測試的 helper 先把 holding release rows 展開/遮罩到 daily axis，再接回現有 panel；但語義不得改成 gate-only exemption。
- full-universe T1 預期不會因本裁決直接全綠，因為 `1523/1716/1757` 與 39 個 `unclassified_gap` 仍是已裁決 open failure。
- 未來若要重開 21D 或 `1523/1716/1757`，需 TDCC/FinMind 文件、原始來源紀錄、或等價 source-level 證據；單靠 gap_days 分布不足以放行。
