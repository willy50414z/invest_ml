# 正式全宇宙 T1 能不能開始？——裁決（2026-08-30，codex plan_reviewer）

問題檔：`runs/_director/q1-t1-full.md`（gitignored）。
session：`cao-invest-ml-director-20260830b`（codex，gpt-5.6 high）。
director 已逐條回檔案覆核，採納與否見下。

## 結論

**不可以直接跑正式 T1；必須先寫 driver。**
最關鍵理由：唯一入口 `invest_ml/train/t1_smoke.py` 無條件把宇宙縮成 15 檔，
且沒有接 broker hard gate 與 `enrich_window` validator——**不存在一條合法的 300 檔指令**。

## director 覆核（採納／修正）

**採納，且已獨立驗證**：

- `t1_smoke.py:67` `SUBSET_SIZE = 15`；`:809` `run_t1_smoke()` 無條件呼叫
  `select_deterministic_subset()`；`:941` `main()` 不解析任何 CLI 參數。
  `UNIVERSE_DYNAMIC_N`／`UNIVERSE_FILE` 覆寫在 `:794-800` 被主動拒絕。
  → **不是參數化問題，是入口不存在。**
- `coverage_gate.evaluate_broker_hard_gate`（`coverage_gate.py:351`）**沒有任何產品呼叫者**：
  全 repo 只有 `coverage_gate.py:110`／`holding_cadence.py:248` 的 docstring 提及，
  以及 `tests/test_coverage_gate.py` 六處測試。P5 spec §二 的 274/274 hard gate
  **今天是有測試、沒接線的**。
- `feature/enrich.py:237` `validate_enrich_window` 同樣只活在 `tests/test_enrich.py`。
- enrich warm-up 下限：`enrich.py:132` `PIT_WARMUP_FLOOR_DAYS = {financials: 500, dividends: 400}`。
  實算 `2015-01-01 − 2013-08-19 = 500` 天 —— codex 給的 `lo=2013-08-19` **剛好踩線通過**
  （validator 是 `actual < floor` 才 violation，`enrich.py:277`），不是 off-by-one。
  現行 `PANEL_START=2014-06-01` 到 train start 只有 214 天，接上 validator 會被擋下。

**採納但改順序／範圍**：

- codex 建議 driver 直接跑到底並寫 ledger。**director 改成兩段**：
  inner-graph run 只負責**寫 driver＋測試**，正式全宇宙執行由 director 事後親自跑。
  理由：readiness ledger entry 是一次性記帳動作，且 codex 自己指出
  「report 先寫、ledger 後 append，crash 會留 orphan report」（`t1_smoke.py:934`／`:744`／
  `ledger.py:404`）。**寫入順序的髒狀態風險存在時，執行權留在 director 手上。**

**未採信（待正式 run 自證）**：

- codex 宣稱它唯讀重算了 live holding audit，結果仍是 42 筆／21 檔、
  `residual_gate.ok=true`、`reason=exact_match`，且 lending/broker 變動不影響 holding audit 輸入。
  **這條 director 沒有獨立重算**（全宇宙 cadence audit 成本高）。
  它不影響「要不要寫 driver」的決定，而正式 run 本來就會重新評估；
  若 exact-set match 不成立，依 spec §四 `readiness_outcome=null`、不寫 ledger，
  那才是需要停下來的時點。

## 正式 driver 的邊界值（已回檔案確認）

- `TRAIN_RANGE = ("2015-01-01", "2020-12-31")`、`SELECT_RANGE = ("2021-02-01", "2021-12-31")`
  （`t1_smoke.py:59-60`），segment end-exclusive = `2022-01-01`。
- `READINESS_WINDOW = ("2014-06-01", "2022-01-01")`：panel／manifest／coverage／
  lending audit／holding manifest 的比對基準，**必須與既有凍結 artifact 一致**。
- `ENRICH_WINDOW = ("2013-08-19", "2022-01-01")`：PIT warm-up 載入窗，
  `enrich_panel()` 的 load-then-clip 機制不變。兩個 window **不可混用**。

## 預期結果

`coverage.ok`／`all_ok` 預期 `false`（holding residual 仍 fail-closed，L-2 已裁決不放寬），
因此通行結果只能是 `qualified_pass`——條件是 coverage 是唯一失敗表、violation source
恰為 `{"holding"}`、且 live audit 與 `t1-holding-residual-20260829-v1` exact-set match。
其他任一 gate 新增失敗 → `readiness_outcome=null`、不寫 readiness ledger。
