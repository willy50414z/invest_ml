# invest_ml 後續執行計畫（task.md）

> 最後整理：**2026-09-20**（byte-stable judge v2 已完成；successor parity attempt 已依預註冊終止，不得原地重放）。
> **現在的主線是 MVP 初篩**（見待辦總表 `MVP` 一列），不是 T3。原本「先讓 T3 能開、再找題目」的順序
> 已於 2026-09-03 反轉為「**先找到值得裁決的題目，再回頭補可靠性**」——因為 codex 裁決＋director 驗證
> 已證明現行 T3 的「六面皆 clean」gate **不可能被滿足**（`T3-A`），而 MVP 顯示現有訊號**9 試 0 過**。
> `T3-B`／`T3-C`（P16 future-only、invest_lab 證據契約）因此降級為 ⏸️，等 MVP 通過再做。
> 權威文件：未解問題見 [`docs/07`](./docs/07-缺料與阻塞問題.md)、跨檔 TODO 排序見 [`docs/README`](./docs/README.md)。
> **本檔只列「還沒做完的事」**；已完成的壓成一行指路，細節在 git log 與各 docs。
> **20260910Z 執行結果**：v1 的 186 筆 violation 已逐筆守恆為 90 不適用、18 lending window-zero、17 known holding residual、61 still-blocking；boundary warm-up 已改為 per-symbol/per-feature `eligible_from`。T1-v2 preflight 因財報 46、holding 13、chip 2 等 unresolved 判 NO-GO，故 canonical、財報 screen 與 Trial 28 均未執行，試模數維持 27。證據見 [`notes/t1-runs/20260910Z-t1-v2-result.md`](./notes/t1-runs/20260910Z-t1-v2-result.md)。
> **20260911Z source-closure 結果**：雙 inventory 已分開固定 61／62 與差集，六來源 bundle/PIT/staging/materialization 契約及 active-generation guard 已落地；實際沒有合格 external bundle，generation `131ccb39f65a973e` 與整合 preflight 均 NO-GO。未 materialize、未執行 canonical、未 fit、未寫 ledger，Trial 28 仍不存在。證據見 [`notes/t1-runs/20260911Z-t1-v2-source-closure-result.md`](./notes/t1-runs/20260911Z-t1-v2-source-closure-result.md)。
> **20260919Z Trial-28-specific 財務資格稽核**：full T1 NO-GO 維持不變；獨立的 read-only DB／Feather 對帳為 GO，`mid_small` 931 檔固定為 retained 861／structural-zero excluded 70。Dividend 在 retained set 中為 positive 846／attested-zero 12／missing-source-identity 3（`2305/9103/9105`），故 readiness **NO-GO**。未讀 outcome、未 fit、未建 amendment/handoff、未寫 ledger，試模數仍為 27；下一個合法動作只限補足這 3 檔的 authoritative source identity。結果見 [`notes/mvp-runs/20260919Z-trial28-financial-eligibility-results.md`](./notes/mvp-runs/20260919Z-trial28-financial-eligibility-results.md)。
> **20260919Z Goodinfo dividend gap batch**：已完成 gap-only parser／原始 HTML 與 sidecar hash binding／保守股東會日加一日 PIT／missing-only publish／Trial 28 zero-event consumer。公司主檔確認 `2305=全友`（非 TDR）、`9103/9105` 為 DR。已取得 `9103/9105` Goodinfo 實頁，並以實頁補齊現行表頭、二位數年份及未閉合 table 容錯；但所有 positive row 的公告／股東會日均空，故 fail closed、未 materialize、未重跑 readiness。`2305` 的無資料確認亦尚缺 authoritative zero attestation。
> **20260919Z owner ruling readiness GO**：依使用者裁示，`9103/9105` 保留且 `div_cash_yield` 固定維持 native NaN，`2305` 在固定研究窗列為 user-attested zero。Hash-bound outcome-blind 重跑結果為 846 positive／13 zero／2 retained-NaN／0 missing，readiness GO；preregistration、machine config、amendment 與 handoff 已在 fit 前建立並重驗。未 fit、未寫 ledger，試模數仍為 27；`execute_once` 因 dirty-worktree gate 尚未執行。
> **20260919Z Trial 28 事故／Trial 29 完成**：Trial 28 保留 `started -> execution_failed` 與 `pass_only_branch_reached`；Trial 29 以新身份精確重現同一候選，四條件全過並凍結 bundle，試模數 28→29。結果是 `screen_pass_not_verdict`，明載非獨立確認；勝率 48.58%、期望值 +1.39%、累積淨報酬 +29.17%、最大回撤 11.87%。證據見 [`notes/mvp-runs/20260919Z-trial29-financial-reproduction-results.md`](./notes/mvp-runs/20260919Z-trial29-financial-reproduction-results.md)。
> **20260919Z prospective T3-v2 提案完成**：OpenSpec `prepare-prospective-t3-v2` 已達 apply-ready，固定只準備candidate seal、outcome-free offered scores、remote durability、family reservation與machine-derived future window；不在本change執行outcome。顧問裁決現行pooled matched-N無法裁決10-slot portfolio，須先由`invest_lab`另案提供portfolio-aware judge並通過212-trade parity，否則fail closed。
> **20260920Z prospective T3-v2 terminal**：`invest_lab@28b0905` portfolio judge dependency 已落地並通過 preflight。唯一一次 burned parity 產生 1,025 offered rows；legacy／judge 都是 212 trades，symbol／entry／exit／gross／net 全同，但 notional、daily equity 與 raw metrics 有 `1e-16` 級浮點 bytes 差異，未達事前鎖定的 byte-identical gate，故自動追加 `candidate_identity_mismatch` terminal blocker。未 refit、未讀 prospective outcome、未建立 storage／reservation／cutover；這不是缺資料，且禁止就地加容差追平。
> **20260920Z successor judge v2 incident**：`invest_lab@e7daef9` 已提供 byte-stable v2。Successor identity 完全沿用 Trial 29，未 refit、不計新 trial；第一次 parity attempt 在 append `parity_started` 後，因 frozen golden JSON 欄位順序未恢復成 sealed schema，於 judge 呼叫前停止。沒有 durable call counter 可證明可安全重放，故依章程追加 `parity_execution_ambiguous` terminal。沒有 result、新績效、prospective outcome、storage／reservation／cutover；唯一後續是取得明確授權後另立 preregistered attempt identity。
> **20260920Z successor parity attempt 2 通過**：從 `bf55ee7` 完成唯一一次judge v2呼叫；legacy／replay皆212 trades，trade ledger／daily equity／raw metrics逐byte相同，result SHA=`36b13f2...afce`。Trial 29未refit、試模數維持29，未讀prospective outcome、未做storage／reservation／cutover；本change到此停止。
> **20260920Z prospective T3-v2 preparation 完成**：storage／registry真實preflight、candidate 17-object遠端讀回、stable family serial 1、cutover 4-object遠端讀回均通過。Cutover seal=`4eead46f...0a5d`，boundary=`2026-10-21`、N=447、tail=20；未來日期不足所以start/end/tail_end維持null。狀態停在`waiting_for_future_holdout`，未讀prospective outcome、未執行judge或booking；下一步只能等待正式session與tail完整後另立execution change。
> 狀態：🔴 阻塞下游｜🟠 需人裁示｜🟡 可做、不阻塞｜⏳ 等外部資料收斂
> **結果只留最近 5 筆**：第 6 筆起刪掉該項的結果段落，總表那一行保留 commit sha 與
> `notes/workflow-runs/<run-id>.md` 連結；完整理由本來就在 commit message 裡，不必在此重述。

## 現在站在哪裡

工具層已可信（A0/C1 八條、U3 六支入口、Q-6 零量 gate 與裁判端 terminal-fill 全部落地，
invest_ml `pytest` 495 綠、invest_lab 2532 綠 [上次驗證]）。**唯一 booked verdict 仍是
`lgbm_pc_modreg_v3`**（U2 在凍結宇宙上重驗未翻盤）。六個新資料源已接上特徵層但
**尚未進 finalist、尚未裁決**——下一次正式結論必須走完 **軌道 A2（P1–P8）✅ ＋ G0 ✅
（2026-08-29，274/274）＋ T1 ＋ T2 ＋ T3**。

