# 特徵盤點與 RL 資料集設計

盤點日期：2026-07-23
盤點範圍：`invest_lab`（姊妹 repo，指標來源）＋ `invest_ml`（本 repo）＋ `data/` 實體資料

---

## 一、目前「真的能用」的指標

### 1.1 v3 指標登錄表（`research_workflow_v3.indicator_registry.BUILTIN_INDICATORS`）

共 14 條，這是 v3 hypothesis-driven 路徑的積木清單：

| 類別 | 名稱 | 參數 | 輸出欄 | 實作在哪 |
|------|------|------|--------|----------|
| trend | `MA` | period | ma | feature_engine fallback |
| trend | `EMA` | period | ema | feature_engine fallback |
| trend | `MA_ALIGN` | fast/mid/slow/slope_window | `bull_ma_align` (0/1) | `indicators.structure` ✅ |
| trend | `MA_FLAT` | period/slope_window | `ma_flat` (0/1) | `indicators.structure` ✅ |
| volatility | `ATR` | period | atr | feature_engine fallback |
| volatility | `BollingerBands` | period/std | bb_upper/middle/lower | feature_engine fallback |
| momentum | `RSI` | period | rsi | feature_engine fallback |
| momentum | `MACD` | fast/slow/signal | macd/signal/histogram | feature_engine fallback |
| momentum | `XSMomRank` | lookback/min_symbols | `xs_mom_rank` | `engine.cross_sectional`（panel 級） |
| volume | `OBV` | — | obv | feature_engine fallback |
| volume | `XSDollarVolRank` | lookback/min_symbols | `xs_dollar_vol_rank` | `engine.cross_sectional`（panel 級） |
| level | `support_resistance` | lookback | sr_* 5 欄 | ⚠️ **stub** |
| level | `PREV_HIGH_BREAK` | lookback/window | `broke_prev_high_recent` (0/1) | `indicators.structure` ✅ |
| pattern | `BULL_STRUCTURE` | lookback/window | `bull_structure_recent` (0/1) | `indicators.structure` ✅ |

### 1.2 三個必須先知道的坑

1. **登錄表的 `source` 路徑多半不存在。**
   `invest_lab.indicators.trend` / `.momentum` / `.volatility` / `.volume` 四個模組**實際上沒有被建立**
   （已用 import 驗證：`ModuleNotFoundError`）。MA/EMA/RSI/ATR/BB/MACD/OBV 的真實實作是
   `research_workflow_v3/engine/feature_engine.py` 裡的私有函式 `_BUILTIN_COMPUTE`，只能透過
   `compute_features(df, ["MA:period=20", ...])` 用字串表達式間接呼叫，**無法 `from invest_lab.indicators.trend import ma`**。

2. **fallback 實作全部用 `min_periods=1`。**
   `MA(200)` 在第 1 根 bar 就會給出「1 根的平均」而不是 NaN。對 v3 影響小（它只看事件觸發），
   但對 ML/RL 是**靜默污染**：前 200 根的特徵值是假的、而且分佈完全不同。X 必須自己砍 warm-up。

3. **`support_resistance` 是 stub。**
   `detectors.py` 的 `_level_frame()` 固定回 `strength_score=50.0`、`zone = level ± 1.0`，
   而且回傳的是「最後一根 bar 的 level 清單」（long format），不是 per-bar 時序欄位。
   **不能直接當 X 欄位用**，需要重寫。

### 1.3 事件運算子（`engine.operator_registry`）

不是指標，但是現成的布林特徵產生器，ML 側可以直接借來造 0/1 欄位：
`cross_up` / `cross_down` / `gt_threshold` / `lt_threshold` / `breakout_high` / `breakout_low`
（皆為 point-in-time：rolling 視窗結束在 t-1）。

### 1.4 基本面指標（66 個欄位，需 DB）

`invest_lab.indicators.fundamentals` 用 PEP 562 工廠，把 66 個財報欄位各自變成一個 callable，
並用 `announce_date` 做 point-in-time `merge_asof`（**不是** `period_end_date`，避免洩漏 6 週）。

