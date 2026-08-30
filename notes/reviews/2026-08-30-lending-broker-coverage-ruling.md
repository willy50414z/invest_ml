# 裁決：lending 38 檔／broker 26 檔缺 feather 的處置

- 日期：2026-08-30
- 裁決者：codex plan_reviewer（常駐 session `cao-invest-ml-director-20260830`）
- 覆核者：director（逐條回檔案／實跑驗證，結果見下方表格）
- 觸發：`df26d1f` 之後 T1 的 holding 段已走完，剩下的阻塞收斂成 lending／broker

## 結論

### Q1（broker）→ **(a) 實作疏漏**

同一批 26 檔在兩道 gate 有兩種語義：

- `evaluate_broker_hard_gate()`（`invest_ml/train/coverage_gate.py:286-317`）把
  `BROKER_KNOWN_ABSENT` **從分母與 missing 報告移除**，docstring 明寫
  「excluded, not silently passed」；`:270-278` 記錄這是 2026-08-29 使用者裁示
  （下市日早於分點資料源 floor 2010-01-29，零交集）。
- `coverage_table()` 的 lending/broker 分支（`invest_ml/train/t1_smoke.py:392-424`）
  在 windowed manifest 沒有 `first`/`last` 時（＝沒有 feather）設
  `coverage_status=UNKNOWN_DAILY_COVERAGE_STATUS`、`missing_bars_in_span=None`，
  再由 `evaluate_coverage_table`（`coverage_gate.py:90-101`）判 `unknown_in_span_coverage`
  fail-closed。**整條路徑完全沒有引用 `BROKER_KNOWN_ABSENT`。**

處置：讓 `coverage_table()` 套用同一張表，並**顯式**列出 `excluded_known_absent`
（比照 hard gate 的「排除、不是靜默放行」），不得只是把 row 拿掉。

### Q2（lending）→ **(ii) 維持 open failure**

「沒有 lending feather」**不等於**「該期間沒有借券活動」：

- feather 不存在時 loader 丟 `MissingSymbolError`
  （`invest_lab/lib/invest_lab/market_data/tw_stock.py:180-187` 的 `_read`），
  `_safe_load()` 回 `None`（`invest_ml/feature/enrich.py:185-194`），
  該 symbol 的 lending 欄位全 NaN。
- 「零活動」的語義只在 **frame 存在且日期落在 source span 內**時才成立
  —— 那時才把 `lending_txn_volume` 補 0.0（`enrich.py:338-365`）。

所以缺 feather 屬於「無覆蓋」而非「零活動」，**不能**因此把 lending 移出
daily-continuous coverage gate。

若未來要改走 (i) `LENDING_KNOWN_ABSENT`，每一檔至少需要：price tradable span、
lending source floor/coverage scope、raw `finmind.securities_lending` 對該 symbol
全 tradable overlap 的 0-row 查詢、DB→feather materialize 完整無誤，以及足以說明
「0 rows 是來源側 absence 或全期零活動，而非漏匯／漏 materialize」的來源文件。

## director 的覆核結果

| codex 的主張 | 覆核方式 | 結果 |
|---|---|---|
| lending 缺 feather 38 檔 | 實跑 `_safe_load` 掃 300 檔 | ✅ 38 |
| 其中 16 檔與 `BROKER_KNOWN_ABSENT` 重疊 | 集合交集 | ✅ 16，逐檔相符 |
| lending 全域最早日 2001-03-18 | 掃全部 **2206** 個 lending feather | ✅ 相符 |
| **0 檔滿足 `1311` 零交集判準** | 取 38 檔 price 首末日與 floor 比較 | ✅ 0 檔，且**對兩種 floor 定義都成立** |
| broker known-absent 不能外推到 lending | 檢查兩者 floor | ✅ 分點 floor 2010-01-29 vs lending floor 2001-03-18，完全不同 |
| `coverage_table()` 未套 `BROKER_KNOWN_ABSENT` | `grep -rn BROKER_KNOWN_ABSENT invest_ml/` | ✅ 只有 `coverage_gate.py` 自己引用 |
| **照現狀 T1 沒有可達通過路徑** | 追 `all_ok`（`t1_smoke.py:870-874`）＋ `_coverage_failure_is_holding_only`（`t1_residual_readiness.py`，要求 violation sources **恰等於** `{"holding"}`） | ✅ 成立 |

**一個 director 自己的計算差異（已釐清，codex 是對的）**：director 初次算 lending
最早日得 2003-08-04，那是**只掃 universe 內 300 檔**的結果；codex 的 2001-03-18 是
**全部 2206 檔**的全域 floor。問「source floor」時後者才是正確定義。
兩種定義下「0 檔滿足 1311 判準」的結論都不變，故不影響裁決。

## 誰決定

- **director 可自行執行**：Q1 的 `coverage_table()` 套用 `BROKER_KNOWN_ABSENT`
  （含顯式 excluded 欄位、測試、docs 同步）；蒐集 lending 逐檔證據。
- **需要使用者決定**：花錢買資料、向外部來源查證、改變 universe、退 alpha、
  把 lending 從 daily-continuous 改成 sparse/event 語義、新增 lending residual manifest。
  **A′ holding manifest 的 `applies_to` 不得被動。**

## 重要後果

即使 Q1 修完，coverage violations 仍會是 `{holding, lending}` ≠ `{holding}`，
所以 **qualified_pass 依然拿不到**。broker 修正是必要條件，不是充分條件。
T1 要真的能過，lending 那 38 檔非解決不可，而那需要上面「使用者決定」那一列的東西。

## 可證偽條件

