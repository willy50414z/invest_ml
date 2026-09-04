# 步驟 ② 分年評估：codex 諮詢裁決紀錄

> 諮詢時點 **20260904Z**；session `cao-invest-ml-director-20260904`，terminal `69c3b9c8`
> （codex `plan_reviewer`，`gpt-5.6-sol high`）。
> 問題檔為 A/B/C/D 四組共 8 條，明寫禁區（判準已預註冊不得更動、不得重寫
> outcome／null／metrics、② 不走 inner graph）。
> **本檔的每一條都由 director 回檔案驗證過**，逐條標示驗證結果——顧問說的不照抄。
> 時戳採 compact UTC、窗口採結構化 ISO pair，理由見 [`../mvp-runs/README.md`](../mvp-runs/README.md)。

## 一句話結論

**② 不得照現狀開跑。** 顧問找到 6 條，其中 **2 條 BLOCKER**；而最嚴重的那條
（execution clock 錯位）**不在我問的四組問題裡**，是 D 組「你認為我漏了什麼」挖出來的，
且它的影響範圍**超出 ②**——既有 11 份紀錄與步驟 ① 的歸因結論建立在同一個錯位上。

## A 組：我原本的論證被推翻

### 我問的

分年時 2022 段可往 2023 借 bar 當尾端緩衝，2023 段在 `ctx.closes` 盡頭借不到。
我的判斷是「截斷對 q95／q99 兩臂同時作用，不偏移 lift 正負號，R3 仍有效」。

### 顧問的回答（A1）：論證不成立，且前提也錯

**驗證結果：兩點都成立。**

1. **我的前提高估了截斷規模。** `make_labels` 的迴圈是 `for i in range(n - horizon)`
   （`invest_ml/feature/labels.py:67`），每檔最後 `horizon` 根的 label 為 NaN；
   `joined = usable.join(labels).dropna()`（`invest_ml/train/mvp_run.py:199`）直接移除。
   **那些列根本不會成為 entry 候選**，不是「被 simulate 丟掉」。剩餘截斷只來自
   t→t+1 位移後仍沿用原 `exit_offset`。
2. **「不偏移正負號」是無依據斷言。** 兩臂的實際交易集合不是簡單同比縮小——還受分數排序、
   `slots`、同檔排除與現金限制影響（`invest_ml/train/portfolio.py:187-215`）。
   實測分母差異顯著：全窗 `q95_s10` 687 筆 vs `q99_s10` 264 筆，同樣少一筆對兩者的
   比例效應不同。截尾若與分數、月份、勝負相關，即為 informative censoring。

**我接受這條。** 我在 `_year_slice` docstring 裡寫的「does not bias the sign of the lift」
沒有程式或統計依據，是我自己在別處一直挑剔的那種未經證明的斷言。該句必須移除。

### 顧問的補救建議（A2）：共用 eligibility mask，不要延長 panel

改成在套用 q95／q99 門檻**之前**，先建立兩臂共用的「完整 follow-up eligibility mask」，
只讓具備完整 `horizon` 後續資料的訊號進入 R3；mask 以預先固定的 `ctx.label["horizon"]`
與每檔實際交易日序列計算，**不得**使用各臂自己觀察到的 `max(exit_offset)`
（那正是現行做法，`invest_ml/train/mvp_run.py:268-278`，兩臂的可解析集合因此可能不同）。

**驗證：延長 panel 確實不可行**——會讓原本因 label NaN 被丟掉的列進入 `joined`／`x`，
而 `data_sha256` 正是對 `x` 計算（`mvp_run.py:203-234`），既有 11 份紀錄將不可重現。

### A3：只誠實記載不夠

R3 是正式 gate，不是資訊性附表。截尾若不消除或 fail-closed 處理，② 必須判「不完整」，
不得照常 pass。

## B 組：Task 3.4 的驗法

**A4 結論：選 B（真實重放），且應視為 5 次正式 fit 前的必要 pre-flight。**
但顧問指出一個我沒想到的前置問題——**目前紀錄不足以獨立重建 descriptor**（見 A8-4）。

**A5 比對粒度**（採納）：

- **必須逐欄相同**：`schema`／`not_a_verdict`／`config`／`config_sha256_8`／
  `data.sha256|rows|columns|symbols`／`threshold_value`／`signals`／`result` 全欄／
  `result_at_stress_fee` 全欄／`gates` 全欄／`pass`
