# invest_ml 執行計畫（2026-08）：地基重灌 + 經濟軸重測（C 世代）

> 狀態：**計畫草案，待使用者確認 a-priori 決策後才動手**。
> 前情：B 系列（B1 RL / B2 監督式廣度 / B3 營收動能）七變體全部收束——見
> [README.md](README.md)「B 系列階段結論」與 [next-steps-2026-08.md](next-steps-2026-08.md)。
> 輸入來源：使用者的分群提議 + 主 agent 的地基/horizon/成本分析 + deepseek 的 feature/資料建議
> （[deepseek-feature-data-advice.md](deepseek-feature-data-advice.md)）。

---

## 0. 為什麼要重灌，而不是繼續調模型

B 系列的鐵證：**每條訊號都有真實統計技巧（holdout p=0.0001）且與 finalist 正交，卻都卡在
「扣 0.5% 成本後不可交易」（毛 edge ~12bps < 成本）。** 這是**經濟量級**問題，不是準確率問題。
主 agent 與 deepseek **獨立收斂**到同一結論：瓶頸來自兩處，都不是「換模型 / 加特徵 / 調參」能解的：

1. **宇宙錯配**：現行 `sorted(price∩chip)[:300]` = 代號 1101~2248，231/300 是傳統老經濟股，
   **完全排除 2330 台積電與整個電子/半導體/科技** → 低 dispersion 宇宙先天鎖死橫斷面 alpha 上限。
2. **horizon 太短 + 高換手**：固定成本攤不掉。

**本計畫 = 修好地基（宇宙 / horizon / 成本尺）後，在對的地基上重測**，而非在錯地基上繼續優化。

**成功判準只有一個**：holdout 段、扣成本後的 `net@0.5% > 0` 且 matched-N p 顯著。準確率、in-sample edge 一律不算數。

---

## 1. 核心原則（貫穿全計畫）

- **生成/裁決分離、生死線**：只產 mask；報酬/null/p/FDR 歸 invest_lab。train/select 與 holdout 時間切開＋embargo。
- **經濟 gate 是唯一真判準**：`net@0.5% = observed − 0.005` 為獨立經濟 gate（在 matched-N p 中相消）。
- **正交性 > 數量**：新特徵要證明與現有 18 特徵去相關（pairwise Jaccard / 報酬序列相關），否則不加。
- **PIT 因果安全**：所有特徵 bar t 只用 ≤t 資訊；月頻/財報用 pit_date as-of + shift(1)。
- **失敗是有效結論**：若地基修好後仍 <成本，正式結論＝「台股日頻橫斷面 alpha 扣成本後不存在/極弱」，
  轉週月頻 / 事件驅動 / 全市場 timing，或加固既有 finalist。**不得為「一定要做出可交易模型」而扭曲判斷。**

---

## 2. ⚠️ a-priori 凍結決策（**看任何 holdout 之前必須先定案**——這是分群不淪為 p-hacking 的解藥）

> 使用者的分群提議（科技/傳產/大型/中型/高波動分開看哪個有效）**方向對**，但「分 N 群各看 holdout、挑最好」
> ＝多重測試。以下規則把它變成合法科學：**分群只在 select 診斷，holdout 前凍結單一假設。**

### 2.1 宇宙定義（凍結）
- **排名基準**：rolling 60 交易日平均市值（主）；流動性覆蓋不足時併看 20 日平均成交金額。
- **point-in-time**：bar t 的成員資格只用 ≤t 的市值資料（每月第一個交易日 rebalance，成員名單當期凍結）。
- **含下市股**：用完整 3403 檔池，退市後 price=NaN 由 tradability 自然擋掉 → 無存活者偏誤。
- **規模**：top 300（與舊宇宙同 N 便於對照）；另備 top 500 敏感度。**排除 ETF（00 開頭）**。
- **entry 排除、universe 保留**：全額交割/處置/漲跌停鎖死在 entry 端排除，但保留於 universe 供 null pool。
- **驗收**：新宇宙的產業分布**不再老經濟獨大**（電子/半導體佔比需顯著上升）、含 2330 等權值股、
  下市股比例合理。這份名單產生後**先存成 artifact 凍結**，後續所有實驗共用同一份。

### 2.2 分群軸（凍結；僅用於 select 診斷）
- 市值三分位（大/中/小）、波動度三分位（高/中/低）、產業二分（電子 vs 非電子）。
- **用途限定**：只在 **select 段**做「edge 住在哪群」的診斷，**不在 holdout 上掃群**。

### 2.3 模型架構決策（凍結）
- **優先「一個全宇宙模型 + 分群特徵（市值/波動/產業當輸入）」**，而非 N 個分開模型——
  讓模型自學條件式行為、不碎片化資料、不誘發多重測試；pooled 裁決＝單一假設。
