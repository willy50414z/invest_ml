# L-2 holding cadence full-universe 裁決（2026-08-29，codex plan_reviewer）

問題背景與 H3 原裁決見 `notes/l2-holding覆蓋缺口查因.md` 與
`notes/reviews/2026-08-28-l2-holding-cadence-ruling.md`。本檔只裁定 T1 coverage
gate / holding as-of tolerance 如何處理已文件化、已查證的 TDCC holding disclosure
gap；未被本檔明確列入者維持 fail-closed。

## 裁決摘要

- **Ruling 1：採 M2。** 只把 `1311` 列為 holding known-absent，排除於 T1 holding
  hard gate denominator；`1523/1716/1757` 不排除，繼續是 gate failure，待外部或資料源
  層級證據補足。
- **Ruling 2：採 G1 的嚴格版。** 不排除 22 檔 symbol，不把週頻 tolerance 從 14D 放寬到
  17D/21D，也不開一般 gate-level exception table。只允許新增「symbol-scoped exact
  release-pair whitelist」處理大型、跨 symbol 共同恢復日的 upstream outage cluster。
  32 筆 <=28D gap、`1538` 的 59D 月頻 gap、以及沒有 cluster 證據的單檔大型 gap 繼續
  fail-closed。

## Ruling 1：缺 holding feather 的 4 檔

### 採 M2：只排除 `1311`

`BROKER_KNOWN_ABSENT` 的 precedent 是「已確認 frozen-universe 成員在可交易期間與資料源起點
沒有可達交集，或另有明確來源側 absence 證據；因此不是 materialize gap」。這個 precedent 的
註解也明示，symbol 進入 exemption set 前必須先核對價格歷史與資料源起點，確認不是一般逃生門
（`invest_ml/train/coverage_gate.py:263-278`）。

`1311` 符合這個形狀：`finmind.holding_shares_per` 全庫 floor 是 `2010-01-29`
（`notes/l2-holding覆蓋缺口查因.md:108-109`），而 `1311` price 最後一筆是
`2008-04-10`，完全早於 source floor，DB holding rows 為 0（同檔
`notes/l2-holding覆蓋缺口查因.md:111-114`）。audit 也將 `1311` 報為
`missing_holding_feather`（`runs/holding_cadence_audit/20260828T145613Z/report.json:659261-659264`）。
因此 `1311` 可新增到 holding-side known-absent denominator exclusion。

`1523/1716/1757` 不符合相同證據門檻。三者都有 source floor 之後的理論交集窗：`1523`
約 7 個月、`1716` 約 11 個月、`1757` 約 6 年，且 `1757` 的 market 是 `REG` 而不是其餘三檔的
`TSE`（`notes/l2-holding覆蓋缺口查因.md:111-121`）。audit 只證明它們缺 feather：
`1523`、`1716`、`1757` 分別見
`runs/holding_cadence_audit/20260828T145613Z/report.json:659362-659365`、
`runs/holding_cadence_audit/20260828T145613Z/report.json:659455-659458`、
`runs/holding_cadence_audit/20260828T145613Z/report.json:659484-659487`；這還不足以證明 FinMind/TDCC 從未應該揭露，或 REG
market 發行人可免除該 disclosure。

**執行要求：**

- 新增 holding known-absent 時只能先包含 `1311`。
- `1523/1716/1757` 保持 open failure；若未來要排除，需補上 FinMind/TDCC 文件、原始來源查詢、
  或等價證據，證明 source-side absence 而非 ingestion/materialize gap。

## Ruling 2：48 個 unclassified gaps

### 不採 G2

排除全部 22 個 affected symbols 過寬。這 22 檔中有些只有 15D、16D、17D、21D、28D 的小型
gap，直接整檔退出 T1 holding requirement 會把已知小 gap 和未知大 gap 都吞掉，弱於 H3 的
fail-closed 原則。H3 原裁決已明確要求 gate 維持 `missing_bars_in_span == 0`，不開寬泛例外
（`notes/reviews/2026-08-28-l2-holding-cadence-ruling.md:13-20`）。

