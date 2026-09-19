# Trial 29 財務候選精確重現結果

日期：2026-09-19

## 結論

Trial 29 已完成，四個基礎條件全部通過，終態為
`completed + screen_pass_not_verdict + basic_strategy_success=true`。試模計數由 28 變成 29。

這是 Trial 28 發生發布事故後的 exact reproduction，已事前揭露 Trial 28 曾到達
`pass_only_branch_reached`；因此結果不是獨立確認、clean hold-out、正式裁決或 booking，也不自動授權 T3-v2。

## 四個唯一成功條件

| 條件 | 實際值 | 門檻 | 結果 |
|---|---:|---:|---|
| 勝率 | 48.5849% | > 40% | PASS |
| 每筆淨報酬期望值 | +1.3868% | > 0 | PASS |
| 累積淨報酬率 | +29.1707% | > 20% | PASS |
| 最大回撤幅度 | 11.8668% | < 30% | PASS |

唯一 portfolio 共 212 筆成交；CAGR 14.5103%、1% 壓力成本 CAGR 8.3521%、fill ratio 20.68%，
均只作 diagnostics，沒有參與成功位元。

## 穩健性限制

- 2022 切片有 202 筆交易、淨報酬 +29.05%。
- 2023 切片只有 10 筆交易、淨報酬 +0.09%、勝率剛好 40%；跨年證據很弱。
- q99 內 daily Spearman 僅 +0.00635，`U_offered=0.50415`；排序 diagnostics 幾乎沒有改善。
- 評估窗 2022-02-01～2023-12-31 已被舊研究線反覆觀察，且本次已知 Trial 28 的 pass-only branch；不可把本結果當未見資料確認。

## 耐久證據

- Pre-fit commit：`76e92cc4c49ddcf7ec56bef0410b79b17e4e1816`，執行時 `dirty=false`。
- 資料矩陣：2,041,578 rows、16 columns、861 symbols，SHA-256
  `a267b02f83f95907cb5cf6bc0b5e419980b45c646572f54c6596ec6182b53bd6`。
- Ensemble threshold：`0.4984018225671295`。
- Candidate bundle：`notes/mvp-artifacts/financial-levels-trial29-reproduction/`。
- Bundle manifest SHA-256：`c0c8ca1008794878494414c7c04d5734098518b03104fe4e8b49872741e9792b`。
- Bundle commit：`406fb029c0b4b357df5105004c858a4aada85825`。
- Ledger：`notes/mvp-runs/financial-screen-events.jsonl` 中合法的 Trial 29
  `started -> completed`；Trial 28 的 `started -> execution_failed` 保持不變。

## 下一步

不得在這個已燒 screen window 上以多 worktree 同時調參或加 feature。下一階段應另立 OpenSpec change，
把候選視為已凍結，只規劃 prospective T3-v2：新的未來 hold-out、完整 producer/schema/mask/source-range
契約、artifact uploader 與正式裁決入口。其它 DB feature blocks 若要測試，應另開封閉 trial family，不能與本候選混成確認。