- **不得比對**：`created_at`、`code.sha`、`code.dirty`（必然因重跑時間、新 commit
  與當下工作樹而不同，比了必假警報）
- 先比 `data` 與 descriptor identity；不同就回報「輸入漂移，無法判定程式回歸」，**不要硬比結果**
- 基準選 `20260903T131208Z-mid_small_q99_s40-e46d772e.json`（唯一 `code.dirty=false` 的一份）

## C 組：R3 要不要每年跑完整 2×2

**A6／A7 結論：必須跑。** 只跑 `s40` 得到的是 `slots=40` 下的 simple effect，
不是預註冊定義的門檻主效果。

**director 實測驗證**（四份紀錄的 `result.win_rate`）：

| | `q95` | `q99` | simple effect |
|---|---|---|---|
| `slots=10` | 0.4323（687 筆） | 0.5227（264 筆） | **+9.04pp** |
| `slots=40` | 0.4500（1260 筆） | 0.5155（386 筆） | **+6.55pp** |
| | | 主效果 | **+7.80pp** |

兩個 simple effect 相差 2.49pp，**證實只取其一會得到不同的量**。
R1／R2 問的是跨 seed 的完整窗穩定性，R3 把同一 factorial contrast 限制在年度內，
回答的是效果能否跨市場年度成立——**不是重複**。

**A7 的附帶裁定**：真正需要 fail-closed 的邊界是**零筆交易**。
`PortfolioResult.win_rate`（`invest_ml/train/portfolio.py:89-94`）對零筆回傳 `0.0`，
**把「未定義」偽裝成確定的零**。`trades == 0` 的 cell 應判 incomplete。
小樣本可報 n 與區間當診斷，但**判準已鎖定，不得在看到結果後升格成新 gate**。

## D 組：顧問找到而我沒問到的六條

依嚴重度，前兩條是 BLOCKER：

### 1. BLOCKER — execution clock 錯一根（**影響範圍超出 ②**）

**驗證：成立。**

```
labels.py:67,96      entry = close[i]，exit 在 j = i + offset
                     → exit_offset 相對於「進場當根 i」
mvp_run.py           _shift_entries_one_bar 把 entry 移到 t+1，exit_offset 原封不動
portfolio.py:197     exit_idx = idx + offset = (t+1) + offset
                     entry_price = close[t+1]
```

**實際模擬的交易不是 label 描述的那筆**：進場價變成 `close[t+1]`、出場晚一根。
`portfolio.py:21-26` 宣稱「simulation 與 training target 不可能對出場時點有不同意見」,
**該宣稱為假**。

後果：R1–R3 比較的勝率，不是模型訓練 target 所定義的那種交易。A 組的尾端問題只是這個
錯位的症狀之一。

**這條同樣適用於既有 11 份紀錄與步驟 ① 的歸因結論**——修正它會改變 ① 的數字。

### 2. BLOCKER — R3 沒定義如何跨五個 seed 聚合（**這是我預註冊的疏漏**）

**驗證：成立，且責任在我。** 預註冊只寫「兩段的主效果皆為正」
（`notes/mvp-runs/preregistration-step2-robustness.md:44-51`），但 5 個 seed 每年產生
5 個主效果，**我沒有定義取 mean、median、pooled 還是要求 5/5 皆正**。

這是一個未預註冊的自由度：跑完後可以選對自己有利的聚合方式讓年度符號改變。

**顧問建議**：每個 seed-year 先算完整 2×2 主效果，再以五個 seed 的 **median** 作該年效果，
兩年 median 均須 > 0。**必須在看到任何 ② 結果前追加定義並 commit。**

目前**尚未有任何 ② 結果**，所以這是合法的 pre-result amendment（預註冊文件
`:116-119` 允許以 amendment 形式追加並標示）。

### 3. MAJOR — 沒有 closed batch manifest

20 格可以缺漏、重複或混用 identity。單格 record 全部合法，仍不代表整批**恰好**是
seeds 1–5 × 唯一四格。R1／R2 的「不完整」規則因此無法由檔案集合可靠執行。

### 4. MAJOR — tier descriptor 只有 hash，內容沒有留存

