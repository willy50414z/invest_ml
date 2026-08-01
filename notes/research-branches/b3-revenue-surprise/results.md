# B3 — 營收動能事件訊號：研究結果流水帳

**主題**：用 monthly revenue surprise（＋industry）建 data-driven 進場訊號，與 price/chip 路徑正交。
**規劃**：deepseek(via trly)。計畫見 [plan.md](plan.md)。**狀態**：v0(rev_yoy) NEGATIVE；M3(accel 去-beta) **select PASS**、待 holdout 確認（未 book）。

| 日期 | 變體 | 段 | 進場 | n | observed | net@0.5% | PF | p(dry) | 結論 |
|------|------|----|------|---|----------|----------|----|--------|------|
| 2026-08-01 | rev_yoy_v0_K5 | select | 每日 top-5 rev_yoy | 1,095 | +0.83% | **+0.33%** | 1.47 | 0.267 | 不顯著 |
| 2026-08-01 | rev_yoy_v0_K10 | select | 每日 top-10 | 2,190 | +0.44% | −0.06% | 1.25 | 0.982 | 不顯著 |
| 2026-08-01 | rev_yoy_v0_K20 | select | 每日 top-20 | 4,380 | +0.44% | −0.06% | 1.24 | 0.999 | 不顯著 |
| 2026-08-01 | rev_yoy_v0_K30 | select | 每日 top-30 | 6,570 | +0.51% | +0.01% | 1.27 | 0.999 | 不顯著 |
| 2026-08-01 | rev_yoy_v0_K50 | select | 每日 top-50 | 10,950 | +0.67% | +0.17% | 1.38 | 0.799 | 不顯著 |
| 2026-08-01 | rev_yoy_v0_K100 | select | 每日 top-100 | 21,900 | +0.68% | +0.18% | 1.40 | 0.823 | 不顯著 |

## v0 結論（2026-08-01）：NEGATIVE on select → NO-GO

**判決**：依 plan M1 go/no-go（「最佳 K 的 p > 0.05 → revenue surprise 單獨不足以構成 edge」），
v0 **未通過**——**不花 holdout look、不 book**。

**證據 / 判讀**：
- 所有 K 的 dry pooled matched-N p 值都遠 > 0.05（最佳 K=5 僅 p=0.267）。
- observed/net 在**絕對值**上部分為正（K=5 net@0.5% +0.33%、PF 1.47），但**打不贏 matched-N null**：
  2021（select 段）為台股大多頭，同 300 檔宇宙隨機進場的報酬與營收 top-K 相當。
- 這正是 plan §6.1 預警的最大 confound：**營收 top-K 只搭上與隨機進場相同的市場 beta，
  沒有可歸因於營收訊號本身的橫斷面選股 edge**。
- 型態符合預期：K 越小越選擇性、絕對 edge 越厚（K=5 最佳），但統計上仍不顯著——
  是「小樣本高變異」而非「真 edge」。

**執行細節**：universe=300（price∩chip 非 ETF、與其他 branch 同宇宙；297 檔實載，3 檔缺 revenue/price 被跳過），
horizon=`5bar`（gap-safe bar-count）、long-only、無 exit/TP/SL、seed=7、mode=dry、b=10,000。
pit_date 紀律：`align_revenue` backward as-of + `shift(1)`（公告日盤後營收僅供 t+1 進場）。
程式：`invest_ml/feature/revenue.py`、`invest_ml/train/revenue_signal.py`；raw 表 `runs/rev_surprise_v0/select_sweep.csv`。

**未做的確認性檢查（負面結果已足以 NO-GO，故未續花成本）**：
- §6.1 的 rev_yoy × price-momentum 橫斷面 rank correlation（|ρ| 量化正交性）——p 值已直接顯示無 edge，未再單獨量測。

**下一步選項（皆需各自重跑 select、消耗新的實驗預算，非自動執行）**：
1. **M3 變體公式**：surprise = YoY 加速度（rev_yoy − trailing 4q avg）或 sector-relative（rev_yoy − sector median）
   —— 目的正是**去掉市場/產業 beta**，可能露出被 beta 蓋住的殘差 alpha。這是最直接的後續。
