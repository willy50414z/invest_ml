## Why

Trial 29 的 frozen financial candidate 已通過四個內圈基礎條件，但 2022–2023 screen 已燒過，現行 T3 的歷史六面證據又因 H-1 永久不可取得 clean certification，因此不能把這個結果直接升格為正式裁決。現在需要另立 prospective T3-v2：在未來資料尚不存在時先封存候選、執行程式與裁決契約，等固定的新窗完整後只執行一次。

## What Changes

- 建立與 legacy T3 完全分離的 T3-v2 evidence namespace；舊 audit、舊 window 與 H-1 永久保留為 unresolved legacy，不以搬檔、人工具結或放寬 gate 轉綠。
- 以 Trial 29 commit `406fb02` 的五個 LightGBM text models、固定 threshold、16-feature spec、missing policy、universe rule 與執行政策建立不可變 candidate seal；不得 refit、換 feature、調 threshold、換 tier 或依未來 coverage 補位。
- 在任何新 hold-out outcome 存在前建立 cutover artifact，由程式從 cutover 與固定 embargo／交易日規則推導新窗；窗長、尾端處置與一次性執行條件事前鎖定，不得因訊號數或結果延長、縮短或重跑。
- 新增 outcome-blind、因果性的 panel signal producer，只輸出 frozen ensemble 的每日每檔 score、固定 threshold 後的 offered signal、membership 與 next-bar decision time；不得讀 label、`exit_offset`、realised return 或預先挑出 filled trades。以既有 burned screen 只做一次工程 parity 驗證，不把 parity replay 當新試模或確認結果。
- 要求 `invest_lab` 另立並先落地 portfolio-aware pure adjudication seam：同一 judge 對 observed 與 null 完整重放 first-passage exit、10 slots、cash、position uniqueness、sizing 與 calendar equity。現有 `adjudicate_external_signal_pooled` 只能作非 booking diagnostic，不得冒充 Trial 29 portfolio 的正式 T3-v2 verdict。
- 將 candidate seal 轉成正式 verdict artifact contract：pre-holdout policy identity、post-holdout masks、資料／來源／universe fingerprints、逐檔 hash、遠端 storage evidence 與兩 repo clean commit 必須形成可重放的雙向引用。
- 將 MinIO listener、Python uploader dependency、upload environment、遠端 object HEAD/stat、registry availability 與 serial online-FDR booking 分成獨立 fail-closed preflight；任一未通過只產 blocker，不得執行 adjudication 或消耗 alpha。
- 本 change 只完成 judge dependency 驗證、candidate seal、storage、family reservation、cutover 與 `waiting_for_future_holdout`；不讀未來 outcome。未來另案在固定窗與 20-bar tail 完整後，只允許一次 portfolio-aware 正式執行與序列化 booking；零訊號、例外、耐久性失敗或 registry 失敗不得換窗、換模型或自動重跑。
- 明確排除其它 DB table／新 feature family、多模型比較、現有 2024–2026 資料上的 outcome 探索，以及在本 change 內直接執行尚未成熟的未來 T3-v2。

## Capabilities

### New Capabilities

- `prospective-t3-v2-seal`: 定義 candidate seal、machine-derived cutover、新未來 hold-out 與 legacy T3 隔離契約。
- `financial-candidate-signal-replay`: 定義 Trial 29 ensemble 的 deterministic load、因果性 panel scoring、outcome-free offered-signal production 與 portfolio parity gate。
- `durable-external-adjudication`: 定義 portfolio-aware judge dependency、verdict artifact、MinIO/registry preflight、family reservation、未來單次 adjudication／serial booking 與事故終態。

### Modified Capabilities

無。現行唯一 main spec `t1-v2-source-closure` 與 legacy T3 契約均不在本 change 中改寫。

## Impact

- `invest_ml/train/`：新增 T3-v2 seal、cutover/window derivation、ensemble loader、causal portfolio-mask producer、preflight 與一次性 driver。
- `invest_ml/adjudicate/`：接上 outcome-free offered-signal payload、portfolio-aware external adjudication、完整 artifact upload 與 durability attestation；outcome/null/metrics 仍完全由 `invest_lab` 計算。
- `invest_ml/train/ledger.py`：只新增 T3-v2 所需的 sealed identity／事故終態／serial booking guard，不改寫歷史 ledger。
- `notes/t3-v2/`、`evidence/t3-v2/` 與專案文件：保存 cutover、preflight、blocker、run/result 與 source-range 證據。
- 執行相依：本機 MinIO listener 已可連線，但 venv `minio`、upload env 與 `REGISTRY_DB_URL` 仍需在正式 run 前通過 preflight；secret 不得寫入 repo。
- 姊妹 repo `invest_lab`：現行 pooled API 的 independent-event null 不符合 10-slot portfolio estimand，必須另立 `invest_lab` change 實作 portfolio-aware judge、portfolio null 與 booking schema；該 change 未完成前，本 change 必須 fail closed，不能在本 repo 重寫裁判或以假 evidence 繞過。
