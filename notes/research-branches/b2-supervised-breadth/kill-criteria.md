# B2 監督式擴充 kill criteria

本檔把 B2（short-side、sector、更多模型族）的 go/no-go 流程改寫成可判定的 kill criteria。已跑完的
M1/M3(b)/M4(a) 只做 `retroactive` 回填；唯一仍可續做的新方向是 `pre-registered` 的 regime-aware
short。所有未來候選都必須 select-first，不能用 holdout 補救 select 失敗。

## 共用 gate 語彙

| gate | 量測來源 | 門檻 | 判讀 |
|---|---|---|---|
| 技巧關 | `run_pooled` / `adjudicate_masks_pooled` 回傳的 SELECT `p_value`，`mode="dry"` | `p < 0.05` | select-only pooled matched-N 顯著；holdout 只在 select 全過、artifact 凍結後看一次 |
| 正交關 | SELECT fired `(date, symbol)` entry-mask 的 Jaccard，公式沿用 `b2_xgb_pc_v0.py` / `b2_sector_redo_v0.py` 的 `intersection / union` | `Jaccard < 0.70` | 對照 booked `lgbm_pc_modreg_v3` 與同時存活的其他支線；0.70 來自 B2 `plan.md` 的去相關門檻 |
| 經濟關 | SELECT `result["observed_mean"]` | `net@0.5% = observed_mean - 0.005 > 0` | canonical flat 50bps 經濟 gate，不進 matched-N p 值 |
| 換手/成本敏感度關 | SELECT `observed_mean`、`n`、segment 交易日數、宇宙大小 | 見本支線門檻 | `breakeven_bps = observed_mean * 10000`；`turnover_proxy = n / (segment_trading_days * universe_size)`；成本敏感度只用 flat-fee `{10,30,50,75,100}bps` 網格算術重算 |

SELECT 比較錨點：`lgbm_pc_baseline` n=2490、observed +1.18%、net@0.5% +0.68%、breakeven 118bps、`turnover_proxy ≈ 2490/(230*300) ≈ 0.036`，出處為 `results.md` 2026-08-01 基準列。

## 已死線回填（retroactive）

| 變體 | 出處 | no-go gate | retroactive 收束判準 |
|---|---|---|---|
| `xgb_pc_v0` / M1 | `results.md` 2026-08-01 M1 列與 M1 結論：net@0.5% +0.63% < LGBM +0.68%，Jaccard 0.731；`plan.md` §4 M1 要求 net 不輸 baseline 且記錄 Jaccard | 正交關與經濟相對關皆未過 | `retroactive`：同特徵同標籤只換模型族時，go 需同時滿足 `net@0.5% >= +0.68%` 且 `Jaccard < 0.70`；`xgb_pc_v0` 兩軸皆未達，收束，不單獨 book。 |
| `sector_redo_v0` / M3(b) | `results.md` 2026-08-01 M3(b) 列與 M3(b) 結論：net@0.5% +0.61% < +0.68%（-0.07pp），Jaccard 0.696 | 經濟相對關未過，正交僅 marginal | `retroactive`：加 sector 後必須讓 select net@0.5% 實質勝過純 price+chip baseline；低於 baseline 0.07pp 且 Jaccard 只勉強 <0.70，代表不是新增正交 alpha，收束，不 book。 |
| `short_pc_v0` / M4(a)，無 regime 條件 | `results.md` 2026-08-01 M4(a)：n=2266、observed -0.251%、null_mean -0.600%、p=0.0001、net@0.5% -0.751%；README 記錄 holdout 不看（收束，2026-08-01） | 經濟關 | `retroactive`：short 技巧與機制正交成立，但 SELECT `net@0.5% <= 0` 即不花 holdout look；2021 多頭年做空 net -0.751% 使無 regime short 收束。這不否認 short-selection skill，只否決無 regime 的 standalone 可交易性。 |

## 下一步預註冊（pre-registered）：regime-aware short

### regime 定義

空頭 regime 寫死為：

```text
bear_regime[t] := market_regime(benchmark_close, ma_period=200)["above_ma"][t] == 0.0
benchmark_close := load_price("Y9999", data_root=...)["close"]
```

