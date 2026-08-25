# invest_ml 後續執行計畫（task.md）

> 最後整理：**2026-08-25**（U3 完成、Q-6 裁判端 terminal-fill 落地後重排）。
> 權威文件：未解問題見 [`docs/07`](./docs/07-缺料與阻塞問題.md)、跨檔 TODO 排序見 [`docs/README`](./docs/README.md)。
> **本檔只列「還沒做完的事」**；已完成的壓成一行指路，細節在 git log 與各 docs。
> 狀態：🔴 阻塞下游｜🟠 需人裁示｜🟡 可做、不阻塞｜⏳ 等外部資料收斂

## 現在站在哪裡

工具層已可信（A0/C1 八條、U3 六支入口、Q-6 零量 gate 與裁判端 terminal-fill 全部落地，
invest_ml `pytest` 308 綠、invest_lab 2532 綠）。**唯一 booked verdict 仍是
`lgbm_pc_modreg_v3`**（U2 在凍結宇宙上重驗未翻盤）。六個新資料源已接上特徵層但
**尚未進 finalist、尚未裁決**——下一次正式結論必須走完 軌道 A ＋ G0 ＋ T2 ＋ T3。

---

## 待辦總表（依執行順序）

| # | 項目 | 狀態 | 阻塞於 | 一句話 |
|---|------|------|--------|--------|
| 1 | **A-1 裁示**：booked finalist 的凍結 artifact 已遺失 | 🟠 | **人** | 會動到帳本語義，我不自行決定 |
| 2 | **Q6-RL 裁示**：RL 要不要強制覆蓋下市尾端 | 🟠 | **人** | 要改 episode 取樣的硬參數，是研究決策不是 bug 修 |
| 3 | **artifact 落地路徑**：改到 repo 內受控路徑 | 🟡 | 無 | 不論 A-1 選哪個都要做，避免下一個 finalist 重蹈覆轍 |
| 4 | **A3 T1-smoke**：小樣本 readiness 演練 | 🟡 | 無 | 五張表先跑通、不碰 hold-out、不等 G0 |
| 5 | **A4 S1**：禁空納入 tradability sidecar | 🟡 | 無 | 阻塞任何 short 候選進 finalist |
| 6 | **A5 A1-enrich**：單標的 `signals(df)` 支援 enrich | 🟡 | 無 | 「finalist 採用新資料源」時的 T3 前置 |
| 7 | **G0 對帳**：broker 兩階段回補/materialize | ⏳🔴 | FinMind 回補 | 只擋 T2/T3 正式結論，不擋 1–6 |
| 8 | **T1 正式通過**（含重凍 all-source universe） | 🔴 | G0 | 重凍同時解掉 F-1／R-1 兩個指紋缺口 |
| 9 | **T2 select-only A/B** | 🔴 | T1 | 產出唯一 finalist 候選，不用 hold-out 選特徵 |
| 10 | **T3 單次 hold-out verdict** | 🔴 | T2 | 凍結在先、裁決在後，只跑一次 |
| 11 | Backlog（分鐘資料／停牌時間軸／聚合顆粒） | 🟡 | — | 低優先、高難度 |

**兩軌**：#1–#6 是軌道 A，完全不等分點回補，可與 `finmind_broker_backfill.sh` 併行；
#7–#10 是軌道 B，G0 收斂後直接接上，不用再等修正。

---

# 需人裁示（我不自行決定）

## 1 — A-1：booked finalist 的凍結 artifact 已遺失 🟠

- **實測（2026-08-21）**：`lgbm_pc_modreg_v3` 的 `lgbm.joblib`／`artifact.json` 只存在於已被清除的
  scratchpad；全機 `find / -name lgbm.joblib` = **0 筆** → **U2 re-verify 無法再重跑**。
- **還在的**：訓練 recipe `invest_ml/train/finalist_pc_modreg.py`（`SEED=7`、CFG 固定、
  `HORIZON_BARS=10`、FEATS 寫死）＋ U2 裁決報告數字＋ online-FDR 帳本記錄。
- **關鍵限制**：chip 已補下市股，現在重訓得到的**不是原 bytes、也不是原資料**，只能算「同 recipe 的新模型」。
- **選項**：
  - ① 接受 booked verdict 以「文件＋帳本＋recipe」存證，不追求 bit-identical replay；
  - ② 用 recipe 在凍結宇宙上重訓 `lgbm_pc_modreg_v4`，**當新 trial 記帳**（不繼承 v3 的 booked 狀態）；
  - ③ 兩者都做（①存證、②另開 trial）。
