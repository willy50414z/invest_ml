# T2 trial matrix 預註冊

> 狀態：**已被取代且從未執行（`superseded_not_executed`）**。`20260909Z` 以程式掃描
> `runs/trials.jsonl` 與 `notes/**/*.json`，六個 T2 cell 的執行紀錄皆為 0；完整證據與取代理由見
> [`t2-preregistration.amendments/20260909Z-superseded-not-executed.md`](./t2-preregistration.amendments/20260909Z-superseded-not-executed.md)。
> 下列原始候選、門檻、順序與 trial 契約全部保留為歷史，不得再作為執行入口，也不增加 trial count。

## 目的與邊界

T2 的目的是用 select-only 比較，產出唯一 finalist 候選，再交給 T3 做單次 hold-out verdict。這份文件
先把比較清單、kill criteria、finalist 選法與記帳契約寫死，避免看過結果後才決定「我們其實試了哪些」。

硬邊界：

- T2 matrix 只碰 train/select；hold-out 只留給 T3，不能被用來選 feature、label 或 exit。
- 本預註冊不跑訓練、不產生 select 數字、不呼叫 `adjudicate_*`、不呼叫 `book()`。
- flat round-trip 0.5% 成本慣例沿用 `docs/01`：`net@0.5% = observed - 0.005`，是獨立經濟 gate，
  不進 matched-N p 值。
- embargo 按較長 horizon 設；現行 30D embargo 不重開討論。
- `tried` 不作為額度語義；額度只看 TrialLedger taxonomy。

機械版 matrix 在 [`t2-preregistration.matrix.json`](./t2-preregistration.matrix.json)。Markdown 是研究契約；
JSON 是未來 driver 可讀的執行清單。兩者若有出入，T2 開跑前必須先修正並按「改計畫」規則記帳。

## 軸與順序

T2 不是全因子展開，而是 **B → A → C 序列疊加**。每一步只有一個目前勝出者；挑戰者過四道 gate 才
成為下一步基礎，失敗的 block 永久退出，不在後面悄悄帶回。

| 順序 | cell | 軸 | 挑戰者 | 基準 | 記帳 |
|---|---|---|---|---|---|
| 1 | `B1_label_21d_equiv` | label horizon | `21D-equivalent train / 21D adjudicate` | `10 bars train / 21D adjudicate` | `inner_metric.kind="select"` |
| 2 | `A0_sector` | feature block | `+sector` | booked price+chip | `inner_metric.kind="select"` |
| 3 | `A1_dividends` | feature block | `+dividends` | 目前勝出者 | `inner_metric.kind="select"` |
| 4 | `A2_fundamentals` | feature block | `+fundamentals` | 目前勝出者 | `inner_metric.kind="select"` |
| 5 | `A3_chip_ext` | feature block | `+chip_ext`（lending + holding + broker 合併） | 目前勝出者 | `inner_metric.kind="select"` |
| 6 | `C1_timeout_exit` | exit | 純 timeout | TP 0.06 / SL 0.03 | `inner_metric.kind="select"` |

C 軸**必定跑一次**。即使 B/A 全部失敗，`C1_timeout_exit` 仍然會對完整 status quo 跑，因為「TP/SL 是否
真的加值」是對既有 booked 策略本身也成立的獨立問題。

## Baseline 與 identity

T2 的 status quo 是 `lgbm_pc_modreg_v3` recipe：

- recipe：`invest_ml/train/finalist_pc_modreg.py`
- label：`make_labels(horizon=10, tp=0.06, sl=0.03)`
- adjudicate horizon：`21D`
- exit：TP `0.06` / SL `0.03`
- split：train `2015-01-01`–`2020-12-31`，select `2021-02-01`–`2021-12-31`
- universe：`universe/tw_long_tb_v1.json`
- universe fingerprints：`members_sha256=4827d34defdf8f60235afeb49645e1f6c28825c87977a8aa5d38f9319d95647f`，
  `combined_sha256=a7c2cda6ad3d091a6ebd274c1669c7edae96c57413a1671bfc96c34c7d59965b`

既有文件稱 booked recipe 為 18 個 price+chip 欄位；目前 `price_chip_feature_spec()` 的機械 spec tuple
是 16 個 `Feature`（其中 `chip_passthrough` 會展開成 `margin_usage`、`short_to_margin`、
`inst_trend_days` 三個有效輸出欄）。所以 matrix 同時記：

