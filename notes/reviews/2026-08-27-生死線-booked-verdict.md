# 2026-08-27 — 唯一 booked verdict 的選模可能看過裁決段

> 外部覆核：codex（`cao-invest-ml-director-20260827`，gpt-5.5，2m42s）。
> director 已逐條回檔案驗證。**這份是紀錄與論證，不是處置**——處置涉及已花掉的
> alpha 與 FDR 帳本，是使用者的決定。

## 發現

`notes/lgbm_pc_modreg_v3-裁決報告.md` **§7 標題就是「受控實驗（決定特徵集與正則化）」**，
兩張表的欄位名是 `HOLDOUT lift`：

| 特徵集 | HOLDOUT lift | 報告結論 |
|---|---|---|
| price-only (11) | +0.29% | 基準 |
| **price + chip (18)** | **+0.36%** | 採用 |
| price + chip + sector (20) | +0.38% | 「sector 近乎冗餘 → **捨棄**」 |

| 正則化 | HOLDOUT lift | 結論 |
|---|---|---|
| 弱 | +0.38% | 過擬合 |
| **moderate** | **+0.55%** | 「最佳 → **採用**」 |

hold-out 在同一份報告 §3 定義為 `2022-02-01 ~ 2023-12-31`，**正是後來 matched-N
裁決、booked 進 `ext::tw_long_tb::2022-2023`、p=0.00010 的那一段**。

時間軸（`runs/trials.jsonl`）：

```
07-30 09:08  f5ec4d7770c3   "holdout basket lift +0.0051 over 585 events (diagnostic)"
07-30 13:11  dde917bf5209   "holdout lift ... -> chip helps, sector near-redundant"
07-30 13:26  bb5bd7cb5b11   ← booked finalist，15 分鐘後建立
```

`dde917bf5209` 的 notes 數字（`+0.0029 / +0.0036 / +0.0038`）與 §7 表 (a)
逐位元相同。兩份產物、同一天、獨立寫成，**都寫 holdout**。

## 為什麼這觸及生死線

