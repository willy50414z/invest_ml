# 台股 ML 訓練前：Feature 增補與資料補強建議

> 產出日期：2026-08-01
> 顧問範圍：`invest_ml` 現有資料盤點、Q1 現有資料未用維度、Q2 建議新增資料源
> 核心瓶頸：**edge 量級（~12bps）< 0.5% 成本，非統計技巧不足（holdout p=0.0001 已證明）**

---

## 0. 診斷回顧：瓶頸不是「模型不夠準」，而是「訊號不夠大/不夠久」

### 0.1 三條證據線

| 現象 | 涵義 |
|---|---|
| holdout p=0.0001，訊號與 finalist 正交 | 統計技巧真實存在，非雜訊 |
| 毛 edge 僅 ~12bps，扣 0.5% 後不可交易 | edge 量級是根本問題 |
| XGBoost/LGBM Jaccard 0.73、sector 橫斷面 Jaccard 0.70 | 換模型/加橫斷面只是在同一維度上 refinish，不會改變經濟結果 |

### 0.2 已知正在修的地基問題（直接影響 Q1/Q2 判斷）

- **宇宙錯配**：「代號前 300」= 1101~2248，231/300 傳統老經濟股，完全排除 2330 台積電與電子/半導體/科技。低 dispersion 的宇宙先天難產出橫斷面 alpha。
- **修復方向**：市值/流動性排名、point-in-time、含下市股。**這個修復本身可能比補任何新 feature 都重要** — 見 Q2 綜合排序。

### 0.3 建議邏輯的篩選原則

每條建議都經過三個 gate：
1. **邊際 edge 量級**：能否產出 >25~50bps 的毛 edge（讓淨 edge 穿過 0.5% 成本）？
2. **正交性**：是否與現有 price+chip 18 個 feature 捕捉不同的市場機制？
3. **horizon 延展性**：能否支撐 5~20 天以上的持倉週期（降低換手率、攤平固定成本）？

---

## Q1：以現有資料，還可以增加哪些 feature？

### 1.1 優先序總覽

| 優先級 | 類別 | 潛在 edge 量級 | 正交性 | horizon | EV 判斷 |
|---|---|---|---|---|---|
| ★★★ | 估值維度（PE/PB/PSR/殖利率） | 中（30~80bps） | 高 | 長（20~60D） | 強烈建議 |
| ★★★ | 營收預估達成率與修正 | 中高（40~100bps） | 高 | 中長（10~40D） | 強烈建議 |
| ★★☆ | 法人持股比變化 vs 淨買賣的背離 | 中（30~60bps） | 中高 | 中（10~30D） | 建議 |
| ★★☆ | 融券使用率/券資比動態 | 中低（20~50bps） | 高 | 短中（5~20D） | 建議（特定情境） |
| ★★☆ | 毛利率/淨利率趨勢（從營收/淨利推算） | 中（30~60bps） | 高 | 長（20~60D） | 建議 |
| ★☆☆ | 當沖比極端值 | 低（10~30bps） | 中 | 短（3~10D） | 輔助訊號 |
| ★☆☆ | 董監質押比變動 | 低中（15~40bps） | 高 | 長（30~120D） | 輔助、低頻事件 |
| ★☆☆ | 每股淨值成長 | 低（10~25bps） | 中高 | 長（20~60D） | 輔助、掩護性 |
| — | sector 橫斷面 percentile | 已證冗餘 | — | — | 不建議 |

### 1.2 各項詳細說明

#### ★★★ PE/PB/PSR/殖利率 — 估值維度（現有、完全未用）

**資料位置**：`pe_tse`、`pe_tej`、`pb_tse`、`pb_tej`、`psr_tej`、`dividend_yield_tse`、`cash_dividend_yield`（price 表，日頻）。

**為何現在沒用但該用**：
- 現有 18 個 feature 全是 price 動量/波動/量能 + chip 流向。估值是完全不同的機制 — 它捕捉的是「價格相對於基本面是否合理」，不是「價格最近怎麼動」。
- 實證上，台股價值因子（低 PB、高殖利率）在 20~60 天 horizon 有顯著橫斷面 spread，尤其在非電子股（目前宇宙的主體）更穩定。

**建議構造方式**（point-in-time 安全）：

```
# 所有計算 bar t 只能用 ≤t 的資料

# 1. Cross-sectional percentile（在宇宙內排名，非絕對值）
pb_rank = pb_tej.rank(pct=True)          # 低 PB = 價值端
pe_rank = pe_tej.rank(pct=True)          # 低 PE = 價值端（負值 PE 獨立處理）
dy_rank = dividend_yield_tse.rank(pct=True)  # 高殖利率 = 價值端

# 2. PB 的變化（價值發現 vs 價值陷阱）
pb_change_3m = pb_tej / pb_tej.shift(60) - 1   # 3 個月 PB 變化
# PB 下降 + 低絕對 PB = 可能是價值陷阱；PB 持平但便宜 = 真正低估

# 3. 殖利率穩定性
dy_std_12m = dividend_yield_tse.rolling(252).std()
dy_cv = dy_std_12m / dividend_yield_tse.rolling(252).mean()
# 高殖利率 + 低波動 = 穩定派息股；高殖利率 + 高波動 = 可能有問題

# 4. PSR 輔助（營收不賺錢的公司 PE 無意義）
psr_rank = psr_tej.rank(pct=True)
```

