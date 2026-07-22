# invest_ml — Agent 指南

本專案的完整說明在 [`CLAUDE.md`](./CLAUDE.md)，啟動時請先讀它。

一句話：`invest_ml` 是 `invest_lab` 的平行 data-driven 研究子項目 —— 用 ML 模型產生進出場
訊號（生成），交給 `invest_lab` 的純裁決入口 `adjudicate_external_signal` 做誠實裁決（裁決）。
**生成歸 ML、裁決歸 invest_lab；train 段與 hold-out 段必須切開。**
