## Why

MVP-L 步驟 ① 量到「q99 門檻抬高勝率約 7.80pp」，且該效果在**兩個獨立倉位設定**下各自成立
（43.2%／45.0% → 52.3%／51.6%），比單一格的 CAGR +9.36% 難用選擇偏差解釋。但目前無法分辨
它是真效果，還是模型隨機性與單一年度運氣的產物——這正是步驟 ② 要回答的問題。

**現在做的理由是時效性**：判準一旦在看到 ② 的數字之後才訂，就永久失去 pre-registered 地位，
補不回來。所以預註冊必須先落地並 commit，才能開跑。

## What Changes

- **新增預註冊紀錄** `notes/mvp-runs/` 下的 ② 判準文件：四道 gate（R1 方向一致性／R2 幅度保留／
  R3 年度一致性／R4 沿用既有成本 gate）、seed 集合、決策規則，**在任何 ② 執行之前 commit**。
- **`screen_config()` 支援分年評估**：目前評估窗烘焙在 `ArmContext` 裡（`prepare_arm` 以
  `build_panel(start=train.start, end=evaluate.end)` 建 panel、`closes` 也切到 evaluate），
  要能在**同一個 fit** 上分別得到 2022／2023 兩段的組合結果。
- **新增 ② 的執行入口**：跑 5 個 seed × 完整 2×2（`q95`/`q99` × `s10`/`s40`），每格寫一份
  既有 schema 的紀錄。
- **試模計數語義**：整個 ② 記為 **1 次試模**（19 → 20），因為決策規則事先固定、無選擇自由度。
  **附帶約束：跑完不得回頭挑表現最好的 seed**——一旦那樣做即退化為 20 次 retroactive 試模。

**不改變的事**（刻意列出，避免被誤讀為進展）：
- ① 的三道 MVP 門檻（CAGR ≥10%／DD ≤20%／1% 成本下為正）**一字不動**。
- ② 全過**不代表 MVP 通過**。q99 兩格都已 FAIL CAGR gate（+9.36%／+5.34% vs 10%），
  ② 通過只代表「這個效果是真的、往門檻與訊號品質方向繼續推有依據」。
- 這是內圈篩選，**不產生 verdict**、不進 online-FDR 帳本、不消耗 hold-out。

## Capabilities

### New Capabilities
- `mvp-robustness-screen`: ② 穩健性檢定的判準、執行形狀與留存契約——含分年評估、多 seed
  重複、四道 gate 的機器可判定形式，以及「預註冊先於執行」的順序要求。

### Modified Capabilities
（無。本 repo `openspec/specs/` 目前為空，既有行為契約寫在程式與 `notes/` 裡，
本次不變更任何既有 spec 層行為。）

## Impact

**程式碼**
- `invest_ml/train/mvp_run.py`：`screen_config()` 分年支援、② 執行入口。
  `GATES` 常數與既有紀錄 schema **不動**。
- `invest_ml/train/portfolio.py`：若分年需要重啟資金曲線，可能觸及（見 design.md 的未定項）。
- `tests/test_mvp_run.py`：分年語義與 gate 判定的迴歸測試。

**文件與留存**
- `notes/mvp-runs/`：新增預註冊文件 ＋ 20 份 ② 執行紀錄。
- `task.md` MVP-L 列、`docs/06`、`docs/README` TODO 第 7f 列同步。

**流程**
- 2026-09-04 使用者裁示：② **由 director 直接實作，不走 inner graph**（延續 MVP-L 那一輪的
  處置；inner graph 現有 P15／P18／P24 三個已知缺陷）。
- 每次改動 `notes/**`、`docs/**`、`task.md` 都會讓凍結的 T3 審計 stale（H-3／P20）。
  收尾順序固定：**先寫完文件 → 重凍審計 → 跑測試 → commit**。

**不受影響**
- invest_lab 一律不碰（CLAUDE.md 紅線）。
- 既有 `notes/mvp-runs/` 11 份紀錄不改寫。
- hold-out `2024-04-01~2026-07-27` 不觸碰；② 用的是已燒掉的舊 hold-out（延長 embargo）。
