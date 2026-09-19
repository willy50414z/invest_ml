## Context

`reopen-mvp-pit-financials` 已完成程式、測試與 pre-run checkpoint，但唯一一次 `invest_ml.t1_full/v1` canonical run 在 outcome-blind 前置階段 fail closed。報告固定於 `runs/t1_full/20260909T094803Z/report.json`，`holdout_look=false`、`booked=false`、trial ledger 未改變，因此沒有燒掉 trial 28 或財報 screen outcome；但依該 change 的預註冊，v1 不得修後重跑。

失敗不是單一類型：14 檔在整個 readiness window 無 panel row，造成 88 筆衍生 unknown；其餘 98 筆為財報 48、holding 30、lending 18、chip 2。30/30 boundary failure 則來自 `boundary_warmup_table()` 對所有 loaded symbol 取 `bars_before_select` 最小值，一檔為 0 就使所有 feature 失敗。2026-09-01 裁示原禁止以 price first/last bar 自證上市／下市；2026-09-02 的較新使用者裁示已明確推翻該條，允許僅對盤點完成的 7 筆上市／10 筆下市 exact set 以 `price_breakpoint` 匯入 DB 作為事實，但必須保留 provenance、旁證與證據強度。這類 applicability 仍只能導出 qualified pass，且不得外推到集合外標的。

同一 canonical run、ledger backup 與文件變動也讓 T3 audit inventory 過期。阻塞 artifact 當時記 28 筆；在目前 HEAD 重新輸出並依 classification key 去重後，實際 baseline 是 31 筆：15 筆 backup report-window、1 筆 T1 report、11 筆文件行號 relocation、4 筆 spanning file hash drift。此外 T1 report 尚有 4 個 shape-first paths 不在人工分類候選數內。此 change 必須解釋差異，不能以補造分類列迎合舊數字。

## Goals / Non-Goals

**Goals:**

- 用獨立生命週期與來源證據建立 frozen 300 在既定時窗內的 applicability contract。
- 逐筆解剖 186 筆 coverage violation；只修可證明的語義或資料缺口，未知繼續 fail closed。
- 以逐列 eligibility 取代全 universe 最小 warm-up，並防止尚未暖身的 row 被 score 或 entry。
- 封閉目前 audit 的 candidate exact set 與 4 個新 shape-first paths，同時保留 legacy T3 `unverifiable`。
- 建立全新、一次性的 prospective T1-v2；通過後讓既有財報 change 從 7.4/8.1 繼續。

**Non-Goals:**

- 不修改、覆蓋或重跑 `invest_ml.t1_full/v1` 與 20260909Z artifact。
- 不把 frozen 300 改成新的 PIT universe，不補回被 legacy membership 排除的同期股票，也不宣稱移除 survivor bias。
- 不新增模型特徵、模型變體、績效 gate 或 whitelist；不讀 2022–2023 outcome、不 fit 財報模型、不花 trial 28。
- 不修復 H-1 的 legacy T3 六面 certification；分類維護不得產生 clean verdict。
- 不以重抓全資料庫取代 exact-set 查因，也不把 credential 或秘密寫進 repo。

## Decisions

### 1. v1 是不可變失敗證據，修復只進 v2

保留 v1 schema、run root、報告、backup 與 blocking artifact。所有行為變更落在 `invest_ml.t1_full/v2` 與獨立 run root；v2 provenance 必須反向引用 v1 report path/hash、blocking artifact path/hash、修復 change 與 code commit。這避免將事後知道的 failure 偷渡回原預註冊。

不採「修好 v1 後再跑一次」：那會違反 7.3 的一次性停止條款，也讓兩份同 schema canonical report 無法區分事前與事後規則。

### 2. applicability 分成生命週期與來源兩層

新的 manifest 固定記錄 frozen universe identity、readiness/train/select windows、source snapshot digest 與每筆 evidence locator/hash。每個 symbol 先用獨立 listing master 分為：

- `pre_window_delisted`
- `post_window_listed`
- `listed_during_window`
- `tradable_overlap`
- `unverifiable`

listing lifecycle evidence 依下列封閉優先序消費：

1. `exchange_listing_master`：交易所名冊的行政事實。
2. `price_breakpoint`：僅限 `notes/listing_master/爭議標的盤點.md` 依 2026-09-02 裁示固定的上市 7 筆／下市 10 筆 exact set；必須保留 price/chip/revenue 旁證、差異與 source digest。

集合外的 price feather 只能產生候選與一致性旁證，不得成為 listing/delisting 的唯一證據。再按 source 記：

