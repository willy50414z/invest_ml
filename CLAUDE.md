# invest_ml — 專案指南（Agent 啟動必讀）

## 這個專案是什麼

`invest_ml` 是 `invest_lab` 的**平行研究子項目**，走**第二條、data-driven 的研究路徑**。

- **`invest_lab`（姊妹 repo）**：hypothesis-driven。拿市面上的熱門交易策略，用 v3 pipeline
  嚴謹證偽（first-passage outcome + matched-N null pool + online-FDR）。
- **`invest_ml`（本 repo）**：data-driven。不套用既有策略，而是**從資料本身反過來問「有沒有
  可行的交易策略」** —— 用機器學習模型去產生進出場訊號。

兩條路徑**平行、獨立、互補**，但**共用同一個裁判**（見下）。

## 最重要的一條規則：生成歸 ML，裁決歸 invest_lab

本 repo 只負責決定「**在哪裡進出場**」。報酬怎麼算、跟什麼比、算不算贏，**全部由 `invest_lab`
說了算**。這是為了讓兩條路徑的數字 apples-to-apples、有共同裁判。

| 東西 | 誰算 | 用什麼 |
|------|------|--------|
| 買賣點（entry/exit 布林 mask） | **本 repo** | `invest_ml.feature` + `invest_ml.train` 模型 |
| 每筆交易結果（`return_pct`） | **invest_lab** | `compute_outcomes`（first-passage） |
| 績效指標（PF／勝率／Sharpe／MDD） | **invest_lab** | `compute_metrics` |
| baseline／null（隨機進場對照） | **invest_lab** | `build_return_pool` + `matched_n_pvalue` |
| 裁決（p 值 → FDR） | **invest_lab** | `matched_n_pvalue`（＋外層 `bh_fdr`／`online_fdr`） |
| 模型的**輸入**特徵 | **本 repo**（可重用 invest_lab 指標當積木） | `invest_ml.feature` |

**絕對不要**在本 repo 重寫 outcome／null／metrics —— 那是 invest_lab 的單一事實來源，重寫會讓
兩條路徑失去共同裁判。

## 生死線（唯一的硬約束，違反就前功盡棄）

> **ML 訓練/選模所看的資料段，與拿去裁決的資料段，必須切開。**

matched-N null 問的是「同一段裡隨機進場的報酬」。如果模型正是在**同一段**上被訓練成去最大化那件
事，null test 就被污染，FDR 會給假綠燈。守法：

1. **時間切分**：train/select 段與 adjudicate（hold-out）段時間軸不重疊，留 embargo 緩衝。
2. **全樣本統計禁區**：正規化／特徵縮放／標籤閾值**只能用 train 段擬合**，hold-out 段套用凍結參數。
   （時序 ML 最常見的靜默漏水點。）
3. **finalist 先凍結成 artifact**（模型檔＋訊號序列＋元資料）**再**交給 invest_lab 裁決 ——
   凍結在先、hold-out 裁決在後，天然切開 train/adjudicate。
4. **試模計數**：本 repo 私下試的每個模型都要記錄；拿去裁決的若不只一條，必須進 invest_lab 的
   online-FDR 帳本，否則就是靜默 multiple testing。

## 目錄結構

```
invest_ml/
  feature/     ML 專屬特徵工程（正規化、資料修剪、標籤生成、lag/交互項）—— 你自己顧洩漏紀律
  train/       多模型驗證（LightGBM / XGBoost / …＋超參搜尋），內圈快速迭代，產出凍結模型 artifact
  adjudicate/  薄 wrapper：model_name → 生 entry/exit mask → 呼叫 invest_lab 純裁決入口；data/ 事實資料匯入工具
```

- **內圈（快、亂）**：`train/` 一晚跑 N 個變體、看 feature importance、砍特徵。自由，零 v3 儀式。
- **外圈（慢、正式）**：只有 finalist 凍結後，才進 invest_lab 裁決。

## 怎麼呼叫裁判（核心 API）

invest_lab 提供**純裁決入口**（繞過 candidate 窮舉；model 不是 v3 的窮舉指標）：

```python
from research_workflow_v3.engine import adjudicate_external_signal

result = adjudicate_external_signal(
    df,                       # OHLCV，UTC DatetimeIndex + close 欄
    entry_mask,               # pd.Series（index 對齊 df）—— 模型說進場的地方
    horizon="24h",
    adjudicate_range=("2024-06-01", "2024-12-31"),  # = ML 的 hold-out
    seed=7,
    direction="long",         # 或 "short"
    signal_id="lgbm_v3",      # provenance 標籤，只記錄不執行
    exit_mask=None,           # 選填；有 exit/TP/SL 就走 exit-managed
)
# result: {p_value, observed_mean, n, null_mean/std, metrics, outcomes, ...}
```

過/不過的判定是 **p 值 + FDR**；`metrics`（PF/Sharpe）是給人看的參考，不是 gate。
本 repo 的 `adjudicate/` wrapper 負責把 `model_name → mask` 解析好再呼叫它，讓 invest_lab
永遠不 import 任何 ML runtime。

## 指標要建在哪裡

判準：**「一個 v3 hypothesis-driven candidate 有沒有可能拿這個指標當 operand？」**

- **通用市場原語**（RSI、MA、ATR、funding、籌碼）→ 建在 `invest_lab.indicators`（既有共用 lib），
  兩條路徑共用一份、**免費繼承 point-in-time 因果安全**。本 repo `from invest_lab.indicators import ...`。
- **ML 專屬特徵工程**（z-score、lag、交互項、target-encoding）→ 留 `invest_ml.feature`，洩漏自己顧。

輸入特徵**不碰裁決**（裁判只看 mask + 價格），所以放哪裡是 DRY 方便問題，不是正確性問題。

## 依賴

- `invest-lab[adjudication]`（editable path 依賴，見 `pyproject.toml` 的 `[tool.uv.sources]`）——
  只拉 numpy/pandas/pyarrow/pydantic，**不含 langgraph/psycopg/minio**。
- ML 棧（lightgbm/xgboost/optuna 等）是本 repo 自己的重依賴，與 invest_lab 隔離。

## 文件維護（後續每次變更都要同步）

專案文件在 `docs/`（主索引 `docs/README.md`）＋ `notes/`（研究流水帳）。**任何後續變更都必須同步更新相關文件**：

- 改程式碼/模組 → 更新對應 `docs/`（提案→`01`、資料→`02`、指標→`03`、特徵→`04`、模型→`05`、測試→`06`）。
- 新的未解問題／缺料／既有問題進展 → 記到 `docs/07-缺料與阻塞問題.md`（**未解問題的唯一權威來源**），
  並同步 `docs/README.md` 的**待辦 TODO list**；**已解決的直接移除、不留存**（歷史見 git log）。
- 跑完實驗/裁決 → 更新該支線 `notes/**/results.md` 與 `docs/06`。
- 文件與程式碼/`notes/` 有出入時，以程式碼 + `notes/` 為準。

## 設計來源

完整決策紀錄見 invest_lab 端 design doc：
`~/.gstack/projects/willy50414z-invest_lab/20260722-design-ml-signal-path.md`
（2026-07-22 office-hours 定案：獨立 repo + 套件依賴、生成/裁決分離、生死線、純裁決入口）。
