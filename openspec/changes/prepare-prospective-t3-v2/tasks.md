## 1. Baseline 與跨 repo 裁判契約

- [x] 1.1 以程式驗證 Trial 29 ledger 終態、bundle commit `406fb02`、manifest SHA、11-file exact-set、五個 model bytes 與現行文件一致；輸出唯讀 baseline，不 refit、不讀新 outcome。
- [x] 1.2 在 invest_ml 定義 portfolio judge 的 closed request/response schema 與 consumer contract tests，鎖定 offered-score payload、portfolio policy、null、raw metrics、statistic、judge version/commit與 `diagnostic_only`／`fdr_eligible` 語義。
- [x] 1.3 驗證姊妹 repo 已由獨立 OpenSpec change 提供合格 portfolio-aware pure judge、portfolio null、family reservation 與 booking schema；若不存在或 contract test不符，自動寫 `invest_lab_portfolio_judge_unavailable` blocker並停止，禁止fallback到現有 pooled API。
- [x] 1.4 建立單一 coordinator/advisory-lock契約；允許composite policy、producer、schema tests與storage preflight在不同worktree並行，但seal、reservation與state ledger只准一個writer。

## 2. Trial 29 composite candidate artifact

- [x] 2.1 先寫mutation-sensitive tests，逐一鎖定五模型exact bytes/order、16-feature order、ensemble arithmetic mean、numeric threshold、native-NaN missing policy、frozen eligibility set、universe rule與portfolio policy；任一漂移須在scoring前失敗。
- [x] 2.2 實作read-only bundle loader與deterministic composite policy，建立單一transitive hash root並反向綁Trial29 commit/manifest；不得修改原bundle、使用pickle、refit或重算q99。
- [x] 2.3 建立pre-holdout candidate artifact schema，納入feature/source/universe/producer/judge/window/family contracts與逐檔hash；測試undeclared、missing、duplicate、symlink、path escape與hash mismatch全部fail closed。

## 3. Outcome-free offered-score producer

- [x] 3.1 先寫import/AST與behavioral guards，禁止production producer import/call `make_labels`、使用`exit_offset`、realised return、portfolio result或任何outcome/績效欄位；注入future data不得改變較早decision payload。
- [x] 3.2 實作PIT panel scoring：固定11 price＋5 financial欄序、五模型mean、frozen threshold、decision→next tradeable bar時鐘與canonical offered-score rows；不得先篩filled trades。
- [x] 3.3 實作future membership consumer：依year-1 `mid_small` liquidity rule導出membership後與frozen 861-symbol set相交；新標的、large/next-rank補位、按coverage換成員一律拒絕或具名排除。
- [x] 3.4 實作canonical payload與exact-set validator，綁candidate/source/universe/calendar/producer hashes；相同input重放須byte-identical，NaN/nonfinite score、duplicate key、missing decision/execution bar須fail closed。

## 4. Burned parity gate

- [x] 4.1 事前建立繁中 parity charter，明載2022–2023僅作工程oracle、不計新trial、不提供confirmation、只允許現行政策一條路徑；在任何parity replay前建立clean checkpoint。
- [x] 4.2 從Trial29 frozen models與既有burned inputs重放一次legacy path，保存canonical offered-score、212-trade ledger、daily equity、raw metrics與逐檔hash；不得fit、比較variant或更新threshold。
- [x] 4.3 以invest_lab portfolio judge重放同一payload，要求trade count、每筆symbol/entry/exit/notional、equity bytes與四個raw metrics完全相同；相同才append `parity_passed`。
- [x] 4.4 任一parity差異自動append terminal `candidate_identity_mismatch`、更新唯一阻塞文件並停止；禁止調fee、tie-break、terminal policy、threshold、window或producer追平。

## 5. A-2 storage 與 registry preflight

- [x] 5.1 新增只含MinIO client的`storage` optional extra與dependency-boundary tests；不得安裝`invest-lab[langgraph]`或把langgraph/httpx加入research runtime。
- [x] 5.2 實作credential-redacted preflight，分別驗9090、9091、lazy import、env存在性、bucket access與disposable put/stat/read-back SHA/cleanup；測試listener 200但client/env缺失仍NO-GO。
- [x] 5.3 加固artifact upload：拒絕symlink與undeclared files，逐檔remote exact-set/size/read-back hash attestation；只收到uploader回傳dict不得判GO。
- [x] 5.4 驗證registry連線、stable family lineage prior exact-set、無NULL/conflicting prior與reservation能力；輸出不含DB URL/credential的machine-readable preflight。
- [x] 5.5 只有5.1～5.4全過才上傳candidate artifact並remote read-back；將bucket/prefix/object hashes綁回local seal staging。任一失敗寫blocker，不得family reservation或cutover。

## 6. Family reservation 與 prospective cutover seal

- [x] 6.1 先寫append-only state與reservation tests，鎖定合法準備轉移、唯一lineage/serial、idempotent exact-match reconciliation、duplicate writer與跳級拒絕。
- [x] 6.2 以registry transaction預約Trial29 `prospective-t3-v2/v1` stable family serial，保存prior denominator exact-set；實際日期、事故或重跑不得建立新family。
- [x] 6.3 實作calendar-only window derivation：從burned screen機械算出具有完整20-bar follow-up的正式TWSE session數N，start boundary為reservation committed UTC date次日加一calendar month，start取其後第一session，end為第N session，另要求20-session tail。
- [ ] 6.4 產生唯一cutover seal，綁candidate/remote storage/judge/producer/calendar/family reservation/code commits與window rule；commit並remote read-back後append `sealed -> waiting_for_future_holdout`。
- [x] 6.5 測試cutover只能推導一次；calendar尚未公布時保留rule/N而非猜end，decision window或tail未滿時永遠不得進outcome access。

## 7. 未來 execution fail-closed 契約

- [x] 7.1 建立未來獨立execution change的machine handoff schema，固定`ready -> outcome_access_started -> adjudicated_unbooked -> booked_pass|booked_fail`、一次judge、B=10,000、sealed seed、one-sided portfolio net-total-return statistic與四個basic gates。
- [x] 7.2 加入tests證明economic success與formal FDR分欄、所有pass/fail都占用reservation；zero signal、source/PIT缺口、family conflict與outcome access後例外不得換窗/seed/model或自動重跑。
- [x] 7.3 加入hash-identical I/O reconciliation tests：已落盤payload只可重試相同bytes的upload/booking，不得重新執行judge或產生第二個p-value。
- [x] 7.4 driver在本change必須硬停於`waiting_for_future_holdout`；任何正式execution CLI/flag都拒絕並指向未來change。

## 8. 驗收、稽核與文件

- [ ] 8.1 重跑invest_ml全套pytest、跨repojudge contract suite、producer outcome-blind boundary、parity、storage/registry fake integration、OpenSpec strict validation、run-index consistency與git diff review。
- [ ] 8.2 更新`docs/01`、`docs/02`、`docs/03`、`docs/04`、`docs/05`、`docs/06`、`task.md`與`notes/t3-v2/`；未解外部dependency/A-2/cutover狀態只在`docs/07`與`docs/README.md` TODO維護，已解項目直接移除。
- [x] 8.3 重新發布T3 legacy holdout audit inventory，確認本change沒有把H-1、legacy trials/reports/artifacts/registry改成clean；notes/code windows不得留下unclassified candidate。
- [ ] 8.4 驗證所有新增/修改text為UTF-8無BOM並保留既有line endings，確認repo與candidate seal clean committed、remote exact-set可讀回，最後狀態只能是具名blocker或`waiting_for_future_holdout`，不得宣稱已完成正式T3-v2 verdict。