- **出處**：[`docs/07 §一 A-1`](./docs/07-缺料與阻塞問題.md)。

## 2 — Q6-RL：RL 訓練要不要強制覆蓋下市尾端 🟠

- **現況（2026-08-25 實測）**：`PanelEpisodeSampler` 的「只留最長 run」結構缺陷已修（改成保留所有
  長度 ≥ `min_length` 的 segments，usable bars 82,134 → 197,164、`n_segments=1341`），但
  **TRAIN 內真下市 15 檔保留到最後一根 in-range bar 仍是 `0/15`**（改前也是 0/15）。
- **診斷**：15 檔中 8 檔有合格 segments 但最後一段距最後 in-range bar 差 10–864 根；另 7 檔沒有任何
  長度 ≥40 的合格 segment。卡點是 `EPISODE_LEN=(40,120)` 下限、特徵 finite 條件、`max_bar_return=0.25`
  的資料洞 guard——**三個都是刻意設的品質閘門，放寬它們是研究決策**。
- **選項**：① 維持現狀，接受 RL 支線不覆蓋下市尾端並寫進限制（監督式路徑已由裁判端 terminal-fill 解決）；
  ② 對尾端 segment 放寬 `EPISODE_LEN` 下限；③ 為 terminal tail 做特殊抽樣。②③ 都要另配測試。
- **明確不做**：在 invest_ml 尾端補合成 `exit_mask=True`——救不回裁判邊界丟掉的 event，且把裁判責任
  偷渡進 ML repo。
- **出處**：[`docs/05 §Q-6`](./docs/05-模型.md)、[`docs/07 §一 Q-6-impl`](./docs/07-缺料與阻塞問題.md)。

---

# 軌道 A · 不等分點回補，現在就能做

## 3 — artifact 輸出路徑改到 repo 內 🟡

- **為什麼**：A-1 的根因是 artifact 落在 scratchpad。`runs/` 已被 gitignore → 需另訂 `artifacts/`
  或一個 repo 外的固定路徑，並在 `train/artifact.py` 與各 finalist driver 統一。
- **DoD**：新 artifact 一律落在受控路徑；路徑寫進 artifact metadata；測試釘住預設不落 `/tmp`。

## 4 — A3 T1-smoke：小樣本 readiness 演練 🟡（不碰 hold-out）

- **依賴**：無（A0/A1 已完成）；**不等 G0**。
- **步驟**：取凍結宇宙子集（broker 已覆蓋的 200 檔中抽樣）→ `build_panel` → `enrich_panel` →
  `build_features(full_feature_spec())` → 監督式訓練器跑一輪，把 T1 的每張表先產出來、確認流程可機械檢查。
- **DoD**：manifest／coverage／NaN／strict leakage audit／boundary warm-up 五張表都跑得出來；
  寫入 `invest_ml/train/ledger.py` 的 TrialLedger（`hold-out look flag=false`、`booked=false`）；
  **不碰 hold-out**。

## 5 — A4 S1：禁空納入 tradability sidecar 🟡（非 X）

- **現況**：`SupervisedSignalModel(direction="short")` 仍套 long-side `tradability_mask()`。
- **步驟**：用 `short_suspension_mask` 把禁空區間接進 `tradability.py` 的 action mask（空方 gate）。
- **DoD**：短單可交易性 gate 納入禁空；測試覆蓋；**不進 X 特徵**（是 sidecar）。

## 6 — A5 A1-enrich：單標的 `signals(df)` 支援 enrich 🟡

- **依賴**：無資料依賴；是「T2 finalist 採用新資料源」時的 T3 前置。
- **步驟**：`SupervisedSignalModel.signals(df)` 在單標的裁決時也套 `enrich_panel`（或等效單標的版），
  使凍結 artifact 能在 hold-out 重建每一個新特徵欄。
- **DoD**：`test_adjudicate_smoke` 擴充：帶新特徵的 finalist 能在單標的路徑重現訓練時的 X；
  否則 artifact 明確聲明 panel-mask only。

---

# 軌道 B · 需等分點回補收斂（G0）