- `effective_feature_names`：人與 driver 要看到的完整有效欄位。
- `spec_feature_names` + `feature_spec_id`：機械 identity；`feature_spec_id()` 對 `FeatureSpec` 內容雜湊。

v3 booked artifact bytes 已消失，不能用模型檔 sha 釘住 baseline；T2 只能用 recipe 路徑、split、
universe 指紋、feature spec identity 與 ledger 歷史事實釘住 status quo。

## B 軸：label horizon

現況的不對齊是 `10 bars train / 21D adjudicate`。這可以是「早期訊號，交給 21D first-passage 裁決」
的設計，但不能預設合理，所以 T2 必須同列 `B1_label_21d_equiv`。

`21D-equivalent train` 的 bar 數尚未在本文件內計算；這是 T2 第一筆 select trial 之前的前置算術，
不是 trial，且不得看任何 select/hold-out 結果。計算方法已凍結：

1. 使用 `universe/tw_long_tb_v1.json` 的 300 檔成員。
2. 只用 TRAIN 段 `2015-01-01`–`2020-12-31` 的 price bar。
3. 逐檔計算「每個交易日到其後第 21 個曆日之間隔幾根 bar」。
4. 取全樣本中位數，四捨五入成整數，作為 B1 的 `HORIZON_BARS`。
5. 入檔時必須同時記錄 `universe_file`、`members_sha256`、`combined_sha256`、TRAIN range、
   計算時間/commit，以及 `verify_universe_data()` 是否通過。

若 B1 失敗，T2 保留 `10 bars / 21D` 不對齊；artifact 的 label spec 必須寫出哪一道 gate 失敗與實際數字，
作為保留不對齊的理由。

## A 軸：feature blocks

A 軸錨點是 B 軸結束後的目前勝出 label spec，feature 從 booked price+chip 開始。A0 先獨立檢查 sector，
因為序列疊加的錨點必須不劣於 booked；否則後續「相對目前勝出者」的小幅改善鏈可能整條通過，finalist
卻比 status quo 差。

| block | cell | 經濟假說 | 設計決定 |
|---|---|---|---|
| sector | `A0_sector` | 同產業相對強弱/動能可能捕捉橫斷面資金輪動。 | A0 過才讓後續 A1–A3 疊在 price+chip+sector；A0 死則 sector 永久退出。 |
| dividends | `A1_dividends` | 除權息前後可能有可預期價格漂移，股利政策也可能帶資訊。 | feature 數最少，先花最低複雜度的一格。 |
| fundamentals | `A2_fundamentals` | ROE、淨利率、營收成長、負債比補上 price/chip 看不到的公司體質。 | 只在 A1 決定後疊加；A1 死則不把 dividends 帶進 A2。 |
| chip_ext | `A3_chip_ext` | 借券成交/費率、集保大戶、分點主力是更細緻的籌碼流向代理。 | lending/holding/broker 合併一格；T1 all-source gate 要三者同時收斂，拆成三格只會多花額度。 |

這些是假說，只回答「為什麼值得花 trial 問」；不能 override kill criteria。

## C 軸：exit 與成本

C0 status quo 是 TP `0.06` / SL `0.03`。C1 挑戰者是純 timeout：`exit_mask=None`、
`take_profit=None`、`stop_loss=None`，只在 horizon 到期時出場。

成本不是另一組拿來調的超參；T2 統一用 flat 0.5% round-trip 作為獨立 gate。若日後要改成本模型或
比較其它成本假設，必須走「改計畫＝新 trial」規則。

## Kill criteria

每一格挑戰者都必須同時滿足四道 gate，缺一即砍：

| gate | 門檻 | 語義 |
|---|---|---|
| 統計關 | `select_p < 0.05` | select-only pooled matched-N 顯著 |
| 樣本數關 | `select_n >= 1000` | 避免小樣本偶然勝出 |
| 成本關 | `select_net_at_0.5 > 0` | `observed - 0.005`；獨立經濟 gate，不進 p 值 |
| 增量關 | `select_net_lift >= +0.10pp` | 相對目前勝出者的淨改善 |

`0.05`、`1000`、`+0.10pp` 是本預註冊新訂的 T2 policy。`net@0.5% > 0` 來自既有 flat 0.5%
成本慣例。成本關與增量關都不進 matched-N p 值。

每格跑完必須把四個實際數字、四道 pass/fail、`kill_decision`、基準數字與下一步轉移寫進同一個
trial 的完整 snapshot。

## 唯一 finalist 選法

finalist 是序列跑到尾端的目前勝出者，沒有「事後在存活者裡挑最好看」這一步。

