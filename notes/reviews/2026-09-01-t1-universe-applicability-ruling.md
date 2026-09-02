# T1 readiness 被「宇宙不是 PIT」擋下——裁決紀錄

- 日期：2026-09-01
- 顧問：常駐 codex（`cao-invest-ml-director-20260901d`，8m10s，`gpt-5.6-sol high`）
- 觸發：T1 第一次正式全宇宙 run（`runs/t1_full/20260901T065327Z/report.json`）
- **director 已逐條回檔案／回資料獨立驗證，數字全部吻合**（見下方〈驗證〉）

## 背景事實

T1 跑完 exit 0，但 `all_ok=false`、`readiness_outcome=None`、`ledger_intent.will_record=false`
（**沒有寫帳本**）。

通過：`leakage`（3/3，含兩條 critical）、`nan`、`training`（LGBM，train 296,507 列／
select 49,608 列／2,282 進場點）、`broker_hard_gate` 274/274。

未通過：`coverage`（186 violations／71 檔）、`boundary_warmup`（全部 30 個特徵）、
`holding_cadence_residual_audit`（39 筆未分類斷點）。

根因線索：`universe/tw_long_tb_v1.json` 的 `selection` 自述為
`sorted(intersection(sources), no ETF)[:size]`、`created_at=2026-08-29`——
**成員資格是用「今天有沒有檔案」決定的**，卻拿去評估 2014–2022。

## 裁決（五題）

### Q1 具結表可不可接受 → **有條件接受；照原描述做會變成洗白**

必須改名為 **temporal applicability manifest**，而不是「PIT 不合格表」。
它只能證明「某成員對指定時窗是否適用」，**不能**把 2026 年選出的固定宇宙變成 PIT universe，
也**不能**補回被那 14 檔擠掉的同期股票。

判準六條：① 機械候選＝凍結成員的可交易期間與 readiness/train/select 窗是否有交集；
② 封閉分類 `pre_window_delisted`／`post_window_listed`／`listed_during_select`／
`tradable_overlap`／`unverifiable`；③ **最終分類須依可證明的上市／終止上市事實——
同一份 price feather 只能產生候選與旁證，不能單獨證明「沒 bar 就是未上市」**；
④ 除非有獨立、hash-bound 的來源完整性稽核能證明 first/last bar 等同上市／下市日，
否則一律 `unverifiable` 維持紅燈；⑤ artifact 至少鎖 `members_sha256`、三個窗、
source snapshot digest、候選 exact-set digest、每筆 symbol/分類/上市下市日/證據
locator+hash、雙向 exact-set；⑥ **用了這張表，結果只能是 `qualified_pass`，不能變 `clean_pass`**。

**循環論證的風險點**（顧問自評最大風險，director 同意）：專案先前已明載
「下市日＝最後一根日線」是**操作定義**、不是獨立 listing master
（`notes/q6-下市股terminal-outcome.md`），所以把同一份 feather 同時當候選與最終證據會成環。

> **這一條顧問明說要人決定**：若找不到交易所／來源端的 listing evidence，
> 是否接受「經完整性稽核後的 first/last bar」作為等價證據，是產品層級的證據標準決定。
> 顧問建議：沒有獨立證據或 source-completeness attestation 就**不接受**，維持 `unverifiable`。

### Q2 1293/1343 與那 14 檔 → **不能同處置；時變母體是正解，且不破壞裁判**

- 14 檔：若有權威證據證明與整個 readiness 窗零交集 → `non_applicable_no_tradable_overlap`。
- 1293／1343：**只能在上市後先標 `not_yet_warmed_up`，滿足 warmup 後才 eligible**；
  不得整檔排除，也不得要求它們在還沒上市時就具備 select-start warmup。

**boundary gate 是聚合粒度過粗**，不是 30 個特徵各自壞掉：`t1_smoke.py:307-310` 對每個
feature 取「所有 loaded symbol 的 bars-before-select **最小值**」，任何一檔為 0 就讓 30 個
特徵全滅。

