# invest_ml · 專案總覽（文件索引）

> 本目錄是 `invest_ml` 的**導覽主文件**。每個主題獨立成檔（避免單檔過大），本頁用一段摘要 + 連結
> 索引全部。權威流水帳仍在 [`../notes/`](../notes/)，本文件集負責**橫向彙整 + 對照程式碼實況**。
>
> 快速上手另見 [`../README.md`](../README.md)；架構與硬約束見 [`../CLAUDE.md`](../CLAUDE.md)。
> 最後整理：2026-09-20。

## 一句話

`invest_ml` 走 data-driven 路徑：**從資料訓練 ML 模型生成進出場 mask**，交由姊妹 repo `invest_lab`
用同一個裁判（matched-N null + online-FDR）裁決。生成歸 ML、裁決歸 invest_lab。

## 文件地圖

| # | 文件 | 內容（用戶關注點對應） |
|---|------|------|
| 1 | [提案與邊界](./01-提案與邊界.md) | **提案/propose**：目標、雙路徑分工、生成/裁決契約、**生死線**、成本慣例、裁決入口 |
| 2 | [資料源與資料現況](./02-資料源與資料現況.md) | 資料流、主資料源、**FinMind 分點回補現況**（2026-08 基礎工程） |
| 3 | [指標](./03-指標.md) | **indicators**：市場原語、放哪裡（invest_lab vs 本 repo）、因果安全 |
| 4 | [特徵](./04-特徵.md) | **features**：`feature/` 11 模組地圖、三條洩漏紀律、tradability sidecar |
| 5 | [模型](./05-模型.md) | **ml models**：`train/` 模組地圖、B1/B2/B3 戰績表、核心教訓 |
| 6 | [測試與裁決摘要](./06-測試與裁決摘要.md) | **test summaries**：pytest 分類、唯一 booked verdict、支線 verdict |
| 7 | [缺料與阻塞問題](./07-缺料與阻塞問題.md) | **缺少的資料 + blocking issues**（未解問題的**唯一權威來源**；舊 notes 檔已整併轉址） |

## 補充項目（能說明本專案，但不在用戶明列的 7 項內）

| 主題 | 在哪 | 為什麼重要 |
|------|------|-----------|
| **生死線（train/adjudicate 分離）** | [01 §生死線](./01-提案與邊界.md) | 唯一硬約束、違反前功盡棄；貫穿 feature/split/normalize/artifact |
| **成本慣例（flat 0.5% gate）** | [01 §成本慣例](./01-提案與邊界.md) | 所有支線「卡經濟關」的那道 gate；net@0.5% 不進 p 值 |
| **online-FDR 帳本 + 試模計數** | [06 §試模計數](./06-測試與裁決摘要.md) | 防靜默多重測試；family `ext::tw_long_tb::2022-2023` |
| **研究支線登錄簿** | [`../notes/research-branches/README.md`](../notes/research-branches/README.md) | 多條平行支線的單一索引（B1/B2/B3 + 共同規則） |
| **下一步批判性排序** | [`../notes/research-branches/next-steps-2026-08.md`](../notes/research-branches/next-steps-2026-08.md) | 唯一建議：exit-managed accel；含 go/no-go 規格 |
| **Q-6/P-3 決議與實測留底** | [`../notes/q6-下市股terminal-outcome.md`](../notes/q6-下市股terminal-outcome.md)、[`../notes/p3-籌碼欄位揭露時點.md`](../notes/p3-籌碼欄位揭露時點.md) | 下市股退場報酬怎麼標、董監/持股比率/主力欄位在哪張表與 `data_lag` 實測；兩份都是「決議 + 證據」留底 |
| **T1 readiness gate 規格** | [`../notes/t1-readiness-spec.md`](../notes/t1-readiness-spec.md) | P5 正式釘住 coverage 分類/門檻、broker 300/300 hard gate、`enrich_window` load/warm-up 語義，以及 manifest informational vs gate tables |
| **T2 trial matrix 預註冊** | [`../notes/t2-preregistration.md`](../notes/t2-preregistration.md)、[`../notes/t2-preregistration.matrix.json`](../notes/t2-preregistration.matrix.json) | P6 在看到 T2 結果前釘住 B→A→C 六格序列、kill criteria、finalist 選法與 `inner_metric.kind="select"` 記帳契約 |
| **交易語彙 / 事件型態** | [`../notes/events.md`](../notes/活用技術分析寶典/events.md)、[空頭確認](../notes/活用技術分析寶典/空頭確認.md)、[高檔爆大量](../notes/活用技術分析寶典/高檔爆大量.md) | 進出場結構型態（多為空方確認/停損） |
| **多 agent 開發工作流** | [`../tools/orchestrator/README.md`](../tools/orchestrator/README.md) | LangGraph 擁有流程、CAO 擁有 agent；把生死線與帳本紀律從 prompt 自律變成機器 gate。**開發工具，不是研究內容**，故不進 01–07 編號體系 |
| **FinMind/FinLab 資料源參考** | [`../notes/data-sources/finmind-finlab-reference.md`](../notes/data-sources/finmind-finlab-reference.md) | 補資料時免再翻官網 |

## 目前狀態速覽（2026-09-23）

