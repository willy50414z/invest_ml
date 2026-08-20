# B3 — 營收動能事件訊號：研究計畫

**主題**：以 monthly revenue surprise 為核心訊號源，建構獨立於 price/chip momentum 的
data-driven 進場策略。

**規劃者**：Claude（deepseek 委託）。**日期**：2026-08-01。**狀態**：規劃中，尚未實驗。

---

## 1. Hypothesis

### 1.1 核心假說

> 台股月營收公告後，市場對營收驚喜（revenue surprise）的反應**不是瞬時完全反映**，
> 存在一個可交易的事後漂移（post-announcement drift, PAD）。

具體機制：

1. **有限注意力（limited attention）**：月營收一次公布全市場上千檔，多數標的不會被即時消化。
   機構法人有產業分工、散戶看新聞標題，真正被快速定價的只有少數焦點股。
2. **數字需要詮釋**：單月 YoY 數字本身不構成訊號——需要對照過去軌跡、同業水準、是否連續
   成長，這些詮釋需要時間擴散。
3. **機構佈局節奏**：法人看到營收數字後不會立刻滿倉——有部位限制、流動性考量、內部決策
   流程，進場可能分散在公告後數天至數週。

### 1.2 與既有 branch 的正交性論證

| Branch | 訊號源 | 時間尺度 | 資訊型態 |
|--------|--------|---------|---------|
| T-series（已 booked） | price + chip | 日內～數日 | 價量/籌碼 momentum |
| B1（RL） | price + chip（18 欄） | 序列決策 | 價量模式（RL policy） |
| **B3（本 branch）** | **monthly revenue** | **月頻事件** | **基本面（營收）** |

營收數字本身**不是價格的函數**——它是公司營運的實質產出。price/chip 模型學的是「市場
已經在交易的東西」，營收訊號學的是「市場還沒完全反映的基本面變化」。因此即使兩個訊號
進場時間有重疊，它們捕捉的是**不同來源的 alpha**，在線上 FDR family 內是合理的多元
訊號（diverse signals → higher family-wise power）。

### 1.3 為什麼這件事可能還沒被套利掉

- 台股月營收是**公開、高頻（月）、全市場覆蓋**的資料，但大多數量化研究聚焦 price/volume
  因子，月頻基本面在日線模型中常被忽略。
- 台股以散戶為主（~60% 成交量），散戶對營收數字的反應以「新聞標題股」為主，系統性
  掃全部 stocks 做 surprise ranking 的行為主體有限。
- 潛在套利者（外資/自營）的交易成本與部位限制使他們無法在短窗口內完全消除 mispricing。

---

## 2. Signal Construction

### 2.1 Revenue Surprise 的定義

不採用單一公式，而是一個**可替換的 surprise 定義家族**（v0 → v1 漸進）——每個定義
都是一個橫斷面排名後轉為進場門檻：

**v0 baseline（最簡單、最少自由度）**：
```
surprise = rev_yoy  （原始 YoY 成長率）
```

**v1 候選（增加穩健性）**：
```
surprise_a = rev_yoy - trailing_4q_avg_yoy     （YoY 加速度）
surprise_b = rev_yoy - sector_median_yoy       （產業相對 surprise）
surprise_c = rev_yoy_zscore                     （rolling 8q z-score，標準化波動）
surprise_d = rev_3m_growth - rev_12m_growth     （近期加速）
```

v0 先用最原始定義建立 baseline，後續變體只在 v0 通過 select 排序後才值得投入實驗
預算（避免多試 = p-hacking）。

### 2.2 精確的 Point-in-Time 時序

台股法規：每月營收**次月 10 日前**公告。例如 6 月營收最晚 7/10 公告。

**pit_date 鐵律**：`load_revenue` 回傳的 frame 有 `pit_date` 欄（實際公告日，2006-2012
用次月 10 日 impute）。`align_revenue` 以 `merge_asof(left=交易日, right=pit_date,
direction="backward")` 對齊——交易日 t 只看到 `pit_date <= t` 的最新營收。