**預期效果**：
- 估值訊號與動量/籌碼的相關係數通常 <0.15，正交性高。
- Horizon 較長（20~60D），可有效降低換手率。
- 在財報季前後（每年 3/5/8/11 月）訊號最強 — 可與事件日曆疊加使用。

**風險**：
- 估值因子在強趨勢市中會持續「便宜更便宜」，需要搭配 regime filter（見 Q2）。
- TEJ vs TSE 兩套 PE/PB 可能有差異，建議比對後擇一使用，或取兩者一致為強訊號、不一致為弱訊號。

---

#### ★★★ 營收預估達成率與修正（現有、完全未用）

**資料位置**：`estimated_revenue`、`cumulative_revenue_achievement_pct`（revenue 表，月頻，pit_date 已備）。

**為何是高潛力維度**：
- 這是台股特有的高品質資料 — 公司每月公告營收時，市場已有分析師/公司自結預估值。**預估 vs 實際的差距**是 price discovery 的核心驅動，比「營收年增率」本身更接近市場實際定價邏輯。
- 現有 `rev_yoy` 只是事後描述，預估達成率才是事前預期差。

**建議構造方式**（point-in-time 安全，用 pit_date as-of + shift(1)）：

```
# 以 pit_date 為準，bar t 只能看到 pit_date ≤ t 且已公告的營收

# 1. 單月達成率（原始欄位直接用）
monthly_achieve = cumulative_revenue_achievement_pct  # 注意：這是「累計」達成率

# 2. 達成率變化（預期修正的方向與幅度）
achieve_change_mom = monthly_achieve - monthly_achieve.shift(1)

# 3. 連續超標/未達標的持續性
achieve_streak = (monthly_achieve >= 100).rolling(4).sum()   # 近 4 個月超標次數
miss_streak    = (monthly_achieve < 100).rolling(4).sum()

# 4. 達成率與股價反應的背離
# 超標但股價未漲 → 市場已 price-in 或有利空抵消 → 後續可能有補漲
# 未達標但股價未跌 → 市場認為一次性因素 → 後續可能補跌
# 需結合營收公告日前後的 price return
```

**預期效果**：
- 預估修正的方向（持續超標/持續未達標）是分析師修正的先行指標，horizon 可到 10~40 天。
- 與 price momentum 相關但仍獨立：營收公告後的價格反應（event return）vs 公告前趨勢（drift）是兩個不同維度。
- edge 量級在台股實證上通常 >50bps（超標股在公告後 20 天的累積超額報酬）。

**風險與注意事項**：
- 需核實 `estimated_revenue` 的來源與更新時機 — 是月初預估、還是 rolling consensus？如果是後者，需確認 PIT 安全。
- `cumulative_revenue_achievement_pct` 是累計值，年初會重置，需注意跨年度斷點。

---

#### ★★☆ 法人持股比變化 vs 淨買賣的背離（現有、未用）

**資料位置**：chip 表同時有 `foreign_hold_ratio`（持股比）和 `foreign_net_chg`（淨買賣金額）。

**為何正交**：
- 現有 chip feature 用的是 `foreign_net_chg`（淨買賣金額），這是流量。
- `hold_ratio` 變化是存量變化。兩者在以下情境會背離：
  - **盤後鉅額交易**：持股比大增但淨買賣金額不大（鉅額交易不計入盤中買賣超）。
  - **除權息調整**：持股比因股本變動而變，但非真實買賣。
  - **被動基金調整**：持股比隨指數權重變，但非主動交易訊號。

**建議構造方式**：

```
# 1. 持股比變化（流量視角）
hold_chg_1m = foreign_hold_ratio - foreign_hold_ratio.shift(20)

# 2. 淨買賣累計（流量視角，現有）
net_cum_1m = foreign_cum_net  # 或 rolling 20D sum of foreign_net_chg

# 3. 背離訊號 = 存量變 − 流量變
# 正值：持股比上升但淨買賣沒有對應增加 → 鉅額交易/非市場性增持 → 正向
divergence = hold_chg_1m - net_cum_1m_normalized

# 4. 標準化（讓不同市值可比）
divergence_norm = divergence / foreign_hold_ratio.rolling(60).std()
```

**預期效果**：
- 背離訊號捕捉的是「非盤中交易的籌碼移動」，與現有盤中淨買賣訊號正交。
- 鉅額交易通常是機構間的股權移轉，有長期含義，horizon 可到 10~30 天。

