# Trial 28 執行事故結果

日期：2026-09-19

## 結論

Trial 28 已正式花費，但執行終止為 `execution_failed`。帳本保留唯一一組
`started -> execution_failed`，因此試模計數由 27 變成 28；不得覆寫、追加第二個 terminal event，亦不得以
Trial 28 名義重跑。

固定在 pre-fit commit `4c0da560d79ad54b35ac8367aef23f3c4b309913` 的控制流顯示，程序已完成
`prepare_context()` 與 `evaluate_context()`，並越過 `basic_strategy_success == false` 的提前結束分支，之後才在
建立 passing candidate bundle 的參數時失敗。這只能記為
`control_flow_observation="pass_only_branch_reached"`：可知當時記憶體中的布林值為 true，但因數值 payload、模型、
threshold、scores 與 equity curve 都未耐久化，所以不得登記為 `screen_pass_not_verdict`，也不得宣稱已取得四項
gate 的正式數值。

## 根因與耐久狀態

- 根因：CLI 傳入相對 audit path，bundle source manifest 卻對絕對 repo root 直接呼叫
  `audit_path.relative_to(repo_root)`，觸發 `ValueError`。
- Ledger：2 行，SHA-256
  `cb421fb14b406ae7772fe5a5cd3c7d16dd0fe57c196905a747b8bcc4c59568ef`。
- 最終狀態：`decision="not_evaluated"`、`basic_strategy_success=null`、`candidate_frozen=false`。
- 沒有 staging、bundle、completed event 或正式 verdict。
- Machine-readable incident：
  [`20260919Z-trial28-execution-incident.json`](./20260919Z-trial28-execution-incident.json)，incident SHA-256
  `e3952e743f005029d20e3c8df8a9925055953107f67dafd46ddec09467f1f8d5`。

## 後續邊界

相對路徑 bug 已修正並新增 regression test，但修正只保護未來執行，不回溯改寫 Trial 28。因原 process
沒有留下可直接發布的 checkpoint，重新執行相同 fit/evaluation 仍是新的執行；若要做 exact refit，必須由使用者
明確授權新 `trial_id`、以 `28 -> 29` 記帳，並揭露它是在已看見 Trial 28
`pass_only_branch_reached` 後進行的 reproduction，不得冒充獨立確認。
