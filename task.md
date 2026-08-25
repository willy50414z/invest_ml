# invest_ml 後續執行計畫（task.md）

> 建立於 2026-08-20（2026-08-24 更新：U3 六支 train/eval 入口一致化完成；**改成兩軌排序**，不等分點回補的修正一律前移）。
> 權威文件：未解問題見 [`docs/07`](./docs/07-缺料與阻塞問題.md)、跨檔 TODO 排序見 [`docs/README`](./docs/README.md)。
> **每完成一項就更新對應 docs 並在此打勾/移除**（CLAUDE.md/AGENTS.md 的文件同步鐵律）。

## 現況快照（起點）

- ✅ chip 補齊下市股（feather 2303→3304，P-0d 解除）。
- ✅ 六個新來源 loader：財報/除權息（public）＋借券/集保/禁空/分點（finmind）。
- ✅ 特徵層：`align_pit`/`align_by_date`（invest_lab.indicators）＋ `enrich_panel`＋`full_feature_spec()`
  （10 個新 stationary 特徵）。測試 invest_ml 219 綠。
- ✅ **U1 凍結研究宇宙**：`universe/tw_long_tb_v1.json`（300 檔、雜湊已釘）；量到 31/300 為下市股（~10% 漂移）。
- ✅ **U2 舊 booked verdict 重驗完成且未翻盤**：凍結宇宙上 `lgbm_pc_modreg_v3` 維持穩健，p=0.00020、
  gross lift +0.33%、net@0.5% +0.25%；帳本不動作。
- ✅ **Q-6 裁判端 terminal-fill 已落地（2026-08-25，invest_lab）**：opt-in `terminal_fill=`，observed／null 同一開關，
  預設關閉且預設路徑逐位元不變；既有 booked verdict 未重跑、帳本不動作。
- ✅ **P-3 結案、Q-6 已裁定（2026-08-21）**：三組籌碼欄位都在 `public.daily_chip`，董監持股/質押依規定
  每月 15 日前提供 → **與其它籌碼欄一樣視為每日盤後資料**，全域 `.shift(1)` 即可，無殘留待辦；
  下市股「用最後一根收盤價平倉」，invest_ml 側已完成零量 hard gate 與 RL sampler 多 segment 修正；
  殘留 `Q-6-impl`（裁判端 terminal-fill）。
- ⏳ **分點兩階段回補/materialize 未閉合，詳見 G0**（raw 1840/2647、materialize 覆蓋 200/300）—— 只擋
  **T2/T3 全宇宙正式結論**，不擋軌道 A 的任何一項。
- ❌ 新特徵**尚未進 finalist**、未裁決；下一次正式結論必須先通過 軌道 A ＋ G0 ＋ T2。
- ✅ **A0／C1 八條程式修正已完成（2026-08-21）**：leakage `equal_nan`、artifact 路徑必填、loader fail-closed、
  成本顯示三分家、all-source manifest＋universe 資料雜湊驗證、每日來源缺值語義、broker/lending integration test、
  scaler 嚴格 JSON。`pytest` 219 綠。
- ✅ **U3 已完成（2026-08-24）**：六支 train/eval driver 統一讀 `universe/tw_long_tb_v1.json`、
  無條件 `verify_data=True`，逐檔載入走 `load_universe_frames(..., min_bars=0).require_complete()`；
  動態 universe 只剩 `UNIVERSE_DYNAMIC_N` diagnostic mode。研究套件預設收集 288 條；Q-6 invest_ml 側完成後為 302 條。
- 🟠 **新發現 A-1**：booked finalist 的凍結 artifact 已隨 scratchpad 消失（全機 0 筆），U2 無法 replay，需裁示。
- 📝 本次 review 來源：[`notes/reviews/2026-08-20-docs-and-code-review.md`](./notes/reviews/2026-08-20-docs-and-code-review.md)。

## 執行順序（兩軌）

| 軌 | 內容 | 依賴分點回補？ |
|---|---|---|
| **A（現在就做）** | ~~`C1` 程式修正~~（✅ 完成）→ ~~`U3`~~（✅ 完成）→ `Q-6-impl`（裁判端 terminal-fill ✅ 2026-08-25、零量 gate ✅；只剩 RL 尾端）→ `T1-smoke` → `S1` → `A1-enrich`；另有 `A-1` 待裁示 | ❌ 完全不需要 |
| **B（等 G0）** | `G0` 對帳 → `T1` 正式通過 → `T2` select-only → `T3` 單次 hold-out verdict → docs 同步 | ✅ 需要 broker 覆蓋 300/300 |

