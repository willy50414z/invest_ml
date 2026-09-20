## Context

Trial 29 已凍結的五模型ensemble在burned 2022–2023 screen通過四個基礎條件：勝率48.58%、期望值+1.3868%、累積淨報酬+29.17%、最大回撤11.87%。原T3-v2 preparation以judge v1執行唯一一次engineering parity後，交易事件完全一致，但因浮點運算順序不同而未達byte-exact，已在commit `e034b22`以terminal `candidate_identity_mismatch`結案。

該terminal結果不能重開、刪除或改用容差。探索已定位差異來自裁判實作的運算順序，不是模型、資料、features、threshold或交易政策。因此合法路徑是：先由`invest_lab`新增不修改v1的byte-stable judge v2，再建立新的successor candidate identity；模型bytes保持不變且trial count仍為29。

## Goals / Non-Goals

**Goals:**

- 以全新namespace封存Trial 29 successor-v2，反向綁定原bundle與舊terminal evidence。
- 驗證invest_lab judge v2 landed commit、schema、arithmetic contract與v1 immutability。
- 使用既有burned offered payload與legacy oracle執行一次byte-exact engineering parity。
- parity通過後，自動完成storage／registry preflight、remote durability、唯一family reservation與prospective cutover seal。
- 本change最多停在`waiting_for_future_holdout`，不讀未來outcome。

**Non-Goals:**

- 不重新fit、不增加資料/features、不改threshold、universe、portfolio policy或試模計數。
- 不把v1 terminal結果改成pass，也不刪除舊evidence/OpenSpec。
- 不使用epsilon、rounding、Decimal或人工具結讓parity通過。
- 不在2024–2026 legacy window或任何現有資料上尋找新績效。
- 不在本change執行正式p-value、FDR booking或promotion。

## Decisions

### 1. Successor是candidate/evidence v2，不是Trial 30

successor seal必須逐檔驗證原Trial 29 commit `406fb02`、manifest、五模型、16 features、threshold、missing policy、eligibility、membership與portfolio policy。新root hash只新增predecessor terminal hashes、judge v2 identity、producer commit與namespace；任何ML可執行bytes不同都fail closed。

它不追加financial screen ledger事件、不增加trial count，也不重新生成q99。替代方案「重跑訓練取得新模型」會不必要地引入新自由度，因此拒絕。

### 2. 舊terminal evidence是successor的必要前序，不是可覆寫輸入

successor candidate保存下列backlinks：原candidate SHA、v1 parity result SHA、terminal blocker SHA與commit `e034b22`。validator要求舊namespace exact-set與hash保持不變；successor全部寫入`evidence/t3-v2-successor/`。

### 3. Judge v2 dependency必須先clean landed

preflight只接受`adjudicate_external_portfolio_v2`、v2 request/response schema、byte-order contract tests、v1 immutability tests與reservation/booking version isolation全部通過的clean invest_lab commit。缺一即寫`invest_lab_byte_stable_judge_v2_unavailable` blocker；禁止本repo重寫judge或fallback v1。

### 4. Successor parity重用已提交golden oracle，不再比較variants

legacy oracle來源固定為`evidence/t3-v2/trial29-burned-parity/`中的offered scores、legacy trades、legacy equity與result raw metrics，先驗證原hash與terminal backlink。market/source/universe仍依凍結manifest重建並驗hash，然後只執行一次judge v2 diagnostic replay。

pass條件仍是trade count 212、trade ledger bytes、daily equity bytes與四個raw metrics bytes完全相同。不得因已知差異設定tolerance；若仍不同，新successor寫自己的terminal blocker並停止。

### 5. Statistical family不因engineering version重設

successor candidate version可標為`v2`，但另有不可變`base_research_lineage = trial29::prospective-t3-v2`。reservation preflight必須查v1與v2 alias的exact-set：若任何serial已存在，僅能hash-identical reconciliation或fail closed；不得因judge major version建立新denominator。

### 6. Parity通過後沿用原prospective preparation順序

順序固定：judge v2 ready → successor parity pass → MinIO/registry preflight → candidate remote read-back → unique family reservation → calendar-only cutover seal → `waiting_for_future_holdout`。每一步由單一coordinator append-only記錄；任何blocker都停止後續副作用。

window rule沿用原設計：reservation UTC date次日加一calendar month後的第一個TWSE session為start；decision session數等於burned screen中具有完整20-bar follow-up的session數；end後再等20 sessions。日期不依訊號量或結果改變。

### 7. 本change不存取prospective outcome

production producer、preflight與seal只能讀PIT inputs與calendar。任何future execution flag都拒絕並指向未來獨立change。Burned parity是唯一允許的outcome工程oracle，且不計trial或confirmation。

## Risks / Trade-offs

- [judge v2仍未byte-exact] → 直接terminal停止；不做第二個arithmetic variant、不調容差。
- [舊golden evidence被改動] → successor validator在任何judge執行前驗exact-set、逐檔hash、result/blocker backlink與commit。
- [工程版本被誤用來重設FDR family] → reservation schema分開保存candidate version與base research lineage，跨alias查重。
- [MinIO/env/registry仍未ready] → parity通過後才跑真實I/O preflight；失敗只寫credential-redacted blocker，不預約family。
- [文件或測試更新使legacy audit stale] → 收尾時重凍inventory，要求`unclassified_count=0`且H-1既有不可驗證四面不得轉clean。
- [等待future window時間長] → 這是clean confirmation必要成本，不以既有2024–2026資料代替。

## Migration Plan

1. 等invest_lab judge v2 change完成、完整測試並commit。
2. 在clean checkpoint建立successor schema、dependency pin與舊terminal immutability tests。
3. 建立successor candidate artifact，不fit、不追加trial ledger。
4. 執行唯一一次burned parity；fail即結案，pass才繼續。
5. 執行storage／registry真實preflight與remote exact-set attestation。
6. 預約同一base family的唯一serial，產生cutover seal並停在`waiting_for_future_holdout`。
7. 未來window與tail完整後另立execution change。

v2 family reservation或cutover一旦committed不得rollback；cutover前未發布staging可安全清除。舊v1 evidence永不刪除。

## Open Questions

無。資料、features、模型與threshold全部沿用；本change只處理版本化的可重現性與prospective seal。

## Closure Note（2026-09-20）

本 change 的 identity 已永久終止為 `parity_execution_ambiguous`，不得再執行 parity、storage、reservation
或 cutover。後續由獨立 identity 的
[`run-trial29-successor-parity-attempt-2`](../2026-09-20-run-trial29-successor-parity-attempt-2/design.md)
完成 byte-exact engineering parity，再由
[`prepare-prospective-t3-v2`](../2026-09-20-prepare-prospective-t3-v2/design.md)
承接 remote durability、family reservation 與 cutover seal。兩個後繼 namespace 的成果不得回填成本 change
曾執行其未完成 tasks；本 change 以 `terminal-superseded incomplete archive` 保存歷史。
