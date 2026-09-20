## 1. 凍結邊界與契約測試

- [x] 1.1 `[primary]` 盤點並記錄 MVP event ledger、Trial 28 `started`／fit／score／outcome marker、parent preregistration/config、full T1 evidence 與 active pointer 的 bytes/SHA；確認 current count=27、Trial 28 不存在且舊 evidence 未漂移。新增依賴反事實、集合守恆與 amendment 邊界的失敗先行測試。範圍：`notes/mvp-runs/`、`evidence/`、`tests/test_trial28_financial_eligibility.py`；驗證：`pytest -q tests/test_trial28_financial_eligibility.py`。

## 2. Dependency 與 Eligibility Producer

- [x] 2.1 `[delegate:deepseek]` 實作 Trial-28-specific dependency report、`financial_source_eligible_symbols/v1` canonical artifact、outcome-blind structural-zero producer、annual membership intersection、set-SHA consumer guard與 deterministic replay validator；partial financial NaN 保留，禁止補位、分段/seed 重算及 large fallback。設計：Decisions 1–2、6；規格：實際依賴、資格集合、artifact 完整綁定。範圍：`invest_ml/train/trial28_financial_eligibility.py`、`tests/test_trial28_financial_eligibility.py`；驗證：`pytest -q tests/test_trial28_financial_eligibility.py`。

## 3. DB／Feather 財報對帳

- [x] 3.1 `[delegate:deepseek]` 實作 read-only repeatable-read DB snapshot audit與 DB/feather canonical projection reconciliation，驗 natural key、公告日、研究窗、四比率 finite/null與 projection SHA；衝突 period 不得算 coverage，影響 retained identity 時 NO-GO。設計：Decision 3；規格：現有 DB 財報雙表 reconciliation。範圍：`invest_ml/train/trial28_financial_eligibility.py`、`tests/test_trial28_financial_eligibility.py`；驗證：`pytest -q tests/test_trial28_financial_eligibility.py -k 'db or reconcile or projection'`。

## 4. Dividend 三態與 TEJ Gap Bundle

- [x] 4.1 `[delegate:deepseek]` 實作 dividend `positive_events`／`attested_zero_events`／`missing_source_identity` 三態，以及 licensed TEJ CSV parser/validator、immutable gap-only manifest、隔離 staging與 before/after reconciliation；UTF-8 BOM、欄名空白與日期須正規化，duplicate/revision/window/set conflict fail closed，禁止 silent dedupe/upsert。設計：Decisions 3–4；規格：TEJ CSV、Dividend。範圍：`invest_ml/train/trial28_financial_eligibility.py`、`tests/test_trial28_financial_eligibility.py`；驗證：`pytest -q tests/test_trial28_financial_eligibility.py -k 'dividend or tej or staging'`。
- [x] 4.2 `[primary]` 驗證 `/data/tmp/TEJ_合併財務報表_單季.csv` 僅作 795 欄／6 列 parser/schema fixture，2026 Q1–Q2 不得解除歷史 coverage；以 DB/raw manifests 分類實際 dividend identities。若仍無法區分 zero event 與缺料，寫單一 blocker並交 consultant。驗證：fixture 測試加實際 outcome-blind audit，不 materialize DB。

## 5. Readiness、Amendment 與獨立 Handoff

- [x] 5.1 `[delegate:deepseek]` 實作 Trial-28-specific readiness audit、單一 NO-GO blocker與 started-before-fit amendment/handoff guard；輸出 `target_population="TEJ source-covered mid_small"`、`full_t1_status="no_go_unchanged"`，NO-GO 不得寫 amendment/handoff。設計：Decisions 5–6；規格：Preregistration、報告誠實標示。範圍：`invest_ml/train/trial28_financial_eligibility.py`、`invest_ml/train/financial_workflow.py`、`tests/test_trial28_financial_eligibility.py`、`tests/test_financial_workflow.py`；驗證：`.venv/bin/python -m pytest -q tests/test_trial28_financial_eligibility.py tests/test_financial_workflow.py`。
- [x] 5.2 `[primary]` 對既存未提交的 `invest_ml/train/t1_v2_source_closure.py` 與測試做最小整合，使 full T1 canonical handoff與 Trial-28-specific handoff使用不同 schema/path且無法互相冒充；full T1/T3 inventory、blocker與 NO-GO bytes保持不變。驗證：`.venv/bin/python -m pytest -q tests/test_t1_v2_source_closure.py tests/test_trial28_financial_eligibility.py`。

## 6. Outcome-blind Dry-run 與 Handoff Evidence

- [x] 6.1 `[primary]` 在不讀 outcome、不 fit、不 append ledger、不修改 DB/feather/active pointer的前提下，以現有 DB/feather執行 dependency、DB reconciliation、eligibility及 dividend audit；產生 machine-readable evidence與繁體中文結果，列出實際 retained/excluded sets、segment counts、DB 是否足夠、未解 blocker與下一個合法動作，並驗 full T1 evidence SHA 未變。
- [x] 6.2 `[primary]` 只有 6.1 audit GO 時才修訂 parent preregistration/machine config並產生獨立 handoff；在 ledger lock 內重驗 count=27、無 started/fit/score/outcome、所有 SHA 相符。若 NO-GO，發布單一 blocking artifact並停止，不建立 amendment、不啟動 Trial 28、不詢問改 gate。

## 7. 整合驗證與文件同步

- [x] 7.1 `[delegate:test]` 補齊 outcome-blind import/call boundary、來源 mutation、artifact replay、同 set 跨 segment/seed、partial NaN、structural zero、TEJ 2026 rejection、started 後 amendment fail-closed、handoff schema isolation等整合測試；驗證：`pytest -q tests/test_trial28_financial_eligibility.py tests/test_financial_audit.py tests/test_financial_workflow.py tests/test_financial_screen.py tests/test_t1_v2_source_closure.py tests/test_run_index.py`。
- [x] 7.2 `[primary]` 同步 `task.md`、`docs/01`、`docs/02`、`docs/04`、`docs/05`、`docs/06`、`docs/07`、`docs/README.md` 與對應 `notes/**/results.md`；已解問題直接移除，未解問題只以 docs/07與 README TODO為權威。最後執行完整 pytest、OpenSpec strict validation、run-index consistency、UTF-8/行尾及 git diff review，確認無 DB 非預期異動、ledger append、model fit、outcome access、新 feature/gate、large fallback或正式 adjudication。
