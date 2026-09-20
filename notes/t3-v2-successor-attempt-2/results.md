# Trial 29 successor parity attempt 2 結果

## 結論

2026-09-20 的獨立 attempt 2 已完成，terminal status 為 `parity_passed`。這是 engineering
parity，不是正式 hold-out verdict，也沒有啟動 prospective outcome、storage upload、family
reservation 或 cutover。

- Pre-call checkpoint：`bf55ee7f4833de8273b6f19c6c7a4db97f96bd67`
- invest_lab judge：`e7daef9c08901e851b32c80fd87c98b356713c9d`
- Candidate SHA：`c193cf78cd40dbcf8e88b46fcd2924294f42b8233ed94f6998c318086a4b80da`
- Result SHA：`36b13f2b803d0a965770c7734f4e7961940866b76c954b2fe66fcb97f922afce`
- State：`identity_sealed -> preflight_passed -> judge_call_committed -> parity_passed`

## Byte-exact gate

Legacy golden 與 judge v2 replay 都是 212 trades；以下四項逐 byte 比對全部通過：

- `trade_count=true`
- `trade_ledger=true`
- `daily_equity=true`
- `raw_metrics=true`

Replay 與 golden 的 raw metrics 完全相同：

| 指標 | 值 | 使用者基礎條件 | 結果 |
|---|---:|---:|---|
| 勝率 | 48.5849% | > 40% | 通過 |
| 期望值 | +1.3868% | > 0 | 通過 |
| 淨報酬率 | +29.1707% | > 20% | 通過 |
| 最大回撤 | 11.8668% | < 30% | 通過 |

這些數值只證明 byte-stable judge 能精確重現 Trial 29 已凍結的
`screen_pass_not_verdict`；不構成新的模型績效、獨立確認或正式投資裁決。

## 邊界驗證

- `counts_as_trial=false`，試模數維持 29。
- `refit_performed=false`，沒有重訓或改 feature／eligibility／missing policy／portfolio policy。
- `formal_verdict=false`。
- `prospective_outcome_accessed=false`。
- `infrastructure_side_effects=false`。
- Attempt 1 的 `parity_execution_ambiguous` 封存未被修改或重放。

通過只解除 portfolio-aware judge 的工程 parity 前置；依預註冊，本 change 到此停止。任何
storage、reservation、machine-derived future window 或 prospective execution 都必須在後續獨立 apply
中依原本 T3-v2 準備契約執行。
