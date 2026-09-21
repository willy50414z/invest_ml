## 1. Trial 30 frozen contract

- [x] 1.1 新增Trial 30常數與closed machine preregistration schema，固定trial id、`29 -> 30`、日期、bundle hashes、feature order、numeric threshold、PIT/universe規則、portfolio policy及四個strict gates。
- [x] 1.2 建立`notes/mvp-runs/`人類可讀預註冊與machine JSON，明載`historical_oot`、pre-run audit `unverifiable`、只跑一次、不得refit及不得宣稱正式T3/FDR/promotion。
- [x] 1.3 實作preregistration self-hash、closed exact-key與程式常數雙向驗證；任何缺欄位、stale hash或identity drift均fail closed。
- [x] 1.4 重用`load_composite_policy()`驗證Trial 29 committed bundle、五個model bytes與candidate seal來源身份，並加入AST／call sentinel證明正式路徑沒有fit API。

## 2. Outcome-blind preflight與PIT母體

- [x] 2.1 實作可重複、無正式ledger副作用的preflight，檢查clean committed worktree、Trial 30尚未開始、資料根、必要來源檔及coverage metadata。
- [x] 2.2 依每個評估年之前一完整年度`price.value`均值排名151–450，與frozen 861-symbol eligibility set交集，產生2024–2026 membership與exclusion evidence；禁止沿用2023名單或補位。
- [x] 2.3 建立來源、PIT、calendar、membership與feature-policy fingerprints；驗證financial announce cutoff不得晚於decision time。
- [x] 2.4 在preflight凍結`evidence/t3-v2-prospective/`完整relative-path／size／SHA-256 manifest，確認沒有既存Trial 30 result package或terminal event。
- [x] 2.5 新增preflight CLI/status輸出，只回非敏感identity、coverage與ready/blocker，不得計算score、trade、return或四個metrics。

## 3. Frozen OOT score production

- [x] 3.1 建立`2024-04-01～2026-07-27`固定panel與所需warm-up，沿用16欄feature順序、native financial NaN與PIT enrich語義，不載入label作為模型輸入。
- [x] 3.2 用五個frozen model作算術平均並套原始threshold `0.4984018225671295`；正式程式不得fit、重算quantile或改ensemble member。
- [x] 3.3 套用next-tradeable-bar entry、年度membership及完整20-session follow-up，輸出scored／threshold-pass／shifted／full-followup／in-tier funnel；右界不足follow-up必須排除。
- [x] 3.4 產生closed offered-score payload與candidate/source/PIT/universe/calendar hashes，禁止realised return或事後績效篩選欄位。
- [x] 3.5 對zero signal、empty membership、source/PIT gap、feature order drift與nonfinite score定義明確fail-closed reason，不得fallback或開第二窗。

## 4. Portfolio evaluation與唯一四門檻

- [x] 4.1 重用Trial 29 deterministic simulator，固定long、10 slots、0.5% round-trip fee、5% stop、10% take-profit及20-session horizon，輸出完整trade ledger與daily equity。
- [x] 4.2 從未四捨五入raw values計算win rate、expectancy、net total return與max drawdown magnitude，嚴格套用`>40%`、`>0`、`>20%`、`<30%`。
- [x] 4.3 產生逐年trade／return、CAGR、1%壓力成本、fill ratio及rank diagnostics並固定`cannot_change_decision=true`；不得新增最低交易數或其他gate。
- [x] 4.4 明確禁止null replay、p-value、online-FDR、registry reservation及`book_external_portfolio`呼叫，PASS/FAIL只由四個basic gates決定。

## 5. Exactly-once ledger與immutable package

- [x] 5.1 新增Trial 30 single-writer lock與append-only hash chain，合法轉移只允許`preregistered -> outcome_access_started -> completed_pass|completed_fail|execution_failed`，PASS/FAIL皆為不可翻轉終態。
- [x] 5.2 正式execute必須先durable append`outcome_access_started`與run receipt，之後才可開啟2024–2026 feature/outcome資料；重複或並行execute一律拒絕。
- [x] 5.3 定義result closed exact-set：preregistration、source/membership identities、offered scores、funnel、trade ledger、daily equity、raw metrics、gate evaluation、diagnostics與manifest。
- [x] 5.4 實作temp staging、逐檔SHA-256、fsync及atomic rename；目的package存在相同bytes只可read-back，不同bytes或undeclared member必須拒絕。
- [x] 5.5 outcome access後任一例外都append唯一`execution_failed`與`automatic_retry_permitted=false`，保存最後合法state與已知hash，不得修正後重跑。

## 6. T3-v2隔離與legacy window消費記錄

- [x] 6.1 在PASS、FAIL及exception路徑重算T3-v2 exact-set，要求與preflight manifest逐byte相同；Trial 30不得寫future execution namespace、MinIO verdict或registry family。
- [x] 6.2 加入靜態與runtime guard，拒絕Trial 30 import/call prospective coordinator、正式judge booking或任何T3-v2 mutation入口。
- [x] 6.3 更新holdout audit分類與測試，使新driver的真實2024–2026 data-load／selection-use被如實記為planned/consumed violation，不得用人工clean分類掩蓋。
- [x] 6.4 保存`audit_status_at_preregistration=unverifiable`及`legacy_window_consumed=true`，明確區分legacy window已消費與future T3-v2仍未讀outcome。

## 7. 測試與pre-outcome checkpoint

- [x] 7.1 新增identity、no-fit、window boundary、PIT cutoff、年度membership、full-followup與funnel的正反向單元測試。
- [x] 7.2 新增四門檻等號、nonfinite raw value、diagnostic不能改判、PASS/FAIL package exact-set及不可覆寫測試。
- [x] 7.3 新增single-writer、重複execute、outcome後例外、terminal不可翻轉及T3-v2 before/after byte-identical整合測試；fixture不得寫正式ledger或result路徑。
- [x] 7.4 執行Trial 30聚焦測試、完整pytest、OpenSpec strict validation、diff check及UTF-8無BOM檢查，修正所有pre-existing path/audit expectation回歸。
- [x] 7.5 更新`docs/01`～`docs/06`的Trial 30執行契約，重凍legacy holdout audit為誠實的planned-use狀態，並commit全部程式、預註冊、測試、OpenSpec checkbox與pre-outcome文件。

## 8. 唯一正式historical OOT執行

- [x] 8.1 從clean committed repo執行outcome-blind preflight，保存ready report與T3-v2 before manifest；若NO-GO則只修outcome access前問題並重新驗證。
- [x] 8.2 執行唯一一次Trial 30 coordinator；一旦`outcome_access_started`形成，無論PASS、FAIL或例外均不得重跑。
- [x] 8.3 驗證immutable package、terminal ledger、raw metrics、四個gate、funnel與T3-v2 after manifest；本次在simulation前進入`execution_failed`，故驗證為package／metrics／gate／funnel皆未形成，terminal failure與T3-v2 byte-identical證據完整，且禁止重跑。
- [x] 8.4 新增具日期結果紀錄並更新`notes/mvp-runs/results.md`（若存在）、`docs/06`、`docs/07`既有H-1與`docs/README.md`；明載證據限制且不宣稱T3/FDR/實盤核准。
- [x] 8.5 outcome access後重凍legacy audit為window已消費的真實狀態，重跑完整pytest、strict validation、hash/exact-set與UTF-8檢查，commit terminal evidence及文件後封存change。
