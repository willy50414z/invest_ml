## Context

Trial 29 與 Trial 31 都以 `1{label > 0}` 訓練五個 seed 的 LightGBM classifier，再用 select 全域 q99 門檻產生 offers。Trial 31 已把欄位擴成固定 28 欄 PIT 特徵，但 burned 2022–2023 screen 的總報酬幾乎未高於 Trial 29，2023 仍只有 9 筆交易。較早的 Trial 26／27 又顯示：二元勝負 lift、實現報酬橫斷面排名、q99 內部排序與實際組合報酬可以彼此脫鉤；全域分位門檻也會因年度 score distribution 漂移而產生不同的訊號密度。

本變更把可驗證假說限制為一件事：在同一份 28 欄資訊集上，直接預測與既有 20-session 交易規則一致的扣成本報酬幅度，並以每日橫斷面排名把分數轉成有限 offers。這是新的開發 trial，不是 Trial 29 的獨立確認，也不取得或改寫 prospective T3-v2 serial 1。

## Goals / Non-Goals

**Goals:**

- 建立單一、封閉、可重播的 `expected-return-trial32` LightGBM regression ensemble。
- 完整沿用 Trial 31 的 28 欄 feature order、PIT 對齊、年度 mid-small membership、861-symbol eligibility set 與 native financial NaN 政策。
- 把 inner-loop target 固定為 next-bar entry、20 sessions、TP 10%、SL 5% 的 `label_return - 0.005`，讓模型分數具有「預測淨報酬」語義。
- 在 2015–2020 內產生不選參數的 expanding walk-forward 診斷，於 2015–2020 重訓最終 ensemble，並只在 2021 判定是否值得消費一次 2022–2023 burned diagnostic screen。
- 使用每日決定性的 top-1%／正預測淨報酬 policy，降低全域 q99 的跨年 calibration drift。
- 在任何 terminal event 前耐久保存 model、資料／來源／row identity、scores、offers、masks、trades、equity、metrics 與決策。

**Non-Goals:**

- 不加入 Trial 31 以外的估值、月營收、財報 statement、price/chip、lending、holding、broker、sector 或 regime 欄位。
- 不做 feature selection、超參數搜尋、objective 比賽、模型家族比較、seed 挑選、threshold sweep 或 top-k sweep。
- 不以 2022–2023 結果反向修改 target、參數、policy、universe、成本或成功條件。
- 不把本 repo 的 `label_return` 當作正式裁決 outcome；任何未來正式裁決仍由 `invest_lab` 依凍結 masks 計算。
- 不修改 Trial 29 artifact、T3-v2 candidate/cutover/execution state、registry family 或外部 DB。

## Decisions

### 1. Trial identity、生命週期與計數

Trial ID 固定為 `expected-return-trial32`，模型試模計數固定 `31 -> 32`。正式生命週期為：

```text
preregistered
  -> training_started
  -> select_rejected
     | diagnostic_access_started
       -> completed_pass | completed_fail | execution_failed
```

Outcome-blind preflight 可在 `training_started` 前重做。`training_started` 後此 identity 已消費一次模型試模；任何模型 fit、select 評估或發布錯誤都必須留下 terminal evidence，不得改名重跑相同假說。只有 select promotion gate 全過才可寫 `diagnostic_access_started` 並讀取 2022–2023 target／trade outcome；未過則以 `select_rejected` 結束，不碰 burned screen。

事件以 append-only hash-chain ledger 保存。正式 driver 不提供日期、欄位、參數、seed、比例、成本或 gate 的 CLI override。

### 2. 特徵、row population 與資料邊界完全沿用 Trial 31

Trial 32 直接 import 既有 `financial_dynamics_feature_spec()`，並要求 feature spec ID 與 28 欄順序等於 Trial 31 已凍結身份；不得修改 `feature/trial31_financial.py` 或 `feature/enrich.py` 來配合本 trial。28 欄仍為：

- 11 個價格技術特徵；
- 5 個 PIT 財務水準／股利特徵；
- 8 個財務動態水準；
- 4 個因果相鄰季度差分。

資料窗與 Trial 31 相同：enrich `[2013-08-19, 2024-01-01)`、train `2015-01-01..2020-12-31`、select `2021-01-01..2021-12-31`、diagnostic screen `2022-02-01..2023-12-31`。Universe 固定採前一年成交值排名 151–450 的年度 PIT mid-small membership，以及 Trial 29/31 的 frozen 861-symbol eligibility set SHA。

