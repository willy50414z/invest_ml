# B2 — 監督式擴充（supervised breadth expansion）：研究計畫

**主題**：把既有監督式 finalist（`lgbm_pc_modreg_v3`，LightGBM triple-barrier long、price+chip 18 特徵、
已 book 進 online-FDR family `ext::tw_long_tb::2022-2023`）**沿廣度（breadth）而非深度（depth）擴充**：
(a) short-side 鏡像、(b) sector 特徵重做、(c) 更多模型族。
**規劃者**：subagent(Claude)。**狀態**：規劃中（本檔為計畫，未執行任何訓練/裁決）。

> 共同鐵律（見 `../README.md` 與 `CLAUDE.md`）：生成歸 ML、裁決歸 invest_lab；生死線切分；成本 flat 0.5%
> round-trip、`net@0.5% = observed − 0.005`（獨立 gate，不進 p 值）；市場原語建在 `invest_lab.indicators`、
> ML 特徵工程留 `invest_ml.feature`；本支線只產 entry/exit mask，**絕不重寫 outcome/null/metrics**。

---

## 0. 現況錨點（擴充的基準）

| 項目 | 值 | 出處 |
|------|----|------|
| finalist | `lgbm_pc_modreg_v3`（LGBM long、moderate 正則） | `notes/lgbm_pc_modreg_v3-裁決報告.md` |
| 特徵 | price 11 + chip 7 = 18（**皆 per-symbol**，`price_chip_feature_spec`） | `feature/enriched.py` |
| 切分 | train 2015-01-01~2020-12-31 / select 2021-02-01~2021-12-31 / holdout 2022-02-01~2023-12-31，embargo ≥20 交易日 | `feature/split.py` |
| 宇宙 | 300 檔（price∩chip、排除 ETF、依 ticker 取前 300） | 裁決報告 §2 |
| 標籤 | triple-barrier `horizon=10, tp=0.06, sl=0.03`，`y=(label>0)`（僅內圈） | `feature/labels.py` |
| 操作點 | select 段分數 95 百分位（top ~5%）→ 選擇性進場 | 裁決報告 §6 |
| 裁決 | `run_pooled`，pooled matched-N，`horizon="21D"`，`take_profit=0.06/stop_loss=0.03` | `adjudicate/run.py` |
| 判決 | n=2,209、observed **+0.76%**、null +0.44%、**p=0.00010**、PF 1.45 | 裁決報告 §9 |
| 帳本 | family `ext::tw_long_tb::2022-2023`，family_size **1**，verdict=pass | 裁決報告 §10 |

**已知 sector 冗餘**：受控 A/B（裁決報告 §7a）顯示 price+chip+sector(20) 的 holdout top1% lift 僅 +0.38%，
僅比 price+chip(18) 的 +0.36% 多 0.02%——sector 在 chip 之上近乎冗餘。裁決報告 §13 明言「sector 冗餘可能是
**特徵設計問題**（`peer_percentile`、產業輪動時序），值得重做而非放棄該資料源」——這正是 (b) 的授權。

---

## 1. 假設與「為何走廣度」

既有 finalist 是**單一方向、單一模型、單一橫斷面設計**的 modest 訊號（win<50%，靠 2:1 barrier 撐正期望）。
深度加厚（調參、conviction-gate）在 B1 已證多半失敗、且弱訊號 train≫oos 落差是常態非可修過擬合。
因此 B2 賭**廣度能帶來正交 alpha**，三條各有獨立的正交論證：

1. **(a) short-side**：多頭 edge 來自「法人買超 + 突破結構」的**上行**不對稱；下行崩跌的驅動（融券軋空反轉、
   法人調節、跌破結構）與上行**機制不同**，因此 short 訊號的報酬序列**與 long 低相關**，是真正的新 alpha 來源
   （而非 long 的線性反面）。台股報酬分佈左偏、下行波動更大，理論上 short 的 barrier 命中結構也不同。
