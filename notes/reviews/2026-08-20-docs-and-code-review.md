# docs-review-2026-08-20

## TL;DR — 若只能做三件事

1. 先把 `Q-6` 下市股 terminal outcome 與 `P-3` 未確認 data_lag 收斂成可執行規則；未收斂前，正式 finalist retrain 應排除受影響欄位或 censor 受影響樣本。
2. 把 `full_feature_spec()` 的資料 manifest / PIT / leakage / coverage smoke test 做成 T1 閘門，並讓所有後續訓練腳本強制使用 frozen universe 與 TrialLedger。
3. 把 `task.md` 的執行順序改成「資料一致性與成本/PIT 閘門 → select-only A/B → frozen finalist → 一次 hold-out 裁決」，不要讓 T2 用 hold-out 做特徵選擇。

## 審閱範圍與標註

我已讀過的事實來源包含：`CLAUDE.md`、`docs/README.md`、`docs/01-提案與邊界.md` 到 `docs/07-缺料與阻塞問題.md`、`task.md`、指定 notes 的核心檔案，以及 `invest_ml/feature/`、`invest_ml/train/`、`invest_ml/adjudicate/`、`tests/` 的相關程式碼。

標註方式：

- `CONFIRMED`：我已讀過對應檔案與行號，可以從目前內容直接確認。
- `PLAUSIBLE`：由已讀文件/程式推導出的風險，尚需資料稽核或執行驗證。
- 嚴重度：🔴阻塞 = 會讓下一次正式訓練/裁決可信度不足；🟠應補 = 不一定阻塞 smoke，但應在 finalist/hold-out 前補；🟡可延後 = 影響研究品質或營運完整性，但非下一輪核心 blocker。

## Q1 — 下一次模型訓練前還缺什麼資料/前置？

### 🔴阻塞：下市股 terminal outcome 尚未定義清楚

- 事實：`docs/07-缺料與阻塞問題.md` 將 `Q-6 下市股最後日線 / 退場報酬` 標為 🔴，指出清算歸零、換股、併購溢價等會直接影響 reward / label 尾端。U1 已把 31 檔下市股納入 frozen universe，U2 已重驗，但 terminal return 仍未結案。
- 理由：下一次若用 frozen 300 檔全宇宙訓練，模型的 label / reward 會把 delist 前後的尾端走勢納入分布。若 delist terminal outcome 被錯誤當成最後成交價平倉或缺值刪除，會低估 crash tail，也可能高估併購溢價事件。
- 具體補法：建立 delisted symbol audit 表，逐檔比對最後日線、下市日、下市原因、現金收購/換股/清算處理；對無法確認的尾端樣本採明確 censor 規則，並在 label / RL reward 測試中覆蓋「正常下市、清算、併購、資料中斷」四種情境。

### 🔴阻塞：PIT / `data_lag` 還沒有足夠硬的欄位級契約

- 事實：`docs/07-缺料與阻塞問題.md` 將 `P-3` 標為 🟠，但它涵蓋董監持股/質押、持股比率、主力 top3 等揭露時點未確認欄位。程式上 `FeatureSpec` 只有全域 `shift`，沒有欄位級 `data_lag`（`invest_ml/feature/build.py:49`、`invest_ml/feature/build.py:88`、`invest_ml/feature/build.py:174`）。
- 理由：一旦 `full_feature_spec()` 納入新資料源，單一 `shift=1` 只能處理「T 日資料 T+1 才可用」的欄位；財報、月資料、持股申報、分點彙總若揭露日與交易日不同，錯一個欄位就會形成 look-ahead。這不是單純文件缺口，而是模型結果可信度問題。
- 具體補法：為每個 source/column 建 PIT 表，欄位至少包含 `event_date`、`announce_date`、`available_at`、`data_lag_bars`、`source_confidence`；在 feature builder 增加 per-feature/per-column lag 或先把 P-3 未確認欄位排除在下一輪正式訓練外。

### 🔴阻塞：新資料源沒有被完整納入 artifact/data manifest

