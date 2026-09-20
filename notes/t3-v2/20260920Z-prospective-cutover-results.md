# Prospective T3-v2 cutover 結果

日期：2026-09-20

## 結論

Trial 29 frozen candidate 的 preparation 已依序完成 dependency、successor parity、storage／registry
preflight、candidate durability、family reservation 與 cutover durability，append-only state 終態為
`waiting_for_future_holdout`。這不是正式裁決；沒有讀 prospective outcome、沒有呼叫正式 judge、沒有
產生 p-value，也沒有 booking。

## 不可變身分

- Candidate SHA-256：`0d78e28f514e1a5db597d1033be1f9b64adb2665e50dfbdad1a4b3b64be2dd27`
- Cutover seal SHA-256：`4eead46fa3180d19b01e44f272433d3213834fed0040a3a992c29e716da80a5d`
- Stable lineage：`trial29::prospective-t3-v2/v1`
- Reservation：`extpf::trial29::prospective-t3-v2::r1`，serial 1
- Judge：`invest_lab@e7daef9c08901e851b32c80fd87c98b356713c9d` v2
- Successor parity result：`36b13f2b803d0a965770c7734f4e7961940866b76c954b2fe66fcb97f922afce`

## 真實 infrastructure evidence

- 9090 API health與9091 Console皆成功。
- `storage` extra只加入 MinIO client；未加入 langgraph／httpx。
- Bucket access、disposable put、stat、下載後 SHA-256與cleanup全過。
- Candidate remote exact-set共17個物件；cutover package共4個物件；兩者皆逐檔驗size與下載後SHA-256。
- Registry migration／connection／reservation API全過；prior denominator為空，沒有NULL、alias或family conflict。
- Evidence只保存狀態、數量、object key與hash，不保存credential或DB URL。

## 未來窗

Burned equity calendar共有467個正式session；扣掉固定20-session follow-up後，decision-session count
機械固定為`N=447`。Reservation committed UTC date次日再加一個calendar month得到boundary
`2026-10-21`。Start是boundary當日或其後第一個正式TWSE session；end是從start起第447個session；
其後還要完整累積20個session tail。

目前future calendar尚不足，所以`start`、`end`、`tail_end`都為`null`，
`outcome_access_permitted=false`。未來不得依signal count、coverage或結果換窗。

## 下一步

只等待正式TWSE sessions自然累積。Decision window與20-session tail全部完成後，另立future execution
OpenSpec change，消費已封存handoff，僅允許一次judge（B=10,000、seed=29、one-sided
`net_total_return`）與同bytes的upload／booking reconciliation。任何zero signal、source/PIT缺口、family
conflict或outcome access後例外都必須留下terminal incident，不得換seed、模型、窗或自動重跑。
