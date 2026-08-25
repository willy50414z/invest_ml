# 2026-08-25 · codex 外部 review（今日產出 ＋ 未來計畫 ＋ 外循環設計）

- **session**：`cao-invest-ml-review-20260825`（`plan_reviewer` profile on codex，gpt-5.5 xhigh）
- **耗時**：7m38s，只讀檔、未改任何檔案、未跑測試
- **審查範圍**：今天 12 個 commit（`c7e996b`..`903041d`，測試 288→382 綠）、`task.md` 的
  #7–#11 未來計畫、`tools/orchestrator/outer-loop-design.md`
- **落地計畫**：`task.md` 的「軌道 A2」章節（P1–P8）

## director 覆核紀錄

codex 這一輪的每一條，director 都回檔案驗過。結果：**全部成立，其中一條比它報的更嚴重，
一條的排序被改掉。** 沒有需要反駁的條目。

### 加重的一條：A-2 artifact 耐久性

codex 說 `upload_manifest()` 只上傳 `adjudication_manifest.json` + `artifact.json`。
實際查 `invest_ml/adjudicate/provenance.py:281`：

```python
shutil.copy2(src, run_dir / src.name)
```

`copy2` 對**目錄**會丟 `IsADirectoryError`，所以現代的 artifact **目錄**
（policy + scaler.json + holdout_mask.json + artifact.json）**根本不能上傳**，
不是「只上傳部分」。

另一半是 director 查出來的反向事實：invest_lab 的
`artifact_uploader.upload_run_artifacts(run_dir, ...)` 會 `rglob("*")` **遞迴上傳整個目錄**，
**能力是有的**——缺口純粹在 invest_ml 這一側只餵了單一檔案。

配上 `.gitignore:20` 忽略 `artifacts/`、以及上傳本身 fail-open
（`V3_ARTIFACT_UPLOAD`／MinIO creds 未設就靜靜回 `None`），三件事合起來：
**新 finalist 的 bytes 只活在這台機器的未追蹤目錄**。→ `task.md` P1、`docs/07` A-2。

### 改掉排序的一條：terminal teardown

codex 主張 teardown 排第一。director 改排 **P7**。
teardown 是資源洩漏，在外圈 driver 真的開始跑之前**不造成任何正確性損失**；
P1/P2 漏掉的代價是**下一份 alpha 花在無法重現的 verdict 上**，不可逆。先修不可逆的。
（teardown 仍必須早於任何 loop driver 實作。）

### 逐條覆核結果

| codex 指出 | 覆核 | 去處 |
|---|---|---|
| `artifacts/` 被 gitignore、upload 只吃單檔 | ✅ 成立且更嚴重 | P1 / A-2 |
| `book()` 未驗 policy/scaler bytes | ✅ 成立 | P1 |
| 無 mask 仍可 book＝有紀錄的失敗，非預防 | ✅ 成立 | P2（已裁決） |
| `tradability.py:212-218` 融券資格軸 fail-open | ✅ 成立 | P3 / S-2 |
| `supervised.py:188-191` panel 靜默全 False | ✅ 成立 | P3 / N-1 |
| `ledger.py:380-391` readiness 被算成 trial | ✅ 成立 | P4 / L-1 |
| `coverage_table()` 恆 `ok=True` | ✅ 成立 | P5 |
| `enrich_window` 過度保守（丟掉仍有效的 PIT 事件） | ✅ 風險成立 | P5 |
| `repair_v3_provenance.py:244` dry-run 仍跑 migration | ✅ 成立 | P3 小修 |
| docs 狀態衝突（D2b 已完成但 07/README 說待執行） | ✅ 成立（director 的漏） | 已修 |
| `_reject_ephemeral()` 只擋暫存、不限受控 root | ✅ 成立 | nice-to-have，未排程 |

## 兩項裁示

1. **hold-out mask 對新 verdict 是 reproducibility gate，不是政策選項。**
   撤銷原 `task.md` #10 的「另開一輪裁決」。理由（採納 codex 的 §E）：A-1 已經證明只有
   p 值與 manifest 不夠；允許 `signal_sequence_available=False` 仍 book 成功，只是把
   靜默失敗升級成有紀錄的失敗，而保存成本近乎零。歷史 v3 那列維持 `degraded`，不追溯。

2. **`research_director` 過度設計，刻意不排程。**
   `outer-loop-design.md` 的第 1／2／3 步（trial 計數、kill criteria、teardown）拆成
   P4／P8／P7 **排進 G0 之前**；第 4 步不做。現在 G0→T1→T2→T3 路徑明確，需要的是
   **確定性記帳**，不是一個更聰明的 agent 來「感覺方向對不對」。

## 其他採納的判斷

- **T2 的 no-broker fallback 現在不建議動用**：G0 ETA 只剩約兩天，先跑只會製造一批低價值
  trial 去佔 multiple-testing 額度。只有 G0 明顯滑期或 materialize 失敗才啟用。
- **orthogonality 降級規則要雙向**：保守視為非正交的規則不變，但新資料源／新 target／
  exit-managed 的 finalist，只要有**預註冊**的 proxy Jaccard ＋ 報酬相關 ＋ feature-block
  ablation 證據，**可以判為正交**。這條規則是防自欺，不是讓任何新 finalist 都過不了。
- **label horizon 在 T2 內定案**：`10 bars train / 21D adjudicate` 不預設合理，必須與
  `21D-equivalent train / 21D adjudicate` 同列比較；若保留不對齊，理由寫進 artifact 的
  label spec，**embargo 按較長 horizon 設**。