2. **(b) sector 重做**：現行 sector 冗餘幾乎確定是**設計缺陷**——`sector_rs_20` 與自身 `ret_20`/`bias` 高度共線
   （都測「這檔漲多少」），只是換個基準扣掉沒有加新資訊；且只有單一 window、無「輪動時序」。正確的橫斷面設計
   （**同業百分位**去掉 sector-beta、**產業輪動排名的變化率**捕捉時序、**chip 的橫斷面百分位**去掉全市場 flow 水位）
   應該產生與 per-symbol 特徵**正交**的維度。冗餘不是資料源沒用，是特徵沒榨對。
3. **(c) 更多模型族**：同一組 price+chip 特徵，不同學習器（XGBoost / HistGBM）對 feature interaction 的
   歸納偏好不同；若某族在 select 上**既更強又與 LGBM 訊號去相關**，代表它覆蓋了 LGBM 漏掉的區域，
   ensemble 可拿到 diversification。但**警告**：同特徵同標籤的不同樹模型多半**高度相關**，這條的正交性最弱、
   最可能只是換皮——所以 (c) 的 go/no-go 門檻要額外要求「訊號去相關」，見 §2c。

**廣度的代價**：每條拿去 book 的 finalist 都花 online-FDR alpha-wealth（family 目前只有 1 筆）。廣度擴充
**花 FDR 預算很快**，所以計畫的核心不是「全做」，而是**排序 + 每步 go/no-go**，只讓在 select 上證明有料的變體
去看 holdout、去 book（見 §4、§5）。

---

## 2. 三條子計畫的具體設計

三條共用不變量：同一 300 檔宇宙、同一三段切分、同一 embargo、成本 flat 0.5%、scaler/門檻只在 train/select 擬合。
下面只列各自的「特徵/標籤/方向、reuse vs new、確切裁決呼叫、FDR 影響」。

### (a) short-side 鏡像

- **方向 / 標籤**：`direction="short"`。favorable = **下跌**。需要**短邊 triple-barrier 標籤**：進場價 `close[t]`，
  獲利障礙為向下 `entry*(1-tp)`、停損障礙為向上 `entry*(1+sl)`；同一根同時觸及時**保守解到停損（向上）**
  （對稱於 long 版把模糊解到 sl 的規則，永不高估 edge）。`y=(label>0)`（label>0 表先觸下行獲利障礙）。
- **reuse vs new**：
  - **reuse**：`build_features` + `price_chip_feature_spec`（同 18 特徵，short 也吃同一批 price+chip 訊號）、
    `TrainFitScaler`（tree 不需）、`SupervisedSignalModel`（已支援 `direction="short"`，見 `train/supervised.py`）、
    `run_pooled`、整個 provenance/reproducibility gate。
  - **new**：`feature/labels.py` 加一條短邊路徑（`make_labels(..., side="short")` 或 `make_short_labels`），
    復用 `_label_one` 的 first-passage 骨架、只翻轉障礙方位與保守解方向。**新增** short-tradability sidecar：
    可否放空（可借券/可融券、非停券期、非平盤下限制標的）——見 §3。
- **確切裁決呼叫**（pooled，與 long finalist 對稱）：
  ```python
  from invest_ml.adjudicate import run_pooled
  run_pooled(model, holdout_frames,
             horizon="21D", adjudicate_range=("2022-02-01","2023-12-31"),
             seed=7, direction="short",
             take_profit=0.06, stop_loss=0.03,   # 量級；invest_lab 依 direction 算報酬
             mode="verdict", model_artifact_path=<artifact.json>)
  ```
  用 **pooled**（同 long：edge 是 basket 現象，單檔挑漂亮的 = 靜默多重測試）。
- **FDR 影響**：short 預測的是**不同 target（下行）**，誠實的歸屬是**新 family `ext::tw_short_tb::2022-2023`**
  （不與 long 同池混算 BH，因為兩者不是同一虛無）。但**整個 B2 廣度擴充是一場 meta-search**，即使分家，
  也必須把 short 的每次 booked look 記入試模計數、依 §4 排序，避免用「多開一個 family」偷渡多重測試。
  → **決策**：short book 進 `ext::tw_short_tb::2022-2023`（family 首筆），但只在 select go/no-go 通過後才看 holdout。

### (b) sector 特徵重做

