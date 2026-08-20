# B2 — 監督式擴充：研究結果流水帳

**主題**：擴充監督式訊號廣度（short-side 鏡像、sector 特徵重做、更多模型族），全進同一 FDR family。
**規劃**：subagent(Claude)。計畫見 [plan.md](plan.md)。**狀態**：M1(XGBoost)、M3(b)(sector)、M4(a)(short-side) 皆已跑 select dry；皆未 book。short-tradability caveat 見 [short-tradability-notes.md](short-tradability-notes.md)。

| 日期 | 變體 | 段 | 進場 | n | observed | net@0.5% | PF | p | 結論 |
|------|------|----|------|---|----------|----------|----|---|------|
| 2026-08-01 | lgbm_pc_baseline（重建基準） | select 2021-02~12 | p95 top5% | 2490 | +1.18% | +0.68% | 1.76 | 1.0e-4(dry) | 基準（原 finalist driver 遺失，依裁決報告 §6 超參重建） |
| 2026-08-01 | xgb_pc_v0 | select 2021-02~12 | p95 top5% | 2477 | +1.13% | +0.63% | 1.71 | 1.0e-4(dry) | **未過 M1 go**：net@0.5% 略遜 LGBM（−0.05pp）、PF 較低；且與 LGBM entry-mask **Jaccard=0.731 > 0.70**（訊號高度相關、非正交）。不單獨 book。 |
| 2026-08-01 | sector_redo_v0 | select 2021-02~12 | p95 top5% | 2499 | +1.11% | +0.61% | 1.69 | 4.0e-4(dry) | **未過 M3(b) go**：加 sector 後 net@0.5% **輸**純 price+chip 基準（−0.07pp）、PF 較低；Jaccard=0.696（僅勉強 <0.70）。sector 沒榨出正交 alpha，反而稀釋。不 book。 |
| 2026-08-01 | short_pc_v0 | select 2021-02~12 | p95 short top5% | 2266 | −0.25% | −0.75% | 0.88 | 1.0e-4(dry) | **技巧真實、經濟敗**：observed −0.25% 顯著優於 null −0.60%（p=0.0001，做空的名字跌得比隨機多）→ 有 short-selection 技巧、且機制正交；但 select 2021 大多頭下做空絕對虧損，net@0.5% −0.75%。net gate 慘敗。詳見下方 M4(a) 段。 |

## M1 結論（XGBoost drop-in, `xgb_pc_v0`）

- **設定**：同 300 檔宇宙、同 `price_chip_feature_spec()` 18 特徵、同 triple-barrier 標籤（h=10, tp=0.06, sl=0.03）、
  同 train 2015-01-01..2020-12-31 / select 2021-02-01..2021-12-31、embargo 31d（≥30d）、tree 不套 scaler。
  XGB 參數：`n_estimators=200, learning_rate=0.03, max_depth=4, min_child_weight=100, reg_lambda=5.0,
  subsample=0.7, colsample_bytree=0.7, scale_pos_weight=3.93(neg/pos), tree_method="hist", random_state=7`。
  門檻：select 分數 p95（xgb=0.7198、lgbm=0.7181）凍結。裁決：`run_pooled(mode="dry", horizon="21D", tp/sl=0.06/0.03, seed=7)`。
- **數字**：XGB net@0.5% **+0.63%** vs LGBM **+0.68%**（XGB 略遜 0.05pp）；PF 1.71 vs 1.76；win 0.463 vs 0.470。
  p(dry) 兩者皆觸 bootstrap 下限 1/10001（select 上門檻是就地擬合，p 值不具鑑別力，僅供對照）。
- **去相關**：entry-mask Jaccard **0.731**（交集 2183 / 聯集 2986）——同特徵同標籤只換學習器，訊號如預期高度重疊。
- **go/no-go（plan §4）**：M1 go 需同時 (i) net@0.5% ≥ LGBM **且** (ii) Jaccard < 0.70。**兩軸皆未達**。
  → `xgb_pc_v0` **不單獨 book**（避免花 FDR alpha 買近重複訊號，正是 plan §2c/§5.4 的警示）。
- **對 M2 的建議**：XGB 較弱且高度相關，LGBM+XGB ensemble 的多樣化空間有限（僅 ~27% entry 不重疊、且 XGB 稍微拉低 observed）；
  ensemble 勝過單模型的機率低。建議把 (c) 模型族的 booking 期望值下修，資源優先投向 plan 判斷正交性較高的
  (b) sector 重做與 (a) short-side；若仍要做 M2，視為低期望的 confirmation-only dry check。