**公告日當天可以交易嗎？**
- 營收通常在**收盤後**公告（下午～晚上），所以公告日當天的收盤價**不包含該營收資訊**。
- `align_revenue` 的 `merge_asof(direction="backward")` 會讓公告日當天就看到該筆營收——
  這有約半天（盤後公告 vs 盤中）的輕微 look-ahead。
- **對策**：在 `align_revenue` 之後對 revenue feature columns 再 shift(1)，確保
  公告日 t 的營收只能用於 t+1 的進場決策。Feature 層的 `build_features` 已經統一做
  `shift(spec.shift)`（default=1），所以只要 revenue align 後不另做 shift 即可讓
  `build_features` 的統一 shift 處理這層。實際上：
  - `align_revenue` → daily index 上已對齊（pit_date ≤ t 的最新營收）
  - `build_features` → per-symbol shift(1) → t 的 X 用的是 t-1 對齊的營收
  - **因果正確**：t 收盤後公告的營收，在 t+1 交易日才進入模型視野

### 2.3 從 Surprise 到 Entry Mask 的映射

**v0 規則**（零超參、純排名）：

```
For each trading day t:
  1. 收集當天全市場的 surprise[t]（已 shift，只用到 t-1 的 pit_date）
  2. surprise 排名 top-K 檔 → entry_mask[t] = True
  3. 其餘 → False
```

其中 `K` 是唯一需要選的參數（在 select 段上用 grid search 決定）。`K` 代表「每天做多
全市場營收最強的 K 檔」。

**long-only**（第一階段）。short side 留待 v0 驗證有效後再 mirror。

### 2.4 Horizon 與 Exit 規則

- **Horizon**：`"5bar"`（約一週）。營收公告後漂移應在一週內消化完——過長 horizon 會引入
  無關雜訊、過短則反應不足。
- **v0 無 exit_mask / TP / SL**：純固定 horizon，讓 baseline 最簡單。後續若 observed mean
  有 edge，再測試 exit-managed 是否能提高 net@0.5%。
- **為什麼是 5bar 不是 24h**：月營收 cross-sectional ranking 的 alpha 衰減較慢（與
  price momentum 不同），5bar = 一週給市場足夠時間消化，但也夠短、不會捲入下一期營收公告。

### 2.5 Universe

- `load_joined(require_chip=False)` → 完整 3403 檔 price universe（含下市股）。營收
  訊號**不需要籌碼資料**，所以可用最大 universe。
- 排除 ETF（00 開頭）。
- 排除 `tradability_mask` 擋掉的 bar（漲跌停、全額交割、流動性不足）。
- **選模段（select）先用前 300 大市值**（降低雜訊、加速迭代），holdout 才跑完整 universe。

---

## 3. 生死線 Split & Leakage Checklist

### 3.1 時間切分

| 段 | 範圍 | 用途 |
|----|------|------|
| **train** | 2015-01-01 ~ 2019-12-31 | 若有 ML 模型則訓練（v0 無 model，只調 `K`） |
| **embargo** | 2020-01-01 ~ 2020-12-31 | 緩衝帶（實際上 v0 無訓練，embargo 仍保留以養成習慣） |
| **select** | 2021-01-01 ~ 2021-12-31 | 調參 K、比較 surprise 變體、決定 finalist |
| **embargo** | 2022-01-01 ~ 2022-06-30 | 半年的 select→holdout 緩衝（營收事件漂移需更長 embargo，避免跨段 overlap） |
| **holdout** | 2022-07-01 ~ 2023-12-31 | **只看一次**的裁決段 |

**為什麼 embargo 從 train/select 的一年拉到 select/holdout 的半年**：營收是月頻事件，
一個標的在上一個段尾的最後一次公告事件，其漂移可能跨越到下一段。5bar horizon 的漂移
最長一週，但為了保守起見保留空間。

### 3.2 參數凍結規則

v0 沒有 ML model，但仍需凍結的參數：