- 事實：frozen universe artifact 只保證 members hash；`load_universe_artifact()` 不檢查當前 price/chip 原始檔是否仍符合 `combined_sha256`（`invest_ml/feature/universe.py:138`、`invest_ml/feature/universe.py:153`）。目前資料 manifest 也只列 `SOURCES = ("price", "chip")`（`invest_ml/feature/audit.py:37`）。
- 理由：下一次若用 `full_feature_spec()`，financials/dividends/lending/holding/broker feather 任一檔改變，都可能讓 X matrix 改變，但 frozen universe 仍會通過。這會破壞「artifact 可重現」與「裁決前 finalist 已凍結」的紀律。
- 具體補法：T1 前建立 all-source manifest，至少涵蓋 feature spec 實際讀取的所有 raw feather 路徑、row count、date range、schema hash、content hash；訓練與裁決 wrapper 啟動時 fail closed，不允許 manifest mismatch。

### 🟠應補：broker 全量 materialize 狀態在文件間不一致

- 事實：`docs/02-資料源與資料現況.md` 寫「分點 backfill 已完成（64 分區、約 23 億列），下一步是接 loader」；`docs/README.md` 與 `task.md` 則仍把分點全量 materialize / G0 收尾列為進行中。程式已有 `load_broker` 與 `enrich_panel` broker feature。
- 理由：這種狀態矛盾會讓下一次 A/B 不知道 broker feature 是正式可用、局部可用，還是只在少數 symbol 可用。LightGBM 可以吃 NaN，但缺值圖樣本身會變成 source coverage signal。
- 具體補法：把 G0 改成「驗證與對帳」而非「等待完成」：列出 frozen universe 300 檔的 broker coverage、最早日期、缺檔 symbol、row count/hash，並用 tests 固定 2330 與至少一檔中小型股的 server-side 聚合結果。

### 🟠應補：成本模型還不足以支撐高換手或 short/exit-managed 結論

- 事實：專案文件採 `net@0.5% = observed - 0.005` 作為 round-trip flat gate；invest_lab wrapper 仍傳 `fee_rate=0.0005`，而 invest_lab 的 `compute_metrics()` 將成本視為每邊 fee，`expectancy = avg_return - fee_rate * 2`。
- 理由：0.5% flat gate 對 long swing 初篩可接受，但對高換手 accel、exit-managed、short-side 或低流動性標的，缺少 slippage/impact/borrow/融券成本敏感度，經濟結論會過度樂觀。既有 booked edge net@0.5% 約 +0.25%，已經薄到成本假設能改變決策。
- 具體補法：保留 gross p-value 與 matched-N null，但所有 select/finalist 報告加成本敏感度表：10/30/50/75/100 bps round-trip、依流動性分桶、turnover、平均持有期、容量/participation 假設；short branch 另加 borrow / 禁空成本。

### 🟠應補：label horizon 與裁決 horizon 需要明確對齊或刻意不對齊

- 事實：`finalist_pc_modreg.py` 的訓練 label 使用 `HORIZON_BARS = 10`（`invest_ml/train/finalist_pc_modreg.py:48`），U2 reverify 裁決使用 `HORIZON = "21D"`（`invest_ml/train/reverify_pc_modreg.py:39`）。
- 理由：這不是直接 leakage，但會讓模型優化目標與最終交易假設不完全一致；若 TP/SL 未觸發，10 bars label 的 time stop 與 21 calendar days 裁決 outcome 可能不同。
- 具體補法：在 T2 select-only A/B 中明列兩種版本：`10 bars train / 21D adjudicate` 與 `21D-equivalent train / 21D adjudicate`；若刻意維持不對齊，文件需寫出原因與選擇依據。

### 🟠應補：停牌與 short 可交易性仍是短邊/全市場實作缺口

- 事實：long `tradability_mask()` 只看 limit/disposition/full_delivery/liquidity（`invest_ml/feature/tradability.py:43`）；`short_tradability_mask()` 尚未整合 `short_suspension` sidecar，且缺 borrow/credit 欄位時 fail open（`invest_ml/feature/tradability.py:114`、`invest_ml/feature/tradability.py:167`）。
- 理由：對 long-only swing，現階段可用但粗；對 short branch，禁空/停券/借券不可得會直接讓訊號不可交易。
- 具體補法：S1 移到任何 short verdict 前；long side 至少輸出停牌/全額交割/處置/liquidity 的 coverage report，short side 必須接 `short_suspension_mask` 與 borrow availability。

### 🟡可延後：分鐘級、完整 impact model、industry PIT

