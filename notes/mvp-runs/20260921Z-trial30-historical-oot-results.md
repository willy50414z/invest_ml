# Trial 30 historical OOT：terminal execution failure

日期：2026-09-21
Trial ID：`financial-levels-trial30-historical-oot`
試模計數：`29 -> 30`
終態：`execution_failed`
重跑權限：`false`

## 結果

本次沒有可報的回測績效。正式 coordinator 已先 durable 寫入
`outcome_access_started`，之後建立 421 檔來源聯集的 panel、PIT features、frozen model scores 與
first-passage labels；在組合模擬前合併 full-followup mask 時，pandas
`Series.notna().to_numpy()` 回傳 read-only array，in-place `&=` 因而拋出：

`ValueError: output array is read-only`

因此沒有形成 trade ledger、daily equity、raw metrics、四門檻 PASS/FAIL 或 result package。不得把
Trial 29 的數字搬來當 Trial 30，也不得把這次 failure 解讀成策略通過或失敗。

## 不可重跑裁決

Ledger 已依預註冊形成：

1. `preregistered`：`6b15dee7ddaf2af38aa0408aeba36e2f95604a626ce4af795903e481bd41964c`
2. `outcome_access_started`：`0e665f4c970eb86a7a41f58957d8602a50260e94023e0afcfaa70088eac73688`
3. `execution_failed`：`a71174478dcb576def97e23ed60a3327f866269dd42361f1238647a64f4b199a`

Outcome access 已使 `2024-04-01～2026-07-27` 成為
`legacy_window_consumed=true`。依 closed contract，修正 array writability 後仍不得在同一 Trial ID、日期窗或
替代 identity 重跑；後續可用的獨立確認出口仍只有已封存、等待未來資料的 prospective T3-v2。

## 隔離與證據

- Preflight SHA-256：`b687eb5510c07709ce076976909ebfc7a882e6715b41b874efe9c1c2ce1a1905`
- T3-v2 before／after identity：`be2965998fccf34ad214a98ebadc4faa8efc5299cb52c3e0063ae048f064ea79`
- T3-v2 before／after artifact bytes 完全相同；沒有寫入 prospective state、remote verdict 或 registry。
- Failure evidence：[`../../evidence/trial30-historical-oot/terminal-failure.json`](../../evidence/trial30-historical-oot/terminal-failure.json)
- Evidence ledger：[`../../evidence/trial30-historical-oot/events.jsonl`](../../evidence/trial30-historical-oot/events.jsonl)
- `audit_status_at_preregistration=unverifiable`
- `not_a_formal_verdict=true`
- `promotion_eligible=false`
- 無 p-value、無 null replay、無 online-FDR booking。

Array mask 已改為明確 `copy=True` 並加入 regression test，僅防止未來其它工作重犯同一工程錯誤；不授權
Trial 30 retry，也不產生事後 metrics。
