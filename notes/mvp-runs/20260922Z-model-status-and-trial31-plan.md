# 模型現況、2028 時間閘與 Trial 31 計畫

日期：2026-09-22

## 結論

**不是所有模型都要等到 2028 年才能測試。** 約 2028 年的等待只適用於已封存的 Trial 29 候選，要取得不受既有研究污染的 prospective 正式裁決；新的資料假說與 ML 模型現在就能開發、訓練及做 diagnostic backtest。

目前最合理的雙軌安排是：

1. Trial 29／T3-v2 完全凍結，等待未來正式交易日自然累積。
2. 立即執行獨立的 Trial 31，使用財報 66 個原始欄位中 Trial 29 尚未使用、且已事前鎖定的財務動態欄位；結果先定位為開發性 screen，不冒充獨立確認。

## 為什麼大約要到 2028

Prospective T3-v2 的 boundary 是 `2026-10-21`。`boundary` 不是績效門檻，而是新 hold-out 可開始累積的時間分界：boundary 以前的 outcome 都視為已被研究流程接觸，不能再當乾淨確認資料。

封存契約要求：

- 447 個正式 TWSE decision sessions；
- 再加 20 個 sessions，讓最後一筆決策也有完整 first-passage outcome tail；
- 合計需從 boundary 起形成 467 個正式 sessions。

以台股一年約 240～250 個交易日粗估，467 個 sessions 約需 1.9 年，因此大致落在 **2028 年下半年**。確切 `start`、`end`、`tail_end` 必須由屆時已存在的正式 TWSE date-only calendar 算出；現在不能猜日期、縮短視窗或以價格資料出現日替代正式交易日。

## 現有模型與證據等級

| 項目 | 結果 | 可以怎麼解讀 | 不能怎麼解讀 |
|---|---|---|---|
| Trial 29 | 勝率 48.5849%、期望值 +1.3868%、累積淨報酬 +29.1707%、最大回撤 11.8668%；四條件全過 | 目前唯一可行的開發候選 | 不是獨立確認、不是 booked verdict |
| Trial 30 | `execution_failed`，沒有 trade ledger 或績效 | 證明 historical OOT 執行路徑曾啟動並暴露工程錯誤 | 不能沿用 Trial 29 數字，也不能把它算成策略通過或失敗 |
| T3-v2 | 候選與 boundary 已封存，等待 467 個正式 sessions | 是 Trial 29 的合法 prospective 出口 | 不能提前讀 outcome、縮窗、換模型或重設 family |
| Trial 31 | 勝率 50.2513%、期望值 +1.4640%、累積淨報酬 +29.0112%、最大回撤 13.9785%；四條件全過 | 新財務動態候選通過開發性 screen | burned-window 結果，不是獨立確認或 booked verdict |

Trial 29 的主要限制是 2023 年只有 10 筆交易，全年淨報酬約 +0.09%，而 q99 內 daily Spearman 只有 +0.00635；因此其整體 +29.17% 幾乎由 2022 貢獻，跨年度穩健性仍弱。

## 哪些「新欄位」其實已經測過

Trial 29 的 16 欄為 11 個價量欄，加上：

- `fund_roe`
- `fund_net_margin`
- `fund_revenue_growth`
- `fund_debt_to_equity`
- `div_cash_yield`

借券、集保、分點欄位雖未進 Trial 29 finalist，但 2026-09-02 已在 train 2015–2020／select 2021 做過內圈 A/B：

- `broker_net_norm` 在 train 段有效覆蓋為 0%；
- `lending_fee` 有效覆蓋只有 9.9%；
- 公平共同行列對照中，加入 lending／holding 等新來源沒有可分辨增益；
- 特徵越寬，select lift 反而由 price+chip 的 +0.4626% 降至 all-minus-broker 的 +0.1836%。

所以它們不是「因為不知道 DB 有資料而漏掉」；它們是已盤點、已做過初篩，且有資料時段／增益問題。本輪不重複消費試模額度。

## Trial 31 使用哪些尚未進模型的欄位

DB／Feather 已確認有 40 個財報數值欄與 26 個財務比率欄，兩表各 119,211 rows、`announce_date` 無空值、自然鍵無重複。Trial 31 不會把 66 欄全部丟進模型再從 outcome 挑勝者，而是事前固定下列 12 欄：

| 經濟軸 | 新特徵 |
|---|---|
| 獲利能力／品質 | `fund_roa`、`fund_gross_margin`、`fund_operating_margin` |
| 成長幅度 | `fund_op_income_growth`、`fund_net_income_growth` |
| 現金與償債 | `fund_cash_flow_ratio`、`fund_interest_coverage` |
| 槓桿 | `fund_debt_ratio` |
| 公告後季度變化 | `fund_roe_qoq_delta`、`fund_gross_margin_qoq_delta`、`fund_operating_margin_qoq_delta`、`fund_debt_ratio_qoq_delta` |

這 12 欄會接在 Trial 29 的 16 欄後，形成固定 28 欄模型。季度差分只在前後期相距 60～120 日、period end 嚴格遞增且公告順序因果時建立；否則維持 native NaN。所有財務值仍以 `announce_date <= decision_time` backward as-of，再統一 `shift=1`。

## Trial 31 執行契約

- Trial ID：`financial-dynamics-trial31`，試模計數 `30 -> 31`。
- 單一模型家族：Trial 29 同參數 LightGBM、seeds 1～5、機率算術平均。
- Train：2015-01-01～2020-12-31。
- Select：2021-01-01～2021-12-31，只在此計算 q99 threshold。
- Diagnostic screen：2022-02-01～2023-12-31。
- 交易：10 slots、next-bar entry、TP 10%、SL 5%、20 sessions、來回成本 0.5%。
- Missing policy：財務 native NaN，不補 0／中位數，不因局部缺值排除股票。
- 成功條件只有四個：勝率 >40%、期望值 >0、累積淨報酬 >20%、最大回撤幅度 <30%。
- CAGR、年度切片、交易數、fill ratio、stress cost 與 rank alignment 只作 diagnostics，不增設 gate。
- Outcome access 後若失敗，記為 terminal `execution_failed`，禁止重跑。

2022–2023 已被既有研究反覆觀察，因此 Trial 31 的結果只能回答「這個封閉假說在既有開發窗是否值得保留」，不能回答「未來是否確定有效」。

## 完成狀態與下一步

Outcome-blind audit 已 GO，唯一正式 run 已完成 `screen_pass_not_verdict`；完整數值與限制見
[`20260922Z-trial31-financial-dynamics-results.md`](./20260922Z-trial31-financial-dynamics-results.md)。
不再以相同舊窗調整或重跑 Trial 31。Trial 29 的 prospective T3-v2 同時維持等待，且本次執行前後
root SHA 完全相同；Trial 31 若要取得正式確認，也必須另立未來 hold-out。
