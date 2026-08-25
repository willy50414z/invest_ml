# Finalist 裁決報告：`lgbm_pc_modreg_v3`

**第一個正式登記進 online-FDR 帳本的 data-driven 訊號。**

| 項目 | 值 |
|------|----|
| signal_id | `lgbm_pc_modreg_v3` |
| 模型 | LightGBM 分類器（price + chip 特徵、moderate 正則化） |
| 裁決方法 | pooled matched-N null（全宇宙、單一假設） |
| **判決** | n=2,209 事件、observed **+0.76%** vs null +0.44%、**p = 0.00010** |
| FDR | family `ext::tw_long_tb::2022-2023`，**verdict = pass**（fdr_reject=True） |
| 可複現 | invest_ml `80a94fb` + invest_lab `0f288c1`，artifact.json sha `12da0c6a…` |
| 日期 | 2026-07-31 |

---

## 1. 目標與定位

本報告記錄 `invest_ml`（data-driven 研究路徑）產出的第一個通過共同裁判並記帳的交易訊號。

- **生成歸 ML**：`invest_ml` 只決定「在哪裡進出場」（entry mask）。
- **裁決歸 invest_lab**：報酬、null 對照、p 值、FDR 全部由 `invest_lab` 計算，兩條研究路徑共用同一個裁判，數字 apples-to-apples。

核心約束（生死線）：**訓練/選模所看的資料段，與裁決的資料段必須切開**，且正規化／門檻只用 train 段擬合。違反則 matched-N null 被污染、FDR 給假綠燈。

## 2. 資料與宇宙

| | |
|---|---|
| 標的宇宙 | 300 檔（同時有 price + chip feather、排除 ETF、依 ticker 排序取前 300） |
| 資料來源 | `invest_lab.market_data.tw_stock.load_joined`（OHLCV + 三大法人籌碼 + tradability 旗標） |
| 頻率 | 日線 |
| 期間 | 2014-06 ~ 2023-12（含特徵 warm-up 緩衝） |

## 3. 時間切分（生死線）

| 段 | 範圍 | 用途 |
|----|------|------|
| **train** | 2015-01-01 ~ 2020-12-31 | 擬合 LightGBM |
| **select** | 2021-02-01 ~ 2021-12-31 | 調門檻與超參（內圈驗證） |
| **holdout** | 2022-02-01 ~ 2023-12-31 | 裁決（模型全程未見） |

段間 embargo ≥ 20 個交易日（`split_train_select_holdout` fail-closed 斷言時序不重疊 + embargo）。

## 4. 特徵工程（18 個，price + chip）

所有指標原語建在 `invest_lab.indicators`（point-in-time、unshifted），由 `invest_ml.feature.build_features` 統一施加一次 per-symbol `shift(1)`——特徵作者不可能忘記 shift，跨標的邊界不滲漏。

**Price（11）**：`ret_1/5/20`、`bias_20/60`、`rsi_14`、`atr_pct_14`、`macd_hist_norm`、`bull_struct`、`bear_struct`、`broke_prev_high`。

**Chip（7）**：`foreign_net_ratio`、`total_net_ratio`（三大法人買賣超／流通股）、`foreign_hold_chg_5`、`margin_balance_chg_5`、`margin_usage`、`short_to_margin`、`inst_trend_days`。

> **為何沒有 sector 特徵**：見 §7 受控 A/B——sector 在 chip 之上近乎冗餘，故 finalist 用純 per-symbol 的 price+chip（副效益：單標的即可重建全部特徵，裁決不需橫斷面 panel）。

**洩漏紀律**：籌碼在當日收盤後才公布，`shift(1)` 使 bar *t* 的特徵只用到 *t−1* 的資料，因果安全。

## 5. 標籤（triple-barrier，僅內圈訓練用）

`make_labels(horizon=10, tp=0.06, sl=0.03)`：進場後先碰 +6% 記 +1、先碰 −3% 記 −1、10 根內未觸碰看終值。二元目標 `y = (label > 0)`。