**驗證：成立。** `config` 只存 `tier` 名稱與 `tier_members_sha256`
（`mvp_run.py:378-390`），但真正決定 identity 的 `membership`／`rank_lo|rank_hi`／
`min_bars`／sources 在 `invest_ml/feature/pit_universe.py:169-183`。
**hash 只能驗證一份已存在的 descriptor，不能從 hash 還原內容**，所以「取既有 record 的
config 重跑」目前不是自足流程——這正是 A4 pre-flight 的前置缺口。

### 5. MAJOR — D1 的測試沒有真的擋下錯誤入口（**我把 Task 3.1 勾早了**）

**驗證：成立。** spec 要求「分別 `prepare_arm`」的做法必須被阻擋或標示不可用
（`specs/mvp-robustness-screen/spec.md:77-90`）；我寫的
`test_hard_slicing_at_the_year_boundary_would_drop_the_december_entry`
只證明 hard-sliced `closes` 會丟一筆，**沒有呼叫 `prepare_arm`，也沒有驗證 R3 driver
拒絕兩次 fit**。

我的測試**示範了危險，但沒有防止它**。Task 3.1 已打勾而實際防線不存在。

### 6. MAJOR — 紀錄看不到訊號在哪一層消失

`signals` 在 shift **前**計數（`mvp_run.py:405`）、年度 `entries` 在 shift **後**、
simulate **前**計數（`:298-305`）、`simulate` 又可能因 tail／無效價／slots／現金／
同檔部位跳過（`portfolio.py:187-208`）。年度勝率變動時，**無法區分模型效果與執行漏斗變動**。

## 顧問的收尾判斷

> 不做時，即使 R1–R4 全顯示 pass，最多只能說「現行錯位且不可完整重放的 simulator 在這批
> 輸入上產生正 lift」，不能下「門檻效果穩健」的結論。

## director 的處置意見（**待使用者裁示**）

六條裡 **3／4／5／6 都是可以直接做的工程收口**，不涉及判準也不花 alpha。
**1 與 2 需要裁示**：

- **第 2 條（R3 聚合定義）**：屬 pre-result amendment，現在補完全合法且必須補。
  我建議照顧問的 median 版本，但這是在既有預註冊上追加條款，**應由使用者核可**。
- **第 1 條（execution clock）**：修它會改變既有 11 份紀錄與步驟 ① 的數字。
  這不只是修 bug，是**要不要重做 ①**的決定——涉及既有結論的效力與試模計數，
  屬使用者裁示範圍。

**在這兩條定案之前，② 不開跑。**

---

# 第二輪諮詢：兩條 BLOCKER 的處置裁決

> 諮詢時點 **20260904Z**；session `cao-invest-ml-director-20260904b`，terminal `plan_reviewer-de14`。
> 觸發原因：director 原判斷兩條 BLOCKER 要停給使用者，但依常設指示「裁決先問 codex，
> 只有花 alpha／花錢／不可逆才停」，先問顧問——**包括請它判斷這兩條到底算不算必須停**。
> 每一條同樣由 director 回檔案驗證。
>
> **程序失誤自記**：director 在裁決尚未定案時就 `cao shutdown` 關掉第一個 session，
> 違反 skill 的「一整趟迴圈共用同一個 session」，第二輪因此付了一次脈絡重載成本。

## 裁決摘要

`review_mode: ENGINEERING`／`outcome: CHANGES_REQUESTED`／`blocking_findings: 2`

## B1–B3：R3 seed 聚合 → 採 median，且**不必停給使用者**

**裁決**：每 seed-year 先算完整 2×2 主效果 `E[s,y]`，再取五個 seed 的 **median**；
R3 僅在 `E_year[2022] > 0` 且 `E_year[2023] > 0` 時通過。
**等權、用未四捨五入的 pp 原始值、不得 pooled、不得按交易數加權。**

否決的兩個替代方案及理由：

- **mean**：留下「少數極端 seed 救回一整年」的自由度。
- **每年 5/5**：把 R3 升格成十個 seed-year 全同號的更強命題。年度樣本更小、估計更離散,
  會大幅增加假陰性。「與 R1 形式一致」有審計易讀性價值，但**沒有獨立統計價值**
  ——R1 與 R3 的 estimand 不同，不應只為表面對稱而加嚴。

三道 gate 的分工因此清楚：**R1 管全窗每-seed 方向、R2 管典型幅度、R3 管典型 seed 的跨年方向。**