訓練列必須同時具有完整 11 個價格特徵與合法 `label_return`／`exit_offset`；財務欄允許 native NaN，infinity 一律 fail closed。預測列只以當時可得的價格特徵、年度 membership 與固定 eligibility 判斷，不能因 diagnostic label 是否存在決定是否發訊號。

### 3. 連續 target 與固定 regression ensemble

沿用 `make_labels(entry_delay=1, horizon=20, tp=0.10, sl=0.05)` 的因果執行時鐘。每一個訓練 target 固定為：

```text
y_net = label_return - 0.005
```

`label_return` 在 TP／SL 命中時分別是 `+0.10`／`-0.05`，timeout 時是 entry bar 到第 20 session 收盤的 long-side return；0.5% 來回成本對每筆 hypothetical trade 一致扣除。target 不做 winsorization、rank transform、標準化或依年度重新定義。

模型固定為五個 seeds `(1, 2, 3, 4, 5)` 的 `lightgbm.LGBMRegressor`，每個模型使用完全相同的 rows 與參數：

```text
objective          = huber
alpha              = 0.9
n_estimators       = 300
learning_rate      = 0.05
num_leaves         = 31
min_child_samples  = 200
subsample          = 0.8
subsample_freq     = 1
colsample_bytree   = 0.8
n_jobs             = -1
verbose            = -1
```

只以五模型 prediction 的算術平均作唯一 score，不挑 best seed、不建立 seed-specific portfolio、不使用 early stopping。選 Huber 是因為 target 保留連續幅度但仍可能有 timeout 尾端值；相較 squared error，Huber 降低少數 gap/outlier 主導 split 的風險，又不像分類或 rank target 丟掉幅度。

替代方案：`LGBMRanker` 可直接優化橫斷面次序，但需要額外決定 relevance bins／gain，仍會壓掉 magnitude；兩階段 classifier＋regressor 增加模型與 promotion 自由度；把 66 欄全部投入則同時改變資訊集與 objective。三者均不屬本 trial。

### 4. Train-only expanding walk-forward 是診斷，不是調參器

正式最終 fit 前，以相同固定參數在 train 範圍內產生三個 expanding folds：

- F2018：fit 2015–2017，evaluate 2018；
- F2019：fit 2015–2018，evaluate 2019；
- F2020：fit 2015–2019，evaluate 2020。

每個 fold 都以 label resolution date purge 訓練尾端，使任何 fit row 的 20-session outcome 在 evaluation 起點前完整結束。Fold 只輸出 support、每日 cross-sectional Spearman、top-1% row-level `y_net` mean 與正負方向；不選參數、不淘汰 seed、不改最終 fit rows。

Select promotion gate 在看 2022–2023 前固定為：

1. 三個 walk-forward folds 的 top-1% mean `y_net` 全部嚴格大於 0；
2. 2021 select 依固定 ranking policy 模擬後，filled trades 至少 100；
3. select 每筆 0.5% 成本後 expectancy 嚴格大於 0；
4. 使用 1.0% round-trip stress cost 重算後 expectancy 不小於 0。

任一條件失敗或不可計算即 `select_rejected`；不得為通過 gate 改比例、成本或模型。這些 gate 的角色只是決定是否值得再消費 burned diagnostic screen，不是正式裁決。

### 5. 每日 top-1% ranking policy

對每個 decision date，先取得當年 PIT membership 中 feature-score 可計算的 eligible rows，令 `N` 為 eligible count、`k=max(1, ceil(0.01*N))`。依 ensemble predicted `y_net` 由大到小排序，同分時以 symbol 字串升冪決勝，只保留前 `k` 且 predicted `y_net > 0` 的 rows；若沒有正分數則當日不發 offer。

這個 policy 不使用 select quantile 或 screen score distribution，因此沒有可隨結果調整的 numeric threshold。Portfolio 仍使用 10 slots、next-bar entry、20-session first-passage exit 與相同 `exit_offset`；同日多個 offers 依上述 score／symbol 次序競爭空位。

選每日相對排名而非全域 q99，是因為歷史 trial 已觀察到跨年度 score distribution 漂移會讓相同全域 quantile 產生不同 breadth。保留 `score > 0` 則讓 regression 的淨報酬語義形成不可調的經濟地板，避免在全體預測皆負時被迫下單。

### 6. Burned diagnostic screen 與成功語義

只有 select promotion gate 全過，driver 才可一次性讀取 2022–2023 target／trade outcome。為與 Trial 29/31 描述性比較，screen 的四個基本條件維持：