**EV 較低的場景**：
- 小型股持股比變化雜訊大（基數低，少量交易就大幅變動），建議只在市值 > 某門檻的標的上使用。

---

#### ★★☆ 融券使用率/券資比動態（現有、未完整利用）

**資料位置**：`short_usage_ratio`、`short_to_margin_ratio`、`short_balance`、`margin_balance`（chip 表）。

**為何有價值**：
- 現有 chip feature 只用融資券的「變化量」（margin_inc/dec、short_inc/dec），但沒用「擁擠度」指標。
- 融券使用率 > 80% + 券資比 > 30% 是台股經典的空頭擁擠訊號 — 軋空候選。
- 融資使用率 > 90% 是多頭擁擠訊號 — 多殺多候選。

**建議構造方式**：

```
# 1. 融券使用率絕對值 + 變化
short_usage = short_usage_ratio                    # 原始值
short_usage_z = (short_usage - short_usage.rolling(252).mean()) / short_usage.rolling(252).std()

# 2. 券資比絕對值 + 變化
str = short_to_margin_ratio
str_z = (str - str.rolling(252).mean()) / str.rolling(252).std()

# 3. 軋空 composite score（二分或三分）
squeeze_score = (
    (short_usage > 0.7).astype(int) +
    (str > 0.3).astype(int) +
    (short_usage_z > 1.5).astype(int)
)  # 0~3 分

# 4. 融資維持率 proxy（若有融資金額與融資餘額）
# margin_maintenance = margin_amt / margin_balance（近似）
```

**預期效果**：
- 軋空訊號強但頻率低（可能一年只有幾十次機會），edge 量級大（>100bps）但通常持續時間短（3~10 天）。
- 多殺多訊號 weak-form，但可作為 exit signal（排除多頭過度擁擠的標的）。

**EV 較低的場景**：
- 非極端值的中間地帶（usage 30~60%）幾乎無預測力，**必須只取尾部**。
- 在目前老經濟股為主的宇宙中，高融券使用率的標的可能很少，需在新宇宙中評估覆蓋率。

---

#### ★★☆ 毛利率/淨利率趨勢（從現有營收/淨利資料推算）

**資料位置**：revenue 表有 `pretax_profit`、`net_profit`、`revenue`（月頻/累計）。

**為何正交**：
- 現有 revenue feature 是 top-line（營收成長）。bottom-line（利潤率）反映的是成本結構、定價能力、營運效率 — 不同機制。
- 營收成長 + 利潤率擴張 = 高品質成長（rare，市場溢價高）。
- 營收成長 + 利潤率萎縮 = 削價競爭（成長陷阱，應避開）。

**建議構造方式**（PIT 安全）：

```
# 1. 毛利率 proxy（無 COGS 明細，但可近似）
# gross_margin ≈ (revenue - estimated_cost) / revenue
# 若無成本資料，改用營利率：pretax_profit / revenue

op_margin = pretax_profit / revenue

# 2. 利潤率趨勢（trailing 4Q / 12M）
op_margin_4q_avg = op_margin.rolling(4).mean()
op_margin_change = op_margin_4q_avg - op_margin_4q_avg.shift(4)  # YoY 變化

# 3. 營收成長 vs 利潤率變化的二維分類
rev_up_margin_up   = (rev_yoy > 0) & (op_margin_change > 0)   # 高品質成長 → entry
rev_up_margin_down = (rev_yoy > 0) & (op_margin_change < 0)   # 成長陷阱 → exit/avoid
rev_down_margin_up = (rev_yoy < 0) & (op_margin_change > 0)   # 轉機 → 需更多證據
rev_down_margin_down = (rev_yoy < 0) & (op_margin_change < 0) # 衰退 → exit/avoid
```

**預期效果**：
- 利潤率趨勢比營收成長更 sticky（成本結構改變慢），horizon 可到 20~60 天。
- 「高品質成長」象限的股票在台股有持續超額報酬，且與動量/籌碼正交。

**限制**：
- 月頻資料，更新速度慢。適合 medium-frequency 策略（持倉數週），不適合短線。
- 部分公司的月營收公告與月損益公告時間差不同，需注意 pit_date 對齊。

---

#### ★☆☆ 當沖比極端值（現有、未用）

**資料位置**：`offset_volume`、`offset_ratio`（chip 表，日頻）。

**為何有中等價值**：
- 當沖比 > 40% 是極端投機指標，通常對應短期反轉（mean-reversion）。
- 當沖比 < 5% + 法人連續買超 = 籌碼穩定，有上漲潛力。

**建議構造方式**：

```
# 1. 當沖比 z-score（跨股票標準化）
offset_z = (offset_ratio - offset_ratio.rolling(60).mean()) / offset_ratio.rolling(60).std()

# 2. 極端當沖的短期反轉訊號
extreme_offset_short = offset_z > 2.0   # 極端投機 → 短期看跌（反轉）

# 3. 低當沖 + 法人買 → 籌碼安定
stable_chip = (offset_ratio < 0.05) & (foreign_net_chg > 0) & (investment_net_chg > 0)
```

