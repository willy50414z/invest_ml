## Context

`reopen-mvp-pit-financials` 已把 Trial 28 凍結為唯一一個 financial-level candidate：11 個 `default_feature_spec()` price 特徵，加上 `fund_roe`、`fund_net_margin`、`fund_revenue_growth`、`fund_debt_to_equity`、`div_cash_yield`。模型不讀 holding、broker、lending；raw chip 只曾用來產生既有 liquidity descriptor，不是模型欄位。

現行流程卻要求 full T1 300 檔、所有來源與雙 inventory 先 closure，造成未使用來源仍能阻塞 Trial 28。這個 coupling 已超出本候選的實際依賴，也與「先用四個基本條件判斷策略是否值得繼續」的研究目的不符。

2026-09-19 outcome-blind 唯讀查核得到：

- `public.financial_statements` 與 `public.financial_ratios` 各 119,211 列、1,953 檔，`announce_date` 無 NULL；
- 凍結 enrich window 內，frozen 300 有 262 檔具資料、38 檔無資料；套用 lifecycle 後既有 source closure 的 applicable 財報缺口為 23 檔；
- statements/ratios 在該 300 子集有 10,784 個 matched keys，單邊 key 與公告日不一致均為 0；四個必要比率同時非空 10,701 列（99.23%）；
- 真正的 annual `mid_small` 2015–2023 membership 聯集是 931 檔，現行 audit 有 70 檔 statements/ratios source file 完全缺失、4 檔 dividend source file 缺失，因此 decision 為 `data_feasibility_fail`；
- `/data/tmp/TEJ_合併財務報表_單季.csv` 為 UTF-8 BOM、795 欄、6 列，只含 1101／1102／1103 的 2026 Q1–Q2。它具 `財報發布日` 與現有 importer 所需全部 36 個 statement／29 個 ratio 欄，可證 schema 相容，但不具研究窗 coverage。

Trial 28 尚無 `started` event，MVP 權威試模計數仍為 27，因此可在 outcome-blind 邊界內修訂 candidate identity；開始 fit 後則不可再改。

## Goals / Non-Goals

**Goals:**

- 讓 Trial 28 readiness 僅由實際依賴決定，並保留 full T1/T3 的既有 NO-GO 與 blocker。
- 建立可重放、固定且 outcome-blind 的 `financial_source_eligible_symbols/v1`。
- 允許既有 TEJ DB 直接支援 source-covered 母體；只有必要時才以 licensed TEJ CSV 補 exact gaps。
- 在 `started` 前完成所有來源、母體、資料指紋與 preregistration amendment，維持 27→28 一次性 trial accounting。
- 保留 partial financial NaN，防止 complete-case selection；將 dividend 零事件與缺檔分開。

**Non-Goals:**

- 不修復或改寫 full T1-v2、舊 T1 NO-GO、T3 legacy audit 或 prospective T3-v2。
- 不補 holding、broker、lending、raw chip，也不因這些來源排除 Trial 28 股票。
- 不自動採購 FinMind／TEJ、不抓外部資料、不將 2026 sample 寫入 DB。
- 不新增 feature、模型變體、gate、universe tier、imputation 或 outcome-based fallback。
- 不在本 change 執行 Trial 28 或形成正式 verdict。

## Decisions

### 1. Full T1 與 Trial 28 使用兩條獨立 readiness lane

`t1-v2-source-closure` 繼續保存 remediation/applicability 雙 inventory、所有 source blocker 與 canonical 規則；其 NO-GO 只禁止 full T1 canonical 與該 lane 的 handoff。新增 Trial-28-specific producer，從 candidate config 計算 dependency closure：

`price + frozen descriptor + financial_statements + financial_ratios + dividends + execution clock`

holding、broker、lending 固定標記 `not_applicable_to_trial28`。chip 只驗 descriptor artifact 的 bytes/SHA；只有明確要求重建 descriptor 時才讀 raw chip，且重建會改 identity、必須另行停下。

替代方案是直接放寬 full T1 gate；不採，因為會改寫歷史裁決並混淆 T1/T3 與 Trial 28 的目的。

### 2. Eligibility 是固定 symbol set，不是逐列 complete-case filter

producer 先依 annual `mid_small` descriptor 取得 2015–2023 membership 聯集，再驗每檔在其「已上市且屬 membership」適用期間是否至少有一個同時符合下列條件的財報 period：

- statements/ratios 皆存在；
- `(symbol, period_end_date)` 唯一；
- 兩表 `announce_date` 非空且相同；
- `announce_date >= period_end_date`；
- row 位於固定 enrich window 並可依 symbol calendar 做一-bar causal shift。

完全沒有合法 period 才能標 `structural_zero_coverage` 並排除。只有部分季度／欄位 NaN 的股票仍保留，feature NaN 交給 LightGBM。Eligibility artifact 包含 schema、producer/version、descriptor path/SHA、source paths/SHA、window、retained/excluded exact sets、每檔 reason/effective membership span、各段 counts、set SHA 與 `holdout_look=false`。

年度候選定義為：

`annual_mid_small_membership ∩ frozen_financial_source_eligible_symbols`

不補下一順位股票、不維持固定檔數、不依 segment/seed 重算。這將 estimand 改為「TEJ source-covered mid_small」，報表與 preregistration 必須明載。

替代方案是所有財務 NaN 都保留、不排任何股票；不採作為預設，因為整檔 source absence 無法區分合法 missing 與 ingestion failure。替代方案二是逐列 complete-case；不採，因為會以財務可用性改變 price/label population。

