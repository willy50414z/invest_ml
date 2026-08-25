# invest_ml · 專案總覽（文件索引）

> 本目錄是 `invest_ml` 的**導覽主文件**。每個主題獨立成檔（避免單檔過大），本頁用一段摘要 + 連結
> 索引全部。權威流水帳仍在 [`../notes/`](../notes/)，本文件集負責**橫向彙整 + 對照程式碼實況**。
>
> 快速上手另見 [`../README.md`](../README.md)；架構與硬約束見 [`../CLAUDE.md`](../CLAUDE.md)。
> 最後整理：2026-08-25。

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
| **Q-6/P-3 決議與實測留底** | [`../notes/q6-下市股terminal-outcome.md`](../notes/q6-下市股terminal-outcome.md)、[`../notes/p3-籌碼欄位揭露時點.md`](../notes/p3-籌碼欄位揭露時點.md) | 下市股退場報酬怎麼標、董監/持股比率/主力欄位在哪張表與 `data_lag` 實測；兩份都是「決議 + 證據」留底 |
| **交易語彙 / 事件型態** | [`../notes/events.md`](../notes/events.md)、[空頭確認](../notes/空頭確認.md)、[高檔爆大量](../notes/高檔爆大量.md) | 進出場結構型態（多為空方確認/停損） |
| **多 agent 開發工作流** | [`../tools/orchestrator/README.md`](../tools/orchestrator/README.md) | LangGraph 擁有流程、CAO 擁有 agent；把生死線與帳本紀律從 prompt 自律變成機器 gate。**開發工具，不是研究內容**，故不進 01–07 編號體系 |
| **FinMind/FinLab 資料源參考** | [`../notes/data-sources/finmind-finlab-reference.md`](../notes/data-sources/finmind-finlab-reference.md) | 補資料時免再翻官網 |

## 目前狀態速覽（2026-08-25）

- **唯一 booked verdict**：`lgbm_pc_modreg_v3`（price+chip 監督式），holdout p=0.00010、net@0.5%≈+0.26%。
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
  每日來源缺值語義（零活動 vs 無覆蓋）、broker/lending integration test、scaler 嚴格 JSON。
- **開發工作流（2026-08-22）**：新增 [`tools/orchestrator/`](../tools/orchestrator/README.md)（LangGraph × CAO，11 個 state、平行 plan review、`interrupt()` escalation）＋三層生死線 gate（環境無 `REGISTRY_DB_URL`／差異掃描／`pytest` 綠）。當時研究套件 `pytest` **258 綠**（新增 `test_dependency_boundary.py`），工具自己的套件 161 綠。**worker 發問由 supervisor 自動回答為預設**（提問上限 10 次，超過改記保守 outcome 走 ADJUDICATION）；另附 LangGraph Studio 設定（`langgraph.json`，`langgraph dev --allow-blocking`）可在瀏覽器看流程與 run；問答階梯 worker → supervisor → **consultant（唯讀，codex read-only 沙箱實測可擋寫入）** → HUMAN_REQUIRED；角色分三個額度池（codex/claude_code 為雙大腦，deepseek 只拿 arbiter＋consultant）；**一輪結束以控制檔為主訊號**（CAO 的畫面狀態退居備位，另給 60s 寬限期讓 agent 收尾），額度用完會被辨識並停下來而不是拿 rate-limit 橫幅當答案。
- **U3 入口一致化（2026-08-24）**：六支 train/eval driver 已統一讀 `universe/tw_long_tb_v1.json`，啟動即 `verify_data=True`，逐檔載入走 `load_universe_frames(..., min_bars=0).require_complete()`；動態 universe 只剩 `UNIVERSE_DYNAMIC_N` diagnostic mode。U3 後研究套件收集 **288 條**；Q-6 invest_ml 側完成後為 **302 條**；接上裁判端 terminal-fill 的 seam 測試後為 **308 條**；D1 釘住 Q6-RL 短尾段限制後為 **309 條**；D2a A-1 provenance 修補後為 **324 條**；artifact/mask 落地後為 **348 條**；A3 T1-smoke 後目前為 **361 條**；S1 短單禁空 sidecar 後為 **367 條**；A6 單標的 enrich/capability 接線後為 **382 條**。
- **A-1 已裁決、落地中**：booked finalist 的**凍結 artifact 已隨 scratchpad 消失**（全機 `lgbm.joblib` = 0
  筆），且 hold-out 訊號序列也不可得；統計欄位與 alpha 維持歷史事實，只補 provenance → [07 §一 A-1](./07-缺料與阻塞問題.md)。
- **可否續做 ML**：可——見 [07 §能不能開始 ML](./07-缺料與阻塞問題.md)。

## 待辦 TODO（依重要性排序）

