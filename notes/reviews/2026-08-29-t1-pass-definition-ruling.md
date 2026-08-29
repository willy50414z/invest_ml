# 裁決：「T1 正式通過」的定義（2026-08-29）

- **裁決者**：codex `plan_reviewer`（gpt-5.5 high），session `cao-invest-ml-t1def-20260829`
- **請求者**：director
- **驗證**：director 已逐條回檔案覆核下列引用，全部屬實（見〈引用覆核〉）
- **狀態**：**已裁決，尚未執行；是否採納由使用者決定**（它改變 T2／T3 的前提）

## 問題

T1 的 coverage gate 對五個 daily-continuous 來源要求 `max_missing_bars_in_span == 0`
（`invest_ml/train/coverage_gate.py:16-26`）。`holding` 在現行定義下**永遠不可能達到 0**：
殘留的 42 筆 violation（39 筆 unclassified gap 分佈 18 檔 ＋ 3 檔缺 feather
`1523/1716/1757`）已被 L-2 裁決判定為 open failure，且只能靠 repo 外的 TDCC/FinMind
證據收斂。

急迫性來自機制：`record_readiness_trial()`（`invest_ml/train/t1_smoke.py:719-724`）
第一行是 `if not all_ok: return`，而 T1 的 DoD 明寫「無 ledger entry 不產 artifact」
（`task.md` §8）。所以 holding 不綠 → 不寫 ledger → 不產 artifact → **T2／T3 全部卡死**。

## 裁決：採 A′ —— T1 可 **qualified pass**，但 coverage gate 不得改綠

```
T1 formal readiness = clean_pass OR qualified_pass
```

- **`clean_pass`**：現行 `all(gate.ok)`，全部真綠。
- **`qualified_pass`**：非綠燈，但失敗**完全**被一份事前凍結的 residual 清單解釋。
  `coverage.ok`、`holding.ok`、原始 violation 明細**全部維持 false／原樣列出**。

ledger 必須寫入，但**不得寫 `all_ok=true`**；改為新增欄位：

| 欄位 | 值 |
|---|---|
| `readiness_outcome` | `"qualified_pass"` |
| `all_ok` | `false`（不變） |
| `residual_manifest_id` / `residual_manifest_sha256` | 鎖定該份 residual |
| `residual_report_path` | `runs/holding_cadence_audit/20260829T032957Z/report.json` |
| `affected_symbols` | 21 |
| `residual_violation_count` | 42 |
| `allowed_for` | `["T2_select_only", "T3_single_holdout_verdict"]` |
| `new_residuals_require` | `"HUMAN_REQUIRED"` |

**語義**：這不是把 holding gate 放水成綠，而是承認「T1 的資料 readiness 有一個已裁決、
已量化、不可由 repo 內工程收斂的殘缺；研究可帶著 caveat 往下走」。

## 防濫用（四條硬約束，缺一不可）

1. **鎖 exact digest，不是手寫 symbol list**。基準是
   `runs/holding_cadence_audit/20260829T032957Z/report.json` 的 `classification_counts`／
   `excluded_known_absent`／`ok`／`symbol_count`（`:73-85`）與 violations 明細。
   （director 補充：該 report 已有 `cadence_policy_digest`、`universe_digest` 兩個現成錨點，
   檔案 sha256 = `816200f513ba2fe3…`。）
2. **只適用於 T1／holding／20260829 這一批**。**不得**做成
   `ALLOW_RESIDUAL_GATE_FAILURES` 這類通用旗標。
3. **任何新增／刪除／重新分類 residual 都要新的 HUMAN_REQUIRED 裁決**；自動 code path
   只能比對「是否**完全等於**已裁決集合」。
4. **report 與 ledger 都不准把 `coverage.ok` 或 `all_ok` 改成 true**，只能新增
   `readiness_outcome`。

之所以不會變成通用逃生門：任何後來者要複製這個手法，必須同時滿足「已逐項查因、已裁決、
事前凍結、exact digest match、不可由 repo 內工程收斂、下游顯性繼承」六個條件。

## 傳遞性：T2／T3 **不排除** 這 21 檔

排除會改動 universe，破壞已 booked 的 300 檔 pooled 可比性（director 原本擔心的正是這點，
codex 同意並判為不可接受）。正確做法：

