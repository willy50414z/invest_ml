# 內圈 A/B：六個新資料源在 select 段沒有可分辨的增量

- 日期：2026-09-02
- 執行：director（內圈，腳本在 scratchpad，未進 repo 套件）
- 定位：**不是裁決**。無 matched-N null、無 p 值、無 FDR、未寫帳本、未凍 artifact。
- **未碰 hold-out**：panel 到 `2023-12-31` 為止，`2024-04-01 ~ 2026-07-27` 完全未載入。

## 為什麼跑這個

`full_feature_spec()`（`invest_ml/feature/enrich.py:665`）比 `price_chip_feature_spec()`
多 12 個特徵，全部來自六個新資料源（lending／holding／broker／financials／dividends）＋產業。
**這正是 T2 預註冊矩陣要花正式 select trial 去 A/B 的東西**，先在內圈免費看一次，
可以避免把 T2 的格子配置在一個註定沒有訊號的組合上。

## 設定

| | |
|---|---|
| universe | `tw_long_tb_v1`（300 檔，凍結） |
| panel | `2014-06-01 ~ 2023-12-31`（含 warm-up） |
| train | `2015-01-01 ~ 2020-12-31` |
| select | `2021-02-01 ~ 2021-12-31` |
| 標籤 | `horizon=10`、`tp=0.06`、`sl=0.03` |
| 模型 | LGBM，`seed=7`，超參固定為現行 finalist 的設定 |
| 進場 | select 段機率 q95（top 5%） |
| 成本 | flat 0.5% round-trip（專案慣例） |

## 發現 1：`broker_net_norm` 在 train 段有效觀測率 = 0.0%

train 段（2015–2020）逐特徵有效觀測率：

```
價格面 11 個                        99.8% ~ 100.0%
foreign_net_ratio / total_net_ratio / foreign_hold_chg_5   100.0%
margin_balance_chg_5                 87.1%
inst_trend_days                      79.3%
sector_rs_20 / sector_mom_rank_20    80.1%
fund_roe / fund_net_margin / fund_debt_to_equity  93.5%
fund_revenue_growth                  93.0%
big_holder_pct / big_holder_chg_20   95.7% / 95.6%
div_cash_yield                       75.3%
lending_intensity                    71.8%
lending_fee                           9.9%   ← 幾乎全缺
broker_net_norm                       0.0%   ← 完全沒有
```

**後果比 `docs/07` D-1／`task.md` P11 原本記載的更嚴重。** 原本寫的是
「該格的 A/B 結果在定義上不可能包含 broker 貢獻」。實測是：把 broker 放進特徵集後，
complete-case 過濾（`data[X.notna().all(axis=1)]`，現行 finalist recipe 就是這樣做的）
會讓 **train 段一列都不剩**：

```
full_6src: 樣本不足 train=0 select=3884
```

**模型根本訓練不起來**，不是「訓練得起來但沒有 broker 貢獻」。

`lending_fee` 的 9.9% 是同一個病的較輕版本：留著它會砍掉九成訓練資料，
那時「特徵有沒有用」已經不是問題，**樣本是被它決定的**。
同一個 lending 來源裡 `lending_intensity` 有 71.8%、`lending_fee` 只有 9.9%，
**兩個欄位的可得性差七倍**——這件事本身也該記，不能把「lending 這個來源」當成單一可得性單位。

## 發現 2：公平對照下，六個新來源沒有可分辨的增量

第一輪對照有 confound：各變體的 complete-case 過濾結果不同，train 列數從 400,872 到 299,980 不等。
第二輪改成**所有變體共用同一組列**（最寬特徵集皆非 NaN 的列：train=187,253、select=33,148），
並剔除 `broker_net_norm`（0.0%）與 `lending_fee`（9.9%）。

