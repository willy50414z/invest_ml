## 1. Trial identity、預註冊與 preflight

- [x] 1.1 建立 `expected-return-trial32` machine-readable preregistration 與自我 SHA，固定 `31 -> 32`、日期、frozen eligibility、28 欄 feature identity、target、模型參數、walk-forward folds、ranking policy、select promotion gates、screen gates、成本與結果語義。
- [x] 1.2 實作 Trial 32 獨立 append-only hash-chain event ledger 與封閉狀態機，涵蓋 `preregistered`、`training_started`、`select_rejected`、`diagnostic_access_started`、三種 completed/failed terminal 及禁止重跑。
- [x] 1.3 實作 outcome-blind preflight，驗證 clean commit、preregistration、source/data/universe manifests、eligibility SHA、Trial 31 feature spec ID/order、設定常數、Trial 29/31 comparison artifacts 與 T3-v2 read-only identity，並禁止讀取 2022–2023 target／score／trade／績效。
- [x] 1.4 建立 preflight blocker 與 GO artifact schema；確認 blocker 在 `training_started` 前停止、無 model fit、無 trial count mutation、無 burned-screen access。
- [x] 1.5 新增 identity/preflight 測試，覆蓋 hash 漂移、dirty tree、缺 artifact、feature order 漂移、CLI override、非法狀態轉移、ledger chain corruption、重跑與 T3-v2 mutation fail-closed。

## 2. 固定 feature rows、連續 target 與 regression ensemble

- [x] 2.1 建立 Trial 32 context builder，唯讀重用 `financial_dynamics_feature_spec()`、年度 PIT mid-small membership 與 861-symbol eligibility；鎖定 28 欄、`shift=1`、price-complete／financial-native-NaN row policy，且不修改 Trial 31 producer bytes。
- [x] 2.2 接上 `make_labels(entry_delay=1, horizon=20, tp=0.10, sl=0.05)` 的 `label_return`，產生精確 `y_net = label_return - 0.005`，並阻止 label／exit／未來 outcome 欄進入 X。
- [x] 2.3 實作 seeds 1～5 的固定 Huber `LGBMRegressor` ensemble，鎖定參數、相同 train rows、算術平均 predictions、無 early stopping／best seed／替代模型或參數入口。
- [x] 2.4 實作 F2018/F2019/F2020 expanding walk-forward，依 label resolution date purge fold 邊界，輸出 support、daily Spearman、top-1% mean `y_net` 與方向，不允許 folds 改模型 identity。
- [x] 2.5 新增 feature/target/model/fold 測試，覆蓋 TP／SL／timeout target、0.5% 成本、purge 邊界、native NaN、infinity、五模型共用 rows、ensemble 算術平均、固定參數與現有 Trial 31 feature bytes/hash 不變。

## 3. 每日 ranking policy 與 select promotion

- [x] 3.1 實作每日 `k=max(1, ceil(0.01*N))` ranking policy：ensemble score 降冪、symbol 升冪 tie-break，只保留 top-k 且 score `> 0` 的 offers，輸出決定性 score/order/mask provenance。
- [x] 3.2 分離 prediction eligibility 與 diagnostic label availability，保證 select/screen offers 只由當時 features、年度 membership 與 frozen eligibility 決定。
- [x] 3.3 以 2015–2020 完整 train rows fit 唯一最終 ensemble，並在 2021 固定 policy 下模擬 10-slot、next-bar、20-session TP 10%／SL 5% portfolio。
- [x] 3.4 實作四項 select promotion gate：三 folds top-1% mean `y_net > 0`、filled trades `>= 100`、0.5% expectancy `> 0`、1.0% stress expectancy `>= 0`；失敗時 terminal `select_rejected` 且禁止 2022–2023 access。
- [x] 3.5 新增 ranking/select 測試，覆蓋 1% round-up、N=0/1、小 universe、同分 tie-break、全非正分數、score NaN、threshold sweep 禁止、select 邊界、零交易、gate 等號／NaN 與 `select_rejected` 無 screen files。