- `Y9999`（加權指數）是既有 price 資料源的一部分，`docs/02-資料源與資料現況.md` 已列出 price 含 `Y9999/OTC99`。
- `market_regime` 來自 `invest_lab.indicators.market`；`ma_period=200` 是該 indicator 的既有預設與市場慣例，不用 B2(a) select/holdout 資料校準，因此這個定義本身不消耗 look、也不算一次 trial。
- 呼叫端依現有 panel 特徵慣例套用 `.shift(1)`，確保 bar t 的 regime 只用 t 之前可得資訊。
- 不修改 `universe/*.json`；`Y9999` 只作 benchmark 序列，不加入 300 檔凍結研究宇宙。

### 方法論硬要求

- regime-gated short 的 matched-N null 必須同樣 regime-conditioned，只在 `bear_regime == true` 的日期池中抽 null；不得做「bear-only short vs 全期 null」。
- short-tradability caveat 必須保留：券源、停券、平盤下限制與借券成本不在 flat 0.5% 內；若資料不足，artifact/report 要明列 `net@0.5%` 是樂觀口徑。
- FDR family 語義照錄為待確認事項：short 訊號若要 book，規劃者建議使用新 family `ext::tw_short_tb::2022-2023`，不與 long family `ext::tw_long_tb::2022-2023` 同池；本檔不替使用者裁決該 family 是否正式採用。

### SELECT gate

| gate | pre-registered 門檻 | 量測來源 |
|---|---|---|
| 技巧關 | regime-gated SELECT `p < 0.05` | `run_pooled(direction="short", mode="dry")` 或等價 pooled masks 裁決；null 必須 regime-conditioned |
| 正交關 | `Jaccard < 0.70` | SELECT fired short `(date, symbol)` mask vs booked finalist / 同池其他 short 候選；方向不同時仍要確認不是近重複候選 |
| 經濟關 | regime-gated SELECT `net@0.5% > 0` | `observed_mean - 0.005` |
| 換手/成本敏感度關 | breakeven `>= 60bps`；若 `turnover_proxy > 0.036`，breakeven 底線依超出 finalist SELECT turnover 的比例提高 | `observed_mean * 10000` 與 `n/(230*300)`；60bps 是比 50bps flat 成本多 10bps 的最低安全邊際，且低於 long finalist SELECT 118bps，屬 short regime hypothesis 的保守起點 |

## 判定條件

- **繼續**：以上 regime 定義固定後，在 SELECT dry 同時通過四道 gate；下一步是凍結 short model artifact、regime mask、entry/exit masks、short-tradability caveat 與 trial snapshot。
- **收束 kill**：regime-gated SELECT 任一 gate 失敗即收束，記錄「regime-aware short 假說不成立」；不得因 holdout 2022 空頭年誘因而直接看 holdout。
- **升級**：見共用 gate 前提：兩 repo git clean、artifact 凍結在先、單次 `mode="verdict"` holdout 在後、TrialLedger 兩段式記帳。B2(a) 特有升級條件：artifact 必須存 `ma_period=200`、`Y9999` 資料版本/雜湊、regime mask 產生方式與 short-tradability caveat。若 family `ext::tw_short_tb::2022-2023` 尚未經使用者確認，升級前必須先取得該設計決策，不得由本檔視為已裁決。

## FDR family 與記帳

long-side B2(b)/(c) 若曾升級，語義上屬 `ext::tw_long_tb::2022-2023`；目前皆已 `retroactive` 收束，不 book。B2(a) short family `ext::tw_short_tb::2022-2023` 是待確認事項；無論是否分 family，dry/select 嘗試與 booked look 都要進 TrialLedger / results 紀錄，不能用分 family 規避 meta-search 多重測試。

## 改計畫 = 新 trial

任何看過 select/holdout 結果後才改門檻、換掉 regime 定義、改用不同 benchmark、改 `ma_period`、或改成本判斷，都要新增
`notes/research-branches/b2-supervised-breadth/kill-criteria.amendments/<UTC timestamp>-<slug>.md`，記錄改前/改後摘要、已看過哪些結果、改動理由、作者與時間。未來執行時還要在 `runs/trials.jsonl` 記一筆 `cell_id="kill_criteria_revision"`、`revision_reason`、對應段別的 `inner_metric.kind` 與 completed 狀態；本輪 P8 只寫規則，不新增 ledger。
