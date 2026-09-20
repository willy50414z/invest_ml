## 1. 歷史狀態與 T1 安全護欄

- [x] 1.1 以程式讀取 `runs/trials.jsonl` 與既有 artifacts，確認 T2 cell 執行數；新增 amendment，將舊 T2 Markdown/JSON 標成實際 superseded 狀態，保留原矩陣、門檻、順序與 trial count。
- [x] 1.2 為 T1 P13 補上三個 mutation-sensitive tests：`validate_enrich_window` 呼叫、manifest `symbol_count == 300`、panel 尾界 `< READINESS_WINDOW.end`；逐一確認移除 guard 時測試會失敗。
- [x] 1.3 執行 research pytest 全套，修復本 change 引入的失敗；不得藉此放寬既有 leakage、coverage、universe 或 ledger gate。

## 2. 四個基礎績效條件

- [x] 2.1 先為 `PortfolioResult` 新增測試：trade-weighted net expectancy、`final_equity / initial_equity - 1`、零交易／nonfinite、勝率零報酬不算勝，以及四個 strict boundary 恰等門檻皆 FAIL。
- [x] 2.2 實作未四捨五入的 `expectancy`、`net_total_return`、`max_drawdown_magnitude` 與四條件 machine decision；summary 只負責序列化顯示值，判定不得讀 round 後欄位。
- [x] 2.3 建立新 financial screen gate contract：只 AND `win_rate > 0.40`、`expectancy > 0`、`net_total_return > 0.20`、`max_drawdown_magnitude < 0.30`；測試證明 CAGR、1% stress、交易數、年度切片與 rank diagnostics 不會改變 decision。
- [x] 2.4 保留舊 `invest_ml.mvp_screen/v1` JSON 與舊 `GATES` 的歷史可讀性，但新 schema 不得套用舊三 gate 或 step2 robustness gate。

## 3. 財務五特徵與固定資料窗口

- [x] 3.1 新增唯一命名的 financial-level feature spec，依序組合 `default_feature_spec()` 與 `fund_roe`、`fund_net_margin`、`fund_revenue_growth`、`fund_debt_to_equity`、`div_cash_yield`，固定 `shift=1` 並輸出穩定 `feature_spec_id`。
- [x] 3.2 將 audit 與 screen 的共用 enrich input window 鎖為半開區間 `[2013-08-19, 2024-01-01)`，加入頭尾 boundary tests，禁止兩條路徑各自推導不同 warm-up 或尾界。
- [x] 3.3 加入 PIT 反事實與 feature tests：`announce_date` 映射到同日或之後第一個 symbol trading bar，再延後一個 trading bar 才可見；改動未來公告不得影響較早 feature；source/required columns 與欄位順序固定。
- [x] 3.4 重構 financial screen 的 row preparation：價格 warm-up 與 label eligibility 先固定，五個財務欄的 NaN 保留給 LightGBM；測試禁止 complete-case `dropna()`、填 0/median、coverage indicator 或額外 normalization。

## 4. Outcome-blind 可行性稽核

- [x] 4.1 先寫 audit contract tests，機械禁止 import/call label、exit、realised return、portfolio、CAGR 與 outcome；以只含 universe、tradability、PIT source 的 fixture 可完整執行。
- [x] 4.2 固定 eligible denominator 為「decision year descriptor membership ∩ price-feature warm-up 完整 ∩ decision bar 與下一個可交易/open bar 有效」；測試證明不讀 label、exit、realised return 或完整 follow-up window。
- [x] 4.3 實作兩 tier 共用 audit，輸出 descriptor/fingerprint、source identity/schema、required columns、announce/pit null 與範圍、每段 eligible/finite/missing、announcement distribution、tradability 與 sha256；`large` 永遠標 availability-only。
- [x] 4.4 鎖定 natural keys：statements/ratios 為 `(symbol, period_end_date)`、dividends 為 `(symbol, ex_date, announce_date)`；任一 duplicate 都 NO-GO，禁止 dedupe fallback。合併前保留兩表公告日，matched statements/ratios key 的 `announce_date` 必須 non-null 且完全相等，否則 NO-GO，不得取 min/max 或讓 loader 靜默覆蓋。接用 listing-age-aware density，將 dividend 零事件與缺檔分開。
- [x] 4.5 實作 append-only audit artifact 與 canonical schema；GO/NO-GO 機械化，NO-GO 寫 `data_feasibility_fail`，且測試證明不 fit、不換 large、不刪欄、不補值。