- `applicable`
- `source_not_started`
- `zero_activity_attested`
- `missing_or_incomplete`
- `unverifiable`

有效 coverage interval 是 evaluation window、獨立生命週期與可證明 source-availability interval 的交集。`no_tradable_overlap` 與 `source_not_started` 只能縮小該 symbol/source 的 denominator；不能從 frozen 300 accounting 消失。任一 classification 不完整、hash 漂移或 exact-set 不相等，manifest 為 NO-GO。

不採任意 first/last observed bar 作最終證據；只消費 2026-09-02 已裁示、已逐檔盤點的 17 筆封閉集合。Apply 先 outcome-blind 驗證 repo 既有四份交易所來源、`price_breakpoint` 旁證與 DB snapshot；只有既有證據仍缺所需 symbols 才查已核准公開來源。若仍無法覆蓋，就寫 blocker並停止，不臨時降低證據標準。

### 3. 186 筆 violation 必須逐筆守恆對帳

建立 remediation ledger，以原 v1 的 `(symbol, source, reason)` exact multiset 為輸入。每筆只能進入下列終態之一：

- `non_applicable_with_independent_evidence`
- `window_zero_activity_attested`
- `backfilled_and_reverified`
- `known_holding_residual_exact_match`
- `still_blocking`

輸出前後總數必須守恆，且每個非阻塞 disposition 都要有 source/hash/consumer rule。具體處理如下：

- 14 檔衍生的 88 筆 unknown 只有在 independent lifecycle evidence 完整時才能標非適用。
- 財報 24 檔 × 2 sources 先以生命週期與 source coverage floor 判定，再對有交集者檢查 natural-key、announce date、事件密度與 materialization；不能直接把零事件當零活動。
- lending 18 筆需把「檔案全期缺席」與「檔案存在但 readiness window 零活動」分開，以既有 raw audit 同等級的 window-bound attestation 支持後者。
- chip 2 筆必須由原始來源與 materialized feather 對帳；能安全回補才回補，否則維持 blocker。
- holding 只能沿用現有 residual manifest 的 exact set；不得擴 whitelist。coverage 與 cadence audit 的不同粒度要明確 reconciliation。

### 4. warm-up gate 改驗 eligibility，不驗全 universe 最小值

對每個 feature 建立 per-symbol warm-up budget，並產生 `eligible_from`。在 select 開始前已有資料者，只有累積足夠 source-relative bars 後才可 score；select 中途上市者同樣延後到 warm-up 完成。任何 score/entry row 早於所有 required feature 的 `eligible_from` 都 fail。

報告保留 status counts、late-listed counts、排除 row counts 與 `budget_understated_symbols`，但 `coverage_status_at_select_start=mixed` 本身不是 failure。PIT/native-NaN 欄位仍由既有 feature/missing 契約處理，不因本 change 填值。測試必須證明 1293/1343 類標的不是整檔排除，暖身完成後可進入 eligibility。

不採移除晚上市 symbols 或把 budget 設 0；兩者都會把 readiness 問題隱藏成較小母體。

### 5. audit 維護依候選語義分類，不追求 face 變綠

刷新 run-evidence export 後，以雙向 exact set 產生 classifications：

- backup 15 筆 report-window：`unverifiable/unverifiable`，綁 backup file SHA-256 `a0174a9c…`。byte-identical 不代表它可繼承 ledger producer identity。
- T1 report 1 筆 boolean candidate：`unverifiable/unverifiable`，綁 report SHA-256 `9fad1c00…`；人工分類不能替代 closed producer schema。
- docs/task 11 筆 line relocation：只有 line bytes/hash 與既有理由完全相同時才重新 key 為 clean，舊 locator row 必須被取代，不能並存。
- 4 筆 spanning drift：逐檔重驗沒有同列 selection/load interval 後，才以新 file hash 具結 `no_spanning_interval/clean`。

另對 4 個 shape-first paths 新增最窄 schema：兩筆 `boundary_warmup.rows[].budget_understated_symbols` 為 symbol-list；`manifest.repos` 只將 container 視為 mechanical 並繼續掃 descendants；`residual_gate.allowed_for` 為 closed enum-list。任一型別、未知 enum 或 descendant 異常仍 unresolved。

分類完成後 `reports` 與 `trials` 仍為 `unverifiable`，global clean gate 不變。新的 immutable generation 發布、index/hash/`--check` 全通過後，才在 generation lock 內執行既有 `--gc` 移除非 active 衍生副本，再次 `--check`；不刪原始 run 或研究紀錄。