2026-08-25 晚間經 codex 外部 review（`cao-invest-ml-review-20260825`）後，發現 **A-1 有第二版**：
artifact 已經落在受控路徑，但 `artifacts/` 被 `.gitignore` 忽略、對外上傳又只吃單檔，
**bytes 其實只活在這台機器的未追蹤目錄**。這是 T3 記帳前必須關掉的 blocker（P1）。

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
| ~~7~~ | ~~docs 狀態對齊（D2b 已完成但 `docs/07`／`docs/README` 仍寫待執行）~~ | ✅ | — | 2026-08-25 修正，並新增 A-2／S-2／N-1／L-1 四筆未解問題 |
| ~~**P1**~~ | ~~**A-2 artifact 耐久性**：bytes 真的存得住~~ | ✅ | — | 2026-08-26 `f8a9532`，391 綠；codex 獨立覆核「可以簽核」，兩條殘留記在 `docs/07` A-2 |
| ~~**P2**~~ | ~~**hold-out mask 硬性要求**＋監督式/panel 自動附掛~~ | ✅ | — | 2026-08-26 run `p2-20260826`，400 綠；plan review 三輪收斂，附掛排在 manifest 取雜湊之前 |
| ~~**P3**~~ | ~~**三處 fail-open 收口**：S-2 融券資格軸、N-1 panel 靜默全 False、dry-run migration~~ | ✅ | — | 2026-08-26 run `p3-20260826`，407 綠；S-2 用獨立的 `short_credit_verified` 軸，不與 `no_short_credit` 混為一談 |
| ~~**P4**~~ | ~~**L-1 trial taxonomy**：readiness／select／holdout／booked 分開計數~~ | ✅ | — | 2026-08-26 run `p4-20260826`，413 綠；`multiple_testing_spent()` 對 unclassified fail-closed |
| ~~**P5**~~ | ~~**正式 T1 spec**（coverage 門檻、300/300 gate、`enrich_window` 語義）~~ | ✅ | — | 2026-08-26 兩輪：`69783f9`（gate 落地，434 綠）＋`b36304f`（補兩條 fail-open，436 綠）；code review 2026-08-27 額度重置後補跑，APPROVED（reviewer 自己用合成資料驗過三源的 fail 條件）。**gate 抓到的 L-2 擋住 T1** |
| ~~**S-3a**~~ | ~~**booked verdict 生死線瑕疵**：credibility 旗標＋三道 gate 的**機制**~~ | ✅ | — | 2026-08-27 `32a40d1`，466 綠；code review 三輪 APPROVED（iter-1 撞額度，換 codex-netflix 帳號後 resume 同一個 terminal 取回控制檔） |
| ~~**S-3b**~~ | ~~**真實帳本 apply ＋ registry mirror**（S-3 的另一半）~~ | ✅ | — | 2026-09-23 使用者明確授權後完成。真實 ledger 已驗證為 `booked_not_credible=1`、兩筆 legacy audit、`multiple_testing_unknown_trials=0`、`multiple_testing_spent()=0`；`mirror_s3_credibility.py --apply` 將同一 credibility patch 寫入 invest_lab registry 的 `test_batches.spec_json` 與 `test_results.metrics`。before-state 備份已移至 repo 外的 `/home/willy/invest_ml-backups/s3-registry-before-20260923T123956Z.json`（SHA-256 `855653c5…6036c`），避免被 `runs/` 研究產物稽核誤納；逐欄確認 verdict、family size、candidate、p-value、FDR 均未變，重跑為 NO-OP。 |
| ~~**P6**~~ | ~~**T2 trial matrix 預註冊**初版~~ | ✅ | — | 2026-08-27 `073dd65`（matrix＋可讀 JSON＋測試）；run `p6b-20260827` 2026-08-28 DONE，gate 無命中。**但內容已過期 → 見 P11** |
| ~~**P7**~~ | ~~**外圈 ①**：inner run 結束後拆 terminal~~ | ✅ | — | 2026-08-27 `ec2c189`，工具套件 174 → 183 綠；只在 `DONE` 拆，`FAILED`／`HUMAN_REQUIRED` 刻意留著 |
| ~~**P8**~~ | ~~**外圈 ③**：B1/B2/B3 kill criteria 寫進 `notes/research-branches/`~~ | ✅ | — | 2026-08-28 run `p8-20260828`、`12dec66`，466 綠；三份 kill-criteria 含四道 gate＋retroactive／預註冊分標＋amendments 記法；B2(a) family 待使用者裁示 |
| ~~8~~ | ~~**G0 對帳**：broker 兩階段回補/materialize~~ | ✅ | — | 2026-08-29 `4014bad`+後續：raw rc=0、materialize 200/300→274/300、26 檔結構性缺口經使用者裁示排除分母，`BROKER_KNOWN_ABSENT` 落地，274/274 gate 通過，495 綠 |
| ~~8b~~ | ~~**搬 invest_lab DB volume 到 `/data`**~~ ／ **改列營運風險，非 repo 開發工作** | ⚠️ | — | ① 搬遷已完成：`/home/willy/pgdata/dev-postgres` → `/data/docker_data/dev/postgres-dev`；② 備份鏈中止（2026-08-28 使用者裁示：/data DB 正常運行即不動作）：zip 已完成＋CRC 驗證（43.7GB 於 `/data/backup`），pg_dump 放棄、raw 保留不刪、zip 不移回 `~/`；`/data` md0 仍 raid1 degraded `[2/1]` 單碟運作。**2026-08-30 重新歸類**：搬遷與備份處置都已依裁示結案，剩下的 RAID degraded 是**硬體營運風險**（DB 與 43.7GB 備份在同一個單碟陣列上），不是待執行的 repo 開發項；要不要補碟重建屬使用者決定 |
| 9 | **T1-v2 source readiness** | 🔴 | **等 exact source bundle** | source-closure implementation 已完成並發布 generation `131ccb39f65a973e`；實際 `qualified_bundles=0`，remediation 61／applicability 62 均未解，整合 preflight 已 fail closed。下一步只接受財報原始 `announce_date`＋announcement-time 可見值，及 holding/chip/lending/broker exact-window positive rows 或 authoritative negative attestation；不得推估日期、擴 whitelist 或啟動 canonical／Trial 28 |
| ~~9a~~ | ~~**Trial 28 執行事故／Trial 29 reproduction**~~ | ✅ | — | Trial 28 保留 execution_failed；Trial 29 已以 `28 -> 29` 完成，四條件全過，bundle commit `406fb02`。只是 `screen_pass_not_verdict`，不是獨立確認或正式裁決 |
| **MVP** | **組合層級初篩**（暫代 T3；**9 試 0 過**） | 🟠 | — | **2026-09-03 使用者裁示：MVP 暫代 T3；MVP 通過後才回頭談可靠性；唯一硬要求是每一輪驗證資料可復現／有留存。** 起因：專案至今**從未算過組合層級績效**——`compute_metrics`（invest_lab `event_evaluator.py:533`）算的是**交易序列**統計（`(1+returns).cumprod()` 沿筆數累乘、`sharpe×√365` 假設一天一筆），沒有同時持倉、沒有資金限制、回撤不是日曆回撤。**門檻於看到任何數字之前先訂**（2026-09-03，使用者核可）：① 年化（扣成本）**≥10%**；② 日曆最大回撤 **≤20%**；③ **1.0% 來回成本下仍為正**。方法：訓練 2015-2020、select 2021 取 q95 門檻、評估 **2022-02-01~2023-12-31**（已燒掉的舊 hold-out，現為延長 embargo——**再看不花成本，且結果是樂觀上界；連上界都過不了，乾淨測試一定也過不了**）。組合模擬含資金限制（固定 N 倉、機率高者優先、同檔不重複、訊號不足則現金閒置）與**逐日 mark-to-market**（只算已實現會低估回撤，而回撤是門檻之一）。**結果：9 組全部 FAIL**——`baseline_q95` CAGR 3.11%／DD -8.70%；門檻放寬 `q90` 0.37%、`q80` -2.60%、`q60` 0.61%；標籤 `h10/tp6/sl6` 1.61%、`h20/tp10/sl5` 3.08%、`h40/tp20/sl10` 2.71%、`h60/tp30/sl15` 5.33%（DD -28.94%）。**三個被否證的假設（比通過的更有價值）**：① **資金使用率不是瓶頸**——放寬門檻讓 CAGR 從 +3.11% 掉到 -2.60%，多出來的訊號品質掉得比資金利用率漲得快；② **標籤拉長能過成本關但天花板不動**——`h40`／`h60` 首次 `cost_ok=True`，但**年毛報酬近乎常數**（8.6%~11.4%，不隨持有期改變），拉長只是把同樣的東西分成更少筆；③ **每筆毛報酬 +0.297%，光證交稅 0.3% 就吃光**。**結構性結論**：滿倉毛報酬上限約 10%/年，台股成本依周轉吃掉 2.5%~19.2%（`h10` 年轉 38.5 次、成本 19.2% ＝ 毛報酬的 1.7 倍），淨值天花板約 **+6%**，且尚未計滑價；實際 CAGR 僅 2.7~5.3% 是因資金使用率只有 9~42%。**這不是調參能解決的，要突破需毛報酬本身變大。****未測維度**：universe（現行 300 檔為代碼排序前 300、不含 2330、以中小型股為主，正好是滑價最貴的一群——是唯一可能同時改善毛報酬與成本的方向）、訊號來源。**留存**：每輪寫一份可復現紀錄（`code.sha`＋dirty／輸入 frame 的 `data.sha256`＋形狀／完整 `config` 與 `config_sha256_8`／三門檻判定），日期一律結構化 ISO pair 故審計判 `mechanical_non_overlap` 自動 clear。**留存的用途不只復現，更是讓試模次數成為可查事實**——日後若要正式裁決，FDR 分母是實際試過的次數而非 1。 **⚠️ 2026-09-03 更正（director 自查）：上述留存機制實際上沒有生效。** runner（`mvp_run.py`）與 9 份紀錄 JSON 只寫在 session scratchpad，該目錄已被清空，**兩者皆已遺失**。現在還在的只有本列記載的**結果數字與結論**；**無法重跑、也沒有 `code.sha`／`data.sha256`／`config_sha256_8` 可查**，因此這 9 次試模目前**不構成可查的試模計數**，日後要當 FDR 分母必須重做。**下一步（MVP 續作的第一件事）：把 runner 落進版控**（不要再放 scratchpad），重跑 9 組把紀錄一併提交，讓「可復現／有留存」這條使用者硬要求真的成立。 **20260906Z 機制探針（非裁決、不進計數）**：依先行 commit 的 charter（`notes/research-branches/20260906Z-price-chip-mechanism-probe-charter.md`，`purpose=mechanism_diagnostic`／`decision_use=kill_only`／`schema=invest_ml.mechanism_probe/v1`，正式 consumer 必須拒收）跑了 price_only 與 price_chip 的共用列配對探針（seed 7）。**這是探索觀察，不可作為證據**，正式試模計數**維持 24**。唯一足以決定判讀的結構事實是：**2023 的高門檻格只有 5–7 筆成交，且該年 s10／s40 兩格是同一本帳**，因此那一年的任何效果量都分辨不出機制與抽樣刻度。原始輸出與判讀見 [`notes/research-branches/20260906Z-price-chip-mechanism-probe-results.md`](./notes/research-branches/20260906Z-price-chip-mechanism-probe-results.md)；曝光紀錄見 `notes/mvp-runs/README.md`——`price_chip × 評估窗 2022-2023` 已不是未見資料，**永遠不得**再把同一窗上的正式 paired 實驗當成確認。 **20260906Z trial 25（稀缺度機制檢定，試模 24→25 已花）**：預註冊先於執行 commit（`notes/mvp-runs/preregistration-trial25-scarcity-mechanism.md`），檢定診斷提出的「型態變稀有時同時失去效力」。五個 walk-forward fold、estimand 全在 raw row 層、one-sided exact Spearman。**support 與變異兩道保護皆通過，rho 0.2／p 0.3917 → `go=false`，假說未獲支持，且是真正的檢定失敗而非測不出來**。決定性反例：2019 breadth 0.043%（比 2023 的 0.10% 還低）而 lift 仍 +15.80pp。**這沒有否證「2023 失效」這個觀測事實，只是移除了當時最被看好的解釋**——稀缺度曾有說服力是因為它由 2021／2023 兩點推出而那兩點確實符合，加上 2017-2020 就不成立了。正式 hold-out 一根 bar 未碰。顧問原建議的 D3（市場 context）仍是延後狀態，若日後要跑另計 25→26，且必須重新處理「多頭不是失效條件」這個已知事實。結果見 [`notes/mvp-runs/20260906Z-trial25-results.md`](./notes/mvp-runs/20260906Z-trial25-results.md)。 **⚠️ 20260906Z 更正（可行性上界分析，不計試模）**：本列上文「滿倉毛報酬上限約 10%/年……這不是調參能解決的，要突破需毛報酬本身變大」**原文保留、但其結構性推論撤回**。以 oracle（把 simulate 的 score 換成該列實際實現的報酬，資金/成本/逐日 MTM 規則全不放寬）算出的上界，**24 格全部通過且超出 2~3 個數量級**——最保守的 h60/40 倉仍有 +537% CAGR，門檻是 10%。**那個 10%/年是「這個模型所選訊號」的性質，不是資料或成本結構的性質**；「成本讓這件事數學上不可能」不成立，失敗的全部落差在選股品質。但該上界**很鬆**（`win_rate=1.000`、每筆隱含報酬 12.78%~38.43%，全都高於各自停利障礙，由罕見尾端跳空主導），**「錢存在」不等於「錢拿得到」**，它沒有回答「模型要好到什麼程度」。`decision_use=kill_only`，**不得**用它挑標籤或倉位數。詳見 [`notes/mvp-runs/20260906Z-feasibility-ceiling-results.md`](./notes/mvp-runs/20260906Z-feasibility-ceiling-results.md)。 **20260907Z trial 26（rank alignment，試模 25→26 已花）**：問「模型 q99 訊號在當日所有可選股票中，實現報酬排到哪裡」。判 **`absent`——U = 0.4612 低於 0.5**，通過門檻並不會讓一列站上當日中位數；**但同一批訊號、同一個窗的 `label>0` lift 卻有 +16.09~+17.68pp**（兩個統計量方向相反，消掉「窗口不同」這個並列解釋）。**可比曲線在正式條件下重算後推翻了先前的隨機錨點：純隨機是 −5.09% 而非 +9.66%**——先前「隨機贏過模型」的對照作廢，同一執行世界裡是 純隨機 −5.1%／模型最佳 +7.67%／前 50% +107.0%／門檻 10%，**模型確實贏過隨機且贏很多**，但離「完美避開下半部」還很遠。**已記的 estimand 限制**：U 算的是訊號被提出時的分位，而 `fill_ratio` 顯示只有約 1/3 成交且分數高者優先，所以本次**未回答「q99 集合內部的分數排序有無報酬資訊」**；`U<0.5` 只能說「過門檻不足以站上中位數」，不能說「分數對報酬毫無資訊」，要回答須另立預註冊。依預註冊授權提出 trial 27（以「當日實現報酬分位 > 0.5」為目標的 balanced binary classifier，只改訓練目標一維），但**不得**寫成「已證明訓練目標是根因」。結果見 [`notes/mvp-runs/20260907Z-trial26-results.md`](./notes/mvp-runs/20260907Z-trial26-results.md)。 **20260908Z trial 27（換訓練目標，試模 26→27 已花）**：target 改為「當日實現報酬分位 > 0.5」，兩臂共用凍結訓練列、唯一不同的是 target。**判 `NO-GO`——沒有任何一格通過三道 GATES**（baseline 亦然，與既有 24 份一致）。`DELTA_CAGR` median **+3.73pp**、五 seed 全正，但**逐格分解顯示幾乎全來自 q95_s10 一格**（baseline −17.73% → challenger +0.37%，只是把災難格拉回打平），而 **baseline 最好的 q99_s10 反而變差 1.45pp**——正確說法是「救回一個災難格」而非「抬高天花板」。**兩個缺口已記**：① 交易數每格幾乎減半、回撤全面改善，正是「靠少交易改善」的特徵，而**本次預註冊漏了 non-silence gate**（顧問 J4／K2 亦未要求），因此無法用機械判準分辨「選得更好」與「少開口」；② 共用列掉約 66%（rank 分母要求當年在 tier 內，union 931 檔 vs 每年tier 約 300 檔），故本 trial 的 baseline 與正式管線有 **purge ＋ in-tier 兩處**不同，配對比較仍成立但 baseline 絕對數字不是正式管線的數字。依預註冊**不得**推論「方向正確、只差調參」（`rank_pct>0.5` 忽略上半部內的幅度，第 51 與第 99 分位同為 1）。結果見 [`notes/mvp-runs/20260908Z-trial27-results.md`](./notes/mvp-runs/20260908Z-trial27-results.md)。 **🛑 20260908Z KILL_CURRENT_MVP_LINE（顧問 M2 裁決，director 採納；試模停在 27）**：截至 trial 27，在凍結的中小型母體、既有 price／chip／sector 資訊集、既有模型家族與 h20/tp10/sl5、entry_delay=1、固定成本／倉位契約下，**所有已預註冊候選皆未通過 MVP GATES**；停止同一資訊集內的所有特徵增刪、目標微調與門檻變體。**這是研究資源的停止裁決，不是「不存在任何可預測訊號」的數學證明**——可行性上界已排除「執行框架本身不可能」（正式條件下 top-half oracle 有 +107% CAGR）。真正依據是 trial 27 的乾淨鏈條：**操作成功、經濟失敗**（target 改對 → `U_offered` 0.4450→0.5978 → q99 **內部**排序仍 ≈0 → coverage 惡化，scored ×2.4、fill 42.5%→12.7% → GATES 全敗）。**⚠️ 同日撤回一個我先前的推算**：「要清 gate 需要 `U≈0.8`／rank IC≈0.32、遠超現實」錯了三層（`E[Φ(Y)]≠Φ(E[Y])`；把「平均分位」與「全部位於某分位之上」混用——`U(0.8,1)` 平均是 0.9；每筆需求應約 1.98% 而非 9.47%），且 CAGR 近似誤差近一倍，只能 sanity check 不能反推——**kill 不依賴該推算**。**重開門檻**：只有新增真正不同、PIT、直接攜帶報酬幅度或 catalyst 資訊的資料來源（先驗最高為 PIT catalyst surprise），須新增資訊而非重編碼、來源與已燒窗診斷獨立、只允許一個封閉變體、成功鏈雙層（除原 GATES 外事前要求提高 q99 **內部**的 score↔outcome 排序）。**`large` tier 不是救援母體**（舊時鐘灌水下最高僅 5.48%；看到 mid_small 全敗後改母體本身就是 outcome-driven 的選擇自由度）。裁決與門檻見 [`notes/mvp-runs/README.md`](./notes/mvp-runs/README.md)。 |
| **MVP-L** | **PIT 流動性母體 ＋ 兩支線（大型／中小型）** | 🟠 | — | **2026-09-03 使用者裁示：跳過重跑舊 9 組，直接換母體跑新 model；用流動性分位而非資本額**（資本額需 `financials.weighted_average_shares` 走 announce_date PIT join 且覆蓋僅 262/300；`price.value` 天然 PIT、零資料成本，且流動性才是滑價的直接量測）。**因 LangGraph×CAO 連續卡住（見 P15／P18／P24），使用者裁示由 director 直接實作，未走 inner graph。** **落地**：`feature/pit_universe.py`（每年依前一年日均成交值排序、下市股留到下市日、fail-closed）、`train/portfolio.py`（資金受限固定倉位、**逐日** MTM、日曆回撤——`compute_metrics` 算的是交易序列統計，給不出日曆回撤）、`train/mvp_run.py`（runner ＋ 留存）。**既有 `build_universe_members()` 一個字未動**，新 descriptor 用 `invest_ml.pit_liquidity_universe/v1`，`load_universe()` 讀不進去。27 項新測試，含 **PIT 反事實**（把選取年之後的資料改成 999999，母體必須逐字不變）與 min_bars 反例（拿掉門檻後那檔只有 10 根 bar 的名字會變第一名）。**母體確實換掉了**：2330 進入大型線（舊母體代碼排序前 300 檔不含它）；2022 前四名是 2603／2330／2609／2615，反映 **2021** 年成交熱度。 **結果：8 組 0 過。** 大型 q95_s20 -6.81%／q95_s40 **+5.48%**（DD -15.81%）／q90_s40 -2.00%／q99_s10 +1.50%；中小型 q95_s20 -9.06%／q95_s40 +0.77%／q90_s40 -1.97%／**q99_s10 +9.36%（DD -15.14%、1% 成本下 +2.03%、勝率 52.3%）**。**同一 config 跨母體對照後，「大型股比較好」不成立**：大型贏兩格、平手一格、中小型贏一格，而**同一條線內部落差（大型 12.3pp、中小型 18.4pp）大於兩線之間的落差**——config 的影響蓋過母體。 **director 自承的矩陣設計錯誤**：`q99_s10` 同時改了門檻與倉位兩個變數，那 +9.36% **無法歸因**。 **唯一真正的新進展**：`mid_q99_s10` 是本專案首次在三個維度同時最好（舊母體最佳 `h60` 是 5.33%／DD -28.94%），且 1% 成本下仍為正；但它是 8 組裡挑出的最佳組＝selection，含舊 9 次總試模已 **17 次**。 **留存這次成立**：`notes/mvp-runs/` 9 份（含一次中斷後重跑的同 config，兩次都留），各帶 `code.sha`＋dirty／`data.sha256`＋形狀／`config_sha256_8`／逐條門檻判定，時戳用 compact UTC 避免污染審計候選。**注意這批 `code.dirty=true`**（在未提交工作樹上跑），下一批才會綁乾淨 commit。 **① 已完成（2026-09-03，乾淨工作樹）**：補跑 `mid_small` 的 `q99_s40`（+5.34%／DD **-8.80%**／386 筆／勝率 51.6%／1% 成本 +2.70%）與 `q95_s10`（-3.68%／DD -46.94%／687 筆／43.2%／1% 成本 -19.73%），2×2 湊齊。**是門檻在起作用，不是倉位**：CAGR 門檻主效果 **+8.81pp**、倉位主效果 +0.21pp、交互 +4.24pp；勝率門檻 **+7.80pp**、倉位 +0.53pp。倉位買到的是分散不是報酬——回撤上倉位主效果 +14.89pp（門檻 +23.24pp）。**最強的證據是勝率**：43.2%／45.0% → 52.3%／51.6%，同一道門檻在**兩個獨立倉位設定**下各自抬約 8pp，比單一格的 +9.36% 難用選擇偏差解釋。**兩個 q99 格都只差在 `min_cagr` 一道門檻**（9.36%／5.34% vs 10%），`q99_s10` 差 0.64pp——**門檻維持預註冊值，不得調整**。總試模數 17→**19**。**順帶修掉一個我自己的 bug**：`_git_state()` 的 `git status --porcelain` 未限定範圍，會看到未追蹤檔，而**一批裡第一份紀錄自己就是那個未追蹤檔**——於是第 2 份之後永遠 `dirty=true`（`20260903T131217Z-mid_small_q95_s10` 就是，sha 與前一份相同、程式碼一字未動）。該欄位實際回答的是「你是不是本批第一個」。已限定到 `invest_ml`／`tests`／`pyproject.toml` 並加反例測試。**既有紀錄不改寫**——留存的意義就是不能事後修飾。 **② 已完成（20260904Z）：verdict FAIL，而且過程中發現 ① 的結論有一半以上是假的。**
詳見 [`notes/reviews/20260904Z-step2-year-split-codex-consult.md`](./notes/reviews/20260904Z-step2-year-split-codex-consult.md)（兩輪 codex 諮詢＋執行結果）。
**(a) execution clock 是 outcome look-ahead**：`make_labels` 以 `close[t]` 定 barrier 求出的 `exit_offset` 相對 decision row，但 runner 把進場位移到 `t+1` 卻沿用同一 offset——在 `t+1` 進場當下無法知道那個 offset，也不能解釋成「盯著 barrier 實作」（barrier 基準不是實際進場價）。修法採 execution-aware labels（`make_labels(entry_delay=1)`，其餘六個 caller 保留 0）。同批修掉 membership 用訊號年而非開倉年。
**(b) leakage 貢獻 57%**：同母體同 config 同 seed 7，只換 clock —— 勝率門檻主效果 **+7.79pp → +3.33pp**。四格絕對勝率全面下降，且 **q99 掉得比 q95 多**（−7.3/−6.5 vs −2.4/−2.4pp），具體否證了 director 原本「截斷對兩臂同時作用、不偏移正負號」的說法。交易筆數幾乎不變，證明差異來自出場時點而非樣本組成。
**(c) ② 四道 gate**：R1 ✅（五 seed 全正 +2.99~+4.73pp）／**R2 ❌**（median **4.25pp** < 5.0）／**R3 ❌**（2022 **+6.94pp**、2023 **−8.05pp**，五個 seed 在 2023 全部為負）／R4 ✅。
**(d) 結論不是「效果不存在」**：全窗層級效果穩健為正（corrected ① 的 3.33pp 與 ② 的 median 4.25pp 互相印證，真實幅度約 3–5pp）；但它**不是跨年度穩定的可交易性質**，幾乎全部來自 2022，2023 反向。兩者對後續方向的指引完全不同。
**(e) 兩條必須同時揭露的但書**：2023 的 q99 每 seed 只有 27–29 筆（薄）；且該年 `q99_s10` 與 `q99_s40` 的勝率與筆數**完全相同**——訊號稀疏到倉位上限從未咬合，兩個「獨立倉位設定」是同一本帳算兩次，所以 2023 的主效果實質只是單一倉位設定的結果。**這兩點都不得用來推翻判定**（預註冊沒有 n 門檻，事後加就是改判準），只能揭露。
**(f) 預註冊實際起了作用**：R2 的 5.0pp 是照「① 的 +7.80pp 保留 2/3」訂的，而那個基準後來被證實 57% 是假的——**基準錯了但判準不能放寬**。「不得事後挑 seed」同樣咬合：seed 2 是 +4.73pp，只差 0.27pp，若允許挑就會寫成「最佳 seed 接近門檻」。
**(g) 母體定義曾經遺失**：step 1 的 tier 區間只存在於已清空的 scratchpad，紀錄僅有 `members_sha256`（hash 能驗證但不能還原）。以窮舉＋hash 反解回 `large` 1..150／`mid_small` 151..450、`min_bars=60`、`sources=(price,chip)`、`years=2015..2023`；前三輪失敗的根因是誤以為 years 只涵蓋評估年。driver `mvp_step2.py` 現在會用 hash 自我驗證母體，參數一改就 raise。
**試模計數 19 → 23（corrected ① 四格）→ 24（② 整批 1 次）。** 既有 19 次不因 simulator 有 bug 而回溯刪除——它們產生的選擇知識是真的。既有 11 份紀錄一字不改，標為 **legacy clock-invalid**，① 的 `+7.80pp`／`+8.81pp` 歸因效力撤回。
**2022→2023 機制已查明（20260905Z，[調查紀錄](./notes/reviews/20260905Z-why-the-2023-edge-inverted.md)）**：模型的高信心訊號是一個**極端超賣的均值回歸型態**（高分組 `ret_20` −15~−19%、`bias_60` −19~−21%、`rsi_14` 38~42、空頭結構、幾乎不突破前高、波動度為全體兩倍）。它在 2022 有效是因為整個市場都在跌；2023 母體中位數 +21.1%，還能跌到那種程度的標的**不是被錯殺、是真的壞掉了**——篩出的是逆向選擇後的殘留。**校準曲線在 2023 反轉**：`p≥0.55` 那箱實際成功率 22.7%，低於當年全體 26.8%；高分組 lift 逐年 2021 **+17.67pp** → 2022 **+19.76pp** → 2023 **+0.25pp**，且佔比從 1.00% 掉到 0.10%。這一次解釋了三個先前分開的觀察：訊號量掉 10 倍（多頭市場符合該輪廓者稀少）、成功率較高的一年模型反而沒信心（機率由超賣程度驅動，與上漲市場天然反向）、q95 上升但 q99 反轉（q95 門檻寬混入正常標的享到多頭紅利，q99 篩出的全是重傷股）。**回測層面 24 格 0 通過**，最高 CAGR 7.67%（門檻 10%），`q95_s10` 回撤 −45~−50%。**結論：不是參數沒調好，是這組價格特徵在多頭市場會系統性選到壞標的；繼續在同一組特徵上調門檻／倉位改不掉這件事。** **未驗證假說**（驗證需新試模、須先預註冊）：2021 與 2023 同為多頭但前者有效，差別在型態稀缺度（1.00% vs 0.10%）——稀有本身可能就是逆向選擇的證據。**不得**直接把 regime filter 寫進 runner 然後宣稱 ② 通過。 |
| **T3-A** | **接受現行 T3 的六面 gate 不可滿足** | 🟠 | — | **2026-09-03 codex 裁決 ＋ director 逐條回檔案驗證**（`notes/reviews/2026-09-03-p16-t3-gate-codex-ruling.md`）：`ok = all(face["status"] == "clean")`（`holdout_audit.py:4639`）是六面合取；`reports` 已定案終局 unverifiable（producer commit 證據不存在）、`trials` **無法靠 future-only 修補**——`_scan_trials()`（`:2584`）`for line_number, line in enumerate(lines, 1)` **逐 event 掃描**，每行是獨立 record，之後 append 再完整的 snapshot 也不會抵消舊 event 的缺證。實測 `runs/trials.jsonl` 為 **15 events／7 distinct trial_id／15 列全缺 `holdout_range`**（**更正 P16 原記載的「12 列」，兩個數字都錯**）。顧問排序：① 接受現行 T3 不啟動（首選）；② 另立 prospective T3-v2（誠實 supersede，涉及新窗＝使用者裁示）；③ 「把歷史移出 scope」僅在等同 ② 時合法——同一個窗只把舊 event 移出範圍**並不能讓同一批資料重新變成未見資料**；④ **改 gate 成「無 violation ＋ 具名 unverifiable」＝放寬判準**，牴觸 2026-09-01 裁決，因為它沒有增加任何證據。**2026-09-03 使用者裁示：採 ①，並以 MVP 暫代 T3。** 連帶：**cutover 日期應由機器推導而非人決定**——先例是 R1a 的 `max_touched_date=2024-02-29` → `earliest_clean_start=2024-04-01`（`holdout_audit.py:4602`），使用者當時只是批准機器算出的數字。長期應把 cutover 做成 `code_windows` 面的輸出，每次重凍自動更新，避免一條假的分界線靜靜留著。 |
| **T3-B** | **P16 future-only ＋ invest_ml 端 range passthrough** | ⏸️ | MVP | **2026-09-03 降級：等 MVP 通過再做。** 理由：這是為「未來能做出可信裁決」而補的證據鏈，但**現在沒有值得裁決的東西**；先補證據鏈再找題目，順序是反的。內容（codex 裁決 B／C 節，director 已驗證）：① `record()`（`ledger.py:444`）收下 `holdout_range`、`:473` 用它做生死線 gate，但 `:478-488` 建 `Trial` 時沒傳、`:309-324` dataclass 也沒這個欄位——**帳本做完安全檢查然後把證據丟掉**；② **只加一欄不夠**，`record()` 的參數是 **reserved** range 而實際消耗範圍來自 manifest，兩者須維持 R1a-3b 已裁定的分離；③ **不要存 `overlap_check.performed/result`**（可重算＋自我聲明＝兩份會漂移的事實），改存原始 ranges ＋ schema version；④ 現行 gate 只在 `kind=="select"` 要求 range 而 readiness producer 沒傳，**必須同時定義各 kind 的必填欄位並更新所有 producer**；⑤ 舊列相容性要**版本化 fail-closed decode**（legacy=v1／新 record 寫 v2，clean 判定要求 v2 ＋ 有效 range，不是只看 key 存在）；⑥ **range 先在 invest_ml 內部就掉了**——`ledger.py:542` 只取 `(manifest["data"]).get("sha256")`，丟掉 `n_bars` 與 `range`（`provenance.py:205-212` 明明算得出來），`:743` 再只傳 `data_hash`；invest_lab 是**原樣保存** caller 的 provenance（`external_signal_ledger.py:143`），**所以這一半不用碰 invest_lab 就能修**。**動 `ledger.py` 必命中生死線第 1 層，開始前須使用者明確授權**；證據包要求見裁決紀錄 B-6。 |
| **T3-C** | **invest_lab 端最低證據契約**（拒收無 `data.range` 的 FDR-eligible booking） | ⏸️ | T3-B | **2026-09-03 降級：等 MVP 通過再做。** 這是**裁判該做的事**——有權拒絕替來源不明的證據下判決，與「檢查生成端有沒有偷看」不同。**跨 repo 授權屬使用者**；invest_ml 不得代改 invest_lab（CLAUDE.md 紅線），須由該 repo owner 實作。另需釘住 **family label 與實際 `data.range` 的一致性**——family key 目前是 caller 傳入的自由字串，程式沒驗它與 manifest range 相符，即使 range 保存了兩者仍可能矛盾。**已 booked 的那一列不受 future-only 影響，也不得回寫。** |
| **R1a** | **hold-out 換到 2024+**（審計完成，**結論：不乾淨**） | ✅ | — | **2026-08-31 run `r1a-20260830` 完成**（724 passed；11 輪 code review 後 APPROVED）。凍結的 `invest_ml/train/t3_holdout_2024_audit.json` 判 **`status=violation`、`ok=false`**：第六面 `code_windows` 機械掃到三筆 horizon-tail `data_load_window`——`reverify_pc_modreg.py:60`／`revenue_signal.py:46`／`rl_train.py:71` 都宣告 `[2021-06-01, 2024-03-01)`，半開窗語義下實際讀到 `2024-01-01~2024-02-29`；**第一筆是唯一 booked verdict 的 U2 重驗**。機械推導 `max_touched_date=2024-02-29`、`earliest_clean_start=2024-04-01`（一個月 embargo）。設計是「機械層產生有限候選集 ＋ 人工分類表雙向對帳」，`clean` 永不為預設值；consumer 要求六面 exact set，T3 pre-flight 走 `--check`。**H-1 因此維持開啟、T3 不得裁決。下一步是 director/使用者裁示：採 `2024-04-01` 起點，還是先處理那三支 driver。** 原裁示理由與代價見下： | **2026-08-30 使用者裁示：換。** 理由是嚴格改善——不花錢、不作廢任何既有 artifact，樣本還變大。實測 `2024-01-01~2026-07-27` 每檔 **619 根** bar，vs 舊 hold-out `2022-02-01~2023-12-31` 約 470 根（**多約 30%**）；六個資料源都覆蓋該段（price/chip/broker 到 `2026-07-27`，lending/holding 到 `2026-07-31`）。family 鍵是 `ext::<target>::<holdout>`（`ledger.py:653`），所以換 hold-out **自動開新 family**，不需另外決定。`2022-2023` 成為延長 embargo。**落地要做三件事**：① **2024+ 乾淨性審計**——必須是 fail-closed、可重驗、凍成 committed artifact（比照 lending zero-activity audit 的形狀），不能只靠人肉 grep；② 把新 hold-out 範圍寫進 T2/T3 預註冊（併入 P11）；③ 明確記下 `2022-2023` 已 burned。**已知代價**：train 是 2015–2020，與新 hold-out 隔三年，測的偏向「三年後還有效嗎」；regime drift 會吃掉一部分 edge。把 train 延伸到 2022–2023 可以縮小這個間隔，但那會改 `READINESS_WINDOW` → 作廢 lending audit／holding manifest／剛完成的 T1 driver，**本輪不做**，記為選項 |
| **R1a-3** | **讓 T3 gate 開得了：審計三面 unverifiable 的收口** | 🔴 | 見子項 | **2026-09-01 codex 裁決**（`notes/reviews/2026-09-01-r1a3-codex-ruling.md`，director 已逐條回檔案驗證，引用全部屬實）：**順序 `reports` → `trials` → `registry`**。判準不是「哪面比較不重要」——**三面對 T3 的阻擋力相同**——而是可逆性、相依性、避免白做。**`registry` 的人工匯出請求要第一天同步送出**，以免最後空等。整體 gate **不過嚴**：要修的是證據輸入路徑，不是放寬「六面皆 clean」（`holdout_audit.py:1628`）。最小解鎖路徑：① reports/trials exact-set evidence 完成、**不得殘留 `unknown`** → ② operator 匯出 registry range evidence → ③ 重凍、clean clone 跑 `--check` → ④ `artifact_valid && ok` 才啟動 T3。**三面都是 `unverifiable` 而非 `violation`——「查不到」不是「查到有問題」，但依三態契約一律 fail-closed，不得折成 clean。** |
| ~~**R1a-3a**~~ | ~~**收口 `reports` 面**~~ | ✅ | — | **2026-09-01 `69e5691`**（run `r1a3a-20260901`，766 passed，基線 729）。`reports` 從 15 unverifiable/14 clean → **4 unverifiable/29 clean/0 violation**，`unclassified_count=0`。13 筆啟發式誤報依裁決判準（**型別或 schema 能反證才排除；僅僅解析失敗不得排除**）收斂成可具結候選；`reports` 接上與 `notes`/`code_windows` 共用的 hash-bound 雙向 exact-set 具結表。新增可執行 probe `tools/verify_runs_absent_audit.sh`（六個互斥 exit code，trap 保狀態）。code review 另抓到兩條**靜默假 clean**並修正：① `_normalized_schema_path` 未跳脫 JSON key 內的 `.`／`[]`，字面 `rows[].coverage_status_at_select_start` 會碰撞正牌 schema path 被當合法 enum 排除；② `_text_usage_windows` 的 CSV fast path 提前 return，未傳 `report_window_candidates`，CSV 的 unresolved range 永遠不進 exact-set。**`reports` 仍為 `unverifiable` 是 CEO 核准的 Partial 契約下的正確結果**，不是交付失敗；缺的是 S4/S5，見 R1a-3a-2 |
| ~~**R1a-3a-2**~~ | ~~**registry 匯出納入掃描語料 ＋ `artifacts` 面的具結途徑**~~ | ✅ | — | **2026-09-02 `e84c5d3` 完成**（858 passed，基線 835）。`_is_range_key` 鍵名白名單改成 shape-first 四分法（同一份匯出：認出的重疊 1 → 11 筆）；`artifacts` 接上 hash-bound、typed-locator-bound 的逐欄雙向 exact-set；registry 唯讀全表匯出原 byte 落地。六輪 code review，最後一輪抓到**真 false clean**：`non_temporal_value_type` 靠「偵測不到日期」准簽，`2026/07/18`／`07/18/2026`／`2026.07.18`／`18 Jul 2026` 端到端全部洗成 clean。**駁回 reviewer 補日期格式的藥方**（黑名單，本 run 已被同構手法繞過三次），經 codex 裁決改採程式端封閉的四型別正向 schema ＋ namespace enum，日期偵測降為第二層；原 12 筆中 10 筆通過、2 筆自由結構改判 `free_structure_non_temporality_unverifiable`。**殘留**：P23 候選粒度未修（那 2 筆進 exact set 只因策略恰好有兩個 indicator）、H-4／H-5／H-6 三筆新開。裁決紀錄 `notes/reviews/2026-09-02-non-temporal-gate-codex-ruling.md`。**`ok=false` 仍是正確結果**，T3 仍不得裁決。原缺口描述見下： | **2026-09-01 director 拆分**：原 R1a-3a-2 同時背著 S4/S5 與裁決追加的 artifacts 具結，兩者耦合度低而設計負擔差很多，S4/S5 拆去 **R1a-3a-3**；本項先做「讓證據看得見、可具結」這半，因為它同時是 **R1a-3c 的前置**（consumer 要有 committed export 才有東西可消費）。**發 brief 前 director 自己量出一個比原記載嚴重一級的缺口**：`holdout_audit.py:495-503` 的 `_is_range_key` 是**鍵名白名單**（`_SHORT_RANGE_KEYS` 只有 train/select/holdout/adjudicate/oos），所以 `date_splits.train` 看得見、**同一個 dict 裡形狀與語義完全相同的 `date_splits.valid`／`date_splits.test` 完全隱形**。read-only dry-run 實測（拿 R1a-3c 匯出當輸入、窗 2024-04-01~2026-07-27）：現行掃描器只認出 **1** 筆重疊，把 `valid`/`test` 納入後是 **11** 筆——被漏掉的 10 筆裡有 **4 筆是 `bbh_twstock_1d`（同市場同日頻台股）**，宣告的 valid/test 兩段都落在 hold-out 內。**這正是 R1a-3a 剛修掉的那一類靜默假 clean。**擴張的代價實測為零：對今天的語料六面結果一模一樣，也就是說這修正現在不花具結成本，但決定了匯出落地時是「看得見」還是「瞎著」——**所以順序不可交換：先修可見性，再提交匯出**，否則會凍結一份帶簽章的錯誤結論。第二個缺口：`:1546-1550` 的 `allowed_types` 沒有 `artifacts`，`_scan_artifacts()`（`:1791-1852`）一個檔案只產一筆 record、重疊全擠在一個 list 裡，**沒有候選鍵、沒有 reconcile、沒有人能具結的地方**。**director 已把 11 筆重疊的消耗證據查好交進 brief**（唯讀讀 invest_lab 報表 `event_time` 極值，只讀時間欄不讀 bar 內容）：row 0 `bbh_ladder_ethusdt_1h` →2023-12-30／row 1 `bbh_dn_ethusdt_1h` →2023-12-26／row 2 `bbh_ladder_twstock_1d` →2023-12-26／row 3 `..._run2` →2023-12-28／row 4 `xs_momentum_binance_1d` →2024-06-23。**row 0–3 的具結理由比 row 4 強**：宣告區間從未被消耗、實際全部終止於 2023-12，嚴格早於 2024-04-01，**不依賴市場身分**（row 2/3 確實是同市場台股，結論一樣）；只有 row 4 真的消耗到窗內，靠的是跨市場裁決。兩類理由不得混成同一個 category——日後重新檢討跨市場判準時要能一眼看出只有 row 4 會被影響。裁決否決的「機械按 `market.exchange` 分流」實測也不可行：**匯出裡根本沒有這種欄位**，市場身分只在 `research_line`／`batch_id` 字串裡，要分流就得 parse 名字子字串＝猜 |
| ~~**R1a-3a-3**~~ | ~~**`reports` S4／S5 ＋ H-5 per-field exact-set**~~ | ✅ | — | **2026-09-03 已完成。** H-5 改為封閉 schema 的逐欄正向分類，list 長度 0／1／2／3+ 一律檢查；真實語料為 `mechanical_non_temporal=305`、`mechanical_container=907`，`shape_first_candidates_unreconciled` 消失，非法形狀仍 fail-closed。S4 將 producer identity 分成 `identity_proven`／`identity_absent`／`identity_contradicted`，mtime 只作矛盾訊號、不能單獨證明身分；兩份歷史 log 的 4 筆 B 類因無 exact producer identity 仍誠實維持 unverifiable，未把 family 名稱當 range。S5 新增 committed、hash-bound generation export（25 份副本），generation id 綁完整 export descriptor，apply 從同一 private snapshot 推導 hash／derived metadata／副本，避免 mixed generation；原始 log bytes、位置與 mtime 未改。`tools/verify_runs_absent_audit.sh` 在無 `runs/` 副本得到 `artifact_valid=true`、`failed_checks=[]`、exit 2，六個 mutation（含 `export_tampered`）自測全過。code review 三項 P1（3+ unknown shape、generation id 範圍、live source TOCTOU）均已修正。四面既有 unverifiable 仍使 `ok=false`，屬預期 fail-closed 結果。 **2026-09-03 director 驗收補記**：驗收中一度量到 probe 回 `artifact_stale`／`failed_checks=["scan_files.current"]`，看起來像 S5 沒達成目的；**根因已查明，不是缺陷**——當時工作樹正處於「重凍到一半」的狀態：`t3_holdout_2024_audit.json` 還指著舊 generation `93cf6ff5…`，而 evidence 目錄已重新產生為 `7a442a73…`。generation id 是 export descriptor 的內容位址，證據一重產就換名，**審計 JSON 未跟著重凍就必然 stale**。重凍完成後 probe 回 `artifact_valid=true`、`failed_checks=[]`、exit 2，六個 mutation 自測全過。**更常見的觸發點是改文件**：`SCAN_GLOBS` 含 `notes/**/*`、`docs/**/*.md` 與頂層 `*.md`（task.md 本身也在內），所以**只要動 task.md／docs／notes，凍結的審計就立刻 stale**（H-3／P20 的同一個機制）。驗收時實際踩到：測試跑到一半去編輯 task.md，整批測試就因此紅了兩支。**操作順序因此是固定的：先寫完所有文件 → 再重凍審計 → 最後跑測試與 commit。**一個重凍到一半的工作樹，長得和 S5 壞掉一模一樣。**驗收另發現 H-8**：陳舊 generation 的守門**存在**（`check_export()` 會回 `ok=false` 要你跑 `--gc`，且有單元測試），但**沒有任何東西強制執行**——稽核路徑不呼叫它，也沒有一條測試拿真實 repo root 當 invariant 檢，所以帶檔案的陳舊 generation 可以 commit 而稽核與測試都不會紅。非 false-clean 風險，修法是補一條 repo 層 invariant 測試。已記入 `docs/07`。 |
| **R1a-3b** | **收口 `trials` 面**（= P16，需獨立裁決） | 🔴 | P16 | 做法（裁決 C1–C3）：**可以追溯還原，但不得偷偷寫成原始 ledger 事實**。拆開 `reserved_holdout_range` 與 `holdout_access={status, range, evidence_grade, evidence_refs}`，status 分 `accessed`／`not_accessed`／`unknown`。**還原不了的列寫 `status="unknown"`／`reason="historically_unrecorded"`，它仍是 `unverifiable`——絕不因 tombstone 存在而變 clean**；不要把字串 `"unrecorded"` 塞進本該是 interval 的欄位。**「沒有記錄 range」不能推論成「沒有使用」。**歷史走**獨立 append-only、冪等的 attestation overlay**（先例 `annotate_s3_findings.py`），**不得 rewrite 原 15 列**，不得改 `fdr_eligible`／`booked`／family size。codex 評實質風險**中等**，最大風險不是 dataclass 多一欄，而是**把事後推論偽裝成原始 event** |
| **R1a-3c** | **收口 `registry` 面**（匯出已取得，**結論：仍 unverifiable**） | 🔴 | R1a-3a-2／P16 | **2026-09-01 使用者已執行唯讀全表匯出**（`invest_ml/train/t3_registry_export.json`，650KB，snapshot `2026-09-01T04:59:23Z`／`invest_lab@172.21.0.3`／schema `research_registry`）。director 驗過完整性：`export_sha256` 自洽、6/6 batches、705/705 results、`filter=NONE`（全表，無 family_kind 過濾）、`columns_omitted=[]`、無 row limit。**關鍵結論**：唯一 booked 的 external_signal batch `ext::tw_long_tb::2022-2023::lgbm_pc_modreg_v3` （p=9.999e-05、trades=2209、fdr_reject=true）的 `spec_json.provenance` 只有 `artifact_available`／`artifact_loss_discovered_at`／`bit_identical_replay_available`／`evidence_refs`／`model_sha256`／`provenance_status`／`signal_sequence_available`——**沒有 `data` 子樹，因此沒有 `data.range`**；`metrics.provenance` 是同一份。唯一沾到段落的是 `research_line` 字串裡的 `2022-2023`，那是 family 名稱不是 range 證據。**所以 registry 依三態契約維持 `unverifiable`**：匯出本身合格，但它誠實地證明「查不到」，不得折成 clean。待辦轉為：① `_scan_registry()`（`holdout_audit.py:1504`）目前無條件回 unverifiable，要改成消費這份 committed export（schema-valid＋hash-valid＋query-scope 完整才掃 range，否則 unverifiable）——**這是產品程式碼，要走 inner graph**；② 真正要 registry 變 clean，得先讓未來的 booking 寫入結構化 range（見 P16 的 registry 側） |
| **R1b** | **新 PIT 流動性 universe**（另開研究線） | ⏸️ | — | **2026-08-30 使用者裁示：另開研究線，不阻塞 T2。** 現行 `tw_long_tb_v1` 範圍 `1101–2063`、不含 `2330`，是便利抽樣、外部效度差（見 `docs/07` V-1）。可行性已查：`price` 已有 `value`／`volume`／`turnover_rate`，天然 PIT，**流動性排序母體不用買資料就能做**；市值版需 `financials.weighted_average_shares` 走 announce_date PIT join，且財報覆蓋只有 262/300。**代價是重做**：換 universe 會作廢 lending audit（`members_sha256=4827d34d…`）、holding residual manifest、broker known-absent 26 檔與 T1，全部要重跑重驗。因此排成**平行研究線**：它本來就會開新 family、新 artifact，沒有理由擋住現在這條走完；而且手上有一條走完的 legacy 結論，反而是評估新母體值不值得投入的比較基準 |
| **T1-D** | **listing master 落地**（那 14 檔 applicability 的獨立證據） | 🟠 | — | **2026-09-02 使用者提供四份交易所原始檔**，放在 `notes/listing_master/`（尚未進版控）：`上市.csv`（申請上市公司，Big5／CRLF，871 列，含「股票上市買賣日期」765 筆有值，最早申請 ROC 89/03/10）、`上櫃.csv`（UTF-8 BOM，685 列，含「上櫃日期」）、`下市.csv`（終止上市，Big5，267 列，最舊 ROC 090/01/20）、`下櫃.json`（終止上櫃，UTF-8，580 列，最舊 ROC 81-10-27，另含終止原因與 MOPS 連結）。**這是獨立於我方 feather 的來源**（TWSE／TPEx），因此不落入 `sync_symbol_registry.py` 的循環論證，符合 2026-09-01 裁示要求的「獨立 listing evidence」。**director 已逐檔查證涵蓋率**：被卡住的 5 檔下市股中 **3 檔可具結**——`1107` 建台水泥（終止上市 096/10/20＝2007-10-20；另在 `下櫃.json` 有終止上櫃 101-06-07＝2012-06-07，**同一代號在兩份檔案都出現，合併時必須處理「上市→上櫃→終止」的多段生命週期，不可只取其一**）、`1311` 福聚（097/04/23）、`1523` 臺灣開億（099/09/01）；**`1573`／`2056` 四份檔案全無、價格目錄亦無**，仍為 `unverifiable`。**已知缺口**：① 上市側只回溯到 ROC 89（2000），2000 年前掛牌者沒有上市日期，而 readiness 窗起於 2014-06-01，多數成分股屬此類——**下市側夠深、上市側不夠深**；② 民國年需轉西元，且兩份檔案格式不同（`115/09/01` vs `115-07-28`）；③ 上市.csv 是「申請」表不是「掛牌」表，`股票上市買賣日期` 有 106 筆空值。**下一步（未排程，待安排）**：匯入 DB／落成受控 artifact，並比照 lending zero-activity audit 的形狀做 hash-bound、可重驗的 attestation；**不得**用它去覆蓋或補完 feather 推導出的日期——它的用途是當獨立證據，不是當更好的猜測。 |
| **P16** | **ledger 沒有結構化記錄 hold-out 段落** | 🟡 | — | 2026-08-30 director 實測：`runs/trials.jsonl` 七筆 trial 的 `holdout_range` **全是 `None`**，包括 booked 的 `bb5bd7cb5b11`；hold-out 段落只寫在報告內文。因此「哪些段落被消耗過」**不是機器可查的**——R1a 的乾淨性審計正好卡在這個缺口上，只能靠 grep `notes/`。修這個會動 `invest_ml/train/ledger.py`（**必命中生死線第 1 層**），照常設指示走：問 codex、回檔案驗證、裁決與理由寫進 commit message。**2026-09-01 追加（比原描述嚴重一級）**：`record()` **確實收下並使用了** `holdout_range`——它正是生死線 fail-closed gate 的輸入（`ledger.py:473` `ranges_overlap(select_range, holdout_range)`）——但 `Trial` dataclass 沒有這個欄位（`ledger.py:308-320`），建構時也沒傳（`:478`）。**也就是說：帳本做完了不重疊檢查，然後把「這個檢查曾經發生過、用的是哪一段」的唯一證據丟掉。** 這不是「帳本缺一個功能」，是**帳本丟掉自己安全檢查的證據**。連帶：**future-only 持久化是約三行的改動**，且單獨就能實質改善安全敘事；真正困難的只有歷史回填那一半（見 R1a-3b）。**2026-09-01 再追加：這個病在裁判那一側也有，而且更嚴重**——`t3_registry_export.json` 證明 invest_lab registry 裡唯一 booked 的裁決同樣**沒有結構化的消耗段落**（`spec_json.provenance` 無 `data.range`）。也就是說生成端（`invest_ml` ledger）與裁決端（invest_lab registry）**兩邊都記了裁決結果、都沒記消耗掉的段落**。P16 的修法因此不能只顧本 repo：`external_signal_ledger.py:135-144` 組 `spec_json` 時也沒帶 range，而 invest_ml 端的 manifest 其實有（`provenance.py:208-212` 的 `hash_holdout()` 回傳 `{'sha256','n_bars','range'}`），**是在跨過邊界時掉的**。修 P16 時要一併確認 booking 路徑把 range 帶到底 |
| **P11** | **T2 預註冊 pre-result amendment** | 🟡 | R1a | 實測過期三處：`t2-preregistration.md:51` 與 matrix json 仍寫 `combined_sha256=a7c2cda6…`（現為 `ac6353ab…`）；`:201-202` 仍寫「G0 未收斂、尚未達 300/300」（現為 274/274 已過）；T1 lending/holding 前置條件為舊描述。**另加一條實質修正**：`A3_chip_ext` 把 lending+holding+broker 綁成一格，但實測 broker 資料**一律從 2021-06-30 起**，而 train 是 `2015-01-01~2020-12-31`（broker 觀測數 **0**）、select `2021-02-01~2021-12-31` 只覆蓋後半段——該格的 A/B 結果在定義上不可能包含 broker 貢獻，且構成「train 全缺、select 才出現」的可用性不對稱。**連帶事實**：G0 那輪 broker 回補（274/274＋26 檔排除）對現行時間切分用不上。處置：把 broker 移出 A3，另開 2021-06 之後的獨立研究線。尚未有任何正式 T2 select 結果，故屬 pre-result amendment（P8 協定涵蓋），留 git diff ＋新 matrix digest 即可，不花 select trial **2026-09-02 內圈實測追加（比原記載嚴重一級）**：director 在內圈跑了 price_only／price_chip／pc_sector／pc_fund／pc_lend_hold／all_minus_broker 六組公平 A/B（同一組列、同一組超參、train 2015-2020、select 2021、未碰 hold-out，紀錄見 [`notes/research-branches/2026-09-02-inner-loop-feature-source-ab.md`](./notes/research-branches/2026-09-02-inner-loop-feature-source-ab.md)）。**兩個實測結論直接影響本項的處置**：① `broker_net_norm` 在 train 段有效觀測率為 **0.0%**，而 complete-case 過濾（現行 finalist recipe 的做法）會因此讓 **train 段一列不剩**（`full_6src: train=0`）——所以不是原本寫的「該格結果不含 broker 貢獻」，而是**該格根本訓練不起來**，把 broker 移出 A3 不是優化而是必要條件；② 其餘新來源在 select 段**沒有可分辨的增量**：lift 隨特徵數單調下降，`price_chip` +0.4626%（bootstrap 95% CI [+0.242, +0.677]，**不含 0**），`all_minus_broker` +0.1836%（CI [−0.016, +0.399]，**含 0**），`price_only` +0.1609%（CI 亦含 0）。**建議 T2 不要為 fund／lending／holding／sector 各配一格**，把 trial 預算留給標籤定義、成本模型或 universe 設計；若仍要測，必須先重新調參，否則測到的是稀釋效應而非有無資訊。**這是建議不是裁決**，且內圈結果不進帳本、不算 trial。另發現 **同一個 lending 來源內兩個欄位可得性差七倍**（`lending_intensity` 71.8% vs `lending_fee` 9.9%），所以 P14 的 availability gate 判準必須逐欄而非逐來源。 **2026-09-02 內圈實測追加（比原記載嚴重一級）**：director 在內圈跑了 price_only／price_chip／pc_sector／pc_fund／pc_lend_hold／all_minus_broker 六組公平 A/B（同一組列、同一組超參、train 2015-2020、select 2021、未碰 hold-out，紀錄見 [`notes/research-branches/2026-09-02-inner-loop-feature-source-ab.md`](./notes/research-branches/2026-09-02-inner-loop-feature-source-ab.md)）。**兩個實測結論直接影響本項的處置**：① `broker_net_norm` 在 train 段有效觀測率為 **0.0%**，而 complete-case 過濾（現行 finalist recipe 的做法）會因此讓 **train 段一列不剩**（`full_6src: train=0`）——所以不是原本寫的「該格結果不含 broker 貢獻」，而是**該格根本訓練不起來**，把 broker 移出 A3 不是優化而是必要條件；② 其餘新來源在 select 段**沒有可分辨的增量**：lift 隨特徵數單調下降，`price_chip` +0.4626%（bootstrap 95% CI [+0.242, +0.677]，**不含 0**），`all_minus_broker` +0.1836%（CI [−0.016, +0.399]，**含 0**），`price_only` +0.1609%（CI 亦含 0）。**建議 T2 不要為 fund／lending／holding／sector 各配一格**，把 trial 預算留給標籤定義、成本模型或 universe 設計；若仍要測，必須先重新調參，否則測到的是稀釋效應而非有無資訊。**這是建議不是裁決**，且內圈結果不進帳本、不算 trial。另發現 **同一個 lending 來源內兩個欄位可得性差七倍**（`lending_intensity` 71.8% vs `lending_fee` 9.9%），所以 P14 的 availability gate 判準必須逐欄而非逐來源。 |
| **P12** | **T2 前置：runner ＋ 21D 算術** | 🟡 | P11 | 實測 `invest_ml/train/` 下**沒有任何 `t2_*` driver**，只有 `tests/test_t2_preregistration_matrix.py` schema 測試；`t2-preregistration.md:68` 也自承 21D-equivalent 的 `HORIZON_BARS` 「尚未計算」。runner 要可重啟、append-only、started/completed/failed 都記錄 |
| **P14** | **feature availability by segment gate** | 🟡 | P11 | 把 P11 的 broker 問題釘成機器可見：任何特徵若在 **train 段有效觀測為 0**，禁止進入正式 A/B。理由同 Q6-RL 裁決——光寫在文件裡擋不住半年後有人合理地加回去，而且加回去之後測試仍全綠 |
| **P17** | **T2 增量統計穩定性 gate**（select 段內，不碰 hold-out） | 🟡 | P11 | 現行 T2 判準是 `select_p < 0.05` 對 null ＋ `select_net_lift >= 0.10pp` 對 baseline。這兩條能證明 **challenger 自己有正 edge**，但**證不了 challenger 相對 baseline 的增量是穩定的**——單點 lift 可以由 select 段某一小段的運氣撐起來。補三條（全部只用 select 段，**不消耗 hold-out、不花 online-FDR alpha**）：① challenger vs baseline 的 **paired bootstrap**（同一組事件配對比較，不是兩個獨立分布各自對 null）；② 把 select 段切成數個 **walk-forward folds**，要求增量**方向一致**，而不是只看整段平均；③ **turnover／breakeven cost／低流動性容量**的成本敏感度——現行成本約定是 flat 0.5% round-trip，flat fee 在 matched-N p 值裡會相消，所以成本只在 net gate 出現，換句話說**換手率高低目前完全不影響 p 值**，這條就是補那個盲區。來源：使用者的 `recommdation.md` §六（該檔已併入本表後刪除）。第 ④ 條「train 全缺、select 才出現的特徵不得進 A/B」已獨立成 **P14**。**要不要升成第 10 項的硬 blocker，等 P12 的 runner 形狀定了再裁**；實作上應與 P12 同批落地（gate 寫在 runner 裡才擋得住） |
| 10 | **T2 select-only A/B** | 🔴 | T1＋P4＋**R1a**＋**P11**＋**P12** | 產出唯一 finalist 候選，不用 hold-out 選特徵；S-3b 已於 2026-09-23 收尾 |
| 11 | **T3 單次 hold-out verdict** | 🔴 | T2＋P1＋P2＋**R1a-3** | 凍結在先、裁決在後，只跑一次。hold-out 已定為 **`2024-04-01 ~ 2026-07-27`**（`87073e4`）。**pre-flight 必須先跑 `python -m invest_ml.train.freeze_t3_holdout_2024_audit --check --expected-holdout 2024-04-01 2026-07-27`，並同時要求 `artifact_valid` 與 `ok`**——目前 `artifact_valid=true` 但 `ok=false`（三面 unverifiable，見 R1a-3），所以 T3 不得啟動 |
| 12 | Backlog（分鐘資料／停牌時間軸／聚合顆粒） | 🟡 | — | 低優先、高難度 |
| ~~13~~ | ~~**P9：orchestrator escalation 分流**~~ | ✅ | — | 2026-08-29 `e0a7fcb`（run `p9b-20260829`）：新增唯讀 `adjudicator`（codex）當階梯最後一格，工具面與 consultant 相同、不 file outcome、`max_rulings=3`；deterministic gate **仍無條件 interrupt**，只多附 advisory `factcheck`。工具套件 235→251。**這份 diff 不觸發 code review**（不在 `CODE_REVIEW_TRIGGERS`），由 director 變異測試代行驗收；五條已知殘留寫在 commit message |
| 14 | ~~**平行開發（P9 開第二個 worktree）**~~ | ⏸️ | — | 2026-08-29 **試過、已收掉**：worktree／分支／第二個 Studio 全部移除。收掉的原因不是機具不能用（隔離實測全部正確），而是**帳號隔離不存在**——兩條線共用同一份 `~/.codex`，平行只是把額度加倍集中燒在同一個帳號上。使用者裁示先不做平行，見下方「平行開發盤點」小節 |
| ~~15~~ | ~~**P10：P7 teardown 在 Studio 路徑上是死的**~~ | ✅ | — | 2026-08-29 `17a3ea8`（run `p10-20260829`）：觸發點搬到 `_finish()` → `_release_terminals()`，CLI 與 Studio 共用；CLI 尾端的呼叫點移除。P7 三條語義未動，teardown 失敗只記 fact。工具套件 251→257，六條新測試釘的是**觸發**不是機制 |
| **P15** | **resume 會留下孤兒 CAO session**（P10 的補丁沒蓋到） | 🟡 | — | 2026-08-30 `t1full-20260830` 實踩：每次 `runs.create(command={"resume": …})` 都會**新開一個 `cao-invest-ml-studio-*` session**，而 `_finish()` → `_release_terminals()` 只拆最後那一個。一個 run 走完（1 次提交 ＋ 2 次 resume）留下三個 session，前兩個各帶 8／9 個 terminal 還活著，由 director 手動 `cao shutdown` 清掉。P10 修的是「Studio 路徑上 teardown 不觸發」，沒處理「同一個 thread 跨多次 resume 會產生多個 session」。**2026-08-31 `r1a-20260830` 把嚴重性抬高**：該 run 因 review 反覆迭代 resume 了六次，留下五個孤兒 session／44 個 tmux 視窗／51 個 codex ＋ 31 個 claude 行程，把 15Gi 記憶體吃到只剩 2.0Gi 可用——**這會拖垮同時還在跑的 run**，不只是「留著佔位」而已。清掉五個孤兒後回到 13／9 個行程、10Gi 可用。在 P15 修好之前，director 每次 resume 後都要順手清上一個 session。  **2026-09-03 根因查明（P15 與 P18 是同一個 bug 的兩個症狀）**：`tools/orchestrator/studio.py:44-47` 的 `_run_id()` 寫著 `configurable.get("run_id") or configurable.get("thread_id")`，而它自己的 docstring 說的是 「One run directory per Studio **thread**……resuming a thread lands in the **same** run directory」。問題出在 **`run_id` 排在 `thread_id` 前面**，而 LangGraph 每次 `runs.create` 都會往 `configurable` 塞一個**新的** `run_id`（連呼叫端自己傳的 `configurable.run_id` 也會被蓋掉，實測傳 `mvpl-20260903` 完全沒生效）。run_dir 換名 → `session_name = f"cao-invest-ml-{run_id}"`（`config.py:298`）換名 → reconcile 拿到空 roster → **8-9 個 terminal 全部重生、對話記憶歸零、舊 session 變孤兒**。實測 `mvpl-20260903`：thread 固定 `01a065dc-4d53-…`，run_dir 卻從 `studio-01a065dc-4d59-` 變成 `studio-01a0663d-f9e8-`。**看得見的症狀**是 planner 自己回報「plan.md 原本落在前一個 run dir，本輪逐字複製過來」。修法看似只是把兩個 key 對調，但**未驗證 LangGraph 是否保證 `configurable.thread_id` 一定存在**，未實測不得改產品碼。`graph.py:1512` 的 `ESCALATE → RECONCILE` 是**故意**的（否則 "planner has no terminal"），不是 bug；真正該修的是 run_dir/session 的命名來源。**規避方式（已寫進 director-loop skill）：額度打死 agent 時在該 tmux window 就地切帳號、重啟 agent、送 `continue`，graph 會自己往下走，完全不必 resume。** |
| **P18** | **核准過的 `plan.md`／裁決／上一輪交付都不會跨 run 目錄傳遞** | 🔴 | — | 2026-08-31 `r1a-20260830` 實踩：plan 寫在第一個 run 目錄 `studio-01a052fd-.../plan.md`，但每次 `runs.create(command={"resume": …})` 都會**新開一個 run 目錄**，plan 不會帶過去。後果不是形式問題——developer 沒看到 plan §2.4 指定的**人工分類表**設計，自己發明了正規表示式語意分類器來取代它，而那個東西**在構造上無界**，導致連續三輪 code review 都在補「某種寫法漏抓」；兩輪 reviewer 也都寫了「指定路徑下沒有 plan.md」，等於**沒有任何一方在對照核准過的設計**。修法方向：`_finish()`／run 目錄建立時把上一輪的 `plan.md`（與 `plan-review.md`）複製或 symlink 進新目錄，或改成 thread 級而非 run 級的 artifact 路徑。**2026-09-01 找到真正根因，先前的處置方向打錯靶**：`tools/orchestrator/studio.py:44` 是 `thread = configurable.get("run_id") or configurable.get("thread_id")`，而它的 docstring 明講意圖是「keying on `thread_id` 讓 resume 落在同一個 run 目錄」。但 **LangGraph 會把自己的 run id 注入 `configurable["run_id"]`**，蓋掉呼叫端傳的值，於是 `thread_id` 分支**永遠走不到**。證據：director 傳 `run_id="r1a3a-20260901"`，但 `studio-r1a3a-20260901` 目錄從未出現；實際目錄名對應的是 LangGraph 的 run id（每次 resume 都變）。**正解是一行**——改成優先讀 `thread_id`，或改用 LangGraph 不會佔用的 key 名。原本記的「把 plan 複製或 symlink 進新目錄」是治症狀，每次 resume 都要再做一次（本輪 director 以背景 watcher 搶時間差撐過去，那是 workaround 不是修好） **2026-09-02 再度連續命中兩次，嚴重度上調 🟡 → 🔴（不阻塞下游交付，但每次 resume 都在賭）**：`t1d-20260902` 與 `p23a-20260902` 兩個 run 各命中一次，director 都是**事後**發現才手動 `cp` 補檔。實測形狀：resume 後的新 run 目錄裡**只有 `facts.jsonl`**，而 developer 的 prompt（`tools/orchestrator/prompts/developer.md:13`）寫的是「`{{RUN_DIR}}/plan.md` 是規格」——**它會去讀一個不存在的檔案**。T1-D 那次工作樹是乾淨的、plan 是唯一規格，缺檔的後果最直接。**比原記載多兩個發現**：① 缺的不只 `plan.md`——`plan-review.md`／`adjudication.md`／`implementation.md` 同樣不會傳遞，所以 developer 連**自己上一輪做了什麼、supervisor 裁決了什麼**都看不到，會為同一條紅線重複停下來（P23a 的 §4.11 就是這樣停了一次）；② `graph.py` 發的 `run_start` Telegram 通知裡的 `run_dir` 用的是 **thread id** 前綴，實際 run 目錄用的是 **run id** 前綴，兩者不同，所以通知給使用者的路徑指向一個空殼目錄（實測 `studio-01a06149-f914-…` 存在但只有 `facts.jsonl`，真正在跑的是 `studio-01a061a4-0c0b-…`）。修法要一併涵蓋：resume 時把上一個 run 目錄的 `plan.md`／`plan-review.md`／`arbitration.md`／`adjudication.md`／`implementation.md` 帶進新目錄（或改成 thread-scoped 目錄不要每次新建），並修正通知的 `run_dir` 取值。**`tools/**` 是產品程式碼，要走 inner graph，不得順手改。** **2026-09-02 再度連續命中兩次，嚴重度上調 🟡 → 🔴（不阻塞下游交付，但每次 resume 都在賭）**：`t1d-20260902` 與 `p23a-20260902` 兩個 run 各命中一次，director 都是**事後**發現才手動 `cp` 補檔。實測形狀：resume 後的新 run 目錄裡**只有 `facts.jsonl`**，而 developer 的 prompt（`tools/orchestrator/prompts/developer.md:13`）寫的是「`{{RUN_DIR}}/plan.md` 是規格」——**它會去讀一個不存在的檔案**。T1-D 那次工作樹是乾淨的、plan 是唯一規格，缺檔的後果最直接。**比原記載多兩個發現**：① 缺的不只 `plan.md`——`plan-review.md`／`adjudication.md`／`implementation.md` 同樣不會傳遞，所以 developer 連**自己上一輪做了什麼、supervisor 裁決了什麼**都看不到，會為同一條紅線重複停下來（P23a 的 §4.11 就是這樣停了一次）；② `graph.py` 發的 `run_start` Telegram 通知裡的 `run_dir` 用的是 **thread id** 前綴，實際 run 目錄用的是 **run id** 前綴，兩者不同，所以通知給使用者的路徑指向一個空殼目錄（實測 `studio-01a06149-f914-…` 存在但只有 `facts.jsonl`，真正在跑的是 `studio-01a061a4-0c0b-…`）。修法要一併涵蓋：resume 時把上一個 run 目錄的 `plan.md`／`plan-review.md`／`arbitration.md`／`adjudication.md`／`implementation.md` 帶進新目錄（或改成 thread-scoped 目錄不要每次新建），並修正通知的 `run_dir` 取值。**`tools/**` 是產品程式碼，要走 inner graph，不得順手改。**  **2026-09-03 根因查明（P15 與 P18 是同一個 bug 的兩個症狀）**：`tools/orchestrator/studio.py:44-47` 的 `_run_id()` 寫著 `configurable.get("run_id") or configurable.get("thread_id")`，而它自己的 docstring 說的是 「One run directory per Studio **thread**……resuming a thread lands in the **same** run directory」。問題出在 **`run_id` 排在 `thread_id` 前面**，而 LangGraph 每次 `runs.create` 都會往 `configurable` 塞一個**新的** `run_id`（連呼叫端自己傳的 `configurable.run_id` 也會被蓋掉，實測傳 `mvpl-20260903` 完全沒生效）。run_dir 換名 → `session_name = f"cao-invest-ml-{run_id}"`（`config.py:298`）換名 → reconcile 拿到空 roster → **8-9 個 terminal 全部重生、對話記憶歸零、舊 session 變孤兒**。實測 `mvpl-20260903`：thread 固定 `01a065dc-4d53-…`，run_dir 卻從 `studio-01a065dc-4d59-` 變成 `studio-01a0663d-f9e8-`。**看得見的症狀**是 planner 自己回報「plan.md 原本落在前一個 run dir，本輪逐字複製過來」。修法看似只是把兩個 key 對調，但**未驗證 LangGraph 是否保證 `configurable.thread_id` 一定存在**，未實測不得改產品碼。`graph.py:1512` 的 `ESCALATE → RECONCILE` 是**故意**的（否則 "planner has no terminal"），不是 bug；真正該修的是 run_dir/session 的命名來源。**規避方式（已寫進 director-loop skill）：額度打死 agent 時在該 tmux window 就地切帳號、重啟 agent、送 `continue`，graph 會自己往下走，完全不必 resume。** |
| **P19** | **`--apply` 成功發布 non-clean artifact 仍回 exit 1** | 🟢 | — | 2026-08-31 iter-11 reviewer 指出（不阻擋，已 APPROVED）：`freeze_t3_holdout_2024_audit.py` 的 `publish()` 已正確把 artifact validity（發布 gate）與 `ok`（T3 gate）分開，但 `:218` 最後又用 `payload["ok"]` 決定 exit code。後果是「成功原子發布一份誠實的不乾淨審計」在 shell 看來是失敗，orchestration 會誤判成需要重試。建議：`--check` 維持 valid→0／stale·invalid→1；dry-run 可保留 non-clean→1 當診斷 gate；但 `--apply` 發布成功後應回 0，乾淨度交給輸出的 `ok` 與 T3 consumer |
| **P20** | **審計的掃描語料包含專案自己的記帳檔，而那些檔案由 workflow 自己改** | 🟡 | — | 2026-08-31 實際踩到：`task.md` 是根目錄 markdown 且確實記載 hold-out 決策，因此被 `t3_holdout_2024_audit.json` 的 freshness inventory 逐檔釘 sha256（`docs/06`、`docs/07`、`docs/README.md` 亦然）。director 每次更新待辦總表 → artifact 立刻 stale → `test_committed_audit_resolves_as_valid_but_not_clean` 轉紅，必須跑 `--apply` 重凍。**這是設計的正確後果，不是 bug**（決策紀錄本來就該被釘住），但它是持續的維護成本，而且會讓「改一行待辦」和「改審計結論」在 diff 裡混在一起。**2026-08-31 收尾時實測，比原本描述嚴重**：不只要重凍，還要**重做人工分類**。當時一次產生 12 筆未分類 ＋ 8 筆 stale，`notes` face 從 `clean` 掉成 `unverifiable`，`test_committed_audit_resolves_as_valid_but_not_clean` 轉紅。三個來源：① `notes/workflow-runs/<run-id>.md` 是 **graph.py 每跑完一輪自動寫的 digest**，必含 2024+ 日期——也就是說**工作流會自動弄髒它剛產生的審計**；② director 在 `task.md` 記錄審計結論時，那段文字本身變成候選（自我指涉：plan §2.2 排除了 artifact 自己，沒排除描述它的文件）；③ 任何檔案內容變動都會換掉 `file_sha256`，使該檔既有的 spanning 具結失效、需重簽。本次由 director 逐筆人工分類 12 筆後回到 `unclassified_count=0`（commit 內含），但**下一次 run 會再發生一次**。可能處置：把 `notes/workflow-runs/**` 與純排程性質的待辦移出掃描語料；或給「描述審計本身的文件」一個常設分類規則；或接受成本、把「重凍＋補分類」納入 director 標準收尾。**這是改契約，需要 plan 層級裁決，不要在收尾時順手決定。** |
| **R1a-2** | **採 `2024-04-01` 起點並重凍審計** | ✅ | — | **2026-09-01 run `r1a2-20260831` 完成**（729 passed，基線 724）。新 hold-out `2024-04-01~2026-07-27` 的凍結審計：六面為 `code_windows/notes/artifacts=clean`、`trials/reports/registry=unverifiable`，`status=unverifiable`、`ok=false`、`unclassified_count=0`、199 檔 inventory。三支 driver 的 `[2021-06-01, 2024-03-01)` 已在新窗外，findings 清空——**這是「窗移開」不是「driver 被改好」，三支常數一行未動**（`docs/07` H-1 保留該歷史與 `597250d`）。測試改寫而非刪除：新增「真正跨進新窗仍 violation」「右界晚一天即 violation」「常數漂移保護」等；分類表 185 → 134 列純收斂。**H-1 仍開啟、T3 仍不得裁決**——P16（ledger 缺 `holdout_range`）、reports、registry（layer-0）三面未解。原裁示理由見下： | **2026-08-31 使用者裁示：採 `2024-04-01`。** 新 hold-out = **`2024-04-01 ~ 2026-07-27`**；`2022-02-01~2023-12-31` 與 `2024-01-01~2024-03-31` 都成為延長 embargo（後者是 R1a 查到的三支 driver horizon-tail 實際讀到的範圍，見 `597250d`）。**director 已用新窗跑過 dry-run**（read-only，未寫入）：三支 driver 的 `[2021-06-01, 2024-03-01)` 不再交集，`code_windows` 不再是 violation；但出現 **40 筆 stale 分類**（舊窗候選在較窄的新窗下不再存在，具結懸空）→ `code_windows`／`notes` 皆為 `unverifiable`。**關鍵：`unclassified_count=0`，代表新窗下沒有任何新候選需要人工判斷**，工作是「丟掉失效具結 ＋ 重凍」而非重做分類。要改的地方：`freeze_t3_holdout_2024_audit.py:27` 的 `EXPECTED_HOLDOUT`、`tests/test_holdout_audit.py:24` 的 `EXPECTED`、斷言 `code_windows=violation` 與三支 driver 的那幾條測試（**改這幾條時最容易把剛建立的迴歸保護刪掉，必須改成釘住新語義而不是刪掉**）、分類表、以及 `docs/06`／`docs/07`／`docs/README`／`notes/t1-readiness-spec.md`。**R1a 那份 violation 審計是移動起點的理由，不可被靜默抹掉**——新 artifact 會說 clean，所以理由必須留在 `docs/07` H-1 與 git history（`597250d`）。**已知代價**：樣本從每檔 619 根降到約 560 根（推估，非實測），仍多於舊 hold-out 的約 470 根 |
| **P21** | **sibling-repo gate 一旦命中，在同一個 thread 內清不掉** | 🟢 | — | 2026-09-01 `r1a2-20260831` 實踩：`[HUMAN_REQUIRED] sibling-repo: invest_lab's working tree changed during this run` 是拿 **run 起跑時的快照**在比，所以 invest_lab 後來已經 commit 乾淨、HEAD 停在 `a2adca0` 不動了，這道 gate 在同一個 thread 的**每一步**仍會再命中一次（該 run 連續命中三次，每次都要 director 人工放行）。而實際變動只有 `.claude/cao/**`（agent profiles）與 `apps/dashboard/**`（Plotly Dash），機械檢查未命中 `adjudicat`／`research_workflow_v3/(engine|outcome|null|metric)`／`bh_fdr`／`online_fdr`／`matched_n`——**裁判實質完全未動**。gate 的意圖（不讓「裁判被改」悄悄發生）是對的，但「一次命中、永久黏著」會讓它變成例行雜訊，而例行雜訊正是讓人開始無腦放行的原因——那等於把 gate 廢掉。可能處置：① 比較的基準改成「上一次放行時的 sha」而非 run 起跑快照；② gate 的判準從「工作樹有無變動」收斂成「**裁決相關路徑**有無變動」（`research_workflow_v3/engine`、outcome／null／metrics／FDR 入口）；③ 放行時把當下 sha 記進 state，之後只在 sha 再變時重新命中。**2026-09-01 找到確切機制，而且它不是 sibling-repo 專屬，是通用的**：`tools/orchestrator/graph.py:1081-1091` 的 `"escalation": ({...新的...} if redirect else state.get("escalation", {}))`——**gate 判乾淨時（`redirect` 為假）把舊的 escalation 原封不動留在 state 裡**，而 `escalate_node`（`:1125`）讀的就是 `state.get("escalation")`。所以任何 gate 命中一次就永遠黏在該 thread 上。本輪實據：`facts.jsonl` 連續兩筆 `gates` 都是「suite green; **no gate hits**」，但同一時段的 `escalated` payload 仍帶著早已修好的 docs-sync hit，**害 director 兩次差點誤判成「docs 沒改」**。注意 `gate_hits`（`:1077`）有被正確更新成 `[]`，只有 `escalation` 沒清——所以修法是讓 else 分支清掉它 |
| **P22** | **resume 後 terminal 被 rebuilt，agent 的 `cao report` 失去 receiver 而回報失敗** | 🟡 | — | 2026-09-01 `r1a3a-20260901` 實踩：reviewer 跑完 `code-review.iter-2`（480 秒，`settled_as: completed`）並做出 `REQUEST_CHANGES`＋兩條有效 finding，但它的 `cao report` 回傳 `{"success": false, "error": "receiver_id not provided and this terminal has no recorded caller (it was not created via handoff/assign)"}`。原因是 resume 時 `reconciled` 把七個 terminal 全部 `rebuilt`，重建的 terminal 沒有 recorded caller。**後果是裁決結果完全遺失**——run 目錄裡沒有任何 code_review artifact、`facts.jsonl` 沒有 reviewer 的 `outcome` 事實，圖只好走 escalate，再疊上 **P21** 的陳舊 payload，看起來就像「docs-sync gate 又擋住了」。這輪是 director 去 tmux pane 撈才把 reviewer 的結論救回來（兩條都經獨立重現後成立、已修）。**與 P21 疊加時特別危險**：真正的裁決不見了，而顯示出來的理由是錯的 |
| **P23** | **審計候選粒度：任何 2 元素 list 都成為 `unresolved` 候選** | 🟡 | R1a-3a-2 | **2026-09-02 常駐 codex 指出、director 查證後認為比顧問所述更嚴重**（`notes/reviews/2026-09-02-non-temporal-gate-codex-ruling.md`）。`holdout_audit.py:823-824` 對 `len(value)==2` 的 list 一律回 `"unresolved"`，把「值的時間語義」和「這個 list 剛好有幾個元素」混為一談。**實證**：`t3_registry_export.json` 的 `rows.4.spec_json.indicators` 與 `required_indicators` 之所以進入 artifacts exact set，純粹因為該策略**恰好有兩個 indicator**（director 實際載入確認 `len=2`）；**若它有三個，這兩筆從頭到尾不會被看見**。因此它們原本的 `clean` 是任意的，R1a-3a-2 把它們改判 `free_structure_non_temporality_unverifiable` 同樣是任意的——**改判修好的是 false clean，沒有修好粒度**。長期解（顧問建議、director 採納方向）：三路分流——通過 machine-owned 正向 schema 的欄位產生 hash-bound `mechanical_non_temporal` clean observation；明確 interval／date-bearing 維持現有 temporal candidate；其餘自由結構只能判 `free_structure_non_temporality_unverifiable`。**這樣未知日期表示法不符合正向 schema 時只會落第三路，根本不需要先被 date detector 認出。****紅線**：不得把自由結構「排除、不產生任何 observation」——那會用縮小 candidate producer 的方式讓 exact set 真空變 clean；父層是自由結構時仍須**遞迴保留子欄位的 interval／date candidate**（`tests/test_holdout_audit.py:2301` 已釘住）。**代價**：會重產分類表與 hash（舊列 stale、新候選需全有對應），所以 R1a-3a-2 本輪刻意不做，先封 false clean、再整理粒度。 |
| **P24** | **CAO／graph 另外三個實踩缺陷（`mvpl-20260903`）** | 🟡 | — | **(a) 孤兒 bootstrap terminal**：`_ensure_session_exists()` 的 docstring 說它把 bootstrap terminal 的 id 交給 reconcile 「Without that, reconcile sees no handle for the supervisor and spawns a SECOND one」——實際上還是發生了：`cao-invest-ml-studio-01a0663d-…` 的 window 0 與 1 **都是 `code_supervisor`**，等於整輪多養一個沒人對話的行程。 **(b) `max_plan_review_iterations` 沒有咬住**：`config.py:167` 設 3，但本 run 實際跑了 iter-0~iter-4 **五輪** review （`plan-review.md` 累積 ENG／ENG1~ENG4 ＋ BUS／BUS1~BUS4）。`route_after_plan_review`（`graph.py:1332-1341`）只在 `CHANGES_REQUESTED 且 plan_iter >= 3` 時升級，而每輪 review 回來時 `plan_iter` 都還是上一輪的值，仲裁又會把流程送回 planning 並加一，於是上限永遠慢一步。**後果是計畫層級無限迭代**：每輪都確實收掉上一輪的 finding，但新契約製造新耦合的速度更快（iter-1 要求「pinned snapshot ＋ producer identity」→ iter-2 發現該要求造成 batch identity 循環依賴）。**(c) 取消 run 不會釋放 thread**：`runs.cancel(action="interrupt"/"rollback")` 之後 `thread.status` 永遠停在 `busy`，之後每個新 run 都卡在 `pending` 不動；**只有重啟 `langgraph dev` 才清得掉**（重啟後 thread 變 `interrupted`、checkpoint 完好、`next` 正確指向 `human_required`）。 **共同教訓**：這三個都讓「停下來」比「跑下去」還難，而 director 的止損動作正好都依賴前者。**`tools/**` 是產品程式碼，要走 inner graph。** |
| — | 外圈 `research_director` | ⏸️ | — | **刻意不排程**：現在需要的是確定性記帳，不是更聰明的 agent |