**預期效果**：
- 極端當沖反轉訊號 edge 量級約 15~30bps，horizon 短（3~10 天）。
- 主要價值在於排除（filter out 當沖過熱標的），而非獨立的 entry signal。

**EV 較低的原因**：
- edge 量級不夠大，單獨使用不太可能穿過成本門檻。但作為 **filter/exit signal** 有價值。

---

#### ★☆☆ 董監質押比變動（現有、未用）

**資料位置**：`director_pledge_ratio`（chip 表，日頻）。

**為何有訊號**：
- 董監質押比上升 = 控制股東有資金需求（可能是私人公司擴張、也可能是個人財務壓力）。台灣市場對此有負面解讀。
- 質押比 > 50% + 持續上升 = 治理紅燈，長期 underperform。

**建議構造方式**：

```
# 1. 質押比變化（低頻、注意雜訊）
pledge_change_3m = director_pledge_ratio - director_pledge_ratio.shift(60)

# 2. 絕對值 + 變化的組合
pledge_risk = (director_pledge_ratio > 0.4) & (pledge_change_3m > 0.05)

# 3. 質押比下降（正面訊號，但罕見）
pledge_improve = (director_pledge_ratio > 0.3) & (pledge_change_3m < -0.05)
```

**預期效果**：
- edge 量級約 15~40bps，horizon 長（30~120 天）。
- 主要用途是 **blacklist/exit signal**，非 entry signal。
- 頻率極低（每年可能只有十幾家公司觸發），適合作為長持倉的排除條件。

**EV 較低的原因**：
- 訊號低頻、對整體策略貢獻有限。但「排除問題公司」對風險管理的價值可能超過直接 alpha 貢獻。

---

#### ★☆☆ 每股淨值成長（現有、未用）

**資料位置**：revenue 表中的每股淨值欄位（月頻）。

**建議構造方式**：

```
# 每股淨值 YoY 成長
bvps_yoy = bvps / bvps.shift(12) - 1

# 淨值成長 vs 股價成長的背離
bvps_growth_minus_price = bvps_yoy - return_rate.rolling(252).sum()
# 淨值在長但股價沒漲 → 價值累積未被市場認可
```

**預期效果**：
- edge 量級低（10~25bps），主要做為估值策略的輔助驗證。
- 與 PB 高度相關但非完全重疊（PB = price/BVPS，所以 PB 下降 + BVPS 上升 = 雙重確認低估）。

---

### 1.3 Q1 明確不建議的方向

| 方向 | 原因 |
|---|---|
| sector 橫斷面 rank/percentile 再細化 | 已證與現有訊號 Jaccard 0.70，邊際正交性極低 |
| 更多 price 動量變體（如加權動量、波動率加權） | 現有 11 個 price feature 已高度飽和，再細化只在同一維度內捲 |
| 三大法人各自 net_chg 更多滯後/平滑變體 | XGBoost/LGBM 已自動學習非線性組合，手工構造難有邊際增益 |
| 產業分類更細化（目前非 PIT） | 非 PIT 的產業分類本身就是洩漏風險；先修好 PIT 再考慮 |
| 技術指標（MACD/RSI/KD…） | 是 price 的非線性變換，與現有 price feature 資訊冗餘，模型自己學得到 |

---

## Q2：開始訓練前，建議補充哪些新資料？

### 2.1 優先序總覽

| 優先級 | 資料 | 攻擊的瓶頸 | PIT 風險 | 取得難度 | 預期效益 |
|---|---|---|---|---|---|
| ★★★ | **先修好宇宙** | 低 dispersion → 無 alpha 可挖 | 無 | 低（內部工程） | 可能比所有新資料都大 |
| ★★★ | 盤中/分點籌碼（Tick/日匯總） | edge 量級、正交性 | 低 | 中（需購買） | 非常高 |
| ★★★ | 借券費率與券源 | edge 量級（放空約束） | 低 | 中 | 高（特定標的） |
| ★★☆ | 股權分散表（集保週資料） | horizon 延展性、正交性 | 低 | 中低 | 高 |
| ★★☆ | 指數/類股 regime 分類 | edge 量級（條件化） | 低 | 低（自行計算） | 中高 |
| ★★☆ | 財報全表（非僅營收） | horizon 延展性、正交性 | 中高（公告滯後） | 中 | 中高 |
| ★★☆ | 除權息事件表 | edge 量級（事件驅動） | 低 | 低 | 中 |
| ★☆☆ | 選擇權 Put/Call 未平倉 | edge 量級（情緒） | 低 | 中 | 中低 |
| ★☆☆ | 宏觀/利率資料 | 條件化、regime | 中（發布滯後） | 低 | 中低 |
| ★☆☆ | 分析師盈餘預測/財測 | edge 量級 | 中（修正日期） | 高（Bloomberg/IBES） | 中高但取得難 |
| — | 新聞情緒/文字探勘 | — | — | 高 | 現階段 EV 低 |

