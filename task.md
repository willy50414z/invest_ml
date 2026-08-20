# invest_ml 後續執行計畫（task.md）

> 建立於 2026-08-20。依現況（六個新資料源已接上 loader＋indicator/align＋FeatureSpec）規劃後續。
> 權威文件：未解問題見 [`docs/07`](./docs/07-缺料與阻塞問題.md)、跨檔 TODO 排序見 [`docs/README`](./docs/README.md)。
> **每完成一項就更新對應 docs 並在此打勾/移除**（CLAUDE.md/AGENTS.md 的文件同步鐵律）。

## 現況快照（起點）

- ✅ chip 補齊下市股（feather 2303→3304，P-0d 解除）。
- ✅ 六個新來源 loader：財報/除權息（public）＋借券/集保/禁空/分點（finmind）。
- ✅ 特徵層：`align_pit`/`align_by_date`（invest_lab.indicators）＋ `enrich_panel`＋`full_feature_spec()`
  （10 個新 stationary 特徵）。測試 invest_ml 192 綠。
- ⏳ **分點全量 materialize 進行中**（server-side 聚合，~966/宇宙 檔）——是 T1 的前置閘門。
- ❌ 新特徵**尚未進 finalist**、未裁決；booked verdict 仍是舊 chip universe 的 `lgbm_pc_modreg_v3`。

---

## 閘門 G0 · 分點全量 materialize 完成（阻塞 T1 的全宇宙版）

- **狀態**：進行中（背景 nohup，`data/tw_stock/1d/broker/`）。
- **完成判定**：`broker/` 檔數穩定、`broker_full.log` 出現最終 `done` 行、行程結束。
- **DoD**：抽查 3–5 檔（含 2330 與一檔中小型）`load_broker` 可讀、`broker_top15_net==buy-sell`、
  日期起點 2021-06。
- **註**：`load_broker` 對已生成檔即可用，故 T1 的「小樣本冒煙」不必等 G0；**全宇宙重訓才等 G0**。

---

## Phase 1 · 用新特徵重訓監督式 finalist（核心，等 G0）

### T1 — 冒煙：full_feature_spec 端到端可訓練/可選模
- **依賴**：無（小樣本即可，不等 G0）。
- **步驟**：固定研究宇宙一小撮（沿用 300 檔或子集）→ `build_panel`→`enrich_panel`→`build_features(full_feature_spec())`
  → 現有監督式訓練器跑一輪；確認無 NaN 爆量、`leakage_audit` 全過、feature importance 合理。
- **DoD**：一輪 train/select 完成、leakage report `ok`、產出 feature importance 表。

### T2 — 受控 A/B：新來源增益（照 enriched.py 的 A/B 方法）
- **依賴**：G0（全宇宙才可信）＋T1。
- **步驟**：同宇宙/同列/同超參，只換特徵集：`price_chip`（現 finalist）vs `full_feature_spec`；
  逐塊消融（+財報、+除權息、+借券集保分點）看**holdout triple-barrier lift** 與 OOS 穩定度。
- **DoD**：A/B 表（各特徵塊的 select/holdout lift、勝率、換手）；判定哪些塊值得留。
- **生死線**：train/select 段擬合正規化，holdout 凍結套用；試模全部進 `runs/trials.jsonl`。

### T3 — finalist 凍結 + 裁決
- **依賴**：T2 有正增益結論。
- **步驟**：把入選特徵塊定案 → 凍結 artifact（模型＋訊號＋元資料）→ `adjudicate_external_signal_pooled`
  在 hold-out 上裁決（matched-N p ＋ net@0.5% gate）。
- **DoD**：裁決報告（p 值、n、net@0.5%）；若過且正交 → 進 online-FDR family
  `ext::tw_long_tb::2022-2023` 記帳；更新 `docs/05`、`docs/06`。
- **生死線**：凍結在先、hold-out 裁決在後；若拿去裁決不只一條，全進 online-FDR 帳本。

---

## Phase 2 · 研究宇宙 rebaseline（與 T2 並行前置）

### U1 — 凍結含下市股 chip 的新研究宇宙清單
- **依賴**：無。
- **步驟**：以 chip 3304＋price 3403 定一份**固定** universe 清單（存檔、雜湊），別讓宇宙隨回補漂移。
- **DoD**：universe 清單檔＋`combined_sha256`；`docs/07 §二`、`notes/資料稽核報表.md` 標舊/新 baseline。

### U2 — 舊 booked verdict 在新 baseline 重驗
- **依賴**：U1。
- **步驟**：`lgbm_pc_modreg_v3` 在新 chip universe 重跑 pooled matched-N，確認 p 值/net 仍成立。
- **DoD**：重驗數字寫回 `docs/06` 與裁決報告；若翻盤，於 online-FDR 帳本註記。

---

## Phase 3 · 裁決路徑接上新特徵（僅當 T2 判定新特徵入選）

### A1 — 單標的 `signals(df)` 支援 enrich
- **依賴**：T2 決定採用新特徵。
- **步驟**：`SupervisedSignalModel.signals(df)` 在單標的裁決時也套 `enrich_panel`（或等效單標的版），
  使凍結 artifact 能在 hold-out 重建每一個新特徵欄。
- **DoD**：`test_adjudicate_smoke` 擴充：帶新特徵的 finalist 能在單標的路徑重現訓練時的 X。

---

## 平行調查（不阻塞、但影響正確性）

### Q6 — 下市股退場報酬標記（docs/07 Q-6，🔴）
- **步驟**：抽數檔下市股，查最後日線是否補到下市日；退場那根報酬如何標（清算歸零 vs 併購溢價）。
- **DoD**：結論寫回 `docs/07`；更新 label/reward 尾端處理；影響 P-2 收尾。

### P3 — 殘留籌碼欄揭露時點（docs/07 P-3，🟠）
- **步驟**：確認董監持股/質押、持股比率、主力（top3）的實際揭露時點 → 補各自 `data_lag`。
- **DoD**：`FeatureSpec`/align 的 shift 對齊修正；`docs/07 P-3` 移除已確認項。

### S1 — 禁空納入 tradability sidecar（非 X）
- **步驟**：用 `short_suspension_mask` 把禁空區間接進 `tradability.py` 的 action mask（空方 gate）。
- **DoD**：短單可交易性 gate 納入禁空；測試覆蓋；**不進 X 特徵**（是 sidecar）。

---

## Backlog（低優先／高難度）

- exit-managed / 更長 horizon accel（B 系列唯一被推薦下一步；先做免費成本校準）——見
  [`notes/research-branches/next-steps-2026-08.md`](./notes/research-branches/next-steps-2026-08.md)。
- 盤中/分鐘資料、停牌明確時間軸（docs/07，🔴/🟡）。
- 借券/集保/分點更細顆粒（現為聚合代理：借券成交非餘額、集保大戶比率、分點 top-15）——需回上游重匯。

---

## 建議執行順序

`G0（背景等）` → `U1` →（G0 完成後）`T1`→`T2`→`U2`→`T3`→（若採用）`A1`；`Q6`/`P3`/`S1` 任何時候可並行。