### 不採 G3

全宇宙 audit 的確讓 21D 看起來不是隨機雜訊：48 個 unclassified gaps 中，32 筆 <=28D，
其中 17 筆剛好 21D（`notes/l2-holding覆蓋缺口查因.md:123-130`）。但這只能證明「可能存在
小型 recurring delay pattern」，還不能證明它是安全的 disclosure cadence policy。

H3 已否決一般性把週頻 tolerance 放寬到 17D/21D，理由是沒有把握不會吞掉真正多週缺列
（`notes/reviews/2026-08-28-l2-holding-cadence-ruling.md:16-20`；
`notes/l2-holding覆蓋缺口查因.md:144-148`）。本輪新增證據仍未提供 TDCC/FinMind 文件或
source-level metadata 來區分「正常三週 cadence」與「漏了一到兩週的資料」。因此 14D weekly
tolerance 不得一般放寬。

若未來要重開 G3，至少需要下列證據之一：

- TDCC/FinMind 文件或原始來源紀錄證明特定市場、期間、或 issuer group 的正式 disclosure cadence
  可以是三週。
- audit 能以 issuer/window metadata 分類 21D gap，而不是單靠 gap_days；且能證明該分類不會把
  連續漏列、停牌、下市前後、或資料源轉檔中斷吞掉。
- 測試覆蓋「21D 正常 cadence」與「21D 資料缺列」的可觀測差異，並保留 raw release-row NaN
  仍 fail 的語義。

### 採 G1 的嚴格版：只白名單大型、跨 symbol cluster 的 exact pairs

report 的 H3 policy digest 仍是 `2015-05-08` cutover、月頻 40D、週頻 14D、只白名單
`2016-02-03 -> 2016-02-19`（`runs/holding_cadence_audit/20260828T145613Z/report.json:2-13`）。
在此 policy 下，300 檔 full-universe audit `ok=false`，classification counts 有
`unclassified=48`（`runs/holding_cadence_audit/20260828T145613Z/report.json:15-23`），
底部 violations 列出 48 個 `unclassified_gap` 加 4 個 `missing_holding_feather`
（`runs/holding_cadence_audit/20260828T145613Z/report.json:659204-659609`）。

大型 gap 中有兩個可負責任裁定為 upstream outage cluster 的共同恢復日：

1. **恢復日 `2019-03-29` cluster**
   - `1469`: `2018-07-13 -> 2019-03-29`, 259D
     (`runs/holding_cadence_audit/20260828T145613Z/report.json:659347-659352`)
   - `1613`: `2017-04-07 -> 2019-03-29`, 721D
     (`runs/holding_cadence_audit/20260828T145613Z/report.json:659431-659437`)
   - `1729`: `2017-05-19 -> 2019-03-29`, 679D
     (`runs/holding_cadence_audit/20260828T145613Z/report.json:659460-659466`)
   - `2025`: `2018-09-14 -> 2019-03-29`, 196D
     (`runs/holding_cadence_audit/20260828T145613Z/report.json:659593-659599`)

2. **恢復日 `2020-05-08` cluster**
   - `1107`: `2019-04-03 -> 2020-05-08`, 401D
     (`runs/holding_cadence_audit/20260828T145613Z/report.json:659205-659211`)
   - `1469`: `2019-04-03 -> 2020-05-08`, 401D
     (`runs/holding_cadence_audit/20260828T145613Z/report.json:659355-659360`)
   - `1606`: `2019-03-29 -> 2020-05-08`, 406D
     (`runs/holding_cadence_audit/20260828T145613Z/report.json:659423-659429`)
   - `1613`: `2019-04-03 -> 2020-05-08`, 401D
     (`runs/holding_cadence_audit/20260828T145613Z/report.json:659439-659445`)
   - `1729`: `2019-04-03 -> 2020-05-08`, 401D
     (`runs/holding_cadence_audit/20260828T145613Z/report.json:659468-659474`)