### 2.2 各項詳細說明

#### ★★★【最優先】先修好宇宙：市值/流動性 PIT 排名 + 含下市股

**這不是新資料，但是在補任何新資料之前最該做的事。**

**為什麼比補資料更關鍵**：
- 目前的「代號前 300」宇宙有結構性 bias：排除台積電與整個電子/半導體鏈，留下的是低波動、低 dispersion 的老經濟股。**在這種宇宙中，任何 alpha model 的 edge 上限都被 universe dispersion 鎖死**。
- 台股橫斷面 alpha 的主要來源是：成長股 vs 價值股、科技 vs 傳產、大市值 vs 小市值的 spread。目前宇宙把前兩個維度幾乎砍掉。
- 加入台積電、聯發科、鴻海等電子權值股後，cross-sectional dispersion 可能增加 2~5 倍。

**具體規格建議**：
1. **排名基準**：rolling 60D 平均市值（或 20D 平均成交金額），每月/每季 rebalance。
2. **Point-in-time**：bar t 的宇宙成員判定只用 ≤t 的市值資料。
3. **含下市股**：3403 檔已備，不引入 survivorship bias。
4. **規模建議**：top 200~500 檔，視流動性覆蓋率決定。
5. **排除規則**：全額交割股 (`full_delivery`)、注意股 (`attention_stock`)、處置股 (`disposition_stock`) 可在 entry 端排除但保留在 universe 中作為 exit/avoid 標的。

**預期效益**：
- 難以量化，但保守估計 edge 量級可能從目前的 ~12bps 提升到 30~60bps（單純因為 universe dispersion 擴大）。
- 持倉 horizon 可能從 3~7 天延展到 10~30 天（大市值股交易成本更低、流動性更好）。
- **這一步沒做，後面補再多新資料都可能是浪費。**

---

#### ★★★ 盤中/分點籌碼資料（Tick 或日匯總）

**資料描述**：
- 台灣證交所/櫃買中心有逐筆交易資料，市場上也有券商分點買賣超日匯總。
- 分點資料可以識別：哪些券商在買、哪些在賣、是否有特定分點行為模式（如「地緣券商持續買進」、「外資券商轉向」等）。

**為何能攻擊「edge 量級 < 成本」瓶頸**：
- 現有三大法人資料是高度加總的（外資 = 所有外資券商總和）。分點資料可以拆解出「聰明錢」vs「雜訊錢」的差異。
- 例如：外資整體淨賣超，但某特定外資券商（如麥格理、高盛）持續買進 — 這比「外資買超」純度高得多。
- 實證上，分點籌碼集中度（top-N 買方券商集中度）比法人淨買賣總量有更強的預測力，edge 量級可達 50~150bps。

**建議使用方式**（取得後）：
```
# 1. 買方/賣方集中度
buy_concentration = top3_buy_volume / total_volume
sell_concentration = top3_sell_volume / total_volume

# 2. 聰明錢分點辨識（historical accuracy based）
smart_broker_net = filtered_brokers.net_buy  # 只用 historical hit rate 高的分點

# 3. 地緣券商行為（公司所在地券商 vs 外縣市券商）
local_broker_ratio = local_broker_net / total_net
```

**PIT 可得性**：
- 日匯總資料可在 T+1 日取得，PIT 安全。
- Tick 資料需注意 timestamp 對齊，但日頻模型下無問題。

**取得難度**：
- 中。台灣有數家資料供應商（TEJ、CMoney、精誠）提供分點日匯總。
- 若只取日匯總（非 tick），成本可控。

---

#### ★★★ 借券費率與券源資料

**資料描述**：
- 證交所每日公布借券餘額、借券費率、券源可供量。
- 借券費率反映放空成本與供需 — 費率飆升 = 券源稀缺 = 空頭擁擠。

**為何能攻擊瓶頸**：
- 這是最直接的「放空約束」量化指標。在台股，借券費率 > 5% 的標的通常有強烈的空頭擁擠，後續容易發生軋空。
- 與現有融券指標不同：融券是散戶放空，借券是機構放空（通常是外資避險/套利）。兩者行為邏輯不同。
- 借券費率變化比融券變化更敏感（機構反應快於散戶）。

**建議使用方式**：
```
# 1. 借券費率本身的 z-score
sbl_fee_z = (sbl_fee - sbl_fee.rolling(252).mean()) / sbl_fee.rolling(252).std()

# 2. 借券餘額變化（放空力量變化）
sbl_balance_change = sbl_balance / sbl_balance.shift(20) - 1

# 3. 券源可用率
sbl_availability = sbl_available / sbl_outstanding
# 可用率趨近 0 = 難以放空 = 軋空風險高
```

**PIT 風險**：低（每日公告，T+1 可用）。

**取得難度**：中（證交所公開資料，但需結構化整理）。

---

#### ★★☆ 股權分散表（集保結算所週資料）