| 參數 | 擬合段 | 凍結規則 |
|------|--------|---------|
| `K`（每日進場檔數） | 只在 select 上 grid search | 選定後凍結，holdout 不調 |
| surprise 公式選擇 | 只在 select 上比較 | 選定後凍結 |
| sector median（若用 v1 surprise_b） | 用 train 段算 per-sector baseline | 凍結，select/holdout 套用 |

**v0 最簡路徑**：用原始 `rev_yoy`，只選 `K`，不需要任何凍結參數——這讓 v0 baseline 幾乎
無洩漏風險。

### 3.3 Leakage 完整檢查表

- [x] **pit_date 規則**：`align_revenue` + `build_features` 統一 shift(1) → 公告日 t 盤後
  的營收只能用於 t+1 進場
- [x] **時間切分**：train/select/holdout 不重疊，有 embargo
- [x] **凍結參數**：K 只在 select 上選定
- [x] **全樣本統計禁區**：v0 沒有 normalization / scaler → 零全樣本洩漏
- [x] **survivorship**：用完整 3403 檔 universe（含下市股），見 §6.3
- [x] **tradability gate**：進場前過 `tradability_mask`（漲跌停不可交易）
- [x] **look-ahead via industry**：產業分類非 PIT（當前分類套全歷史）——只用於分組，不進
  訊號。v0 不使用產業分類，v1 若用 sector-relative surprise 則此為已知弱點（見 §6.4）

---

## 4. Adjudication Design

### 4.1 為什麼是 Pooled Matched-N

營收 cross-sectional ranking 的訊號本質是：**「全市場營收最強的 K 檔，平均而言跑贏
全市場隨機進場」**。

這是一個**單一假說**（one hypothesis），不應該拆成 300+ 個 per-symbol verdict 再挑
最好的——那是 silent multiple testing。

`adjudicate_external_signal_pooled` 做的是：

1. 所有 symbols 的 entry events 的 `return_pct` 全部 pooled → 一個 `observed_mean`
2. 所有 symbols 的 matched-N return pool 全部 concatenated → 一個 universe-wide null pool
3. 從 null pool 抽 n 次 → 一個 p-value

**這是一個 honest single hypothesis**，對齊 cross-sectional ranking 的訊號本質。

### 4.2 裁決參數

```python
adjudicate_masks_pooled(
    frames=holdout_frames,          # dict[symbol] -> OHLCV DataFrame
    entry_masks=holdout_entry_masks, # dict[symbol] -> bool Series
    horizon="5bar",
    adjudicate_range=("2022-07-01", "2023-12-31"),
    seed=7,
    direction="long",
    signal_id="rev_surprise_v0_K{N}",
    b=10_000,
    fee_rate=0.0005,               # 對齊 flat 0.5% round-trip
)
```

### 4.3 為什麼不先做 Single-Name

Single-name 對營收訊號沒有意義——營收 ranking 的 edge 在於**系統性做多全市場最強的 K 檔**，
任何單一個股的營收 surprise 事件量太少（一年 12 次），統計力不足。Pooled 才是正確
的實驗單元。

---

## 5. Milestones

### M0：Data Readiness Check（0.5 天）

- [ ] 確認 `load_revenue` 全 universe 可用性（3051 檔），與 price 3403 檔交集量
- [ ] `align_revenue` 接上 daily price index，確認 pit_date shift 紀律
- [ ] 視覺化抽樣：任選 5 檔，畫出 rev_yoy 對齊 daily bar 的時間軸，手動驗證無 look-ahead
- [ ] 確認 2021（select）與 2022H2–2023（holdout）的 revenue 涵蓋率

**Go/no-go**：revenue × price 交集 < 1000 檔或 holdout 涵蓋率 < 80% → 暫停，先補資料。

### M1：v0 Baseline on SELECT（1 天）

- [ ] 實作 `RevenueSurpriseSignal`：
  - 每天收盤後：收集全市場最新已知 rev_yoy
  - 排名取 top-K
  - 產生 entry_mask（只做多有 tradability 的 bar）
