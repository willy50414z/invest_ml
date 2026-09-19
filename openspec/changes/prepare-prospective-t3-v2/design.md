## Context

Trial 29 是一個已凍結的五模型 LightGBM ensemble，使用 16 個 feature、固定 score threshold、next-bar entry、`h20/tp10/sl5` 與 10-slot cash-constrained portfolio。它在已燒過的 2022–2023 screen 通過四個經濟條件，但不是 clean hold-out、正式裁決或 booking。現行 T3 的 2024–2026 audit 又因歷史 trials/reports/artifacts/registry 證據滅失而永久 `unverifiable`；不能靠移檔或放寬六面 gate 修復。

探索時確認既有 `adjudicate_external_signal_pooled` 只對 `n` 個獨立事件做 matched-N。它不重放 slots、cash、持倉互斥、sizing 或依過去退出狀態決定下一筆 entry，因此不能裁決 Trial 29 的 portfolio estimand。把全部 q99 crossings 送入會換候選；用舊 `exit_offset` 先挑出 212 筆成交則會讓 signal producer 讀取 hold-out future path。正式路徑必須先在 `invest_lab` 建立 portfolio-aware pure judge，本 repo 不得重寫 outcome、null、metrics 或 FDR。

環境現況是 9090 health 與 9091 Console 已回 HTTP 200，但 invest_ml venv 尚無 `minio`，目前 shell 也沒有 upload/registry env。這些是可機械驗證的 preflight，不是每一步都要人工選擇的研究決策。

## Goals / Non-Goals

**Goals:**

- 在任何 T3-v2 outcome 存在前，把 candidate bytes、signal producer、portfolio policy、judge API、null、family 與未來窗規則封成不可變 seal。
- 讓 Trial 29 ensemble 可不 refit 地重放，輸出不含 outcome 的 offered-score payload。
- 以 burned 2022–2023 資料作一次工程 parity oracle，要求新 portfolio judge 精確重現舊候選的成交與 equity；不一致即停止。
- 建立真實 MinIO upload/read-back/HEAD、registry reservation、兩 repo clean commit 與 append-only state machine。
- 完成本 change 時停在 `waiting_for_future_holdout`；未來另案才讀 outcome、執行 judge 與 booking。

**Non-Goals:**

- 不把現有 2024-04-01～2026-07-27 當成 T3-v2；它仍屬 H-1 legacy window。
- 不加入其它 DB table、feature、模型、threshold、tier、seed、方向或 fallback universe。
- 不用現有 pooled independent-event API 產生正式 verdict。
- 不在 invest_ml 重寫 portfolio outcome/null/FDR；姊妹 repo 依賴未落地時 fail closed。
- 不在本 change 執行未來 T3-v2、查看中途績效或設定 early stopping。

## Decisions

### 1. T3-v2 使用全新 evidence namespace，但 legacy H-1 不被改寫

新增 `evidence/t3-v2/<seal_id>/` 與 `notes/t3-v2/`。seal 明載 supersede 的是證據流程，不是把舊資料重新宣稱未見；legacy audit、分類與 H-1 保持原狀。T3-v2 preflight 只接受新 namespace 中 cutover 後產生、schema 完整且 exact-set 對帳的 records。

替代方案「從現行 audit 排除舊檔」會讓同一批既存資料假裝恢復未見性，因此拒絕。

### 2. Candidate bridge 不 refit，將五模型封成單一 composite policy

bridge 驗證 Trial 29 bundle path、commit `406fb02`、manifest SHA、十一個 declared file hashes、五個 model bytes、threshold `0.4984018225671295`、feature 順序、missing policy 與 config identity。它建立新的 deterministic composite policy（單一 hash 根，內容反向引用原 model bytes），但不修改原 bundle，也不重新訓練、重算 q99 或改序列化文字。

正式 artifact 分成兩層：

1. pre-holdout candidate seal：policy、feature/universe/source rules、producer/judge commit、window rule、family reservation；
2. post-run verdict artifact：offered scores、observed trade ledger/equity、null result、metrics、masks/positions、source fingerprints、adjudication manifest 與 storage attestation。

後者不能覆寫前者；雙方以 SHA-256 雙向引用。

### 3. Signal producer 只能輸出 offered scores，不得決定未來成交結果