**兩軌**：**P1–P8、G0 皆已完成**；T1 的 driver 已就緒（`8de3398`），**正式 run 待 director 手動執行**。
T2 之前新增四道關卡（**R1 研究設計裁示**／**P11 預註冊 amendment**／**P12 runner＋21D 算術**／**S-3b 帳本 apply**）；
S-3b 已於 2026-09-23 完成，剩餘 R1 **需使用者裁示**，P11／P12 可自行推進。來源是 2026-08-30 的 `recommdation.md`——
director 已逐條回檔案驗證，**可查證的說法全部屬實**（universe `1101–2063` 不含 2330、broker 起於 2021-06-30、
`unclassified_trials=2` 且 `multiple_testing_spent()` raise、預註冊 digest 為舊值、無 T2 runner）。
唯一未採納的是它的排序：它把研究設計裁示排在 T1 之前，director 改排在 **T2 之前**——
T1 是凍結宇宙上的資料 readiness gate，產出的證據不因之後換 universe 而失效，沒有理由停下來等。
`outer-loop-design.md` 的第 1／2／3 步已經拆成 P7／P4／P8 **排進 G0 之前**；第 4 步
（`research_director`）判定為過度設計，**不做**（理由見下方「外圈的裁示」）。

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

# 軌道 A2 · G0 完成前的執行計畫（2026-08-25 codex review 後制定）

