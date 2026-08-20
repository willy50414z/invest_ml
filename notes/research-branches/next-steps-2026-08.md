# B 系列綜合總結 × 下一步批判性排序（2026-08）

> 本檔為**分析/策略綜述**，不含任何新實驗、不改程式、不 book。數字全部引用各支線
> `results.md` 實測值。撰寫時間：2026-08-01（B 系列七變體跑完之後）。
> 唯一 booked 的正式 verdict 仍是 T-series 監督式 finalist `lgbm_pc_modreg_v3`
> （family `ext::tw_long_tb::2022-2023`，pooled matched-N p=0.00010, n=2209，
> holdout net@0.5% ≈ +0.26%）。B1/B2/B3 **全部未 book**。

---

## A. 綜合總結

### A.1 全變體對齊表

四關依序：**技巧（matched-N p）→ 正交（與已 book finalist 是否非巢狀）→
經濟（net@0.5% > 0，含安全邊際）→ 是否 book**。net@0.5% = observed − 0.005（獨立經濟 gate，不進 p 值）。

| 支線 / 變體 | 段 | n | observed | null | net@0.5% | PF | p | 技巧 | 正交 | 經濟 | book | 卡在哪一關 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **T finalist** `lgbm_pc_modreg_v3`（對照組，唯一 booked） | holdout | 2209 | — | — | **≈+0.26%** | — | 0.00010 | ✅ | —(本體) | ✅ | ✅ | （已通過，基準） |
| **B1** RL v0（MaskablePPO） | holdout | 3759 | +0.62% | — | **+0.12%** | 1.46 | 0.00030(dry) | ✅ | ✅ 擇時正交 | ⚠️ 正但極薄 | ❌ | 經濟：edge 真實但比 finalist 薄一半 |
| B1 RL v1（加成本/ent） | holdout | 4519 | +0.55% | — | +0.05% | 1.39 | 0.00020(dry) | ✅ | ✅ | ❌ 更薄 | ❌ | 加成本反而 churn、倒退 |
| B1 v0 + conviction-gate q70-90 | select | 494-952 | — | — | +0.19~0.25% | ~1.44 | — | — | — | ❌ | RL 擇時與 LGBM 把握度正交、交集反薄 |
| **B2(a)** short `short_pc_v0` | select | 2266 | **−0.251%** | −0.600% | **−0.751%** | 0.88 | **0.0001**(dry) | ✅ 真實 | ✅ 下行機制 | ❌ 慘敗 | ❌ | **經濟（regime）**：多頭年做空絕對虧損 |
| B2(c) XGBoost `xgb_pc_v0` | select | 2477 | +1.13% | — | +0.63% | 1.71 | 1e-4(dry) | 弱 | ❌ Jaccard 0.731 | <finalist(+0.68%) | ❌ | **正交**：換學習器、近重複 |
| B2(b) sector `sector_redo_v0` | select | 2499 | +1.11% | — | +0.61% | 1.69 | 4e-4(dry) | 弱 | ❌ Jaccard 0.696 | <finalist(+0.68%) | ❌ | **正交**：chip 已吃掉同業橫斷面 |
| **B3** v0 rev_yoy（最佳 K=5） | select | 1095 | +0.83% | — | +0.33% | 1.47 | 0.267 | ❌ | — | — | ❌ | **技巧**：只搭多頭 beta、打不贏 null |
| **B3** M3 accel K=100 | select | 21,900 | +0.89% | — | +0.39% | 1.55 | **0.0001** | ✅ | ✅ 基本面 | select ✅ | ❌ | （進 holdout） |
| **B3** M3 accel K=100 | **holdout** | **36,300** | **+0.533%** | +0.410% | **+0.033%** | 1.47 | **0.0001** | ✅ OOS 存活 | ✅ 基本面 | ⚠️ 極薄(3.3bps) | ❌ | **經濟**：毛 edge ≈12bps < 成本；高換手、樂觀上界 |
| B3 M4 hybrid（accel∩finalist）K=50 | select | 538 | — | — | +0.745% | 1.80 | 0.0088 | — | ❌ 巢狀於 finalist | 僅+0.06pp | ❌ | **正交**：finalist 的低換手精修、非新 alpha |

（B3 accel/hybrid/sector_rel 其餘 K、B3 sector_rel 全 K 皆未顯著，見 b3 results.md 完整流水帳。）

### A.2 貫穿全系列的核心型態

**「統計技巧 + 正交性成立，但扣 flat 0.5% 成本後不可交易。」**
data-driven 路徑確實挖出了**真訊號**——B3 revenue accel（holdout p=0.0001、OOS 存活）與
B2(a) short（select p=0.0001）的**淨技巧**都在 matched-N（已把大盤 beta 放進 null）下顯著，
且與既有 price+chip finalist 機制正交。但**「有 alpha」≠「扣成本後可交易」**：