機械規則：

1. 從 booked `price_chip + 10bar label + TP/SL` 開始。
2. B1 過就更新 label 為 `21D-equivalent train`；不過就保留 `10bar label`。
3. A0 過就把 sector 放入目前 feature state；不過就讓 sector 永久退出。
4. A1/A2/A3 逐格疊加；每格過才保留該 block，不過就永久退出該 block 並繼續下一格。
5. C1 必跑；過就把 exit 改成純 timeout，不過就保留 TP/SL。
6. 最後的 feature state + label state + exit state 是唯一 finalist。

若 B/A/C 全失敗，finalist 就是完整 status quo；這是合法 T2 結論，artifact 必須列出每格是哪道 gate 沒過。

## TrialLedger 記帳契約

每一格都是 select trial，`inner_metric.kind` 必須是 `"select"`。未來 T2 driver 對每一格用兩段式記帳：

```python
trial = ledger.record(
    model_class="LGBMClassifier",
    feature_spec=<cell feature spec>,
    train_range=TRAIN,
    select_range=SELECT,
    inner_metric={"kind": "select", "cell_id": "<cell_id>", "status": "started"},
    notes="T2 matrix cell <cell_id>: select-only dry started",
)
trial_id = trial.trial_id
```

跑完後用同一個 `trial_id` append 完整 snapshot：

```python
ledger.record(
    trial_id=trial_id,
    model_class="LGBMClassifier",
    feature_spec=<cell feature spec>,
    train_range=TRAIN,
    select_range=SELECT,
    inner_metric={
        "kind": "select",
        "cell_id": "<cell_id>",
        "status": "completed",
        "select_p": <float>,
        "select_n": <int>,
        "select_net_at_0.5": <float>,
        "baseline_net_at_0.5": <float>,
        "select_net_lift": <float>,
        "kill_decision": "pass" or "fail",
    },
)
```

若執行失敗，也用同一個 `trial_id` append `status="failed"` 與原因。started 佔位即花額度；中途失敗不得
假裝沒試過。這裡的 `status` 是 `inner_metric.status`，不是 Trial 頂層 `status`。

A0 的 lift 基準是 booked 模型的 select 數字；該基準數字必須隨 A0 trial record 一起寫入，不另開
trial_id。

## 改計畫規則

看過任何 T2 select 結果後改 matrix，等於一次新的 select trial。改計畫時必須：

1. 新增 `notes/t2-preregistration.amendments/<UTC timestamp>-<slug>.md`，記錄改前/改後 matrix sha256、
   已看過哪些結果、改動理由、作者與時間。
2. 在 `runs/trials.jsonl` 以單一 snapshot 記錄 `inner_metric.kind="select"`、
   `cell_id="matrix_revision"`、`status="completed"`、`revision_reason`、`old_matrix_sha256`、
   `new_matrix_sha256`。
3. 修改後的 matrix 才能被未來 driver 使用；不能直接覆蓋成「看起來本來就這樣」。

若是在任何 select 結果出現前修正 typo 或欄位缺漏，仍要留下 git diff；是否記 trial 取決於是否已看過 T2
結果。一旦看過結果，任何會改變候選集合、門檻、順序、轉移、label/feature/exit/cost 定義的修訂都算新 trial。

## T2 開跑前置條件

T2 第一筆 `inner_metric.kind="select"` 之前，三件事必須都解掉：

1. **T1 未通過**：`docs/07` 的 L-2 仍列 `lending` 14 檔 in-span 缺 502–1770 根、`holding` 15 檔缺
   103–108 根。正式 T1 all-source coverage gate 未通過前，不得啟動 T2。
2. **G0 未收斂**：`docs/07` 的 G0 仍列 broker materialize 未閉合，frozen universe broker coverage
   尚未達 300/300。T2 正式結論與 T3 booked verdict 必須等 G0。
3. **兩筆 legacy unclassified trial 的 additive audit 必須已套用**：`runs/trials.jsonl` 裡
   `f5ec4d7770c3` 與 `dde917bf5209` 必須維持沒有 `inner_metric.kind`（不得追溯改寫），但需由
   `annotate_audit(disposition="holdout_look_legacy")` 追加裁決。T2 起跑前必須先呼叫
   `multiple_testing_spent()`；若仍 raise 點名 unknown，就停下升級，不能把未知額度當 0。

這三條不是 T2 matrix 的一部分；它們是 T2 第一筆 select trial 的起跑 gate。