- **範圍聲明**：全程 `mode="dry"`、**未碰 holdout**（panel 止於 2021-12-31）、未 book、未寫任何 registry。
  driver：`invest_ml/train/b2_xgb_pc_v0.py`（可重跑）。

## M3(b) 結論（sector 特徵重做, `sector_redo_v0`）

- **設定**：同 300 檔宇宙、同 triple-barrier 標籤（h=10, tp=0.06, sl=0.03）、同 train 2015-01-01..2020-12-31 /
  select 2021-02-01..2021-12-31、embargo 31d（≥30d）、tree 不套 scaler、**同 LGBM 基準超參**（裁決報告 §6）。
  基準與變體唯一差異＝特徵集：基準 `price_chip_feature_spec()` 18 特徵；變體 `sector_redo_feature_spec()` ＝ 18 +
  三個重做的橫斷面 sector 特徵（全 panel-kind、unshifted 原語，shift(1) 由 `build_features` 統一施加）：
  1. **`peer_pct_ret_20`** — 20 日報酬在「同日 × 同 sector」的百分位（`sector.peer_percentile`, min_peers=5）。
  2. **`peer_pct_chip_20`** — `foreign_net_ratio` 做 20 日 rolling 平滑後的同業百分位（去全市場 flow 水位）。
  3. **`sector_rot_accel`** — `sector_momentum_rank`（20 日）的 5 日變化率（產業輪動時序）。
  - 新 sector 欄位允許 NaN（小同業群 <min_peers 由 tree 原生路由，**未 fillna**）；warm-up gate＝price+chip 18 欄
    （`SupervisedSignalModel(required_columns=<18 price+chip>)`）。select 段新欄非-NaN 比例：peer 兩者 71.3%、rot_accel 86.5%。
  - 門檻：select 分數 p95（sec=0.7190、pc=0.7181）凍結。基準走 `run_pooled`；sector 變體因橫斷面特徵無法從單檔重建，
    走 `panel_entry_mask` → 凍結 per-symbol masks → `adjudicate_masks_pooled`（long, mode="dry", horizon="21D", tp/sl=0.06/0.03, seed=7）。
- **數字**：sector_redo_v0 net@0.5% **+0.61%**（observed +1.11%, n=2499, n_symbols=168）vs 純 price+chip 基準 **+0.68%**
  （observed +1.18%, n=2490）——sector 變體 **輸基準 0.074pp**；PF 1.69 vs 1.76、win 0.461 vs 0.470，皆較低。
  p(dry) 4.0e-4 vs 基準 1.0e-4（select 門檻就地擬合，p 值僅供對照、不具鑑別力）。
- **去相關（第二軸）**：entry-mask Jaccard **0.696**（交集 2127 / 聯集 3055；sector fired 2592、baseline fired 2590）——
  僅勉強低於 0.70 門檻。約 30% entry 不重疊，但那些不同的 entry **淨值更差**（把 observed 從 +1.18% 拉到 +1.11%），
  代表 sector 換掉的那批進場點品質較差，不是新增了正交 alpha。
- **go/no-go（plan §4 M3）**：go 需同時 (i) 加 sector 後 net@0.5% **實質勝過**純 price+chip **且** (ii) Jaccard 夠低。
  **軸 (i) 未過**（−0.07pp，方向相反）；軸 (ii) 僅 marginal。→ `sector_redo_v0` **不 book**，僅更新特徵設計筆記（本節）。
- **判讀**：重做後的橫斷面 sector 特徵（同業百分位去 sector-beta、chip 同業百分位去 flow 水位、輪動加速度）**仍未**
  在 chip 之上加值——與原 A/B（裁決報告 §7a）「sector 在 chip 之上近乎冗餘」一致，且這次是**設計正確版**的橫斷面特徵
  仍失敗，證據更強：在此 300 檔宇宙、此標籤下，籌碼流已幾乎吃掉同業橫斷面資訊，sector 維度沒有殘餘正交 alpha。
  這**不推翻** plan §2(b) 的假設本身（設計缺陷 vs 資料源無用），但把天平推向「資料源在此設定下無殘餘 edge」。