- **T2 A/B**：同宇宙照跑，所有 trial ledger 帶 `t1_readiness_outcome="qualified_pass"`
  與 residual manifest hash。
- **T2 報表**：新增 sensitivity/provenance 欄位 `holding_residual_affected_symbols=21`，
  並標出該 trial 有沒有用 holding feature block。
- **T3 pooled verdict**：不自動排除；artifact/verdict provenance 必須帶同一個 residual hash。
  **只有當** T3 結果主要來自 holding block、或那 21 檔貢獻度偏高時，才需要另做 sensitivity
  rerun 或走 HUMAN_REQUIRED —— **不可在 T1 這輪預先改 universe**。

## 可逆性：residual 是「到期的負債」，不是永久設定

- `docs/07` 的 **L-2 必須保留為未解問題**，不因 qualified pass 而移除。
- residual manifest 必須帶 `review_trigger`：外部 TDCC/FinMind 文件到位／holding
  materialize 或 backfill 改動／`HOLD_WHITELIST_GAPS`／`HOLDING_KNOWN_ABSENT` 改動／
  T3 前最後一次資料重凍。
- **每次 T1 rerun 都要重新比對 residual set**：變少 → 必須縮小 manifest；
  變多或內容不同 → **fail closed 並進 HUMAN_REQUIRED**。
- TrialLedger 保存 manifest hash，讓後續 verdict 永遠追得到當時的 caveat。

## re-litigation 判斷：**不是**，但原方案 A 必須收窄成 A′

T1-HOLD-003 禁止的是「在 coverage gate 層級新增排除表，讓 `1523/1716/1757` 或
unclassified gap 被 coverage **當成通過**」。**這條仍然維持**：`coverage.ok` 不准改綠、
`DAILY_IN_SPAN_MISSING_LIMITS["holding"]` 不准放寬、residual 不准從 denominator 消失。

本輪裁的是另一件事：當 coverage **誠實 fail**、且該 failure 已裁決為 repo 內不可收斂的
open failure 時，T1 workflow 可否用 `qualified_pass` 寫 ledger 並讓 T2/T3 帶 caveat 前進。
**這需要新欄位，不是覆寫舊 gate。**

## 引用覆核（director 逐條回檔案驗證）

| 引用 | 內容 | 覆核 |
|---|---|---|
| `notes/t1-readiness-spec.md:10-15` | daily continuous 判準 `missing_bars_in_span == 0` | ✅ 屬實 |
| `invest_ml/train/coverage_gate.py:16-26` | `DAILY_CONTINUOUS_SOURCES` 含 holding、limit 皆 0 | ✅ 屬實 |
| `invest_ml/train/coverage_gate.py:104-116` | 超過 limit → `ok=False`、`reason="in_span_missing_bars"` | ✅ 屬實 |
| `invest_ml/train/t1_smoke.py:861-867` | `all_ok` = 所有 gate table 的 ok | ✅ 屬實 |
| `invest_ml/train/t1_smoke.py:719-724` | `if not all_ok: return`（codex 寫 715-724，實際 719） | ✅ 實質屬實 |
| `task.md` §8 DoD | 無 ledger entry 不產 artifact | ✅ 屬實 |
| `invest_ml/train/coverage_gate.py:263-297` | `BROKER_KNOWN_ABSENT` 是有證據才排除、"excluded, not silently passed" | ✅ 屬實 |
| `invest_ml/train/holding_cadence.py:66-76` | 只有 `1311`；`1523/1716/1757` **DELIBERATELY NOT** added，且註明 "Do not add without a matching ruling" | ✅ 屬實，且比 codex 描述更明確 |
| `runs/holding_cadence_audit/20260829T032957Z/report.json:73-85` | `classification_counts`／`excluded_known_absent`／`ok=false`／`symbol_count=299` | ✅ 屬實 |
| 兩份既有裁決文件 | L-2 只排除 1311、T1-HOLD-003 的禁令 | ✅ 屬實 |

**director 未發現需要反駁的條目。** 唯一補充：`holding_cadence.py:66-76` 的註解自己就寫了
「除非有對應裁決」的例外門，所以本輪這種裁決正是它預期的路徑，不是繞過它。
