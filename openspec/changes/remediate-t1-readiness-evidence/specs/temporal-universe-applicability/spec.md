## ADDED Requirements

### Requirement: Frozen membership 與時間適用性必須分離
系統 SHALL 保留 frozen universe 300/300 accounting，並以獨立 temporal applicability manifest 表示每個 symbol 在 readiness/train/select window 的生命週期狀態；非適用 symbol 不得從 universe identity 或 load accounting 消失。

#### Scenario: 全窗無交易交集
- **WHEN** 獨立 listing/delisting evidence 證明 frozen member 與指定 window 無交易生命週期交集
- **THEN** 系統將該 member 標為非適用但仍計入 300/300 accounting，且最多允許後續產生 qualified pass

#### Scenario: 只有 price feather 旁證
- **WHEN** 系統只有該 symbol 的 first/last price bar，且該事件不在 2026-09-02 已裁示的上市 7 筆／下市 10 筆 exact set
- **THEN** 系統必須標為 `unverifiable` 並阻塞，不得推論未上市或已下市

#### Scenario: 消費已裁示的 price breakpoint
- **WHEN** listing event 的 symbol、event type、event date 與 `notes/listing_master/爭議標的盤點.md` 固定的 17 筆 exact set 完全一致，且 provenance、旁證與 source digest 均可驗證
- **THEN** 系統可將該事件作為 temporal applicability evidence，但 readiness outcome 最多為 `qualified_pass`

#### Scenario: Price breakpoint 集合漂移
- **WHEN** 任一 `price_breakpoint` 多列、少列、改日、改事件型別或缺少逐檔旁證
- **THEN** manifest 必須 NO-GO，不得部分採用或自動擴充集合

### Requirement: Applicability manifest 必須 hash-bound 且雙向完整
系統 SHALL 綁定 universe name/member count/members hash、所有評估 windows、source snapshot、候選 exact-set、每筆 classification、evidence locator 與 evidence SHA-256；producer 與 consumer 都 MUST 驗證 schema、hash 與雙向 exact-set。

#### Scenario: Evidence bytes 漂移
- **WHEN** 任一 listing/source evidence 的現地 SHA-256 與 manifest 不同
- **THEN** consumer 必須 fail closed，且不得沿用舊 classification

#### Scenario: 多一筆或少一筆 member
- **WHEN** manifest 的 member/classification exact set 與 frozen universe 或機械候選不同
- **THEN** manifest 必須判定為 NO-GO，不能部分消費

### Requirement: Source applicability 必須按 symbol/source/window 判定
系統 SHALL 以 evaluation window、獨立 symbol lifecycle 與可證明 source-availability interval 的交集作為 coverage denominator，並區分 `applicable`、`source_not_started`、`zero_activity_attested`、`missing_or_incomplete` 與 `unverifiable`。

#### Scenario: Source 在下市後才開始
- **WHEN** evidence 證明 symbol 的交易生命週期先結束，source coverage 之後才開始
- **THEN** 系統只將無交集 interval 標為 `source_not_started`，不得將它記為資料完整或從 universe 移除

#### Scenario: Source 有適用交集但沒有資料
- **WHEN** symbol lifecycle、source availability 與 evaluation window 有交集，但沒有完整 source rows 或零活動具結
- **THEN** 系統必須回 `missing_or_incomplete` 或 `unverifiable` 並阻塞

### Requirement: 資料來源可行性不得讀 outcome
listing/source feasibility 與 manifest producer SHALL 不得 import、讀取或呼叫 label、exit、realised return、portfolio、CAGR 或 hold-out outcome；外部憑證與秘密 MUST NOT 寫入 artifact。

#### Scenario: 獨立證據不可取得
- **WHEN** outcome-blind source feasibility 無法覆蓋必要 exact set
- **THEN** 系統寫 machine-readable blocker並停止，不詢問 fallback、不擴大已裁示的 `price_breakpoint` exact set、不進 T1-v2 canonical run