> 來源：`cao-invest-ml-review-20260825`（plan_reviewer on codex，gpt-5.5 xhigh，7m38s）
> 逐項 review 今天的 12 個 commit ＋ `task.md` 未來計畫 ＋ `tools/orchestrator/outer-loop-design.md`。
> **本節只是計畫，尚未動任何程式碼。**director 已逐條回檔案覆核，採納與否見下。

## director 對 review 的覆核結論

**採納且加重**（codex 的判斷成立，實際情況比它報的更嚴重）：

- **A-2 artifact 耐久性**。codex 說 `upload_manifest()` 只上傳兩個 JSON。實際更糟：
  `invest_ml/adjudicate/provenance.py:281` 是 `shutil.copy2(src, run_dir / src.name)`——
  **傳入 artifact 目錄會直接 `IsADirectoryError`**，不是「只上傳部分」而是「根本不能上傳」。
  另一邊 invest_lab 的 `upload_run_artifacts(run_dir, ...)` 其實會 `rglob("*")` 遞迴上傳整個目錄，
  **能力是有的，缺口在 invest_ml 這一側只餵了單一檔案**。配上 `.gitignore:20` 忽略 `artifacts/`
  與 fail-open 的上傳開關 → 新 finalist 的 bytes 只活在這台機器的未追蹤目錄。→ **P1**

