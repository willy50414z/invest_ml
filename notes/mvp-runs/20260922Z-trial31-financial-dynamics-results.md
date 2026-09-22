# Trial 31 財務動態模型結果

執行身份：`financial-dynamics-trial31`，試模計數 `30 -> 31`。正式 one-shot run 已從 commit
`d4217a82157cea4b12e83a5b52e6d90ac5ba4b32` 完成，ledger 終態為 `completed_pass`。

## 結論

Trial 31 通過使用者指定的四個基礎條件，但結果只能記為
`screen_pass_not_verdict`：2021 select 與 2022–2023 diagnostic screen 都是已觀察過的開發窗，
因此 `independent_confirmation=false`、`not_a_formal_verdict=true`、`promotion_eligible=false`。
本結果不會替換 Trial 29 prospective T3-v2 serial 1，也沒有 p-value 或 FDR booking。

| 基礎條件 | Trial 31 | 門檻 | 結果 |
|---|---:|---:|---|
| 勝率 | 50.2513% | > 40% | PASS |
| 每筆淨期望值 | +1.4640% | > 0 | PASS |
| 累積淨報酬 | +29.0112% | > 20% | PASS |
| 最大回撤幅度 | 13.9785% | < 30% | PASS |

共有 199 筆交易。Feature matrix 為 2,041,578 rows × 28 columns、861 symbols；select q99
threshold 為 `0.5021762699546708`。五個固定 seed LightGBM model bytes、trade ledger、daily equity、
threshold、raw metrics 與 manifests 均已進 closed exact-set package。

## 與 Trial 29 的描述性比較

比較只讀取 Trial 29 frozen result，沒有重新 fit baseline。

| 指標 | Trial 29 | Trial 31 | 差異 |
|---|---:|---:|---:|
| 勝率 | 48.5849% | 50.2513% | +1.6664 pp |
| 每筆淨期望值 | +1.3868% | +1.4640% | +0.0771 pp |
| 累積淨報酬 | +29.1707% | +29.0112% | −0.1595 pp |
| 最大回撤幅度 | 11.8668% | 13.9785% | +2.1118 pp（較差） |
| 交易數 | 212 | 199 | −13 |

財務動態欄沒有明顯抬高整體報酬天花板：淨報酬幾乎與 Trial 29 相同，回撤反而增加。可保留的正面訊號是
勝率與單筆期望值小幅改善；但這些只是同一 burned screen 上的描述性差異，不能拿來宣布增量有效。

## 診斷值（不能改變四條件決策）

- CAGR 14.4354%；1% 壓力成本 CAGR 8.7031%。
- `fill_ratio=20.9034%`，`U_offered=0.49115`，118 個有效日的 daily Spearman 為 `0.01606`。
- 2022：190 trades、淨報酬 +29.8822%、勝率 51.0526%。
- 2023：9 trades、淨報酬 −0.6706%、勝率 33.3333%。

因此年度穩健性仍弱，且 q99 內 outcome rank alignment 幾乎為零。Trial 31 雖通過基本 screen，並沒有
解決「績效主要集中在 2022、2023 樣本極少」的核心限制。

## 耐久證據

- Outcome-blind audit：[`../../evidence/trial31-financial-dynamics/audit.json`](../../evidence/trial31-financial-dynamics/audit.json)
- Exactly-once ledger／preflight：[`../../evidence/trial31-financial-dynamics/execution/`](../../evidence/trial31-financial-dynamics/execution/)
- Result package manifest：[`../../evidence/trial31-financial-dynamics/execution/result-package/manifest.json`](../../evidence/trial31-financial-dynamics/execution/result-package/manifest.json)
- Package manifest SHA：`4dafe79cd61cd7d7e2a9e90a020314e0bf9cea49f1ec7bc1fa3a16cb99ad6659`
- T3-v2 before／after root SHA：均為 `be2965998fccf34ad214a98ebadc4faa8efc5299cb52c3e0063ae048f064ea79`

## 下一個合法動作

不再用相同欄位、相同舊窗重跑或微調 Trial 31。Trial 29 prospective T3-v2 繼續等待 boundary 後的正式
sessions；Trial 31 若要升格，也必須另立未來、當下尚不存在的 hold-out，而不是再從既有 2022–2023
結果選欄、調參或換模型。