裁判端無破壞性：`adjudicate_signal.py:316,344` 逐檔切裁決窗、用該檔實際存在的 bars 建 null pool，
所以「上市前沒有 bar」自然不會進 null。**但 R1b 的 rolling top-K 不同**：
`adjudicate_signal.py:241` 與 `statistics.py:31` 目前沒有 null-side eligibility mask，
observed 可由 entry mask 限制、null 仍從全部 bars 建池。R1b 未來必須做到 observed 與 null
共用同一組 `(symbol, entry_date)` eligibility；離開 top-K 原則上只禁新進場、不強制出場；
不得直接刪除不合格日期後再算 forward return（會跨 membership gap 錯接 bars）。

### Q3 是否強制現在做 R1b → **不強制**

R1b 維持平行研究線，T1/T2 可先用 (b) 走完；**但不建議在 legacy universe 上先花新的 T3
hold-out verdict**。新發現指出的是「legacy universe 對時窗的 applicability 契約不完整」，
**不是** train/select 與 hold-out 混用，**也不是** T1 偷看 hold-out
（報告仍明列 `holdout_look=false`）。

日後 R1b 完成，今天這條線仍有三種價值：pipeline/readiness 與資料契約基準、
frozen-v1 上的 model-selection 結果、與 PIT liquidity universe 的 robustness 對照。
但結論只能寫成 **conditional on `tw_long_tb_v1`**；R1b 若不重現，正確解讀是
「edge 對 universe design 敏感」，不是今天結果沒價值。

### Q4 其餘 violation 是否同範圍 → **只有 88/186 同源，98 筆獨立**

| | 筆數 |
|---|---|
| 屬那 14 檔（Q1 同源） | **88**（price 14／chip 14／lending 14／holding 14／broker 4／財報 14＋14） |
| 其餘獨立 | **98**（holding 30／lending 18／財報 24＋24／chip 2） |

- `pit_listing_age_unknown` 28 筆 ＝ 14 檔 × 兩個財報 source，屬 Q1 衍生
  （coverage 本來就由 price first date 推 listing age，`coverage_gate.py:238`）。
- `pit_zero_events_after_listing_age_floor` 48 筆 ＝ **24 檔** × 兩個財報 source，
  **與那 14 檔交集為 0**，是獨立的財報 coverage 問題（`coverage_gate.py:270`）。
- **1293／1343 出現在 holding remainder**，應改成只評估上市後適用區間，
  不能當 source-known-absent。
- 39 筆 holding cadence gap 是**另一個維度**（有 holding 序列時其揭露 cadence 能否解釋），
  不是「當時是否上市」。例：`1213` 的 113 天 gap（2019-06-06 → 2019-09-27）落在 train 段內。

`t1_residual_readiness.py:271` 的 qualified-pass 只接受「唯一失敗 gate 是 coverage」且
「violation source 完全等於 `{"holding"}`」，所以現在 boundary＋財報＋lending＋chip 都紅時，
holding manifest 依法不能替它們背書——報告回 `non_coverage_gate_failed` 是**正確行為**。

> **連帶發現：`docs/07` 的 L-3 已被這次正式 run 推翻。** 它寫著
> 「lending 已收斂；不再阻塞 qualified_pass」「目前 T1 coverage 的未解阻塞只剩 L-2 holding」，
> 但本次有 **18 筆非-OOW lending violation**。處置時必須同步更正。

### Q5 fail-closed 要怎麼改 → **兩處都不要改；director 的讀法正確**

`t1_full.py:97-117` 拒絕 `ALLOW_MISSING`、`:379-380` 的 `require_complete(allow_missing=())`
**都維持原樣**。`frames.py:133` 已明寫 `out_of_window` 永遠視為已交代，
所以那 14 檔在 **load 這關本來就通過**（`loaded=286 + out_of_window=14 + missing=0 = 300`）；
真正的攔截發生在後續對全 300 成員建 windowed manifest 並跑 coverage table
（`t1_full.py:393`、`coverage_gate.py:158`）。

採 (b) 要新增的是**獨立、固定路徑的 applicability 消費層**，不是打開既有 missing 逃生門：
① 保留 300/300 load accounting；② 驗 schema／payload hash／membership digest／windows／
source snapshot／雙向 exact-set；③ 零 tradable overlap 者在 source coverage 標
`applicable=false`，**不是** `missing_allowed=true`；④ late-listed 者只縮短該 symbol 的
有效 coverage denominator，不得整檔免驗；⑤ boundary gate 改驗
「select-start 已存在者是否完成 warmup」＋「select 中途上市者在 warmup 完成前不得 score／entry」；
⑥ 任何未知分類／artifact 漂移／多漏一筆，仍令 `readiness_outcome=None`；
⑦ 依賴這張表時必須留下 `qualified_pass` 與 manifest id/hash，
**不能把 universe design caveat 消失成 `clean_pass`**。

