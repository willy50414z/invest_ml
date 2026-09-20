# Trial 29 successor-v2 burned parity 預註冊

日期：2026-09-20（Asia/Taipei）

## 目的與研究邊界

本輪只驗證同一份 Trial 29 ML executable bytes 能否由 commit-pinned portfolio judge v2
逐 byte 重現既有 legacy oracle。這是 deployment／evidence identity 的工程驗證，不是
Trial 30、不是重新訓練、不是 hold-out confirmation，也不是正式裁決。

固定標記如下：

- `counts_as_trial=false`
- `refit_performed=false`
- `engineering_oracle_only=true`
- `confirmation=false`
- `diagnostic_only=true`
- `prospective_outcome_accessed=false`

## 唯一路徑

1. 先驗證 commit `406fb029c0b4b357df5105004c858a4aada85825` 的五個模型、16 個
   feature 順序、threshold `0.4984018225671295`、native-NaN、eligibility、universe
   與 Trial 29 trial count。
2. 再驗證 commit `e034b223d68ee32718c8e26e7f75efb3c7900e7c` 的舊
   offered scores、legacy trades/equity、v1 result 與 terminal blocker exact-set及 hash。
3. 只允許呼叫 invest_lab commit
   `e7daef9c08901e851b32c80fd87c98b356713c9d` 的
   `adjudicate_external_portfolio_v2` diagnostic path 一次。
4. 不重跑 fit、q99、model selection 或 legacy simulator；legacy oracle只能讀已提交檔案。

## Pass／fail 規則

Pass 必須同時滿足：

- trade count 恰為 212；
- 每筆 `symbol/entry/exit/notional/gross/net` canonical bytes完全相同；
- 每個 daily equity point canonical bytes完全相同；
- `win_rate`、`expectancy`、`net_total_return`、`max_drawdown_magnitude` canonical bytes
  完全相同。

禁止 epsilon、ULP range、rounding、Decimal量化或顯示值相等。任一 byte不同即寫入新
namespace 的 terminal `candidate_identity_mismatch`，停止 storage、reservation 與
cutover；不得修改規則後再跑。全部相同只代表 engineering parity pass，仍不得宣稱
FDR pass、formal verdict 或 prospective confirmation。

## 單次執行與後續

執行前要求 producer 與 invest_lab worktree clean，並取得所有 worktree 共用的
successor coordinator lock。append-only state 在呼叫 judge 前寫入 `parity_started`；若
程序中斷而沒有完整 result，後續執行必須停止，不得猜測前次是否已使用 burned oracle。
只有 `parity_passed` 才能依序進入 infrastructure preflight、remote attestation、同一
`base_research_lineage=trial29::prospective-t3-v2` 的唯一 reservation 與 calendar-only
cutover。本 change 最遠只能到 `waiting_for_future_holdout`。
