## 1. 固定歷史基線與計數

- [x] 1.1 以程式驗證 v1 canonical report、blocking artifact、trial ledger、事前 backup、frozen universe 與 windowed manifest 的 path/SHA-256；新增測試禁止 v1 run id、schema 或既有 bytes 被覆蓋／重跑。
- [x] 1.2 從 v1 report 產生 186 筆 `(symbol, source, reason)` canonical multiset 與分組摘要，驗證 14 檔衍生 88 筆、其餘 financial 48／holding 30／lending 18／chip 2 完全守恆。
- [x] 1.3 在不改 classifications 的 staging 中刷新 run-evidence export，保存 raw/unique classification keys 與 shape-first inventory；機械解釋舊 blocker 的 28 與 fresh baseline 31 的差異，不補造候選。

## 2. T3 run-evidence freshness 收口

- [x] 2.1 為 backup 15 筆 unique report-window 與 T1 report 1 筆 boolean candidate 建立 exact path/locator/digest/file-hash tests，固定分類只能是 `unverifiable/unverifiable`，且不得繼承 trials producer identity。
- [x] 2.2 對 11 筆 docs/task line relocation 逐筆比對 line bytes/hash/既有 reason，以新 locator 取代 stale rows；測試 stale/new 並存、line bytes 改變或 reason 不符都 fail closed。
- [x] 2.3 對 docs06、docs07、docs/README、task.md 四個 spanning file-hash drift 重跑同列日期語義檢查；只有 `no_spanning_interval` 成立才綁新 file hash，否則維持 unclassified。
- [x] 2.4 為兩筆 `budget_understated_symbols`、`manifest.repos`、`residual_gate.allowed_for` 新增最窄 closed producer schema 與 mutation tests；container descendants 必須繼續掃描，型別/enum/token 變異皆回 unresolved。
- [x] 2.5 發布新的 immutable run-evidence generation 與 active index；驗證 hash、freshness、`reports/trials=unverifiable`、global `ok=false` 後，才在 lock 內執行既有 GC 並再次 `--check`，不得刪原始 run/ledger/backup。

## 3. Temporal applicability 獨立證據

- [x] 3.1 Outcome-blind 盤點現有 DB、feather metadata、repo 既有交易所四份來源與 2026-09-02 已裁示的上市 7 筆／下市 10 筆 `price_breakpoint` exact set，建立 14 檔及財報 24 檔所需 listing/delisting/source-coverage evidence matrix；不得讀 outcome，集合外不得用 price first/last 作最終證據。
- [x] 3.2 先以 read-only reconciliation 驗證既有 DB snapshot；若仍有缺口，才使用既有憑證／公開端點取得 exact missing set 的可重放 snapshot；若仍缺失，攜 exact symbols、來源回應與 hash 找 consultant 判斷證據充分性，且在不能維持既有證據標準時寫 blocker 並停止 canonical lane。
- [x] 3.3 先寫 applicability schema/validator tests，鎖定 frozen 300 accounting、五種 lifecycle status、五種 source status、evaluation/source/lifecycle interval 交集、雙向 exact-set 與 evidence SHA-256。
- [x] 3.4 實作 append-only temporal applicability producer，輸出 source provenance、查詢/檔案 locator、source snapshot digest、候選 exact-set digest 與每檔分類；祕密、token、連線字串不得進 artifact。
- [x] 3.5 實作 fail-closed consumer：無交易交集與 source 尚未開始只能縮小該 symbol/source denominator，不能移除 frozen member；任何 unknown/hash drift/membership drift 均回 NO-GO，且使用 manifest 時 pass ceiling 為 qualified。

## 4. 186 筆 coverage remediation

- [x] 4.1 為 remediation ledger 寫守恆與 closed-disposition tests，要求每筆 v1 violation 恰有一個 evidence-bound 終態，禁止共用 whitelist、漏列、重列或 reason 改寫。
- [x] 4.2 修 financial statements/ratios 48 筆分類：先套 lifecycle/source interval，再驗 natural key、雙 source announce clock、coverage floor、事件密度與 materialization；有適用交集的零事件沒有證據時仍阻塞。
- [x] 4.3 擴充 lending audit 為 window-bound zero-activity attestation，將「全期缺檔」與「檔案存在但 readiness window 零 row」分開；驗證 18 筆非 OOW candidate 的 raw/materialized exact set。
- [x] 4.4 對 chip 2 筆 in-span gap 回原始來源與 feather exact key 對帳；僅在 source 可重放且資料身份同步更新時回補，否則記 `still_blocking`，不得插值或排除 symbol。
- [x] 4.5 將 coverage-table violations 與 holding cadence residual manifest 逐檔 reconciliation；只接受既有 21 symbols/42 residual identity，不擴 `HOLDING_KNOWN_ABSENT` 或 gap whitelist。
- [x] 4.6 接入 applicability/remediation consumer，輸出原始 186 筆、各 disposition、effective denominator 與 unresolved exact set；測試任何非 holding-only unresolved 都令 readiness 前置失敗。