軌道 A 全部可以在 `finmind_broker_backfill.sh` 跑的同時完成；G0 收斂後直接進軌道 B，不用再等修正。

---

# 軌道 A · 不等分點回補，現在就能做

## A0 — C1 程式修正（✅ 2026-08-21 完成，八條全數落地）

> 來源：[`notes/reviews/2026-08-20-docs-and-code-review.md`](./notes/reviews/2026-08-20-docs-and-code-review.md)。
> 這批是「跑任何正式實驗前，工具本身要先可信」的修正，**不碰任何資料閘門**。
> 全部有測試覆蓋；`pytest` 219 綠（原 199）；`docs/07` 對應列已移除。

| # | 修正 | 落點 | 測試 |
|---|------|------|------|
| C1-1 | leakage audit 比較 scaler 參數改 `equal_nan=True`（`_params_match`）——train 段全 NaN 的合法欄位（如 2021-06 才開始的分點）不再被誤判 critical leak；全樣本污染仍照抓 | `feature/leakage.py` | `test_leakage_audit.py`：`test_all_nan_train_column_is_not_a_leak`、`test_full_sample_fit_still_flagged_with_late_source` |
| C1-2 | `ARTIFACT_DIR` **改必填、無預設**，缺 env 或缺 `artifact.json`/`lgbm.joblib` 直接 `SystemExit`（exit 1） | `train/reverify_pc_modreg.py` | 手測兩種失敗路徑（見 A-1） |
| C1-3 | 新增 `train/frames.py`：`load_universe_frames` 只捕捉 `DataGapError`，把缺檔（**致命**）與「載入窗內沒有 bar」（下市/晚上市，**合法**）分開；`require_complete(allow_missing=…)` 沒有明確 allowlist 就 raise `UniverseCoverageError`。reverify 與 rl_train 的 `except Exception: continue` 迴圈全數換掉 | `train/frames.py`、`reverify_pc_modreg.py`、`rl_train.py` | `tests/test_frames.py`（6 條，含非 `DataGapError` 必須往外拋） |
| C1-4 | 報表拆成三個數：`gross avg_return`／`expectancy@5bps/side`（invest_lab 自己扣的）／`canonical net@0.5% = observed − 0.005`，不再用一個 `net@0.5%` 標籤蓋掉 gross | `reverify_pc_modreg.py` | 顯示層，隨 driver 手測 |
| C1-5 | manifest 可指定來源：新增 `ALL_SOURCES`(10 個 per-symbol 源)＋`GLOBAL_FILES`(industry 兩檔)，`build_data_manifest(sources=, global_files=)`；universe artifact 記 `manifest_sources`；新增 `verify_universe_data()`＋`load_universe(verify_data=True)`，資料變動 raise `UniverseDataMismatch`。**預設仍是 price+chip → 既有 `tw_long_tb_v1.json` 雜湊 byte-identical（已實測）**；reverify 啟動即驗證（`ALLOW_DATA_DRIFT=1` 才放行） | `feature/audit.py`、`feature/universe.py`、`reverify_pc_modreg.py` | `test_universe.py` +5 條（含「members 不變但 lending feather 被重建」的正是 C1-5 情境） |
| C1-6 | 每日來源缺值語義定案：以每檔每源 `[首列,末列]` 為覆蓋區間，**區間內**缺列＝零活動（`lending_txn_volume`/`broker_top15_net` 補 0；`lending_txn_fee_w` 無成交＝NaN），**區間外**＝NaN 未知；另出 `lending_observed`/`broker_observed` 旗標當 **sidecar 診斷、不進 X**（它近乎純日期指標） | `feature/enrich.py` | `test_enrich.py` +4 條 |
| C1-7 | 補 broker/lending 的真實 `enrich_panel` integration test：3 檔跨 2021-06 覆蓋起點，assert 每個特徵的非 NaN 覆蓋率門檻，並驗 C1-6 契約在真資料上成立（覆蓋前 NaN、覆蓋後旗標非 NaN） | `tests/test_enrich.py` | `test_real_enrich_covers_broker_and_lending` |
| C1-8 | scaler JSON 改嚴格 JSON：NaN → `null`（讀回為 NaN）、`allow_nan=False`、±inf 直接 `ScalerError` | `feature/normalize.py` | `test_feature_m_series.py` +2 條 |