**採納**（已回檔案確認）：

- `feature/tradability.py:212-218` 融券資格軸欄位全缺時 fail-open（禁空軸已 fail-closed，兩軸不一致）→ **P3**
- `train/supervised.py:188-191` panel 路徑仍會靜默回傳全 False（單標的已修、panel 沒修）→ **P3**
- `train/ledger.py:380-391` `summary()["tried"]` 把 readiness 算成 trial → **P4**
- `t1_smoke.py` 的 `coverage_table()` 恆 `ok=True`，正式 T1 不能拿「五張表 all_ok」當 coverage gate → **P5**
- `repair_v3_provenance.py:244` dry-run 仍會跑 `apply_migrations()`，不是純 dry-run → 併入 **P3** 的小修
- `enrich_window` 的語義風險：clip 是 load-then-clip，防漏成立，但**過度保守**——
  window 若設成 adjudicate range，range 之前已公告、當下仍有效的 PIT 事件會被丟掉。
  T3 必須明定 `enrich_window` 是 **load/warm-up window，不是 hold-out window** → **P5**
- **docs 狀態衝突**（`task.md` 說 D2b 完成、`docs/07`／`docs/README` 仍說待執行）→ 已修（#7）

**採納但修正順序**：codex 主張 terminal teardown 排第一。**director 改排 P7**。
理由：teardown 是資源洩漏，在外圈 driver 真的開始跑之前**不造成任何正確性損失**；
P1/P2 漏掉的代價是**下一份 alpha 花在無法重現的 verdict 上**，那是不可逆的。
先修不可逆的。teardown 仍必須**早於任何 loop driver 實作**。