- `STATEMENT_FIELDS`（40）：total_assets / net_revenue / gross_profit / operating_income / eps /
  operating_cash_flow / capex / ebitda / dps_cash …
- `RATIO_FIELDS`（26）：roa / roe / gross_margin / operating_margin / net_margin / revenue_growth /
  debt_ratio / current_ratio / inventory_turnover / employee_count …

⚠️ 需要 `REGISTRY_DB_URL`（Postgres `public` schema），**不在 feather 檔裡**。

---

## 二、實體資料盤點（比指標重要得多）

### 2.1 台股日線 `data/tw_stock/1d/`

2303 檔標的，2006-01-02 ～ 2026-07-17，還原股價。

**`price/<id>.feather`（38 欄）** — 遠超過 OHLCV：

| 群組 | 欄位 |
|------|------|
| OHLCV | open / high / low / close / volume |
| 已算好的衍生量 | `value`(成交金額) / `turnover_rate`(週轉率) / `return_rate` / `return_ln` / `price_change` / `high_low_diff` |
| 交易限制 | `next_open_ref` / `next_limit_up` / `next_limit_down` / `limit_status` |
| 微結構 | `bid_price` / `ask_price` / `transaction_count`(成交筆數) |
| 規模 | `market_cap` / `market_cap_weight` / `value_weight` / `outstanding_shares` |
| 評價 | `pe_tse` / `pe_tej` / `pb_tse` / `pb_tej` / `psr_tej` / `dividend_yield_tse` / `cash_dividend_yield` |
| 異常標記 | `attention_stock`(注意股) / `disposition_stock`(處置股) / `full_delivery`(全額交割) |
| 分類 | `market` (TSE/OTC/…) |

**`chip/<id>.feather`（59 欄）** — 🔥 **完全沒有被任何 indicator 接上，是最大的未開發金礦**：

| 群組 | 欄位 |
|------|------|
| 三大法人買賣超 | `foreign_net_chg` / `investment_net_chg` / `dealer_net_chg` / `total_net_chg` |
| 買賣張數/金額 | `*_buy` / `*_sell` / `*_buy_amt` / `*_sell_amt`（外資/投信/自營各一組） |
| 主力 | `top3_buy` / `top3_sell` |
| 連續性 | `foreign_trend_days` / `investment_trend_days` / `dealer_trend_days` / `inst_trend_days`（連買連賣天數） |
| 累計 | `foreign_cum_net` / `investment_cum_net` / `dealer_cum_net` / `inst_cum_net` |
| 佔比 | `foreign_turn_ratio` / `investment_turn_ratio` / `dealer_turn_ratio` / `inst_turn_ratio` |
| 融資融券 | `margin_inc/dec` / `short_inc/dec` / `margin_balance(_amt)` / `margin_usage_ratio` / `short_balance(_amt)` / `short_usage_ratio` / **`short_to_margin_ratio`(券資比)** |
| 當沖 | `offset_volume` / `offset_ratio` |
| 持股結構 | `foreign_hold_ratio` / `investment_hold_ratio` / `dealer_hold_ratio` / **`director_hold_ratio`(董監持股)** / **`director_pledge_ratio`(董監質押)** / `*_shares` |

### 2.2 加密貨幣 `data/freqtrade/binance/futures/`
`BTC_USDT_USDT-{1d,4h,...}-futures.feather` — v3 既有的研究標的，量體小。

### 2.3 資料風險（2026-07-24 已用全 2303 檔實測，取代原本的抽樣推測）

> 完整數據見 `notes/資料稽核報表.md`，未解事項與待補資料見 `notes/待解問題與待補資料.md`。

- **🔴 2013 年 price 整段遺失（新發現，最嚴重）**：全市場在 2012-12-29 ~ 2013-12-01
  **沒有任何一根 price bar**（2013 全年僅 22 個交易日有資料，全在 12/02–12/31）；
  chip 同期則完整（246 天）。後果是相鄰兩根 bar 之間出現假的單根報酬：
  2330 為 +10.7%、2454 為 **+36.3%**。這會污染所有 return／動能／波動特徵與
  triple-barrier 標籤。**必須先處理才能訓練任何模型。**