- **經濟關卡的三種死法**（占多數）：
  - B3 accel：毛 edge 真實但**廣而極薄**（holdout observed−null ≈ 12bps），
    靠 n=36,300 撐起 p 值；扣 0.5% 後 net 僅 +0.033%，且高換手（每日 top-100 × 5bar）
    使 flat 0.5% 反而**低估**真實成本 → net 是樂觀上界，實盤可能為負。
  - B2(a) short：淨技巧真實（−0.25% vs null −0.60%），但 select 2021 大多頭下**做空任何東西都虧**，
    net −0.75%；且平盤下限制與借券成本**無法從日資料 gate**，實盤更差（樂觀下界）。
  - B1 RL：net **正**（+0.12%）但只有 finalist（+0.26%）的一半，加厚手段（調參、conviction-gate）全失敗。
- **正交關卡的兩種死法**：B2(c) XGBoost（Jaccard 0.731）與 B2(b) sector（Jaccard 0.696）都是
  finalist 的近重複；B3 M4 hybrid 是 finalist 的子集（巢狀），+0.06pp 在雜訊內。
- **技巧關卡**：B3 v0 rev_yoy 純粹只搭多頭 beta，連 p 都過不了。

**一句話**：唯一乾淨越過全部四關、可交易且已 book 的仍只有監督式 price+chip finalist 一條。
B 系列的價值是**確立了兩條真實但目前不可交易的正交訊號（accel、short）**，以及
**排除了兩條假正交方向（XGB、sector）**——是有價值的負面/科學結果，不是失敗。

---

## B. 下一步方向批判性討論

每個方向給：**假設 / 為何可能有效 / 成本與風險 / 是否需新 holdout look 或 FDR alpha / EV 排序**。

### B.1 降換手（攻擊 accel/short「高換手 × 薄 edge」）

**假設**：net 太薄的根因是「每筆毛 edge < 固定 0.5% 來回成本」。net@0.5% = 每筆 observed − 0.5%，
是**逐筆**扣的——所以真正的槓桿不是「少交易幾次」，而是**讓每筆抓到更大的移動去攤掉固定 0.5%**。

具體手段與批判：

| 手段 | 機制 | 批判 |
|---|---|---|
| **更長 horizon / exit-managed（TP/SL）** | 每筆持有更久 → per-trade 毛報酬變大 → 固定 0.5% 攤在更大移動上 | **最可能把 net 推過 0 的一項**：直接放大分子、不像縮 K 那樣以 n 為代價。accel 現為 5bar，改 21D 或 TP/SL 有機會把 12bps 毛 edge 放大到 >50bps。代價：改 horizon = 新 target = 需新 select + 新 holdout look。 |
| **更小 K** | 更選擇性 → per-trade edge 變厚 | 已試：accel K=5 net +0.13~0.27% 確實比 K=100 厚，**但失去顯著性**（n 太小）。厚度與統計檢定力**直接對衝**，單靠縮 K 走不通。 |
| **月頻 rebalance / hysteresis（進出場遲滯）** | 減少「同名反覆進出、每次都付 0.5%」的重複來回次數 | 只在訊號會對同一標的頻繁翻轉時有效（降**有效**成本，非提高每筆毛 edge）。對 accel（每日重排）幫助中等；對 finalist 幫助小（換手本已低）。屬輔助、非主力。 |

**是否需新 holdout / alpha**：更長 horizon/exit-managed = **新變體**，需重跑 select + 花**一次新的 holdout look**；
若 book 進 long family 需花 alpha。hysteresis/月頻可先在 select dry 免費驗證。

**EV 排序**：**exit-managed / 更長 horizon accel = 全表最高 EV**（見 C）。理由：accel 是唯一已同時
過技巧（holdout p=0.0001、OOS 存活）+ 正交（基本面）兩關、**只卡經濟**的訊號，
且經濟失敗有**明確可診斷的機制成因**（薄 edge/高換手）——是最可修的失敗。

### B.2 regime-aware（short 只在空頭 regime 部署）

**假設**：short 淨技巧真實，只是 2021 多頭年做空絕對虧損；把它 gate 到空頭 regime 就能轉盈。

**為何可能有效**：holdout 2022-2023 含空頭段，理論上正是做空能賺的環境。

**成本與風險（批判，偏負面）**：
1. **curve-fitting 疑慮高**：「short 在空頭賺錢」近乎**同義反覆**。若用 holdout 表現去挑 regime 規則/門檻，
   就是直接偷看 holdout = p-hacking。防法：regime 規則與門檻**只在 train/select 上凍結**（例：指數 < 200 日均線、
   已實現波動率、breadth 皆須 point-in-time、只用 t 時點之前資料算），再單次 holdout。但即便如此——