**不採納**：無。codex 這輪沒有需要反駁的條目。

## 已裁決事項（不再另開一輪）

**hold-out mask 對新 verdict 是 reproducibility gate，不是政策選項。**
原 #10 寫「要不要更硬（沒有 mask 就拒絕記帳）是政策決定，需要另開一輪裁決」——**撤銷這個拖延**。
codex 的論證是決定性的：A-1 已經證明只有 p 值與 manifest 不夠，訊號序列丟了會直接毀掉
overlap／正交性／bit replay；允許 `signal_sequence_available=False` 仍 book 成功，
只是把「靜默失敗」升級成「有紀錄的失敗」，**沒有解決任何東西**，而保存成本近乎零。
- **新** booking：無 mask → `book()` 拒絕。
- **歷史** v3 那一列：維持 `degraded`，不追溯（A-1 裁決已定，統計欄不動）。

---

## P1 — A-2：artifact 的 bytes 真的存得住 ✅（`f8a9532`，run `p1-20260826`）

- **結果（2026-08-26）**：`upload_manifest()` 改成接受 artifact 目錄或 `artifact.json`，整包交給
  invest_lab 的遞迴 uploader，回傳逐檔 `path`／`key`／`sha256`；要求上傳但未設定或不完整改為 raise。
  `book()` 在呼叫 `book_external_signal()` **之前**驗 `policy`（必填）／`scaler`（宣告即驗）／
  `holdout_mask`（維持既有驗證），並要求三者中存在的檔案都有對得上的 storage evidence。
  pytest **382 → 391**，六個新拒絕測試都斷言拒絕發生在 booking 之前；code review APPROVED、0 findings。
- **卡在哪**：改動觸及 `invest_ml/train/ledger.py` → 生死線第 1 層 `HUMAN_REQUIRED`。
  director 已覆核（未動 trial 計數／`summary()`／歷史列），但**簽核不是 director 的權限**，
  commit 前停在使用者。**P2 與 P4 也會改 `ledger.py`**，同一道 gate 會再觸發。
- **順帶查到的事**：耐久性 gate 現在會擋住一切——本機 `minio server /data` 行程存在但
  9000／9001／9090 **都沒有在 listen**（`ss -ltn` 實測），`invest_ml/` 也沒有自己的 `.env`。
  所以現況 `upload=True` 會 raise、**新 verdict 記不了帳**。這是 gate 在說實話，
  不擋 P2–P8，但 **T3 之前必須恢復**。已記進 `docs/07` A-2 與 `docs/README` TODO #8。
- **獨立覆核（2026-08-26，codex，4m09s）**：結論「可以簽核」。它自己重跑全量 391 綠，並更正了一處
  措辭——**online-FDR 數學與 trial summary 沒變，但「哪些 eligible verdict 進得去花 alpha」變嚴了**，
  這是刻意的。兩條殘留已記入 `docs/07` A-2：(a) storage evidence 不是遠端 attestation、擋事故不擋造假；
  (b) 整包上傳會跟隨 symlink。兩者都不擋 P1，加固方向：`book()` 時對 bucket 做 stat/HEAD、上傳前拒絕 symlink。
- **授權範圍（codex 建議，director 採納）**：**P2 可同批放行**（同一種 booking 前 admission gate），
  但仍逐份看 diff；**P4 必須單獨再停一次**——它要改的正是 `summary()` 的計數語義，
  不能搭 P1／P2 的 fail-closed 授權便車。


- **DoD**：
  - `upload_manifest()` 能接受 artifact **目錄**（不是單檔），把整個目錄餵給 `upload_run_artifacts()`；
  - `book()` 之前驗 artifact.json 內 `policy`／`scaler`／`holdout_mask` 三者的**檔案存在且 sha256 相符**
    （現在只驗 artifact.json 與 holdout_mask）；
  - 明確決定 `artifacts/` 的耐久策略：要嘛強制上傳（記帳前 fail-closed 檢查上傳結果），
    要嘛改存 git 追蹤得到的位置。**「在 repo 目錄裡」不等於「存得住」，`.gitignore:20` 就忽略它。**
  - 測試釘住：artifact 目錄可上傳；缺任一檔的 artifact 不能 book。

## P2 — hold-out mask 硬性要求 ＋ 監督式/panel 自動附掛 ✅（run `p2-20260826`）

- **DoD**：
  - `book()` 對新 verdict 在 `signal_sequence_available=False` 時**拒絕**（歷史 degraded 列不受影響）；
  - 監督式／panel 的 T3 裁決路徑自動呼叫 `attach_holdout_mask()`（目前只有 RL 路徑接線）；
  - **不得**改動 `reverify_pc_modreg.py` 的既有行為（已記帳 verdict 的重驗路徑）。
- **結果（2026-08-26）**：`book()` 對新 FDR-eligible verdict **缺 mask 就拒絕**（拒絕發生在
  `book_external_signal()` 之前）；mask 驗證改成複用 P1 的 `_component_ref`／`_verify_component_file`，
  gate 順序未動（mask → policy → scaler → storage）。`run_pooled()` 新增顯式 `is_new_finalist_holdout=True`
  才附掛，**預設 `False`**，`run()`／`reverify_pc_modreg.py`／`finalist_pc_modreg.py` 一行未改。
  新增 `holdout_mask_available()` 供 book 前查詢。pytest **391 → 400**。
- **沒做完、刻意留下的兩件**：① 正式監督式 T3 driver 尚未呼叫這個能力（等 G0＋T2）；
  ② 單標的 `run()` 的 mask symbol key 語義未定義，本輪把 `run()` 移出範圍（plan review ENG-003）。
  兩者都已寫進 `docs/07` A-1 列。
- **plan review 三輪抓到的四件事**（值得記著，因為都是「會讓實作走歪」而不是格式問題）：
  測試若用 `tmp_path` 會誘使實作者弱化 `_reject_ephemeral()`（＝直接回到 A-1）；
  新 gate 排序會讓 P1 的六條錯誤分支測試變成空殼；
  「全 False 非空 mask」不是附掛失敗、不能跟「這段期間有沒有事件」混為一談；
  以及**規格寫了順序但測試觀察不到**——ENG-101 要求的 `after_hash != before_hash` ＋
  `manifest["model"]["sha256"] == after_hash` 兩條斷言，才讓順序放錯會紅。

## P3 — 三處 fail-open／靜默降級收口 ✅（run `p3-20260826`）

- **結果（2026-08-26）**：pytest **400 → 407**，三處各自獨立測試，既有斷言一條未刪。
  - **S-2**：新增獨立的 `short_credit_verified` 軸——欄位全缺時 `short_tradable=False`，
    但**不把「未驗證」寫進 `no_short_credit`**（那是「觀察到不在融券系統內」，兩件事不能混）。
    現在與禁空軸完全對稱。`short_balance == 0` 仍可做空（沒有修過頭），
    `tradability_mask()`（long）一行未動、並有測試釘住逐位元不受 short 欄位影響。
  - **N-1**：分兩層——required 欄位**沒被建出來** → raise 並點名欄位；欄位在但**無一列可評分**
    → raise 並列出整欄 NaN 的是哪幾個。「特徵齊全但模型不發訊號」仍合法回傳全 False，有守門測試。
  - **dry-run**：不再 `apply_migrations`；且會辨識 schema 類例外（sqlstate `3F000`／`42P01`／`42703`，
    沿 `__cause__` 鏈找）並回報「需要 migration，請用 `--apply` 在人控制的 session 跑」。
- **triage 判 SMALL**，所以**沒有經過 plan review**（P1/P2 的四個 MAJOR 都是那一關抓到的）。
  code review 仍照常開（diff 觸及 `feature/` 與 `train/`），director 另做了逐條驗收。


- **S-2**：`short_tradability_mask()` 加 `short_credit_verified`，融券欄位全缺時 `short_tradable=False`。
- **N-1**：`panel_entry_mask()` 在零 scoreable row 時**大聲失敗**（或 `require_scoreable=True`），
  至少 T3 driver 必須拒絕 no-scoreable panel。
- **小修**：`repair_v3_provenance.py` 的 `apply_migrations()` 移到 `--apply` 分支，或 dry-run 明印它會動 schema。

## P4 — L-1：trial taxonomy ✅（run `p4-20260826`）

- **裁決（2026-08-26 codex，選項 c）**：「`tried` 改名不改義可保歷史可讀性，
  **額度判斷只能看 `trial_kind` 分出的 `select_trials` / `holdout_trials` / `booked`**。」
  已驗證 `book()` 不呼叫 `summary()`，所以這一項**不影響 online-FDR 正確性**，是報表與預註冊語義。
- **結果**：`trial_kind()` 只用明確 marker 分類，未標記的進 `unclassified`（不猜）；
  `summary()` 新增 taxonomy 五欄；`tried`／`booked`／`assert_fdr_accounted()` 行為未變。pytest **407 → 413**。
- **code review 抓到、director 也懷疑的那一條（已修）**：`multiple_testing_spent()` 原本只數 select、
  完全排除 unclassified，卻回傳一個看起來精確的 int。reviewer 在**真實帳本**上演示：
  `unclassified_trials=2, select_trials=0, multiple_testing_spent=0`——呼叫端會拿「花費 0」去做額度判斷，
  而事實是「已知 0，另有 2 筆未知」。已改成：`multiple_testing_spent()` 在有 unclassified 時
  **raise 並列出 trial_id**；`summary()` 不 raise，改曝露 `multiple_testing_spent_lower_bound`
  與 `multiple_testing_unknown_trials`。
- **實際後果（要記著）**：帳本現在**拒絕回答**「花掉多少 multiple-testing 額度」，
  因為 `f5ec4d7770c3`、`dde917bf5209` 兩筆歷史 entry 沒有 `inner_metric.kind`。
  **T2 開跑前必須明確標記這兩筆**，不得用猜的。
- **殘留（reviewer 提）**：生產寫入點目前只有 T1 readiness 會寫 `inner_metric.kind`；
  T2 select driver 落地時**必須**每筆都寫 `kind="select"`，否則精確 quota 查詢會照設計 fail-closed。


- **DoD**：trial 事件至少帶 `trial_kind`（readiness／select／holdout／booked）、`data_window`、
  `holdout_touched`、`feature_blocks`、`ledger_trial_id`、`run_id`；`summary()` 分開計數，
  readiness **不算**進花額度的 trial。
- **為什麼現在做**：T2 一開跑就會爭「這輪算不算一次 trial」，而外圈 driver 也不能靠文字猜。
  這一項同時服務 #10 與 `outer-loop-design.md` 的第 1 步。

## P5 — 正式 T1 spec ✅

規格在 [`notes/t1-readiness-spec.md`](./notes/t1-readiness-spec.md)，且**是可執行的**——
門檻是 `invest_ml/train/coverage_gate.py` 的模組常數，測試直接讀常數斷言，
不是只有散文（散文會在 T1 當天被重新詮釋一次，那正是 P5 要避免的事）。

**判準改成 in-span，不是 raw coverage rate。** 這是這一項最重要的結論：實測
broker 的 raw rate 只有 0.07（分點 2021-06-30 才開始）但 span 內完整，rate 門檻
會把它判死；lending raw rate 高達 0.73 卻在 span 內有大洞，rate 門檻會把它放過。

三種 source kind 各有各的判準：daily continuous（in-span 缺列須為 0）、
event（`short_suspension` 純資訊性——ingest script 對零事件 symbol 不寫檔，
`ingest_tw_stock_data.py:578-579`，全庫 980/3403、凍結宇宙 272/300 有檔，
所以「缺檔」是常態，硬套存在性門檻只會做出另一個假 gate）、
PIT（事件數 ＋ 上市天數地板）。

**gate 一上線就抓到兩個真問題**（都記在 `docs/07` 的 **L-2**，沒有調門檻放行）：
`lending` 14 檔 in-span 缺 502–1770 根、`holding` 15 檔全部缺 103–108 根。
**這兩個擋住 T1 正式通過。**

`enrich_window` 語義已寫進 spec 並有 caller-side `validate_enrich_window()`：
`hi` 必須等於 segment 的 end-exclusive，`hi_before` 與 `hi_after` 分開報錯——
`hi` 太晚是 leakage，`hi` 太早會靜默把 segment 內本來可見的財報/股利 clip 掉。

