# B1 — RL 訊號路徑（MaskablePPO）：研究結果流水帳

**主題**：data-driven RL policy 產生 entry/exit mask（`invest_ml/train/{env,gym_env,sampler,policy_mask,rl_train}.py`）。
**規劃/執行**：Claude。**狀態**：進行中，目前最佳 = v0。

## 設定基礎

- 演算法 **MaskablePPO (sb3-contrib)**；action masking 吃 env 的 tradability + （實驗性）conviction gate。
- 特徵：price+chip 18 欄（per-symbol，`price_chip_feature_spec`）。宇宙：price∩chip 前 300 檔（存活樣本）。
- 切分：train 2015–2020 / select 2021 / holdout 2022–2023。reward = close-to-close（對齊 `compute_outcomes`）。
- 生死線：scaler 只 fit train、sampler `valid_range=TRAIN`、close-to-close。存活者偏差 acknowledged（高估實戰）。
- driver：`python -m invest_ml.train.rl_train`（env: RL_TIMESTEPS/UNIVERSE/OUT/SIGNAL_ID/ENT_COEF/LR/SLIPPAGE/EVAL）。
  `RL_EVAL_ONLY=<runs/dir>` 可不重訓、對 segment 評分。輸出到 `runs/`（gitignored）。

## 實驗紀錄

| 日期 | 變體 | 段 | 進場 | n | observed | net@0.5% | PF | p(dry) | 結論 |
|------|------|----|------|---|----------|----------|----|--------|------|
| 2026-08-01 | **v0**（slip0/ent0.01/300k） | holdout | 5380 | 3759 | +0.62% | **+0.12%** | 1.46 | 0.00030 | 首個 RL dry verdict；有真 edge |
| 2026-08-01 | v1（slip0.0015/ent0.005/500k） | holdout | 6358 | 4519 | +0.55% | +0.05% | 1.39 | 0.00020 | 加成本→更薄更churn，**倒退** |
| 2026-08-01 | v0 | select | 3230 | 1706 | +0.88% | **+0.38%** | 1.64 | 0.074 | select 排序與 holdout 一致（proxy 成立） |
| 2026-08-01 | v1 | select | 3849 | 2147 | +0.77% | +0.27% | 1.53 | 0.263 | select 也判 v0>v1 |
| 2026-08-01 | v0 + conviction-gate q70/80/90 | select | 494–952 | — | — | +0.19~0.25% | ~1.44 | — | **反效果**；RL 擇時與 LGBM 把握度正交，交集變薄 |

## 目前結論

- 最佳 = **v0**（holdout net@0.5% +0.12%），穩定但**比監督式 finalist 薄**（+0.26%）。
- 兩個加厚方向（調參、conviction-gate）皆失敗；簡單 MaskablePPO 大概頂在此。
- **未 booked**（dry）。要 verdict-grade 需 git clean + 進 FDR family（會與監督式共花 alpha）。

## 待辦 / 下一步候選

- reward shaping（turnover-count penalty、min-holding）等**結構性**手段（非 cost/ent 尺度）——尚未試。
- 或接受 RL 較薄，book v0 拿第一個 RL 正式 verdict，或暫緩 RL 轉支援 B2/B3。
