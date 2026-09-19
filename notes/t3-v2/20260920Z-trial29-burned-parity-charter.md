# Trial 29 burned-window 工程 parity 章程

狀態：事前封存，尚未執行 parity replay。

## 唯一目的

本次只使用已燒過的 2022–2023 screen 作工程 oracle，驗證 frozen Trial 29 五模型 composite policy、outcome-free producer 與 `invest_lab` portfolio judge 是否重現同一個候選。它不計新 trial、不提供獨立確認、不形成正式 verdict，也不授權讀取 prospective T3-v2 outcome。

## 唯一路徑

- Candidate：Trial 29 bundle commit `406fb029c0b4b357df5105004c858a4aada85825`。
- Judge：`invest_lab@28b0905bfc165cf9f0637123d982192e047d6d61` 的 `adjudicate_external_portfolio`。
- Features：固定 11 個 price features 加 5 個 PIT financial level features，native financial NaN。
- Ensemble：五個 model text bytes 依 seed 1→5 作 arithmetic mean。
- Threshold：`0.4984018225671295`。
- Portfolio：long、10 slots、next-tradeable-bar close、h20／TP10%／SL5%、same-bar stop-first、exit→mark→entry、來回成本 0.5%。
- Universe：既有 frozen 2022／2023 `mid_small` membership 與 861-symbol financial eligibility intersection；不補位。

## 驗收與停止條件

legacy oracle 固定為 212 trades。新 judge 必須在 trade count、每筆 symbol／entry／exit／notional、daily equity bytes 與四個 raw metrics 全部相同，才可追加 `parity_passed`。

任一差異即追加 terminal `candidate_identity_mismatch` 並停止。禁止為追平而調整 fee、tie-break、terminal/missing policy、threshold、window、membership、feature 或 producer；差異只能作為無法延續此候選 identity 的證據。

## 禁止事項

- 不 refit、不重算 q99、不比較任何 variant。
- 不使用 parity 結果挑模型、threshold、tier 或 window。
- 不建立 family reservation、不消耗 alpha、不 booking。
- 不讀未來 prospective decision window 或 20-session tail 的 label、return、outcome 或績效。