- 理由：它們會提升可執行性與容量估計，但不應阻塞下一次「日線 swing、select-only、低換手」的研究 smoke。若要宣稱可實盤或擴大資金容量，才升級為 blocker。
- 具體補法：分鐘級先用日線成交值/turnover 做 proxy；industry PIT 先標註 caveat 並做 sector robust check；impact model 從成交值分桶與固定 participation 假設起步。

## Q2 — 目前方向是否需要修正？

### 🔴需要修正：T2 不應用 hold-out 做特徵選擇

- 事實：`task.md` 的 T2 DoD 寫「Select/holdout gross/net lift 表」，而 CLAUDE.md 生死線要求 train/select 與 adjudicate 段切開，hold-out 只能在 finalist 凍結後使用。
- 判斷：方向上「先補特徵再重訓」可以成立，但 T2 應只做 train/select 或內部 rolling validation。若用 hold-out 比較 feature block，會把 hold-out 變成 model selection。
- 修正：T2 改成 select-only A/B，產出候選 finalist；T3 才 freeze 一個 finalist artifact 並做一次 hold-out verdict。任何 hold-out dry look 都要記 TrialLedger / online-FDR ledger。

### 🔴需要修正：multiple testing 目前仍主要靠人遵守，尚未機械化

- 事實：`invest_ml/train/ledger.py:132` 提供 TrialLedger，但我在訓練腳本中沒有看到它被 finalist/B1/B2/B3/RL driver 實際呼叫；相對地，多個 branch 已有 select 或 hold-out dry 結果記錄。
- 判斷：多分支 B1/B2/B3 同時探索是合理研究策略，但若 trial ledger 不是訓練命令的必經路徑，就有靜默 multiple testing 風險。
- 修正：T1/T2/T3 每個命令都必須寫入 TrialLedger，欄位至少含 feature spec hash、universe hash、data manifest hash、split、label spec、cost spec、hold-out look flag、是否 booked。

### 🟠應補：所有下一輪訓練都要先切到 frozen universe

- 事實：`finalist_pc_modreg.py` 已讀 frozen universe（`invest_ml/train/finalist_pc_modreg.py:80`），但 `rl_train.py`、B2/B3/revenue scripts 仍有動態 `sorted(price ∩ chip)[:300]`。
- 判斷：U1/U2 已完成後，任何新比較若仍動態建 universe，都會破壞 apples-to-apples。這不是理論問題；新資料匯入或 feather 變動都可能改變 membership。
- 修正：把「改所有訓練入口預設使用 `universe/tw_long_tb_v1.json`」升成 T1 前置，不要放在 U1 殘留或 U2 之後。

### 🟠應補：embargo / max lookback 要由工具強制，不要只靠日期常數

- 事實：`split_train_select_holdout()` 有 embargo 與 `max_lookback` 檢查（`invest_ml/feature/split.py:94`），但 finalist driver 使用手寫日期 filter（`invest_ml/train/finalist_pc_modreg.py:49`、`invest_ml/train/finalist_pc_modreg.py:94`）。
- 判斷：現有常數給 train/select、select/holdout 約一個月 gap；若 feature 有 60-day rolling state，這不符合 split 工具文件中「embargo 至少覆蓋最長 lookback」的保守規則。即使從 live trading 角度 lagged history 可用，專案既有規則應被一致執行或文件化例外。
- 修正：T1/T2/T3 一律使用 split helper 或明確 drop boundary warm-up rows；報告中列出最長 feature lookback、label horizon、embargo bars。

### 🟠應補：先補特徵再重訓是工程上合理，但不是最高經濟槓桿的唯一方向

- 事實：`notes/research-branches/next-steps-2026-08.md` 將 exit-managed / longer horizon accel 與成本校準列為高優先方向；目前 booked edge net@0.5% 只有約 +0.25%。
- 判斷：如果目標是提升經濟可用性，單純擴 feature breadth 不一定比 exit/cost modeling 更高槓桿。正確順序應是先完成資料/PIT/manifest smoke，再用 select-only 同時比較「新特徵」與「exit/cost 改良」。
- 修正：Phase 1 不要定義成「全量新特徵直接重訓」；改成「feature readiness gate + select-only 候選比較」，其中一條候選可保留目前 price+chip baseline 加 exit-managed。

### 🟡可延後：目前沒有看到 invest_ml 重寫裁決核心