`CLAUDE.md` 的唯一硬約束點名的是「訓練/**選模**」，不只訓練：

> ML 訓練/選模所看的資料段，與拿去裁決的資料段，必須切開。

報告 §3 說 hold-out「模型全程未見」——在「沒拿去訓練」的意義上為真，但**選模看了**。
同一份報告第 24 行自己引用了這條規則。

## 證據強度：audit-grade，不是 replay-grade

**做出那個選擇的程式碼從來沒進過版控**：

- `git log --all --diff-filter=D --name-only --since=2026-07-25` 無任何被刪除的 `.py`；
- 最初的 `b40c729` 加入的 train 檔不含任何 A/B 腳本。

對應 `docs/07` 的 **A-1**（scratchpad 已消失）。所以「§7 的表其實是 select 段數字、
只是欄位名寫錯」這個最樂觀的假設**無法用程式碼證實或證偽**。

已 commit 的 recipe `invest_ml/train/finalist_pc_modreg.py:100-118` **本身乾淨**：
train 段 `fit`、門檻取 select 段 q95、`HOLDOUT` 只當 metadata。
**違反（若成立）在「選出 `FEATS`/`CFG` 的前史」，不在這支 recipe。**

## 報告內部的自相矛盾（未解）

§3 寫 `select` 的用途是「調門檻與**超參**（內圈驗證）」，§7 (b) 卻說正則化強度是看
`HOLDOUT lift` 選的。**兩句不能同時為真**，而 repo 裡沒有證據能判定哪句是實際發生的事。

## codex 的判斷（director 已逐條驗證）

1. **判讀成立**，但屬 audit-grade。**未接受**「欄位名寫錯」的假設。
2. **嚴重度：不可照面值採信**，不能只加註後仍當有效 pass。U2 救不了——它重驗的是
   同一個被 hold-out 選出來的凍結模型、在同一段 hold-out 上。
3. **記帳**：不退 alpha、不改歷史 kind；走 `annotate_provenance()` 這條 audit-only 路徑。
   那兩筆 trial **維持 unclassified**，讓 `multiple_testing_spent()` 繼續 fail-closed。
4. **T2/T3 要加三道程式 gate**（見下）。

### director 驗證結果

| codex 的引用 | 驗證 |
|---|---|
| `annotate_provenance()` 是 audit-only（`ledger.py:446`） | ✅ docstring 明寫「Statistical verdict fields are left untouched」、append-only |
| `promote()` 只要 `signal_id`、不驗前史（`ledger.py:411`） | ✅ 只檢查非空 |
| `run_pooled()` 接受任意 `adjudicate_range`（`run.py:304`） | ✅ 且 `grep "phase\|segment"` 在整個 `run.py` 零命中 |
| ledger append-only / last-write-wins（`ledger.py:20`） | ✅ |

### director 補上的一條：**加註無法降級**

codex 判「不能只加註後仍當有效 pass」，但它建議的處置就是加註。實際上
**沒有任何程式讀 `verdict["provenance"]`**（唯一寫入者是 `annotate_provenance()` 自己）。
把關的是 `fdr_eligible`——`book()`（`ledger.py:492`）、`summary()`（`:618`）、
`assert_fdr_accounted()`（`:667`）、`trial_kind()`（`:332`）全看它。

所以照建議做，這筆 verdict 仍是 `fdr_eligible=True`／`booked=True`，未來 merged-BH
照樣算進分母。**若要真的降級，需要一個被程式讀取的旗標，而那會改動 `ledger.py` 的
既有語義**——生死線第 1 層會攔，且屬使用者決定。

## codex 提的三道 T2/T3 程式 gate（尚未實作）

1. **T2 driver 的裁決入口必須帶 `phase="select"`**，`adjudicate_range` 只能等於
   `SELECT`；現在 `run_pooled()` 沒有任何守衛。
2. **`TrialLedger.record()` 強制 `inner_metric.kind`／`holdout_look`／range**；
   若 `kind="select"` 但 range 與 holdout 重疊，立即 raise。現在分類是事後推導。
3. **`promote()` / T3 freeze 要驗 selection transcript**：matrix sha、每格 trial_id、
   每格 range 都是 select-only，且無任何 candidate 的 `holdout_look=true`。

三道都在 `invest_ml/train/ledger.py` 與 `invest_ml/adjudicate/run.py`，**未實作**。

## 待使用者決定

- 這筆 verdict 要不要降級？若要，是否接受為此改動 `ledger.py` 的既有語義。
- 三道 gate 要不要排進 T2 之前。

---

# arbiter 仲裁結果（deepseek，7m12s，2026-08-27 15:29）

卷宗含：原始提問、codex 完整回覆逐字、director 的逐條驗證、director 的反對意見。
director 已回檔案驗證下列每一條。

## A. director 的反對意見 → **成立**，但 framing 要修正

arbiter 確認：`annotate_provenance()` 寫進 `verdict["provenance"]`，而全 repo
無人讀它；把關的是 `fdr_eligible`（`ledger.py:330-341/492/618/667`）。

**但 director 的措辭過重。** codex 第 3 點其實寫了「並把它從 clean evidence 降級」，
所以它的**意圖是降級**，不是自相矛盾。精確說法是
**「意圖與其點名的機制不匹配：機制無法交付意圖」**。結論不變。

## B. 處置 → **C（修訂版）**

立即做加註（無語義變更）；旗標＋三道 gate＋unclassified 裁決機制**一次落地**，
排在 T2 第一筆 select trial 之前。

**修正 director 的另一處**：director 說 C「不阻塞現在」只在 T1/G0 軌道上為真。
因為 E-2 的死鎖，**「排進 T2 之前」是硬期限，不是 soft backlog**。

## C. 旗標語義 → **留在分母，標記不可採信**

- **退出分母**＝未來 verdict 在 `family_size-1` 下裁決、門檻變寬＝**靜默退回 alpha**
  （硬約束禁止），且正是生死線要防的「假綠燈」方向。
- **留在分母**：被污染的是「這筆 p 值可否相信」（解讀），不是「這筆檢定有沒有發生」
  （會計）。兩個概念不該塞進同一個機制。
- **決定性理由（雙方都沒講清楚）**：證據是 audit-grade。在這種不對稱不確定性下，
  「留在分母＋旗標」在**兩種假設下都正確**（真污染→正確降級；只是筆誤→多一道保守
  疤痕）；「退出分母」在真污染假設下就是假退款。**保守選項 dominant。**

旗標形狀：`fdr_eligible`／統計欄／`booked`／分母行為**全不動**（它們記錄的是
「booking 當下 gate 通過、alpha 已花」的歷史事實）；新增 additive credibility 欄，
`summary()` 增列 `booked_not_credible`；並鏡射進 invest_lab registry（A-1 先例，
`repair_v3_provenance.py:50-72`）。

後果敘述：family 從「1 筆 clean pass」變成
**「1 筆已花 alpha 的不可採信 slot、0 筆 clean pass」**。

## D. 三道 gate 的優先序

| gate | 期限 | 理由 |
|---|---|---|
| 1（`run_pooled` 帶 `phase="select"`） | **T2 第一筆 select 之前** | 每格都走這個唯一 choke point；matrix 靜態測試擋不住 runtime 傳錯段 |
| 2（`record()` 強制 kind/holdout_look/range/matrix sha） | **T2 第一筆 select 之前** | gate 3 的 transcript 驗證依賴記錄當下就帶欄位；事後補記就觸紅線——**本次事件正是這樣發生的** |
| 3（`promote()`／T3 freeze 驗 transcript） | T2 結束前即可 | 消費 gate 2 的產出，不影響 T2 期間資料安全 |

## E. 雙方都漏掉的五件事（director 已驗證）

1. **merged-BH 分母住在 invest_lab 的 registry DB，不在這個 JSONL。**
   `annotate_provenance()` 只 append JSONL，registry 側仍顯示乾淨 pass。
   任何真降級都必須跨 repo 鏡射。
2. **T2 前置條件 #3 在紅線下不可滿足——聯合死鎖。**
   `multiple_testing_spent()`（`ledger.py:637-655`）只要有 unclassified 就 raise；
   `notes/t2-preregistration.md:203-205` 要求 T2 起跑前它不得 raise；
   codex 裁定那兩筆必須維持 unclassified；標上 kind ＝追溯改寫＝紅線。
   三條各自合理，**合起來 T2 永遠開不了**。需要 additive 的 audit 裁決機制。
   ✅ director 已回檔案驗證。
3. **第三筆獨立產物也寫 holdout**：`f5ec4d7770c3` 的 notes 同樣是
   "holdout basket lift +0.0051 … (diagnostic)"。同一天共**四份**獨立產物
   （報告 §7 ＋ 三筆 ledger notes）都寫 holdout。**證據比 director 與 codex 敘述的更強。**
4. **U2 的數字要繼承污染 caveat**：U2 只能證「非存活者偏差假象」，不能證「非選模
   污染」——它是在同一個被看過的 hold-out 上算的。`docs/07` 目前把 U2 寫成純
   robustness 確認，處置時要同步加註，否則未來會有人拿 U2 當乾淨證據。
5. **同 trial 有一筆中間 eligible verdict**：`trials.jsonl:5` 是單標的
   `fdr_eligible=true`／`p=0.0374`／`n=27`，後被 pooled 結果同 trial_id 覆蓋。
   現狀不需處置，但 audit 上值得知道。✅ director 已驗證。

## 待使用者授權

以「**留在分母、標記不可採信、不回溯、不退 alpha**」為語義，**一次落地**
旗標＋三道 gate＋unclassified 裁決機制，排在 T2 第一筆 select trial 之前；
並用 A-1 先例的 provenance-only 方式鏡射進 invest_lab registry。
這會改動 `invest_ml/train/ledger.py` 既有語義，命中生死線第 1 層 gate。
