## 1. 預註冊落地（**必須先於任何 ② 執行**）

- [x] 1.1 撰寫 `notes/mvp-runs/` 下的 ② 預註冊文件：四道 gate（R1 方向一致性 5/5、R2 中位數
      ≥5.0pp、R3 兩年皆正、R4 沿用 `stress_fee`）、seed 集合 `{1,2,3,4,5}`、主效果算法、
      「② 通過不等於 MVP 通過」的正確表述、「不得事後挑 seed」的硬約束
- [x] 1.2 文件中明記 seed 7 為發現用 seed、不計入 R1/R2 統計但須並列呈現
- [x] 1.3 文件中明記試模計數語義：② 記為 1 次（19 → 20），違反事後挑選禁令則改記 20 次
- [x] 1.4 先寫完文件 → 重凍審計（`--apply`）→ 跑測試 → **commit 預註冊**
      （`code.sha` 先後是「預先」成立的唯一證據）

## 2. 分年評估支援

- [x] 2.1 在 `screen_config()` 新增分年切分路徑：同一 `ArmContext` 上取得 2022 段與 2023 段
      的組合結果（D1 單一 fit ＋ 事後按年切）
- [x] 2.2 分年時沿用 select 段算出的同一個 `threshold`，不得按年重算（D2）
- [x] 2.3 跨年持倉依進場日歸屬年度，`closes` 切片延伸尾端緩衝讓該年最後一筆完成出場（D3）
- [x] 2.4 分年各自從 `initial_equity=1.0` 起算（D4）
- [x] 2.5 決定 D3 的尾端緩衝長度（`max(exit_offset)` vs 固定 horizon），把選擇與理由寫進註解

## 3. 迴歸測試

- [x] 3.1 反例：以 `evaluate.end=2022-12-31` 單獨建構 2022 段的做法必須被擋下或標示不可用於
      R3（釘住 D1 的截斷不對稱）
- [x] 3.2 反例：跨年部位若在年底硬切，測試必須紅（釘住 D3）
- [x] 3.3 分年門檻不得重算（釘住 D2）
- [~] 3.4 ~~既有路徑不變：以既有 11 份紀錄之一重跑並逐欄比對~~ —— **因設計變更而失效**。
      Amendment A2 刻意改掉了 execution clock，舊紀錄依定義**不可能**重現（那正是修正的目的）；
      11 份已標為 legacy clock-invalid。原意圖（證明既有路徑未被無意破壞）改由
      `test_by_year_is_a_view_and_does_not_change_the_recorded_config` 與
      `build_descriptor()` 的母體 hash 自我驗證承擔
- [x] 3.5 `GATES` 三個常數值未被更動（釘住 R4／Non-Goal）
- [x] 3.6 主效果算法：給定四格勝率，主效果 = ((q99_s10−q95_s10)+(q99_s40−q95_s40))/2
- [x] 3.7 四格不齊時整批判為不完整，而非部分通過

## 4. ② 執行入口

- [x] 4.1 新增執行入口：5 個 seed × 完整 2×2（`threshold_q` ∈ {0.95,0.99} × `slots` ∈ {10,40}），
      每格寫一份既有 `invest_ml.mvp_screen/v1` 紀錄
- [x] 4.2 每個 seed 只 `prepare_arm` 一次，四格共用該 fit
- [x] 4.3 分年結果一併產出（每 seed 每年 2×2，共用同一 fit）
- [x] 4.4 四道 gate 的判定做成機器可判定輸出，不只寫在散文裡
- [x] 4.5 測試綠後 commit 實作（**此時仍未跑 ②**）

## 5. 執行 ② 並判定

- [x] 5.1 跑 5 seeds × 2×2（含分年），確認工作樹乾淨使 `code.dirty=false`
- [x] 5.2 逐 seed 算勝率門檻主效果，判定 R1（5/5 為正）
- [x] 5.3 判定 R2（中位數 ≥5.0pp）
- [x] 5.4 判定 R3（2022／2023 兩段主效果皆為正）
- [x] 5.5 確認 R4：`GATES` 未被更動
- [x] 5.6 並列 seed 7 的既有結果並標示其為發現用 seed
- [x] 5.7 **不得**引用任何單一 seed 作為結論（違反即改記 20 次 retroactive 試模）

## 6. 記帳與收尾

- [x] 6.1 寫結果紀錄：四道 gate 逐條判定、主效果分布、分年對照
- [x] 6.2 若四道 gate 全過，結論表述為「門檻效果穩健」，**同時**記載 q99 兩格仍 FAIL CAGR gate
      （+9.36%／+5.34% vs 10%）
- [x] 6.3 更新 `task.md` MVP-L 列、`docs/06`、`docs/README` TODO 第 7f 列；試模計數 19 → 23 → 24（A2 修正後）
- [x] 6.4 **順序固定**：先寫完所有文件 → 重凍審計（`--apply`）→ 跑完整測試 → commit
- [x] 6.5 驗收重凍結果：`artifact_valid=true`、`unclassified_count=0`、`ok=false`（四面
      unverifiable 未解屬正確 fail-closed）；`--apply` 回 exit 1 是 P19 已知假失敗
- [x] 6.6 若重凍產生新的未分類候選，逐筆複核後重簽具結——**不得只換雜湊**

## 7. execution clock 修正（第二輪諮詢 B4–B6，20260904Z 追加）

- [x] 7.1 `make_labels` 新增 `entry_delay`：barrier、進場價與 `exit_offset` 全部相對執行進場根
- [x] 7.2 MVP runner 傳 `entry_delay=1`；其餘 caller 保留 `0`（不無差別改語義）
- [x] 7.3 membership 改以**開倉年**判定，不是訊號年
- [x] 7.4 `config` 加 `execution_policy`，使新舊紀錄的 `config_sha256_8` 天然不同
- [x] 7.5 紀錄加 `funnel`：scored / shifted / in_tier / filled 四層計數
- [x] 7.6 迴歸測試 ＋ 四個變異全部被抓到（offset 原點／掃描起點／runner 未傳／membership 年）
- [x] 7.7 11 份既有紀錄標為 legacy clock-invalid（一字不改、不刪除），撤回 ① 歸因效力
- [x] 7.8 共用 follow-up eligibility mask（第一輪 A2）
- [x] 7.9 closed 20-cell batch manifest（第一輪 A8-3）
- [x] 7.10 descriptor 內容留存，使紀錄可自足重建（第一輪 A8-4）
- [x] 7.11 真正阻擋「分別 prepare_arm」的錯誤入口（第一輪 A8-5，= Task 3.1）
- [x] 7.12 `trades == 0` 判 incomplete，不得回傳 win_rate 0.0（第一輪 A7）