**B3：不必停給使用者。** 這是已發現缺口的 pre-result 封閉化，不改四道 gate 數值、
不讀新資料、不產 verdict、不進 online-FDR，且在第一筆結果出現前仍可再修訂——**此刻不是不可逆決策**。

### B2：amendment 的形式（採納顧問給的封閉格式）

要點是**必須同時記載兩個時鐘**：檔案已 commit，但結果尚未產生。
預註冊文件 `:118-119` 把所有 post-commit amendment 都稱為 post-result，
**在本次事實下會形成假記載**。所以 amendment 要標 `classification: pre-result clarification`
並記 `result_exposure: none`，且所有 ② record 與 batch manifest 必須釘住本檔 sha256
與含此 amendment 的 git commit——**機械證據是 amendment commit 早於所有 record**。

## B4：execution clock **是 look-ahead**，不是只有描述錯

**驗證：成立。** director 獨立重推：

```
執行的策略：t+1 進場，持有 offset 根，t+1+offset 出場
offset     ：以 close[t] 為基準的 barrier，掃 t+1..t+horizon 的首次觸及

在 t+1 進場當下能否知道 offset？
  → 需知「未來哪一根首次觸及以 close[t] 為基準的 barrier」→ 不可知
  → 出場日是用未來資訊預先排定的
也不能解釋成「盯著 barrier 實作」
  → barrier 基準是 close[t]，不是實際進場價 close[t+1]
兩種解釋都不成立 ⇒ outcome leakage
```

顧問另指出 `offset=1` 代表 barrier 已在 `t+1` 那根觸及，現行模擬卻到 `t+2` 才出場。

**精確定性**：不是 feature leakage（entry score 仍由當下 features 產生，
`mvp_run.py:203-214`），而是**把 future-derived outcome metadata 當成交易指令**。
`portfolio.py:21-33` 宣稱「labels 與 simulation 不可能不同意退出時點」及
「caller shift 後仍 unambiguous」，**兩句都不成立**。

**後果**：① 的 `+7.80pp` 與「門檻在起作用」**必須撤回其作為可執行策略證據的效力**。
11 份 JSON 保留為不可改寫的歷史紀錄，但須標示為 legacy clock-invalid，不得再當 corrected baseline。

## B5：修法採 (iv) execution-aware labels

**裁決**：在 `make_labels`（唯一 first-passage owner）加上顯式 `entry_delay`；
MVP runner 用 `entry_delay=1`，以 `t+1` 的實際進場價從 `t+1` 重新定義 first-passage，
輸出相對 execution entry 的 offset。`portfolio.py` 維持只消費已對齊的退出 metadata。
其他既有 caller 保留 `entry_delay=0`，避免全專案無差別改語義。

三個被否決的方案：

| 方案 | 否決理由 |
|---|---|
| (i) entry 回到 `t` | 把退出 look-ahead 換成 same-close execution bias（用含 bar `t` 收盤的 features 卻假設成交在同一個 `close[t]`）。① 仍須重跑，且重跑後仍不可信 |
| (ii) offset 減 1 | barrier 與 label 仍以 `close[t]` 及未來路徑產生，沒有變成以實際成交價為基準的政策；且 `offset=1` 會變成 0 —— **director 實測確認這是死路**：`simulate` 每日先平倉再開倉，`exit_idx == idx` 的部位錯過自己的平倉時機、永遠不平倉（合成資料實測 `trades=0`） |
| (iii) 在 portfolio 重做 first-passage | 語義可正確，但會在 portfolio 複製 barrier／同 bar 觸及／timeout 規則，違反 `portfolio.py:21-26` 的單一 owner，兩套規則日後會漂移 |

## B6：試模計數 `19 → 23 → 24`

**裁決**：既有 19 次**全部已花掉，不得因 simulator 有 bug 而回溯刪除**；
corrected ① 的四格另計 4 次（19→23），之後預先鎖定的整批 ② 再計 1 次（23→24）。

**驗證**：`notes/mvp-runs/README.md:27-28` 明定同 config 第二次執行就是第二次試模；
`task.md:55` 也以補跑兩格把總數 17→19，證實 ① 的計數單位是**每個實跑 config**。
② 的「整批記 1 次」是事前封閉、只有一個過／不過 bit 的特例，
**不能在看過 ① 舊結果並發現 bug 之後，回溯套到 corrected ① 以節省分母**。