> 未解問題的權威在 [07](./07-缺料與阻塞問題.md)；本表是跨檔的行動排序。已完成即移除。
> 目前只剩 #1 是軌道 A（不等分點回補，現在就能做）；#5 起是軌道 B（等 G0）。
> 執行順序對齊 [`../task.md`](../task.md)（兩軌排序）；未解項目列於 [07](./07-缺料與阻塞問題.md)。
> ✅ 原 #1「C1 程式修正」已於 2026-08-21 完成（八條全數落地、`pytest` 219 綠），移除。
> ✅ 原 #1「U3 入口一致化」已於 2026-08-24 完成（六支 driver 接上 frozen universe、資料雜湊驗證與 fail-closed frames），移除。
> ✅ 原 #4「S1 短單禁空 sidecar」已於 2026-08-25 完成（`attach_short_suspension` + short mask fail-closed，`pytest` 367 綠），移除。
> ✅ 原 #6「A1-enrich 單標的 `signals(df)`」已於 2026-08-25 完成（缺 symbol/panel-only/source 全 NaN/no-scoreable fail-closed、可驗證 symbol 時走 `enrich_panel(window=...)`、artifact 能力聲明，`pytest` 382 綠），移除。

| # | 待辦 | 為什麼重要 | 出處 |
|---|------|-----------|------|
| 1 | **A-1 registry 修補**：booked v3 的 artifact 與 hold-out 訊號序列已遺失；本地帳本已補 provenance，registry 修補待 director 執行 | online-FDR 帳本需以 additive provenance 註明「artifact 不可得、alpha 仍花掉、不能 bit replay」；執行需 `REGISTRY_DB_URL`，不能由 worker session 代跑 | [07 §一 A-1](./07-缺料與阻塞問題.md)、[`../task.md`](../task.md) A-1 |
| ~~2~~ | ~~**artifact 落地路徑**：改到 repo 內受控路徑（`artifacts/` 已 gitignore，`runs/` 保留舊產物不搬；RL hold-out 路徑已接線，監督式 T3 driver 待補）~~ | ✅ 2026-08-25 完成：`artifact.py` 新增受控路徑與 hold-out mask 凍結，`ledger.py` 驗證後推導 `signal_sequence_available`，`rl_train.py` hold-out 評估先凍 mask 再裁決 | [`../task.md`](../task.md) |
| ~~3~~ | ~~**T1-smoke**：小樣本 readiness 演練（不碰 hold-out）~~ | ✅ 2026-08-25 完成：確定性 15 檔子集產出 manifest/coverage/NaN/leakage/boundary warm-up 五張表，全部 `ok=true`；`report.json` 確定性重跑逐位元相同，TrialLedger readiness entry `holdout_look=false`/`booked=false` | [`../task.md`](../task.md) 軌道 A |
| 5 | **G0 對帳**：broker 兩階段收尾（① raw 回補 2539/2830（2026-08-25 實測，仍在跑），ETA 約 2026-08-27、信心中等；② materialize 仍停在 2026-08-20 19:19、frozen universe 只覆蓋 200/300，raw 完成後須重跑） | broker coverage 需以 `universe/tw_long_tb_v1.json` 交集 300/300 判定，不能用 `broker/` 檔數穩定判定 | [02](./02-資料源與資料現況.md)、[07 G0](./07-缺料與阻塞問題.md)、[`../task.md`](../task.md) 軌道 B |
| 6 | **T1 正式通過**：先用 `manifest_sources=ALL_SOURCES` 重凍 universe，再產全宇宙 all-source manifest、coverage、NaN、leakage、boundary warm-up、TrialLedger | 讓 `full_feature_spec()` 成為可稽核資料/特徵閘門，不碰 hold-out；重凍要跟 G0 同一時點 | [`../task.md`](../task.md) 軌道 B |
| 7 | **T2 select-only A/B**：baseline、新 feature blocks、exit-managed / 成本校準 variant | 用 train/select 或內部 rolling validation 產出唯一 finalist 候選，不用 hold-out 選特徵 | [`../task.md`](../task.md) 軌道 B |
| 8 | **T3 單次 hold-out verdict**：唯一 finalist freeze 後裁決，輸出 p 值、matched-N null、成本敏感度與 overlap | hold-out 只用於凍結後的單次正式 verdict | [`../task.md`](../task.md) 軌道 B |
| 9 | **docs 同步**：T3 後同步 `docs/05`、`docs/06`、`docs/07`、`task.md` 與本 TODO | 維持文件與程式碼/notes 一致 | [`../CLAUDE.md`](../CLAUDE.md) |
| 10 | 盤中/分鐘資料、停牌明確時間軸 | 高難度、低優先 | [07 §一](./07-缺料與阻塞問題.md) |

## 慣例

- 文件語言：繁體中文；程式碼/術語/變數保留英文。
- 本文件集**不重寫** `notes/` 的權威內容，只做索引與橫向彙整；細節有出入時以 `notes/` + 程式碼為準。
- 新增主題請在本頁「文件地圖」或「補充項目」加一列，別讓單一檔案膨脹。
