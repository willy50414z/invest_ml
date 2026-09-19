# Prospective T3-v2 preparation：portfolio judge dependency blocker

日期：2026-09-19

## 結論

OpenSpec `prepare-prospective-t3-v2` 已完成第一階段的三項工作：Trial 29 唯讀 baseline、portfolio judge
closed request/response contract，以及真實姊妹 repo capability preflight。Trial 29 bundle 與 commit
`406fb029c0b4b357df5105004c858a4aada85825` 完整一致；本輪沒有 refit，也沒有讀取 prospective outcome。

`invest_lab` commit `a2adca0efb0f57d783b96b8c0fb1878c0a95f55a` 尚未提供下列 exact-set：

- `adjudicate_external_portfolio` pure judge；
- portfolio-aware within-day rank-preserving null；
- closed request schema；
- family reservation；
- portfolio booking；
- 對應的獨立 OpenSpec change。

因此 preparation 正確停在 `invest_lab_portfolio_judge_unavailable`。不得 fallback 到
`adjudicate_external_signal_pooled`，也不得繼續 parity、storage、family reservation 或 cutover。

## 已封存證據

- [`../../evidence/t3-v2/trial29-baseline.json`](../../evidence/t3-v2/trial29-baseline.json)：
  11 個 declared files、12 個實體檔、五個 model bytes、16-feature order、threshold 與 ledger／文件對帳。
- [`../../evidence/t3-v2/invest-lab-dependency-report.json`](../../evidence/t3-v2/invest-lab-dependency-report.json)：
  姊妹 repo 六項 capability 的 machine-readable preflight。
- [`../../evidence/t3-v2/blocker.json`](../../evidence/t3-v2/blocker.json)：
  hash-bound blocker 與禁止 pooled fallback 的下一步契約。

## 下一個合法動作

先在 `invest_lab` 另立並落地 portfolio-aware judge OpenSpec change；完成後重跑本 preflight。只有 capability
exact-set 與跨 repo contract tests 全部通過，才可繼續本 change 的 coordinator lock 與 candidate seal。