## 5. Eligibility-aware boundary warm-up

- [x] 5.1 先以 fixtures 重現一檔 0 bars 使舊邏輯 30/30 全敗，新增 mutation-sensitive tests：per-symbol/feature `eligible_from`、晚上市、source-relative first valid、mixed status 與提早 score/entry。
- [x] 5.2 重構 `boundary_warmup_table`，不再以全 universe `bars_before_select_min` 作 gate；逐列驗證 required budget 並保留 status counts、late-listed/excluded-row counts、understated symbol/date/差額。
- [x] 5.3 將 eligibility mask 接到 readiness training/score path；證明 select 中途上市者 warm-up 前無 score/entry、完成後可用，且 PIT/native NaN policy、shift 與 purge 不變。
- [x] 5.4 重跑 NaN/leakage/training focused tests與 300-member outcome-blind preflight fixture，確認修 warm-up 沒有縮 universe、填值、讀 outcome 或改模型 identity。

## 6. Prospective T1-v2

- [x] 6.1 先寫 v2 schema與入口 tests，固定新 run root、canonical UTC id、`holdout_look=false`、v1/blocker hash backlink、frozen 300、input fingerprint 與 applicability-used pass ceiling。
- [x] 6.2 實作可重跑 preflight mode：共用 v2 consumer 驗 applicability、coverage reconciliation、warm-up、NaN、leakage、training feasibility 與 source fingerprints，但不發布 run、不寫 ledger、不產 readiness outcome。
- [x] 6.3 實作一次性 canonical mode：只接受最後一次合格 preflight 的相同 fingerprint 與 clean worktree；漂移、既有 run id 或非 holding-only residual 都在 fit/publish/ledger 前停止並寫 blocker。
- [x] 6.4 保留既有 holding exact residual 的 qualified-pass 語義；只有完全不消費 applicability 且所有 coverage gate 真綠才能 clean pass，測試禁止 exemption 被改寫成 coverage clean。
- [x] 6.5 執行 focused tests、完整 research pytest、run-index/audit checks、OpenSpec strict validation、UTF-8/BOM 與 diff review；preflight 為 NO-GO，依設計不建立也不消費 canonical checkpoint。

## 7. 已授權 operational lane

- [x] 7.1 執行 outcome-blind applicability producer、186 筆 remediation 與 v2 preflight；若任一 NO-GO，自動寫單一 machine-readable blocker、同步文件並停止，不執行 canonical、不讀財報 screen outcome、不花 trial 28。
- [ ] 7.2 只有 preflight GO 時，於 repo 內新 canonical 路徑備份 `runs/trials.jsonl`、記錄 SHA-256 與 line count，重驗 worktree/input fingerprint 後執行唯一一次 T1-v2 canonical run。
- [ ] 7.3 驗證 v2 atomic report、provenance、300 accounting、`holdout_look=false`、readiness outcome、ledger intent/append 與 backup；任何意外只寫 blocker，不自動重跑或重解釋。
- [x] 7.4 重驗 `127.0.0.1:9090/minio/health/live`、`127.0.0.1:9091/` 與 venv `minio` import，將 listener 與 uploader dependency 分開記錄；此項不改變 T1-v2 outcome。

## 8. 文件、驗收與 parent handoff

- [x] 8.1 更新 T1/result notes 與 `docs/02`、`docs/05`、`docs/06`，記錄 applicability、coverage/warm-up 修復、v2 preflight/canonical 實際結果及所有 artifact hashes。
- [x] 8.2 更新未解問題唯一權威 `docs/07` 與 `docs/README.md` TODO，移除「T1 尚未執行」「lending 已完全收斂」等已被 v1 推翻的敘述；同步 `task.md`，已解問題不留歷史副本。
- [x] 8.3 若 canonical T1-v2 通過，將 `reopen-mvp-pit-financials` 的 resume point 明確設為 7.4/8.1，保留其原 financial audit/prereg/trial 28 契約；若未通過，parent 仍停在 trial count 27。
- [x] 8.4 最終重跑 research pytest、OpenSpec status/strict validation、run-evidence freshness/GC check、run-index consistency、UTF-8 無 BOM與 git diff review，確認 v1/legacy T3/FDR/booking/outcome 均未被改寫。