- 事實：`invest_ml/adjudicate/` 是薄 wrapper；報酬、null、p-value、metrics 仍由 invest_lab 裁決入口處理。
- 判斷：這部分符合 CLAUDE.md 生死線。需要補的是成本語義與 report label，不是把裁決搬回 invest_ml。

## Q3 — 程式面 review：模型訓練 / 特徵準備

### 🔴 CONFIRMED — leakage audit 會把合法 all-NaN train-only scaler 誤判成 critical leak

- 位置：`invest_ml/feature/leakage.py:201`、`invest_ml/feature/leakage.py:206`；測試缺口在 `tests/test_leakage_audit.py:94`。
- 失效情境：某個新 source 例如 broker 只從 2021-06 開始，若 train 段是 2015-2020，該 feature 在 train 可能全 NaN。`TrainFitScaler.fit()` 會得到 `center=NaN`、`scale=1.0`；audit 重新用 train-only fit 也得到 `NaN`，但 `np.allclose()` 預設 `equal_nan=False`，因此兩邊同樣是 NaN 也會被判不相等，回報 `scaler_train_only` critical。
- 影響：T1 leakage gate 可能因稀疏新 feature 被假陽性擋住；如果團隊為了過 gate 刪掉 audit，反而降低防洩漏能力。
- 建議：比較 center/scale 時使用 `equal_nan=True`，並新增 all-NaN / partial-NaN scaler 測試。

### 🔴 CONFIRMED — frozen universe 沒有驗證當前資料檔 hash，且 manifest 只覆蓋 price/chip

- 位置：`invest_ml/feature/universe.py:138`、`invest_ml/feature/universe.py:153`、`invest_ml/feature/audit.py:37`。
- 失效情境：`universe/tw_long_tb_v1.json` 仍載入同一組 300 檔，但 financials 或 broker feather 被重建；下一次 `full_feature_spec()` 訓練會得到不同 feature matrix，程式不會 fail。即使 price/chip 改變，只要 members hash 未變，`load_universe()` 也不會檢查 `combined_sha256` 是否仍匹配目前資料。
- 影響：artifact freeze 的可重現性不足，且新資料源越多風險越高。
- 建議：新增「training data manifest」而不是只靠 universe manifest；訓練/裁決前驗證 all-source hash。

### 🔴 CONFIRMED — reverify driver 的 artifact default 指到臨時 scratchpad

- 位置：`invest_ml/train/reverify_pc_modreg.py:43`。
- 失效情境：使用者直接跑 `python -m invest_ml.train.reverify_pc_modreg`，預設會找 `/tmp/claude-1000/.../scratchpad/artifact_v3`。該路徑不是 repo artifact，也可能不存在或是舊工作階段殘留。
- 影響：U2 重驗流程可重現性差，且容易在不同機器上失敗。
- 建議：改成必填 env 並 fail loudly，或預設 repo 內受版本控制/明確生成的 artifact path。

### 🔴 CONFIRMED — 多個 loader loop fail open，可能靜默縮小 universe 後繼續裁決/評估

- 位置：`invest_ml/train/reverify_pc_modreg.py:55`、`invest_ml/train/reverify_pc_modreg.py:62`、`invest_ml/train/rl_train.py:165`、`invest_ml/train/rl_train.py:174`。
- 失效情境：某個 symbol feather schema 壞掉、data root 指錯、loader 拋非預期例外；程式 catch `Exception` 後 `continue`，最後只印 loaded count，仍可能對縮水後的 frames 做 pooled adjudication 或 RL evaluation。
- 影響：frozen universe 名義上 300 檔，但實際裁決 universe 可能變成 250 檔且沒有 fail，p-value/null/coverage 都會變。
- 建議：只允許明確的 `DataGapError`/`MissingSymbolError` 走可記錄缺檔分支；正式裁決要求 `len(frames) == len(universe)` 或有明確 allowlist。

### 🟠 CONFIRMED — `net@0.5%` report label 與 invest_lab metrics 語義不一致