**A0 產生的後續**（已併入下游項目，不另開軌）：

1. **frozen universe 目前只指紋 price+chip** → 併入軌道 B 的 T1：G0 收斂後（broker feather 會整批更新），
   用 `manifest_sources=ALL_SOURCES, manifest_global_files=GLOBAL_FILES` **重凍一版 universe**，
   `full_feature_spec()` 的實驗才真的被雜湊釘住。**不要現在重凍**——那會在 materialize 完成當下必然失敗，
   重凍要跟 T1 同一個時點。

## A-1 — booked finalist 的凍結 artifact 已遺失（🟠 需裁示）

- **實測（2026-08-21）**：`lgbm_pc_modreg_v3` 的 `lgbm.joblib`／`artifact.json` 只存在於前一個 session 的
  scratchpad（`/tmp/claude-1000/.../artifact_v3`），該目錄已被清除；全機 `find / -name lgbm.joblib` = **0 筆**。
  → **U2 re-verify 無法再重跑**（C1-2 之所以要 fail loudly，正是因為這條路徑早就不存在了）。
- **還在的**：訓練 recipe `invest_ml/train/finalist_pc_modreg.py`（註明「與 booked 訓練半段相同」，
  `SEED=7`、CFG 固定、`HORIZON_BARS=10`、FEATS 寫死）＋ U2 裁決報告數字＋ online-FDR 帳本記錄。
- **關鍵限制**：chip 已補下市股，**現在重訓得到的不是原 bytes、也不是原資料**，只能算「同 recipe 的新模型」。
- **需裁示的選項**（我不自行決定，會動到帳本語義）：
  ① 接受 booked verdict 以「文件＋帳本＋recipe」存證，不追求 bit-identical replay；
  ② 用 recipe 在凍結宇宙上重訓一版 `lgbm_pc_modreg_v4`，**當新 trial 記帳**（不繼承 v3 的 booked 狀態）；
  ③ 兩者都做（①存證、②另開 trial），並把 artifact 落到 repo 內受版本控管的路徑而非 scratchpad。
- **不論選哪個都要做的**：artifact 輸出路徑改成 repo 內（`runs/` 已被 gitignore → 需另訂 `artifacts/` 或
  外部固定路徑），避免下一個 finalist 重蹈覆轍。

## A1 — U3：所有訓練/評估入口統一使用 frozen universe（✅ 2026-08-24 完成）

- **依賴**：U1/U2 已完成（無資料依賴）。
- **背景**：各 train script 的區域 `build_universe()` 仍動態算 `both[:300]`。
- **已改檔案**：
  - `invest_ml/train/rl_train.py:71`
  - `invest_ml/train/b2_xgb_pc_v0.py:111`
  - `invest_ml/train/b2_sector_redo_v0.py:108`
  - `invest_ml/train/b2_short_side_v0.py:81`
  - `invest_ml/train/b3_m4_hybrid.py:77`
  - `invest_ml/train/revenue_signal.py:47`
- **完成內容**：全部改讀 `universe/tw_long_tb_v1.json`；動態 universe 僅保留為顯式 `UNIVERSE_DYNAMIC_N`
  diagnostic mode。載入清單一律 `load_universe(..., verify_data=True)`（C1-5），資料漂移即
  `UniverseDataMismatch`；逐檔載入一律走 `train/frames.py` 的
  `load_universe_frames(..., min_bars=0).require_complete()`（C1-3），六支原始碼已無
  `except Exception: continue`。
- **測試**：新增 `tests/test_universe_entrypoints.py`，釘住六支預設路徑不走動態 universe、`ALLOW_DATA_DRIFT`
  不會關掉驗證、動態 mode 必須顯式設定，以及吞例外載入迴圈已消失。

## A2 — `Q-6-impl`：下市股 terminal outcome 落地（🟡，三項中兩項完成，只剩 RL 尾端）

- **裁定（2026-08-21）**：日線已補到下市日；退場報酬**用最後一根收盤價平倉**。證據與 31 檔 terminal
  outcome 表見 [`notes/q6-下市股terminal-outcome.md`](./notes/q6-下市股terminal-outcome.md)。