- **唯一 booked verdict**：`lgbm_pc_modreg_v3`（price+chip 監督式），holdout p=0.00010、net@0.5%≈+0.26%。S-3 後語義改為「1 筆已花 alpha 的 booked slot、`not_credible`、clean pass = 0」；不退 alpha、不改 `fdr_eligible`/`booked`/merged-BH 分母。
- **B1/B2/B3 全未 book**：挖出真訊號（accel、short 淨技巧 p=0.0001 且正交），但都卡 flat 0.5% 經濟關。
- **資料工程（2026-08-20）**：chip 補齊下市股（feather 2303→3304，修 chip 端存活者偏差）；一次接上
  **六個新資料來源** loader —— 財報（`load_financials`）、除權息（`load_dividends`）、借券
  （`load_lending`）、集保（`load_holding`）、禁空（`load_short_suspension`）、分點（`load_broker`，
  server-side 聚合）。其中**五個**餵 `enrich_panel` 成為特徵；**禁空是唯一的例外——它是
  action mask 的 sidecar，不進 X**（S1 已落地，見 [04](./04-特徵.md)）。
  細節與聚合 caveat 見 [02](./02-資料源與資料現況.md)、[07](./07-缺料與阻塞問題.md)。
- **正確性決議（2026-08-21）**：**Q-6** 裁定下市股「用最後一根收盤價平倉」（日線已補到下市日；invest_ml 側已完成零量 hard gate 與 RL sampler 多 segment 修正，**裁判端 terminal-fill 已於 2026-08-25 在 invest_lab 落地**，opt-in、預設關閉；Q6-RL 訓練路徑已裁決維持自然 segments，不強制覆蓋下市 tail，詳 [05 §Q-6](./05-模型.md)）；**P-3** 結案：董監持股/質押、持股比率、主力 `top3_*` **全在 `public.daily_chip`**，董監資料每月 15 日前提供 → 與其它籌碼欄一樣**當每日盤後資料**、`data_lag` 皆 1 bar，現行 `.shift(1)` 即正確（不需 denylist、不做月頻特殊處理）。
- **工具修正（2026-08-21，A0/C1 八條）**：leakage audit 的 all-NaN scaler 誤判、reverify artifact 路徑必填、
  loader fail-closed（新 `train/frames.py`）、成本顯示三分家、all-source manifest＋universe 資料雜湊驗證、
  每日來源缺值語義（零活動 vs 無覆蓋）、broker 與 lending integration test、scaler 嚴格 JSON。