- 位置：`invest_ml/train/reverify_pc_modreg.py:112`、`invest_ml/train/reverify_pc_modreg.py:128`；invest_lab 參考：`/home/willy/code/invest_lab/research_workflow_v3/engine/event_evaluator.py:511`、`/home/willy/code/invest_lab/research_workflow_v3/engine/event_evaluator.py:512`。
- 失效情境：`fee_rate=0.0005` 在 invest_lab 是每邊 5 bps，`metrics["avg_return"]` 是 gross mean，`metrics["expectancy"]` 才扣 `2 * fee_rate`。但 reverify 印出 `net@0.5% (avg_ret)` 時拿的是 `avg_return`，不是 `observed - 0.005`。
- 影響：報表使用者可能把 gross return 當 canonical 50 bps net；對目前 +25 bps 級別 edge，這是足以翻轉決策的顯示錯誤。
- 建議：所有報表明確分成 `gross_observed`、`invest_lab_expectancy_at_fee_rate`、`canonical_net_50bps`。

### 🟠 CONFIRMED — B1/B2/B3/RL 訓練入口仍有動態 universe

- 位置：`invest_ml/train/rl_train.py:71`、`invest_ml/train/b2_xgb_pc_v0.py:111`、`invest_ml/train/b2_sector_redo_v0.py:108`、`invest_ml/train/b2_short_side_v0.py:81`、`invest_ml/train/b3_m4_hybrid.py:77`、`invest_ml/train/revenue_signal.py:47`。
- 失效情境：price/chip 檔案新增或修正後，`sorted(price ∩ chip)[:300]` 的前 300 名改變；新實驗與 U1/U2 frozen verdict 不再同一 universe。
- 影響：branch results 無法嚴格比較，也可能重引入 survivorship/coverage drift。
- 建議：所有 train/eval driver 預設讀 `universe/tw_long_tb_v1.json`，動態 universe 只能作為顯式 diagnostic mode。

### 🟠 CONFIRMED — short-side model path 尚未使用 short-specific tradability

- 位置：`invest_ml/train/supervised.py:150`、`invest_ml/feature/tradability.py:114`、`invest_ml/feature/tradability.py:167`、`invest_ml/train/b2_short_side_v0.py:26`。
- 失效情境：`SupervisedSignalModel(direction="short")` 產生 short entry mask 時，仍套 long-side `tradability_mask()`；遇到禁空、停券、borrow unavailable 時，訊號可能被當成可交易。
- 影響：short branch 的 edge / coverage 會高估，不能進 booked verdict。
- 建議：`direction="short"` 時切到 `short_tradability_mask()`，並在 S1 接上 `short_suspension_mask` 後才允許 short verdict。

### 🟠 CONFIRMED — `signals(df)` 無法支援 future `full_feature_spec()` 的新資料源裁決路徑

- 位置：`invest_ml/train/supervised.py:123`、`invest_ml/train/supervised.py:136`、`invest_ml/feature/enrich.py:266`。
- 失效情境：若未來 finalist artifact 使用 `full_feature_spec()`，單標的 `signals(df)` 只拿 price/chip-style df 呼叫 `build_features()`；缺少財報、除權息、借券、集保、分點 raw columns 時會拋 `FeatureSpecError`，或在欄位補齊但未 enrich 的情況下產生全 NaN。
- 影響：模型可訓練但不能透過現有薄 wrapper 做一致裁決，違反「先 freeze artifact 再 adjudicate」的可操作性。
- 建議：A1 提前；要嘛裁決入口支援 enriched panel/precomputed masks，要嘛 artifact 明確聲明 `signals(df)` 不適用。

### 🟠 CONFIRMED — TrialLedger 尚未成為訓練腳本的必經路徑

- 位置：`invest_ml/train/ledger.py:132`、`invest_ml/train/finalist_pc_modreg.py:40`、`invest_ml/train/rl_train.py:43`。
- 失效情境：研究者多次調 feature/model/threshold 後，只把最佳結果寫入 notes；程式沒有強制留下 trial record。B1/B2/B3 這種多分支探索尤其容易形成未記帳的 multiple testing。
- 影響：online-FDR 紀律無法靠 repo 自動執行。
- 建議：將 TrialLedger 寫入所有 train/eval CLI，沒有 ledger entry 不產 artifact；hold-out look 要有 machine-readable flag。

### 🟠 PLAUSIBLE — split/embargo 規則與實際 driver 可能不一致