- **特徵（全部 panel / 橫斷面，unshifted 原語 + `build_features` 統一 shift(1)）**：
  1. **`peer_pct_ret_20`**：20 日報酬在「同日 × 同 sector」的百分位——直接用**已存在但未接線**的
     `invest_lab.indicators.sector.peer_percentile(values, sector, min_peers=5)`。去掉 sector-beta，
     只留「在同業裡相對強弱」，理論上與自身 `ret_20`（絕對強弱）正交。
  2. **`peer_pct_chip_20`**：把 `foreign_net_ratio`（或 `total_net_ratio`）做 `peer_percentile`——
     去掉全市場法人 flow 水位，只留「這檔在同業裡被買超的相對程度」。這是現行 chip 特徵沒有的橫斷面維度。
  3. **`sector_rot_accel`**：`sector_momentum_rank` 的**變化率**（Δrank over 5/20 日）——捕捉「產業輪動時序」
     （輪動剛啟動 vs 已到頂），現行只有 rank 水位、無時序。
  4.（選）多 window：peer_percentile 各取 5/20/60，讓模型自選時間尺度。
- **reuse vs new**：
  - **reuse**：`sector.peer_percentile` / `sector_momentum_rank` / `sector_relative_strength`（原語都在 invest_lab、
    point-in-time、unshifted）、`enriched.py` 的 `_sector_map()`（`primary_sector_map(load_industry())`）、
    `build_features` 的 panel-kind 路徑、`SupervisedSignalModel.panel_entry_mask` +
    `PrecomputedSignalModel`（**橫斷面 finalist 的既定裁決路徑**：panel 打分→凍結 per-symbol mask→餵 invest_lab）。
  - **new**：在 `feature/enriched.py` 加上述 panel features 的 named wrapper（`__qualname__` 穩定→provenance hash 穩）、
    一個新的 `sector_redo_feature_spec()`（= price+chip 18 + 上列新 sector 特徵），並在 `train/supervised.py` 用
    `required_columns` 設定：新 sector 欄位允許 NaN（小同業群 <min_peers 時由 tree 原生路由），僅 price+chip
    當 warm-up gate（`panel_entry_mask` 已支援此語義）。
- **確切裁決呼叫**（橫斷面 → 先 panel 打分凍結，再 pooled）：
  ```python
  from invest_ml.train.supervised import SupervisedSignalModel, PrecomputedSignalModel
  panel_mask = model.panel_entry_mask(holdout_panel)      # 橫斷面在此重建
  # 凍結 panel_mask → 每檔 PrecomputedSignalModel(panel_mask, symbol=sym)
  from invest_ml.adjudicate import adjudicate_masks_pooled
  adjudicate_masks_pooled(holdout_frames, frozen_entry_masks,
             horizon="21D", adjudicate_range=("2022-02-01","2023-12-31"),
             seed=7, direction="long", take_profit=0.06, stop_loss=0.03,
             mode="verdict", model_artifact_path=<artifact.json>)
  ```
- **FDR 影響**：這是**同一 long target 的新 finalist**（只是加了 sector 特徵）→ book 進 **同一 family
  `ext::tw_long_tb::2022-2023`**，與現有 `lgbm_pc_modreg_v3` **共花 alpha、一起被 merged-BH 控制**。
  因為與 finalist 高度重疊（共用 18 特徵），只有在 select 上「新增 sector 後 net@0.5% 明顯優於純 price+chip」
  才值得再開一筆 booked look；否則只更新特徵設計筆記、不 book（見 §4 go/no-go）。

### (c) 更多模型族

- **模型 / 特徵 / 標籤 / 方向**：同 price+chip 18、同 triple-barrier 標籤、同 95 百分位門檻（select 上調）、
  `direction="long"`。候選學習器：
  1. **XGBoost `XGBClassifier`**（對照 LGBM 的 moderate 正則：`n_estimators≈200, learning_rate=0.03,
     max_depth=4, min_child_weight≈500·(scale), reg_lambda≈5, subsample=0.7, colsample_bytree=0.7,
     scale_pos_weight=(neg/pos), random_state=7`）。
  2. **sklearn `HistGradientBoostingClassifier`**（原生缺值路由、與 LGBM 演算法近親但實作不同）。
  3. **簡單 ensemble**：LGBM 與 XGB 的 `predict_proba` 做**平均或 rank-average**，再套同一門檻——當作**單一** finalist。