## 4. Burned diagnostic screen、決策與耐久 package

- [x] 4.1 實作只有 select promotion 全過後才可 append 的 `diagnostic_access_started` guard，並保證唯一 2022-02-01～2023-12-31 screen 不可重入或換 identity 重跑。
- [x] 4.2 實作固定 10-slot、next-bar、20-session TP 10%／SL 5%、0.5% 成本的 diagnostic portfolio，輸出 screen scores、offers、entry masks、trade ledger 與 daily equity。
- [x] 4.3 實作四個且僅四個 strict screen gates 與 `screen_pass_not_verdict`／`screen_fail_not_verdict`；將 walk-forward、select、CAGR、年度、fill、stress、Spearman、feature importance 與 Trial 29/31 delta 全標為 `diagnostic_only`。
- [x] 4.4 建立 `select_rejected`、completed 與 `execution_failed` 各自的 closed exact-set schema；實作 staging、fsync、原子發布、逐檔 path/size/SHA-256 manifest 與 read-back 驗證。
- [x] 4.5 凍結五個 LightGBM text models、feature/target/ranking specs、row/data/source/universe identity、fold/select 結果、screen masks/trades/equity/metrics、Trial 29/31 comparison 與 T3-v2 before/after digest；缺失或額外檔案一律 fail closed。
- [x] 4.6 新增 screen/package 測試，覆蓋四 gate strictness、零交易、diagnostic 不改決策、原子發布、exact-set 多／缺檔、hash mismatch、model replay、事故 evidence、T3-v2 digest 不變與永久非 verdict/FDR 語義。

## 5. Driver、資源限制與整體驗證

- [x] 5.1 建立無研究參數 override 的 Trial 32 CLI driver，串接 preflight、preregister、training、folds、select、條件式 screen、package、ledger terminal 與明確 exit codes。
- [x] 5.2 建立 fixture-only package rehearsal 與 deterministic replay 測試，確認相同輸入產生 byte-identical ranking masks、model/manifest identity 與 terminal result。
- [x] 5.3 執行 Trial 32 targeted tests，並執行完整研究 pytest；修正失敗且確認 Trial 29、Trial 31、Trial 30 與 prospective T3-v2 測試不回歸。
- [x] 5.4 對正式大型 run 入口加入或文件化既定 `systemd-run --user --wait --pipe --collect -p MemoryHigh=8G -p MemoryMax=10G -p OOMScoreAdjust=300` 執行方式；記憶體限制不可用時 fail closed，不得無限制執行。

## 6. 文件、正式 preflight 與唯一執行

- [x] 6.1 在未正式執行前同步 `docs/04-特徵.md`、`docs/05-模型.md`、`docs/06-測試與裁決摘要.md`，記錄 Trial 32 設計、入口、測試與「尚無新績效」狀態。
- [ ] 6.2 產生並 commit preregistration、producer、tests 與文件；確認工作樹乾淨後執行正式 outcome-blind preflight，若 blocked 則發布 blocker、必要時同步 `docs/07`／`docs/README` 並停止。
- [ ] 6.3 若 preflight GO，以記憶體受限 transient service 啟動唯一 Trial 32 run；在 `training_started` 後不中斷、不改設定、不人工挑 seed，且 select gate 未過時不得讀 2022–2023。
- [ ] 6.4 驗證 terminal package、ledger hash chain、trial count、Trial 29/31 comparison 與 T3-v2 before/after digest；任何不完整結果只能記為 `execution_failed`，不得重跑。
- [ ] 6.5 依實際終態新增 `notes/mvp-runs/` 繁體中文結果，更新 `docs/05-模型.md`、`docs/06-測試與裁決摘要.md`；只有新增未解 blocker 時才同步 `docs/07-缺料與阻塞問題.md` 與 `docs/README.md` TODO。