- 位置：`invest_ml/feature/split.py:94`、`invest_ml/train/finalist_pc_modreg.py:49`、`invest_ml/train/finalist_pc_modreg.py:87`、`invest_ml/train/finalist_pc_modreg.py:94`。
- 失效情境：feature 在全 panel 上先建好，再用手寫 `_in()` 分 train/select/holdout。若最長 rolling lookback 是 60 bars，但 boundary gap 只有約 31 calendar days，boundary 後第一段 scoring rows 的 rolling state 會包含前一段資料。這在 live trading 上可能是可用歷史，但與 `split.py` 的保守 embargo 契約不一致。
- 影響：若團隊把 embargo 視為必須覆蓋 feature lookback，現有 driver 會違反內部規則。
- 建議：用 `split_train_select_holdout(max_lookback=...)` 統一切分，或明確文件化「允許用過去 rolling state，但不允許 label overlap」，並在 boundary 後 drop warm-up rows 做敏感度檢查。

### 🟠 PLAUSIBLE — daily exact missing 應定義為 NaN 還是 zero

- 位置：`invest_ml/feature/align.py:99`、`invest_ml/feature/align.py:123`、`invest_ml/feature/enrich.py:91`、`invest_ml/feature/enrich.py:107`。
- 失效情境：broker/lending 某日無紀錄若代表「無活動」，保留 NaN 會讓模型把 source coverage / 交易活躍度混在一起；若代表「未知」，補 0 又會製造假訊號。
- 影響：新特徵樣本分布與缺值路由可能偏掉。
- 建議：每個 daily source 在資料字典中明確定義 missing semantics；必要時在 enrich 前分成 `value` 與 `is_observed` 兩個 feature。

### 🟡 CONFIRMED — full_feature_spec integration tests 尚未覆蓋 broker/lending 實際 enrich

- 位置：`tests/test_enrich.py:112`、`tests/test_enrich.py:130`、`tests/test_tw_stock_loader.py:567`。
- 失效情境：`test_enrich_real_symbol_2330_has_new_features` 的可用性檢查沒有要求 broker 檔存在，最後也只 assert `fund_roe`、`div_cash_yield`、`big_holder_pct`；`load_broker` 有 loader test，但沒有確認 `enrich_panel()` 到 `broker_net_norm` 的整合結果。
- 影響：broker/lending loader 可單測通過，但 full feature matrix 仍可能缺 coverage 或對齊錯。
- 建議：新增 frozen universe subset 的 real-data integration test，輸出每個 source/feature 的非 NaN 覆蓋率與日期範圍。

### 🟡 PLAUSIBLE — scaler JSON 對 all-NaN 欄位可能產生非標準 JSON

- 位置：`invest_ml/feature/normalize.py:105`、`invest_ml/feature/normalize.py:114`。
- 失效情境：`TrainFitScaler.save()` 將 NaN float 直接交給 Python `json.dump()`；Python 會輸出 `NaN`，但這不是 strict JSON。若 artifact 被其他語言或 strict parser 讀取會失敗。
- 影響：跨工具 artifact portability 下降。
- 建議：存檔前將 NaN 顯式轉成 `null` 或禁止 all-NaN scaler 欄位進 artifact。

## Q4 — `task.md` 是否需要調整？

### 🔴 G0：改成「broker materialize 對帳閘門」，先解決文件狀態矛盾

- 現況判斷：G0 在 `task.md` 仍是進行中；`docs/02` 卻寫 backfill 已完成。這會阻塞 T2/T3 的可信執行。
- 建議 DoD：列出 64 分區 row count/hash、frozen universe 300 檔 coverage、缺檔 symbol、最早/最晚日期、`broker_top15_net = buy - sell` 對帳、至少兩檔 real-symbol enrich smoke。
- 狀態建議：若對帳通過就標 done；若只是 loader 已接但全量未驗證，G0 仍保留 blocker。

### 🔴 Q-6：升為正式 full-universe retrain 前置

- 現況判斷：`task.md` 把 Q6 放在 lower priority，但 U1 已納入下市股，下一次正式訓練會直接受影響。
- 建議 DoD：delisted terminal outcome 表、label/reward censor 規則、下市前後樣本測試、docs/07 移除已解項。
- 狀態建議：不阻塞小樣本 T1 smoke；阻塞 T2/T3 的正式結論或任何 booked verdict。

### 🔴 P-3：升為 `full_feature_spec()` 使用前置