2. **null 也必須 regime-conditioned**：matched-N null 已含市場 beta。若只在空頭 regime 進場，
   null 也必須**在同 regime 內**抽樣，否則變成「regime-selected short vs 全期 null」的蘋果對橘子。
   這是方法論硬要求，會讓實作複雜化。
3. **n 崩塌**：2022-2023 空頭窗口稀少，regime-gated short 的事件數會大幅縮水 → 檢定力受損。
4. **本質是 timing beta 而非 alpha**：short 的**技巧**在多頭 2021 就已成立（−0.25% vs −0.60%），
   與 regime 無關。regime-gating 加的是「擇時大盤方向」這層 overlay——那是另一個（更擁擠、更弱）的賭注，
   不是在放大已驗證的 short alpha。

**是否需新 holdout / alpha**：需**新 family `ext::tw_short_tb::2022-2023` 的首次 holdout look**（消耗性）。

**EV 排序**：**中下**。技巧真但可交易性 regime-dependent；curve-fit 風險 + null 需重新設計 + n 崩塌，
CP 值低於 B.1。

### B.3 多正交訊號組合（把 accel/short 淨技巧當 diversifier）

**假設**：單獨太薄的正交 edge，疊起來能變可交易。

**為何可能有效**：若各 edge 獨立，組合可降變異、提升風險調整後報酬。

**成本與風險（批判）**：
1. **裁決與歸屬**：組合 = **一條新的合成 entry mask** → 一個 p 值、**一次 FDR booking**（一份 alpha）。
   若在多種組合權重間搜尋最佳，那是多重測試，**整個搜尋都要進帳本**。
2. **巢狀陷阱**：M4 hybrid 已示範——把 accel 疊到 finalist 上只加 +0.06pp（雜訊內），因為它是 finalist 子集。
   組合要有價值，成員必須**彼此非巢狀**（accel × short 可能較乾淨，因方向/target 不同；但 short 屬另一 family，
   不能與 long 同池 BH）。
3. **算術現實**：組合**不會提高**任一成員的 per-trade 毛 edge。取交集會縮 n、取聯集會增換手。
   把 12bps（accel）疊到 118bps（finalist observed）不會讓 finalist 每筆更賺——薄 edge 疊不出**新的可交易
   standalone**。組合真正的價值多在**投組層級降變異**（Sharpe/回撤），而非把 per-trade net 疊過 0。

**是否需新 holdout / alpha**：需（合成訊號 = 新測試）。跨 family（long accel × short）還牽涉 family 歸屬設計。

**EV 排序**：**中下**（作為 standalone tradable edge）；**若目標改成投組層級風險分散**則另計，但那超出目前
「找可交易 edge」的框架。

### B.4 （主動提出）改成本假設的合理性檢討 —— 免費、應優先做

**假設**：flat 0.5% 是鈍器。對低換手 finalist 可能**偏保守**；對高換手 accel（每日 top-100 × 5bar）
明顯**低估**（漏了滑價/衝擊）。

**為何可能有效**：換上**換手/流動性加權的成本模型**會讓各支線的經濟數字更誠實——
(a) accel 會看起來**更差**（確認不可交易，是誠實而非救援）；(b) finalist 可能看起來**更好**。

**成本與風險**：純方法論工作，**不需 holdout、不花 alpha**。風險是必須**對所有支線一致套用**
（否則變成挑對自己有利的成本假設）。且它**救不了 accel**——只會確認它不可交易。

**是否需新 holdout / alpha**：**不需要**（重算既有 dry 結果即可）。

**EV 排序**：**低成本 / 高誠實價值**。不是「找 alpha」的路徑，但應作為**任何後續經濟判斷的前置校準**（見 C 的 step 0）。

### B.5 （主動提出）跨界回 v3 hypothesis-driven

**假設**：把最強的 data-driven 發現（accel）**改寫成 invest_lab v3 的 hypothesis-driven candidate**，
用 v3 的 candidate 窮舉 + online-FDR 正規流程裁決；或反過來，ML 只當**特徵發現器**，把乾淨規則交給 v3。

**為何可能有效**：accel 是可用一條清楚規則表述的基本面訊號（「相對自身 12m 基準的營收加速」），
天生適合 v3 的 operand 框架；可用不同宇宙/horizon 重新檢定，避開 ML 巢狀問題。

**成本與風險**：需跨 repo 協調；且若 accel 在 5bar 已證實 net 太薄，換框架不改變**經濟事實**——
只是換更嚴謹的裁決管道。價值在方法論乾淨度與可重用性，不在提高 edge。

**是否需新 holdout / alpha**：進 v3 = 進其 online-FDR 帳本（花 alpha）。

