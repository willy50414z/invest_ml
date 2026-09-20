## 1. 前序terminal與judge v2 dependency

- [x] 1.1 以程式驗證Trial29 bundle commit `406fb02`、trial count 29、原candidate SHA、v1 result SHA、terminal blocker SHA與commit `e034b22` exact-set；任一漂移在新artifact前fail closed。
- [x] 1.2 定義judge v2 closed consumer contract，鎖定API/schema/policy/arithmetic/null/runtime identity、diagnostic/FDR語義與base research lineage；保留v1 constants只供歷史驗證。
- [x] 1.3 驗證`invest_lab/add-byte-stable-portfolio-judge-v2`已完整landed、targeted/full tests通過且worktree clean；pin exact commit，缺任一能力自動發布`invest_lab_byte_stable_judge_v2_unavailable`並停止。
- [x] 1.4 建立successor單一coordinator lock與append-only state，禁止多worktree同時執行parity、reservation或seal。

## 2. Successor candidate identity

- [x] 2.1 先寫mutation-sensitive tests，鎖定五模型bytes/order、16-feature order、threshold、native-NaN、eligibility/membership與portfolio policy完全沿用，且`counts_as_trial=false`、`refit_performed=false`。
- [x] 2.2 實作successor bundle loader與candidate schema，root hash新增predecessor terminal hashes、judge v2 commit/schema與producer identity，但不得修改或複製成不同ML executable bytes。
- [x] 2.3 實作`evidence/t3-v2-successor/`exact-set/no-clobber publisher，拒絕symlink、path escape、missing、undeclared、duplicate與任何寫入舊v1 namespace的操作。
- [x] 2.4 定義`base_research_lineage=trial29::prospective-t3-v2`與candidate version分離契約，測試v1/v2 alias不得重設FDR denominator或另發serial。

## 3. 唯一一次successor burned parity

- [x] 3.1 事前建立繁中successor parity charter與clean checkpoint，明載只允許judge v2單一路徑、byte-exact、零tolerance、不計trial/confirmation且失敗即terminal。
- [x] 3.2 實作golden loader，驗證commit `e034b22`中的offered scores、legacy trades/equity、raw metrics、v1 result/blocker逐檔hash；不得重跑fit、q99或替代legacy oracle。
- [ ] 3.3 以相同frozen source/universe/calendar重建market payload，只呼叫commit-pinned judge v2 diagnostic path一次；保存canonical request、trade/equity/metrics與逐檔hash。
- [ ] 3.4 嚴格比較212 trades、每筆交易欄位、daily equity與四個raw metrics bytes；全部相同才append唯一`parity_passed`，任一不同自動append successor `candidate_identity_mismatch`並停止。
- [x] 3.5 驗證相同candidate已有pass/terminal時只作hash reconciliation、不得再次呼叫judge或建立新identity。

> 2026-09-20 執行註記：本 attempt 在 `parity_started` 後、judge 呼叫前因 offered columns order
> mismatch 失敗；沒有 durable call counter 可證明可安全重放，已依預註冊追加 terminal
> `parity_execution_ambiguous`。3.3／3.4 與其後 4～6 節不得在本 identity 繼續，也不得以後繼成果
> 追溯勾選。獨立後繼
> [`run-trial29-successor-parity-attempt-2`](../2026-09-20-run-trial29-successor-parity-attempt-2/tasks.md)
> 與 [`prepare-prospective-t3-v2`](../2026-09-20-prepare-prospective-t3-v2/tasks.md)
> 已分別完成 parity 與 prospective preparation；本 change 保留 18 個 `[ ]` 並以
> `terminal-superseded incomplete archive` 結案。

## 4. Parity通過後的storage與registry preflight

- [ ] 4.1 新增只含MinIO client的`storage` optional extra與dependency-boundary tests，不安裝`invest-lab[langgraph]`或污染research runtime。
- [ ] 4.2 實作credential-redacted真實preflight，分別驗9090、9091、lazy import、env存在性、bucket access與disposable put/stat/read-back SHA/cleanup；任一失敗NO-GO。
- [ ] 4.3 加固candidate upload，拒絕symlink/undeclared files並逐檔驗remote exact-set、size與downloaded SHA；只信uploader回傳dict不得判GO。
- [ ] 4.4 驗證registry連線、base lineage跨alias prior exact-set、無NULL/conflicting prior與reservation能力，evidence不得包含credential或完整DB URL。
- [ ] 4.5 只有4.1～4.4全過才上傳successor candidate並remote read-back；失敗寫具名blocker且不得reservation/cutover。

## 5. 唯一family reservation與prospective cutover

- [ ] 5.1 實作append-only準備狀態與reservation tests，鎖定合法轉移、single writer、idempotent exact-match reconciliation、跳級與duplicate serial拒絕。
- [ ] 5.2 以registry transaction對`trial29::prospective-t3-v2`預約唯一serial，保存candidate version、judge v2 identity與prior denominator exact-set；v1 alias存在即reconcile或fail closed。
- [ ] 5.3 從burned calendar機械計算具有完整20-bar follow-up的decision-session count N，並固定reservation UTC date次日加一calendar month後第一TWSE session為start boundary。
- [ ] 5.4 產生唯一cutover seal，綁candidate、predecessor terminal、remote storage、judge/producer commits、calendar、family reservation與window rule；remote read-back後append`sealed -> waiting_for_future_holdout`。
- [ ] 5.5 測試calendar未完整時只保存rule/N、不猜end；decision window或20-session tail未滿時不得outcome access、judge或booking。

## 6. 未來execution fail-closed handoff

- [ ] 6.1 建立未來獨立execution change的machine handoff，固定一次judge、B=10,000、sealed seed、one-sided net-total-return statistic、四個basic gates與`ready -> outcome_access_started -> adjudicated_unbooked -> booked_pass|booked_fail`。
- [ ] 6.2 測試economic success與formal FDR分欄、所有pass/fail都占用同一reservation；zero signal、source/PIT缺口、family conflict與outcome access後例外不得換窗/seed/model或重跑。
- [ ] 6.3 加入hash-identical upload/booking reconciliation；已落盤payload只可重試相同bytes，不得重新執行judge或產生第二個p-value。
- [ ] 6.4 本change driver硬停於`waiting_for_future_holdout`，任何正式execution flag皆拒絕並指向未來change。

## 7. 驗收、稽核與文件

- [ ] 7.1 跑invest_ml完整pytest、invest_lab v1/v2 contract suite、successor outcome-blind boundary、parity、storage/registry fake integration、run-index consistency與OpenSpec strict validation。
- [x] 7.2 更新`docs/01`～`docs/07`、`docs/README.md`、`task.md`與`notes/t3-v2-successor/`；唯一未解blocker只在`docs/07`與README TODO維護，已解項目移除。
- [x] 7.3 重新發布legacy T3 holdout audit inventory，要求`unclassified_count=0`，並確認H-1的legacy trials/reports/artifacts/registry未被改成clean。
- [ ] 7.4 驗證所有text為UTF-8無BOM、兩repo worktree與candidate seal clean committed、remote exact-set可讀回；最終只能是具名blocker或`waiting_for_future_holdout`，不得宣稱正式T3-v2 verdict。

> 驗收註記：invest_ml 完整 suite `1439 passed`；invest_lab portfolio v1/v2＋ledger contract
> `31 passed, 1 skipped`；successor focused `22 passed`；OpenSpec strict validation 通過。7.1 的
> storage/registry integration 與 7.4 的 remote exact-set 因 terminal stop 未執行，因此兩項不冒充完成。
