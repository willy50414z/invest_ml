## Context

Trial 29 的 frozen bundle 已固定五個 LightGBM model bytes、16 欄 feature order、ensemble threshold
`0.4984018225671295`、財務 eligibility set、`mid_small` PIT 流動性規則，以及 q99／10 slots／20-session
first-passage portfolio policy。其 train/select/screen 分別為 2015–2020、2021、2022-02～2023-12；最後一段
已被多輪研究與 Trial 28 pass-only branch 暴露，因此只能支持 `screen_pass_not_verdict`。

Repo 曾為 legacy T3 指定 `2024-04-01～2026-07-27`，`code_windows`與`notes`目前為 clean，但歷史
trials／reports／artifacts／registry缺少可回溯證據，整體 audit為`unverifiable`。本 change接受這個已知
限制，將該區間只用作一次性的 practical historical OOT；結果不得宣稱為 clean certified hold-out，亦不得
改寫已封存、從`2026-10-21`開始的 prospective T3-v2。

## Goals / Non-Goals

**Goals:**

- 在 outcome access 前凍結 Trial 30 identity、日期、資料規則、成功條件與輸出 exact-set。
- 直接載入 Trial 29 bundle，不 fit、不重算 threshold，以相同 PIT feature與portfolio語義評估較晚期間。
- 只跑一個模型、一個 universe rule、一個日期窗與一組成本政策，產生可重播且不可覆寫的 raw metrics。
- 用使用者指定的四個基礎條件作唯一成敗判準，並保留 audit evidence level與逐年 diagnostics。
- 保證 Trial 30 對 prospective T3-v2 candidate、reservation、state、future window與remote namespace零寫入。

**Non-Goals:**

- 不把 Trial 30 包裝成 online-FDR verdict、booking、正式 T3或實盤 promotion。
- 不比較 feature、threshold、模型、tier、slots、成本、日期或 seed變體。
- 不延伸 train/select、不 refit Trial 29、不依 2024–2026 outcome修補資料或 coverage policy。
- 不因結果失敗而在同一窗開 Trial 31；後續研究必須另立新資料或新預註冊。

## Decisions

### 1. 以獨立 Trial 30 lineage消費這次 outcome look

Trial identity固定為`financial-levels-trial30-historical-oot`、trial count `29 -> 30`，並以獨立的
append-only ledger記錄`preregistered -> outcome_access_started -> completed_pass|completed_fail|execution_failed`。
只有 outcome access前的preflight可以反覆執行；一旦 durable寫入`outcome_access_started`，任何失敗都會
形成terminal event，不得重新計算。

替代方案是把它當 Trial 29補充報告；這會隱藏一次新的 outcome look，故不採用。

### 2. 直接驗證 frozen bundle，不重建或重訓模型

執行器重用`load_composite_policy()`驗證 committed Trial 29 bundle與全部SHA-256，並額外綁定
prospective candidate seal SHA `0d78e28f…dd27`作為來源身份。不得呼叫fit API；五模型輸出只做既定算術
平均，使用原始numeric threshold與feature順序。

替代方案是以相同參數重新 fit 到2023；這會產生不同模型且把 screen變成train，無法回答 frozen candidate
是否延續，故不採用。

### 3. Window固定，最後20-session follow-up不足的offer一律事前排除

資料與screen邊界固定為`[2024-04-01, 2026-07-27]`。沿用 Trial 29 的
`entry_next_bar_first_passage/v2`及`eligible_for_full_followup`：每筆offer必須有下一個可交易entry bar與完整
20-session follow-up；靠近右界而不足follow-up的offer不進交易集合，不能以terminal-fill或縮短horizon補齊。
報告必須同時揭露scored、threshold-pass、shifted、full-followup、in-tier與filled counts，避免把尾端排除
誤認為模型沒發訊號。

Universe依每個評估年之前一整年`price.value`均值排名151–450，再與 frozen 861-symbol financial eligibility
set交集，不沿用2023成員、不因缺資料補位。財務欄只允許`announce_date <= decision_time`的PIT值。