- **既有 booked verdict 不受影響**（已量化）：holdout 內只有 `1507`/`1258` 兩檔下市、受影響 ≤28 根、
  terminal-fill 報酬平均 +0.06% / -0.04% → 不可能翻盤，帳本不動作。
- **待辦**：
  1. ✅ **裁判端 terminal-fill（2026-08-25 完成，落在 invest_lab）**：`compute_outcomes`／
     `_exit_managed_outcomes`／`build_return_pool`／`build_exit_managed_pool` 全部加上 opt-in
     `terminal_fill=`；`adjudicate_external_signal`(_pooled)、`adjudicate_signal_files`、CLI
     `--terminal-fill` 由**同一個參數**推導 observed 與 null，不可能單邊補。
     - **觸發條件是「序列真的結束」**：逐檔判準 `_is_terminal_segment`＝該 frame 在裁決窗內就沒有下一根。
       還在交易的標的（frame 延伸到窗外）完全不受影響，窗尾照舊丟棄——否則等於幫整籃標的無中生有短持有期。
     - **不補序列中間的日曆洞**（wall-clock horizon 落在非交易日仍丟棄，那是 gap 不是下市）；
       **最後一根上的進場仍丟棄**（沒有下一根，報酬無從定義）。
     - **出場管理型**：時間停損那根改成最後一根，走法不變（障礙在截短窗內先觸發仍是障礙贏）。
     - **預設 `False`、預設路徑逐位元不變**：實測 3600 組 old-vs-new 輸出全等（wall-clock／bar-count、
       多空、障礙／出場訊號、含中間洞的序列）。invest_lab 新增 `tests/test_adjudicate_terminal_fill.py`（14 條，含檔案層／verdict.json 存證），
       全套件 2532 綠（既有 11 個失敗與裁判無關、數量未變）。
     - **invest_ml 側**只做轉發與存證：`adjudicate_masks`／`adjudicate_masks_pooled` 加 `terminal_fill=`，
       並把 `terminal_fill`／`terminal_filled`／`terminal_symbols` 釘進 provenance manifest params；
       pooled 若整籃都被判為 terminal 會發 `UserWarning`（代表 frame 被事先切到窗，量到的是窗邊界不是下市）。
       新增 `tests/test_q6_terminal_fill_seam.py`（6 條）。
     - **沒有重跑任何裁決、沒有產生任何 verdict**，帳本不動作。
  2. ✅ **`tradability_mask` 加 `volume == 0` hard gate**（2026-08-25 完成）：
     新增 `zero_volume` 具名旗標，定義為「沒有正成交量」（0/NaN/負值皆擋），無條件 AND 進 `tradable`；
     `volume` 缺欄 fail loud。真實資料測試釘住 `1592` 尾端 157 根、`1507` 尾端 5 根、`1258` 尾端 6 根
     停牌平移 bar 不可交易。
  3. 🟠 **RL reward / sampler 尾端查證與修正**（2026-08-25：查證完成、結構缺陷已修，但**目標未達成**）：
     `env.py` / `gym_env.py` / `rl_train.py` 已是 close-to-close reward 且 `settle_on_done=True`，未改；
     修正 `PanelEpisodeSampler` 從每檔只保留單一最長 usable run，改為保留所有長度 ≥ `min_length` 的 segments，
     並新增 `segments()` introspection。full-universe 探針：before `total_usable_bars=82134`、after
     `n_segments=1341` / `total_usable_bars=197164`；TRAIN 內真下市 15 檔仍 `0/15` 到最後 in-range bar，
     殘留原因是 `EPISODE_LEN=(40,120)`、特徵 finite 條件與 `max_bar_return` guard，詳見 [`docs/05`](./docs/05-模型.md)。
- **DoD**：第 1、2 項完成並測試綠（invest_ml 308 綠、invest_lab 2532 綠）；整體 A2 尚未關閉，只剩第 3 項
  （RL 尾端覆蓋，需設計決策）。terminal-fill 開關目前釘在 provenance manifest；**寫進 artifact 的
  cost/label spec 留到 T3 產生新 artifact 時一併落**（現在沒有新 artifact 可寫）。
- **已知偏差留底（依裁定不處理）**：崩跌型下市股（`1807` 末價 0.19、`1606` 0.70）真實清算價常 ≈ 0，
  用最後收盤價平倉會高估退場報酬；影響全在 2020 以前、不在現行 holdout。