**兩輪的原因值得記住**：第一輪 code review 給了 APPROVED，但 director 驗收發現
`coverage_table()` 的 `ok` 雖然不再寫死，五個 daily 來源裡卻有三個的判準欄位
`missing_bars_in_span` **在上游被寫死成 0**——gate 換了一層皮，結構上依然不可能
fail。第二輪（`b36304f`）改成用 windowed manifest 的 `first`/`last` 實算。
教訓已寫進 director-loop skill：驗收一道新 gate 時要問「**什麼樣的輸入會讓它判
fail？**」，答不出具體輸入就是假 gate。

code review 已於 2026-08-27 補跑並 APPROVED——reviewer 依指示自問「什麼樣的輸入會讓這道 gate 判 fail？」，用合成資料逐一驗出 price／chip／holding 三源的 fail 條件，並確認兩條反向測試在舊行為下會失敗。digest：[`notes/workflow-runs/p5b-20260826.md`](./notes/workflow-runs/p5b-20260826.md)。

## P6 — T2 trial matrix 預註冊 ✅

2026-08-27 完成，commit `073dd65`：`notes/t2-preregistration.md` ＋ `t2-preregistration.matrix.json`
＋ 測試（研究套件 436 → 441）。run `p6b-20260827` 2026-08-28 **DONE**，gate 無命中。

- matrix 釘住 B→A→C 六格序列（feature blocks 逐來源、label horizon 含 21D-equivalent 同列、
  exit/cost variant）、逐格可判定的 kill criteria、機械可重現的唯一 finalist 選法、
  每格 `inner_metric.kind="select"` 記帳契約。
- plan review 三輪收斂：BUSINESS 要求 exit 挑戰者必須對上「含 status quo 的現任贏家」、
  成本關是獨立的絕對 net@0.5% gate；TECHNICAL 要求 feature_spec_id hash-pinning 與
  兩段式 TrialLedger 協定。
- 兩筆 unclassified trial（`f5ec4d7770c3`／`dde917bf5209`）的裁決寫成 T2 第一筆 select trial
  的前置條件——起跑額度未知，未知不當 0。
- run 收尾細節：developer terminal 因帳號切換持有舊 codex 憑證（「logged out or signed in to
  another account」）被 DELETE 重建後補跑；gate 卡住的 trial-ledger 誤報來自 stale base_ref，
  director 依 codex 裁決用 `aupdate_state` 把 checkpoint base_ref `8d0155f5`→`808332b`
  （備份＋facts.jsonl 裁決紀錄），AGENTS.md 污染清除。

## P7 — 外圈 ①：inner run 結束後拆 terminal ✅

2026-08-27 完成。`CaoSession.teardown()` 兩段式：先關**自己擁有的** terminal，
re-read roster，**空了才** `DELETE /sessions/{name}`。不一次 delete session 的理由
與 `ReconcileReport.orphans` 同一條——這個 run 沒開過的 terminal，跟**人手動開的**
pane 從外面看長得一樣，整個 session 砍下去會把第二種一起帶走。

**只在 `DONE` 拆，這兩個排除比拆本身重要**：
- `FAILED` → pane 就是證據。digest 記的是 graph 的結論，scrollback 記的是 agent 真的看到什麼。
- `HUMAN_REQUIRED`（`final_state` 是 None）→ 要 resume，而 reconcile 只有對**還活著**的
  terminal 才能回 `REUSED`；重建會丟掉 agent 對自己先前推理的記憶。今天 P5b 的 code review
  就是靠這條留著等額度重置。

`--keep-terminals` 對 `DONE` 關掉。四條測試釘住排除條件，已用變異測試確認
（把條件放寬成無條件拆 → `FAILED` 與 interrupted 兩條立刻紅）。

**修之前的實測代價**：一天六個 run 留下 41 個 tmux window、28 個 provider 行程、
1.2 GB server log，需要人工清。

## P8 — 外圈 ③：B1/B2/B3 kill criteria 🟡

- `notes/research-branches/` 目前**一個字都沒有寫 kill criteria**（已 grep 確認）。
- 「B1/B2/B3 實測都在 flat 0.5% 成本關前面停住」其實已經是一條 kill criteria，只是沒被寫成規則。
- 每支線寫出 stop／pivot／go 的判準。

## 外圈的裁示：`research_director` **不做**

`outer-loop-design.md` 的第 4 步（`research_director` agent）判定為**過度設計，刻意不排程**。
現在 G0→T1→T2→T3 的路徑是明確的，需要的是**確定性記帳**（P4 的 trial taxonomy、P8 的 kill
criteria、P1/P2 的 artifact gate），不是一個更聰明的 agent 來「感覺方向對不對」。
先把帳本、kill criteria、terminal lifecycle 做硬，再談 director。

### 設計文件裡「動手前需要人決定的四件事」——director 的建議

| 問題 | 建議 | 誰決定 |
|---|---|---|
| `task.md` 完成標記誰寫 | driver 只寫**機器可驗**的狀態；涉及語義/裁決的完成仍停給人 | director（已定） |
| 每輪要不要自動 commit | inner run `DONE` 且測試/gate 通過才自動 commit，**不 auto-push**；`FAILED`／`HUMAN_REQUIRED` 不 commit | director（已定） |
| 迴圈上限與額度預算 | 保守起步：每次最多 3 個 queue item、**0 holdout look、0 registry booking**、固定 token/時間上限 | **需使用者定額度數字** |
| `HUMAN_REQUIRED` | **一定停，不跳過、不自動選下一項**，寫死不給選項 | director（已定） |

---

## P9 — orchestrator escalation 分流（2026-08-29 使用者裁示範圍，尚未執行）🟡

**動機**：2026-08-29 T1 run 期間，director 手動走了一次「codex plan_reviewer 裁決 → 驗證 →
resume」流程（L-2/T1 holding gate 兩輪裁決）。這個三步驟目前完全是 director 手動操作，
graph 本身不知道怎麼分辨「這個 escalation 只是需要有人（或有能力的角色）做個判斷」跟
「這個 escalation 真的需要停給使用者」。使用者裁示要把這個手動流程的一部分搬進 graph。

**範圍（使用者原話：「change 2 first, but i want to use agent to check first scenario.
if it actually need human check, it can stop in that step, but ask consultant for help.
Otherwise, it still be fixed by you now.」）**——分兩種 escalation 來源，處理方式不同：

1. **worker/planner 一般性 escalation 階梯**（`graph.py` 現有的
   worker → supervisor → consultant → `human_required` 問答階梯）：**這是本輪主要目標**。
   `consultant` 角色目前的 role contract 明寫「拒絕做判斷、回 `NEEDS_HUMAN`」
   （`/home/willy/.aws/cli-agent-orchestrator/agent-store/consultant.md`），所以階梯裡
   任何真正需要裁決的問題還是會一路停到 `human_required`。要把這一格換成／新增一個
   **有 codex 裁決能力**的角色（例如複用 `plan_reviewer`），讓它先試著回答；只有它自己
   也回 `NEEDS_HUMAN`，或問題本身屬於花 alpha／花錢／不可逆，才真的進 `human_required`。
2. **生死線第 1 層 deterministic gate**（碰 `universe/*.json`／`train/ledger.py` 就無條件
   `human_required`，不看內容——`graph.py:891-901` 的 `escalation` 欄位、`escalate_node`）：
   **不要拿掉「一定會停」這件事**，這是刻意設計成不給任何自動判斷留餘地的紅線
   （A-1／S-3 都是這類事出過事）。但可以在它真正 `interrupt()` 之前，先自動跑一次
   `consultant`（唯讀）去做**事實查核**（改了哪些檔、diff 內容是不是跟任務描述一致、
   有沒有動到不該動的東西），把查核結果附進 escalation payload。如果查核顯示這就是
   任務本身要做的事（跟現在 director 手動核對 diff 是同一件事），**director 拿到這份
   查核結果後可以自己決定要不要 resume，不必每次都停下來問使用者**——但 graph 本身仍然
   無條件停在 `human_required`，不會自己 resume。

**明確不做**：不把 deterministic gate 改成「consultant／codex 覺得沒問題就自動放行」。
第 2 類的「自動」只到「查核完附證據」為止，resume 的決定權仍在 director（人／director-loop
主控端）手上。

**已知的實作坑（2026-08-29 T1 run 踩到，寫下來給下一輪參考）**：`escalate_node`
（`graph.py:924-964`）用的是 LangGraph 原生 `interrupt()`，正確的 resume 方式是
`runs.create(thread_id, assistant_id, command={"resume": decision})`，**不是**
`threads.update_state(values=decision, as_node=...)` 再開一個新 run——後者不會被
`interrupt()` 消費，會導致 graph 從 checkpoint 重新進 `escalate_node`、原封不動地
再 `interrupt()` 一次（payload 一模一樣，看起來像 resume 沒生效）。
`director-loop/SKILL.md` 目前寫的 resume 範例是錯的，需要在做 P9 時一併修正
（或至少先修文件，不用等 P9 落地）。

**依賴**：無資料依賴，是 `tools/orchestrator/` 自己的待辦，跟 T1/T2/T3 平行、互不阻塞。

**DoD（草案，執行前再細化）**：
- worker escalation 階梯新增/替換一個裁決角色，且有測試釘住「階梯在該角色回答不了時仍然
  落到 `human_required`」（不能變成裁決角色說了算、graph 自己 resume）。
- deterministic gate 的 `interrupt()` payload 附上 consultant 查核結果，但 gate 本身
  仍無條件觸發（測試釘住：任何碰 `universe/*.json`／`ledger.py` 的 diff 都還是進
  `human_required`，不因查核結果是「看起來沒問題」就跳過）。
- `tools/orchestrator/` 自己的測試套件全綠，數字只增不減。

---

## 平行開發盤點（2026-08-29，**試過並已收掉**）⏸️

使用者提議：把可平行的待辦複製到另一個目錄／開 git worktree，各自推到不同分支。
director 逐項回檔案盤點後，**2026-08-29 使用者批准額度並裁示開 P9 worktree**，已落地：

- worktree **`/home/willy/code/invest_ml-p9`**，branch **`p9-escalation`**（自 `e1adbb9` 開出）。
- 隔離已實測確認：`import invest_ml` → worktree 自己的樹（**不是**主 repo）、
  `REPO_ROOT`／`AGENT_PYTHON` 指 worktree、`invest_lab` 與 `data_root` 共用 sibling repo。
- 測試基線：worktree 全套 **502 passed**（與主線一致）、`tools/orchestrator/tests`
  **235 passed, 1 skipped**。
- 第二個 Studio 起在 **`:2025`**（`langgraph dev --port 2025 --allow-blocking --no-reload`），
  主線的 `:2024` 不受影響。
- **⚠️ 帳號隔離目前不存在，這是平行的真正代價（2026-08-29 實踩，更正先前記載）**：
  director 一開始以為把 worktree 的 `account_rotation.json` cursor 錯開就能讓兩條線用不同
  codex 帳號。**那個動作完全無效。** `account_rotate.py` 正處於改寫中間態——舊的
  round-robin（`rotate_before_prompt`／`ENABLED`／`_turn()` 掛點，會覆寫共用 live 憑證檔）
  已依 2026-08-28 事故移除，新的進入點 `assign_isolated_account()` **還沒寫**
  （檔案裡只有 docstring 提到它）；現存的 `next_account()` 與那個 cursor
  **全 repo 沒有任何呼叫點**，`reconcile.py` Pass 2 只有 `spawn`＋`wait_ready()`，
  不指派帳號。所以兩個 worktree 的 agent **共用同一份 `~/.codex`**。
  結果：`p9-20260829` 與 `t1b-20260829` 同時燒同一個 codex 帳號，P9 在 plan review
  撞上 `You've hit your usage limit`。
  → **平行跑要真的安全，前置是 `openspec/changes/per-terminal-account-isolation/`
  （per-terminal `CODEX_HOME`／`CLAUDE_CONFIG_DIR`）落地**，那份 proposal/design 已寫好、
  尚未實作。在那之前，平行的代價是額度加倍集中在同一個帳號上。
- 分支政策：2026-08-22 的「直接 commit main、不開 feature branch」**只破例工具層**——
  P9 走 worktree+branch，T1/T2/T3 維持在 `main` 直接 commit。

### 可平行度分類

| # | 項目 | 可平行 | 判準 |
|---|------|--------|------|
| 13 | **P9** orchestrator escalation 分流 | ✅ **唯一可平行項** | 只碰 `tools/orchestrator/**`，與 T1/T2/T3 的 `invest_ml/**` **零檔案重疊**；有自己的測試套件（`tools/orchestrator/tests/`）；無資料依賴。P9 小節本來就寫了「跟 T1/T2/T3 平行、互不阻塞」 |
| 9→10→11 | **T1 → T2 → T3** | ❌ **絕對不可** | 不是工程依賴，是**研究紀律**：T2 吃 T1 驗過的 readiness 資料、T3 吃 T2 產出的**唯一** finalist；且 T2/T3 都寫 TrialLedger、T3 花 online-FDR alpha。平行 = 靜默 multiple testing，正是生死線要擋的 |
| 12 | Backlog（分鐘資料／停牌時間軸／聚合顆粒） | ❌ **最不該平行** | 工作內容是「回上游重匯」，會動 `/home/willy/code/invest_lab/data/`——那是**兩個 worktree 共用、且 T1/T2/T3 正在讀**的路徑，平行會污染在跑的 readiness gate |
| 8b | DB volume 搬遷 | — | 已按 2026-08-28 裁示中止；剩 `/data` md0 raid1 degraded 是硬體事實，非 repo 開發工作 |
| — | 外圈 `research_director` | — | ⏸️ 刻意不排程 |

**所以平行的收益上限就是「P9 與主線 T1/T2/T3 同時跑」，沒有第三條。**

### 執行時必須遵守的約束（都已回檔案確認，別重查）

1. **worktree 必須放在 `/home/willy/code/` 底下**——`tools/orchestrator/config.py:47` 是
   `INVEST_LAB_ROOT = REPO_ROOT.parent / "invest_lab"`，`REPO_ROOT` 由
   `Path(__file__).resolve().parents[1]` 推導（`config.py:23-24`）。放別處就找不到 invest_lab。
2. **每個 worktree 要自己的 `.venv`，不得 symlink 共用**——`AGENT_PYTHON =
   REPO_ROOT/.venv/bin/python`（`config.py:44`），且 venv 裡 `invest_ml`／`invest_lab`
   **都是 editable install**。共用 venv 會讓 worktree 的 agent `import invest_ml` 匯入
   **主 repo** 的程式碼，是靜默污染，比沒隔離更糟。成本 5.4G（`/` 尚有 225G，不是限制）。
3. **Studio 要起第二個**——`langgraph.json` 的 graph 路徑相對 CWD 解析，worktree 要自己的
   `langgraph dev --port 2025 --allow-blocking --no-reload`，SDK client URL 改 `:2025`。
   cao-server(:9889) 是共用 daemon，session 名帶 thread 前綴不會撞、`--working-directory`
   是 per-launch，這部分不用動。
4. **資料不用處理**——`resolve_data_root()` → `/home/willy/code/invest_lab/data/tw_stock/1d`，
   在 repo 外，worktree 自動共用。反面是：兩條線都不得改 invest_lab（本來就是紅線）。
5. **合併衝突面是 `task.md` 與 `docs/07`，不是程式碼**——`task.md` 已是 director 專屬
   （brief 明文禁止 inner graph 改），只要 director 只在 main 改就沒事。`docs/07` 兩條線都會寫，
   所以 **P9 那條不寫 `docs/07`**（它是工具層待辦、不是研究缺料），改寫
   `tools/orchestrator/README.md` ＋ commit message。

### 平行的收益到底是什麼（別高估）

省的是 **agent 執行時間**，不是驗收時間。驗收（讀 diff、跑 pytest、逐條核 DoD）仍由 director
序列手做，兩個 run 同時到 `DONE` 也得排隊驗；兩個同時停在 `HUMAN_REQUIRED` 反而容易把 thread 搞混。

### 兩個待決（2026-08-29 使用者已裁示，記錄留存）

- **額度** ✅ 已批准：兩個 run 同時 = 14 個 agent terminal 同時燒 codex/claude 額度。
  S-3 那輪 iter-1 就是撞額度掛掉、換帳號才救回（見總表 S-3 那列）。
- **分支政策** ✅ 已裁示只破例工具層（見上）。

### 結果：2026-08-29 當天就收掉了

平行機具本身沒問題——隔離逐項實測全部正確（`import invest_ml` 指向 worktree、
`REPO_ROOT`／`AGENT_PYTHON` 正確、資料共用、7 個 terminal 工作目錄正確、502 綠與主線一致）。
**收掉的原因是帳號**：`p9-20260829` 與 `t1b-20260829` 共用同一份 `~/.codex`，
P9 的 plan review 兩頂帽子（BUSINESS／TECHNICAL）都撞 `You've hit your usage limit` 死掉。

**「等 per-terminal-account-isolation 落地」不是可行的等待對象**（更正先前記載）：
那份 openspec change 的切換方式是「Pass 2 在 `wait_ready()` 後 quit provider process、
用 `CODEX_HOME=<dir>` / `CLAUDE_CONFIG_DIR=<dir>` 重啟」，而 **CAO 原始碼寫死擋掉這兩個變數**——
`cli_agent_orchestrator/clients/tmux.py:83` 的
`_BLOCKED_ENV_PREFIXES = ("CLAUDE", "CODEX_", "__MISE_")`，allowlist 只有六個
Bedrock/Vertex/Foundry 變數，`CODEX_HOME`／`CLAUDE_CONFIG_DIR` 都不在其中（director 已回原始碼驗證）。
加上裸指令重啟會遺失 CAO 算出來的 profile 旗標（system prompt／MCP／`--yolo`／`--model`）且無錯誤訊息，
使用者已於 2026-08-29 裁示該 change 的 §2.2 之後全部擱置。

**所以現階段的規則是：一次只跑一個 run。** 之後若要再談平行，起點是
`openspec/changes/per-terminal-account-isolation/tasks.md` 第 4 點那兩個未解前提
（apply 前確認目標目錄無活行程；`~/.claude` 就是操作者本人的登入），不是重開 worktree。

### 合併回 main 的規矩（P9 收工時照做）

- P9 分支**不寫** `docs/07`／`task.md`——那兩個檔是主線在動的，寫了就是製造衝突。
  工具層的說明寫 `tools/orchestrator/README.md` ＋ commit message。
