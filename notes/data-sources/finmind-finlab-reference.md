# 資料來源參考：FinMind × FinLab（長存，免再翻網頁）

> 建立 2026-08-02。目的：把兩個台股付費資料平台的**資料目錄、方案定價、涵蓋範圍、
> 取用方式、我方採購決策**一次記下來，日後要補資料時直接查這裡，不必再逐頁翻官網。
> 價格/tier 以撈取當下官網為準（本檔為 2026-08 snapshot），下載器 config 才是可執行的單一事實來源。

## 0. TL;DR 採購決策

| 決策 | 內容 |
|---|---|
| **分點券商** | 走 **FinLab VIP** —— 2018 起 vs FinMind 只有 2021-06；長歷史才建得起券商行為先驗、跨 regime 驗證。deepseek 評新資料 **EV 第一**。 |
| **借券 / 集保 / 財報全表 / 除權息** | 走 **FinMind Backer** —— 原始、開放 API、**PIT 自己控**（符合生死線）、深歷史；當第二獨立來源跟 FinLab 對帳。 |
| **不要買 FinMind Sponsor** | 若已有 FinLab VIP，Sponsor 唯一理由（分點）已被 FinLab 取代，純浪費 $540。 |
| **策略** | 兩家皆「**訂一個月 → bulk 撈滿 → 降級**」；歷史段一次留底、永不再付費。 |
| **紀律** | 新資料一律照 `execution-plan-2026-08.md` a-priori 閘控（生死線＋online-FDR），資料越多越要防多重測試假綠燈。**更多資料 ≠ 更優模型**；瓶頸是經濟(edge<成本)不是資料量。 |

## 1. 下載器（可執行單一事實來源）

| 平台 | 腳本 | 取用模式 | raw 落地 |
|---|---|---|---|
| FinMind | `invest_lab/scripts/finmind_download.py` | 開放 REST，per-symbol 逐檔 | `<data_root>/finmind/raw/<Dataset>/<symbol>.parquet` |
| FinLab | `invest_lab/scripts/finlab_download.py` | `finlab.data.get(key)` python 套件，per-dataset 整張表 | `<data_root>/finlab/raw/<key>.parquet` |

共同設計：**只落 raw 不清洗**、斷點續傳、`download_manifest.json`（含資料截止日）、token 只從 env/`--token`、`--dry-run` 預覽。`<data_root>` = 既有 `data/`（gitignore），與 DB 來源 `tw_stock/1d/` 分離。

```bash
# FinMind（訂閱後）
export FINMIND_TOKEN=...
python scripts/finmind_download.py --dry-run
python scripts/finmind_download.py --buckets A --limit 20   # smoke
python scripts/finmind_download.py --buckets A B --rate 600 # 正式

# FinLab（訂閱後，需 pip install finlab）
export FINLAB_TOKEN=...
python scripts/finlab_download.py --list      # 先 dump 官方 dataset 目錄 → _catalog.txt
python scripts/finlab_download.py --dry-run
python scripts/finlab_download.py             # 撈 A+B
```

## 2. FinMind

- **官網/文件**：<https://finmind.github.io/tutor/TaiwanMarket/DataList/>、完整參考 <https://finmind.github.io/llms-full.txt>
- **取用**：REST `GET https://api.finmindtrade.com/api/v4/data?dataset=&data_id=&start_date=&token=` → JSON `{status,msg,data[]}`；status=402 表限流。也有 `FinMind` python 套件。
- **方案（2026-08）**：Free / **Backer NT$459** / **Sponsor NT$999** 月費。限流：無 token 300/hr、有 token 600/hr（Backer/Sponsor 更高，官網未列明確數）。
- **tier 分級 = 我們下載器桶 A/B/C**（見下）。

### FinMind 資料集（下載器 `DATASETS`，對照 llms-full.txt）

| 桶 | dataset | tier | 起始 | 說明 |
|---|---|---|---|---|
| **A** | `TaiwanStockTradingDailyReport` | Sponsor | **2021-06-30** | 分點（歷史短，故我們改用 FinLab） |
| A | `TaiwanStockWarrantTradingDailyReport` | Sponsor | 2021-06-30 | 權證分點 |
| **B** | `TaiwanStockSecuritiesLending` | Backer | 2001-05 | 借券成交明細（**fee_rate 欄待驗**） |
| B | `TaiwanStockHoldingSharesPer` | Backer | 2010-01 | 集保股權分散 |
| B | `TaiwanStockBalanceSheet` | Backer | 2011-12 | 資產負債表 |
| B | `TaiwanStockCashFlowsStatement` | Backer | 2008-06 | 現金流量表 |
| B | `TaiwanStockFinancialStatements` | Backer | **1990-03** | 綜合損益全表（最深歷史） |
| B | `TaiwanStockDividend` / `TaiwanStockDividendResult` | Backer | 2003–2005 | 股利/除權息 |
| B | `TaiwanStockShareholding` | Backer | 2004-02 | 外資持股 |
| B | `TaiwanStockPriceAdj` | Backer | 2006 | 還原股價 |
| C | `TaiwanStockPER` / `...InstitutionalInvestorsBuySell` / `...MarginPurchaseShortSale` / `...MonthRevenue` | Free | — | **我們已有，對帳用，預設不撈** |

