# invest_ml 後續執行計畫（task.md）

> 最後整理：**2026-08-25**（U3 完成、Q-6 裁判端 terminal-fill 落地、A-1／Q6-RL 兩項裁決下達後重排）。
> 權威文件：未解問題見 [`docs/07`](./docs/07-缺料與阻塞問題.md)、跨檔 TODO 排序見 [`docs/README`](./docs/README.md)。
> **本檔只列「還沒做完的事」**；已完成的壓成一行指路，細節在 git log 與各 docs。
> 狀態：🔴 阻塞下游｜🟠 需人裁示｜🟡 可做、不阻塞｜⏳ 等外部資料收斂

## 現在站在哪裡

工具層已可信（A0/C1 八條、U3 六支入口、Q-6 零量 gate 與裁判端 terminal-fill 全部落地，
invest_ml `pytest` 382 綠、invest_lab 2532 綠）。**唯一 booked verdict 仍是
`lgbm_pc_modreg_v3`**（U2 在凍結宇宙上重驗未翻盤）。六個新資料源已接上特徵層但
**尚未進 finalist、尚未裁決**——下一次正式結論必須走完 軌道 A ＋ G0 ＋ T2 ＋ T3。

---

## 待辦總表（依執行順序）

| # | 項目 | 狀態 | 阻塞於 | 一句話 |
|---|------|------|--------|--------|
| ~~1~~ | ~~D1 裁決落地~~ | ✅ | — | 2026-08-25 `e902756`，309 綠 |
| ~~2a~~ | ~~D2a 帳本 provenance（本地）~~ | ✅ | — | 2026-08-25 `07adc51`，324 綠 |
| ~~2b~~ | ~~D2b registry 修補套用~~ | ✅ | — | 2026-08-25 已由人授權執行並驗證：統計欄逐欄未變、provenance 三處落地、重跑冪等 |
| ~~3~~ | ~~**artifact 落地路徑**：受控路徑＋**訊號序列一起存**~~ | ✅ | — | 2026-08-25 完成：`artifact.py` / `ledger.py` / `rl_train.py` 落地受控 `artifacts/`、hold-out mask 凍結與驗證後 provenance；監督式路徑實際接線留給 T3 |
| ~~4~~ | ~~**A3 T1-smoke**：小樣本 readiness 演練~~ | ✅ | — | 2026-08-25 完成：`invest_ml.train.t1_smoke` 15 檔確定性子集五張表全綠，`pytest` 361 綠；report `runs/t1_smoke/20260825T102010Z/report.json` |
| ~~5~~ | ~~**A4 S1**：禁空納入 tradability sidecar~~ | ✅ | — | 2026-08-25 完成：`attach_short_suspension()` 接上禁空區間，short mask 對缺檔未驗證 fail-closed；`pytest` 367 綠 |
| ~~6~~ | ~~**A5 A1-enrich**：單標的 `signals(df)` 支援 enrich~~ | ✅ | — | 2026-08-25 `2dad7c8`，382 綠；三道 fail-closed，零訊號不再是靜默失敗 |
| 7 | **G0 對帳**：broker 兩階段回補/materialize | ⏳🔴 | FinMind 回補 | 只擋 T2/T3 正式結論，不擋 1–6 |
| 8 | **T1 正式通過**（含重凍 all-source universe） | 🔴 | G0 | 重凍同時解掉 F-1／R-1 兩個指紋缺口 |
| 9 | **T2 select-only A/B** | 🔴 | T1 | 產出唯一 finalist 候選，不用 hold-out 選特徵 |
| 10 | **T3 單次 hold-out verdict** | 🔴 | T2 | 凍結在先、裁決在後，只跑一次 |
| 11 | Backlog（分鐘資料／停牌時間軸／聚合顆粒） | 🟡 | — | 低優先、高難度 |

**兩軌**：#2b、#5–#6 是軌道 A，完全不等分點回補，可與 `finmind_broker_backfill.sh` 併行；
#7–#10 是軌道 B，G0 收斂後直接接上，不用再等修正。

---

# 已裁決（2026-08-25，codex arbiter，兩輪討論）

裁決紀錄：`~/.aws/cli-agent-orchestrator/workflow-runs/rulings-20260825/ruling.md`。
第一輪兩題都給 ①；director 反駁後 codex 在 A-1 找出真正代價、在 Q6-RL 改口同意加測試。

## A-1 — booked artifact 遺失 → **決定：①（存證，不重訓補洞）**

- **不做 ②**：chip 已補下市股，recipe 重訓拿到的是新資料上的新模型，證明不了 v3 的原 bytes；
  拿去 hold-out 裁決還要再花一份 online-FDR alpha，而 price+chip 同 recipe 與既有 booked 訊號
  高度可能重疊。**下一份 alpha 留給 T2/T3 的唯一新 finalist。**