- **開發工作流（2026-08-22）**：新增 [`tools/orchestrator/`](../tools/orchestrator/README.md)（LangGraph × CAO，11 個 state、雙帽 plan review（**依序**，兩頂帽子共用一個 terminal，見 2026-08-27 修正）、`interrupt()` escalation）＋三層生死線 gate（環境無 `REGISTRY_DB_URL`／差異掃描／`pytest` 綠）。當時研究套件 `pytest` **258 綠**（新增 `test_dependency_boundary.py`），工具自己的套件 161 綠。**worker 發問由 supervisor 自動回答為預設**（提問上限 10 次，超過改記保守 outcome 走 ADJUDICATION）；另附 LangGraph Studio 設定（`langgraph.json`，`langgraph dev --allow-blocking`）可在瀏覽器看流程與 run；問答階梯 worker → supervisor → **consultant（唯讀，codex read-only 沙箱實測可擋寫入）** → HUMAN_REQUIRED；角色分三個額度池（codex/claude_code 為雙大腦，deepseek 只拿 arbiter＋consultant）；**一輪結束以控制檔為主訊號**（CAO 的畫面狀態退居備位，另給 60s 寬限期讓 agent 收尾），額度用完會被辨識並停下來而不是拿 rate-limit 橫幅當答案。
- **Telegram 通知（2026-08-31）**：`tools/orchestrator/notify.py` 讓 run 在「輪到人了」的時候自己找上門——`run_start`／`quota_blocked`／`question_escalated`（問答階梯三階全部答不出來）／`human_required`（在 `interrupt()` **之前**發）／`run_finished`，另有預設關閉的 `node_enter`。**單向、只發不收**（沒有 polling／webhook，回覆流程仍只能在 terminal 走 `--resume`，避免手機變成生死線 gate 的後門）；**完全在 orchestrator 端，七個 role prompt 一個字都沒改**。憑證放 `~/.config/invest_ml/telegram.json`（不進 repo），沒設定就整組 no-op。升級訊息以 run 目錄的 `.notified/` 標記去重，否則每次 `--resume` 都會把剛處理完的升級重發一次。工具套件 284 綠（含 `tests/conftest.py` 的 autouse guard：測試永遠發不出真訊息）。外圈另有 `telegram-notify` skill（`.claude/skills/`），`director-loop` 在四種終止條件、額度交接、`FAILED`、驗收 commit 與收工處都指向它——graph 說的是「run 停了」，director 說的是「輪到你了」。
- **U3 入口一致化（2026-08-24）**：六支 train/eval driver 已統一讀 `universe/tw_long_tb_v1.json`，啟動即 `verify_data=True`，逐檔載入走 `load_universe_frames(..., min_bars=0).require_complete()`；動態 universe 只剩 `UNIVERSE_DYNAMIC_N` diagnostic mode。U3 後研究套件收集 **288 條**；Q-6 invest_ml 側完成後為 **302 條**；接上裁判端 terminal-fill 的 seam 測試後為 **308 條**；D1 釘住 Q6-RL 短尾段限制後為 **309 條**；D2a A-1 provenance 修補後為 **324 條**；artifact/mask 落地後為 **348 條**；A3 T1-smoke 後目前為 **361 條**；S1 短單禁空 sidecar 後為 **367 條**；A6 單標的 enrich/capability 接線後為 **382 條**；artifact 耐久性 gate 後為 **391 條**；P2 hold-out mask hard gate 與 `run_pooled()` 顯式附掛能力後為 **400 條**；P3 三處 fail-open 收口後為 **407 條**；P4 TrialLedger taxonomy 初版後為 **412 條**；P4 review 修正 `multiple_testing_spent()` unknown fail-closed 後為 **413 條**；P5 T1 readiness gate 規格資料化後為 **434 條**；P5b 補上 daily in-span 實算與 PIT unknown fail-closed 後為 **436 條**；P6 matrix 預註冊測試後為 **441 條**；S-3 credibility/audit/三道 gate 後為 **466 條**；T1 step 1 all-source universe 重凍後為 **502 條**；T1 step 2 holding cadence-aware join 後為 **506 條**；T1 step 3 qualified-pass refreeze 修正後為 **543 條**；T1 broker coverage 路徑套用 known-absent 排除後為 **553 條**；R1a-2 新窗語義與常數一致性保護完成後為 **728 條**。
- **P5/L-2 T1 readiness gate（2026-08-28／2026-08-30 更新）**：正式規格在 [`../notes/t1-readiness-spec.md`](../notes/t1-readiness-spec.md)，可執行門檻在 `invest_ml.train.coverage_gate`。`coverage_table()` 不再恆 `ok=true`，`manifest` 改為 informational，`all_ok` 只聚合 gate tables；`enrich_window` validator 會擋下 `hi` 邊界錯誤與 `lo` 暖身不足。L-2 已把 `lending` 與 `broker` 零活動日和真缺列分開；2026-08-29 裁決後，holding cadence-aware enrich alignment 已啟用但只消費已分類 gap（monthly/weekly/holiday/outage），`unclassified` 與最後一筆 release 後仍 flat 14D fail-closed。2026-08-30 broker coverage 路徑已套用 `BROKER_KNOWN_ABSENT`，26 檔結構性缺口列入 `coverage.excluded_known_absent` 而非 violation。全宇宙 audit 仍 `ok=false`（39 個 unclassified gap、3 檔缺 holding feather `1523/1716/1757`）；T1 workflow 現在只有在其他 gate 全綠且 live holding residual 與 `t1-holding-residual-20260829-v1` exact-set match 時才可寫 `readiness_outcome="qualified_pass"`，`coverage.ok`/`all_ok` 仍維持 false。本輪把 manifest 的 universe 鎖定粒度改為 `name`＋`member_count`＋`members_sha256`，`combined_sha256` 僅作 provenance，並新增 `freeze_residual_manifest.py` 與 live/fixture 測試確保重凍 residual 一變就 fail closed。
- **T1-full／T1-v2（2026-09-11）**：v1 唯一 canonical 300 檔 run 已於 20260909Z fail closed，CLI 已退休且不可重跑。v2 已新增 frozen-300 temporal applicability、186 筆 evidence-bound remediation、per-symbol/per-feature eligibility warm-up、雙 inventory source closure，以及 preflight/canonical 分離入口。generation `131ccb39f65a973e` 因沒有合格 external bundle 為 **NO-GO**：remediation 61、applicability 62，`holdout_look=false`、未 materialize／fit／寫 ledger，trial count 仍為 27。詳見 [07 T1-V2-2](./07-缺料與阻塞問題.md)。
- **Trial 29 財務候選（2026-09-19）**：Trial-28-specific readiness 固定 861 retained／70 structural-zero excluded；Trial 28 因 bundle path bug 終止後，Trial 29 以同一 16-feature candidate 精確重現。四條件全部通過：勝率 48.58%、期望值 +1.39%、累積淨報酬 +29.17%、最大回撤 11.87%；bundle 已凍結於 commit `406fb02`。結果是 `screen_pass_not_verdict`，不是獨立確認或正式裁決；2023 只有 10 筆交易且近乎打平。詳見 [Trial 29 結果](../notes/mvp-runs/20260919Z-trial29-financial-reproduction-results.md)。
- **Trial 32 select rejected（2026-09-23，試模 31→32）**：固定 28 欄與 `y_net=label_return-0.005` 的五 seed Huber regression 已完成唯一 run。F2018 top-1% mean `y_net` 為 −0.28350%，故三 folds 全正 gate 失敗；2021 的 221 trades、0.5% expectancy +0.5703%、1% stress expectancy +0.0703% 雖通過其餘 gates，也不得升格。系統未讀取 2022～2023 screen，沒有 p-value/FDR/booking。詳見 [結果](../notes/mvp-runs/20260923Z-trial32-expected-return-results.md) 與 [06](./06-測試與裁決摘要.md)。
- **Prospective T3-v2（2026-09-20）**：successor judge v2 byte parity通過後，candidate 17-object與cutover 4-object均完成MinIO逐檔讀回；registry stable family預約serial 1。Cutover固定boundary `2026-10-21`、N=447、tail=20，狀態為`waiting_for_future_holdout`。尚無prospective outcome、p-value或正式verdict，Trial count仍為29；legacy H-1不變。詳見 [cutover結果](../notes/t3-v2/20260920Z-prospective-cutover-results.md)。
- **T3-v2 execution runtime（2026-09-21）**：outcome-blind readiness、future PIT membership、one-shot judge、immutable verdict與hash-identical reconciliation已備妥；正式`execute`目前仍在outcome access前fail closed。這是工程readiness，不是新trial或正式verdict。詳見 [execution readiness](../notes/t3-v2/20260921Z-execution-implementation-readiness.md)。
- **T1 step 1 all-source universe 重凍（2026-08-29）**：`universe/tw_long_tb_v1.json` 已用 `manifest_sources=ALL_SOURCES`＋`manifest_global_files=GLOBAL_FILES` 重凍；membership 仍是 U1 的 300 檔（`members_sha256=4827d34d…`），新 `combined_sha256=ac6353ab3b42…`。`load_universe(..., verify_data=True)` 對真實 feather 通過，R-1（revenue 等 bytes 不在指紋內）已關閉；同日 `t1_smoke` 入口與 training 不 raise，但 `all_ok=false` 仍由 L-2 holding coverage 擋住。
- **P6 T2 trial matrix 預註冊（2026-08-27）**：[`../notes/t2-preregistration.md`](../notes/t2-preregistration.md)
  與 [`../notes/t2-preregistration.matrix.json`](../notes/t2-preregistration.matrix.json) 已在未看到任何 T2
  結果前釘住：B1 label horizon、A0/A1/A2/A3 feature blocks、C1 exit、四道 kill criteria、唯一 finalist
  機械選法、`kind="select"` 兩段式記帳與 T2 起跑前置條件。本輪未跑訓練、未跑 select、未碰 hold-out。