## 7 — G0：broker 兩階段回補/materialize 對帳閘門 ⏳🔴

- **狀態（實測 2026-08-25 12:05）**：
  - ① **FinMind 原始回補：仍在跑**（`finmind_to_db.py --datasets trading_daily_report`，workers=4）。
    log 最後進度 `done=2539, todo=291/2830`（分母因 `--end` 推進到 2026-08-25 而由 2647 變 2830）；
    08-21 是 1840/2647 → 四天推進約 700 檔，**ETA 約 2026-08-27，信心中等**。
  - ② **feather materialize：停在上一輪**。`data/tw_stock/1d/broker/` 共 1996 檔、最新 mtime
    仍是 2026-08-20 19:19；與 `universe/tw_long_tb_v1.json` 成員**交集 200/300、缺 100 檔**（未變動）。
- **流程**：① 完成後**必須重跑一次 materialize**，否則新回補的標的不會出現在 feather；
  並針對回補失敗（前次 `err=50`，約 2.7%）補跑一輪確認殘餘錯誤。
- **完成判準**：只以 frozen universe 成員交集 **300/300** 判定，不用「`broker/` 檔數穩定」判定。
- **DoD**：
  - ⏳ 64 分區 row count/hash。
  - ⏳ frozen universe 300 檔的 broker coverage 達 300/300。
  - ⏳ 缺檔 symbol 清單（現況缺 100 檔）。
  - ⏳ broker feature 的最早／最晚日期。
  - ⏳ 全覆蓋的 `broker_top15_net == buy - sell` 對帳。
  - ⏳ 至少 2 檔 real-symbol `enrich_panel` smoke（含 2330 與一檔中小型股）。
  - ✅ `load_broker` 抽樣對帳已過：2330（1228 rows）／2353（1232 rows），2021-06-30 ~ 2026-07-27，`bad_rows=0`。
- **證據來源**：log `/home/willy/code/invest_lab/data/finmind/logs/trading_daily_report.log`；
  feather 根 `/home/willy/code/invest_lab/data/tw_stock/1d/broker/`。
- **生死線**：G0 對帳通過才標 done；軌道 A 與 T1-smoke 不必等，**T2/T3 正式結論與 booked verdict 必須等**。

## 8 — T1：資料/特徵 readiness gate（正式通過）🔴

- **依賴**：軌道 A ＋ G0（全宇宙 coverage）。A3 已把流程跑通，這裡只是換成全宇宙、全來源。
- **第一步（G0 收斂後立刻做）**：用
  `freeze_universe(..., manifest_sources=ALL_SOURCES, manifest_global_files=GLOBAL_FILES)` **重凍一版
  universe**（成員仍由 price∩chip 決定，只把指紋範圍擴到 10 個來源＋industry 兩檔）。
  **不要在 G0 之前重凍**——broker materialize 完成當下必然失敗，重凍要跟 T1 同一時點。
  這一步同時關掉兩個既有缺口：
  - **F-1**：`finalist_pc_modreg.py`（第七支 driver）尚未 `verify_data=True`、仍走 `build_panel`，
    在此一併接上 U3 三契約；
  - **R-1**：現行 `tw_long_tb_v1.json` 只指紋 price+chip，revenue/財報/分點 feather 被重建時
    `full_feature_spec()` 會安靜換掉 feature matrix。
- **DoD**：all-source manifest（訓練/裁決啟動時 `verify_data=True` fail closed）／coverage table／
  NaN table／strict leakage audit／boundary warm-up policy／**不碰 hold-out**；每個 readiness command
  都寫入 TrialLedger（feature spec hash、universe hash、data manifest hash、split、label spec、
  cost spec、hold-out look flag=false、booked=false），**無 ledger entry 不產 artifact**。

## 9 — T2：select-only A/B（新來源與 exit/cost 候選比較）🔴

- **依賴**：G0＋T1。
- **步驟**：同宇宙/同列/同超參，只用 train/select 或內部 rolling validation 比較：`price_chip` baseline、
  新 feature blocks（含 `director_*`，比照日頻籌碼欄處理）、exit-managed／成本校準 variant、
  label horizon 對齊 variant（`10 bars train / 21D adjudicate` vs `21D-equivalent train / 21D adjudicate`；
  若刻意維持不對齊要寫出原因）。