| variant | #f | entries | entry% | base% | **lift%** | net@0.5% | hit |
|---|---|---|---|---|---|---|---|
| **price_chip** | 18 | 1658 | 1.2665 | 0.8039 | **+0.4626** | +0.7665 | 0.488 |
| pc_sector | 20 | 1658 | 1.1672 | 0.8039 | +0.3633 | +0.6672 | 0.476 |
| pc_lend_hold | 21 | 1658 | 1.1568 | 0.8039 | +0.3529 | +0.6568 | 0.476 |
| pc_fund | 23 | 1658 | 1.0745 | 0.8039 | +0.2706 | +0.5745 | 0.466 |
| all_minus_broker | 28 | 1658 | 0.9875 | 0.8039 | +0.1836 | +0.4875 | 0.458 |
| price_only | 11 | 1658 | 0.9649 | 0.8039 | +0.1609 | +0.4649 | 0.455 |

**lift 隨特徵數單調下降**，加滿六個來源後回到與 price-only 幾乎無異的水準。

### 誤差棒（bootstrap 2000 次，重抽進場點）

| variant | lift% | SE% | **95% CI of lift** |
|---|---|---|---|
| price_chip | +0.4626 | 0.1080 | **[+0.2420, +0.6768]** ← 不含 0 |
| all_minus_broker | +0.1836 | 0.1076 | [−0.0164, +0.3987] ← **含 0** |
| price_only | +0.1609 | 0.1074 | [−0.0425, +0.3661] ← **含 0** |

**只有 price+chip 的 lift 分得開 0。**

## 誠實的解讀（三層，不要只讀第一層）

1. **沒有證據顯示六個新來源有增量**；有**弱**證據顯示在固定超參下它們有害（過擬合稀釋）。
2. **不能說「這些來源沒用」**——超參是為 18 特徵調的，寬特徵集沒有重新調參。
   正確的問法是「在**這組**超參與**這個**標籤定義下，加入它們沒有幫助」。
3. **price_chip 的 CI 本身也偏樂觀**：bootstrap 只涵蓋進場點的抽樣變異，
   **沒有涵蓋選模變異**（同一份資料重抽會選出不同模型），也**沒有校正「看了 6 個變體」**這件事。
   單一 select 年度（2021）的 lift 本來就雜訊很大。

## 對 T2 的影響

- 現行預註冊矩陣的 `A3_chip_ext` 把 lending+holding+broker 綁成一格。
  **broker 那一半在 train 段完全不存在**，所以該格無論結果如何都不可解讀。
  → 併入 P11 的 pre-result amendment（把 broker 移出 A3、另開 2021-06 之後的獨立研究線）。
- 其餘新來源（fund／lending_intensity／holding／sector）在內圈看不到增量，
  **建議 T2 不要為它們各配一格**，把 trial 預算留給標籤定義、成本模型、或 universe 設計。
  這是建議不是裁決——若 T2 仍要測，應先重新調參，否則測到的是「稀釋效應」而非「有無資訊」。
- 本次結果**不進帳本、不算 trial**（內圈，未產生 verdict、未用 hold-out）。

## 可重現

腳本在 director 的 scratchpad（`sweep_ab.py`／`sweep_v2.py`），刻意不進 repo 套件——
內圈腳本進 `invest_ml/**` 會變成產品程式碼、要走 inner graph，違反內圈「快、亂、自由」的定位。
特徵快取 `base_cache.parquet` 亦同。**要重現就重跑**：設定全部列在上面「設定」一節，
`seed=7` 且 LGBM `n_jobs=-1` 不影響決定性。

> **連帶記錄**：本次基線訓練（`finalist_pc_modreg`）寫進 repo-local `artifacts/` 時，
> 讓審計的 `unclassified_count` 從 0 變 6、`artifacts` 面 clean → unverifiable，
> 原因是 `feature_spec.features[*].columns` 這種欄位名對（`['high','low']`）
> 與日期區間同為 2 元素 list。**這是 P23／P23a**，不是本研究線的問題。
> 在 P23a 落地前，內圈 artifact 一律輸出到 `~/invest_ml-evidence/inner_loop/`。
