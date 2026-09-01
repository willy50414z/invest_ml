# 裁決紀錄：跨市場的同期間資料使用，算不算消耗 hold-out（2026-09-01）

**來源**：codex plan_reviewer，session `cao-invest-ml-director-20260901c`。
**請求檔**：scratchpad `q-xsmom.md`（未進版控）。
**director 已逐條回檔案驗證**：codex 引用的 `file:line` **全部屬實**；
**Q3 的最壞情境經 director 實測後不成立**，見下。

---

## 觸發事實

使用者執行 invest_lab registry 唯讀全表匯出後（見 `1f51ecc`），director 試著把它放進
`invest_ml/train/t3_registry_export.json`，`artifacts` 面立刻判 **violation**，
整體 `status` 從 `unverifiable` 掉到 `violation`。觸發點：

```
rows.4.spec_json.date_splits.train = ["2021-01-01", "2024-06-30"]
overlap = ["2024-04-01", "2024-06-30"]
```

那是 **xs_momentum**（binance USDT 永續，200+ 加密貨幣對，無任何台股）的 train 段。

## Q1 — 跨市場算不算消耗？→ **否**（採納）

**判準：同一市場／同一預測任務的資料資訊集。**

codex 明確排除另外三種判準，理由值得留存：

- **不採「同一批 bar」**——過窄。同市場的替代標的或市場指數也可能洩漏。
- **不採「同一段日曆時間」**——同期新聞、總體資料、任何其他研究都會被無限擴張成污染。
- **不採「同一個研究者的知識」**——同上，且**不可稽核**。

生死線要防的是 finalist 曾依據**待裁決市場**的同段結果訓練或選模，導致模型對同一段
matched-N outcome 過度最佳化（`CLAUDE.md:33,35,36`）。xs_momentum 用不同資產、不同市場、
不同標的，**不能僅由日期重疊推論台股模型看過台股 hold-out**。

**推翻條件**：若出現證據顯示 xs_momentum 的結果／特徵／市場判讀曾被用來選擇 invest_ml 的
台股特徵、門檻、方向、模型或 finalist，或該 batch 實際含有台股資料。

## Q2 — `artifacts` 面怎麼處置？→ **(a) 接上人工具結表**（採納）

具結要綁定：export 檔案雜湊、typed locator、值的 digest、batch identity、
`market.exchange`、完整 pairs／資料源，以及「未被用於台股選模」的理由。
**內容或路徑漂移就失效**；未具結前維持 violation／fail-closed。

明確否決另外兩案：

- **不採 (b) 機械按 `market.exchange` 分流**——那會把**市場辨識錯誤變成靜默假 clean**。
  （這正是 R1a-3a 剛修掉的那一類病：`_normalized_schema_path` 的字串碰撞。）
- **不採 (c) 把 export 移出掃描路徑**——只會讓證據逃出 inventory，沒解決語義，反而製造盲區。

現行 `allowed_types`（`holdout_audit.py:1547-1551`）只收 `reports`／`notes`／`code_windows`，
`artifacts` 要新增進去；未分類與 stale row 一律 fail-closed 的既有模式可直接沿用。

## Q3 — 反事實：若採「跨市場也算」→ **不建議移窗**；**且 codex 的最壞情境不成立**

codex 的推論：宣告範圍不等於實際消耗（A 組已證），所以不能只憑 `date_splits` 縮窗；
應找出**最後一個實際使用的 bar**再加一個月 embargo。它假設最壞情況是吃到 `test` 宣告的
2026-06-30 → 新起點 2026-08-01 → **晚於現行終點 2026-07-27，候選窗完全不存在**。
它自評 medium 並註明「實際 consumption 尚未讀取」。

**director 已讀取，最壞情境不成立**：

```
experiments/xs_momentum/reports/xs-momentum-run1/train_ladder_outcomes.parquet
rows = 53406,  event_time: 2021-01-01  ->  2024-06-23
```

實際只消耗到 **2024-06-23**，`valid`（2024-07-01~2025-06-30）與 `test`（2025-07-01~2026-06-30）
**從未被消耗**。所以反事實下的代價是起點移到 **2024-07-24**
（最後觸及日 +1 日 +1 個日曆月，`holdout_audit.py:1944-1955` 的既有慣例），
窗口縮短約三個半月，**不是消失**。

**這不改變 Q1 的結論**（跨市場不算消耗，因此不需要移窗），但把反事實的真實代價記下來，
以免日後有人拿「窗口會消失」當成不能重新檢討這條判準的理由。

## Q4 — `registry` 面維持 `unverifiable`？→ **同意**（採納）

`research_line` 是 **family identity**，不是帶 interval 語義、資料雜湊與 bar 數的 provenance。
完整匯出排除了「漏查其他列」的疑慮，卻同時確認唯一 booked external signal 沒有可驗證的
`data.range`——依三態契約這是**「查不到」不是 clean**。

要變 clean 的條件：registry 原生保存結構化 `data.range`／`sha256`／`n_bars`，
或提供 append-only、hash-bound 的追溯 attestation，精確綁定 registry row、原 artifact／outcomes
與實際使用區間；scanner 還須驗 export schema、全表 query scope、row counts 與 export hash。
**僅從 batch 名稱解析年份不夠。**

本 repo 其實已有正確的 provenance 形狀（`provenance.py:193-212` 的 `hash_holdout()` 回傳
`{'sha256','n_bars','range'}`，`AdjudicationManifest.data` 明定為其輸出，`:254`）——
**問題是跨過邊界時掉了**（`external_signal_ledger.py:135-144` 組 `spec_json` 時沒帶 range）。

---

## 落地

- Q1 採納：xs_momentum **不**構成 hold-out 消耗，**不移窗**。
- Q2 採納：`artifacts` 面要接人工具結表，併入 **R1a-3a-2** 的範圍（產品程式碼，走 inner graph）。
- Q4 採納：`registry` 維持 `unverifiable`，已記於 `1f51ecc`。
- **移窗與否始終是使用者裁示**，本紀錄只記錄「依現行判準不需要移」。