- **DoD**：A/B 表（勝率、換手、成本敏感度、feature block 貢獻）；每個 trial 記錄七個 hash/旗標；
  產出**唯一** finalist 候選；必須寫入 TrialLedger。
- **生死線**：T2 是 select-only；hold-out 只留給 T3 的單次 finalist verdict。
- **若 G0 嚴重落後**：可先跑「不含 broker block」的 T2，但每個 trial 必須在 ledger 標明 feature block 集合，
  broker 到齊後的重跑**算新 trial、不得覆蓋舊紀錄**（否則是靜默 multiple testing）。

## 10 — T3：finalist 凍結 + 單次 hold-out verdict 🔴

- **依賴**：T2 產出唯一 finalist；若用到新資料源，先完成 A1-enrich（#6）或改用 precomputed panel masks。
- **步驟**：候選定案 → 凍結 artifact → `adjudicate_external_signal_pooled` 在 hold-out 做單次裁決。
- **DoD**：
  - artifact 含 model/scaler/threshold/feature spec/universe/data manifest/split/label/cost/trial id，
    **並寫入 terminal-fill 開關**（Q-6：`terminal_fill` 目前只釘在 provenance manifest，
    等這裡產生新 artifact 時一併落進 cost/label spec）。
  - 輸出 `p_value`、matched-N null、gross/net 成本敏感度表（10/30/50/75/100 bps）、signal overlap/Jaccard。
  - 若過且正交 → 進 online-FDR family `ext::tw_long_tb::2022-2023` 記帳；更新 `docs/05`、`docs/06`。
  - 必須寫入 TrialLedger，無 ledger entry 不產 artifact。
- **生死線**：凍結在先、hold-out 裁決在後；只能跑唯一 finalist 的單次 hold-out verdict。

---

## 11 — Backlog（低優先／高難度）

- 盤中/分鐘資料、停牌明確時間軸（`docs/07` 缺-分鐘／缺-停牌）。
- 借券/集保/分點更細顆粒（現為聚合代理：借券成交非餘額、集保大戶比率、分點 top-15）——需回上游重匯。

---

## 已完成（一行指路，細節見 git log 與 docs）

| 項目 | 完成 | 指路 |
|------|------|------|
| **P-0d** chip 補齊下市股（feather 2303→3304） | 2026-08-20 | [`docs/02`](./docs/02-資料源與資料現況.md) |
| **六個新來源 loader**＋`enrich_panel`＋`full_feature_spec()` | 2026-08-20 | [`docs/04`](./docs/04-特徵.md) |
| **U1** 凍結研究宇宙 `universe/tw_long_tb_v1.json`（300 檔、31 檔下市） | 2026-08-20 | `feature/universe.py`、`tests/test_universe.py` |
| **U2** 舊 booked verdict 在凍結宇宙重驗、未翻盤（p=0.00020、lift +0.33%、net@0.5% +0.25%） | 2026-08-20 | [`docs/06 §二`](./docs/06-測試與裁決摘要.md) |
| **P-3** 籌碼欄位揭露時點結案（全在 `daily_chip`、`data_lag` 皆 1 bar、全域 `.shift(1)` 即正確） | 2026-08-21 | [`notes/p3-籌碼欄位揭露時點.md`](./notes/p3-籌碼欄位揭露時點.md) |
| **A0/C1** 八條程式修正（leakage `equal_nan`、artifact 路徑必填、fail-closed frames、成本三分家、all-source manifest＋universe 雜湊驗證、每日來源缺值語義、broker/lending integration test、scaler 嚴格 JSON） | 2026-08-21 | [`notes/reviews/2026-08-20-docs-and-code-review.md`](./notes/reviews/2026-08-20-docs-and-code-review.md) |
| **U3** 六支 train/eval 入口統一讀凍結宇宙＋`verify_data=True`＋`require_complete()` | 2026-08-24 | `train/universe_input.py`、`tests/test_universe_entrypoints.py` |
| **Q-6-impl ②** `tradability_mask` 加 `zero_volume` hard gate | 2026-08-25 | `tests/test_tradability.py` |
| **Q-6-impl ①** 裁判端 terminal-fill（invest_lab，opt-in、observed/null 同一開關、預設路徑逐位元不變） | 2026-08-25 | invest_lab `docs/research-workflow-v3/external-signal-adjudication.zh-TW.md`、`tests/test_q6_terminal_fill_seam.py` |