- [ ] 在 **select 段（2021）**上 sweep `K ∈ {5, 10, 20, 30, 50, 100}`
- [ ] 每個 K 跑 `adjudicate_masks_pooled`（mode="dry"），記錄：
  - n（pooled events 總數）
  - observed_mean（平均 return_pct）
  - net@0.5%（= observed − 0.005）
  - p_value（dry）
  - PF
- [ ] 選出 select 上 `net@0.5%` 最高的 K 作為 v0 finalist

**Go/no-go**：若 select 上所有 K 的 net@0.5% ≤ 0（或最佳 p > 0.05），則 revenue surprise
單獨不足以構成 edge → 考慮加入 confirmation feature（§6.2 的 hybrid 路徑），或判定
B3 為 negative result。

### M2：v0 Holdout Verdict（0.5 天，只在 M1 通過後執行）

- [ ] 用 M1 選定的 K，在 **holdout 段（2022-07-01 ~ 2023-12-31）** 上跑一次
      `adjudicate_masks_pooled`（mode="verdict"）
- [ ] 記錄 holdout 結果到 `results.md`
- [ ] 若 holdout p < 0.05 且 net@0.5% > 0：
  - [ ] git clean → `mode="verdict"` → `upload=True` → 進 FDR family `ext::tw_long_tb::2022-2023`
- [ ] 若 holdout p ≥ 0.05：記錄 negative result，B3 v0 判定無 edge

**注意**：holdout **只看一次**。若 v0 失敗，不得回頭調 K 再測 holdout——那是 p-hacking。
若要試新變體（v1 surprise 公式），需要在新變體上**重新跑 select**（M1 的變體版），
再拿新 finalist 看 holdout（消耗另一次 family-wise alpha）。

### M3：Surprise Variant Exploration（只在 M2 成功或 v0 negative 但認為值得改公式時）

- [ ] 實作 surprise_a（YoY acceleration = rev_yoy − trailing 4q avg）→ 重跑 M1
- [ ] 實作 surprise_b（sector-relative = rev_yoy − sector median）→ 重跑 M1
- [ ] 比較各變體在 **select** 上的排序（net@0.5%），選最佳者
- [ ] 若最佳變體與 v0 不同：拿新 finalist → 進 holdout → 花另一筆 FDR alpha

### M4：Confirmation / Hybrid（選擇性，只在 revenue-only 邊際有效時）

- [ ] 用既有 `SupervisedSignalModel`（price+chip 特徵），在 revenue surprise top-K
      的 subset 上 re-score → hybrid entry_mask
- [ ] 這實質上是一個「先用營收縮小 universe，再用 price/chip 擇時」的兩階段 filter

### M5：Short-Side Mirror（選擇性，只在 long side booked 之後）

- [ ] 做空營收最差的 K 檔（bottom-K rev_yoy）
- [ ] 獨立 adjudicate（獨立的 p-value，獨立的 FDR alpha 消費）

---

## 6. Risks & Confounds

### 6.1 Revenue-Price Correlation（最大的 confound）

**風險**：rev_yoy 與過去價格動能高度相關——營收好的股票通常已經在漲。若 revenue surprise
只是 proxy 了 price momentum，那它對既有 price+chip model 不是正交 alpha，而是
redundant signal。

**檢測方法**：
- 在 select 段上計算 `rev_yoy` 與常見 price momentum 特徵（20d/60d return、RSI、MACD）
  的 cross-sectional rank correlation（每天算一次 Spearman ρ，取時間平均）。
- 若 |ρ| > 0.3 → 高度重疊，revenue-only 可能只是 momentum 的 noisy proxy。
- 若 |ρ| < 0.2 → 訊號源足夠獨立，有正交 alpha 潛力。

**緩解**：若相關性高，v1 可用 price-momentum-residualized surprise（rev_yoy 對 price
momentum 回歸取殘差）——但這需要 fit 回歸參數（在 train 上），增加複雜度。

### 6.2 Small-N Announcement Events