- **真正的代價（反駁後才浮出來，這才是 A-1 的重點）**：v3 的 **hold-out 訊號序列也沒了**——
  `runs/` 無 mask 檔、`trials.jsonl` 只存 verdict 摘要與 `model_sha256`、registry 只存 p 值與
  metrics、`freeze_artifact()` 固定的是 policy file 不是展開的 mask。
  → **T3 的 exact Jaccard vs v3 基準永久失效**（見 #10 的新規則）。
- **帳本怎麼處理**：統計欄位（`p_value`／`fdr_reject`／`verdict`／`fdr_alpha`／`family_size`）
  **一律不動**——v3 在 booking 當下確實通過 reproducibility gate，那是歷史事實。
  只補 provenance。alpha 已花掉、不退回。後續 online-FDR 的 merged-BH 計算**不受影響**
  （`fetch_denominator()` 只讀 p 值/reject/verdict/family_size）。
- **落地工作**：本地帳本與程式碼已完成（`07adc51`）；**registry 那一半剩 #2b**。

## Q6-RL — RL 要不要覆蓋下市尾端 → **決定：①（維持現狀，寫成限制）**

- **不放寬** `EPISODE_LEN=(40,120)` 下限、特徵 finite 條件、`max_bar_return=0.25`——
  這三個是**訓練品質閘門，不是資料正確性閘門**。放寬的副作用是 PPO 端的：episode termination
  變多 → GAE bootstrap 邊界變多、value function 的有效 horizon 變短、終局清算 reward 與成本
  在總回報中的權重被放大、reward scale 與原設計不一致。
- **不做 terminal-tail special sampling**：那是把「自然可交易 episode 分布」改成「為覆蓋稀有事件
  而重加權」，可以是新 RL 支線，不能包裝成 Q-6 bug fix。
- **投報率**：RL 支線沒有任何 booked verdict（`rl_maskppo_v0` dry p=0.00030、net@0.5% 僅 +0.12%），
  為 15 檔下市股動 PPO 訓練分布不合理。
- **明確不做（不變）**：在 invest_ml 尾端補合成 `exit_mask=True`。
- **落地工作已完成**（`e902756`）。關鍵是 codex 改口的那一點：**光寫 docs 擋不住半年後有人把它當 bug 修掉**
  （修掉之後 sampler 仍然全綠、什麼都不會失敗），所以要有一條測試把裁決釘成機器可見。

---

# 軌道 A · 不等分點回補，現在就能做

## 2b — D2b：registry provenance 修補 ✅（2026-08-25 完成）

使用者提供憑證並授權執行（layer-0 gate 只擋 agent 自主取得憑證，不擋人明示授權）。

- **連線更正**：帳本不是獨立資料庫。表在 `invest_lab` 資料庫的 **`research_registry` schema**
  底下（`registry_db.connect()` 會自己 `SET search_path`），所以 URL 是
  `postgresql://…@127.0.0.1:7500/invest_lab`，不是 `/research_registry`；
  JDBC 前綴 `jdbc:` 也要拿掉，psycopg 不吃。
- **結果**：`test_batches` 與 `test_results` 各 1 列，rowcount 檢查通過、已 commit。
  - `spec_json.provenance` 與 `metrics.provenance` 都帶 `provenance_status=
    degraded_artifact_missing_after_booking`，且**既有 `model_sha256` 被 `||` merge 保留**。
  - `decision_reasons` 由 1 條變 2 條：原本的 merged-BH 那條原封不動，degraded 那條**追加**在後。
- **驗證**：套用前後對 `verdict`／`fdr_alpha`／`family_size`／`merge_with`／`statistics_method`／
  `bootstrap_b`／`seed`／`trades`／`observed_mean`／`p_value`／`null_mean`／`null_std`／`fdr_reject`
  逐欄比對 **完全相同**（`pass` / 0.05 / n=2209 / p=9.999e-05 / reject=true）。
  再跑一次 `--apply`，`decision_reasons` 仍是 2 條 —— **冪等成立**。

## 3 — artifact 輸出路徑改到 repo 內、**並存訊號序列** 🟡

- **為什麼**：A-1 的根因是 artifact 落在 scratchpad。`runs/` 已被 gitignore → 需另訂 `artifacts/`
  或一個 repo 外的固定路徑，並在 `train/artifact.py` 與各 finalist driver 統一。
- **反駁後追加的硬需求**：後續每個 finalist artifact **除了可重建模型，還要存 hold-out 的
  per-symbol entry/exit mask**（或其 content-addressed path + hash），並把它寫進 artifact
  metadata、`runs/trials.jsonl` 與 registry provenance。否則下一次 artifact 遺失，
  **overlap／Jaccard 基準會再毀一次**——這正是 A-1 已經發生的事。
- **D2a 留下的尾巴（必須在這一項收掉）**：`ledger.book()` 組出來的 provenance 目前把
  `signal_sequence_available` **寫死成 `False`**。今天是誠實的（mask 根本沒存），但等 mask
  一起存進 artifact 之後，這個值必須改成**推導**而非寫死，否則新 finalist 會被自己的帳本低報。