- **S-3 credibility / gate（2026-08-27）**：`TrialLedger` 新增程式讀取的 credibility 欄與 legacy audit disposition；
  `summary()` 可分出 `booked_credible`/`booked_not_credible`，`multiple_testing_spent()` 只放行有效 audit 的歷史 unclassified，
  新 unclassified 仍 fail-closed；pooled adjudication 入口必須宣告 `phase`，select phase 不得碰 reserved hold-out；
  `record()` 強制 kind/holdout_look/range，`promote()` 強制 selection transcript。2026-09-23 完成真實 ledger 對帳與
  invest_lab registry mirror；`mirror_s3_credibility.py` 以精確 identity、強制備份與單一 transaction 保證只增加
  credibility，不改 verdict、p-value、FDR 或 family size。執行證據見
  [`../notes/workflow-runs/s3b-20260923.md`](../notes/workflow-runs/s3b-20260923.md)。
- **A-1 已裁決、落地中**：booked finalist 的**凍結 artifact 已隨 scratchpad 消失**（全機 `lgbm.joblib` = 0
  筆），且 hold-out 訊號序列也不可得；統計欄位與 alpha 維持歷史事實，只補 provenance。新 verdict 已由 `TrialLedger.book()` 硬性要求 `holdout_mask`，`run_pooled(is_new_finalist_holdout=True)` 也能把監督式/panel 實際送判 masks 附掛進 artifact；正式 T3 driver 尚未寫 → [07 §一 A-1](./07-缺料與阻塞問題.md)。
- **可否續做 ML**：可——見 [07 §能不能開始 ML](./07-缺料與阻塞問題.md)。

## 待辦 TODO（依重要性排序）

> 未解問題的權威在 [07](./07-缺料與阻塞問題.md)；本表是跨檔的行動排序。**已完成即移除，不留存**（歷史見 git log）。
> 執行順序對齊 [`../task.md`](../task.md) 的待辦總表（P1–P8＋G0 已全數完成 → 8b 備份/清理 → T1 → T2 → T3）。