**EV 排序**：**中**。策略上正確（兩路徑本就共用裁判），但不解經濟關；宜與 B.1 的 horizon 修正合併再談。

### B.6 （主動提出）重新定義 target / horizon（供給側）

**假設**：現行 target（監督式 triple-barrier h=10/tp0.06/sl0.03；accel 5bar）可能天生對高頻薄 edge。
改**非對稱 TP:SL** 或**更長 horizon** 或**事件驅動持有到下次營收公告**可能露出更厚的 per-trade 結構。

**批判**：每個都是**新 hypothesis**，需各自 select + holdout look；且與 B.1 高度重疊（horizon 是同一槓桿）。
單獨列出以提醒「target 定義本身就是設計自由度」，但實作上併入 B.1 一起做較省 look。

**EV 排序**：併入 B.1。

### B.7 （主動提出）finalist 當 base、找互補 residual signal

**假設**：訓練一個模型**專門預測 finalist 沒進場、但其實會賺**的殘差機會（by construction 正交）。

**批判**：正交性由建構保證，但**追殘差 = 追雜訊**的過擬合風險極高；且殘差訊號在**自己那批交易上**
仍須獨力打贏 0.5% 成本——這正是 accel/short 已經卡住的同一關。等於換個入口撞同一面牆。

**EV 排序**：**低**（正交性不是瓶頸，經濟性才是；此方向優化的是非瓶頸）。

---

## C. 明確建議：若只能再投一條路

### 選 **B.1 的 exit-managed / 更長 horizon accel**（先做 B.4 成本校準當免費 step 0）

**為什麼**：
- accel 是全 B 系列**唯一同時通過技巧關（holdout p=0.0001、OOS 存活，B 系列第一個存活的基本面訊號）
  + 正交關（基本面資料源、與 price+chip/RL 機制正交）**、**只卡經濟關**的訊號。
- 它的經濟失敗有**單一、可診斷、可修的機制成因**：5bar 高換手使每筆毛 edge（≈12bps）攤不掉固定 0.5%。
  更長 horizon / exit-managed 直接放大每筆移動去攤成本——是對症下藥，不是碰運氣。
- 其他方向不是卡在**非瓶頸**（B.7 正交性、B.3 組合不提每筆 edge），就是**curve-fit/低 n 風險高**
  （B.2 regime），或**不產生新 alpha**（B.4/B.5）。

**Step 0（免費、不花 look/alpha）**：先套換手/流動性加權成本模型（B.4）一致重算既有 dry 結果，
確立誠實的成本基準線；若 accel 5bar 在誠實成本下已明顯為負，則直接下修對 exit-managed 的期望。

**最小可行實驗規格（select-only、dry、不碰 holdout、不花 alpha）**：
- **變體**：accel（variant=accel，去自身 12m YoY 基準），把 horizon 從 `5bar` 改為
  **exit-managed（TP/SL，例 tp0.06/sl0.03，對齊監督式）或更長固定 horizon（例 21D）**；
  K 取**中間值 K∈{30,50}**（在 per-trade 厚度與 n 檢定力之間取平衡，避開 K=5 的小 n、K=100 的過薄）。
- **段**：只跑 **select 2021**，`mode="dry"`、同 300 檔宇宙、seed=7、b=10,000。
- **對照**：與 accel 5bar 基準（select net +0.36~0.39%）比 per-trade net@0.5% 與 n。
- **go 條件（全部滿足才花那一次 holdout look）**：
  1. select net@0.5% **≥ +0.30%**（相對 0.5% 成本有明確安全邊際，非貼損益兩平）；
  2. p < 0.05；
  3. n ≥ ~1,000（edge 可信、非小樣本尖刺）；
  4. 在**誠實（換手加權）成本**下 net 仍 > 0。
- **no-go 條件**：若更長 horizon/exit-managed **無法把 per-trade net 實質推高過 5bar 的 +0.36~0.39%**，
  則判定 accel **結構性不可交易**，停止此線，accel 的科學價值歸檔即可，不再花任何 look/alpha。
- **紀律**：本實驗全程 select dry；**不得**因結果薄而回 holdout 掃參數。唯有 select 過上述 go 條件，
  才凍結 finalist artifact → 兩 repo git clean 過 reproducibility gate → 單次 holdout `mode="verdict"`
  → 若過再 book 進 `ext::tw_long_tb::2022-2023`（與 finalist 共花 alpha、merged-BH，
  book 前記錄與 finalist 的訊號/報酬相關性確認 diversification 值那份 alpha）。

**次選**（若 accel exit-managed 也 no-go）：不再追新 family，轉為**加固既有 finalist**
（walk-forward 穩健性、容量/流動性、paper trading）——承認目前唯一可交易的 edge 就是它，
把資源投在把它做紮實，而非再撞經濟關那面牆。