**資料描述**：
- TDCC 每週公布各股票的股權分散表：持股分級（1~999 股、1~5 張、5~10 張…1000 張以上）的人數與持股比例。
- 可以精確追蹤「大戶增加、散戶減少」或相反的籌碼移動。

**為何能攻擊瓶頸**：
- 這是**最正交於 price+chip 的維度之一**。股權分散變化捕捉的是「誰在買/賣」的存量結構變化，而非 price 動量或法人流量。
- 「大戶持股比例上升 + 散戶持股比例下降」是台股最經典的長線多頭訊號之一，horizon 可達 30~90 天。
- edge 量級在文獻與實證中可達 50~200bps（長 horizon 下）。

**建議使用方式**：
```
# 1. 大戶持股比（>1000 張）變化
whale_hold_chg = whale_hold_pct - whale_hold_pct.shift(4)  # 4 週變化

# 2. 散戶持股比（<50 張）變化
retail_hold_chg = retail_hold_pct - retail_hold_pct.shift(4)

# 3. 籌碼集中度分數
concentration_score = whale_hold_chg - retail_hold_chg
# 正值 = 籌碼由散戶流向大戶 = 正面

# 4. 大戶人數 vs 持股比的背離
# 人數增加但持股比下降 = 大戶之間在分散 = 負面
# 人數減少但持股比上升 = 籌碼向少數大戶集中 = 正面
```

**PIT 風險**：低（每週公布，T+2~3 天可用）。

**取得難度**：中低。集保資料可透過 TEJ、CMoney 或直接從集保購買。價格通常合理。

---

#### ★★☆ 指數/類股 regime 分類（可自行計算）

**資料描述**：
- 不一定要購買新資料，可以用現有 price 資料自行計算市場 regime。
- Regime = 將市場狀態分類為：牛市/熊市/盤整/高波動/低波動等。

**為何能攻擊瓶頸**：
- 這是「條件化」而非「新 alpha」。不同 regime 下，同一個 feature 的 edge 量級可能差 3~10 倍。
- 例如：動量因子在牛市有效、在熊市反轉；價值因子在盤整市有效、在趨勢市失效。
- 若能辨識當前 regime 並據此調整模型權重/閾值，可以在不增加新 alpha 維度的情況下提升淨 edge。

**建議構造方式**（純從現有 price 計算，PIT 安全）：
```
# 1. 加權指數 regime
idx_ret_20d = market_index.close.pct_change(20)
idx_vol_20d = market_index.close.pct_change().rolling(20).std()
idx_drawdown = market_index.close / market_index.close.rolling(252).max() - 1

regime_bull    = (idx_ret_20d > 0.03) & (idx_vol_20d < idx_vol_20d.rolling(252).median())
regime_bear    = (idx_drawdown < -0.15)
regime_sideways = (abs(idx_ret_20d) < 0.03) & (idx_vol_20d < idx_vol_20d.rolling(252).median())
regime_volatile = (idx_vol_20d > idx_vol_20d.rolling(252).quantile(0.8))

# 2. 類股輪動強度
sector_dispersion = sector_returns.std(axis=1)  # 各類股報酬離散度
# 高 dispersion = 類股輪動明顯 = 橫斷面 alpha 機會大
# 低 dispersion = 全市場同漲同跌 = 橫斷面 alpha 機會小
```

**預期效益**：
- 本身不產出新 alpha，但能讓現有 alpha 在對的環境中被放大、在錯的環境中被抑制。
- 在目前的經濟瓶頸下，把勝率從 51% 提升到 53% 的價值遠不如把正確時機的 edge 從 30bps 提升到 80bps。

**PIT 風險**：無（自行計算，全部用 ≤t 資料）。

**取得難度**：低（零成本，純計算）。

---

#### ★★☆ 財報全表（資產負債表、現金流量表）

**資料描述**：
- 目前 revenue 表只有損益表的上半部（營收、淨利、EPS、每股淨值）。缺少：資產負債表（負債比、應收/應付週轉、存貨）、現金流量表（自由現金流、營運現金流）。

**為何能攻擊瓶頸**：
- 財報品質因子（應計項目、資產週轉、現金流穩定性）的預測 horizon 是 60~250 天，遠長於目前的 price/chip 訊號。
- 應計項目異常（高應收成長 + 低現金流）是經典的空頭訊號，在台股同樣有效。
- 這些因子與 price/chip 完全正交（基於會計數字而非市場交易）。

**建議優先取得的欄位**：
```
負債比 (debt_ratio)
應收帳款週轉率 (receivables_turnover)
存貨週轉率 (inventory_turnover)
自由現金流 (free_cash_flow)
營運現金流 / 淨利比 (cash_flow_to_net_income)
總資產週轉率 (asset_turnover)
ROE / ROA
```

