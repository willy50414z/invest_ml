# invest_ml — Agent 指南

本專案的完整說明在 [`CLAUDE.md`](./CLAUDE.md)，啟動時請先讀它。

一句話：`invest_ml` 是 `invest_lab` 的平行 data-driven 研究子項目 —— 用 ML 模型產生進出場
訊號（生成），交給 `invest_lab` 的純裁決入口 `adjudicate_external_signal` 做誠實裁決（裁決）。
**生成歸 ML、裁決歸 invest_lab；train 段與 hold-out 段必須切開。**

## 文件維護（後續任何變更都要同步）

專案文件在 [`docs/`](./docs/)（主索引 [`docs/README.md`](./docs/README.md)）＋ `notes/`（研究流水帳）。
**任何後續變更都必須同步更新相關文件**：

- 改程式碼/模組 → 更新對應 `docs/`（提案→`01`、資料→`02`、指標→`03`、特徵→`04`、模型→`05`、測試→`06`）。
- 新的未解問題／缺料／既有問題進展 → 記到 [`docs/07-缺料與阻塞問題.md`](./docs/07-缺料與阻塞問題.md)
  （**未解問題的唯一權威來源**），並同步 `docs/README.md` 的**待辦 TODO list**；**已解決的直接移除、不留存**（歷史見 git log）。
- 跑完實驗/裁決 → 更新該支線 `notes/**/results.md` 與 `docs/06`。
- 文件與程式碼/`notes/` 有出入時，以程式碼 + `notes/` 為準。