**19 次已產生選擇知識**——即使數字不再可信，它們對 multiple-testing history 仍然存在。

## B7：**要停一次**，但停點很窄

**裁決**：停點只在「**實際重跑 corrected ①**」之前。
修 code、補測試、追加 amendment、標記舊結論失效——**都不必停**。

理由：修正已證實的 look-ahead 不是可選方向，本身不產 verdict、不進 online-FDR、不碰乾淨
hold-out，**不花 online alpha**。但依 B6，一旦 corrected ① 的四格結果被看見，
`19→23` 的 trial history 就**不可逆**，且直接改變日後 FDR 分母——這符合常設規則的「不可逆」。

**使用者要決定的是「是否跨結果曝光／計數邊界」，不是「是否承認 bug」。**

顧問另建議：**最好一次授權整個固定序列**（corrected ① 四格 ＋ ② 一次），
避免看完 corrected ① 再選擇要不要跑 ②——除非事前另 commit 明確 stopping rule，
否則不得依 corrected ① 的好壞臨時停跑或改 ②。

## B8：② 之前的固定執行順序

```
1. R3 median amendment commit（記明 19→23→24）   ← 不必停
2. execution-aware labels 修正 ＋ 封閉測試        ← 不必停
3. 第一輪 A1–A8 其餘前置（eligibility mask／
   closed 20-cell manifest／descriptor 留存／
   真正阻擋錯誤入口／訊號漏斗）                    ← 不必停
4. 11 份舊紀錄標 clock-invalid、撤回 ① 歸因效力    ← 不必停
   ──────────── 測試與 pre-flight 全綠 ────────────
5. ★ 停一次給使用者：授權 19→23→24 的固定序列
6. corrected ① 完整 2×2 → ②（同一 frozen policy）
```

**除純內部重構、效能優化與非契約性文字潤飾外，沒有實質項目可延後。**

## director 額外驗到、顧問只順帶提及的一條

`screen_config` 的 `in_tier` 以**訊號日** `d.year` 檢查母體成員資格
（`invest_ml/train/mvp_run.py` 的 `membership.get(d.year, ...)`），
但部位在 `_shift_entries_one_bar` 之後才開倉——**12/30 的訊號會在隔年 1/2 開倉，
卻是用前一年的母體資格核准的**。影響規模小（每年一個邊界），但方向明確，
應與 execution clock 同批修正（顧問在 B5 的回歸測試清單裡列為
「跨年 entry membership 以開倉年而非 signal 年判定」）。

---

# 執行結果：corrected ①（20260904Z）

> 依第二輪裁決 B7／B8 的固定序列，使用者於 20260904Z 一次授權
> 「corrected ① 四格（19→23）＋ ② 整批（23→24）」。
> 執行於乾淨工作樹 `4b09e5a`，`code.dirty=false`。

## 母體定義的還原（A8-4 從抽象評語變成具體障礙）

要重跑 corrected ① 就得知道 step 1 用的 tier 區間，但**它已經遺失**——step 1 由即席
snippet 驅動，scratchpad 清空後就沒了；紀錄裡只有 tier 名稱與 `members_sha256`，
而 hash **只能驗證**一份已存在的 descriptor、**不能還原**它。

還原方式是窮舉參數空間，直到某個 descriptor 重現既有紀錄帶的 hash：

| tier | rank | `members_sha256` |
|---|---|---|
| `large` | 1..150 | `cd707c3a5f22…` |
| `mid_small` | 151..450 | `4dfeec094a78…` |

共同參數：`min_bars=60`、`sources=("price","chip")`、`years=2015..2023`。

**前三輪失敗的根因是我假設 `years` 只涵蓋評估年（2022-2023）**，實際是九年——membership
要覆蓋整個 panel 期間，而 panel 從 train 起點 2015 就開始建。這個錯誤同時汙染了兩個 tier
的搜尋，看起來像方法不對，其實只是一個參數猜錯。`large` 先命中後把三個未知數一次鎖死，
`mid_small` 就從四維塌成一維，一次命中。

`mvp_step2.build_descriptor()` 現在會用這些 hash 驗證自己建出來的母體，任何參數變動會
當場 raise 而非安靜地換一個母體——變異測試已釘住。

## 結果：leakage 貢獻了 57%

同一母體、同一 config、同一 seed 7，唯一差別是 execution clock。