## A3 — T1-smoke：小樣本 readiness 演練（🟡，不碰 hold-out）

- **依賴**：A0/A1（要先有可信的 universe 載入與 leakage audit）；**不等 G0**。
- **步驟**：取凍結宇宙子集（broker 已覆蓋的 200 檔中抽樣）→ `build_panel`→`enrich_panel`→
  `build_features(full_feature_spec())` → 監督式訓練器跑一輪，把 T1 的每張表先產出來、確認流程可機械檢查。
- **DoD**：manifest／coverage／NaN／strict leakage audit／boundary warm-up 五張表都跑得出來；
  寫入 `invest_ml/train/ledger.py` 的 TrialLedger（`hold-out look flag=false`、`booked=false`）；
  **不碰 hold-out**。正式 T1 通過條件見軌道 B。

## A4 — S1：禁空納入 tradability sidecar（🟡，非 X）

- **依賴**：無資料依賴；不阻塞 long-only 路線，但阻塞任何 short 候選進 finalist。
- **現況**：`SupervisedSignalModel(direction="short")` 目前仍套 long-side `tradability_mask()`。
- **步驟**：用 `short_suspension_mask` 把禁空區間接進 `tradability.py` 的 action mask（空方 gate）。
- **DoD**：短單可交易性 gate 納入禁空；測試覆蓋；**不進 X 特徵**（是 sidecar）。

## A5 — A1-enrich：單標的 `signals(df)` 支援 enrich（🟡，可提前實作）

> 原編號 `A1`，為免與本軌 `A1(U3)` 混淆，改稱 `A1-enrich`。

- **依賴**：無資料依賴（用小樣本即可開發）；是「T2 finalist 採用新資料源」時的 T3 前置。
- **步驟**：`SupervisedSignalModel.signals(df)` 在單標的裁決時也套 `enrich_panel`（或等效單標的版），
  使凍結 artifact 能在 hold-out 重建每一個新特徵欄。
- **DoD**：`test_adjudicate_smoke` 擴充：帶新特徵的 finalist 能在單標的路徑重現訓練時的 X；否則 artifact
  明確聲明 panel-mask only。

---

# 軌道 B · 需等分點回補收斂（G0）

## G0 — broker 兩階段回補/materialize 對帳閘門（🔴，阻塞 T2/T3 正式結論）

- **狀態（實測 2026-08-21）**：
  - ① **FinMind 原始回補：進行中**。`finmind_broker_backfill.sh` → `finmind_to_db.py --datasets trading_daily_report`，
    log `/home/willy/code/invest_lab/data/finmind/logs/trading_daily_report.log` 最後進度
    `progress 1840/2647 done_this_run=1790 err=50`；ETA 估計約 2026-08-27，信心中等（前提是 rate-limit
    不再惡化）。
  - ② **feather materialize：上一輪已結束，尚未涵蓋全宇宙**。資料根
    `/home/willy/code/invest_lab/data/tw_stock/1d/broker/`；上一輪最新檔 `9962.feather` mtime
    2026-08-20 19:19，180 秒實測檔數 1996 → 1996。1996 已超過「1050 全量」與「300 宇宙」兩個分母，
    但與 `universe/tw_long_tb_v1.json` 的實際成員交集只有 200/300，缺 100 檔。
- **新增流程**：① 完成後**必須重跑一次 materialize**，否則新回補的標的不會出現在 feather。
- **完成判準**：原本「`broker/` 檔數穩定」作廢；G0 只以 `universe/tw_long_tb_v1.json` 成員交集
  **300/300** 為 broker coverage 通過條件（現況 200/300、缺 100 檔）。
- **補跑子項**：① 結束後需針對 `err=50`（約 2.7% 失敗）補跑一輪，並確認殘餘錯誤。
- **DoD**：
  - ⏳ 列出 64 分區 row count/hash。
  - ⏳ 列出 frozen universe 300 檔的 broker coverage，且交集達 300/300。
  - ⏳ 列出缺檔 symbol 清單（現況缺 100 檔）。
  - ⏳ 列出 broker feature 的最早／最晚日期。
  - ✅ `load_broker` 抽樣對帳已通過：2330（1228 rows）與 2353（1232 rows）皆為 2021-06-30 ~ 2026-07-27，
    `broker_top15_net == broker_top15_buy - broker_top15_sell` 全部成立，`bad_rows=0`。
  - ⏳ 完成全覆蓋的 `broker_top15_net == buy - sell` 對帳。
  - ⏳ 至少 2 檔 real-symbol `enrich_panel` smoke：含 2330 與一檔中小型股。
