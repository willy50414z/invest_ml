# Trial 28 股利缺值 owner ruling 與 readiness GO

日期：2026-09-19
性質：outcome-blind readiness／預註冊交接，不計入試模

## 裁示

- `9103/9105` 保留在固定 eligibility universe；因股利來源無法穩定更新，`div_cash_yield` 維持 native
  NaN，不排除標的、不補值，也不消費 Goodinfo 的無 PIT 金額列。
- `2305` 由 project owner 明確裁示固定研究窗內未發放股利，分類為 user-attested zero event。
- 裁示只根據來源可維護性與資料事實，不讀 outcome；完整 identity 綁定在
  [`../../evidence/trial28_goodinfo_dividends/user-ruling.json`](../../evidence/trial28_goodinfo_dividends/user-ruling.json)。

## Outcome-blind readiness

- Decision：**GO**
- Membership／retained／structural-zero excluded：931／861／70
- Dividend：846 positive、13 attested-zero、2 retained-NaN、0 missing-source-identity
- `9103/9105` 仍在 retained set；所有 segment、seed、screen 與 portfolio 共用同一 eligibility set
  `21fb0429b48325d112ad3a06c71739265a981202a41c5a6ce880043b5928cf6a`。
- Full T1 evidence bytes/SHA 未變；full T1 狀態仍為 `no_go_unchanged`。
- 沒有 outcome access、fit、score、ledger append、DB mutation 或 feather mutation；試模數仍為 27。

Machine-readable evidence：
[`../../evidence/trial28_financial_eligibility_user_ruling/`](../../evidence/trial28_financial_eligibility_user_ruling/)
（readiness file SHA `d59f10349c64b8d87a6af20a23ad52b291f2f98054c720181a01c2c02e3acae0`，
internal audit SHA `29bf201ca729f056fb9c9fb2275050448cc60325c1675a672839908b27766325`）。

## Preregistration 與 handoff

GO 後已在任何 fit／started event 前建立並驗證：

- `preregistration-trial28-financial-levels.md`
- `preregistration-trial28-financial-levels.json`
- `preregistration-trial28-financial-levels-amendment.json`
- `trial28-financial-eligibility-handoff.json`

Handoff decision=`go`、counts_as_trial=`false`，SHA
`2bb6b79ac5d749973c9de2612278669343c28a5ab7e8a8f9fac51fa1d8af3cb8`。

正式 `execute_once` 尚未執行：driver 會要求 pre-fit 工作樹乾淨；目前 repo 有既存未提交變更，不能
繞過此 gate 或在未經使用者處理版本狀態前啟動 trial 28。