2. **M4 hybrid**：先用營收縮 universe，再用既有 price+chip finalist 擇時（兩階段 filter）。
3. **判定 B3 revenue-only 無 standalone edge**，資源轉向 B2 廣度擴充。

---

## M3：去-beta 變體（2026-08-01）——accel select PASS

三個 surprise 定義各掃 K∈{5,10,20,30,50,100}，同設定（universe=300 實載 297、horizon=`5bar`、
long、seed=7、mode=dry、b=10,000、select 2021）。`accel` = rev_yoy − 自身 trailing-12m 月 YoY 均值
（減掉「這檔自己的成長基準」）；`sector_rel` = rev_yoy − 同日同 sector 中位數（減掉產業 beta）。

| 變體 | K | n | observed | net@0.5% | PF | p(dry) | 結論 |
|------|---|---|----------|----------|----|--------|------|
| accel | 50 | 10,950 | +0.86% | +0.36% | 1.51 | **0.0101** | 顯著 |
| **accel** | **100** | 21,900 | **+0.89%** | **+0.39%** | **1.55** | **0.0001** | **最佳、顯著** |
| accel | 5/10/20/30 | 1,095–6,570 | +0.63~+0.77% | +0.13~+0.27% | 1.37~1.46 | 0.25~0.69 | 未顯著（n 不足） |
| sector_rel | 全 K | — | +0.54~+0.76% | +0.04~+0.26% | 1.31~1.47 | 0.31~0.92 | 全不顯著 |
| yoy（v0 重列） | 全 K | — | 見上表 | ≤+0.33% | ≤1.47 | ≥0.267 | 全不顯著 |

**判決**：`accel` 變體**通過 select go/no-go**（K=100：net@0.5% +0.39% > 0 且 p=0.0001 < 0.05；K=50 佐證）。
`yoy` 與 `sector_rel` 維持 NO-GO。**select finalist = `rev_accel_K100`**。

**判讀（為什麼 accel 成功而 yoy/sector_rel 失敗）**：
- 純 `yoy` 被「市場多頭 beta + 高成長股的成長 premium」蓋住 → 打不贏 null（v0 的失敗主因）。
- `accel` 減掉**每檔自己近 12 月的 YoY 基準**，留下「相對自身趨勢的營收加速」殘差——這一層與市場 beta
  正交，露出了被蓋住的 edge。這正是 M3 假說（去-beta）要驗證的，且**方向正確地被資料證實**。
- `sector_rel`（減產業中位數）沒用 → 這個 edge **不是**產業輪動 beta，而是個股層級的營收加速。
- 顯著性隨 K 單調上升、per-trade net 穩定（K50/100 皆 ~+0.37%）→ edge 廣而薄，需足夠事件數才顯著；
  是可信型態而非孤立尖刺。（注意：40 檔煙霧測試的 accel K=5 p=0.0013 在全 300 未撐住 → 小 null pool 假象，
  以全 300 為準。）

**多重測試誠實紀錄**：本次 select 掃了 3 變體 × 6 K = 18 個 dry 配置——這是 **select 段的合法用途**（選模）。
holdout 仍是**單次終看**：只有 `rev_accel_K100` 這一條 finalist 會去看 holdout。

**⚠️ 尚未執行 holdout / 未 book（等使用者確認）**：holdout 是消耗性的單次 look，且 book 會花
online-FDR family alpha——屬 outward-facing 決策，**不自動執行**。待確認後才 `mode="verdict"`、
adjudicate_range=("2022-07-01","2023-12-31")、兩 repo git clean 過 reproducibility gate。
（歸屬：long revenue signal → 與既有 price+chip finalist 同 family `ext::tw_long_tb::2022-2023`，
共花 alpha、merged-BH 一起控制；與 finalist 的訊號相關性 / 正交性應在 book 前記錄。）

**執行**：`invest_ml/feature/revenue.py`（新增 `monthly_yoy_accel`、`sector_demean`）、
`invest_ml/train/revenue_signal.py`（sweep 支援 3 變體）；raw 表 `runs/rev_surprise_v0/select_sweep_m3.csv`。