producer 建立 PIT panel、保留 11 price + 5 financial native-NaN features、按固定欄序載入五個 model、取 arithmetic mean，並以 frozen numeric threshold 判 offered。payload 每列只允許：decision bar、next execution bar、symbol、score、threshold pass、PIT membership、tradability/source flags 與其 evidence hashes。

production import boundary 禁止 `make_labels`、`exit_offset`、portfolio result、realised return、outcome、CAGR、勝率、期望值、報酬率與回撤。future membership 只可由 frozen `mid_small` year-1 liquidity rule導出，再與 frozen 861-symbol financial eligibility set 相交；不得用下一順位補位或加入新上市標的。

### 4. Portfolio semantics 由 invest_lab judge 同時套在 observed 與 null

另立的 invest_lab change 必須提供 pure `adjudicate_external_portfolio`（名稱可由姊妹 change 最終決定，但 schema/行為不得漂移）。judge 消費 OHLCV/PIT data、offered-score payload 與 sealed policy，逐 bar 重放：

- long only、10 slots、initial equity 1.0；
- 已持倉先退出，再 mark-to-market，再以當日 score 降序、symbol 升序穩定 tie-break 開倉；
- 一檔一倉，target notional=`equity/10`，實際 notional=`min(target, cash)`；
- decision 後下一個可交易 bar的 close 進場；
- 最多 20 bars，TP +10%、SL -5%，同 bar 雙觸碰 stop-first；退出時點以 high/low first passage 決定，portfolio cash/equity 依既有候選在該 exit bar 的 close 結算；
- round-trip fee 0.005 在退出時計一次；缺失／停牌／下市／尾端處置必須先鎖且 observed/null 相同；
- 輸出 trade ledger、daily equity、四個 raw metrics 與逐檔 hashes。

任何只抽獨立事件的 matched-N 結果最多標為 diagnostic，`fdr_eligible=false`。

### 5. Null 重放同一 portfolio，而不是只匹配交易筆數

唯一正式 statistic 為 fee 後 `net_total_return`。每次 null iteration 保留每個 decision day 的 offered count與 score rank multiset，在當日 frozen eligible/tradable universe 中無放回抽 symbol，將 score ranks 隨機配置後，完整重跑同一 exit、slots、cash、sizing 與 equity state machine。固定 `B=10_000`、固定 seed（由 seal 寫死）、one-sided p-value；observed 與 null 使用相同 decision window、20-bar outcome tail、source disposition 與 terminal policy。

四個基礎條件仍只定義 `basic_strategy_success`；p-value／online-FDR 是另一個正式統計軸，不得混成第五個基礎 gate。一次正式 run 無論 pass/fail 都要保存並占用已預約 family serial；promotion 才要求 economic success 與 FDR verdict 同時成立。

### 6. Burned parity 只作 deterministic engineering gate

在 cutover 前，以 frozen Trial 29 bundle 和既有 2022–2023 screen執行一次 legacy replay，產生 canonical offered-score、trade-ledger 與 equity hashes；再由新 judge 重放同一 inputs。最低要求包含 212 trades、同一 entry/exit/symbol/notional ledger、同一 daily equity bytes 與四個 raw metrics。

這不是新 trial，不能用來改規則。若 parity 不相等，唯一終態是 `candidate_identity_mismatch`：不得調 terminal policy、fee、tie-break、threshold 或 window 追平，也不得建立 cutover。

### 7. Cutover 由 committed family reservation 封印，只能推導一次

順序固定為：judge dependency landed → parity pass → storage/registry preflight pass → candidate artifact upload/read-back pass → 在 registry 以穩定 lineage 預約唯一 serial → 以 reservation committed timestamp 建 cutover seal。

family key 綁 Trial 29 lineage 與 `prospective-t3-v2/v1`，不把實際日期當成可換 family 的自由度。新的 hold-out 日期不得藉由改字串重設 denominator。

window rule 在 cutover 時固定：

- embargo boundary = reservation/cutover UTC date 的次日再加一個 calendar month；
- start = boundary 當日或之後第一個正式 TWSE session；
- decision-session count = burned screen 中具有完整 20-bar follow-up 的正式 TWSE session 數，由 cutover 前已凍結的 calendar-only oracle算一次並寫入 seal；
- end = 從 start 起第 N 個正式 session，不能因 signal count、coverage 或結果改變；
- end 後必須再累積 20 個正式 sessions 作 outcome tail，才可進未來 execution change。