- **DoD**：新 artifact 一律落在受控路徑；路徑與 mask hash 寫進 artifact metadata；
  `signal_sequence_available` 由實際有沒有存 mask 推導；測試釘住預設不落 `/tmp`。

## 4 — A3 T1-smoke：小樣本 readiness 演練 ✅（不碰 hold-out）

- **完成時間**：2026-08-25。
- **結果**：`invest_ml.train.t1_smoke` 用 frozen universe ∩ broker coverage 的確定性 15 檔子集，
  在 `2014-06-01`–`2022-01-01` train/select-only window 跑完：manifest／coverage／NaN／strict
  leakage audit／boundary warm-up 五張表全部 `ok=true`，LGBM readiness fit 成功。
- **證據**：主輸出 [`runs/t1_smoke/20260825T094916Z/report.json`](./runs/t1_smoke/20260825T094916Z/report.json)；
  確定性重跑 [`runs/t1_smoke/determinism-check/report.json`](./runs/t1_smoke/determinism-check/report.json)
  與主輸出逐位元相同；`.venv/bin/python -m pytest -q` = `361 passed`。
- **帳本**：已寫 TrialLedger readiness entry，`inner_metric.kind="readiness"`、
  `holdout_look=false`、`booked=false`、`report_sha256` 已記錄；這不是 verdict，不花 alpha。

## 5 — A4 S1：禁空納入 tradability sidecar ✅（非 X）

- **完成時間**：2026-08-25。
- **結果**：`tradability.py` 新增 `attach_short_suspension()`，把 `load_short_suspension()` /
  `short_suspension_mask()` 展開成 nullable `short_suspended` sidecar；`short_tradability_mask()` 現在要求
  long 地板、融券資格、禁空資料已驗證、且不在停券區間內。缺禁空資料時標成未驗證並 fail-closed，不進 X 特徵。
- **監督式入口**：`SupervisedSignalModel(direction="short")` 改走 `short_tradability_mask()`；
  `direction="long"` 維持 `tradability_mask()` 參考路徑。
- **證據**：`.venv/bin/python -m pytest -q` = `367 passed`。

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
  - ① **FinMind 原始回補：正常推進中，但慢**（`finmind_to_db.py --datasets trading_daily_report`，workers=4，
    PID 149157，2026-08-25 12:05 起跑）。2026-08-25 21:33 複查：**`progress 40/291 done_this_run=40 err=0`**
    ——9h28m 完成 40 檔、**零錯誤**，速率約 4.2 檔/小時（受 FinMind 速率限制，log 裡的
    `[rate-limit] backing off 60s` 是**節流不是卡死**）。剩 251 檔 → 約 59 小時 → **ETA 約 2026-08-28**。
    **讀進度要看 `progress N/291`，不要看啟動橫幅的 `done=2539, todo=291/2830`**——後者只在啟動時印一次，
    不會更新，誤讀會以為停滯。
    上一輪對照：765 檔但 `err=286`；這一輪慢得多卻 `err=0`，是刻意用節流換乾淨資料。
  - ⚠️ `scripts/finmind_broker_backfill.sh` 有 `flock` 守衛，每小時 cron 會印
    `another instance running, exit` —— **那是守衛正常運作，不是錯誤**。不要為此去 kill 既有行程：
    `--resume` 讓重跑不會掉資料，但瓶頸是 FinMind 的速率限制，重啟一次都不會變快。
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
  - **必須附掛 hold-out mask**（#3 帶出來的缺口）：`attach_holdout_mask` 目前只接在 RL 的
    裁決路徑（`rl_train` 的 `segment=="holdout"` 分支）；**監督式路徑沒有自動接線**，因為
    `finalist_pc_modreg.py` 只做訓練、裁決在別處。T3 跑監督式 finalist 時若沒人呼叫它，
    A-1 的第二層根因會在**產出 booked verdict 的那條路徑上**重演。差別是現在看得見——
    `book()` 會如實把 `signal_sequence_available` 記成 `False` 進 registry，不會靜默。
    要不要更硬（沒有 mask 就拒絕記帳）是政策決定，需要另開一輪裁決。
  - **orthogonality 降級規則（A-1 裁決帶來的）**：v3 的 hold-out 訊號序列已遺失 → **不得宣稱
    「已對 historical v3 做 exact overlap」**，必須標 `orthogonality_baseline_status=
    "degraded_exact_v3_unavailable"`。可用 `finalist_pc_modreg.py` 在凍結宇宙上重建一條
    `v3_recipe_proxy` 當保守 proxy baseline，報告要同時列出 proxy Jaccard 並明寫它不是 exact。
    **若新 finalist 是 price+chip 同 recipe、v3 子集、或高度依賴 v3 mask 的變體，在 exact
    baseline 缺失時一律保守視為非正交**，除非用新的 pre-registered design ＋ proxy／報酬相關
    證據明確證明足夠不同。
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