## 5. 單一 ensemble、事件 ledger 與 run index

- [x] 5.1 先寫固定 identity tests，鎖住 `mid_small`、long、enrich/train/select/screen windows、`h20/tp10/sl5`、`1{label>0}`、entry delay 1、execution/split policy、q99、s10、fee 0.005、現行 LightGBM 參數與 seeds `(1,2,3,4,5)`；driver 不提供調參 CLI。
- [x] 5.2 實作一次建 panel/label/row population、五次 fit、逐列 probability arithmetic mean、select ensemble q99 與唯一 portfolio；測試禁止 seed-specific portfolio、median/best seed 或任一 seed 通關。
- [x] 5.3 定義 append-only event schema：唯一 `trial_id`、`run_status ∈ {started, completed, execution_failed}`、`decision ∈ {not_evaluated, screen_pass_not_verdict, screen_fail}`、`basic_strategy_success ∈ {true, false, null}`，且只允許 `started → completed|execution_failed`。
- [x] 5.4 實作獨立 MVP experiment-event ledger `notes/mvp-runs/financial-screen-events.jsonl` 與 advisory lock：寫 started 前以 legacy MVP spending records 加 distinct 新 event `trial_id` 推導權威 current count，驗證唯一 `rank_target/v1` predecessor 記載 26→27、其後無 MVP spending record、count=27 且新 `trial_id` 不存在，再原子 append 27→28；T1 readiness `runs/trials.jsonl` 不影響此計數。不符即在 fit 前 fail closed 交 consultant，不覆寫、不猜號。
- [x] 5.5 實作 replayable event：code/data/config/source/universe/feature fingerprints、funnel、唯一 equity summary 與 diagnostics；零交易/nonfinite 寫 `completed + screen_fail + false`，執行例外才寫 `execution_failed + not_evaluated + null`。
- [x] 5.6 修 `run_index`：辨識 `invest_ml.rank_target/v1`，將 audit 視為 non-trial；新 screen events 依 distinct `trial_id` 分組、驗合法轉移、投影終態且只計一次。測試 invalid/unreadable/unrecognised 不會靜默消失。
- [x] 5.7 將 q99 內 daily Spearman、有效日數、`U_offered`、fill ratio、交易數、CAGR、1% stress 與年度切片置於 `diagnostics`；缺值記 null/undefined，不得影響四條件 decision。

## 6. Pre-run 實作 checkpoint

- [x] 6.1 完成 1～5 的實作與 pre-result 文件，重跑全套 pytest、run-index consistency、outcome-blind import boundary、replay dry-run 與 OpenSpec strict validation；此階段不得讀本輪 outcome 或產生 candidate preregistration。
- [x] 6.2 建立乾淨 git checkpoint，固定即將執行 T1 與 audit 的 code identity。

## 7. 已授權的 operational lane

- [x] 7.1 在 canonical、repo 內明確命名的備份路徑保存 `runs/trials.jsonl` plain JSONL 副本，記錄 sha256；不得覆蓋既有備份。
- [x] 7.2 從乾淨 checkpoint 執行一次正式 T1 300 檔 run；驗證 frozen universe/300 accounting、`holdout_look=false`、atomic report、report sha256、ledger trial id 與只允許既有 holding exact residual 的 `qualified_pass` 語義。
- [x] 7.3 若 T1 只有已知 holding exact residual，繼續本輪；若出現 financial/PIT、fingerprint、leakage、未知 holding identity 或其它未知 residual，立即寫 blocking artifact 並停止。canonical run 後禁止自行修正、重新詮釋或自動重跑；只有首次 canonical run 前由 tests 揭露的 implementation bug 可修。**20260909Z 實際走阻塞分支**：holding 21 檔／42 筆 exact residual 雖完全吻合，但 coverage 另有 financial/PIT 等非 holding-only violations，且 boundary warm-up 30/30 未通過；`readiness_outcome=null`、ledger 未追加，證據見 `notes/t1-runs/20260909Z-t1-full-blocking.json`。依契約停止，7.4 與第 8 節均未執行。
- [ ] 7.4 重驗 `127.0.0.1:9090/minio/health/live` 與 `127.0.0.1:9091/` 回 HTTP 200，另驗 venv `minio` import；將 listener 已恢復與 uploader client 尚缺分開記錄。A-2 不得被誤標全解，也不阻塞 T1／inner screen。