- 現況判斷：目前新 feature 已接好，但揭露時點未確認欄位不應直接進 finalist。
- 建議 DoD：欄位級 PIT 表、FeatureSpec 支援 per-feature lag 或排除清單、leakage audit 覆蓋 P-3 欄位。
- 狀態建議：若短期查不完，先建立 denylist，T2 僅用已確認 lag 的 feature block。

### 🟠 T1：保留，但 DoD 要更硬

- 現況判斷：T1 是正確下一步之一，但它應是資料/特徵 readiness gate，不是單純跑通 `full_feature_spec()`。
- 建議 DoD：frozen universe subset、all-source manifest、coverage table、NaN table、strict leakage audit、boundary warm-up policy、TrialLedger entry、無 hold-out。
- 狀態建議：可在 G0 對帳同時做 subset smoke，但正式通過需依賴 G0/P3 的最小決策。

### 🟠 T2：改成 select-only A/B，不碰 hold-out

- 現況判斷：原 DoD 的「select/holdout gross/net lift 表」不符合 hold-out 保留原則。
- 建議 DoD：train/select only；比較 baseline price+chip、已確認新 feature blocks、exit-managed/cost variant；記錄每次 trial；產出唯一 finalist 候選。
- 狀態建議：hold-out 欄位從 T2 刪除，移到 T3。

### 🟠 T3：保留為唯一 finalist freeze + hold-out verdict

- 現況判斷：T3 的方向正確，但需加 artifact/data/ledger 條件。
- 建議 DoD：finalist artifact 包含 model/scaler/threshold/feature spec/universe/data manifest/split/label/cost/trial id；只做一次 hold-out verdict；輸出 `p_value`、matched-N null、gross/net sensitivity、signal overlap/Jaccard。

### 🟠 U1/U2：標成已完成，殘留工作拆成新前置

- 現況判斷：U1/U2 在 docs 已完成，但 `task.md` 狀態快照仍有「booked verdict 待 U2」等過時語句。
- 建議：把 U1/U2 移到 done 區；另開「U3：訓練入口統一 frozen universe」，覆蓋 RL/B2/B3/revenue scripts。

### 🟠 A1：若新 feature 進 finalist，必須提前到 T3 前

- 現況判斷：目前 `signals(df)` 不支援需要 `enrich_panel()` 的 full feature artifact。
- 建議：若 T2 選出的 finalist 用新資料源，A1 是 T3 前置；若 T3 改用 precomputed panel masks 裁決，則 A1 DoD 要明確改寫為「artifact 宣告 panel-mask only」。

### 🟠 S1：short branch 前置，不阻塞 long-only T1/T2

- 現況判斷：S1 對 long-only `lgbm_pc_modreg_v3` 類型不是 blocker；對 B2 short-side 是 blocker。
- 建議：把 S1 標成「short verdict gate」，並在 `SupervisedSignalModel(direction="short")` 切到 short-specific mask。

### 🟡 Backlog：exit-managed accel / cost calibration 應上移為 select-only 候選

- 現況判斷：既有 edge 很薄，單純加特徵不一定解決經濟可用性。
- 建議：把「成本校準 + exit-managed / longer-horizon accel」從 Backlog 上移到 T2 的候選比較，不一定先於 feature smoke，但應先於下一個 booked finalist。

### 建議修訂後執行順序

1. `G0` broker materialize 對帳與文件狀態同步。
2. `U3` 所有訓練/評估入口預設使用 `universe/tw_long_tb_v1.json`，動態 universe 只作 diagnostic。
3. `P-3-min` 欄位級 PIT/data_lag 決策；查不完的欄位先 denylist。
4. `Q-6-min` 下市股 terminal outcome/censor 規則；正式 full-universe retrain 前必過。
5. `T1` frozen subset feature readiness gate：all-source manifest、coverage、NaN、leakage、embargo/warm-up、ledger。
6. `T2` select-only A/B：baseline、新 feature blocks、exit-managed/cost variants；不碰 hold-out。
7. `A1` 若 finalist 使用新資料源，先完成 enriched adjudication path 或明確改用 precomputed masks。
8. `S1` 若任何 short 候選要進 finalist，先完成 short suspension / borrow tradability gate。
9. `T3` freeze 唯一 finalist artifact，跑一次 hold-out adjudication，記 TrialLedger/online-FDR。
10. `docs/README.md`、`docs/06`、`docs/07`、`task.md` 同步更新已完成/未解狀態。