- Q1：若有明確新裁示說 `BROKER_KNOWN_ABSENT` 只限 hard gate、daily coverage 必須照
  unknown fail；或證明這 26 檔在 T1 視窗內其實能產生 broker rows；或正式規格移除
  broker 的 daily-continuous 要求（現行仍列，見 `notes/t1-readiness-spec.md:10`）。
- Q2：若 FinMind/TWSE 文件或 raw DB 證明 `securities_lending` 對 eligible zero-activity
  days 本來就不出 rows、且 materializer 故意省略全期零活動檔 → 可改走 (i)；
  若重跑 backfill 後 38 檔產生 feather → 證明原本是資料管線缺口；
  若某子集合有法規／市場別明確不適用借券 → 該子集合可進 `LENDING_KNOWN_ABSENT`。

---

# 追加：Q2 重裁（2026-08-30，同一 session）

上一節的 Q2 (ii) **已被推翻**。推翻它的正是 codex 自己列的可證偽條件。

## director 的 raw DB 唯讀查證

`finmind.securities_lending`：1,571,154 rows／2001-03-18 ~ 2026-07-31／
**2206 distinct `stock_id`**（與 lending feather 檔數相等）。

| # | 證據 | 結果 |
|---|---|---|
| 1 | 38 檔在 DB 的 row 數 | **0**（非 materialize 漏掉，DB 本身沒有） |
| 2 | 全表 `volume = 0` 的 row | **0 筆**；`volume` 範圍 `(1, 404000)` |
| 3 | 全 2206 檔 distinct-date 分布 | 1 筆：**93 檔**／2–5：244／6–20：378／21–100：492／101–1000：767／>1000：232 |
| 4 | 38 檔在其他 FinMind 表 | `holding_shares_per` **35/38**、`margin_short_sale_suspension` 13/38 |

→ 這張表**從不寫零活動 row**，所以「沒有 row」是零活動的唯一表示法；
row 數分布從 1 連續往上（光是「全期只有 1 天」就 93 檔），**0 是同一條分布的尾巴**；
且 FinMind 確實涵蓋這 38 檔。

## 重裁結論

**Q2 改判**：38 檔的 lending 缺席＝**該檔全期零借券成交，是來源側事實，不是缺料**。

**落地形狀選 (B)**，並加一道可稽核的 raw-source evidence gate：

- **(A) 不採** —— 把 lending 整個移出 `DAILY_CONTINUOUS_SOURCES` 會連**有** feather 的檔
  一併退出 coverage gate，等於放棄一道現在有效的檢查。
- **(B) 採** —— 只處理「raw DB 全期 0 row」這個極端。director 已回檔驗證
  `_align_daily()`（`invest_ml/feature/enrich.py:336-363`）：`frame is None or frame.empty`
  才全 NaN；有 frame 的檔走 `in_span` 零填、`flag` 記 0.0（非 NaN），所以稀疏檔本來就能過。
  **(B) 只動 `frame is None` 那一支，其餘行為完全不變。**
- **(C) 不採為主機制** —— 手寫 `LENDING_KNOWN_ABSENT` 常數是靜態逃生門，
  DB snapshot 改變或補資料後會過期。38 檔清單可以出現在 audit artifact，但不能當判準。

**防誤判**：需要一支 lending zero-activity audit，輸出 frozen universe、window、
DB snapshot/table stats、38 檔逐檔 raw count、其他 FinMind presence 佐證、sha256。
`coverage_table()` **只在** audit 證明該 symbol 為 `lending_zero_activity_full_period`
時才把 `unknown` 改成 zero-activity complete；**沒有 audit／audit 不匹配／raw count 非 0／
DB stats 不匹配，一律維持 fail-closed。**

**codex 否決了 director 提的一個條件**（記錄下來）：director 建議把「必須出現在其他
FinMind 表」設為硬條件，codex 判定不可 —— 那會**錯殺**本來就沒有 holding／event 資料的
全零活動檔。該條件只能當強佐證，不能當唯一判準。director 覆核後同意。

## 覆核範圍的誠實聲明

codex **無法直連 DB**（機器無 `psql`，且它不讀 `.env` 取憑證），所以它用 materialized
feather 獨立覆核了：2206 檔／2206 distinct symbol／日期範圍／`zero_volume_rows=0`／
`volume_minmax=(1,404000)`／distinct-date 分布，全部與 director 的 DB 查詢一致。
**唯獨「38 檔 raw count = 0」這一項只有 director 的查詢作證**，codex 標記為採納而非獨立驗證。

## 執行權限

**需要使用者裁示採納語義** —— 這個改動把 lending 缺 feather 從 open failure 改成
可通過的 source-side zero-activity 類別，**會解除 T1 阻塞並改變資料 readiness 語義**。
採納後 director 方可自行執行（audit／fixture／接 `coverage_table()`／測試／docs）。

---

# 使用者裁示（2026-08-30）

**採納 Q2 重裁的語義變更**，並指示建置 lending zero-activity audit。

即：lending 缺 feather 若經 audit 證明為「該檔在其可交易期間 raw row 數為 0」，
判為**來源側零活動**（可通過），而非缺料（fail-closed）。
這解除 T1 的 lending 阻塞，並改變資料 readiness 的語義 —— 屬使用者權限，已裁示。

**未被授權的部分**（仍維持禁區）：不放寬 `DAILY_IN_SPAN_MISSING_LIMITS` 對
price/chip/holding/broker 的 0 門檻；不動 A′ holding manifest 的 `applies_to`；
不把 `LENDING_KNOWN_ABSENT` 靜態清單當判準。
