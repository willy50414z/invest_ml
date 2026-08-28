# B1 RL 訊號路徑 kill criteria

本檔把 B1（MaskablePPO / RL signal）的收束判準寫成可稽核規則。回填段只記錄已發生的 no-go 依據，
明確標記為 `retroactive`；未來 reward shaping 候選則是 `pre-registered`，必須先在 SELECT 段過關，
才允許凍結 artifact 並花單次 holdout look。

## 共用 gate 語彙

| gate | 量測來源 | 門檻 | 判讀 |
|---|---|---|---|
| 技巧關 | `run_pooled` / `adjudicate_masks_pooled` 回傳的 SELECT `p_value`，`mode="dry"` | `p < 0.05` | select-only pooled matched-N 顯著；holdout 只在 select 全過、artifact 凍結後看一次 |
| 正交關 | SELECT fired `(date, symbol)` entry-mask 的 Jaccard，公式沿用 `b2_xgb_pc_v0.py` / `b2_sector_redo_v0.py` 的 `intersection / union` | `Jaccard < 0.70` | 對照已 book finalist `lgbm_pc_modreg_v3`，以及同時存活的其他支線 |
| 經濟關 | SELECT `result["observed_mean"]` | `net@0.5% = observed_mean - 0.005 > 0` | canonical flat 50bps 經濟 gate，不進 matched-N p 值 |
| 換手/成本敏感度關 | SELECT `observed_mean`、`n`、segment 交易日數、宇宙大小 | 見本支線門檻 | `breakeven_bps = observed_mean * 10000`；`turnover_proxy = n / (segment_trading_days * universe_size)`；成本敏感度只用 flat-fee `{10,30,50,75,100}bps` 網格算術重算 |

SELECT 比較錨點：

- booked finalist SELECT 基準：`lgbm_pc_baseline` n=2490、observed +1.18%、net@0.5% +0.68%、breakeven 118bps，出處為 `b2-supervised-breadth/results.md` 2026-08-01 基準列。
- B1 v0 SELECT 基準：n=1706、observed +0.88%、net@0.5% +0.38%、breakeven 88bps、`turnover_proxy ≈ 1706/(230*300) ≈ 0.0247`，出處為 `results.md` 2026-08-01 v0 select 列。

## 已死線回填（retroactive）

| 變體 | 出處 | no-go gate | retroactive 收束判準 |
|---|---|---|---|
| v1（slip0.0015/ent0.005/500k） | `results.md` 2026-08-01 holdout 列：net@0.5% +0.05%、PF 1.39；同日 v0 holdout net@0.5% +0.12% | 經濟關，相對 v0 倒退 | `retroactive`：同族調參若在已看段別的 net@0.5% 低於 v0 的 +0.12%，判定「成本/entropy 尺度調整未加厚 edge」，該調參路線收束。這是歷史回填，不是未來候選 gate；未來候選一律 select-first。 |
| v0 + conviction-gate q70/80/90 | `results.md` 2026-08-01 select 列：n 縮至 494-952、net@0.5% +0.19~0.25%，低於 v0 select +0.38% | 正交關反效果與經濟變薄 | `retroactive`：疊加 LGBM conviction gate 類手段若使 n 相對 v0 縮水，且 SELECT net@0.5% 未高於 v0 的 +0.38%，判定為「交集變薄、不是加厚」，不再迭代同類篩選。 |

必須誠實保留的事實：v0 在嚴格 select-only 讀法下，SELECT `p=0.074` 未過 `p<0.05`；v0 達到顯著的數字來自 holdout dry `p=0.00030`。這代表 B1 的既有最佳紀錄含有已看過 reserved 段的歷史 caveat；下一個候選不得沿用這條路徑，必須先在 SELECT 自己過關。

## 下一步預註冊（pre-registered）：reward shaping

適用範圍：turnover-count penalty、min-holding 等結構性 reward shaping。全部判定都在 SELECT 段、`mode="dry"` 完成；holdout 不得用來補救 select 失敗。

| gate | pre-registered 門檻 | 量測來源 |
|---|---|---|
| 技巧關 | SELECT `p < 0.05` | `run_pooled` 或 `adjudicate_masks_pooled` 的 SELECT dry `p_value` |
| 正交關 | SELECT entry-mask vs `lgbm_pc_modreg_v3` reconstructed/frozen entry-mask 的 `Jaccard < 0.70` | fired `(date, symbol)` mask；B1 至今只驗過 RL 擇時與 LGBM 把握度交集，不是正式 entry-mask Jaccard，因此升級前必須補測 |
| 經濟關 | SELECT `net@0.5% > 0` 且 `net@0.5% >= +0.38%` | `observed_mean - 0.005`；+0.38% 是 B1 v0 SELECT 基準 |
| 換手/成本敏感度關 | 若 `turnover_proxy <= 0.0247`，breakeven 需 `>= 88bps`；若 `turnover_proxy > 0.0247`，breakeven 底線按 turnover 增幅同比提高 | `breakeven_bps = observed_mean * 10000`；`turnover_proxy = n/(230*300)`，230 為 SELECT 交易日近似值 |

## 判定條件

- **繼續**：reward shaping 候選在 SELECT 同時通過四道 gate；下一步是凍結模型 artifact、entry/exit mask、scaler/feature metadata 與 trial snapshot，準備進升級條件。
- **收束 kill**：reward shaping 候選任一 gate 失敗即收束，不進 holdout；尤其 `p >= 0.05`、`net@0.5% < +0.38%`、或 turnover 變高但 breakeven 未同比提高，都判定「簡單 MaskablePPO 大概頂在此」。此判定不自動否決是否 book 既有 v0，v0 是否接受既有 caveat 後走正式 verdict 由使用者另行裁示。
- **升級**：只有 SELECT 四道 gate 全過的候選可升級。升級前必須兩 repo git clean；用 `rl_train.py::evaluate_segment(segment="holdout")` 產生帶 holdout mask 的 artifact；以 `mode="verdict"` 做單次 holdout 裁決；進 family 前再確認 Jaccard 值值得花 alpha。B1 dry -> verdict-grade 不能直接拿既有 dry 數字 book，必須有正式 holdout mask 與 `model_artifact_path`。

## FDR family 與記帳

B1 是 long signal；若升級並 book，沿用 long family `ext::tw_long_tb::2022-2023`。每個新 reward-shaped 變體都要記入 TrialLedger，沿用 T2 的兩段式 `inner_metric.kind="select"` / `"holdout"` 語義；不得沿用 v0 曾看過的 dry holdout 數字替新變體記帳。

## 改計畫 = 新 trial

任何看過 select/holdout 結果後才改門檻或改 reward shaping 定義，都要新增
`notes/research-branches/b1-rl-signal/kill-criteria.amendments/<UTC timestamp>-<slug>.md`，記錄改前/改後摘要、已看過哪些結果、改動理由、作者與時間。未來執行時還要在 `runs/trials.jsonl` 記一筆 `cell_id="kill_criteria_revision"`、`revision_reason`、對應段別的 `inner_metric.kind` 與 completed 狀態；本輪 P8 只寫規則，不新增 ledger。