### 3. 既有 DB 是主要來源；TEJ CSV 只做可選 gap-only bundle

先以 read-only repeatable-read transaction 對 `public.financial_statements`／`public.financial_ratios` 產生 snapshot locator、table stats、自然鍵／公告日 reconciliation 與 projection SHA，再與 materialized feather 對帳。現有資料若足以形成 retained set，不要求為排除標的購買新資料。

若 operator 提供完整 TEJ export，source adapter 必須：

1. 以 `utf-8-sig` 讀 licensed raw、trim 欄名但不改 raw bytes；
2. 將 `公司` 拆成 symbol/name，將 `年月`／`財報發布日` 正規化成 ISO date；
3. 驗 `合併(Y/N)=Y`、`單季(Q)/單半年(H)=Q`、財報類別為合併，並保留 TEJ source/version/query metadata；
4. 同一 raw row 分別投影 statements 與 ratios，確保 announce clock 相同；
5. duplicate、announcement conflict、窗外或集合外 row 一律拒絕，不得 `drop_duplicates(keep="last")`；
6. 先產生 immutable licensed bundle manifest，再進隔離 staging；materialize 必須限制在 manifest keys 並做 DB/feather before-after reconciliation。

既有 2026 sample 只進測試 fixture metadata，不進研究 bundle。完整 TEJ export 的建議 raw query 為原 24 檔 acquisition set、2013-01-01～2023-12-31、合併單季；staging 再依 `[2013-08-19, 2024-01-01)` 與 applicable membership 限縮。這避免先把 23/70 等目前診斷數字硬編碼成永久規則。

### 4. Dividend 採 event-source 三態

每個 membership symbol 必須分類為：`positive_events`、`attested_zero_events` 或 `missing_source_identity`。前兩者可保留；第三者阻塞 eligibility audit，但不得直接排股或把不存在的 event 補 0。四個現有 missing dividend files 必須先由 DB/raw manifest 證明零事件或補 source identity。

### 5. Amendment 與 trial ledger 保持 started-before-fit 邊界

新的 eligibility artifact、dependency report、audit GO、preregistration amendment 與 machine config SHA 必須在 ledger lock 內寫 `started` 前存在。Guard 同時驗證：

- MVP current count 為 27；
- Trial 28 `trial_id` 不存在；
- 沒有任何 financial screen `started`／fit marker；
- audit/eligibility/config/descriptor/source hashes 完全相符；
- full T1 舊 evidence bytes 未變。

符合才允許後續 parent change 進入既有 Trial 28 started/fit；本 change 本身不執行 fit。若已 started，再改 set 即新候選／新 trial。

### 6. 測試以集合守恆與反事實為主

除了 schema/fixture 測試，至少加入：未使用來源 mutation 不改 Trial 28 readiness；任一實際依賴 mutation 會改 fingerprint 或 fail；partial NaN 不排 symbol；整檔合法 period 為零才排；修改 outcome 檔不影響 eligibility；同一 set 跨 segment/seed 不漂移；TEJ duplicate/date/BOM/header whitespace 可預期處理；2026 sample 不得進 window；started 後 amendment fail closed。

## Risks / Trade-offs

- [Estimand 改窄且可能偏向資料較完整公司] → 明載「TEJ source-covered mid_small」、列出每年 retained/excluded counts，不宣稱代表完整 mid_small。
- [下市／早期公司較容易被排除，產生 survivorship-like bias] → eligibility 僅用 outcome-blind structural coverage，保存 lifecycle span 與完整排除名單；若 TEJ 可補則先補再凍結。
- [既有 TEJ importer 會 dedupe/upsert，可能隱藏 revision] → source adapter 先 fail-closed 驗證，禁止未經 staging 直接呼叫 importer。
- [將 full T1 與 Trial 28 解耦可能被誤解為 full T1 已通過] → artifact 使用不同 schema／路徑，報表固定帶 `full_t1_status="no_go_unchanged"`。
- [Dividend 零事件與缺檔難區分] → 要求 source identity 或 hash-bound negative attestation；不確定即阻塞，不以排股規避。
- [完整 audit 計算成本高] → descriptor與 source projection 可按 content hash cache；GO artifact仍須綁定完整輸入指紋。

## Migration Plan

1. 先新增 schema、producer 與 tests，不更動 active pointer、DB、feather 或 ledger。
2. 以既有 DB／feather執行 dry-run，發布 dependency report 與 eligibility draft；驗證舊 full T1 artifacts SHA 未變。
3. 對四個 dividend missing identities做 source-side分類；若有合法 TEJ gap bundle，再經 staging/materialization限縮補入。
4. 產生 final frozen eligibility artifact，重跑 Trial-28-specific audit；只有 GO 才修訂 parent preregistration/config/handoff。
5. 驗證 MVP count 仍為27、無 started，再把 apply 結果交回 `reopen-mvp-pit-financials`；Trial 28 仍由後續明確 apply/run啟動。
6. 若任何集合、來源或 ledger guard 不符，保留新 blocker並回滾 active eligibility pointer；full T1/T3 狀態不受影響。

## Open Questions

無需在 proposal 階段另作主觀選擇。實作時由 outcome-blind audit 機械產生 exact 70/4 等集合；若來源證據無法區分 zero event 與 missing，維持 NO-GO 並交 consultant，不自行放寬。