- 分群「分開訓練」僅作為診斷對照，不作為 booked finalist 的形式（除非 2.4 a-priori 指定單一群）。

### 2.4 holdout 預算與試模計數（凍結）
- **每個 Phase 至多消耗約定次數的 holdout look**（建議 Phase 1 baseline 重驗 1 次；Phase 2 完成後主 finalist 1 次；
  short 若續作另計）。**每次 look 都記入試模計數**，booked 的進對應 online-FDR family。
- **finalist 選擇規則（a-priori）**：在 **select** 上以 `net@0.5%` 為主排序，需同時滿足 `p<0.05` 且 `n≥~1000`；
  取**單一**最佳配置凍結 artifact，才看 holdout。若診斷指向某單一群，需在 look 前**明文指定**該群為假設。
- **FDR family 歸屬**：long → `ext::tw_long_tb::2022-2023`（與既有 finalist 共花 alpha、merged-BH）；
  short → 新 `ext::tw_short_tb::2022-2023`。**不得靠「多開 family」偷渡多重測試**——跨 family 仍記總試模數。

---

## 3. Phase 1：地基（最優先；修好前不補任何新 feature/資料）

| # | 工作 | 規格 | 驗收 / go |
|---|------|------|-----------|
| 1.1 | **重建宇宙** | 見 §2.1，產出凍結名單 artifact + 產業分布報告 | 電子佔比顯著升、含權值股、下市股在池 |
| 1.2 | **成本尺校準** | 保留 `net@0.5%` 為 canonical gate；另加**流動性/持有期敏感度**檢視（低流動性標的成本上修、長 horizon 攤平） | 產出「各變體在新宇宙 + 敏感度下的真實 net」對照 |
| 1.3 | **多 horizon 軸** | 目標/裁決 horizon 併行測 **10bar / 20bar / 40bar**（gap-safe bar-count），寬 barrier 版本 | 找出 net/顯著性最佳 horizon 帶 |
| 1.4 | **regime filter（自算、免費）** | 用加權指數 20D 報酬/波動/回撤 + 類股 dispersion，PIT | 作為條件變數備用，不單獨 book |
| 1.5 | **在新宇宙重跑 baseline** | 既有 price+chip finalist + B3 accel，於新宇宙 + 多 horizon，**select dry** | **關鍵 go/no-go**：新宇宙是否把 edge 量級推上去 |

> **若只做一件事＝ 1.1。** deepseek 與主 agent 一致認為宇宙偏差可能是 edge 不足的最大單一主因，
> 保守估計修好後 edge 量級可能 2~5×（**待驗，非承諾**）。
> **Phase 1 完成即重跑 baseline**；若新宇宙 + 長 horizon 已讓某 finalist 在 select `net@0.5% ≥ ~+0.30%`
> 且 p<0.05，才進入「凍結 → 單次 holdout」；否則進 Phase 2。

---

## 4. Phase 2：現有資料挖礦（新特徵；每條先過正交性 + PIT 檢查）

deepseek Q1 排序，主 agent 補 PIT 驗證：

| 優先 | 特徵 | 構造要點 | PIT 驗證（**用前必查**） |
|------|------|----------|--------------------------|
| ★★★ | 估值 PE/PB/PSR/殖利率（橫斷面 rank + 3M 變化 + 殖利率穩定度） | `pe_tej`/`pb_tej`/`psr_tej`/`dividend_yield_tse` 橫斷面百分位 | **比率分母（EPS/淨值）須來自公告後財報**；確認資料商日頻 PE/PB 已用 announcement-lagged 數字，否則 look-ahead |
| ★★★ | 營收預估達成率與修正 | `estimated_revenue` / `cumulative_revenue_achievement_pct` 的水位、MoM 變化、連續超標/未達 | **先勘查 `estimated_revenue` 是什麼、何時設定**（公司自結?consensus?月初?）；非 PIT-safe 則棄用 |
| ★★☆ | 法人持股比變化 vs 淨買賣背離 | `foreign_hold_ratio` Δ − `foreign_cum_net`（存量 vs 流量），標準化 | 持股比與淨買賣同為 T+1，時序對齊即可 |
| ★★☆ | 融券使用率/券資比極端值 | `short_usage_ratio`/`short_to_margin_ratio` 的 z-score，**只取尾部** | 日頻，直接可用；新宇宙需查覆蓋率 |
| ★★☆ | 毛利/淨利率趨勢 | `pretax_profit/revenue` 的 trailing-4/YoY 變化 + 營收成長二維象限 | 月損益與月營收公告時點可能不同，pit 分開對齊 |
| ★☆☆ | 當沖比極端、董監質押、每股淨值 | 多作 filter/exit，非獨立 entry | 日頻/月頻分別對齊 |
| ❌ | sector 再細化、技術指標、更多動量/法人滯後變體 | 已證冗餘 | — |