| # | 待辦 | 為什麼重要 | 出處 |
|---|------|-----------|------|
| 1 | **M-1**：`book()` 不重驗 verdict 記的 `model_sha256` 與現地 artifact 是否相符 | artifact.json 在裁決後被改動時，verdict 會指向一個已不存在的 identity 而 `book()` 不會發現；P2 只在測試層擋住這個情境 | [07 §一 M-1](./07-缺料與阻塞問題.md) |
| 2 | **T3-v2 等待未來 holdout**：stable family serial 1、cutover與future execution runtime已封存；boundary `2026-10-21`、N=447、tail=20，目前未來日曆不足 | 只能等待正式 TWSE sessions自然累積；以outcome-blind status監看，完整前正式execute固定拒絕 | [07 T3-V2-WAIT](./07-缺料與阻塞問題.md)、[execution readiness](../notes/t3-v2/20260921Z-execution-implementation-readiness.md) |
| 3 | **8b 已結案 → 改列營運風險**：`/data` md0 仍 raid1 degraded `[2/1]` 單碟運作，DB 與 43.7GB 備份在同一陣列 | 不是待執行的 repo 開發工作；要不要補碟重建屬使用者決定 | [`../task.md`](../task.md) §8b |
| 4 | **FinMind freshness 待查**：lending/holding/short_suspension 現有 DB snapshot 已 materialize 成 feather，但 repo 內查不到 freshness SLA 或每日更新 manifest | 避免把「DB↔feather 相符」誤判為「一定無缺料」；需由 director/使用者裁示是否建立持續回補節奏 | [07 FinMind freshness](./07-缺料與阻塞問題.md)、[02](./02-資料源與資料現況.md) |
| 5 | **L-2 holding cadence blocker**：2026-08-29 codex 二次裁決落地——`1311` 排除分母、9 筆 outage-cluster gap symbol-scoped whitelist；cadence-aware enrich join 已啟用但只延展已分類 gap；全宇宙 audit 仍 `ok=false`（`unclassified=39`、缺 feather 3 檔 `1523/1716/1757`）。本輪已把 qualified-pass manifest 鎖到 membership fingerprint，並用 freezer 釘住 residual 不變才可重凍 | 正式 T1 coverage 仍被 holding 擋住；剩餘 42 筆 violations 已逐項裁定原因，且 `1523/1716/1757` 與 39 筆 unclassified gap 仍 fail-closed；若要再收斂需要 TDCC/FinMind 外部文件等本 repo 查不到的證據 | [07 §一 L-2](./07-缺料與阻塞問題.md)、[`../notes/l2-holding覆蓋缺口查因.md`](../notes/l2-holding覆蓋缺口查因.md)、[裁決](../notes/reviews/2026-08-29-l2-holding-cadence-full-universe-ruling.md) |
| 6 | **T1-v2 source closure NO-GO（20260911Z）**：新 generation 已分別守恆 remediation 61 與 applicability 62，並把 active source closure 接成 preflight/canonical hard gate；實際 `qualified_bundles=0` | canonical 禁止啟動；DB／feather、ledger、模型與 Trial 28 均未異動。下一步只接受具來源 `announce_date` 的財報 exact bundle，以及 holding/chip/lending/broker 的 exact-window positive/negative evidence，不調 gate | [07 T1-V2-2](./07-缺料與阻塞問題.md)、[結果](../notes/t1-runs/20260911Z-t1-v2-source-closure-result.md) |
| 🛑 | **H-1 結案為 terminal legacy blocker（20260909Z，顧問 O1–O5）**。**現行 T3 window（即 `expected_holdout` 所記的那一段）永久不可取得 clean certification**，合法出口只有 prospective **T3-v2**（cutover 後建立完整 producer/schema/mask/source-range 契約、用當時尚不存在的未來資料加 embargo、舊 audit 永久保留為 unresolved legacy） | **scope 裁示**：hold-out 屬「同一預測決策族可取得的**資訊流**」，**不屬 `research_line` 名稱、不屬 repo、不屬市場**（市場只是保守初始邊界）。rows 0/1 可比照 row 4 排除但**須走 hash-bound 具結、不得只憑名稱**；rows 2/3 留 scope。**⚠️ 更正**：`date_splits.valid/test` 是分割計畫**非消耗證據**；row 4 早已 exempt。**scope 裁示不能讓 artifacts 收斂**，H-1 不再是待修工作項 | [07 §一 H-1](./07-缺料與阻塞問題.md) |
| 7a | **R1a-3a-3 已完成，但 H-1／H-7 仍未解**：reports 的 39 筆 shape-first finding 已由六族封閉 schema 全數收口，closed path 對任意值形狀都會驗證；S4 producer identity 採 per-entry＋file-level all-of 三態，S5 以同一 private snapshot 產生 25 個 immutable committed copies 與 5 個 hash-bound derivations，且 generation id 綁定完整 export descriptor。`--apply` 不自動 GC，獨立 `--gc` 才能在鎖內刪除非 active generation | 兩份歷史 log 的 4 筆候選仍是 `identity_absent/no_declaration`，`reports=unverifiable`；registry、artifacts、trials 也仍有既存缺口。六面皆 clean gate 不變，T3 不得裁決。下一步只可補能機械繫結原 log 的歷史 identity 證據，另處理 P16、H-4、H-6；驗收另發現 **H-8**（陳舊 generation 的守門存在但無人強制執行） | [07 §一 H-1／H-4／H-6／H-7／H-8／P23](./07-缺料與阻塞問題.md) |
| 7f | **MVP-L ② 穩健性檢定：verdict FAIL（20260904Z）**。過程中發現 execution clock 是 outcome look-ahead，① 的門檻主效果 +7.79pp 有 **57% 是 leakage**（修正後 +3.33pp）。② 四道 gate：R1 ✅／R2 ❌(median 4.25pp<5.0)／R3 ❌(2022 +6.94pp、2023 **−8.05pp**，五 seed 全負)／R4 ✅。結論不是「效果不存在」而是「效果存在但不跨年度穩定」 | 11 份既有紀錄標 legacy clock-invalid、① 歸因效力撤回；試模 19→23→24；判準未放寬（基準錯了也不改） | [review](../notes/reviews/20260904Z-step2-year-split-codex-consult.md)、[06](./06-測試與裁決摘要.md) |
| 7g | **price_chip 機制探針（20260906Z）：探索觀察，不可作為證據**。契約先於執行 commit，`schema=invest_ml.mechanism_probe/v1`／`decision_use=kill_only`，正式 consumer 必須拒收。兩臂跑在同一組 eligibility 列（`row_mask_sha256` 取自模型實際擬合的設計矩陣）。**決定判讀的結構事實：2023 高門檻格只有 5–7 筆成交，且該年 s10／s40 是同一本帳**——該年任何效果量都分辨不出機制與抽樣刻度 | 正式試模計數**維持 24**（探針不進分母）；但 `price_chip × 評估窗 2022-2023` 已不是未見資料，**永遠不得**再把同一窗上的正式 paired 實驗當成確認；數字不得抄成專案結論 | [charter](../notes/research-branches/20260906Z-price-chip-mechanism-probe-charter.md)、[results](../notes/research-branches/20260906Z-price-chip-mechanism-probe-results.md)、[06](./06-測試與裁決摘要.md) |
| 7h | **trial 25 稀缺度機制檢定：假說未獲支持（20260906Z）**。檢定「型態變稀有時同時失去效力」，五個 walk-forward fold、estimand 全在 raw row 層、one-sided exact Spearman（120 permutation）。support 與變異兩道保護皆通過（最少 77 signals、breadth 全距 7.67pp），**rho 0.2／p 0.3917 → `go=false`，是真正的檢定失敗而非測不出來**。決定性反例：2019 breadth 0.043%（低於 2023 的 0.10%）而 lift 仍 +15.80pp——型態可以極稀有而仍有效 | 試模 24→25 已花；**沒有**否證「2023 失效」這個事實，只移除了當時最被看好的解釋；正式 hold-out 一根 bar 未碰；D3 仍延後，若跑另計 25→26 | [預註冊](../notes/mvp-runs/preregistration-trial25-scarcity-mechanism.md)、[結果](../notes/mvp-runs/20260906Z-trial25-results.md)、[06](./06-測試與裁決摘要.md) |
| 7i | **可行性上界：gate 不是達不到（20260906Z，不計試模）**。以 oracle（score 換成該列實際實現的報酬，資金/成本/逐日 MTM 全不放寬）算上界，**24 格全過、超出 2~3 個數量級**，最保守的 h60/40 倉仍有 +537% CAGR。**因此撤回 task.md 的「毛報酬上限約 10%/年、非調參可解」**——那是這個模型所選訊號的性質，不是資料或成本的性質 | 但上界**很鬆**（`win_rate=1.000`、每筆隱含報酬高於停利障礙，由尾端跳空主導），只排除了「不可能」，沒回答「要好到什麼程度」；`decision_use=kill_only`，**不得**用來挑標籤或倉位數；建議後續做分級版本 | [結果](../notes/mvp-runs/20260906Z-feasibility-ceiling-results.md)、[06](./06-測試與裁決摘要.md) |
| 7j | **分級上界：清掉 gate 要的是「完美避開下半部」（20260906Z，不計試模）**。技巧等級＝當日 outcome 前 X%（切點以下完美避開、band 內隨機）。四種倉位×成本組合一致：**最鬆的仍過關 band 是前 50%**（+144.7% CAGR），下一格純隨機即失手（+9.66%）；50%→100% 是 15 倍懸崖。⚠️ **該 band 是「完美排除下半部」（期望分位約 0.75、下半部佔比 0），不是「中位數略高於 0.5」——是強要求不是低標；初版寫成「技巧低得驚人」已撤回** | 落差的**候選**解釋是「二元標籤 lift ≠ 報酬分位技巧」，但**六個並列解釋尚未排除**（比較窗口不同、clock/membership/候選池不一致、資金使用率 9~42% 可能才是瓶頸、percentile 忽略幅度、特徵容量不足、勝率優勢可能來自剛好觸障礙的交易）。**不得**宣稱「模型不如隨機」或「已達/未達 50% band」——重算前該比較還沒被正確做出 | [結果](../notes/mvp-runs/20260906Z-feasibility-ceiling-results.md)、[06](./06-測試與裁決摘要.md) |
| 7k | **資金使用率不是瓶頸（20260907Z，免費、不計試模）**。`run_index` 新增 `fill_ratio = filled / in_tier_on_the_open_bar`，由既有紀錄直接算出。24 格修正時鐘紀錄的 fill% 中位數只有 **13.7%~49.2%（最高一格 49.7%）**——模擬器拒掉過半到八成六的訊號，**這些執行是容量受限而非訊號不足，倉位是滿的** | **排除**顧問 J5 第 3 點；`task.md:54` 的 9~42% 是舊 300 檔母體的量測，不適用 PIT tier。反而讓「選股品質」的故事更強——只能吃下 13.7% 時，吃哪 13.7% 就是全部的事。亦解釋「放寬門檻反而更差」。限制：fill_ratio ≠ 平均倉位占用率，且跳過進場有三個可能原因無法分開 | [結果](../notes/mvp-runs/20260906Z-feasibility-ceiling-results.md)、[06](./06-測試與裁決摘要.md) |
| 7l | **trial 26 rank alignment：`absent`（20260907Z，試模 25→26）**。模型 q99 訊號在「當日所有可選股票」中的實現報酬分位 **U = 0.4612（低於 0.5）**，lower-half share 0.5363；**同一批訊號同一個窗的 `label>0` lift 卻有 +16.09~+17.68pp**。可比曲線在正式條件下重算後，**純隨機是 −5.09% 而非先前的 +9.66%**——先前「隨機贏過模型」的對照正式作廢，**模型確實贏過隨機且贏很多**（隨機 −5.1%／模型 +7.67%／前 50% +107.0%／門檻 10%） | 消掉 J5 第 1 點（窗口不同）、支持第 4 點；**限制**：U 算的是訊號「被提出」時的分位，而只有約 1/3 成交且分數高者優先，故**未回答「q99 內部的分數排序有無報酬資訊」**——`U<0.5` 只能說「過門檻不足以站上中位數」，不能說「分數對報酬無資訊」。授權提 trial 27 預註冊，但**不得**寫成「已證明訓練目標是根因」 | [預註冊](../notes/mvp-runs/preregistration-trial26-rank-alignment.md)、[結果](../notes/mvp-runs/20260907Z-trial26-results.md)、[06](./06-測試與裁決摘要.md) |
| 7m | **H-10：`prepare_arm` 沒有 purge，訓練標籤伸進 select 段（20260908Z）**。三段 mask 只用 decision date，而 `make_labels` 建在整個 panel 上，全檔無 purge/embargo。2020-12 月底的訓練列，其 first-passage 路徑走進 2021 年初（select）。邊界 21 bars、約 **1.4%** 的訓練日受影響。與 A2 execution clock 同一族 | **不使既有結論失效**（洩漏方向讓結果偏好，而 ② 與 trial 26 結果本來就是負的）；train→evaluate **沒有**洩漏（兩段隔整個 2021）。**待裁示：要不要修 `prepare_arm` 本身**——修了會讓既有 24 份紀錄因第二個理由再次成為 legacy。trial 27 不等此裁示，兩臂都套 21-bar purge 並明載比的是「共同修正後 baseline vs 新目標」 | [07 §一 H-10](./07-缺料與阻塞問題.md) |
| 7n | **trial 27 換訓練目標：`NO-GO`（20260908Z，試模 26→27）**。target 改為 `1{當日報酬分位 > 0.5}`，兩臂共用凍結訓練列。**沒有任何一格通過三道 GATES**（baseline 亦然）。`DELTA_CAGR` median **+3.73pp**、五 seed 全正，但**逐格分解顯示幾乎全來自 q95_s10 一格**（baseline −17.73% → challenger +0.37%，只是把災難格拉回打平），而 **baseline 最好的 q99_s10 反而變差 1.45pp** | 依預註冊 `DELTA_CAGR` 不能把 NO-GO 改成 GO，本次落在「改善但仍不夠」。**兩個缺口**：交易數每格幾乎減半＝「靠少交易改善」的特徵，而**預註冊漏了 non-silence gate**；共用列掉約 66%（rank 分母要求當年在 tier 內），故 baseline 與正式管線有 purge ＋ in-tier 兩處不同。**不得**推論「方向正確只差調參」——`rank_pct>0.5` 忽略上半部內的幅度 | [預註冊](../notes/mvp-runs/preregistration-trial27-rank-target.md)、[結果](../notes/mvp-runs/20260908Z-trial27-results.md)、[06](./06-測試與裁決摘要.md) |
| 7o | **trial 27 補做揭露：目標改對了，但沒換來錢（20260908Z，同一 trial、判定不變）**。`U_offered` 從 baseline **0.4450** 翻到 challenger **0.5978**——排名對齊改善約 15pp 且翻過中位數，**新目標確實達成了它被設計要達成的事**；但四格仍全部沒過 gate。**並修正我先前的錯誤歸因**：challenger 的 scored 是 baseline 的 **2.4 倍**、成交卻只有一半，fill 率 42.5%→12.7%——不是變沉默，是**開口變多但擠不進倉位**（K5 第 4 點的 coverage 效應） | `D_fill` 與 score↔outcome Spearman 皆≈0，**回答了 trial 26 留下的問題：q99 集合內部的分數排序對報酬幾乎無資訊**（兩臂皆然）。objective-mismatch **部分證實、部分否證**——top-50% band（`U≈0.75`）對應 +107% CAGR，走到 0.6 只換來 +3.73pp，`U`↔CAGR 極度非線性。升格：J5 第 2 項（忽略幅度）與第 3 項（特徵容量） | [結果](../notes/mvp-runs/20260908Z-trial27-results.md)、[06](./06-測試與裁決摘要.md) |
| 7p | **幅度結構：「尾端集中」假設被推翻（20260908Z，不計試模）**。各分位帶的實際報酬**平滑單調無斷崖**（p50–60 +0.12%、p80–90 +7.05%、p99–100 +17.30%），**最高 1% 只貢獻 5.45% 總獲利**，重心在 p80–90（23.22%）。「>p50 全取」每筆 **+5.07%**、「>p80」**+9.47%** | **J5 第 2 項（忽略幅度）被推翻**——rank 目標沒有結構性上限。⚠️ **「要清 gate 需要 `U≈0.8`／rank IC≈0.32」已於 20260908Z 撤回**（錯三層：`E[Φ(Y)]≠Φ(E[Y])`、把平均分位與分位下限混用、每筆需求應約 1.98% 而非 9.47%；且 CAGR 近似誤差近一倍，只能 sanity check 不能反推）。「佔總獲利」實為毛獲利佔比，已改名；以上半部淨貢獻計 **p80–100 佔 75%**，集中度高於原措辭。**剩下最有力的仍是 J5 第 3 項：特徵/容量不足** | [結果](../notes/mvp-runs/20260906Z-feasibility-ceiling-results.md)、[06](./06-測試與裁決摘要.md) |
| 🛑 | **KILL_CURRENT_MVP_LINE（20260908Z）——試模停在 27**。截至 trial 27，在凍結的中小型母體、既有 price/chip/sector 資訊集、既有模型家族與 h20/tp10/sl5 契約下，**所有已預註冊候選皆未通過 MVP GATES**。停止同一資訊集內的所有特徵增刪、目標微調與門檻變體 | **這是研究資源的停止裁決，不是「不存在可預測訊號」的數學證明**——可行性上界已排除「框架不可能」（top-half oracle +107% CAGR）。依據是 trial 27 的**操作成功、經濟失敗**鏈條。**重開門檻**：只有新增真正不同、PIT、直接攜帶報酬幅度或 catalyst 的資料來源（先驗最高是 PIT catalyst surprise），且成功鏈須雙層（另要求提高 q99 **內部**排序）。**`large` tier 不是救援母體** | [裁決與重開門檻](../notes/mvp-runs/README.md)、[06](./06-測試與裁決摘要.md) |
| — | **R1b 新 PIT 流動性 universe**：⏸️ 另開研究線，**不阻塞 T2** | 換 universe 會作廢 lending audit／holding manifest／broker 排除清單／T1；平行跑，且 legacy 結論正好當比較基準 | [07 §一 V-1](./07-缺料與阻塞問題.md)、[`../task.md`](../task.md) R1b |
| 7e | **P16 ledger 記下 hold-out 段落**：`runs/trials.jsonl` **15 列**（7 個不重複 `trial_id`）的 `holdout_range` 全是 `None`。**20260909Z 調查修正原記載**：其中 **10 列從未裁決**（對它們要求該欄位是 schema 過度要求），**5 列真的被裁決過**（3 列已 booked）才是真缺口；且 trials 面**不讀人工分類表**（`holdout_audit.py:2640` 硬編碼），補具結＝改稽核程式，最多也只關得掉 10/15 | 「哪些段落被消耗過」目前不是機器可查的，R1a 的審計正卡在這裡；改 `ledger.py` 必命中生死線第 1 層 | [`../task.md`](../task.md) P16 **20260909Z 裁示（顧問 N1–N5）**：`family_token_is_not_range_evidence` **維持**——`book()` 的 `holdout` 是 caller 傳入的自由字串、未從資料/mask 推導（`ledger.py:641-650,727-758`）；但理由要精確化：差異不是「自陳與否」（`holdout_range` 同樣來自 producer），而是**有無封閉 range 語義、驗證與資料綁定**。token 降為 **consistency check**（不一致即 fail closed；無 mask 則 uncheckable），且其用途**不對稱**——自稱 2024+ 可標 declared overlap，自稱 2022-2023 不能免責。**⚠️ 更正**：那 5 列**不是同一組**，只有 3 列帶 token（列 5、6 無），所以即使推翻也最多處理 3/5。**gate 處置選 (i)**：可加 `known_unrecoverable` 原因碼但**不得轉 clean**，出路是 prospective **T3-v2**。最深的一點：**mask 也不是完整 data-access trace**——H-4 下 `load_ohlcv` 先讀整檔，mask 只證明送進裁判的序列。 |
| 7b | **P11 T2 預註冊 amendment**：digest `a7c2cda6…`→`ac6353ab…`、broker gate `300/300`→`274/274`、T1 前置條件更新，並把 broker 移出 `A3_chip_ext` | broker 資料起於 2021-06-30，train 段有效觀測為 0；尚無 select 結果，屬 pre-result amendment，不花 trial | [07 §一 D-1](./07-缺料與阻塞問題.md)、[`../notes/t2-preregistration.md`](../notes/t2-preregistration.md) |
| 7c | **P12 T2 runner ＋ 21D 算術**：repo 內無任何 `t2_*` driver，`HORIZON_BARS` 尚未計算 | 沒有 runner 就沒有可重啟、append-only 的正式 select 執行路徑 | [`../notes/t2-preregistration.md`](../notes/t2-preregistration.md)（`:68`） |
| 7d | **P14 feature availability by segment gate**：train 段有效觀測為 0 的特徵禁止進入正式 A/B | 把 D-1 釘成機器可見；只寫文件擋不住半年後有人合理地加回去 | [07 §一 D-1](./07-缺料與阻塞問題.md) |
| 8 | **T2 select-only A/B**：依 P6 預註冊 matrix 跑 baseline、feature blocks、exit variant 與成本 gate | 用 train/select 或內部 rolling validation 產出唯一 finalist 候選，不用 hold-out 選特徵；S-3 已完成，開跑前仍需 L-2/T1 | [`../task.md`](../task.md) 軌道 B、[`../notes/t2-preregistration.md`](../notes/t2-preregistration.md) |
| 9 | **T3 單次 hold-out verdict**：唯一 finalist freeze 後裁決，輸出 p 值、matched-N null、成本敏感度與 overlap | hold-out 只用於凍結後的單次正式 verdict | [`../task.md`](../task.md) 軌道 B |
| 10 | **docs 同步**：T3 後同步 `docs/05`、`docs/06`、`docs/07`、`task.md` 與本 TODO | 維持文件與程式碼/notes 一致 | [`../CLAUDE.md`](../CLAUDE.md) |
| 11 | 盤中/分鐘資料、停牌明確時間軸 | 高難度、低優先 | [07 §一](./07-缺料與阻塞問題.md) |

## 慣例

- 文件語言：繁體中文；程式碼/術語/變數保留英文。
- 本文件集**不重寫** `notes/` 的權威內容，只做索引與橫向彙整；細節有出入時以 `notes/` + 程式碼為準。
- 新增主題請在本頁「文件地圖」或「補充項目」加一列，別讓單一檔案膨脹。
