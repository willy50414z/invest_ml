# T2 預註冊取代 amendment（`20260909Z`）

## 結論

舊 T2 六格序列的狀態由 `preregistered_not_executed` 改為
`superseded_not_executed`，執行入口改由 OpenSpec change
`reopen-mvp-pit-financials` 接手。原矩陣的候選、門檻、順序、轉移與 trial 契約均保留，沒有回寫成新研究設計。

## 執行紀錄查核

以 UTF-8 JSON parser 逐行讀取 `runs/trials.jsonl` 的 15 筆 event，並遞迴掃描
`notes/**/*.json`；排除預註冊矩陣本身後，下列 cell 的結果或 trial event 命中數皆為 0：

- `B1_label_21d_equiv`
- `A0_sector`
- `A1_dividends`
- `A2_fundamentals`
- `A3_chip_ext`
- `C1_timeout_exit`

文字搜尋只在研究說明中找到 `A3_chip_ext` 的既有設計評論，沒有執行結果。故本 amendment 不讀 T2
outcome、不新增或回填 `runs/trials.jsonl`，也不花 trial count。

## 取代理由

舊矩陣會依序搜尋六格並套用四道 select gate；目前研究改為只允許一個 PIT 財務 candidate，策略成功只由
勝率、期望值、累積淨報酬與最大回撤四個基礎條件判斷。新的執行契約與停止語義以
[`openspec/changes/reopen-mvp-pit-financials/`](../../openspec/changes/reopen-mvp-pit-financials/)
為準。