- **證據來源**：log `/home/willy/code/invest_lab/data/finmind/logs/trading_daily_report.log`；feather 資料根
  `/home/willy/code/invest_lab/data/tw_stock/1d/broker/`。
- **生死線**：G0 對帳通過才標 done；軌道 A 與 T1-smoke 不必等，T2/T3 正式結論與 booked verdict 必須等。

## T1 — 資料/特徵 readiness gate（正式通過）

- **依賴**：軌道 A 的 A0/A1/A2 ＋ G0（全宇宙 coverage）。A3 已把流程跑通，這裡只是換成全宇宙、全來源。
- **第一步（G0 收斂後立刻做，A0 留下的尾巴）**：用
  `freeze_universe(..., manifest_sources=ALL_SOURCES, manifest_global_files=GLOBAL_FILES)` **重凍一版
  universe**（成員仍由 price∩chip 決定，只是把指紋範圍擴到 10 個來源＋industry 兩檔）。現行
  `tw_long_tb_v1.json` 只指紋 price+chip，財報/分點 feather 被重建時 `full_feature_spec()` 會安靜換掉
  feature matrix。**不要在 G0 之前重凍**——broker materialize 完成當下必然失敗，重凍要跟 T1 同一時點。
- **DoD**：
  - all-source manifest（＝上面重凍的那份指紋，訓練/裁決啟動時 `verify_data=True` fail closed）。
  - coverage table。
  - NaN table。
  - strict leakage audit。
  - boundary warm-up policy。
  - 不碰 hold-out。
  - 每個 readiness command 都必須寫入 `invest_ml/train/ledger.py` 的 TrialLedger，欄位含 feature spec hash、universe hash、data manifest hash、split、label spec、cost spec、hold-out look flag=false、是否 booked=false；無 ledger entry 不產 artifact。

## T2 — select-only A/B：新來源與 exit/cost 候選比較

- **依賴**：G0＋T1（軌道 A 已完成）。
- **步驟**：同宇宙/同列/同超參，只用 train/select 或內部 rolling validation 比較：
  `price_chip` baseline、新 feature blocks（含 `director_*`，比照日頻籌碼欄處理）、exit-managed /
  成本校準 variant、label horizon 對齊 variant（`10 bars train / 21D adjudicate` 與
  `21D-equivalent train / 21D adjudicate`；若刻意維持不對齊，需寫出原因）。
- **DoD**：
  - train/select 或內部 rolling validation A/B 表（勝率、換手、成本敏感度、feature block 貢獻）。
  - 每個 trial 都記錄 feature spec hash、universe hash、data manifest hash、split、label spec、cost spec、hold-out look flag、是否 booked。
  - 產出唯一 finalist 候選。
  - 必須寫入 `invest_ml/train/ledger.py` 的 TrialLedger，無 ledger entry 不產 artifact。
- **生死線**：T2 是 select-only；hold-out 只留給 T3 的單次 finalist verdict。
- **若 G0 嚴重落後**：可先跑「不含 broker block」的 T2，但**每個 trial 必須在 ledger 標明 feature block 集合**，
  broker 到齊後的重跑算新 trial，不得覆蓋舊紀錄（否則是靜默 multiple testing）。

## T3 — finalist 凍結 + 單次 hold-out verdict

- **依賴**：T2 產出唯一 finalist 候選；若 finalist 用到新資料源，先完成 `A1-enrich` 或改用 precomputed panel masks。
- **步驟**：把入選候選定案 → 凍結 artifact → `adjudicate_external_signal_pooled`
  在 hold-out 上做單次裁決（matched-N p + 成本敏感度）。
- **DoD**：
  - artifact 須含 model/scaler/threshold/feature spec/universe/data manifest/split/label/cost/trial id。
  - 每個 trial 都記錄 feature spec hash、universe hash、data manifest hash、split、label spec、cost spec、hold-out look flag、是否 booked。
  - 輸出 `p_value`、matched-N null、gross/net 成本敏感度表（10/30/50/75/100 bps）。
  - 輸出 signal overlap/Jaccard。
  - 若過且正交 → 進 online-FDR family `ext::tw_long_tb::2022-2023` 記帳；更新 `docs/05`、`docs/06`。
  - 必須寫入 `invest_ml/train/ledger.py` 的 TrialLedger，無 ledger entry 不產 artifact。
