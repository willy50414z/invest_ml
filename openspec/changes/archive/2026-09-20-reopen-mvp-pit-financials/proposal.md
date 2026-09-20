## Why

> **Status：`terminal-superseded incomplete`。** 原執行鏈在 T1 7.3 因非 holding-only coverage
> violations 與 boundary warm-up 失敗而 NO-GO，7.4 與原 8.1～8.8 永久不續跑且不得追溯勾選。
> 後續經獨立 scope／owner ruling 改走 TEJ source-covered mid_small 861-symbol eligibility；Trial 28
> 終止為 `execution_failed`，明確授權的 Trial 29 exact reproduction 則完成四條件 screen pass 與 bundle
> freeze。後續 prospective preparation 已由
> [`prepare-prospective-t3-v2`](../2026-09-20-prepare-prospective-t3-v2/proposal.md) 完成並停在
> `waiting_for_future_holdout`；上述後繼成果不構成原 7.4／8.x 完成。

現行 MVP 研究線在既有 price／chip／sector 資訊集上已於 trial 27 停止；回查程式後也確認目前 portfolio runner 實際使用的是 `default_feature_spec()` 的 11 個 price 特徵。repo 內已有尚未進入這條組合篩選線的 PIT 財報、財務比率與股利公告資料，可作為真正不同的資訊來源重開一次封閉實驗。同時，既有 MVP `GATES` 與使用者現在指定的基礎成功定義不一致，若不先統一，後續結果仍會被多層 gate 與舊預註冊誤判。

## What Changes

- **BREAKING**：以四個且僅四個基礎條件取代舊 MVP 三道 gate 作為策略成功判定：扣 0.5% 來回成本後勝率 `> 40%`、每筆淨報酬期望值 `> 0`、組合累積淨報酬率 `> 20%`、日曆最大回撤絕對值 `< 30%`。q99 內部 score↔outcome 排序、CAGR、壓力成本與年度切片只保留為診斷，不得否決已通過四條件的策略。
- 新增 outcome-blind PIT 財務資料可行性稽核，只讀 membership、eligible rows、announce/PIT 時序、缺失、可交易性與資料指紋；同時報告 `mid_small` 與 `large`，但不得讀 outcome 或依 CAGR 改選 universe。
- 在 audit 合格後，只執行一個事前封閉的財務 candidate：現行組合 runner 的 11 個 price 特徵加上現成的 `fund_roe`、`fund_net_margin`、`fund_revenue_growth`、`fund_debt_to_equity`、`div_cash_yield` 五欄，不在本輪另造公告 delta／surprise，也不另跑 paired baseline。母體、時計、標籤、門檻、倉位、成本、模型與訓練列全部事前凍結。
- candidate 以固定五個 seeds 訓練，先平均五個模型對每列的 score，再形成唯一一條 portfolio equity curve；不得先產生五份績效後挑 median、best seed 或投票通關。
- 新增可重放的預註冊、執行紀錄與結果文件；同一 `trial_id` 的 `started`／`completed`／`execution_failed` 事件都 append-only 保留於獨立 MVP experiment-event ledger，`run_index` 依 distinct `trial_id` 投影終態並只計一次，不因 seed、事件或報表列數重複計數。T1 寫入的 readiness `runs/trials.jsonl` 與 MVP 試模計數分流。
- 在寫入 trial 28 的 `started` 事件前，於 MVP event-ledger lock 內驗證權威計數仍為 27 且新 `trial_id` 尚不存在；不符即 fail closed 交 consultant，不猜測、不覆寫。
- 修正 `run_index` 對 `invest_ml.rank_target/v1` 的 `unrecognised` 分類，並讓新財務 audit／screen event schema 可被索引且不低報或重複計算試模。
- 在研究執行前完成已授權的 T1 300 檔正式 run（先補 P13 三個 guard 測試），並把已重驗的 9090／9091 現況回寫文件。MinIO Python uploader 依賴仍列為未來 T3-v2 前置，不在沒有正式 booking 的本 change 擴張依賴。
- 明確停止舊 T2 六格序列與其四道 select gate 作為下一輪執行路徑；保留原檔為歷史預註冊，不回寫、不刪除，另以 amendment 指向本 change。
- 本 change 不建立 T3-v2、FDR、audit face 或未來 hold-out gate。只有內圈四條件成功後，才另案處理 prospective T3-v2；現行 T3 legacy window 仍不得產生 clean verdict。
- 若內圈四條件成功，先將五個 LightGBM model 以文字格式連同 ensemble threshold、feature/config/data/source/universe manifest 與逐檔 sha256 存入 git-tracked durable path，完成 hash、重放驗證與 commit 後才 append completed event；這只凍結候選，不構成 booking 或正式 verdict。
- Trial 28 實際已在通過 pass-only 控制流後因 bundle 路徑 bug 記為 `execution_failed`。經使用者明確授權，新增 Trial 29 作相同候選的事故後精確重現：固定原資料／eligibility／16 features／模型參數／seeds 與四條件，記 `28 -> 29`，並永久揭露它已看過 Trial 28 的 `pass_only_branch_reached`，不得稱為獨立確認。

## Capabilities

### New Capabilities

- `pit-financial-feasibility`: 對財報、財務比率與股利公告執行 outcome-blind、可重驗且有資料指紋的 PIT 可行性稽核。
- `financial-mvp-screen`: 以單一封閉財務變體執行可重放的組合篩選，依四個基礎條件產生唯一成功／失敗結論，並維護正確的試模與 schema 索引。
- `research-run-preflight`: 將 P13、T1 300 檔正式執行、MinIO 9090／9091 listener 與 uploader dependency 分流檢查整理成一次性、可驗收的研究前置流程。

### Modified Capabilities

無。`openspec/specs/` 尚無已發佈 capability；本 change 以新 capability 建立現行契約。

## Impact

- 主要影響 `invest_ml/feature/enrich.py`、`invest_ml/train/portfolio.py`、`invest_ml/train/mvp_run.py`、新的財務 audit／screen driver、`invest_ml/train/run_index.py` 與相關測試。
- 會產生 T1 readiness report／ledger append、outcome-blind audit artifact、一次封閉試模事件與研究結果文件；若 screen 通過，另產生 git-tracked candidate model bundle。不呼叫正式 hold-out adjudication，也不寫 online-FDR verdict。
- 不新增 `minio` 或 `invest-lab[langgraph]` 依賴，維持研究套件與 orchestration 依賴隔離；A-2 的剩餘 uploader 缺口保留到真正需要 booking 的 T3-v2 change。
- 依專案文件規則同步更新 `task.md`、`docs/01`、`docs/02`、`docs/03`、`docs/04`、`docs/05`、`docs/06`、`docs/07`、`docs/README.md` 與對應 `notes/`。
