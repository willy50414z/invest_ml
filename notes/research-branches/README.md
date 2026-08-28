# 研究支線登錄簿（Research Branch Registry）

本檔是 `invest_ml` **多條平行研究支線**的單一索引：記錄每條支線的**主題、規劃者、檔案位置、狀態**。
每條支線在自己的資料夾用 `plan.md`（研究計畫）與 `results.md`（研究結果流水帳）紀錄，互不干擾。

## 共同規則（所有支線都適用）

- **生成歸 ML、裁決歸 invest_lab**：支線只產 entry/exit mask；報酬／null／p 值／FDR 全由 invest_lab 算。
- **生死線**：train/select 段與 adjudicate(holdout) 段時間軸不重疊；正規化／門檻只用 train 段擬合。
- **調參在 select、holdout 只看最後一次**：避免 p-hacking；拿去 book 的訊號都要進 online-FDR 帳本
  （family `ext::tw_long_tb::2022-2023`），否則是靜默多重測試。
- **成本慣例**：flat round-trip 0.5%；`net@0.5% = observed − 0.005`（獨立 gate，不進 p 值）。
- 每條支線每做一個實驗，就在該支線 `results.md` 追加一列（日期、設定、n、observed、net@0.5%、PF、p、結論）。

## 支線索引

| ID | 主題 | 規劃者 | plan | results | 狀態 |
|----|------|--------|------|---------|------|
| **B1** | RL 訊號路徑（MaskablePPO，data-driven） | Claude（已執行） | — | [b1-rl-signal/results.md](b1-rl-signal/results.md) | 進行中；最佳=v0，net@0.5% +0.12%(holdout)，比監督式薄；kill criteria 見 [b1-rl-signal/kill-criteria.md](b1-rl-signal/kill-criteria.md) |
| **B2** | 監督式擴充（short-side 鏡像＋sector 特徵重做＋更多模型族） | subagent(Claude) | [b2-supervised-breadth/plan.md](b2-supervised-breadth/plan.md) | [b2-supervised-breadth/results.md](b2-supervised-breadth/results.md) | (c)XGBoost/(b)sector **NEGATIVE**（巢狀重複、無正交 alpha）；**(a) short-side：技巧真實且正交**（select observed −0.25% vs null −0.60% **p=0.0001**）**但多頭年做空絕對虧損 net −0.75%**（net gate 敗）。皆未 book。**holdout 不看（收束，2026-08-01）**；kill criteria 見 [b2-supervised-breadth/kill-criteria.md](b2-supervised-breadth/kill-criteria.md) |
| **B3** | 營收動能事件訊號（monthly revenue surprise＋industry） | deepseek(via trly) | [b3-revenue-surprise/plan.md](b3-revenue-surprise/plan.md) | [b3-revenue-surprise/results.md](b3-revenue-surprise/results.md) | **M3 accel OOS 顯著**（rev_yoy 去自身成長基準；holdout n=36,300 observed +0.53% vs null +0.41% **p=0.0001**）**但 net@0.5% +0.033% 極薄、高換手**；M4 hybrid(accel∩finalist)把 net 拉到 +0.745%(select,n538)但**巢狀於已 book finalist、非新 alpha**；未 book。accel 科學價值確立但不具 tradable 獨立 edge → 建議轉 B2 (a) short-side；kill criteria 見 [b3-revenue-surprise/kill-criteria.md](b3-revenue-surprise/kill-criteria.md) |

> **待確認的設計決策（B2）**：short-side 訊號預測的是**不同 target（下行）**，B2 規劃者建議它應歸入
> **新 FDR family `ext::tw_short_tb::2022-2023`**（不與 long 同池做 BH），而非原任務指定的 long family。
> 方法論上正確（不同 target 不該混算）。long-side 擴充(b)(c) 仍進 `ext::tw_long_tb::2022-2023`。

## B 系列階段結論（2026-08-01）

三支線七個 v0/變體實驗跑完，**每條都在「統計技巧 / 正交性」上成立，卻都卡在「經濟可交易」門檻**，
無一乾淨越過 flat 0.5% 成本 gate、**皆未 book**（online-FDR family 仍維持只有既有 T-series long finalist 一筆）：

| 線 | 技巧(p) | 正交 | 經濟(net@0.5%) | 收束原因 |
|----|---------|------|----------------|----------|
| B3 revenue accel | ✅ holdout p=0.0001 | ✅ 基本面 | ❌ +0.033%（高換手） | 真實 OOS 但太薄；hybrid 只是 finalist 低換手精修（巢狀） |
| B2 (c) XGBoost | 弱 | ❌ Jaccard 0.73 | +0.63%<baseline | 換皮、非正交 |
| B2 (b) sector | 弱 | ❌ Jaccard 0.70 | +0.61%<baseline | chip 已吃掉同業橫斷面 |
| B2 (a) short | ✅ select p=0.0001 | ✅ 下行機制 | ❌ −0.75%（多頭年） | 技巧+正交，但經濟 regime-dependent；holdout 不看（避免用空頭年 cherry-pick 救 select 敗） |
| B1 RL | 邊際 | ✅ | 薄 +0.12% | 比監督式薄 |

**共同教訓**：data-driven 路徑確實挖出了真訊號（尤其 revenue accel 與 short 的**淨技巧**都 p=0.0001、
且與既有 price+chip finalist 正交），但**「有 alpha」≠「扣成本後可交易」**。加厚 net 的下一步（若日後續做）
方向明確：**降換手**（accel/short 皆敗於高換手 × 薄 edge）、**regime-aware**（short 只在空頭 regime 部署）、
或**多正交訊號組合**（把 accel/short 的淨技巧當 diversifier 而非 standalone）。這些都需新 select + 新 holdout look。

## 已知資料源（支線可用）

- **price**（還原日線 OHLCV，3403 檔）、**chip**（三大法人＋融資券，2008-01 起）——已接入 `load_joined`。
- **monthly revenue**（月營收，pit_date 規則見記憶 tw-data-pipeline-state）、**industry**（產業分類）——B3 主用。
- 指標原語在 `invest_lab.indicators`（point-in-time、unshifted）；ML 特徵工程在 `invest_ml.feature`。

## 裁決入口（所有支線共用）

```python
from invest_ml.adjudicate import run, run_pooled   # 單標的 / basket pooled matched-N
# 或 adjudicate_masks / adjudicate_masks_pooled（直接餵凍結 mask）
```