本 change 不預知實際 end date；它封存的是無歧義的 calendar rule與 N。cutover seal一經 commit/upload/registry reservation，不得重算。

### 8. A-2 與 registry 採分層、真實 I/O preflight

preflight 分別驗：9090 health、9091 Console、lazy `minio` import、所需 env 僅存在性、bucket access、一次 disposable put、stat/HEAD、read-back SHA、cleanup、candidate exact object set、registry連線、family prior exact-set與 serial reservation能力。secret、token、連線字串與 `.env` 內容永不寫入 artifact或 log。

新增獨立 `storage` optional dependency，只含 MinIO client；不安裝 `invest-lab[langgraph]`，不把 langgraph/httpx帶入 research runtime。正式 evidence 不能只信 uploader 回傳 dict，必須遠端讀回 bytes 或等價 hash-bound attestation。

### 9. 狀態機把可重試 I/O 與不可重試統計執行分開

本 change 的 append-only狀態為：

`draft -> dependency_ready -> parity_passed -> infrastructure_ready -> family_reserved -> sealed -> waiting_for_future_holdout`

任一 gate 可寫 terminal blocker；不得跳級。未來 execution change 才可進：

`ready -> outcome_access_started -> adjudicated_unbooked -> booked_pass|booked_fail`

outcome access 後的例外必須留下 terminal incident，不得自動重跑或換窗。純 upload/read-back 或 booking reconciliation 只有在 payload hash 完全相同且 registry/remote狀態可證明時才可冪等續作，不能重算 statistic。

### 10. Worktree 只平行化無 outcome 的建置工作

可分 worktree 平行進行 composite-policy、producer、schema/tests、storage preflight；單一 coordinator 負責 seal、family reservation與 state ledger。不得在多個 worktree 同時跑正式 judge、競爭同一 serial或查看部分結果。其他 feature families 必須另立 change與 trial family。

## Risks / Trade-offs

- [必須修改姊妹 repo] → 先要求獨立 invest_lab OpenSpec change與版本/commit契約；未落地就維持 blocker，不在 invest_ml 寫替代裁判。
- [burned parity 可能揭露 legacy simulator 具有不可因果重現的邊界] → 直接 `candidate_identity_mismatch`，不以事後規則修正。
- [需等待約兩年等價 session 數與 20-bar tail] → 這是 clean confirmation 的成本；禁止中途讀績效或縮窗。
- [future PIT source coverage 不足] → 只產 source blocker；不得刪欄、補值、換 universe或延長窗。
- [portfolio null 計算量高] → 可向量化／平行化 null iteration，但 seed splitting與合併順序須固定，單執行緒／多執行緒結果必須 byte-stable。
- [registry reservation 後環境故障] → 保留 serial與 blocker；修復基礎設施後只允許 hash-identical reconciliation，不另開 family。
- [MinIO operator有權偽造 evidence] → 正式 preflight與 booking時都做遠端 read-back/HEAD exact-set；仍將管理員信任列為 scope limit。

## Migration Plan

1. 在 invest_ml 完成 schema、composite-policy、offered-score producer與 synthetic tests，不讀新 outcome。
2. 另立並落地 invest_lab portfolio-aware adjudicator/null change；以契約測試固定 API與 numeric parity。
3. 建立一次 burned parity oracle；pass 才繼續，fail 立即結案。
4. 加入 `storage` extra、MinIO/registry preflight與遠端 attestation；修復環境直到 GO。
5. 建立、驗證、上傳 Trial 29 candidate artifact，保存 read-back hashes。
6. 預約 family serial，產生並 commit/upload cutover seal；狀態進入 `waiting_for_future_holdout`。
7. 未來窗與 tail 完整後另立 execution change；本 change 不自動執行。

Rollback 僅限 cutover 前刪除未發布 staging。family reservation或 cutover一旦 committed，不回滾、不覆寫；錯誤以 append-only incident結案。

## Open Questions

- invest_lab sibling change 的最終名稱與 API symbol 可在該 repo 決定，但其 payload、portfolio/null語義、statistic與 parity要求已由本 change鎖定，不能把命名問題變成統計自由度。