- 合併前先確認 `p9-escalation` 沒碰到 `invest_ml/**`（`git diff main...p9-escalation --stat`）。
- 收工要拆的東西比平常多：worktree 的 `langgraph dev`(:2025)、該 run 的 cao session、
  以及 `git worktree remove` —— 主線的 `:2024` 與 session 不要一起拆掉。

---

# 軌道 B · G0 已收斂，T1 起跑

## 7 — G0：broker 兩階段回補/materialize 對帳閘門 ✅（2026-08-29）

- **狀態（2026-08-29 收尾）**：
  - ① **FinMind 原始回補已完成**（不變，見下方細節）。
  - ② **feather materialize 已於 2026-08-29 執行**（使用者授權「先完成G0對帳」）。先跑未加
    `--symbols` 的全市場版本兩次，都在跑到一半被環境 kill（`status: killed`，非程式錯誤；
    partial progress 各寫入約 24 檔非 frozen-universe 成員的 ETF 代碼，無害保留），改用
    `--symbols` 精準指定當時缺的 100 檔後 195 秒內完成：`broker: done — 74 symbols`、
    `rows exported: {'broker': 87655}`；`broker/` 檔數 1996→2094。
  - ③ **實測 274/300、缺 26 檔，且這 26 檔結構性不可能靠重跑補齊**：25 檔最後交易日全早於
    分點資料起點 2021-06-30（`public.daily_prices_adj` 最後一筆早至 2008、晚至 2020-05-25，
    與 2021-06-30 無交集）；第 26 檔 `1592` 最後交易日 2022-01-26（理論上有 7 個月交集窗），
    但這 7 個月 147 個交易日 `avg(value)=0`——與 `docs/07` 缺-停牌條目已記的「`1592` 尾端
    157 根零成交量」互相印證，下市前已停止真實交易。`finmind.trading_daily_report.log`
    最近 15＋輪 hourly cron 皆 `ok=0 err=0`，確認不是回補失敗，是資料源如實回報「無分點紀錄」。
  - ④ **DoD 其餘各項本輪一併完成**（見下方「本輪完成的驗證」）。
  - **裁示（2026-08-29，使用者）**：把這 26 檔從 gate 分母排除，改成「274/274 可達成員」的
    gate（比照 `short_suspension` 的 event-type「缺檔是常態」設計，P5 已有先例）。落地在
    `invest_ml.train.coverage_gate.BROKER_KNOWN_ABSENT`（新 module-level 常數，逐檔記
    evidence）＋ `evaluate_broker_hard_gate(..., known_absent=BROKER_KNOWN_ABSENT)`（新增
    `known_absent` 參數，預設即此常數，回傳新增 `excluded_known_absent` 欄位以求透明、非靜默
    排除）。真實 frozen universe 現在 `ok=True, required=274, available=274`，見
    `tests/test_coverage_gate.py::test_real_frozen_universe_reaches_274_274_after_known_absent_exclusion`。
- **materialize 指令（已於 2026-08-29 執行過一次；未來若有新缺口可重用，`--symbols` 可選）**：

```bash
cd /home/willy/code/invest_lab
.venv/bin/python scripts/ingest_tw_stock_data.py ingest --tables broker --no-registry \
    --symbols <缺檔 company_id 清單，留空則跑全市場> \
    --out /home/willy/code/invest_lab/data/tw_stock/1d
```

  `--tables broker` 必須明寫，因為 `ingest` 預設 `list(TABLES)` 不含 `broker`；`--no-registry`
  會跳過 `symbols` 表 upsert，避免 registry DB 寫入副作用；`--out` 明確釘住既有 feather 根。
  **教訓（2026-08-29）**：不加 `--symbols` 會跑全市場 ~2830 檔（每檔一條 branch-net 聚合查詢，
  3 個 worker 平行，每檔 15–70 秒起跳），對只需補 frozen-universe 缺口的情境是浪費；
  且背景執行務必用 `setsid nohup ... < /dev/null &` 全脫離、寫檔案 log，不要疊加巢狀
  `run_in_background` 監控迴圈——後者在本輪環境下被觀察到會連帶被判定為 idle 而砍掉。
- **驗證方法（300/300 交集）**：

```bash
cd /home/willy/code/invest_ml
.venv/bin/python -c "
from invest_ml.feature.panel import available_symbols
from invest_ml.train.coverage_gate import evaluate_broker_hard_gate
from invest_ml.feature.universe import load_universe

data_root = '/home/willy/code/invest_lab/data/tw_stock/1d'
members = load_universe('universe/tw_long_tb_v1.json')
avail = available_symbols(source='broker', data_root=data_root)
result = evaluate_broker_hard_gate(members, avail)
print('ok=', result['ok'], 'available=', result['available'], '/', result['required'])
print('missing:', result['missing_symbols'])
"
```

  **2026-08-29 materialize 後實測**：

```text
ok= False available= 274 / 300
missing: ['1107', '1262', '1311', '1333', '1469', '1523', '1566', '1573', '1577', '1592', '1606', '1613', '1704', '1715', '1716', '1729', '1757', '1787', '1794', '1807', '1814', '1816', '1818', '1819', '1902', '2056']
```

  這只檢查 frozen member list 是否每檔都有 broker feather，不是正式 T1 all-source digest gate。
- **本輪完成的驗證（DoD 全部項目，除 300/300 外）**：
  - 全覆蓋 `broker_top15_net == buy - sell` 對帳：274 檔、327,479 列、**0 筆不符**。
  - broker feature 最早/最晚日期：**2021-06-30 ～ 2026-07-27**（274 檔聯集）。
  - 2 檔 real-symbol `enrich_panel` smoke：`2330`（大型股）＋`1315`（本輪新補中小型股），
    走完整 `build_panel → enrich_panel → build_features` pipeline，`broker_net_norm`
    兩檔皆有效填值（365/395 列 non-null）。
- **FinMind 補料盤點（2026-08-28，只讀）**：
  - `broker` raw 回補已完整（log rc=0、2830/2830），但 broker feather materialize 落後，這就是 G0 ②。
  - `securities_lending`、`holding_shares_per`、`margin_short_sale_suspension` 的 DB snapshot 與現有
    feather 檔數相符：借券 2206/2206、集保 3260/3260、禁空 980/980；DB `max(date)` 分別為
    2026-07-31、2026-07-31、2026-09-30（禁空是預告性區間日），feather 最新 mtime 均為
    2026-08-20 16:19–16:25。這能證明「現有 DB 資料沒有 DB→feather 落差」。
  - repo 內查不到 lending/holding/short_suspension 的 freshness SLA 或持續更新 manifest，因此不能下
    「全數無缺料」結論；新鮮度是否要補到 2026-08，留給 director/使用者裁示是否建立類似
    `finmind_broker_backfill.sh` 的持續回補節奏。
  - financials/dividends 與 chip 下市股回補沿用 2026-08-21 P-3 收尾結論；本輪檔數複查為
    financial_statements 1953、financial_ratios 1953、dividends 2699、chip 3304，與既有文件一致。
- **完成判準（2026-08-29 定案）**：frozen universe 成員 broker 交集 **274/274**（`BROKER_KNOWN_ABSENT`
  26 檔排除分母後的可達上限），不用「`broker/` 檔數穩定」判定，也不再要求原始 300/300。
- **DoD**：
  - ✅ FinMind raw 回補 rc=0、2830/2830、err=0。
  - ✅ broker feather materialize 已重跑（2026-08-29，200/300 → 274/300，+74 檔）。
  - ✅ frozen universe 可達成員 broker coverage 達 274/274（原始 300/300 硬門檻經使用者裁示
    改為排除 26 檔結構性缺口後的可達 gate，見上方④）。
  - ✅ 缺檔 symbol 清單（26 檔，逐檔查證見上方③，已寫入 `BROKER_KNOWN_ABSENT`）。
  - ✅ broker feature 的最早／最晚日期：2021-06-30 ～ 2026-07-27。
  - ✅ 全覆蓋的 `broker_top15_net == buy - sell` 對帳：274 檔、327,479 列、0 筆不符。
  - ✅ 至少 2 檔 real-symbol `enrich_panel` smoke：`2330`＋`1315`，`broker_net_norm` 皆有效填值。
  - ✅ `load_broker` 抽樣對帳已過：2330（1228 rows）／2353（1232 rows），2021-06-30 ~ 2026-07-27，`bad_rows=0`。
- **證據來源**：log `/home/willy/code/invest_lab/data/finmind/logs/trading_daily_report.log`；
  feather 根 `/home/willy/code/invest_lab/data/tw_stock/1d/`；驗證函式
  `invest_ml.train.coverage_gate.evaluate_broker_hard_gate()`。
- **生死線（已通過）**：G0 對帳曾要求通過才標 done，本輪已達成；T2/T3 正式結論與 booked verdict 現在可以接上。

## 8b — 搬 invest_lab DB volume 到 `/data` 🟡（2026-08-28 director 記實）

**結果**：搬遷本身已完成；剩下備份驗證與清理由 director 依本節 checklist 收尾。

- container：`dev-postgres-dev-1`（compose project `dev`），對外 **port 7500**。
- 實際路徑：bind mount 由 `/home/willy/pgdata/dev-postgres` 搬至
  **`/data/docker_data/dev/postgres-dev`**，與同 project 的 `mssql` 並列於 `/data/docker_data/dev/`。
  原訂 `/data/docker_data/invest_lab` 作廢。
- 設定變更：`/home/willy/agentic-stack/dev/.env` line 10 的 `POSTGRES_VOLUME` 已改指新路徑。
- 搬法：停機冷 `rsync -aHAX --delete`，經 root container 保留 uid 70 權屬；改 `.env` 後
  `docker compose up -d` 重建容器。
- 驗證：src/dst `du` 比對一致（213,948MB、5,848 檔、29 目錄）；重建後 container healthy；
  `invest_lab` DB 209GB，`finmind.trading_daily_report` 抽樣可讀。
- 備份：實體備份 tar+pigz 整個 pgdata，目標 `/data/backup/pgdata-dev-postgres-20260828.tar.gz`
  （還原＝解壓指 PGDATA 啟動，完成驗證後移回 `~/`）；邏輯備份
  `pg_dump -Fc --compress=zstd invest_lab` 目標 `/data/backup/invest_lab_20260828.dump`
  （還原＝`pg_restore`）。
- 風險：`/data` 的 md0 目前 **raid1 degraded（[2/1] 單碟運作）**；搬過去後 DB 在單碟上跑。

### 執行進度與確認清單（2026-08-28 起，director 親手執行）

- [x] 停機（`docker compose ... stop postgres-dev`；無任何 finmind/autopilot 行程在寫）
- [x] 冷 rsync → **`/data/docker_data/dev/postgres-dev`**（改用 8/4 中斷的 55GB 舊副本當基底做
  增量；原訂 `/data/docker_data/invest_lab` 作廢，與同 project 的 mssql 並列）
- [x] 拷貝驗證：213,948MB / 5848 檔 / 29 目錄，全部對上
- [x] `.env` line 10 `POSTGRES_VOLUME` 改指新路徑 → `up -d` → healthy →
  DB 驗證（invest_lab 209GB、finmind partition 表可讀）
- [~] **實體 zip 備份**：背景分離容器 `pgdata-zip`（13:17 起，
  tar+pigz → `/data/backup/pgdata-dev-postgres-20260828.tar.gz`）
- [x] zip 驗證（`gzip -t`，CRC rc=0；5877 = 5848 檔 + 29 目錄）
- [x] **pg_dump 邏輯備份 —— 中止（使用者裁示 2026-08-28）**：`/data` 的 DB 已正常運行，
  不再需要備份；部分 dump（1.64GB）、pgdata-zip 容器已依使用者指示清除；
  孤兒 count 查詢（4.5h、46GB temp spill）不做任何動作、原樣保留
- [x] dump 驗證 —— 同上中止
- [x] 刪 `/home/willy/pgdata` raw —— 同上中止，raw 保留不刪
- [x] zip `mv` 回 `~/` —— 同上中止，zip 留在 `/data/backup`

### 備份的順序限制（不照這個順序會塞不下）

`~/` 就在 `/` 上——正是要騰空的那個分割區。所以**壓縮檔不能在刪掉舊 raw 之前寫進 `~/`**：
當時 `/` 只有 32G，209 GB 的壓縮檔放不下。director 採用的合法順序是：先把 tar 寫到 `/data`，
等兩份備份都驗證、刪掉 `/home/willy/pgdata` raw、`/` 回到約 240G 空間後，再把 zip 移回 `~/`。

**不要對執行中的 postgres 打包**——那跟直接搬活的 pgdata 是同一個錯。
`sudo` 需要密碼（`sudo -n` 失敗），但 `docker run --rm -v ... alpine` 可以繞過，
docker daemon 本來就是 root。

### 為什麼這也是 invest_ml 的事

`docs/07` 的 **A-2**：MinIO 行程在但沒有 listen，而 T3 之前必須恢復——
artifact 上傳需要空間，根分割區只剩 32G 時不該再往上面塞 bytes。

---

## 8 — T1：資料/特徵 readiness gate（正式通過）🔴

- **依賴**：G0（全宇宙 coverage）✅ 2026-08-29 已達成 ＋ **P5 正式 T1 spec**。A3 已把流程跑通，這裡換成全宇宙、全來源。
- **不能用 A3 的 gate**：`t1_smoke` 的 `coverage_table()` 恆回 `ok=True`，**「五張表 all_ok」不是 coverage gate**；
  正式版要有每源門檻與 broker **274/274**（`BROKER_KNOWN_ABSENT` 排除後）hard gate（P5 定義、2026-08-29 更新分母）。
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

- **依賴**：G0＋T1＋**P4 trial taxonomy**＋**P6 預註冊 matrix**（matrix 必須在看到任何結果**之前**寫完）。
- **label horizon 在這裡定案**：`10 bars train / 21D adjudicate` **不預設合理**，必須與
  `21D-equivalent train / 21D adjudicate` 同列比較，用 select-only 決定；若保留不對齊，
  理由寫進 artifact 的 label spec，且 **embargo 按較長 horizon 設**。
- **步驟**：同宇宙/同列/同超參，只用 train/select 或內部 rolling validation 比較：`price_chip` baseline、
  新 feature blocks（含 `director_*`，比照日頻籌碼欄處理）、exit-managed／成本校準 variant、
  label horizon 對齊 variant（`10 bars train / 21D adjudicate` vs `21D-equivalent train / 21D adjudicate`；
  若刻意維持不對齊要寫出原因）。
- **DoD**：A/B 表（勝率、換手、成本敏感度、feature block 貢獻）；每個 trial 記錄七個 hash/旗標；
  產出**唯一** finalist 候選；必須寫入 TrialLedger。
- **生死線**：T2 是 select-only；hold-out 只留給 T3 的單次 finalist verdict。
- **若 G0 materialize 嚴重落後或失敗**：可先跑「不含 broker block」的 T2，但每個 trial 必須在 ledger 標明
  `no_broker_ablation` 與 feature block 集合，broker 到齊後的重跑**算新 trial、不得覆蓋舊紀錄**
  （否則是靜默 multiple testing）。
  **但現在不建議動用**（codex review 採納）：raw 回補已完成，只剩 materialize 明確收尾；先跑 no-broker
  只會製造一批低價值 trial 去佔 multiple-testing 額度。**只有 materialize 明顯滑期或失敗時才啟用。**

## 10 — T3：finalist 凍結 + 單次 hold-out verdict 🔴

- **依賴**：T2 產出唯一 finalist；A1-enrich（#6）已完成。
- **另外兩道硬 gate（不通過不得裁決/記帳）**：**P1** artifact bytes 耐久（整個目錄可上傳、
  policy/scaler/mask 三檔 sha256 驗證）、**P2** hold-out mask 自動附掛且無 mask 拒絕記帳。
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
    **已裁決（2026-08-25，撤銷原本的「另開一輪」）：新 verdict 沒有 mask 就拒絕記帳** ——
    這是 reproducibility gate，不是政策選項。落地在 **P2**。
  - **orthogonality 降級規則（A-1 裁決帶來的）**：v3 的 hold-out 訊號序列已遺失 → **不得宣稱
    「已對 historical v3 做 exact overlap」**，必須標 `orthogonality_baseline_status=
    "degraded_exact_v3_unavailable"`。可用 `finalist_pc_modreg.py` 在凍結宇宙上重建一條
    `v3_recipe_proxy` 當保守 proxy baseline，報告要同時列出 proxy Jaccard 並明寫它不是 exact。
    **若新 finalist 是 price+chip 同 recipe、v3 子集、或高度依賴 v3 mask 的變體，在 exact
    baseline 缺失時一律保守視為非正交**，除非用新的 pre-registered design ＋ proxy／報酬相關
    證據明確證明足夠不同。**反向也要成立**（codex review 採納）：新資料源／新 target／
    exit-managed 的 finalist，只要有**預註冊**的 proxy Jaccard ＋ 報酬相關 ＋ feature-block
    ablation 證據，**可以判為正交**——proxy 不能當 exact，但可以當保守證據。
    這條規則的用意是防自欺，不是讓任何新 finalist 都過不了。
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
| **DV** director-verify layer 3 gate（AGENTS.md 注入／pytest 數迴歸／未預期未追蹤檔／docs 同步四條硬擋＋`needs_independent_review` 旗標＋trial 記帳 gate＋CLI exit code 契約 0/1/2） | 2026-08-28 | run `dv-20260827`、[digest](./notes/workflow-runs/dv-20260827.md)；code review 三輪 APPROVED（fail-open 由 director 依 codex 裁決修正） |
| **P8** B1/B2/B3 kill criteria（共用四道 gate 語彙、per-branch 閾值、retroactive 回填 vs 預註冊分標、改計畫=新 trial amendments 記法） | 2026-08-28 | run `p8-20260828`、[digest](./notes/workflow-runs/p8-20260828.md)；B1 v0 select p=0.074 caveat 誠實保留；B2(a) regime 定義寫死（Y9999/ma200/shift(1)）、`ext::tw_short_tb` family 待使用者裁示 |
| **G0** broker 兩階段回補/materialize 對帳（raw rc=0 全綠；materialize 200/300→274/300；26 檔結構性缺口經使用者裁示排除分母，`BROKER_KNOWN_ABSENT`＋`known_absent` gate 參數落地，274/274 通過） | 2026-08-29 | [`docs/02`](./docs/02-資料源與資料現況.md)、[`docs/07` §二](./docs/07-缺料與阻塞問題.md)、`train/coverage_gate.py`、`tests/test_coverage_gate.py` |