- **每條新特徵的 gate**：在 select 上，加入後 (i) `net@0.5%` 實質變好 **且** (ii) 與現有訊號去相關（Jaccard/報酬相關）
  才保留；否則丟棄（避免重演 XGB/sector 的換皮）。
- 架構：延用「一個全宇宙模型 + 分群特徵」，估值/達成率/利潤率為長 horizon → 對齊 Phase 1 的長 horizon 帶。

---

## 5. Phase 3：補充新資料（採購 gated；Phase 1+2 未過門檻才動）

deepseek Q2 排序：

| 優先 | 資料 | 攻擊點 | 取得/PIT |
|------|------|--------|----------|
| ★★★ | 分點籌碼（券商買賣超日匯總） | 拆聰明錢 vs 雜訊，edge 50~150bps（待驗） | 中，需採購（TEJ/CMoney/精誠）；T+1 PIT 安全 |
| ★★★ | 借券費率/券源可用量 | 直接量化放空約束（機構空、軋空） | 中，證交所公開需整理；T+1 安全 |
| ★★☆ | 股權分散表（集保週：大戶 vs 散戶） | 最正交、長 horizon 50~200bps（待驗） | 中低；週資料 T+2~3 |
| ★★☆ | 財報全表（資產負債/現金流） | 長 horizon、正交（應計/現金流品質） | 中；**公告日 pit 是最大坑**，須用公告日非結算日 |
| ★☆☆ | 除權息事件表 / 選擇權 P/C / 宏觀 / 分析師財測 | 事件/情緒/regime | 低~高；分析師財測台股難取得 |
| ❌ | 新聞 NLP / 另類資料（衛星/信用卡） | 現階段 EV 低、PIT 難保 | — |

- **採購決策屬使用者預算範疇**；本計畫只排序與說明 EV，不自行採購。

---

## 6. 各 Phase go/no-go 與收束判準

```
Phase 1（地基）
  └─ 新宇宙 + 長 horizon 重跑 baseline（select dry）
       ├─ 某 finalist select net@0.5% ≥ +0.30% 且 p<0.05 且 n≥~1000
       │     → 凍結 → 單次 holdout（依 §2.4 記帳）→ 過則 book、不過則記負面
       └─ 否則 → Phase 2

Phase 2（現有資料挖礦）
  └─ 逐特徵過「net 變好 + 去相關」雙 gate，組出新 finalist（select dry）
       ├─ 達門檻 → 凍結 → 單次 holdout → book/負面
       └─ 否則 → Phase 3（若預算允許採購）

Phase 3（新資料）
  └─ 同上雙 gate + 單次 holdout

收束（若 Phase 1+2（±3）後仍無 standalone 可交易 edge）：
  → 正式結論「台股日頻橫斷面 alpha 扣成本後不存在/極弱」
  → 轉向：週/月頻、事件驅動（財報/除息前後）、全市場 timing，或加固既有 finalist
     （walk-forward 穩健性、容量、paper trading）。此為 valid 研究結論，非失敗。
```

---

## 7. 檔案 / 程式對應（實作時）

- 宇宙重建：`invest_ml/feature/panel.py`（新增市值/流動性 PIT 排名的 `build_universe`）＋凍結名單 artifact。
- 成本敏感度：`invest_ml/train/cost.py`（既有 `TwCostModel` 擴充流動性/持有期敏感度視圖）。
- 多 horizon：既有 `make_labels` + adjudicate 的 `horizon=` 已支援 bar-count（`Nbar`）。
- 新特徵：`invest_ml/feature/enriched.py`（估值/達成率/利潤率/籌碼背離的 named panel wrappers）。
- regime：`invest_ml/feature/`（新 regime 模組，自算，PIT）。
- 裁決/歸屬：既有 `invest_ml/adjudicate`（run_pooled / adjudicate_masks_pooled）＋ online-FDR family 帳本。

---

## 8. 待使用者確認的 a-priori 決策（動手前）

1. 宇宙規模 top **300 vs 500**、rebalance 頻率（月/季）。
2. 分群軸是否就用「市值×波動×電子/非電子」，或要調整。
3. holdout 預算：本階段最多花幾次 look。
4. 是否採「一個全宇宙模型 + 分群特徵」（主 agent 建議）而非分開訓 N 個。
5. Phase 3 是否要採購新資料、預算上限（決定 Phase 3 是否納入本輪）。
6. 兩個 ★★★ 特徵（估值、營收預估達成率）的 PIT 勘查：確認可先做勘查、勘查不過就棄用。

> 確認後即以 **Phase 1.1 重建宇宙** 開工。
