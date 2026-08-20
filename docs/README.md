# invest_ml · 專案總覽（文件索引）

> 本目錄是 `invest_ml` 的**導覽主文件**。每個主題獨立成檔（避免單檔過大），本頁用一段摘要 + 連結
> 索引全部。權威流水帳仍在 [`../notes/`](../notes/)，本文件集負責**橫向彙整 + 對照程式碼實況**。
>
> 快速上手另見 [`../README.md`](../README.md)；架構與硬約束見 [`../CLAUDE.md`](../CLAUDE.md)。
> 最後整理：2026-08-20。

## 一句話

`invest_ml` 走 data-driven 路徑：**從資料訓練 ML 模型生成進出場 mask**，交由姊妹 repo `invest_lab`
用同一個裁判（matched-N null + online-FDR）裁決。生成歸 ML、裁決歸 invest_lab。

## 文件地圖

| # | 文件 | 內容（用戶關注點對應） |
|---|------|------|
| 01 | [提案與邊界](./01-提案與邊界.md) | **提案/propose**：目標、雙路徑分工、生成/裁決契約、**生死線**、成本慣例、裁決入口 |
| 02 | [資料源與資料現況](./02-資料源與資料現況.md) | 資料流、主資料源、**FinMind 分點回補現況**（2026-08 基礎工程） |
| 03 | [指標](./03-指標.md) | **indicators**：市場原語、放哪裡（invest_lab vs 本 repo）、因果安全 |
| 04 | [特徵](./04-特徵.md) | **features**：`feature/` 11 模組地圖、三條洩漏紀律、tradability sidecar |
| 05 | [模型](./05-模型.md) | **ml models**：`train/` 模組地圖、B1/B2/B3 戰績表、核心教訓 |
| 06 | [測試與裁決摘要](./06-測試與裁決摘要.md) | **test summaries**：16 個 pytest 分類、唯一 booked verdict、支線 verdict |
| 07 | [缺料與阻塞問題](./07-缺料與阻塞問題.md) | **缺少的資料 + blocking issues**（未解問題的**唯一權威來源**；舊 notes 檔已整併轉址） |

## 補充項目（能說明本專案，但不在用戶明列的 7 項內）

| 主題 | 在哪 | 為什麼重要 |
|------|------|-----------|
| **生死線（train/adjudicate 分離）** | [01 §生死線](./01-提案與邊界.md) | 唯一硬約束、違反前功盡棄；貫穿 feature/split/normalize/artifact |
| **成本慣例（flat 0.5% gate）** | [01 §成本慣例](./01-提案與邊界.md) | 所有支線「卡經濟關」的那道 gate；net@0.5% 不進 p 值 |
| **online-FDR 帳本 + 試模計數** | [06 §試模計數](./06-測試與裁決摘要.md) | 防靜默多重測試；family `ext::tw_long_tb::2022-2023` |
| **研究支線登錄簿** | [`../notes/research-branches/README.md`](../notes/research-branches/README.md) | 多條平行支線的單一索引（B1/B2/B3 + 共同規則） |
| **下一步批判性排序** | [`../notes/research-branches/next-steps-2026-08.md`](../notes/research-branches/next-steps-2026-08.md) | 唯一建議：exit-managed accel；含 go/no-go 規格 |
| **交易語彙 / 事件型態** | [`../notes/events.md`](../notes/events.md)、[空頭確認](../notes/空頭確認.md)、[高檔爆大量](../notes/高檔爆大量.md) | 進出場結構型態（多為空方確認/停損） |
| **FinMind/FinLab 資料源參考** | [`../notes/data-sources/finmind-finlab-reference.md`](../notes/data-sources/finmind-finlab-reference.md) | 補資料時免再翻官網 |

## 目前狀態速覽（2026-08-20）

- **唯一 booked verdict**：`lgbm_pc_modreg_v3`（price+chip 監督式），holdout p=0.00010、net@0.5%≈+0.26%。
- **B1/B2/B3 全未 book**：挖出真訊號（accel、short 淨技巧 p=0.0001 且正交），但都卡 flat 0.5% 經濟關。
- **資料工程（2026-08-20）**：chip 補齊下市股（feather 2303→3304，修 chip 端存活者偏差）；一次接上
  **六個新 feature source** loader —— 財報（`load_financials`）、除權息（`load_dividends`）、借券
  （`load_lending`）、集保（`load_holding`）、禁空（`load_short_suspension`）、分點（`load_broker`，
  server-side 聚合）。細節與聚合 caveat 見 [02](./02-資料源與資料現況.md)、[07](./07-缺料與阻塞問題.md)。
- **可否續做 ML**：可——見 [07 §能不能開始 ML](./07-缺料與阻塞問題.md)。

## 待辦 TODO（依重要性排序）

> 未解問題的權威在 [07](./07-缺料與阻塞問題.md)；本表是跨檔的行動排序。已完成即移除。

| # | 待辦 | 為什麼重要 | 出處 |
|---|------|-----------|------|
| ~~1~~ | ✅ **U1+U2 done**：凍結研究宇宙 `universe/tw_long_tb_v1.json` ＋在其上重驗唯一 booked verdict = **穩健**（p 0.0001→0.0002、lift +0.33%≥+0.32%，非存活者偏差） | 300 檔含 31 檔下市股，重驗確認 edge 未衰減 | [06 §二](./06-測試與裁決摘要.md) |
| 2 | **Q-6**：查下市股退場那根的報酬標記（清算歸零 vs 併購溢價） | 直接決定 label/reward 尾端正確性 | [07 Q-6](./07-缺料與阻塞問題.md) |
| 3 | **P-3 殘留**：確認董監持股/質押、持股比率、主力的揭露時點→補 `data_lag` | 錯的 lag = 靜默洩漏 | [07 P-3](./07-缺料與阻塞問題.md) |
| 4 | **用 `full_feature_spec()` 重訓監督式 finalist**、評估新來源增益 | 特徵層已建（`enrich.py`，10 個新特徵、PIT 對齊、測試綠），但**尚未進模型/裁決** | [04](./04-特徵.md) |
| 5 | 單標的裁決路徑接上 `enrich_panel`（finalist 目前走 `price_chip_feature_spec` 未涉及新特徵） | 若新特徵入選 finalist，`signals(df)` 需能重建這些欄 | [04](./04-特徵.md) |
| 6 | 禁空納入 tradability sidecar（`short_suspension_mask`），非 X 特徵 | 空方可交易性 gate，不是模型輸入 | [04](./04-特徵.md) |
| 7 | 分點全量 materialize 收尾（server-side 聚合，背景批次 ~數小時） | `load_broker` 已可用於已生成檔；全宇宙 feather 生成中 | [02](./02-資料源與資料現況.md) |
| 8 | exit-managed / 更長 horizon accel（唯一被推薦的模型下一步） | B 系列真訊號卡經濟關，先做免費成本校準 | [`../notes/research-branches/next-steps-2026-08.md`](../notes/research-branches/next-steps-2026-08.md) |
| 9 | 盤中/分鐘資料、停牌明確時間軸 | 高難度、低優先 | [07 §一](./07-缺料與阻塞問題.md) |

## 慣例

- 文件語言：繁體中文；程式碼/術語/變數保留英文。
- 本文件集**不重寫** `notes/` 的權威內容，只做索引與橫向彙整；細節有出入時以 `notes/` + 程式碼為準。
- 新增主題請在本頁「文件地圖」或「補充項目」加一列，別讓單一檔案膨脹。