- `win_rate > 0.40`
- `expectancy > 0`
- `net_total_return > 0.20`
- `max_drawdown_magnitude < 0.30`

全過時 terminal decision 為 `screen_pass_not_verdict`，否則為 `screen_fail_not_verdict`。Walk-forward IC、select gates、CAGR、年度切片、trade count、fill ratio、1% stress、offered/filled alignment、Trial 29/31 delta 與 feature importance 全是 diagnostics，不得翻轉四條件 decision。

不論結果為何，payload 必須永久標示：

```text
independent_confirmation = false
not_a_formal_verdict     = true
promotion_eligible       = false
fdr_eligible             = false
```

Trial 32 若要取得正式確認，必須在模型、features、policy 與 artifact 凍結後另建新的 prospective change、用凍結時尚不存在的未來資料與獨立 FDR identity；本變更不預約該視窗。

### 7. Preflight、耐久化與 T3-v2 隔離

Outcome-blind preflight 需驗證：committed preregistration、自身 SHA、clean worktree、source/data manifests、eligibility SHA、feature spec ID/order、日期、target、model params、ranking policy、成本、gates、Trial 29/31 frozen comparison artifacts，以及 Trial 31 feature producer bytes 未漂移。Preflight 可建特徵與 target schema／row counts，但不得讀取 2022–2023 target values、scores、trades 或績效。

完成時以 staging directory 原子發布 closed exact-set package，至少包含：preregistration、identity、preflight/source/data/universe manifests、feature/target/ranking specs、walk-forward diagnostics、select evaluation、五個 model text bytes、screen scores/offers/entry masks、trade ledger、daily equity、raw metrics、gate evaluation、Trial 29/31 comparison、T3-v2 before/after identity、result 與 manifest。Manifest 逐檔記錄 path、size、SHA-256；全部 read-back 驗證後才可 append terminal event。

Driver 僅可對 T3-v2 做 before/after read-only identity hash；任何 candidate、cutover、reservation、remote object、registry 或 execution state mutation 都 fail closed。Trial 29/31 只讀 frozen result 作描述性比較，不重新 fit 或模擬。

## Risks / Trade-offs

- **[Burned screen 仍可能放大偶然性]** → 只允許 select gate 通過後的一次性 diagnostic，永久禁止 booking／promotion 語義。
- **[直接迴歸仍可能學到均值而缺乏排序力]** → 同時記錄 daily Spearman 與 top-tail support，但不依結果更換 objective。
- **[每日 top-1% 可能降低或提高既有訊號密度]** → 比例、正分數地板與 tie-break 全部事前固定；不與 q95/q99/top-k 網格比較。
- **[財務 native NaN 可能讓 missingness 成為分裂訊號]** → 沿用 Trial 31 固定 eligibility 與來源時鐘，禁止 coverage indicator、補值或按 segment 排除標的。
- **[1% stress gate 對 2021 樣本可能過嚴]** → 它是事前的消費控制：若連 select 壓力成本都不能打平，就沒有理由再讀 burned screen。
- **[工程事故消費 Trial 32]** → 在 `training_started` 前做完整 fixture preflight、package rehearsal 與 targeted/full tests；開始後仍維持 exactly-once，不能用重跑消除壞運氣。
- **[新候選與既有 T3-v2 同市場]** → 本 change 不碰正式 FDR；若日後建立 prospective confirmation，必須另行處理 family、serial 與多重測試，不能沿用 Trial 29 serial 1。

## Migration Plan

1. 實作 Trial 32 identity、target／ranking policy 與 outcome-blind preflight，先用 fixtures 驗證，不讀 screen outcome。
2. 實作固定 ensemble、walk-forward、select promotion、event ledger 與 exact-set package；完成 targeted 與完整測試。
3. 產生並 commit machine preregistration、producer、測試及文件，確認工作樹乾淨。
4. 執行正式 preflight；若 blocked，發布 blocker 並停止，不開始 Trial 32。
5. 啟動唯一 run；若 select gate 失敗，以 `select_rejected` 結束且不讀 2022–2023 outcome；若通過，進入唯一 burned diagnostic screen。
6. 原子發布 terminal package、驗證 T3-v2 before/after identity，更新繁體中文文件。
7. 在 `training_started` 前可回滾尚未正式執行的程式；之後只能修未來 trial 的程式，不能刪除或重跑本 identity。

## Open Questions

無。Trial identity、資料段、28 欄、target、模型參數、walk-forward folds、promotion gates、ranking policy、screen gates、failure policy 與結果語義均已封閉。