| cell | legacy（leaky） | corrected（fixed） |
|---|---|---|
| `q95_s10` | 43.23%（687 筆） | 40.83%（671 筆） |
| `q99_s10` | 52.27%（264 筆） | 44.98%（249 筆） |
| `q95_s40` | 45.00%（1260 筆） | 42.56%（1271 筆） |
| `q99_s40` | 51.55%（386 筆） | 45.08%（366 筆） |
| simple effect s10 | +9.04pp | **+4.15pp** |
| simple effect s40 | +6.55pp | **+2.52pp** |
| **勝率門檻主效果** | **+7.79pp** | **+3.33pp** |

**leakage 貢獻 +4.46pp，佔 legacy 效果的 57%。** 步驟 ① 那個「門檻主效果 +7.80pp」的
發現裡，超過一半是 execution clock 的產物，不是訊號。

### 三個值得記的細節

1. **四格的絕對勝率全面下降**——符合預期：leakage 讓每一格都受益，因為出場日都是用未來
   資訊排定的。
2. **q99 掉得比 q95 多**（−7.3pp／−6.5pp vs −2.4pp／−2.4pp）。這具體否證了 director 在
   第一輪 A1 提出、當時只承認「無依據」但心裡仍覺得大致成立的那句話——
   **「截斷對兩臂同時作用，不偏移 lift 正負號」是錯的**，訊號愈稀疏，未來資訊帶來的相對
   好處愈大。現在有數字了。
3. **交易筆數幾乎沒變**（687→671、1260→1271…），所以差異來自**出場時點**，不是樣本組成。

### 對 R2 的影響（先記，因為它不是事後才發現的）

R2 的預註冊門檻是 median ≥ **5.0pp**，而 corrected ① 的單點主效果是 **+3.33pp**。
R2 訂 5.0pp 時的理由是「① 實測 +7.80pp，要求保留約 2/3」——**而現在我們知道那個 7.80pp
有 57% 是假的**。

**門檻不得調整。** 這正是預註冊的意義：基準錯了，但判準不能因此事後放寬。

## 執行期間確認的三件事

1. **分年邏輯正確**：逐年 entries 加總等於 `funnel.in_tier_on_the_open_bar`（實測
   4270＋604＝4874），零遺失。
2. **eligibility mask 是冗餘的第二道防線**：`with_full_followup` 等於
   `scored_over_threshold`，一筆都沒丟——因為 `make_labels` 的尾端 NaN 已先擋掉。
   這印證 A1 說的「多數尾端訊號根本不會進 entries」。冗餘不等於白做：它把一個隱含在別處
   的保證變成顯式且可計數的。
3. **2023 的訊號量只有 2022 的約 1/7**（q95：4270 vs 604；q99：679 vs 70），兩個門檻皆然。
   門檻固定來自 2021 select 段，2023 的機率分布較低，越過的少很多。
   **後果：q99 的 2023 段只剩約 29 筆交易**，R3 該年的估計非常薄。
   預註冊沒有為此設 n 門檻，**現在也不能加**（那是 post-result 改判準）。
   正確做法依 A7：照判準判定，同時揭露 n 讓人自行判斷可信度。

---

# 執行結果：② 穩健性檢定（20260904Z）｜**verdict: FAIL**

> 20 格全部完成，closed batch manifest 判 `complete: true`（seeds 1–5 × 唯一四格、
> 共用 `code.sha=4b09e5a`／`data.sha256`／`execution_policy`、無零筆格）。
> 判定由 `evaluate_step2_gates()` 機器產生，非人工計算。試模計數 **23 → 24**。

## 四道 gate

| Gate | 判準 | 實測 | 結果 |
|---|---|---|---|
| **R1** 方向一致性 | 5 個 seed 主效果全正 | +2.99／+4.73／+4.25／+4.12／+4.57 pp | ✅ **pass** |
| **R2** 幅度保留 | median ≥ 5.0pp | **4.25pp** | ❌ **fail** |
| **R3** 年度一致性 | 兩年 median 皆 > 0 | 2022 **+6.94pp**／2023 **−8.05pp** | ❌ **fail** |
| **R4** 成本 | `GATES` 未更動 | 三值逐字未變 | ✅ **pass** |

**四道合取 → ② FAIL。** `means: "not established"`。

## 最重要的結論：效果在 2023 反轉