- **存活者偏差（已確認成立）**：2303/2303 檔的最後一根 bar 都是 2026-07-17，
  零檔提早結束 → 純存活樣本，無下市／合併／終止上市。
  → 需查上游 `public.daily_prices_adj` 與 `public.companies` 是否保留下市股。
- **chip 起始（修正原本的說法）**：chip 實務起點是 2008-01-02（1221 檔由此開始），
  但**有 16 檔早於 2008**，最早 2006-07-03 —— 並非「絕對沒有 2008 以前的 chip」。
  `CHIP_START` 仍以 2008-01-02 clip，理由是保留 2006–2007 會讓那些日期只剩約 16 檔的
  橫斷面，對橫斷面正規化與 panel 取樣的傷害大於多拿兩年歷史。
- **price 內部缺口**：1466/2303 檔有缺口，其中 **1459 檔剛好 224 天**（即上述 2013 缺口）。
  全體合計 327,310 天。`load_joined` 以 price 為交易日軸並用 chip 當參考日曆偵測，
  由 `on_gap` 決定 raise/warn/log。

---

## 三、RL 的 X dataframe 該長什麼樣

### 3.1 版面

```
MultiIndex: (date: UTC DatetimeIndex, symbol: str)
Columns:    市場特徵（純函數 of 歷史，可預先算好，全部 shift(1)）
Sidecar:    tradable_mask / cost / next_open_ref  ← env 用，不是 observation
Runtime:    position / unrealized_R / bars_in_trade  ← 由 env 在 rollout 時注入，不可預先算
```

**RL 與監督式最大的差別**：部位狀態（`position`、未實現損益、持有天數）是 observation 的一部分，
但它**依賴 agent 自己的動作**，所以不能出現在離線的 X 裡 —— 必須由 env 在 step 時 concat 進去。
把它預先算進 X 是常見的 RL 資料洩漏。

### 3.2 特徵須滿足的三個性質

| 性質 | 為什麼 | 怎麼做 |
|------|--------|--------|
| **定態（stationary）** | 絕對價格 12.15 對 policy 沒有意義，且 train/holdout 分佈完全不同 | 價格類一律轉比率：`close/MA-1`（乖離）、`(close-level)/ATR`（ATR 標準化距離）、`return_ln` |
| **有界（bounded）** | 神經網路對離群值極敏感，台股常有 ±10% 跳空與百倍量 | rolling z-score + clip(±5)、或 expanding percentile rank（0~1） |
| **Markov 補償** | 單根 bar 不足以描述狀態 | lag stack（t, t-1, …, t-k）或 frame-stacking；或直接用 LSTM/Transformer policy |

### 3.3 建議的特徵群組（依優先序）

1. **報酬／動能** — `return_ln` 的 1/5/10/20/60 日累積、乖離率 BIAS(5/10/20/60)、RSI、MACD hist ÷ ATR
2. **波動** — ATR/close、`high_low_diff`、return 的 rolling std、短長波動比、Bollinger bandwidth
3. **量能**（對應 notes 的「高檔爆大量」）— volume ÷ MA(volume)、`turnover_rate`、
   `value ÷ transaction_count`（單筆均額 ≈ 大單推估）、OBV 斜率、量價背離
4. **結構**（對應 notes 的交易語彙）— MA5 突破/跌破、轉折波高低點、中波方向、盤整區間高低、
   距前高/前低的 ATR 標準化距離、`bull_ma_align`、`bull_structure_recent`、`broke_prev_high_recent`
5. **籌碼**（全新，最高 alpha 期望值）— 三大法人買賣超 ÷ 流通股數、連買連賣天數、
   外資持股比率變化、融資餘額變化率、券資比、當沖比、董監質押率變化
6. **評價分位** — `pe_tej`/`pb_tej`/`psr_tej`/殖利率的**自身歷史 expanding percentile**（絕對值沒用，分位才有）
7. **橫斷面** — 當日全市場報酬 rank、成交值 rank、同產業相對強弱（`XSMomRank` 已有雛形）
8. **市場狀態** — 加權指數位置/波動、市場寬度（上漲家數比）、大盤 beta、相對強度 RS
9. **日曆／事件** — 星期、月份、除權息日距離、財報 `announce_date` 前後距離
10. **基本面**（需 DB）— roe / 營收成長 / 毛利率的 QoQ、YoY 與同業分位