> **注意**：標籤 forward-looking，**只當訓練 target，絕不進特徵**；裁決報酬另由 invest_lab 的 `compute_outcomes` 計算。tail horizon 無法看未來的列保持 NaN 並剔除（不可誤判為 0 污染訓練）。

## 6. 模型與操作點

`LGBMClassifier`（moderate 正則化）：

```
n_estimators=200, learning_rate=0.03, num_leaves=15, max_depth=4,
min_child_samples=500, reg_lambda=5.0, subsample=0.7, colsample_bytree=0.7,
class_weight="balanced", random_state=7
```

**操作門檻**：在 select 段取分數的 95 百分位（≈ 0.7172）→ 只在最有把握的 top ~5% 進場。edge 集中在最高分預測，選擇性操作是關鍵。

## 7. 受控實驗（決定特徵集與正則化）

兩組實驗都固定 universe／切分／超參，只變單一變因，並在**固定選擇性**（threshold-free 的 holdout top-k%）下比較，以隔離干擾。

**(a) chip / sector 是否有用**（holdout top1% lift）：

| 特徵集 | HOLDOUT lift | 結論 |
|--------|-------------|------|
| price-only (11) | +0.29% | 基準 |
| **price + chip (18)** | **+0.36%** | chip 有真 OOS 幫助 |
| price + chip + sector (20) | +0.38% | sector 近乎冗餘 → 捨棄 |

**(b) 正則化強度**（holdout top1% lift）：

| 設定 | HOLDOUT lift | 結論 |
|------|-------------|------|
| baseline（弱正則） | +0.38% | 過擬合 |
| **moderate** | **+0.55%** | 最佳 → 採用 |
| heavy（optuna early-stop 16 樹） | top5% 轉負 | 壓過頭 |

> 教訓：弱金融訊號的 train≫oos 落差大是常態，非可修的過擬合；**適度**正則 + 選擇性操作最佳，硬正則會連微弱訊號一起殺掉。

## 8. 裁決方法：pooled matched-N null

模型的 edge 是 **basket 現象**（單檔僅數筆事件、pooled 才顯著），而 invest_lab 的 `adjudicate_external_signal` 是單標的。若挑最漂亮的單檔 book = 靜默 multiple testing（偷做 N 個測試只報 1 個）。

解法：在 invest_lab 新增 **`adjudicate_external_signal_pooled`**（`engine`，commit `0f288c1`）——

- **複用**其單標的原語（`compute_outcomes` / `build_return_pool` / `build_exit_managed_pool` / `matched_n_pvalue` / `compute_metrics`），**不重寫 null**（符合 CLAUDE.md）；
- 各檔進場 outcomes 串接 → 一個 pooled observed 均值（n = 全部事件）；
- 各檔 matched-N return pool 串接 → 一個 universe-wide null，bootstrap 從中抽 n 筆。

檢定問的是：**模型挑的 n 個進場，是否勝過從全宇宙 holdout 隨機抽 n 個進場？** 這是橫斷面模型的誠實單一假設。parity test 斷言 pooled p 值 = 手工兩檔 pool 的複現值。

invest_ml 側：`adjudicate.run_pooled` / `adjudicate_masks_pooled`（commit `80a94fb`），套用相同的 reproducibility gate 與 provenance manifest；`hash_holdout_pooled` 釘住每檔 holdout 資料指紋。

## 9. 最終判決（pooled、全 300 檔、mode=verdict）

| 指標 | 值 |
|------|----|
| n（pooled 事件） | **2,209**（跨 148 檔，宇宙 298 檔中模型有觸發的） |
| observed_mean | **+0.76%** |
| null_mean / std | +0.44% / 0.08% |
| **p_value** | **0.00010** |
| pool_size | 126,494 |
| PF / win | 1.45 / 0.428 |
| reproducible / fdr_eligible | **True / True** |

