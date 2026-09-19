## Context

`remediate-t1-readiness-evidence` 已把 T1-v1 的 186 筆 coverage violation 凍結成逐筆 remediation ledger，並建立 T1-v2 的 temporal applicability 與 preflight。2026-09-10 的 outcome-blind 結果仍為 NO-GO：remediation 有 61 筆 `still_blocking`，分別是 financial statements 23、financial ratios 23、holding 13、chip 2；applicability 另有 62 筆 `missing_or_incomplete`，包含 remediation 未涵蓋的 `1342/lending`、`1592/broker`，且 holding 的適用性判斷不等同於既有 residual disposition。

財報 exact acquisition set 為 24 檔；套用 lifecycle/source interval 後，每個 financial source 有 23 檔仍適用。現有 repo feather 與 DB 對這 24 檔皆無財報資料。FinMind 探針只能提供部分 statement/balance 數值，沒有現行 PIT 契約所需的 `announce_date`；既有 `invest_lab` TEJ ingest 則已有 `財報發布日 -> announce_date` 與 `(company_id, period_end_date)` schema，但是否能取得涵蓋 exact set 的合法 export 是外部條件。

chip 的 `1585/1814` 已證明 raw DB 與 feather 的自然鍵及 NULL projection 完全一致，因此不是 materialization 漏列。holding 仍牽涉既有 42 筆 residual manifest，以及 applicability 對實際交易交集的更嚴格要求。這些來源必須分流處理，不能用單一「已知缺資料」白名單消除。

本 change 位於 `reopen-mvp-pit-financials` 之前，只負責把既有 T1-v2 關卡帶到可裁決終態。parent change 已固定財報模型、Trial 28 與四個基本策略條件，本 change 不重定義它們。

## Goals / Non-Goals

**Goals:**

- 建立一個 outcome-blind、可重放、hash-bound 的 source-closure pipeline，完整覆蓋 remediation 與 applicability 的兩套 exact set。
- 對每個來源只接受符合其自然鍵、時間語義與來源身份的 positive data 或 negative attestation。
- 在不覆寫任何 legacy artifact 的前提下，重新 materialize 必要資料並產生新的 reconciliation、applicability、remediation 與 preflight generation。
- preflight GO 時執行已授權的唯一一次 frozen 300 T1-v2 canonical run，驗證後把 parent resume point 解鎖到 7.4／8.1。
- preflight 仍 NO-GO 時，自動留下單一、精確、可接續的 blocker，不讀 outcome、不 fit 模型、不花 Trial 28。

**Non-Goals:**

- 不增加模型特徵、模型變體、universe search 或策略 gate。
- 不在本 change 執行財報 feasibility screen、preregistration、Trial 28 或任何 outcome 分析。
- 不擴張 `HOLDING_KNOWN_ABSENT`、holding gap whitelist、broker allowlist，亦不以插值、前後填值或 statutory deadline 製造資料。
- 不覆寫 T1-v1、20260910Z NO-GO artifacts、legacy T3 evidence、trial ledger 或 booked verdict。
- 不修改 sibling `invest_lab` 原始碼；如既有介面不足，先在本 repo 建 adapter／validator，另行提案才可跨 repo 修改。

## Decisions

### 1. 以雙 ledger 而非單一缺口數作為完成條件

實作會先從既有 immutable evidence 重新推導兩份 keyed inventory：

- remediation ledger：186 個 `(symbol, source, reason)` identity，當前 61 筆 unresolved；
- temporal applicability：frozen 300 × required sources 的適用狀態，當前 62 筆 `missing_or_incomplete`。

每次 source closure 後都重新計算兩份 inventory，驗證輸入 hash、總數、無漏列／重列及 closed disposition。完成條件不是「61 變 0」或「檔案存在」，而是 canonical consumer 對兩份 ledger 均無未允許 blocker。

替代方案是把兩份集合 union 成一張人工清單。此法會遺失 `reason`、denominator 與 lifecycle 語義，也容易錯過只在 applicability 出現的 `1342/lending`、`1592/broker`，因此不採用。

### 2. 使用封閉的來源資格階梯