- **§3(b) 洩漏檢查（逐項確認）**：
  1. **同日橫斷面 + shift 施加點**：`peer_percentile` / `sector_momentum_rank` 只在**同一日**同業內排名（unshifted 原語）；
     `build_features` 事後對整張 X 沿時間軸 `groupby(symbol).shift(1)`，故 bar t 的特徵值＝以 t-1 當日橫斷面算出的百分位——
     point-in-time 安全、排名的同日橫斷面語義不被時間軸 shift 破壞。✔
  2. **sector 成員非 PIT caveat**：`load_industry` 為**當前**分類、無歷史重分類，早年 sector 歸屬可能前視。已標 caveat；
     影響應小（root-level sector 少變動），屬 caveat 非 silent leak。✔（明列）
  3. **IPO / survivorship**：`build_panel` 只含實際有資料的列，IPO 前無列不進當日排名；小同業群 <min_peers 給 NaN 由 tree
     路由、**未 fillna(0)**（select 段 ~28.7% peer-percentile 列為 NaN，正是小群路由，未被中位數汙染）。✔
  - 另一 caveat：同業群僅取自本 300 檔宇宙的 sector 成員（非全市場），peer 百分位是「宇宙內同業」相對強弱；與基準
    finalist 用同一宇宙，比較仍 apples-to-apples。
- **範圍聲明**：全程 `mode="dry"`、**未碰 holdout**（panel 止於 2021-12-31）、未 book、未寫任何 registry。
  driver：`invest_ml/train/b2_sector_redo_v0.py`（可重跑）；特徵：`invest_ml/feature/enriched.py` 的
  `sector_redo_feature_spec()` + `peer_pct_ret_20` / `peer_pct_chip_20` / `sector_rot_accel`。

---

## M4(a) 結論（short-side 鏡像, `short_pc_v0`）——技巧真實、經濟敗（regime）

**設定**：與 long finalist recipe 完全對稱、唯一差異＝方向。同 300 宇宙、同 price+chip 18 特徵、同 train/select
切分＋embargo 31d、同 LGBM 超參。**short triple-barrier 標籤**（`make_labels(..., side="short")`：favorable=跌到下方
TP `entry*(1-0.06)`；adverse=升到上方 SL `entry*(1+0.03)`；**同-bar 保守解翻向上**，永不高估 short edge）。
門檻 select p95=**0.7128**（short 分數自己的分佈，**獨立於** long 的 0.7181）。裁決 `run_pooled(direction="short",
horizon="21D", tp/sl=0.06/0.03, mode="dry")`。train short-favorable base rate=14.5%。

**數字（select 2021）**：n=2,266、observed **−0.251%**、null_mean **−0.600%**、**p=0.0001**、PF 0.88、net@0.5% **−0.751%**。

**判讀（誠實）**：
- **short-selection 技巧真實**：observed −0.251% **顯著優於** matched-N null −0.600%（p=0.0001）——模型做空的名字
  平均跌得比隨機做空多 ~0.35pp。matched-N 把大盤 beta 放進 null，故 p 值測的是**淨技巧**，不是搭空頭順風車。
- **且機制上真正正交**：這不是 long 的線性反面（不像 XGB/sector 那樣與 finalist 巢狀）——是第一條**有技巧且正交**的廣度線。
- **但經濟 gate 慘敗**：select 2021 為大多頭，做空**任何**東西絕對虧損（null 也 −0.6%）；observed 仍負（−0.25%），
  扣 flat 0.5% 成本後 net@0.5% **−0.75%**。PF<1。
- **張力**：p 值 gate 過（技巧）、net gate 敗（多頭年做空不賺錢）。這是 regime 效應——holdout 2022 是**空頭年**，
  理論上正是做空能賺的環境，但**不得為合理化而偷看 holdout**。
- **short-tradability caveat**：本 select dry 只套 long-side tradability 下限（漲跌停/處置/全額交割/流動性），
  **未**套 short 專屬 gate（券源/平盤下）與借券成本 → net@0.5% 是**樂觀下界**，實盤 short 更差。詳見
  [short-tradability-notes.md](short-tradability-notes.md)。

**go/no-go**：以 net@0.5%>0 的經濟 gate → **select FAIL**（−0.75%）。以 p 值/FDR gate → PASS（p=0.0001，技巧真實）。
**未 book、holdout 未看**。這是**唯一有技巧且正交的廣度線**，但其可交易性 regime-dependent。是否花一次 holdout look
（＝新 family `ext::tw_short_tb::2022-2023` 首筆，且 holdout 2022 為空頭年可同時測技巧持續＋空頭是否轉盈）——
屬消耗性 outward-facing 決策，**待使用者裁示**。

**範圍聲明**：`mode="dry"`、未碰 holdout、未 book、未寫 registry。driver：`invest_ml/train/b2_short_side_v0.py`
（可重跑）；標籤：`invest_ml/feature/labels.py` 的 `make_labels(side="short")`；log `runs/short_pc_v0_select.log`。