**風險**：營收是月頻事件。每月全市場 ~1700 檔公告營收（扣除無營收的 ETF/權證等），
但 pit_date 集中在次月 8-10 日。這表示：

- 大多數交易日**沒有新的營收公告**——surprise ranking 在兩次公告窗口之間是靜態的
  （只是 re-rank 同樣的舊數字）。
- 真正的「新資訊日」一個月只有 ~3-5 天（公告密集的 8-10 日）。
- Entry events 集中在公告後幾天，樣本數 n 可能偏小。

**對策**：
- 不是只在公告日進場——而是**每天**都用「最新已知營收」排名，持續持有 top-K。
  這讓 entry events 分散在整個月，增加 n。
- 在 results 中記錄 per-month n distribution，確認沒有單月驅動全部 edge。

### 6.3 Survivorship Bias

**風險**：若只用存活股（目前仍在市股票），回測會高估績效——下市股通常是營收爛的股票，
它們不會出現在 top-K 中（但會影響排名門檻），且做多 bottom-K 時它們被排除會美化
short side。

**對策**：
- 使用 `load_joined(require_chip=False)` 拿完整 3403 檔（含 708 檔下市股）。
- 下市股在退市日後 price 為 NaN → `tradability_mask` 自然擋掉。

### 6.4 Sector Concentration

**風險**：某些產業的營收有強季節性（電子業 Q3 旺季、營建業年底入帳），surprise ranking
可能在特定月份集中於特定產業，導致實質上是 sector bet 而非 stock selection。

**檢測方法**：
- 在 select 段上，每月計算 top-K entry 的 sector distribution HHI（Herfindahl index）。
- 若 HHI > 0.3 → 高度集中，edge 可能是 sector 輪動而非 stock-level alpha。

**緩解**：v1 sector-relative surprise（surprise_b）可直接消除 sector 層的季節性，
但需要產業分類——而 `load_industry` 非 PIT（見下方）。

### 6.5 Industry Classification 非 PIT

`load_industry` 是**當前**產業分類套用到全歷史，沒有 effective date。如果用
sector-relative surprise（surprise_b），同業比較的「同業」定義在早期可能有誤
（公司後來換產業）。

**影響評估**：產業分類變化緩慢（大多數公司十年不換產業），對於 2015-2023 的回測
影響有限。但要在 results 中標註此限制——它是一個 known weakness，不是 silent leak。

### 6.6 2013 Price Gap

2012-12-29 ~ 2013-12-01 的 price 資料有 11 個月缺口（見 `tw_stock.py` 的 docstring）。
train 段（2015-2020）不會碰到此問題，但若後續把 train 往前推到 2013 以前會被影響。
目前無風險。

---

## 7. First Experiment Spec（v0 Baseline）

### 7.1 Feature Formula

```
feature[t] = rev_yoy[t-1]   # 最新已知的 YoY 營收成長率，已 shift
```

其中 `rev_yoy[t-1]` 的來源：
1. `load_revenue(symbol)` → 月頻 revenue frame（index = report_date）
2. `align_revenue(daily_price_index, revenue, columns=["monthly_revenue_growth_rate_pct"])`
   → daily index，pit_date ≤ t 的最新值
3. `build_features(panel, spec, shift=1)` → per-symbol shift(1)，確保 t 的 X 用的是
   t-1 的 aligned 值

### 7.2 Threshold Rule

```
每天 t：
  candidates = 當天 tradable 的所有 stocks（tradability_mask == True）
  rank = candidates 按 rev_yoy[t] 降冪排名
  entry_mask[t] = (rank <= K)
```

K 從 `{5, 10, 20, 30, 50, 100}` 中在 select 段上 sweep。

### 7.3 Universe for v0

- Source: `load_joined(require_chip=False)` — 3403 檔（含下市股）
- 排除 ETF（symbol 以 "00" 開頭）
- 排除 tradability_mask == False 的 bar
- Select 段實驗先用 top-300 市值（加速），holdout 用全 universe

### 7.4 Ranges