### 4. 使用既有 deterministic portfolio simulator，不呼叫正式 judge/booking

Trial 30重用與 Trial 29相同的single q99／10-slot simulator、0.5% round-trip fee、5% stop、10% take-profit與
20-session horizon，輸出trade ledger與daily equity。它不執行B=10,000 null、不計p-value、不呼叫
`book_external_portfolio`；這可直接回答四個經濟門檻，同時避免把diagnostic run混入正式FDR family。

### 5. 四個raw gate是唯一決策，diagnostics不能改判

以未四捨五入raw values嚴格判斷：`win_rate > 0.40`、`expectancy > 0`、
`net_total_return > 0.20`、`max_drawdown_magnitude < 0.30`。四項全真才是`completed_pass`；任何一項為假即
`completed_fail`。CAGR、逐年結果、trade count、fill ratio、daily rank correlation與壓力成本只作說明，
不得升降級。

### 6. 結果先形成immutable package，再更新文件

正式輸出先寫入同一檔案系統的temp directory，逐檔hash與fsync後atomic rename。Closed exact-set至少包含
preregistration identity、source manifest、membership、offered scores、trade ledger、daily equity、raw metrics、
gate evaluation與manifest。既有相同package可read-back；任何不同bytes或額外檔案都fail closed。

文件必須明載`historical_oot`、`audit_status_at_preregistration=unverifiable`、
`legacy_window_consumed=true`、`not_a_formal_verdict=true`與`promotion_eligible=false`，不可只摘錄PASS數字。

Trial 30開始讀取outcome後，holdout audit必須如實把新driver／result evidence判為該窗已被使用；不得以
`no_spanning_interval`或documentation分類將真實data-load／selection-use簽成clean。這可能使legacy audit從
`unverifiable`升為`violation`，是預期且誠實的結果，不是需要修掉的測試失敗。

### 7. T3-v2以before/after exact-set與hash證明零干擾

Preflight凍結`evidence/t3-v2-prospective/`的完整relative-path／size／SHA-256 manifest；執行完成或失敗後重算
並要求逐byte相同。Trial 30不得讀取future execution outcome namespace、不得修改reservation或呼叫
prospective coordinator。若before/after不一致，Trial 30記`execution_failed`並停止，但不得自動回復或覆寫
T3-v2 evidence。

## Risks / Trade-offs

- [Legacy audit無法證明全專案從未碰過這段資料] → 結果固定標示historical OOT／unverifiable，不宣稱clean T3。
- [2024–2026 regime與2015–2021 train/select差異大] → 這正是測試目的；失敗不得用regime理由改窗重跑。
- [右界沒有額外20-session tail] → 沿用事前full-followup排除規則並揭露funnel，不採短horizon或猜測價格。
- [來源缺檔在outcome access後才浮現] → preflight先做metadata與coverage檢查；仍發生則terminal fail，不補資料後重跑。
- [單次測試的交易數可能不足] → 完整揭露trade count與逐年分布，但不新增最低交易數gate或第二個窗。

## Migration Plan

1. 新增並commit Trial 30 machine preregistration、source identities與測試；此時不得載入OOT outcome。
2. 從clean committed worktree跑outcome-blind preflight，驗證bundle、資料coverage、PIT規則與T3-v2 snapshot。
3. durable追加`outcome_access_started`後執行唯一一次評估，原子發布result package與terminal event。
4. 驗證T3-v2 before/after exact-set相同，重凍legacy holdout audit並如實記錄該窗已消費，更新
   `notes/mvp-runs/`、`docs/06`、`docs/07`與`docs/README.md`既有H-1說明。
5. 無論PASS、FAIL或execution failure皆封存change；不在同一window修正後重跑。

Outcome access前可刪除未發布temp檔並修正preflight。Outcome access後沒有rollback或retry，只能保存terminal
evidence與修正文書性摘要。

## Open Questions

無。證據定位、日期、模型、universe、成本、四個gate與不重跑政策皆已由本提案固定。