### 3.4 台股專屬的 action mask（RL 必備，不是 optional）

X 之外必須帶一組 sidecar 欄位，讓 env 在該 bar 直接把不合法動作遮掉：

- 漲跌停：`limit_status`、`next_limit_up` / `next_limit_down`（漲停買不到、跌停賣不掉）
- 處置／注意／全額交割：`disposition_stock`、`attention_stock`、`full_delivery`（分盤交易、限制券商）
- 停牌：該日無 bar
- 流動性：`value` 低於門檻（成交金額太小，滑價不可估）

沒有這層，RL policy 會學會在漲停板追買 —— 回測賺爆、實盤成交不了。

### 3.5 成本模型（決定 reward 正負號）

台股單邊：手續費 0.1425% × 券商折扣（雙邊）＋ 證交稅 0.3%（**僅賣出**，當沖減半 0.15%）＋ 滑價。
來回約 0.44%～0.6%。日線 swing 的邊際 edge 常常就這個量級，成本設定錯會讓整個 RL 訓練方向反掉。

---

## 四、需要開發的 function

判準（來自 `CLAUDE.md`）：**「v3 hypothesis-driven candidate 有沒有可能拿它當 operand？」**
是 → 建在 `invest_lab`，兩條路徑共用；否 → 留 `invest_ml.feature`。

### 4.1 建在 `invest_lab`（通用市場原語）

| # | 位置 | Function | 說明 | 優先 |
|---|------|----------|------|------|
| L1 | `invest_lab.market_data.tw_stock` | `load_price(symbol)` / `load_chip(symbol)` / `load_joined(symbol)` / `load_panel(symbols, start, end)` | 目前**完全沒有 loader**，只有 ingest 腳本。要做 date index 對齊、price⋈chip outer join、欄位驗證、缺漏 fail-loud | 🔴 P0 |
| L2 | `invest_lab.indicators.{trend,momentum,volatility,volume}` | 把 `feature_engine._BUILTIN_COMPUTE` 抽成真模組 | 修掉 `min_periods=1`（改回傳 NaN warm-up），並讓 registry 的 `func` 真的指得到。兩 repo 共用一份 | 🔴 P0 |
| L3 | `invest_lab.indicators.structure` 擴充 | `swing_points(df, ma_period=5)` | 轉折波高/低點：突破 MA5 後的最高點、跌破 MA5 後的最低點（notes/空頭確認.md） | 🔴 P0 |
| L4 | 同上 | `mid_wave_trend(df)` | 中波：向上突破 MA 取前低、向下跌破取前高的連線 → 趨勢方向 + 前方頭部/底部 | 🟠 P1 |
| L5 | 同上 | `consolidation_range(df, ...)` / `broke_consolidation_low(df, ...)` | 盤整區間高低點 + 「跌破盤整低點」（notes/events.md 出現 3 次） | 🔴 P0 |
| L6 | 同上 | `volume_spike_at_high(df, vol_mult, high_pctile)` | 高檔爆大量：量 > N×均量 且 收盤位於近期高檔分位 | 🔴 P0 |
| L7 | 同上 | `bear_ma_align` / `bear_structure_recent` / `broke_prev_low_recent` | 空方鏡像（目前只有多方版本，做空/出場訊號缺一半） | 🟠 P1 |
| L8 | 同上 | `dist_to_level_atr(df, level_series)` | 距關鍵位的 ATR 標準化距離 → 定態化的位置特徵 | 🟠 P1 |
| L9 | `invest_lab.indicators.chip`（新模組） | `inst_net_ratio` / `inst_trend_days` / `foreign_hold_chg` / `margin_balance_chg` / `short_to_margin` / `day_trade_ratio` / `director_pledge_chg` | 籌碼原語。資料欄位已存在，function 主要做「標準化成跨標的可比的比率」＋ point-in-time 對齊 | 🔴 P0 |
| L10 | `invest_lab.indicators.market`（新模組） | `market_breadth(panel)` / `relative_strength(sym, benchmark)` / `beta(sym, benchmark, window)` | 大盤/類股相對強弱 | 🟠 P1 |
| L11 | `invest_lab.indicators.support_resistance` | 重寫成 per-bar 時序輸出 | 現況是 stub（固定 strength=50），且是 long-format level 表，無法當 X 欄位 | 🟡 P2 |