最大風險（顧問自評）：把 applicability 表接到 `allow_missing`、或在 coverage 中直接刪 rows，
最後讓報告錯誤顯示 clean。

## 驗證（director 獨立執行）

| 主張 | 結果 |
|---|---|
| `t1_smoke.py:307-310` 對 symbol 取 min → 一檔為 0 全滅 | ✅ 屬實 |
| `t1_residual_readiness.py:271` `failed_tables != ["coverage"]` 即拒 | ✅ 屬實 |
| 88／98 拆分 | ✅ 逐位吻合 |
| `pit_zero_events` 48 筆／24 檔／與 14 檔交集 **0** | ✅ 屬實 |
| `pit_listing_age_unknown` 28 筆／14 檔／交集 14 | ✅ 屬實 |
| 非-OOW lending violation ＝ 18 | ✅ 屬實（總 32 − 14） |
| 1293／1343 落在 holding | ✅ 屬實 |
| `docs/07` L-3 與本次 run 矛盾 | ✅ 屬實 |

## 使用者裁示（2026-09-01）：**不接受，維持 `unverifiable`**

問題是：找不到交易所／來源端 listing evidence 時，要不要接受
「經完整性稽核後的 first/last bar」當等價證據？

**裁示：不接受。** 理由與顧問、director 的建議一致——否則具結表最後仍只引用同一批 feather，
會把「資料缺漏」誤判成「當時未上市」，也就是把倖存者偏誤包裝得比較好看。

### 這條裁示的直接後果（director 於裁示後查證）

route (b) 需要**獨立的上市／下市證據**才能把那 14 檔判成
`non_applicable_no_tradable_overlap`。查證結果：

| 來源 | 有沒有上市／下市日期 |
|---|---|
| `data/tw_stock/1d/industry/categories.feather` | ✘ 只有產業分類階層（`category_id`／`parent_id`／`root_id`），無時間欄 |
| `data/tw_stock/1d/industry/membership.feather` | ✘ 只有 `symbol`→`category_id` 對應，無時間欄 |
| `scripts/finmind_download.py` 已宣告的 15 個 dataset | ✘ **不含 `TaiwanStockInfo`**（A/B/C 三層皆無） |
| `scripts/sync_symbol_registry.py` | ✘ 它的 `first_date`／`last_date` 正是掃 feather 得來，**同一個循環來源** |

**所以那 14 檔目前無法具結成 clean，依裁示維持 `unverifiable`。**
要解除，需要取得獨立的 listing master（FinMind `TaiwanStockInfo`／交易所公告／等價外部文件），
且**下市股是否涵蓋需先驗證**——`TaiwanStockInfo` 一般只列現存上市標的，
而那 5 檔（`1107`／`1311`／`1523`／`1573`／`2056`）正是早已下市者。**這是資料採購決定，屬使用者。**

### 但 T1 的其他阻塞不受這條裁示影響

拆開來看，T1 現在要過需要四件事，只有第 4 件被這條裁示擋住：

| | 內容 | 需要新資料嗎 |
|---|---|---|
| **A** | boundary gate 聚合粒度（`t1_smoke.py:307-310` 對 symbol 取 min）＋ `not_yet_warmed_up` 語義 | **不需要**。1293/1343 的處置是「上市後、warmup 後才評分」，方向保守（不排除、只延後），可從 panel 自行推導 |
| **B** | 98 筆獨立 coverage violation（財報 48／holding 30／lending 18／chip 2） | 部分是語義、部分可能缺料，**要先查因** |
| **C** | 39 筆 holding cadence gap | 已於 L-2 裁定 open failure，需外部證據 |
| **D** | 14 檔 applicability | **是**——被本裁示擋住，需獨立 listing master |

也就是說：**A 可自行推進，B 要查因，C/D 卡外部資料。**