- **生死線**：凍結在先、hold-out 裁決在後；T3 只能跑唯一 finalist 的單次 hold-out verdict。

---

## 已完成

### P-3 — 籌碼欄位揭露時點 ✅ 結案（2026-08-21）
- **答案**：董監持股/質押（`director_hold_ratio`/`director_pledge_ratio`/`director_shares`）、
  持股比率（`foreign|investment|dealer_hold_ratio`/`*_shares`）、主力（`top3_buy`/`top3_sell`）
  **全部在同一張 `public.daily_chip`**（→ `chip/<id>.feather`），沒有各自的表；該表只有
  `(company_id, date)`、**無 `announce_date`**。
- **裁定**：董監持股/質押依規定**每月 15 日前提供**，資料實測也是每月 16 日（逢假日順延）換值＝公告後
  首個交易日 → **與其它籌碼欄一視同仁，當每日盤後資料處理**，全域 `.shift(1)` 即可；
  `*_hold_ratio`/`*_shares`（與同日 `*_net_chg` lag-0 corr 0.77）與 `top3_*` 本來就是日頻盤後。
  **`data_lag` 全部 = 1 bar，不需 denylist、不需 per-feature lag、不需月頻特殊處理**，
  `full_feature_spec()` 使用前置解除。欄位級 PIT 表：
  [`notes/p3-籌碼欄位揭露時點.md`](./notes/p3-籌碼欄位揭露時點.md)。

### U1 — 凍結含下市股 chip 的新研究宇宙清單 ✅（2026-08-20）
- **依賴**：無。
- **產出**：`invest_ml/feature/universe.py`（`freeze_universe`/`load_universe`，content-addressed）
  ＋凍結清單 `universe/tw_long_tb_v1.json`（committed，300 檔、`combined_sha256=a7c2cda6…`、
  `members_sha256=4827d34d…`）＋`tests/test_universe.py`（7 綠）。
- **發現**：凍結 300 檔中 **31 檔為下市股**（末根價 < 2026-06），舊純存活 chip=2303 宇宙不含 →
  約 **10% 成員變動** → 舊 booked verdict 必須 U2 重驗。docs/07 §二、notes/資料稽核報表.md 已標舊/新 baseline。

### U2 — 舊 booked verdict 在新 baseline 重驗 ✅（2026-08-20）
- **依賴**：U1。
- **產出**：`invest_ml/train/reverify_pc_modreg.py`（載入凍結 `lgbm.joblib` sha `12da0c6a…`（不重訓）
  + `load_universe` → pooled matched-N，`mode="dry"`）＋`invest_ml/train/finalist_pc_modreg.py`
  （§13 訓練 recipe 收進 repo：決定性、可從零重建 artifact；訓在凍結宇宙故 hash 異於歷史 `12da0c6a`，設計如此）。
- **結果**：verdict **穩健、非存活者偏差假象**。凍結宇宙（含 31 檔下市股）上 n=2001/131 檔、observed +0.75%、
  null +0.42%、gross lift **+0.33%**（≥ 舊 +0.32%）、**p=0.00020**（舊 0.00010）、net@0.5% +0.25%。
  p 略升純因 n 變小（下市股在 holdout 貢獻少），edge 未衰減。**未翻盤 → 帳本不動作**。
- **DoD 完成**：數字已寫回 [`docs/06`](./docs/06-測試與裁決摘要.md) §二 + 裁決報告 §14。

---

## Backlog（低優先／高難度）

- 盤中/分鐘資料、停牌明確時間軸（docs/07，🔴/🟡）。
- 借券/集保/分點更細顆粒（現為聚合代理：借券成交非餘額、集保大戶比率、分點 top-15）——需回上游重匯。

---

## 建議執行順序

**軌道 A（現在）**：`C1 修正（A0，已完成）→ U3（A1，已完成）→ Q-6-impl（A2）→ T1-smoke（A3）→ S1（A4）→ A1-enrich（A5）`

**軌道 B（G0 收斂後）**：`G0 對帳 → T1 正式通過 → T2 select-only → T3 單次 hold-out verdict → docs 同步`