- **reuse vs new**：幾乎全 reuse——`proba_scorer(estimator)` + `SupervisedSignalModel` + `run_pooled` 完全不動
  （tree 不需 scaler）。**new** 僅：訓練 driver 換 estimator、ensemble 的平均 scorer（一個 `Scorer` closure）。
- **確切裁決呼叫**：與 long finalist 完全相同（`run_pooled`、`direction="long"`、`horizon="21D"`、tp/sl 0.06/0.03、pooled）。
- **FDR 影響（最關鍵）**：同特徵同標籤的不同樹模型**訊號多半高度相關**，book 一堆近重複 = 花 alpha 買不到新發現。
  → **規則**：一個模型族只在同時滿足 (i) select net@0.5% **勝過 LGBM 一個實質幅度**、且
  (ii) 其 entry mask 與 LGBM 的 **Jaccard 重疊夠低**（訊號真的去相關，如 Jaccard <0.7）才值得 book。
  否則**優先 book ensemble 這單一 finalist**（拿 diversification），而非 N 筆相關的個別模型。全部進
  **同一 family `ext::tw_long_tb::2022-2023`**。

---

## 3. 生死線 & 洩漏檢查表（子計畫專屬）

**通用（三條都適用）**：
- scaler（若用）與門檻百分位**只在 train/select 擬合**，holdout 套凍結參數；holdout 只看**最後一次**、不回頭調。
- 標籤 forward-looking，只當 target、**絕不進 X**；tail-horizon 無未來的列保持 NaN 剔除（勿誤判 0 汙染訓練）。
- embargo ≥20 交易日、`split_train_select_holdout` fail-closed 斷言時序不重疊。
- finalist 先凍結 artifact（模型檔＋訊號序列＋元資料）再交裁決；reproducibility gate 要求兩 repo git clean。

**(a) short-side 專屬**：
- **放空可行性（caveat，可能無資料）**：台股 short 不是 long 的鏡像——(i) **可借券/可融券**才可空，冷門股常無券源；
  (ii) 歷史上多數標的有**平盤下不得放空**限制（僅部分放寬）；(iii) **停券期**（除權息、股東會過戶）不可空；
  (iv) 借券成本/券商費率**不在 flat 0.5%** 內。→ short-tradability sidecar 若資料不足，**明確標注 caveat**：
  裁決可過但實盤 net edge 可能**不可實現**；net@0.5% 對 short 是**樂觀下界**（未計借券成本）。
- 短邊標籤的保守同-bar 解方向**必須翻轉**（解到向上停損）——若沿用 long 版會系統性高估 short edge（洩漏式樂觀）。
- short 的 favorable-move 分佈與 long 不同（下行波動大），門檻百分位需在 select **獨立重調**，不可沿用 long 的 0.7172。

**(b) sector 重做專屬（橫斷面 point-in-time）**：
- **同日橫斷面**：`peer_percentile` 只用**同一日**同業值排名——只要輸入已經 `build_features` shift(1)，就不看未來；
  但要確認排名的輸入是**已 shift 的欄位**（在 panel-kind 特徵裡計算，`build_features` 對 panel 輸出一律再 shift(1)，
  需驗證 shift 施加在「排名之後」不會破壞當日橫斷面語義——排名是同日內、shift 只沿時間軸移，安全）。
- **sector 成員 point-in-time caveat**：`load_industry` 是**當前**分類，缺歷史重分類 → 早年的 sector 歸屬可能有
  前視（一檔後來才轉入某產業卻被回溯歸入）。標注 caveat；影響應小（root-level sector 少變動）。
- **survivorship / 上市時點**：未上市/剛上市的名字不應進當日橫斷面排名——`min_peers`/NaN 已處理，但需確認
  IPO 前無資料列被計入。
- **小同業群**：`min_peers=5` / `min_members=3` 的群體給 NaN，由 tree 原生路由；勿 fillna(0)（會被當「中位百分位」汙染）。

---

## 4. 里程碑（cheap→expensive，每步 select go/no-go 後才看 holdout / book）