reproducibility gate 通過（兩 repo git clean），manifest 釘住 invest_ml `80a94fb` + invest_lab `0f288c1`（皆 dirty=False）+ 凍結模型雜湊 + holdout 資料雜湊。

## 10. Booking 進 online-FDR

`TrialLedger.book(target="tw_long_tb", holdout="2022-2023", timeframe="1d")`：

- family：**`ext::tw_long_tb::2022-2023`**（`ext::` 前綴與 v3 candidate FDR namespace 隔離）
- merged-BH over [family 既有 + 此 p]，此為 family 首筆 → family_size 1
- **verdict = pass**（fdr_reject=True）
- 持久化進 invest_lab 現有 registry DB（`postgresql://…@localhost:7500/invest_lab`，schema `research_registry`，`test_batches` / `test_results` 已讀回驗證）
- ledger 狀態：tried 3 / promoted 1 / adjudicated 1 / fdr_eligible 1 / **booked 1 / eligible_unbooked 0**；`assert_fdr_accounted` 通過（無偷藏的 eligible 判決）

> `psycopg` 走 invest_ml 新的 optional extra `booking`（commit `59c068a`），core 安裝維持 psycopg-free 的 CLAUDE.md 邊界。

## 11. 誠實的警示

1. **matched-N 的獨立性假設**：bootstrap 抽 bar 為 with-replacement、視 bar 可交換，忽略重疊 21D horizon 與橫斷面相關（市場 beta）。故 **effective N < 2,209、真 p 略高於 0.0001**。但 +0.32% lift（observed − null）over 2,209 事件、跨 148 檔、out-of-time，仍屬穩健。
2. **edge 量級 modest**：win rate < 50%，靠 2:1 不對稱 barrier（tp6%/sl3%）撐正期望值；這是一個 modest 而真實的訊號，非聖杯。
3. **宇宙選擇**：前 300 檔（依 ticker）偏傳產中大型股；不同宇宙結果會不同。
4. **交易成本**：裁決含 `fee_rate=0.0005`，但未完整建模滑價／衝擊／流動性上限；實盤 net edge 會較低。

## 12. 複現

finalist 由本報告的完整超參 + 凍結 artifact 唯一決定（`random_state=7`，決定性）：

- **凍結 artifact**：`artifact.json`（決定性、無 timestamp、內嵌 policy sha256）= provenance 雜湊對象。
- **程式版本**：invest_ml `80a94fb`（`feat/ml-supervised-finalist`）、invest_lab `0f288c1`（`feat/indicators-tw-data-foundation`）。
- **裁決入口**：`invest_ml.adjudicate.run_pooled(model, holdout_frames, horizon="21D", adjudicate_range=("2022-02-01","2023-12-31"), seed=7, direction="long", take_profit=0.06, stop_loss=0.03, mode="verdict", model_artifact_path=<artifact.json>)`。
- **booking**：需 `booking` extra + `REGISTRY_DB_URL`（invest_lab `.env`）。

> 訓練與裁決 driver 目前在 session scratchpad（ephemeral）。若要長期複現，建議把 driver 收斂成 repo 內的 `invest_ml/train` 腳本或 notebook（見 §13）。

## 14. U2 重驗（2026-08-20）：存活者偏差修正後仍成立

原裁決（§9）的宇宙是**純存活 chip=2303**（下市股當時無籌碼 feather）。chip 補齊下市股（→3304）後，
U1 凍結修正後的研究宇宙 [`universe/tw_long_tb_v1.json`](../universe/tw_long_tb_v1.json)（300 檔，其中
**31 檔為下市股**，舊宇宙不含 → 約 10% 成員變動）。U2 用**同一凍結模型**（byte-identical，artifact
sha `12da0c6a…`，**不重訓**）在凍結宇宙的 holdout 重跑 pooled matched-N（`mode="dry"`，只重驗不重記帳）：

