# Trial 29 successor parity attempt 2 事前章程

日期：2026-09-20

## 授權與身份

Project owner 已明確表示：「授權建立新的 successor parity attempt」。本章程將該授權限定為
`trial29-successor-parity-attempt-2` 的一次 engineering replay；不授權重跑 attempt 1、重新訓練、正式
prospective 裁決或 infrastructure side effects。

Attempt 2 必須反向綁定：

- Trial 29 frozen bundle commit `406fb029c0b4b357df5105004c858a4aada85825`。
- Attempt 1 seal commit `9c469892fd1ff23b989bfaa0e185d53cc81aba4a`。
- Attempt 1 candidate SHA-256
  `c193cf78cd40dbcf8e88b46fcd2924294f42b8233ed94f6998c318086a4b80da`。
- Attempt 1 terminal incident SHA-256
  `c9676cd9c094aeb753a275583b961cc3aea3479cf9c2d1dfce2934433cc00f98`。
- Judge v2 commit `e7daef9c08901e851b32c80fd87c98b356713c9d`。

## 不可變研究內容

- 五個 LightGBM model bytes與順序不變。
- 16-feature order、threshold `0.4984018225671295`、native NaN policy不變。
- 861-symbol eligibility、年度 `mid_small` membership、next-bar entry、h20/tp10/sl5、10 slots與
  round-trip fee 0.5%不變。
- Burned offered rows、legacy 212 trades、daily equity與raw metrics只讀既有 golden artifacts。
- `counts_as_trial=false`、`refit_performed=false`、`confirmation=false`；試模數維持29。

## 執行順序

1. 在任何新artifact前驗證attempt 1 exact-set與commit。
2. 在不可逆 boundary 前完成offered `ROW_COLUMNS`恢復、closed-schema、market/source/universe/calendar、
   request schema與canonical hash驗證。
3. 發布並read-back `precall/` exact-set。
4. Append `judge_call_committed` 後只呼叫judge v2一次。
5. 逐byte比較212 trades、trade ledger、daily equity與四個raw metrics。

## 唯一合法終態

- 全部bytes一致：`parity_passed`。只代表engineering parity成立，不是正式策略成功。
- 任一byte不同：`candidate_identity_mismatch` terminal。
- Marker後例外或中斷：`judge_execution_failed`／`judge_call_interrupted` terminal。

禁止epsilon、rounding、Decimal、替代oracle、替代judge、第二次judge call或事後修改章程。即使pass，本 change
也不得執行storage upload、family reservation、cutover、prospective outcome或正式FDR booking。