### 4.2 建在 `invest_ml.feature`（ML 專屬，洩漏自己顧）

| # | Function | 說明 | 優先 |
|---|----------|------|------|
| M1 | `feature.panel.build_panel(...)` ✅ | 組出 `(date, symbol)` MultiIndex 原始寬表（呼叫 L1）；含 `is_etf`/`available_symbols` | 🔴 P0 |
| M2 | `feature.build.FeatureSpec` + `build_features(panel, spec) -> X` ✅ | 宣告式特徵組裝：`Feature(name, func, columns, params, kind)`，per-symbol 或 panel 級；**統一 per-symbol `.shift(spec.shift)`**（作者不可能忘記 shift、跨標的不滲）；附 `default_feature_spec()`（11 個 price-only 定態特徵起手式） | 🔴 P0 |
| M3 | `feature.normalize.TrainFitScaler` ✅ | **生死線工具**：`fit` 只吃 train 段，凍結 per-column median/IQR（robust）或 mean/std；`transform` 欄位集不符即 fail-closed；`save/load` JSON（artifact 一部分）；clip ±5 | 🔴 P0 |
| M4 | `feature.normalize.cross_sectional_zscore(X, by='date')` ✅ | 橫斷面標準化，同日內做、**零凍結參數＝最安全**；`min_obs` 門檻、`robust` 選項、clip | 🔴 P0 |
| M5 | `rolling_zscore(X, window)` / `expanding_rank(X)` | 只用過去視窗 → point-in-time 安全，也不需要凍結參數 | 🔴 P0（剩） |
| M6 | `feature.warmup.prune_warmup(X, min_bars)` ✅ | 砍掉指標 warm-up 段（per-symbol head-drop） | 🔴 P0 |
| M7 | `make_stationary(X, price_cols)` | 價格量綱欄位自動轉比率/對數差（M2 default spec 已示範手動做法） | 🟠 P1 |
| M8 | `add_lags(X, cols, lags)` / `stack_frames(X, k)` | RL 的 Markov 補償 | 🟠 P1 |
| M9 | `feature.tradability.tradability_mask(panel) -> DataFrame` ✅ | 漲跌停(`limit_status +/-`)／處置／注意(不擋)／全額交割(可切)／流動性(`min_value` 千元) → env action mask（§3.4）。**sidecar 非 X、不 shift**：旗標為 bar-t 收盤已知，gate t+1 下單即因果 | 🔴 P0 |
| M10 | `feature.split.split_train_select_holdout(...)` ✅ | **生死線工具**：train/select/holdout 三段 + embargo/max_lookback 斷言，fail-closed | 🔴 P0 |
| M11 | `feature.leakage.leakage_audit(X, ...) -> LeakageReport` ✅ | 生死線自動守門員。4 檢查：**segment_ranges**(時序/不重疊/embargo，critical)、**row_overlap**((date,symbol) 不跨段，critical)、**feature_shift**(每標的首 `expected_shift` 根全 NaN＝已 shift，warning)、**scaler_train_only**(選填傳 fitted scaler，重擬合 train 段比對參數；不符＝看過 holdout，critical)。`report.ok`/`raise_if_failed(strict=)` fail-closed | 🟠 P1 |
| M12 | `feature.labels.make_labels(panel, horizon, tp, sl)` ✅ | first-passage / triple-barrier 標籤（+1/-1/0 + label_return/exit_offset/exit_reason）。**內圈選模專用、forward-looking、絕不當 X**；同根雙觸→保守判 SL；裁決報酬仍歸 invest_lab | 🟡 P2 |

### 4.3 建在 `invest_ml.train`（RL 專屬）

