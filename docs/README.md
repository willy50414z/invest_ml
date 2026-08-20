# invest_ml · 專案總覽（文件索引）

> 本目錄是 `invest_ml` 的**導覽主文件**。每個主題獨立成檔（避免單檔過大），本頁用一段摘要 + 連結
> 索引全部。權威流水帳仍在 [`../notes/`](../notes/)，本文件集負責**橫向彙整 + 對照程式碼實況**。
>
> 快速上手另見 [`../README.md`](../README.md)；架構與硬約束見 [`../CLAUDE.md`](../CLAUDE.md)。
> 最後整理：2026-08-19。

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
| 07 | [缺料與阻塞問題](./07-缺料與阻塞問題.md) | **缺少的資料 + blocking issues**（導覽摘要，權威在 notes/待解問題與待補資料.md） |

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

## 目前狀態速覽（2026-08-19）

- **唯一 booked verdict**：`lgbm_pc_modreg_v3`（price+chip 監督式），holdout p=0.00010、net@0.5%≈+0.26%。
- **B1/B2/B3 全未 book**：挖出真訊號（accel、short 淨技巧 p=0.0001 且正交），但都卡 flat 0.5% 經濟關。
- **資料工程**：FinMind 分點回補中（1806/2830，流動性優先，~08-25 完成）；借券/集保/禁空已完成。
- **可否續做 ML**：可，不必等分點長尾——見 [07 §能不能開始 ML](./07-缺料與阻塞問題.md)。

## 慣例

- 文件語言：繁體中文；程式碼/術語/變數保留英文。
- 本文件集**不重寫** `notes/` 的權威內容，只做索引與橫向彙整；細節有出入時以 `notes/` + 程式碼為準。
- 新增主題請在本頁「文件地圖」或「補充項目」加一列，別讓單一檔案膨脹。
