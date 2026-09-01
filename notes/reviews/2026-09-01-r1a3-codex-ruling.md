# R1a-3 裁決紀錄（codex plan_reviewer，2026-09-01）

**問題**：審計三面 `unverifiable`（`trials` / `reports` / `registry`）該用什麼順序收口、各自怎麼做。
**請求檔**：scratchpad `q-r1a3.md`（未進版控）。**session**：`cao-invest-ml-director-20260901`。
**director 已逐條回檔案驗證**：codex 引用的 `file:line` **全部屬實**，以下逐節記錄結論與我的加重／保留。

---

## A. 順序 → **reports → trials → registry**（採納）

判準不是「哪面比較不重要」——**三面對 T3 的阻擋力相同**——而是**可逆性、相依性、避免白做**：

- `reports` 的 15 筆有 13 筆是低風險誤報，用最小可逆改動就能驗證候選生成與人工具結介面。
- `trials` 回填依賴 committed evidence 格式定案，先做會重做；而且會碰帳本核心。
- `registry` 實作端**無權自行取證**，但**人工匯出請求應第一天同步送出**，以免最後空等。

## B1／B2. `reports` face → **修啟發式 ＋ 接上人工具結表，兩者兼做**（採納）

只修啟發式擋不住二進位檔與兩份缺窗 log；只加人工表會把 `window: 1` 這種可機械排除的噪音
永久推給人工、台帳膨脹。分工是：**機械層排除「可證非時間欄位」並產出有限候選集，
剩餘語義候選／二進位資產／追溯證據逐筆人工具結**。

**B2 是這輪最關鍵的一條**——它劃出「安全排除」與「把查不到的折成 clean」之間那條線：

> **型別或 schema 能反證時間語義才排除；僅僅解析失敗不得排除。**

具體判準（可機器驗證）：

| 現況 | 應改成 |
|---|---|
| `window` 一律當 range key（`holdout_audit.py:430`） | 只有值為兩個合法 ISO 日期、或字串內含兩個 ISO token 才算；數值 scalar／純數值 list 在已知 feature schema 下是**結構性非候選** |
| 任何 `*_start` 都建 sibling group，缺 `_end` 即 malformed（`:465`、`:500`） | 只有值本身是合法／疑似日期，或該 path 在封閉 schema 中被宣告為 temporal，缺 sibling 才算 unverifiable |
| `coverage_status_at_select_start` 被判缺 sibling | 只有**完整 path 被 producer schema 宣告為狀態 enum、且值落在封閉 enum**（`available`／`mixed`／`source_not_started`）才可機械排除。**陌生字串不得因「解析不像日期」自動 clean** |
| `UnicodeDecodeError` → `report_unreadable` → unverifiable（`:1047`） | 產生 `binary_asset` 候選，只有 hash-bound 人工具結或可信 sidecar 可判 clean。一般 I/O error、未知格式、malformed date-like value **繼續 unverifiable** |

必測反例（director 認為這幾條就是驗收的骨架）：
`window: 5` 非候選，但 `window: ["2024-04-01","2024-12-31"]` **必被掃到**；
status enum 無 sibling 非候選，但 `evaluation_start: "2024-04-01"` 缺 end **必 unverifiable**；
binary 無分類、hash 漂移**皆必 unverifiable**。

## B3. 兩份缺窗 log → **不改原 log，建 hash-bound 追溯 attestation，標 audit-grade + `retroactive=true`**（採納）

- `runs/rev_surprise_v0/holdout_accel_k100.log:1` → 可由 `revenue_signal.py:44` 的
  `HOLDOUT = ("2022-07-01", "2023-12-31")` ＋ `b3-revenue-surprise/results.md:76,117` 還原。
- `runs/short_pc_v0_select.log:2,4` → 可由 `b2_short_side_v0.py:58` 的
  `HOLDOUT_RANGE = ("2022-02-01","2023-12-31")` ＋ results.md 佐證它是 **select dry**，不是 2024+ look。

**只有原 log hash、variant/metrics、producer commit 與至少一份 committed 佐證能機械對上時**，
才可就「未碰 `2024-04-01`+」判 clean；任一 identity 對不上，維持 unverifiable。
這是**窄義的非重疊證明**，不等於能 bit-identical replay，也**不得抹去它曾碰舊 hold-out 的歷史**。
codex 對這節自評 **medium**（唯一不是 high 的一節）。

## B4. `runs/` gitignored → **必須處理，但不把整棵進版控**（採納）