| # | Function / Class | 說明 | 優先 |
|---|------------------|------|------|
| T1 | `train.env.TradingEnv`（Gymnasium API）✅ | `observation = X[i] ⊕ (position/unrealized_return/bars_in_trade)`（部位狀態 runtime 注入）；action=**目標部位** discrete（long-only `{0,1}` 或 `allow_short` `{-1,0,1}`）；`reward = 部位×下期報酬 − turnover 成本`（§6.3 單期非 Sharpe）；`action_mask()` 來自 tradable（不可交易→強制持有）。**成交價=`fill_price[i]`（傳 `next_open_ref`）、報酬用 open-to-open，無 same-bar 洩漏**。**Gymnasium 無硬依賴**：裝 `rl` extra → 真 `gym.Env`+typed spaces；沒裝 → headless 同介面可測。`settle_on_done` 期末強制平倉計出場成本 | 🔴 P0 |
| T2 | `train.cost.TwCostModel`✅ | `rate(side, day_trade)`=notional 分數（env 用）、`cost(side, price, shares)`=絕對 NTD（含 NT$20 手續費下限）、`round_trip_rate()`。手續費 0.1425%×折扣（雙邊）+ 證交稅 0.3%（賣出、當沖半）+ 滑價（§3.5，來回 ~0.585% 落在 0.44–0.6% 帶內） | 🔴 P0 |
| T3 | `train.sampler.PanelEpisodeSampler(x, fill_price, tradable, *, episode_length, min_length, feature_columns, weighting, seed)` ✅ | 跨標的抽 episode 餵 panel RL。per-symbol 取**最長連續 valid 區段**（feature 非 NaN + fill 有效，永不跨資料洞拼接），episode=定位切片→`Episode.make_env()`/`sample_env()`。`episode_length` 固定 int 或 `(lo,hi)` 變長；`weighting` by_windows(預設,∝可用起點)/uniform/by_bars。太短的 symbol 自動不合格、零合格 raise。**生死線由 caller 的 split 顧**（只餵 train/select 段）；survivorship §6.5：panel RL 放大，有下市股要放進 panel | 🔴 P0 |
| T4 | `train.policy_mask.PolicyToMask(policy, spec, *, scaler, cost_model, allow_short, direction, fill_col, min_value)` ✅ | **接回裁判的膠水**：實作 `adjudicate.SignalModel` protocol。`signals(df)` 內做 build_features→凍結 scaler.transform→dropna→greedy env rollout→position series→`entry_mask`(0→±1)/`exit_mask`(±1→0，無出場則 None)。**position→mask 規則寫進 artifact metadata**；決策用 shift(1) 特徵、標在 bar t＝因果。policy 吃 callable 或 SB3 `.predict` | 🔴 P0 |
| T5 | `train.artifact.freeze_artifact(out_dir, *, policy_path, spec, ranges, scaler, cost_model, ...)` ✅ | 凍結 finalist → `artifact.json`（**決定性、內嵌 policy sha256、無 timestamp**＝同輸入同 hash）+ 複製 policy + scaler.json + freeze_info sidecar。`artifact.json` 即 `adjudicate` 的 `model_artifact_path`（雜湊它＝pin 整個 finalist）。回程：caller 自載 policy + `TrainFitScaler.load` + 同 spec 重建 PolicyToMask → `adjudicate.run(model, holdout_df, model_artifact_path=artifact.json)` | 🔴 P0 |
| T6 | `train.ledger.TrialLedger(path)` ✅ | 試模計數（CLAUDE.md 硬性要求）。**append-only JSONL**（每次 mutation 追加整筆快照、last-write-wins、full history 留存、corrupt line fail-loud）。`record`(每個內圈試模都記，不只好的)→`promote`→`attach_verdict`(存 adjudicate.run 結果 curated 子集 + fdr_eligible)→`book`(**薄包 invest_lab `book_external_signal`＝online-FDR，lazy import 不硬依賴 DB**；拒 booking 非 eligible 的 dry 結果)。`assert_fdr_accounted`(eligible-but-unbooked→raise，擋只報 winner 的靜默 multiple testing)、`summary`/`to_frame`。**分工**：試模計數＝invest_ml；FDR 數學＝invest_lab | 🟠 P1 |