| # | 里程碑 | 成本 | 產出 / go 條件（都在 **select**，未碰 holdout） |
|---|--------|------|-----------------------------------------------|
| **M0** | 重跑並釘住 finalist recipe（把 driver 從 scratchpad 收進 repo，成為可重跑基準） | 低 | finalist 在 select 的 net@0.5% / top5% lift 重現，當成後續比較 baseline |
| **M1 = (c) v0** | XGBoost drop-in（reuse 全 harness） | **最低** | select top5% lift 與 net@0.5% ≥ LGBM baseline，**且** entry-mask 與 LGBM Jaccard 記錄下來 |
| **M2 = (c) 續** | HistGBM + **ensemble(LGBM+XGB)** | 低 | ensemble select net@0.5% 勝單模型；否則放棄 (c) 的 booking |
| **M3 = (b)** | sector 重做特徵 + panel 打分 | 中 | 加 sector 後 select net@0.5% **實質勝過**純 price+chip；否則只更新特徵設計筆記、不 book |
| **M4 = (a)** | short-side 標籤 + short-tradability + 訓練 | **最高**（新標籤+資料+caveat） | short 在 select 有正的 net@0.5% 與可接受 p(dry)；short-tradability 資料到位或 caveat 明列 |
| **M5** | **booking 決策會**：依 §5 排序，決定哪幾條真的花 alpha 看 holdout | — | 只有通過 select 門檻且值得花 FDR 的變體，才 `mode="verdict"` 看 holdout 並 book |

- **每步規則**：先在 select 用 `mode="dry"` 評估（不動 reproducibility gate、不進帳本、可自由迭代），
  記一列進 `results.md`（日期、變體、段、n、observed、net@0.5%、PF、p(dry)、結論）。
- **holdout 是單次終看**：只有 M5 選中的變體才 `mode="verdict"` 跑 holdout；跑完即凍結，不因結果回頭改。
- **排序理由**：(c) 最便宜（全 reuse）先做，順便驗證「同標籤換模型多半相關」的假設、校準 go/no-go 門檻；
  (b) 中等且有明確設計授權；(a) 最貴（新標籤+放空資料+最多 caveat）但**潛在正交性最高**——放最後但**別跳過**。

---

## 5. 風險與干擾（confounds）

1. **short 不是鏡像**：台股放空限制/不對稱（借券券源、平盤下限制、停券、借券成本不在 flat 0.5%）→ short 即使
   裁決 p 值漂亮，實盤 net edge 可能不可實現。**緩解**：short-tradability sidecar gate 進場、net@0.5% 標注為
   樂觀下界、report 明列借券成本未計。
2. **sector 橫斷面洩漏**：point-in-time 成員歷史缺失（前視歸屬）、survivorship、小群 fillna 汙染、shift 施加點。
   **緩解**：§3(b) 檢查表逐項；用既有 point-in-time 原語、NaN 由 tree 路由不 fillna。
3. **FDR 預算耗盡 / 相關 booking 偷渡多重測試**：廣度花 alpha 快；(c) 的近重複模型尤其危險。
   **緩解**：(i) (c) 用 ensemble 當**單一** booked finalist、以 Jaccard 去相關門檻擋近重複；
   (ii) short 分到 `ext::tw_short_tb::2022-2023` 新 family（不同 target），但仍記入 meta-search 試模計數；
   (iii) 每個 dry 迭代都記帳（`results.md`），只有 select 過關者才升級 verdict——凍結在先、holdout 在後。
4. **廣度只是換皮、無真正交 alpha**：(b)/(c) 與 finalist 共用特徵 → 可能只是重測同一 edge。
   **緩解**：go/no-go 不只看「更好」，還要看「**去相關**」（訊號 Jaccard / 報酬序列相關），沒有 diversification 就不 book。
5. **matched-N 獨立性假設**（沿用 finalist 警示）：重疊 21D horizon + 橫斷面 beta → effective N < n、真 p 略高。
   short 下行更同步（崩盤 beta 更高）→ short 的 effective N 折扣**更重**，解讀 p 值要更保守。

---

## 6. 第一實驗規格（v0，precise-enough-to-implement）

**v0 = M1：XGBoost drop-in（子計畫 (c)）**——選它當 v0 因為**全 reuse 現有 harness**、是模型族多樣性最乾淨的
apples-to-apples 測試，並用來**校準 §4 的 select go/no-go 門檻**，成本最低、風險最小。

