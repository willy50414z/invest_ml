# 20260919Z Trial 28 財務資格 outcome-blind dry-run

> 後續狀態：本檔保留首次 NO-GO 歷史。Project owner 後續凍結 `9103/9105=retained-NaN`、
> `2305=user-attested-zero`，重跑已 GO；現行結果見
> [`20260919Z-trial28-owner-ruling-readiness-results.md`](./20260919Z-trial28-owner-ruling-readiness-results.md)。

## 結論

**NO-GO，且不計入試模。** `public.financial_statements` 與 `public.financial_ratios` 已足以建立
Trial 28 的固定財務來源資格集合；真正剩餘的 blocker 是 retained set 內 `2305`、`9103`、`9105`
三檔缺 dividend source identity。不得用排除三檔、補零、改窗或移除 feature 規避。

本輪沒有讀 outcome、沒有 fit/score、沒有建立 preregistration amendment 或 handoff、沒有 append
ledger，也沒有修改 DB、feather 或 full T1 active pointer。試模數維持 27。

## 實測結果

| 項目 | 結果 |
|---|---:|
| `mid_small` membership union | 931 |
| 財報 retained | 861 |
| `structural_zero_coverage` excluded | 70 |
| 財報 legal matched periods | 35,194 |
| DB／Feather conflicts | 0 |
| Dividend `positive_events` | 846 |
| Dividend `attested_zero_events` | 12 |
| Dividend `missing_source_identity` | 3 |

Segment retained/excluded 為 train 696/62、select 287/13、screen 450/10。完整 exact sets 與每檔
reason/effective span 在 [`../../evidence/trial28_financial_eligibility/eligibility.json`](../../evidence/trial28_financial_eligibility/eligibility.json)。

## TEJ 與 FinMind 判讀

`/data/tmp/TEJ_合併財務報表_單季.csv` 是 UTF-8 BOM、795 欄、6 列，僅含 2026 Q1–Q2；可驗證
licensed parser/schema，但落在研究窗 `[2013-08-19, 2024-01-01)` 之外，不能補歷史 coverage。
財報本身已通過 DB／Feather exact reconciliation，因此重新購買財報資料不是解鎖 Trial 28 的必要條件。

原 membership 的 22 個 missing dividend feathers 中，18 檔可由唯讀 repeatable-read DB observation
區分為研究窗零事件，4 檔缺 source identity；套用固定財報 eligibility 後，其中 6 個 zero-event 與
`6586` 落在 70 檔 structural-zero excluded，故 retained set 最終為 12 zero-event＋3 missing。

## 唯一合法下一步

針對 `2305/9103/9105` 取得可重放證據：

1. authoritative source-side negative attestation；
2. 研究窗內外皆能重放、帶來源身分的 dividend event rows，且有不晚於事件日的
   announcement/approval PIT availability；
3. 經證實且 hash-bound 的 canonical alias mapping。

取得後重跑同一個 outcome-blind readiness。只有 GO 才能在 ledger lock 內建立 Trial-28-specific
amendment/handoff；在此之前不得啟動 Trial 28。

### 2026-09-19 Goodinfo 補料批次進展

公司主檔確認 `2305=全友`（不是 TDR）、`9103=美德醫療-DR`、`9105=泰金寶-DR`。已新增
`invest_ml.data.goodinfo_dividends`，可將
`StockDividendSchedule.asp?STOCK_ID=<company_id>` 的人工瀏覽器實頁 HTML 批次轉成 gap-only feather
與 immutable sidecar。契約保存原始 bytes／URL／issuer／完整 header/raw rows／parser identity／SHA，
股東會日加一日作保守 PIT；缺股東會日、issuer 不符、欄位漂移、duplicate、component sum 衝突或
Cloudflare challenge 都 fail closed。batch 不寫 DB、不覆蓋既有 MOPS feather。

2026-09-19 已取得 `/data/tmp/9103.html` 與 `/data/tmp/9105.html`。實頁使 parser 再補上三個實際相容性：
Goodinfo 正常頁也含 challenge precursor script、現行表頭改為「股利發放／所屬期間」、
二位數西元日期，且 `tblDetail` 可能缺 `</table>`。八項 parser/publish 測試均通過。

實頁結果不足以 materialize：

- `9103`：研究窗內有 2020、2021、2022 三筆現金股利，但股東會日與公告日均空。
- `9105`：研窗內有 2014 兩筆、2015、2016 共四筆權息，但股東會日與公告日均空。
- `2305`：操作者確認真的無資料，但尚無成功載入的 exact-issuer 頁或 authoritative source-side
  negative attestation，故口頭確認不能補零。

除權息日是事件日，不能冒充事前 availability。batch 因此正確 fail closed，沒有寫 DB／
feather、沒有重跑 readiness，NO-GO 與 trial count 27 不變。下一個合法輸入是 `9103/9105` 的
announcement/approval PIT 來源，及 `2305` 的來源側 zero attestation。

## 證據與驗證

- Machine-readable artifacts：[`../../evidence/trial28_financial_eligibility/`](../../evidence/trial28_financial_eligibility/)
- Goodinfo source audit：[`../../evidence/trial28_goodinfo_dividends/source-audit.json`](../../evidence/trial28_goodinfo_dividends/source-audit.json)
- Readiness SHA：`e6e9b4a1c58ab248105e4d0e384321b4e8595277317a59af3c36736763e96ed2`
- Eligibility artifact SHA：`dd1460f2efd05bad9166d40afdb67c04e44c7f66048c0a6a3c4c1c316883cab6`
- Dividend report SHA：`824688d0efd4535e6318439b6bec26673295f546d7f0cdbc9b56257e14d85c0c`
- Full T1 六份 baseline evidence bytes/SHA 前後一致：`true`
- 指定整合測試：`110 passed`