---

## 五、建議新增的熱門指標

### 5.1 第一優先（台股語彙 ＋ 直接對應 notes）

| 指標 | 為什麼 |
|------|--------|
| **KD（Stochastic）** | 台股散戶語彙第一名，且與 RSI 資訊不完全重疊（含 high/low 而非只有 close） |
| **BIAS 乖離率** | 台股最常用的均線距離指標，天然定態，是 §3.2 要的形式 |
| **ZigZag / Fractal（Bill Williams）** | 轉折波（L3）的標準工業做法，可直接支撐 notes 的高低點判斷 |
| **Donchian Channel** | 前高/前低區間 —— 「跌破盤整低點」的通用化 |
| **ADX / DMI** | 區分「有趨勢 vs 盤整」，是 regime filter 的標準答案 |
| **Bollinger %B ＋ Bandwidth** | %B 定態化位置、Bandwidth 是盤整/擴張的最佳單一特徵 |
| **量價背離偵測** | 「高檔爆大量」的一般化：價創高但量能/OBV 不創高 |
| **K 線型態**（吞噬、十字、長黑長紅、缺口 gap） | notes 大量以 K 棒形態描述判斷 |

### 5.2 第二優先（動能／波動／量價補完）

- 動能：`CCI`、`Williams %R`、`ROC`、`TSI`、`Aroon`、`SuperTrend`、`Ichimoku 一目均衡表`
- 波動：`Keltner Channel`、`Historical Volatility`、`ATR%`、`Ulcer Index`
- 量價：`MFI`、`Chaikin Money Flow`、`A/D Line`、`Force Index`、`Volume Oscillator`、
  `日均價 = value/volume`（台股日線沒有 VWAP，這是最佳替代）
- 相對強度：`Mansfield RS`、產業 RSC

### 5.3 第三優先（給 RL 判斷 regime 的統計特徵）

`Hurst exponent`、報酬自相關、`sample entropy`、`fractal dimension`、
`realized skew / kurtosis` —— RL 對 regime 敏感，這類特徵幫助 policy 分辨「該不該出手」。

### 5.4 籌碼衍生（資料已有，只差 function）

籌碼集中度、外資/投信連買天數（投信作帳在台股是有名的季底效應）、融資使用率、
券資比、當沖比、借券賣出餘額、董監質押變化 —— 見 L9。

---

## 六、RL 特有的風險提醒

1. **生死線對 RL 更嚴格。** RL 的 exploration/replay 也算「看過資料」。hold-out 段在凍結前
   **一次 rollout 都不能做**，包含 early-stopping 的驗證。建議三段切：train / select（內圈調參）/ hold-out（只跑一次）。
2. **樣本量。** 單標的 4823 根日線遠低於 RL 的 sample efficiency 需求 → 必須走 panel RL（T3）。
3. **reward 設計。** 建議用「含成本的單期報酬」而非 Sharpe —— Sharpe 不是 Markov 的，會讓
   value function 定義不良。風險控制改用部位懲罰項或 drawdown penalty。
4. **最終仍要輸出 mask。** 不論 policy 多複雜，交到 `invest_lab` 的只有 `entry_mask` / `exit_mask`
   （T4）。position series → mask 的轉換規則要先定義好並寫進 artifact metadata。
5. **存活者偏差**（§2.3）在 panel RL 上會被放大：policy 學到的是「在活下來的股票上交易」。

---

## 七、建議的落地順序

1. **L1 loader ＋ M1 build_panel** — 沒有 loader，什麼都做不了
2. **L2 指標模組化 ＋ M6 prune_warmup** — 把 `min_periods=1` 的地雷先拆掉
3. **M4/M5 正規化 ＋ M10 split** — 生死線工具先到位，之後每個實驗都免費繼承
4. **L9 籌碼原語** — 期望值最高的全新特徵群
5. **L3/L5/L6 結構指標** — 把 notes 的交易語彙碼化
6. **M9 tradability_mask ＋ T1/T2 env** — RL 才真的能開始跑
7. **T4/T5 凍結與 mask 轉換** — 接回 invest_lab 裁判