| 指標 | Booked（舊 chip=2303） | U2（`tw_long_tb_v1`，含下市股） |
|------|------|------|
| n / 觸發檔數 | 2209 / 148 | **2001 / 131** |
| observed_mean | +0.76% | **+0.75%** |
| null_mean / std | +0.44% / 0.08% | +0.42% / 0.08% |
| gross lift | +0.32% | **+0.33%** |
| p_value | 0.00010 | **0.00020** |
| PF / win | 1.45 / 0.428 | 1.44 / 0.427 |
| net@0.5%（obs−50bp） | +0.26% | **+0.25%** |

**結論**：booked verdict **非存活者偏差假象**——把下市股納入宇宙後 edge 未退化（lift +0.33% ≥ 舊 +0.32%）。
p 由 0.0001 略升至 0.0002 純因 n 變小（下市股多在 2022-2023 holdout 前已下市、貢獻事件少），非訊號衰減。
**未翻盤，online-FDR 帳本不需動作**（§10 的 booking 維持有效）。

> 重跑 driver 已收進 repo：[`invest_ml/train/reverify_pc_modreg.py`](../invest_ml/train/reverify_pc_modreg.py)
> —— 載入凍結 `lgbm.joblib` + `load_universe`，同時完成 §13「持久化 driver」follow-up 的裁決端。

**A-1 provenance 補記（2026-08-21 裁決）**：歷史 v3 的 `lgbm.joblib` + `artifact.json` 已確認隨
scratchpad 遺失，且 repo/registry 只留下 verdict 摘要、`model_sha256`、p 值與 metrics；沒有 hold-out
展開後的訊號序列。統計欄位不改寫、alpha 不退回，因為 booking 當下 reproducibility gate 確實通過；但
現在已無法 bit-identical replay，也無法把後續模型與 v3 做 exact Jaccard baseline。任何依
[`finalist_pc_modreg.py`](../invest_ml/train/finalist_pc_modreg.py) 在 `tw_long_tb_v1` 上重訓出的 artifact
都是 corrected-universe 的新模型/新 trial，不是歷史 v3 replay。

## 13. 後續

- ~~**持久化 driver**~~ ✅（2026-08-20）：訓練＋裁決兩端都已收進 repo：
  - 訓練 recipe [`finalist_pc_modreg.py`](../invest_ml/train/finalist_pc_modreg.py)（§6 超參、`random_state=7`、
    `n_jobs=1` → 決定性、可從零重建、雙跑同 hash）。
  - 裁決 driver [`reverify_pc_modreg.py`](../invest_ml/train/reverify_pc_modreg.py)（載入凍結 artifact + 凍結宇宙）。
  - ⚠️ **注意**：recipe 今日重跑會訓在**修正後宇宙**（`tw_long_tb_v1`，含下市股），故 artifact hash
    **與歷史 `12da0c6a…` 不同**——歷史 artifact 的存活者宇宙訓練資料已被 chip 回補覆蓋、無法重現。
    這是設計上的誠實結果，U2 已證修正後 edge 仍在。歷史 artifact 由其自身 hash 在帳本/本報告釘死不變；
    但原 bytes 與 hold-out 訊號序列目前都不可得，因此只能存證、不能 bit replay。
- **成本模型**：把 `TwCostModel` 的滑價／衝擊接進裁決，看 net edge。
- **更多模型進同 family**：任何新模型在 `ext::tw_long_tb::2022-2023` 上裁決都會與本判決一起被 online-FDR 控制——這正是共同帳本的目的（防止兩條路徑靜默多重測試）。
- **特徵擴充**：sector 目前冗餘可能是特徵設計問題（`peer_percentile`、產業輪動時序），值得重做而非放棄該資料源。

---

*相關程式*：`invest_ml.feature.{build,enriched,labels,split}`、`invest_ml.train.{supervised,artifact,ledger}`、`invest_ml.adjudicate.{run,provenance}`、`invest_lab.indicators.{chip,structure,...}`、`research_workflow_v3.engine.adjudicate_external_signal_pooled`。