這些 entries 的證據不是「gap 很長所以放行」，而是「多檔在同一日期恢復揭露，且同一組 symbol
跨越 `2019-03-29` 與 `2020-05-08` 呈現連續 cluster」。查因筆記也記錄多檔在相同曆日中斷、
相同曆日恢復的形狀不像個別公司延遲，而像 upstream 對一批中小型/非主流股票的系統性揭露中斷
（`notes/l2-holding覆蓋缺口查因.md:131-142`）。

**執行要求：**

- whitelist 必須是 exact release-pair，且建議 symbol-scoped；也就是只允許上列
  `(symbol, prev_release, next_release)` triples 通過 audit。
- 若現有實作暫時只能支援 global exact pair，director 應先擴充為 symbol-scoped 或等價的
  evidence-scoped 結構，再加入這批 entries；不要把它降級成所有 symbol 的一般日期對通行證。
- 不要新增 general gate-level exception table；classification 應仍在 holding cadence audit / enrich
  policy 語義內解釋。

### 繼續 fail-closed 的 gaps

以下類型不在本次白名單內：

- 全部 32 筆 <=28D gap，包含 17 筆剛好 21D。它們支持「需要後續查證」但不足以推翻 H3 對
  17D/21D tolerance widening 的否決（`notes/l2-holding覆蓋缺口查因.md:123-130`）。
- `1538` 的 `2014-09-30 -> 2014-11-28`, 59D。這是唯一 `prev_release < 2015-05-08`
  且超過 40D 月頻 tolerance 的 unclassified gap（`notes/l2-holding覆蓋缺口查因.md:125-127`；
  `runs/holding_cadence_audit/20260828T145613Z/report.json:659367-659373`）。
- `2025` 的 `2016-02-03 -> 2016-03-18`, 44D。它與既有 2016 春節白名單
  `2016-02-03 -> 2016-02-19` 不同，不能被春節白名單外推
  (`runs/holding_cadence_audit/20260828T145613Z/report.json:2-13`,
  `runs/holding_cadence_audit/20260828T145613Z/report.json:659577-659583`)。
- `1213`, `1342`, `1603`, `1785`, `2025` 的其他單檔或僅共享單側日期的大型 gaps，例如
  `1213 2019-06-06 -> 2019-09-27`、`1342 2020-05-08 -> 2020-11-13`、
  `1603 2019-06-06 -> 2019-08-23`、`1785 2016-05-20 -> 2017-01-06`、
  `2025 2016-05-06 -> 2016-08-19`
  (`runs/holding_cadence_audit/20260828T145613Z/report.json:659213-659219`,
  `runs/holding_cadence_audit/20260828T145613Z/report.json:659315-659320`,
  `runs/holding_cadence_audit/20260828T145613Z/report.json:659415-659421`,
  `runs/holding_cadence_audit/20260828T145613Z/report.json:659505-659519`,
  `runs/holding_cadence_audit/20260828T145613Z/report.json:659585-659591`)。

## 對 implementation / DoD 的約束

- T1 holding gate 仍必須 fail on any in-span NaN that is not produced by an explicitly
  approved cadence policy.
- raw `big_holder_pct` release-row NaN 仍是資料缺，不得被任何 whitelist 或 tolerance 吞掉；這是
  H3 policy digest 的既有語義（`runs/holding_cadence_audit/20260828T145613Z/report.json:2-6`）
  與 audit 實作的獨立 violation path
  (`invest_ml/train/holding_cadence.py:141-164`)。
- full-universe cadence audit 必須在新增 `1311` exclusion 與上述 symbol-scoped exact-pair
  whitelist 後重跑。預期仍會因 `1523/1716/1757` 與未裁定 gaps 失敗；若 implementation 想讓
  audit 轉綠，必須先取得本檔未裁定項目的新增證據與新 ruling。