**PIT 可得性風險**：
- **這是最大的顧慮**。財報公告有顯著滯後（Q1 財報在 5/15 前公告、Q2 在 8/14 前、Q3 在 11/14 前、年報在次年 3/31 前）。
- 必須嚴格使用「公告日」而非「財報截止日」作為 pit_date，否則會有 look-ahead bias。
- 若資料供應商只給財報截止日而無公告日，則需要自行收集公告日或使用最保守的滯後（如 Q1 資料在 6/1 才使用）。

**取得難度**：中。TEJ、CMoney 皆有完整財報資料庫，但需確認 pit_date（公告日）的可用性。

---

#### ★★☆ 除權息事件表

**資料描述**：
- 除權息日期、現金股利金額、股票股利金額、殖利率、融券回補日等。

**為何有價值**：
- 除權息前後有明確的事件效應：除息前買盤（稅務規劃）、除息後填息/貼息走勢。
- 這些效應的 edge 量級可達 50~150bps，且時間窗口明確（除息前 5~10 天、除息後 10~30 天）。
- 作為硬性事件日曆，與任何 alpha model 正交，可作為 timming overlay。

**建議使用方式**：
```
# 1. 距離除息日天數
days_to_ex_div = (ex_div_date - current_date).days

# 2. 除息前效應（預扣稅買盤）
pre_div_window = (days_to_ex_div > 0) & (days_to_ex_div <= 10)

# 3. 除息後填息機率估計（based on historical）
# 高殖利率 + 過去填息率高 → 除息後買進持有至填息
```

**PIT 風險**：低（除息日通常提前 1~2 個月公告）。

**取得難度**：低（證交所公開資料，或 TEJ/CMoney 標準欄位）。

---

#### ★☆☆ 選擇權 Put/Call 未平倉與比率

**資料描述**：
- 臺指選擇權（TXO）每日未平倉量、Put/Call 比率、最大未平倉履約價等。

**為何 edge 量級有限**：
- TXO 是全市場情緒指標，無法對應到個股。個股選擇權在台股流動性極低。
- Put/Call 比率對指數方向有一定預測力，但從全市場情緒轉換到個股橫斷面 alpha 的傳導鏈太長、雜訊太多。
- 主要用途是作為 regime filter（極端恐懼/貪婪時調整部位），而非獨立 alpha 來源。

**PIT 風險**：低（日頻，盤後公布）。

**取得難度**：中（期交所公開資料，需整理）。

---

#### ★☆☆ 宏觀/利率資料

**資料描述**：
- 台灣政策利率、美國聯邦基金利率、台美利差、新台幣匯率、外資匯入/匯出等。

**為何優先序低**：
- 宏觀變數對全市場方向有解釋力，但對個股橫斷面 alpha（本專案的目標）的邊際貢獻極小。
- 所有股票同時受到同一宏觀衝擊 → 在 cross-section 中會被抵消（long-short 組合中自然對沖）。
- 唯一可能用途：辨識「外資大舉匯出」等 regime 事件以避免在不利環境中交易，但現有 price/chip 已經能捕捉這些 regime。

---

#### ★☆☆ 分析師盈餘預測/財測

**資料描述**：
- Bloomberg、IBES、或本土券商的分析師 EPS 預測、目標價、推薦評等。

**為何優先序低（取得難度過高）**：
- 分析師預測修正（earnings revision）是學術上最強的橫斷面 alpha 因子之一，edge 量級可達 100~300bps。
- 但在台股，這類資料極難取得：IBES 覆蓋率低（僅大型股）、Bloomberg 終端機成本極高、本土券商預測無標準化資料庫。
- **如果將來能取得，優先序應排到最前面**；但在現有資源約束下，先跳過。

**替代方案**：
- 營收預估達成率（Q1 ★★★）是分析師預測的先行指標，已在現有資料中，可部分替代。

---

#### 明確不建議（現階段）

| 方向 | 原因 |
|---|---|
| 新聞情緒/文字探勘 | 中文財經新聞 NLP 雜訊極高；PIT 難以保證（新聞發布 vs 爬取時間差）；邊際 edge 在現有瓶頸下 EV 極低 |
| 另類資料（衛星圖、信用卡消費...） | 台股覆蓋率太低、取得成本太高、PIT 驗證困難。現階段遠不成熟 |
| 國際市場關聯（ADR、ETF flow...） | 僅對少數有美股 ADR 的台股有效（台積電、聯電等），覆蓋率低 |
| 更多技術指標 | 與現有 price feature 完全冗餘 |

---

## 3. 綜合行動建議（按優先序）

### 第一優先：地基工程（在補任何新 feature/資料之前）

| # | 行動 | 預期效益 | 工期估計 |
|---|---|---|---|
| 1 | **修復宇宙**：改為 rolling 60D 市值排名 top 300~500，PIT，含下市股 | edge 量級 2~5× 提升（最關鍵） | 1~2 週 |
| 2 | **拉長 horizon**：將預測目標從現有（推測 ~3-7D）改為 10D/20D/40D 多 horizon 並行 | 降低換手、扣成本後存活率提升 | 1 週（參數調整） |
| 3 | **加入 regime filter**：用加權指數/類股資料計算市場 regime（見 Q2 ★★☆） | 條件化現有 alpha，在對的環境放大 | 3~5 天 |

