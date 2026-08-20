# Tier-2 訊號路徑待辦（從 invest_lab backlog 交接）

來源：`invest_lab/docs/research-workflow-v3/backlog.md` §Tier 2（2026-07-28 CEO-review）。
invest_lab 側的裁決骨幹已完成、測綠；以下全部是「碰模型」的工作，依生死線判準
（ML train/select ⊥ v3 adjudicate）都落在 **本 repo（invest_ml）**。

狀態圖例：`[ ]` 未開始／`[~]` 部分完成／`[x]` 完成。

---

## invest_lab 側已完成（本 repo 只需消費，勿重造）

- 純裁決入口 `invest_lab` `engine/adjudicate_signal.py::adjudicate_external_signal`
  — 吃布林 entry/exit mask、fixed-horizon 與 exit-managed 兩條 null 都做對、與
  `evidence_gate_node` 單標的路徑逐位元一致。
- 檔案 IO 層＋CLI：`engine/adjudication_io.py`、`scripts/adjudicate_external_signal.py`。
- provenance gate：不可重現的裁決（dirty tree／model hash 對不上）= 不算數、不進 FDR。
- 外部訊號**獨立** online-FDR 帳 `external_signal_ledger.book_external_signal`
  （family=(target, holdout)、fail-closed、重用 candidate 的 merged-BH）。
- **invest_lab 永不 import 模型**：唯一邊界跨越點是本 repo 的 `adjudicate/run.py`
  （model → entry/exit mask 解析後才呼叫 invest_lab）。

---

## 待辦（本 repo）

- [ ] **T2-1｜`adjudicate/run.py` verdict 模式接 `book_external_signal`**（源 D1）
  - verdict 模式呼叫 invest_lab 的 `book_external_signal`，傳 `fdr_eligible` ＋ provenance manifest。
  - 只有 `fdr_eligible=True`（provenance gate 已過）能花 alpha；dirty/dry-run 標非可重現、禁進 FDR。
  - 驗收：跑一次 verdict 模式，DB `external_signal` 帳本落一列、翻轉 fail-loud、重複 booking fail-closed。

- [ ] **T2-2｜接 feature/train 真模型**（源 D2）— **最高期望值,產下一批候選的引擎**
  - 實作 `SignalModel` protocol（載模型 → 凍結正規化建特徵 → 生 entry/exit mask）。
  - 內圈（訓練/選模）快而亂留本 repo；finalist 先凍結成 artifact，v3 只在 hold-out 段裁決。
  - 生死線：正規化/縮放/閾值只能用 train 段擬合，否則污染 null → 假綠燈。
  - ML 訊號建議先走 **fixed horizon**（避開 exit-managed 機械）。

## 收尾驗證（P2，配合 T2-1/T2-2）

- [ ] **D3｜實跑 `uv sync`**（editable path dep `invest-lab[adjudication]`，尚未實跑）。
- [ ] **D4｜`upload=True` 對真 MinIO 驗一次**（manifest upload hook，目前預設 off）。
- [ ] **D5｜第二段封印確認線**（史短付不起時 hold-out-FDR 即終判；確認＝把第二段當
  另一條 research_line 再裁決一次，不需新碼）。

---

## 若需要新指標

「加指標」本質是 **invest_lab 的工作**（進其歷史/測試/B3 registry），不在本 repo 做。
用 invest_lab 的 `/v3-add-indicator` skill。editable path dep 已支援即時雙向編輯，
加完即可在本 repo 用（這也是當初否決 git submodule 的理由之一）。

相關設計：`invest_lab` memory `ml-signal-path-decision`、
`docs/research-workflow-v3/external-signal-adjudication.zh-TW.md`。