- **宇宙**：同 finalist 的 300 檔（price∩chip、排除 ETF、依 ticker 前 300），`load_joined`。
- **切分**：train `2015-01-01..2020-12-31` / select `2021-02-01..2021-12-31` / holdout `2022-02-01..2023-12-31`，
  `embargo="30D"`（≥ 最長 lookback；`split_train_select_holdout` fail-closed）。**v0 只碰 train+select**。
- **特徵**：`price_chip_feature_spec()` 原封不動（price 11 + chip 7 = 18；公式見 `feature/build.py` 與
  `feature/enriched.py`，`build_features` 統一 shift(1)）。tree 模型**不套 scaler**。
- **標籤**：`make_labels(panel, horizon=10, tp=0.06, sl=0.03)`，`y=(label>0)`；tail-horizon NaN 列剔除。
- **模型**：`XGBClassifier(n_estimators=200, learning_rate=0.03, max_depth=4, min_child_weight=... ,
  reg_lambda=5.0, subsample=0.7, colsample_bytree=0.7, scale_pos_weight=neg/pos, tree_method="hist",
  random_state=7)`（對照 LGBM moderate 正則；`min_child_weight` 取一個與 LGBM `min_child_samples=500`
  量級相當、在 train 上不過擬合的值，於 select 上微調）。
- **門檻規則**：`scorer = proba_scorer(xgb, positive_label=1)`；在 **select** 段取分數的 **95 百分位**為 threshold，
  `SupervisedSignalModel(scorer, price_chip_feature_spec(), threshold=<select p95>, direction="long",
  required_columns=<price+chip 全欄>)`。門檻凍結後不再動。
- **select 評估（dry）**：
  ```python
  from invest_ml.adjudicate import run_pooled
  res = run_pooled(model, select_frames,
                   horizon="21D", adjudicate_range=("2021-02-01","2021-12-31"),
                   seed=7, direction="long", take_profit=0.06, stop_loss=0.03,
                   mode="dry")   # dry：不進帳本、可迭代
  # 記錄 res["n"], res["observed_mean"], net@0.5% = observed_mean-0.005,
  #      res["metrics"] PF, res["p_value"]
  ```
- **去相關檢查（go/no-go 的第二軸）**：在 select 上計算 XGB entry-mask 與 finalist LGBM entry-mask 的
  **Jaccard**；記錄之。若 XGB 未同時「net@0.5% ≥ LGBM baseline」且「Jaccard 夠低（<0.7）」，則**不單獨 book**，
  轉 M2 做 ensemble。
- **go → holdout/book（僅 M5 選中才做）**：`mode="verdict"`、`adjudicate_range=("2022-02-01","2023-12-31")`、
  凍結 `artifact.json` 傳 `model_artifact_path`、兩 repo git clean 過 reproducibility gate；book 進
  `ext::tw_long_tb::2022-2023`（與 finalist 共花 alpha、merged-BH 一起控制）。
- **成本 gate**：獨立回報 `net@0.5% = observed − 0.005`，不進 p 值。

**後續 v0（follow-on，非本次）**：(b) v0 = 在 18 特徵加 `peer_pct_ret_20` + `peer_pct_chip_20` +
`sector_rot_accel`，走 `panel_entry_mask` → `PrecomputedSignalModel` → `adjudicate_masks_pooled`（long、同 family）；
(a) v0 = 短邊標籤（down-tp 0.06 / up-sl 0.03、保守解向上）+ short-tradability sidecar，`direction="short"`、
`run_pooled` book 進 `ext::tw_short_tb::2022-2023`。兩者都先在 select dry 過 §4 go/no-go 才升級。

---

*相關程式*：`invest_ml.feature.{build,enriched,labels,normalize,split}`、
`invest_ml.train.supervised.{SupervisedSignalModel,PrecomputedSignalModel,proba_scorer}`、
`invest_ml.adjudicate.{run.run_pooled,run.adjudicate_masks_pooled,provenance}`、
`invest_lab.indicators.{sector.peer_percentile,sector.sector_momentum_rank,sector.sector_relative_strength,chip.*}`、
`research_workflow_v3.engine.adjudicate_external_signal_pooled`。