> **Terminal closure：** 7.4 在本 identity 因 7.3 NO-GO 未執行，不得追溯勾選。A-2 後來由獨立的
> [`prepare-prospective-t3-v2`](../2026-09-20-prepare-prospective-t3-v2/tasks.md) 完成真實 preflight；
> 2026-09-20 本次整理另恢復既有 `langfuse-minio-1` 後實測 9090／9091 HTTP 200、venv
> `minio=7.2.20`，但兩者都不構成本 task 完成。

## 8. Audit、條件式預註冊、單次執行與文件同步

- [ ] 8.1 執行一次 outcome-blind audit 並留存兩 tier artifact；若 NO-GO，自動寫 `data_feasibility_fail` 並跳至 8.7，不產生 candidate preregistration、不詢問 fallback。
- [ ] 8.2 只有 audit GO 後才產生繁體中文 preregistration 與 machine-readable config，明載唯一 identity、四條件、audit evidence、預期 27→28、已燒 screen window 與非正式裁決限制；在首次 model fit 前建立乾淨 git checkpoint。
- [ ] 8.3 於 MVP event-ledger lock 內重驗 count=27 與新 `trial_id` 不存在，原子 append started，再只執行一次固定 financial ensemble screen；執行例外 append `execution_failed + not_evaluated + null`，正常回傳則交 8.4，不重跑挑結果。
- [ ] 8.4 驗證唯一 portfolio 的四條件與 decision payload 一致；全過只產生 provisional `screen_pass_not_verdict + true` payload，尚不得 append terminal event；任一未過（含零交易/nonfinite）才可直接 append `completed + screen_fail + false`。兩者均不得啟動 T3-v2。
- [ ] 8.5 僅在四條件 screen pass 時，先於 staging 建立 `notes/mvp-artifacts/financial-levels-trial28/`：五個 LightGBM text models、ensemble threshold、feature spec、machine config、data/source/universe manifests 與逐檔 sha256 bundle manifest；manifest 反向綁 `trial_id` 與不含 bundle locator 的 decision payload sha256，不使用 pickle、不以 refit recipe 代替 bytes。
- [ ] 8.6 驗證 pass bundle 可逐檔核對 hash 且能重放同一 ensemble score，先 git commit bundle，再 append `completed + screen_pass_not_verdict + true`，event 帶 bundle path、manifest sha256 與 commit sha。bundle build/hash/replay/commit 任一步失敗則 append `execution_failed + not_evaluated + null`；不得 completed 或宣稱候選已凍結。
- [ ] 8.7 更新對應 `notes/**/results.md`、run index，並同步 `task.md`、`docs/01`、`docs/02`、`docs/03`、`docs/04`、`docs/05`、`docs/06`、`docs/07`、`docs/README.md`；已解問題直接移除，未解問題只以 docs/07 與 README TODO 為權威。
- [ ] 8.8 重跑 research pytest、OpenSpec/status validation、run-index consistency、UTF-8 無 BOM/既有行尾檢查與 git diff review，確認沒有正式 adjudication/FDR 寫入、large portfolio 或未預註冊變體。

> **Superseded branch：** 原 8.1～8.8 以前述 full-T1 lane 通過與 two-tier audit 為前提，實際未執行。
> 後來的 861-symbol eligibility、Trial 28 與 Trial 29 是另行授權的替代路徑，證據見
> [`Trial 28 incident`](../../../../notes/mvp-runs/20260919Z-trial28-execution-results.md) 與
> [`Trial 29 result`](../../../../notes/mvp-runs/20260919Z-trial29-financial-reproduction-results.md)；
> 不得用這些後繼成果追溯勾選本節。

## 9. Trial 28 事故後的 Trial 29 精確重現

- [x] 9.1 新增 Trial 29 successor ledger guard、獨立 bundle 路徑與 regression tests；只允許 terminal `execution_failed` Trial 28 接續 `28 -> 29`，並保留 prior-result exposure disclosure。
- [x] 9.2 以原 Trial 28 handoff／audit／eligibility／machine config 建立 Trial 29 繁中預註冊，驗證除 trial metadata 外 candidate identity 完全相同，並建立乾淨 pre-fit checkpoint。
- [x] 9.3 只執行一次 Trial 29；失敗即 append `execution_failed`，四條件未全過即 append `screen_fail`，全過則先 hash/replay/commit Trial 29 bundle 再 append `screen_pass_not_verdict`。
- [x] 9.4 更新 results、run index 與專案文件，重跑全套 pytest、OpenSpec strict validation、UTF-8/BOM 與 git diff 檢查。