> **若只做一件事，做 #1。** 目前的宇宙 bias 可能是 edge 量級不足的最大單一原因。

### 第二優先：現有資料中挖出正交維度（Q1）

| # | Feature | 攻擊目標 | 工期估計 |
|---|---|---|---|
| 4 | PE/PB/PSR/殖利率 cross-sectional rank | 正交性、長 horizon | 2~3 天 |
| 5 | 營收預估達成率變化與連續性 | edge 量級、中長 horizon | 2~3 天 |
| 6 | 毛利率/淨利率趨勢 + 營收成長二維分類 | 正交性、長 horizon | 2~3 天 |
| 7 | 法人持股比變化 vs 淨買賣背離 | 正交性 | 1~2 天 |
| 8 | 融券使用率/券資比 extreme 訊號 | 特定情境 edge 量級 | 1~2 天 |

> #4~6 建議優先一次做完（共用 revenue 表中欄位，工程上可並行）。

### 第三優先：補充新資料（Q2）

| # | 新資料 | 攻擊目標 | 取得難度/時間 |
|---|---|---|---|
| 9 | 分點籌碼日匯總（券商分點買賣超） | edge 量級、正交性 | 中 / 需評估採購 |
| 10 | 股權分散表（集保週資料） | 長 horizon、正交性 | 中低 / 1~2 週 |
| 11 | 借券費率與券源 | 放空約束 edge | 中 / 1~2 週 |
| 12 | 財報全表（資產負債表、現金流量表）+ PIT 公告日 | 長 horizon、正交性 | 中 / 2~4 週 |
| 13 | 除權息事件表 | 事件 edge | 低 / 3~5 天 |

### 建議的執行節奏

```
Phase 1（第 1-3 週）：地基
├── 修復宇宙（PIT 市值排名）
├── 多 horizon 預測目標
└── Regime filter（自行計算）

Phase 2（第 3-5 週）：現有資料挖礦
├── 估值維度（PE/PB/PSR/殖利率）
├── 營收預估達成率
├── 利潤率趨勢
└── 籌碼進階（背離、極端值）

Phase 3（第 5 週起，視採購進度）：新資料
├── 股權分散表（優先取得，低成本高效益）
├── 借券資料
├── 分點籌碼（如預算允許）
└── 財報全表 + 除權息事件表

Phase 1 完成後就應該重跑 baseline，確認 edge 量級是否已顯著改善。
若 Phase 1+2 後 edge 仍 < 成本，則 Phase 3 的分點籌碼是下一個最有希望的突破口。
```

---

## 4. 關鍵提醒

1. **不要用 in-sample edge 量級來預估 out-of-sample**。現有 holdout p=0.0001 證明的是「訊號非隨機」，不是「edge 夠大」。Phase 1~3 每階段完成後，必須用 **holdout 期的淨 edge（扣 0.5% 後）** 作為唯一 go/no-go 指標。

2. **Feature 正交性比數量重要**。現有 18 個 feature 中，price 類彼此高度相關（Jaccard 0.7+）、chip 類也內部相關。新增 10 個高度相關的 feature 不如新增 3 個真正正交的 feature。建議用 holdout 期的 pairwise Jaccard（或 mutual information）來監控 feature 冗餘。

3. **月頻資料的 PIT 對齊是最大陷阱**。營收/財報的 pit_date 必須嚴格 as-of：bar t 的 feature 只能用 pit_date ≤ t 的資料。若某公司 6/10 公告 5 月營收，則 6/9 的 bar 不能看到這筆 5 月營收。這個 bug 在實務上極常見且會造成嚴重的 look-ahead bias（灌水 edge 量級 30~100bps）。

4. **horizon 是隱藏的槓桿**。把持倉週期從 5 天拉到 20 天，等於把 0.5% 成本攤到 4 倍的持有期上。即使毛 edge 不變，淨 edge 的統計顯著性也會大幅提升。Phase 1 的「多 horizon」實驗可能比任何新 feature 都更能改善經濟可交易性。

5. **如果 Phase 1+2 做完後 edge 仍 < 成本**：這不是失敗，而是告訴你「台股日頻橫斷面 alpha（扣成本後）可能不存在或極度微弱」。此時應考慮策略轉向：改為週頻/月頻、改為事件驅動（財報公告前後）、或改為全市場 timing 而非橫斷面選股。這些都是 valid 的研究結論，不該被「一定要做出可以交易的 model」的 bias 扭曲。

---

> 以上建議緊扣專案 hard constraints（生成/裁決分離、PIT 因果安全、0.5% 成本 gate），並以「經濟可交易性」為唯一成功判準。每個建議都可在現有 stack（Python/pandas/XGBoost-LGBM/invest_lab 裁判）上直接實作。