| 年度 | seed 1 | 2 | 3 | 4 | 5 | **median** |
|---|---|---|---|---|---|---|
| 2022 | +5.84 | +7.59 | +6.44 | +7.80 | +6.94 | **+6.94pp** |
| 2023 | −10.24 | −8.05 | −5.36 | −11.55 | −7.68 | **−8.05pp** |

**五個 seed 在 2023 全部為負，沒有一個例外。** 這正是 R3 被設計出來要抓的東西——
預註冊原文寫的是「① 的結論若只存在於其中一年就是運氣」，而實測比那更強：
它不只是消失，是**反向**。

## 必須同時揭露的兩件事（依 A7：報 n，但不得事後加 gate）

### ① 2023 的 q99 樣本極薄

五個 seed 合計的交易數：

| 年度 | `q95_s10` | `q99_s10` | `q95_s40` | `q99_s40` |
|---|---|---|---|---|
| 2022 | 2027 | 1091 | 4910 | 1701 |
| 2023 | 1337 | **142** | 1496 | **142** |

2023 的 q99 每個 seed 只有 27–29 筆。**−8.05pp 建立在很薄的樣本上。**

**但這不能拿來推翻判定**——預註冊沒有設 n 門檻，看到結果後才加就是 post-result 改判準。
正確處置是：judgment 照判準走（FAIL），同時把 n 攤開讓人自行評估可信度。

### ② 2023 的兩個倉位設定其實不獨立

實測發現：2023 段的 `q99_s10` 與 `q99_s40` **勝率與筆數完全相同**
（seed 1 皆為 34.5%／n=29，seed 2 皆為 35.7%／n=28，其餘同理）。

原因是該年 q99 訊號稀疏到**同時持倉數從未達到 10**，倉位上限根本沒有咬合，
兩個設定產生的是同一本帳。

後果：**主效果在 2022 是對兩本真正不同的帳取平均，在 2023 是同一本帳算兩次。**
R3 比較的兩個數字，結構上不完全對等。q95 沒有這個問題（2023 的 n 為 257 vs 280，
倉位確實咬合）。

這**不改變判定**，但改變它的意義：2023 的 −8.05pp 實質上只是單一倉位設定的結果。

## 這次 ② 到底證明了什麼

**不是**「門檻效果不存在」——R1 在全窗五個 seed 全部為正（+2.99～+4.73pp），
且 corrected ① 的 +3.33pp 也是正的。全窗層級的效果是穩健的。

**而是**「這個效果不是跨年度穩定的可交易性質」：它集中在 2022，在 2023 反轉。
再加上 R2 不過（4.25pp < 5.0pp），結論是：

> **門檻確實在全窗層級抬高勝率，但幅度不到預註冊要求的 2/3 保留，
> 且效果幾乎完全來自 2022 一年，2023 反向。**

這兩件事對後續方向的指引完全不同，不能混為一談：
「效果不存在」會導向放棄這條線；「效果存在但不跨年度穩定」則指向
**去理解 2022 與 2023 之間發生了什麼**（訊號量掉到 1/7、機率分布下移）。

## 與 legacy ① 的完整對照

| | legacy ①（leaky） | corrected ①（fixed） | ② 全窗 median |
|---|---|---|---|
| 勝率門檻主效果 | +7.79pp | +3.33pp | **+4.25pp** |

corrected ① 的單點（seed 7）與 ② 五個 seed 的 median 落在同一量級（3.3 vs 4.2pp），
互相印證：**修掉 leakage 之後，真實的全窗效果大約在 3–5pp**，而非原本宣稱的 7.8pp。

## 預註冊在這一輪的作用

R2 的 5.0pp 是照「① 實測 +7.80pp，保留約 2/3」訂的，而那個 7.80pp 後來被證實有 57%
是 leakage。**基準是錯的，判準卻不能因此放寬**——這正是預註冊要防的事。
若判準是在看到 corrected ① 的 3.33pp 之後才訂，訂成 2.0pp 也會顯得「合理」，
而 ② 就會過關。

同理，「不得事後挑 seed」這條也在本輪實際起了作用：seed 2 的全窗效果是 +4.73pp，
只差 0.27pp 就達標；若允許挑，很容易寫成「最佳 seed 接近門檻」。
**五個 seed 的 median 是 4.25pp，這就是結論。**