## 3. FinLab

- **官網/文件**：資料庫 <https://ai.finlab.tw/database/>、定價 <https://ai.finlab.tw/pricing/>、文件 <https://finlab.finance/docs/reference/data/>、分點涵蓋 <https://finlab.finance/data/broker-branch-flow>、FAQ <https://www.finlab.finance/docs/faq/>
- **取用**：`pip install finlab` → `finlab.login(token)` → `finlab.data.get("<key>")` 回傳整個市場的 DataFrame（多為 dates×symbols 寬表；`broker_transactions` 為長表）。**dataset key 命名以官方 `--list`（`finlab.data.search`）輸出為準**。
- **方案（2026-08）**：**VIP 約 NT$749/月**；免費帳戶資料只到 **2021 底**、每日下載上限 500MB。VIP 可下全庫 **~15GB**、900+ 台股 series、截止最新交易日。年費未確認（訂閱前上 <https://finlab.finance/payment> 查）。
- **獨家優勢**：分點 2018 起 + `broker_mapping` 券商對照、策展籌碼/主力衍生指標、含下市完整歷史、tick 逐筆（我們用不到）、多市場（US/KR/JP/HK）。

### FinLab 關鍵資料集（下載器 `DATASETS`；⚠=key 待首次 `--list` 核實）

| 優先 | key | 類別 | 狀態 |
|---|---|---|---|
| **A** | `broker_transactions` | 分點券商（**2018 起**） | confirmed |
| A | `broker_info` ⚠ | 分點 id↔名稱對照 | verify |
| B | `shareholding_class` ⚠ | 集保股權分散（持股分級，週頻） | verify |
| B | `security_lending` ⚠ | 借券餘額/費率 | verify |
| B | `financial_statement:<科目>` / `fundamental_features:<指標>` ⚠ | 財報全表（逐科目展開） | verify |
| B | `price:收盤價`（開/高/低/成交股數同理） | 還原價量（含下市） | confirmed |
| C | `monthly_revenue:當月營收` / `institutional_investors_trading_summary` ⚠ / `margin_transactions` ⚠ | 已有，對帳用 | 部分 verify |

> **首次跑法**：`--list` dump `_catalog.txt` → 用官方 key 字串把上表 ⚠ 項補實 → 更新 `finlab_download.py` 的 `DATASETS` → 正式撈。

## 4. 兩平台對比（我們的需求視角）

| 維度 | FinMind | FinLab |
|---|---|---|
| 分點歷史 | 2021-06 起（短） | **2018 起（長，勝）** |
| 借券/集保/財報 | ✅ 原始、深歷史（財報1990/借券2001） | ✅ 策展版 |
| 策展廣度 | 50+ 原始資料集 | **900+ 策展 series** |
| 取用 | 開放 REST（好 bulk、好自控） | `data.get()` 套件（省事、已策展） |
| **PIT 控制** | **原始、自己對齊（合生死線）** | 已策展/對齊（**需先驗其 PIT**） |
| 含下市/還原價 | 我方已有 3403 檔 | ✅ 完整（助 Phase 1 重建宇宙） |
| 價格 | Backer $459 / Sponsor $999 | VIP ~$749 |

## 5. 待驗 caveat（訂閱後第一件事）

1. **FinMind 借券 `fee_rate` 欄**是否存在（smoke 撈完看 parquet；存 raw 故不管有無都留底）。
2. **FinLab dataset key** 全部以 `--list` 官方輸出核實，尤其 ⚠ 項（集保/借券/財報/法人/融資券）。
3. **FinLab PIT 驗證**：財報公告日、還原價、宇宙 survivorship 是否真 point-in-time —— 否則靜默灌水 edge，違反生死線。
4. **分點量大**：FinLab `broker_transactions` ~GB 級，必要時分年撈、注意記憶體。
5. **raw/derived 分離**：下載器只落 `*/raw/`；PIT 對齊/特徵一律另存 `derived/`，日後需求變了從 raw 重算、不重訂閱。