### 6. T1-v2 分成可重跑 preflight 與一次 canonical publish

v2 提供不發布、不寫 ledger、`holdout_look=false` 的 outcome-blind preflight，用同一 consumer 驗 applicability、coverage exact reconciliation、warm-up eligibility、leakage、training feasibility 與 frozen source fingerprints。Preflight 可在修復期間重跑，但不得形成 readiness outcome。

只有 preflight 達到「除現有 holding exact residual 外全部通過」、git worktree clean、輸入 hash 未漂移時，才執行一次 canonical publish。Canonical run 使用新的 UTC run id、獨立 root 與 ledger backup；其 input fingerprint 必須等於最後一次合格 preflight。任何漂移或未知 failure 都寫 v2 blocker，不自動重跑。

v2 的 `clean_pass` 僅限不使用 applicability exemption 且 coverage 全綠；只要消費 temporal applicability 或 holding residual，最多為 `qualified_pass`。通過後才標記本 change 的 T1 前置完成，接續 `reopen-mvp-pit-financials` 7.4 與 8.1；不在本 change 執行財報 audit 或模型。

### 7. 測試與文件以 mutation-sensitive 驗收

測試需證明下列 guard 任一移除都會失敗：獨立 listing evidence、300 accounting、exact-set 守恆、source interval、row eligibility、v1 no-rerun、v2 input fingerprint、qualified-pass ceiling、audit shape schema 與 legacy-unverifiable 保留。完成後執行 focused tests、research full suite、OpenSpec strict validation、run-index/audit checks、UTF-8/BOM 與 git diff review。

文件同步不只新增新狀態，也要刪除已被 canonical run 推翻的敘述，例如「lending 已完全收斂」與「T1 尚未執行」。未解項仍只留在 `docs/07` 與 README TODO。

## Risks / Trade-offs

- [交易所 listing master 可能不含下市股] → 先對 14 檔做雙向 exact-set coverage；僅允許既有裁示的 17 筆 `price_breakpoint` 封閉集合補足，集合外缺一檔即 NO-GO。
- [source coverage floor 可能被誤用成免驗期] → floor 本身也必須 hash-bound，且只縮小 floor 前的 interval；floor 後有交易交集仍完整驗證。
- [修 warm-up 可能改變可訓練列] → 本 change 只修 readiness eligibility，不讀 strategy outcome；輸出 before/after row counts 與 mutation tests。
- [preflight 綠、canonical 時資料漂移] → canonical 比對 frozen input fingerprint，不同即在 fit/publish 前停止。
- [分類 31 筆後誤以為 T3 可用] → 明訂 reports/trials 仍 unverifiable，測試鎖住 global `ok=false` 與 H-1 不變。
- [GC 刪除衍生 generation] → 僅在新 active generation 完整驗證後於 lock 內 GC；原始 evidence 與 active generation 不刪。

## Migration Plan

1. 固定 v1 report、blocking artifact、ledger 與 backup hashes，生成 186 筆 remediation baseline 與 fresh audit candidate inventory。
2. 實作 applicability schema/validator 與 outcome-blind source feasibility；若 independent evidence 不完整，留下 blocker 後停止，不進 canonical lane。
3. 完成 financial/lending/chip/holding 逐筆 reconciliation 與 coverage consumer；未知 disposition 仍停止。
4. 實作 per-row warm-up eligibility、v2 report schema、preflight/canonical 分流及 mutation-sensitive tests。
5. 實作 31 筆分類 exact-set 與 4 個 shape-first producer rules；發布並驗證新 run-evidence generation，之後按既有契約 GC stale generation。
6. 跑 v2 preflight；只有全部條件符合才建立乾淨 checkpoint、備份 ledger並執行唯一 canonical T1-v2。
7. 同步 docs/notes/task；v2 通過才把 parent change 恢復點設為 7.4/8.1，否則留下單一 machine-readable blocker。

Rollback 不改寫任何已發布 artifact 或 append-only ledger。程式可回退，但 v1/v2 reports、blocking artifacts、source snapshots 與 audit active generation 必須保留；若 canonical v2 已執行，不得藉 rollback 重新取得一次執行機會。

## Open Questions

無。較新的 2026-09-02 使用者裁示已固定「只可對盤點完成的上市 7 筆／下市 10 筆 exact set 使用 `price_breakpoint`」；不得泛化成任意 price feather 自證 listing lifecycle。若 apply 發現必須擴大此封閉集合才能前進，才交 consultant；consultant 不可用時維持 blocker。