建 committed evidence root：全量 in-scope `runs/**` inventory、每檔 sha256/media type、
所有時間候選的 normalized extraction、trial row export、人工具結與 binary sidecar。
小型 log/JSON 直接複製；`policy.zip` **只記 hash／role／sidecar，不提交 bytes**。
export **必由全量 inventory 生成並做 exact-set 對帳**，不能只挑「看起來相關」的檔案。
目標：**clean clone 只靠 committed evidence 就能重驗**。（`.gitignore:43` 整棵忽略。）

## C1／C2／C3. `trials`（P16）

- **可以追溯還原，但不能偷偷寫成原始 ledger 事實**：逐列 hash-bound attestation，
  並**拆開「reserved range」與「實際 access」**——現行 `holdout_range` 語義是「為 select 隔離而保留」，
  audit 卻當成「實際使用區間」，直接回填會混淆「保留但沒看」與「真的看過」。
  建議 schema：`reserved_holdout_range` ＋ `holdout_access={status, range, evidence_grade, evidence_refs}`，
  status 至少分 `accessed`／`not_accessed`／`unknown`。
- **還原不了的列寫 `status="unknown"` / `reason="historically_unrecorded"`，
  它仍是 `unverifiable`——絕不因 tombstone 存在而變 clean。** 不要把字串 `"unrecorded"`
  塞進本該是 interval 的欄位。`not_accessed` 只有在 exact-set attestation ＋ committed 佐證通過時才可 clean；
  **「沒有記錄 range」不能推論成「沒有使用」**。
- 動 `ledger.py` 的**實質**風險：**中等**。安全做法是新欄位給 backward-compatible default、
  未來 `record()` 真正保存，歷史走**獨立 append-only、冪等的 attestation overlay**；
  **不得 rewrite 原 12 列**，不得改 `fdr_eligible`／`booked`／family size。
  先例是 `annotate_s3_findings.py`（不重寫歷史列、預設 dry-run、append snapshots）。
  **最大風險不是 dataclass 多一欄，而是把事後推論偽裝成原始 event。**

### director 加重一級（codex 低估的地方）

codex 說「`record()` 雖接收並驗證該參數，建立 `Trial` 時卻沒有保存」——屬實，但後果比它寫的重：
`holdout_range` **正是生死線 fail-closed gate 的輸入**（`ledger.py:473`
`ranges_overlap(select_range, holdout_range)`），而 `Trial` 沒有這個欄位（`ledger.py:308-320`），
建構時也沒傳（`ledger.py:478`）。

**也就是說：帳本做完了不重疊檢查，然後把「這個檢查曾經發生過、用的是哪一段」的唯一證據丟掉。**

這改變 P16 的形狀——它不是「帳本缺一個功能」，是**帳本丟掉自己安全檢查的證據**。
連帶：**future-only 持久化是約三行的改動**，且**單獨就能實質改善安全敘事**；
真正困難的只有歷史回填那一半。

## D. gate 過嚴嗎 → **不過嚴，T3 就是該等**（採納）

要修的是**證據輸入路徑**，不是放寬「六面皆 clean」（`holdout_audit.py:1628`）。
現行 registry scanner **無條件回 unverifiable**（`:1504`），缺的是 **operator evidence consumer**。
規則應改成：無 committed operator export → unverifiable；有 schema-valid、hash-valid、
query-scope 完整的 read-only export → 才掃描其 range。

現有 `runs/s3-registry-mirror-payload.json` **只有 `credibility_patch`／`evidence_refs`／
`model_sha256`／`signal_id`，沒有 registry range query、row count 或完整 booked-range export**，
**不能拿來把 registry face 清綠**（director 已開檔驗證欄位，屬實）。

**最小解鎖路徑**：① reports/trials exact-set evidence 完成、不得殘留 `unknown`
→ ② 授權 operator 匯出 read-only registry range evidence（含查詢範圍、snapshot identity、
row count、每列 family/signal/range、export hash）→ ③ 重凍、clean clone 跑 `--check`
→ ④ **`artifact_valid && ok` 才啟動 T3**。

> 若權威 registry evidence 確實取不到，「2024+ 未被使用」這個前提就無法證明；
> **讓 T3 等待是正確的，不是把永遠 fail 當美德。**

---

## 落地

- 下一個 run：**R1a-3a**（只收口 `reports` ＋ committed run evidence seam），brief 依 §E。
  預期結果是**只有 `reports` 收口，`trials`／`registry` 仍 unverifiable、`ok=false`，T3 仍不得啟動**。
- **需要使用者的一件事（第一天就要送出）**：授權 operator 匯出 invest_lab registry 的
  read-only range evidence。agent 不得自行取憑證，這條卡在人。