| 參數 | v0 值 |
|------|------|
| train（若有用） | 2015-01-01 ~ 2019-12-31 |
| select（調參 K） | 2021-01-01 ~ 2021-12-31 |
| holdout（最終裁決） | 2022-07-01 ~ 2023-12-31 |
| embargo（train/select 間） | 2020-01-01 ~ 2020-12-31 |
| embargo（select/holdout 間） | 2022-01-01 ~ 2022-06-30 |

### 7.5 Adjudication Call（pseudocode）

```python
from invest_ml.adjudicate import adjudicate_masks_pooled
from invest_ml.feature.panel import build_panel
from invest_ml.feature.tradability import tradability_mask
from invest_lab.indicators.revenue import align_revenue
from invest_lab.market_data.tw_stock import load_joined, load_revenue

K = 20  # 由 select sweep 決定

frames = {}
entry_masks = {}

for symbol in universe:
    price = load_joined(symbol, require_chip=False)
    rev = load_revenue(symbol)
    aligned = align_revenue(price.index, rev, columns=["monthly_revenue_growth_rate_pct"])
    rev_yoy = aligned["rev_yoy"].shift(1)  # pit_date 安全 shift

    # Cross-sectional ranking（需要全市場的 rev_yoy 才能排名——見下方 note）
    # 實際上這需要在 panel level 做，per-symbol loop 只是示意
    tradable = tradability_mask(price)
    rank = cross_sectional_rank(rev_yoy)  # 同日全市場排名
    entry = tradable & (rank <= K)

    frames[symbol] = price
    entry_masks[symbol] = entry

result = adjudicate_masks_pooled(
    frames=frames,
    entry_masks=entry_masks,
    horizon="5bar",
    adjudicate_range=("2022-07-01", "2023-12-31"),
    seed=7,
    direction="long",
    signal_id=f"rev_surprise_v0_K{K}",
    mode="verdict",     # holdout 用 verdict；select sweep 用 dry
    b=10_000,
    fee_rate=0.0005,
)
```

### 7.6 預期結果範圍（ballpark）

基於既有 T-series 經驗（LGBM price+chip `net@0.5%` ~+0.26%）與 B1 RL（~+0.12%），
對 revenue-only 的合理預期：

- **Bull case**：`net@0.5%` +0.15% ~ +0.25%（營收 surprise 提供獨立 alpha）
- **Base case**：`net@0.5%` +0.05% ~ +0.15%（有 edge 但比 price+chip model 弱）
- **Bear case**：`net@0.5%` ≤ 0（營收 surprise 無 standalone edge，或已被 price 完全反映）

任何 `net@0.5%` > 0 且有統計顯著性（p < 0.05 on holdout）都值得 book——它是獨立
訊號源，即使單獨較弱，在 FDR family 內與 price/chip 訊號組合可提高 family-wise power。

---

## Appendix A：檔案規劃

```
invest_ml/
  feature/
    revenue.py          # RevenueSurpriseSignal: 從 rev_yoy → cross-sectional rank → entry_mask
  train/
    supervised.py       # 可能複用 SupervisedSignalModel 或新寫 light wrapper
  adjudicate/           # 不變——用既有 run_pooled
```

訊號實作應該實作 `SignalModel` protocol（`signals(df) → (entry_mask, exit_mask | None)`），
讓它可以通過既有的 `run_pooled` 路徑裁決。

## Appendix B：與其他 Branch 的互動

- **B1（RL）**：完全獨立。RL 用 price+chip 做序列決策，B3 用營收做橫斷面排名。
- **B2（supervised breadth）**：B2 擴充監督式的 short side + sector 特徵，與 B3 的
  訊號源（revenue vs price/chip）正交。兩個 branch 的最終 finalist 會進同一個
  online-FDR family `ext::tw_long_tb::2022-2023`，family-wise alpha 消費需要各自
  計帳。
- **T-series（booked）**：既有的 LGBM price+chip finalist 已 booked。B3 若成功，
  將是 family 內第二個獨立訊號源。