每個 exact missing key 依下列順序處理，前一層不能成立才進下一層：

1. 驗證現有 authoritative raw source 是否已有資料但尚未 materialize；只有 raw identity、欄位與時間語義合格才可補寫 feather。
2. 讀取使用者既有合法存取權所提供的 export／snapshot；財報優先接受與既有 TEJ ingest schema 相容、含原始 `財報發布日` 的資料。
3. 若 licensed export 不可用，只對 exact set 執行官方來源 qualification：保存不可變 raw response、request parameters、取得時間與內容 hash，並證明它能直接形成來源自然鍵與 PIT clock。
4. 仍無合格證據時記 `source_unavailable` 或 `schema_insufficient` blocker 並停止 canonical lane。

不把 API retrieval timestamp、period end、法定申報期限或 FinMind 無公告欄位的 `date` 當 `announce_date`。遇到證據解釋爭議時先交 consultant 唯讀審核；consultant 不可用或無法維持既有標準時維持 fail-closed，不反覆詢問使用者是否降低標準。

替代方案是先寫通用 MOPS scraper。現階段尚未證明官方端點能穩定重建 exact 24 檔的歷史公告時鐘，直接承諾 scraper 會把未知來源能力混入實作範圍，因此只把它保留為有原始證據後的 qualification adapter。

### 3. 原始 snapshot 與 materialized output 分層

source bundle 包含：來源種類與版本、exact query set、自然鍵、PIT／event-time 欄位、raw locator、row count、min/max date、content SHA-256、credential-free request metadata 及 acquisition timestamp。可再散布的公開原始內容採 repo 內 append-only generation；授權 raw 檔留在權限控管的 immutable 外部位置，repo 只保存 locator/hash。secret、token、cookie、連線字串與授權檔不進 repo。

validated rows 先寫到隔離 staging，再以既有 `invest_lab` schema 對帳：財報使用 `(company_id, period_end_date)` 並保留非空 `announce_date`；daily/event sources 使用既有 source-specific natural key。寫入或 materialize 前後都比較 exact projection hash，禁止未在 manifest 的 symbol/source 被連帶改寫。

替代方案是直接 upsert live DB 後再產 evidence。這會失去 before/after 邊界並使回復困難，因此不採用。

### 4. 各來源採獨立 closure 規則

- Financial statements／ratios：兩張表分開守恆；每筆適用期事件必須有來源提供的 `announce_date`，且 materialized feather 與 DB 的 `(company_id, period_end_date, announce_date)` projection 一致。24 檔 acquisition set 與 lifecycle 後 23 檔 applicable set 都需保留。
- Holding：對 14 個 applicability symbol 與 13 個 remediation blocker 分別核對；positive rows 必須符合既有 cadence schema，negative evidence 必須證明該 exact effective interval 的揭露義務／零活動。既有 42 筆 residual manifest 不自動變成 applicability exemption。
- Chip：`1585/1814` 只有取得 authoritative non-null raw values 且能綁定 `(company_id, date)` 才可回補；現有 raw 與 feather 同為 NULL 只證明 materialization 一致，不能證明 coverage 完整。
- Lending：`1342` 必須對其 tradable overlap 建立 window-bound zero-activity attestation或補齊 exact rows；2017 年單筆資料不能外推到 2020-11-24 之後。
- Broker：`1592` 必須對 2021-06-30 至 2021-12-31 的有效交集取得 rows 或 source-side negative attestation；不得擴既有 26 檔 structural absence 清單。

### 5. 產物採 prospective generation，舊證據只作 backlink

新的 source bundle、closure ledger、preflight 與 blocker 使用獨立 UTC generation/run id，並 backlink 到 v1 baseline、20260910Z preflight、frozen universe、source reconciliation 與 remediation hashes。舊檔案禁止 in-place 更新。operational generation 固定寫入不隨 OpenSpec archive 移動的 `evidence/t1_v2_source_closure/`；change 內 evidence 只保留當次歸檔快照。active index 只在完整驗證後原子指向新 generation。

