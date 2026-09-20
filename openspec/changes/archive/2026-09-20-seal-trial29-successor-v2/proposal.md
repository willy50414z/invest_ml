## Why

> **Status：`terminal-superseded`。** 本 change 的原 identity 已終止為
> `parity_execution_ambiguous`，18 個未執行項目永久保留為未完成，不得續跑或追溯勾選。
> 後繼工作分別由
> [`run-trial29-successor-parity-attempt-2`](../2026-09-20-run-trial29-successor-parity-attempt-2/proposal.md)
> 與 [`prepare-prospective-t3-v2`](../2026-09-20-prepare-prospective-t3-v2/proposal.md) 以不同 identity／namespace
> 完成；後繼成功不構成本 change 完成。

Trial 29 frozen ensemble 已在 2022–2023 burned screen 通過四個基礎條件，且 portfolio judge v1 重現相同 212 筆交易；目前 terminal blocker 只來自不同浮點運算順序造成的 byte mismatch。模型、資料與 features 不需要重做，但既有 `prepare-prospective-t3-v2` candidate 已依法終止，不能原地放寬或重開，因此需要新的 successor candidate identity，綁定獨立的 byte-stable judge v2。

## What Changes

- 建立 Trial 29 successor-v2 candidate；逐 byte 沿用 commit `406fb02` 的五個 LightGBM models、16-feature order、threshold、native-NaN policy、861-symbol eligibility、`mid_small` membership rule與10-slot portfolio policy。
- 明訂 successor-v2 是 deployment／evidence identity 更新，不是重新 fit、不是新 ML trial、不是新 feature/model variant；trial count 保持 29。
- 永久保留舊 candidate、`candidate_identity_mismatch` result/blocker 與 OpenSpec 進度，不覆寫、不改判、不從未完成的 v1 family 取得新 alpha。
- 只接受 `invest_lab` 新增、commit-pinned 的 portfolio judge v2；若 v2 API/schema/commit、v1 immutability 或 golden tests任一不符即 fail closed。
- 在任何 storage／reservation／cutover 前，先以既有 burned input 執行唯一一次 successor engineering parity；仍要求 212 trades、trade ledger、daily equity 與四個 raw metrics byte-exact，禁止 tolerance。
- parity 通過後才延續原 prospective 準備鏈：MinIO／registry 真實 preflight、candidate remote attestation、同一統計 family 的唯一 reservation、machine-derived future window與 `waiting_for_future_holdout`。
- 不新增資料或 features，不重抓 FinMind，不把 2022–2023 當 confirmation，也不在本 change 讀 prospective outcome或執行正式 verdict。

## Capabilities

### New Capabilities

- `trial29-successor-v2-identity`: 定義不重新訓練、不增加 trial count的 successor candidate seal、舊 terminal identity隔離與同一統計 family lineage。
- `trial29-successor-v2-parity`: 定義對 byte-stable judge v2 的單一路徑 burned golden replay、嚴格停止條件與通過後的 prospective preparation handoff。

### Modified Capabilities

無。

## Impact

- `invest_ml/adjudicate/portfolio_contract.py`：新增 judge v2 closed contract與 landed commit pin；v1 常數保留供歷史 evidence 驗證。
- `invest_ml/train/t3_v2_candidate.py`、`t3_v2_parity.py` 與 successor modules：建立全新 schema／namespace／lineage，不覆寫現有 evidence。
- `evidence/t3-v2-successor/`、`notes/t3-v2-successor/`：保存 dependency、candidate、parity、preflight、reservation與 cutover evidence。
- storage、registry 與未來 execution 仍由原 T3-v2 的 fail-closed 原則約束；只有 byte-exact parity通過才可有副作用。
- 外部依賴：`invest_lab/add-byte-stable-portfolio-judge-v2` 必須先完成、測試通過並提供 clean commit。