這使 rollback 只需恢復 active index／data root 指標，不需要刪除或改寫 evidence。任何 hash drift、半成品 generation 或 failed materialization 都不得成為 canonical input。

### 6. Preflight 與 canonical 繼續硬分流

執行順序如下：

```text
凍結基線 → 雙 exact-set inventory → source qualification/snapshot
        → staging 驗證 → source-scoped materialization → 雙 ledger 重建
        → outcome-blind T1-v2 preflight
             ├─ NO-GO → 單一 blocker，停止
             └─ GO    → 鎖 fingerprint／備份 ledger
                       → 唯一一次 canonical T1-v2
                       → 驗證 report/provenance → parent handoff
```

canonical mode 必須消費最後一次 GO preflight 的完全相同 code/data/config/universe/source fingerprint，且 worktree 符合既有 clean 規則。失敗後不自動重跑；只能寫 blocker，後續重跑需新的明示授權／change。

### 7. Parent handoff 不越權執行研究

只有 canonical `clean_pass` 或 `qualified_pass`、report/ledger/provenance 驗證完成且 trial count 仍為 27 時，才產生 machine-readable handoff，將 `reopen-mvp-pit-financials` resume point 設為既定的 7.4／8.1。handoff 不會自動執行財報 audit 或 Trial 28，也不改 parent 已固定的四個基本條件：勝率 >40%、淨期望值 >0、淨總報酬率 >20%、最大回撤絕對值 <30%。

## Risks / Trade-offs

- **合格外部來源或授權 export 仍拿不到** → 完成 source qualification 與 exact blocker 後停止；不以較弱欄位替代 `announce_date`。
- **歷史財報存在重編／重述，只留下最新值** → manifest 記錄來源版本與取得時間；若無法證明 announcement-time 可見值，標記 `revision_history_unknown` 並 fail-closed。
- **materialization 連帶改到 300 檔之外或已合格 rows** → 使用 exact-set staging、before/after projection hash 與 source-scoped mutation test，漂移即 rollback 指標並拒絕 publish。
- **61／62 清單隨 source refresh 改變** → 要求原因可解釋的雙向 diff；未在輸入或新證據中出現的增減一律阻塞。
- **既有 holding residual 與 applicability 規則衝突** → 保留兩種語義，只有各自 consumer 明文接受的證據可關閉；不得用 qualified-pass residual 偷渡 applicability。
- **canonical 執行失敗會消耗唯一執行機會** → 在 canonical 前重跑完整 focused/full tests、fingerprint、artifact storage、ledger backup 與 dry preflight；canonical 開始後不自動 retry。
- **本 repo 與 sibling data root 的原子性有限** → raw/staging/evidence 先完整驗證，再切換可回復的 materialized generation；DB transaction 與 active pointer 分開記錄並驗證。

## Migration Plan

1. 凍結本 change 的 baseline manifest與兩套 exact inventory，不接觸 outcome。
2. 實作 source bundle schema、validator、各來源 qualification adapter 與 mutation-sensitive tests。
3. 對 exact set 取得或接收 raw snapshot；若來源不足，發布 blocker 並停止。
4. 在隔離 staging 驗證、materialize，建立 before/after reconciliation 與 rollback pointer。
5. 重跑 T1-v2 applicability、remediation 與 preflight；NO-GO 時只同步 blocker／文件。
6. GO 時完成 canonical 前驗收與 trial ledger 備份，再執行一次 T1-v2 canonical。
7. 驗證 canonical artifacts 並發布 parent handoff；同步 `notes/`、`docs/02`、`docs/05`、`docs/06`、`docs/07`、`docs/README.md` 與 `task.md`。

Rollback 採 generation pointer 回退與 DB transaction rollback；immutable raw snapshot、失敗 blocker 與既有 evidence 保留供稽核，不刪除歷史。

## Open Questions

- exact 24 檔是否能取得涵蓋歷史公告日的既有 TEJ export，屬 apply 時的外部可用性檢查，不是降低契約的選項。
- holding／chip／lending／broker 的官方 negative attestation 是否能逐窗取得，需由 source qualification 以 raw evidence 回答；無法回答即維持 blocker。
