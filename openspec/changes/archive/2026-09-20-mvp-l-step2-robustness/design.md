## Context

步驟 ① 已把 `mid_small` 的 2×2 湊齊，歸因結果是「門檻在起作用，不是倉位」：勝率門檻主效果
+7.80pp、倉位主效果 +0.53pp。最強的證據是同一道門檻在**兩個獨立倉位設定**下各自把勝率抬約 8pp
（43.2%／45.0% → 52.3%／51.6%），比單一格的 CAGR +9.36% 難用選擇偏差解釋。

② 要驗的是那個效果是否穩健於 (a) 模型隨機性 (b) 評估年度。現況的關鍵約束來自
`invest_ml/train/mvp_run.py` 的成本結構：

```
prepare_arm(descriptor, label, train, select, evaluate, seed)
    ├─ build_panel(members, start=train.start, end=evaluate.end)   ← 尾端＝評估窗結束
    ├─ build_features / make_labels
    ├─ joined = usable.join(labels).dropna()        ← 尾端 label 解不出的列被丟掉
    └─ _fit_predict(x, y, train_mask, seed)          ← 貴
          │
          └─ screen_config(ctx, threshold_q=, slots=, fee=)   ← 便宜，可重複呼叫
                 threshold = proba[select_mask].quantile(threshold_q)
                 entries   = eval 段中 proba ≥ threshold 且當年在母體內
                 result    = simulate(entries, ctx.closes, slots, fee)
```

換 `threshold_q`／`slots` 免費（共用 fit）；換 `seed` 要重新 fit；換 `evaluate` 要重新 fit
**並重建 panel**。

流程面：2026-09-04 使用者裁示 ② 由 director 直接實作，不走 inner graph（延續 MVP-L 那一輪的
處置；inner graph 現有 P15／P18／P24 三個已知缺陷）。

## Goals / Non-Goals

**Goals:**
- 把四道 gate 做成**機器可判定**的形式，而不是只寫在散文裡靠人讀。
- 分年評估**不引入截斷不對稱**。
- 讓 ② 的執行在預註冊 commit **之後**才發生，且順序在證據上可查（判準 commit sha 早於每份紀錄的
  `code.sha`）。
- 沿用既有 `invest_ml.mvp_screen/v1` 紀錄 schema，不為 ② 另立格式。

**Non-Goals:**
- **不放寬 ① 的三道 MVP 門檻**。`GATES` 常數一字不動。
- 不產生 verdict、不進 online-FDR、不碰 hold-out `2024-04-01~2026-07-27`。
- 不改寫既有 11 份 `notes/mvp-runs/` 紀錄。
- 不處理 A-5（runner 缺 CLI driver）與試模計數自動化——那兩項與 ② 的結論合法性無關，
  獨立排程。

## Decisions

### D1：分年走「單一 fit ＋ 事後按年切」，不走「分別建窗各跑一次」

**選擇**：`prepare_arm` 仍以完整 `2022-02-01~2023-12-31` 建構一次，分年在 `screen_config`
那一層做。

**理由**：`build_panel` 的尾端等於 `evaluate.end`，而 `joined` 要求 label 解得出來。若以
`evaluate.end = 2022-12-31` 單獨建構 2022 段，該年最後約一個 horizon 長度（h=20 時約一個月）
的訊號會因 `dropna()` 消失，**而 2023 段沒有這個問題**——那正好是分年比較最不該有的不對稱。

**代價**：要動 `screen_config` 那一層。相對地，做法① 要多 10 次 fit，既貴又髒。

**Alternative considered**：分別建窗各跑一次。因上述不對稱否決，並在 spec 裡寫成反例場景釘住。

### D2：分年不重算門檻

`threshold` 來自 `proba[select_mask].quantile(threshold_q)`，select 段是 2021，與評估年度無關。
分年時 **SHALL 沿用同一個門檻**，不得按年重算。

**理由**：按年重算門檻等於每年重新選一次模，測到的會是「逐年重選門檻好不好」——那是另一個實驗，
而且引入了 ② 明確要避免的選擇自由度。

### D3：跨年持倉按進場日歸屬，出場允許越界

2022 年底進場、2023 年初出場的部位需要一個歸屬規則。

**選擇**：**依進場日歸屬年度**；`closes` 切片 SHALL 延伸到足以讓該年最後一筆進場完成出場
（尾端緩衝），而不是在 12-31 硬切。

**理由**：硬切會把跨年部位在年底以未實現狀態截斷，等於對 12 月進場的訊號系統性地只計入一半，
使 2022 段的勝率失真——這與 D1 要避免的偏差同類。

**待確認**：緩衝長度取 `max(exit_offset)` 還是固定 horizon，見 Open Questions。

### D4：每年重置資金曲線

`simulate` 的 `initial_equity` 預設 1.0，`cagr` 以 `equity` 首末與跨度天數計算。分年時每段
**各自從 1.0 起算**。

**理由**：R3 比較的是兩年各自的效果強度。若沿用連續資金曲線，2023 段的起點會被 2022 段的結果
放大或縮小，兩年的 CAGR 就不可比。勝率不受此影響，但一致處理較不易出錯。

### D5：R1/R2 的統計只用 seed 1–5，seed 7 並列但不計入

**理由**：seed 7 是 ① 的發現用 seed，以同一次抽樣既發現又驗證不構成獨立證據。但把它藏起來也不
誠實，所以並列呈現並標示身分。

**seed 集合選 1–5 的理由**：明顯不可能是挑出來的，審計時一眼可判。

### D6：② 記為 1 次試模，並把「不得事後挑 seed」寫成硬約束

multiple testing 的來源是**選擇自由度**，不是計算次數。② 的 seed 集合、格點、四道 gate 與決策
規則全部事先固定，輸出只有「過／不過」一個 bit，因此是一個複合估計量而非 20 個檢定。

**前提**：跑完不得回頭引用表現最好的單一 seed。這條寫進 spec 的場景，違反時計數改記為 20。

## Risks / Trade-offs

| 風險 | 緩解 |
|---|---|
| **② 全過被誤讀成 MVP 有進展**——q99 兩格仍 FAIL CAGR gate（+9.36%／+5.34% vs 10%），只差 0.64pp 特別容易讓人鬆手 | spec 明訂「② 通過不等於 MVP 通過」的正確表述，結果報告 SHALL 同時記載兩格仍 FAIL |
| **事後挑 seed 的誘惑**——5 個 seed 必有一個最好看 | 寫成 spec 場景（違反即改記 20 次 retroactive），並在預註冊文件裡明文記載 |
| **分年切分實作出錯，靜默改變結論** | D1/D3 的反例寫成迴歸測試：截斷做法要被擋下、跨年部位歸屬要有反例釘住 |
| **改 `screen_config` 影響 ① 既有結果的可重現性** | 分年為**新增路徑**，既有呼叫形式的輸出 SHALL 逐位元不變;以既有 11 份紀錄中任一份的 config 重跑比對 |
| **5 次 fit 的執行時間** | ① 補跑兩格約 6 分鐘 → 5 次 fit 量級可接受，非阻塞 |
| **審計 stale 迴圈**（H-3／P20） | 收尾順序固定：先寫完文件 → 重凍 → 跑測試 → commit。已在上一輪走過一次 |

## Migration Plan

1. **預註冊文件先落地並 commit**——這是不可退讓的順序，`code.sha` 的先後是它的證據。
2. 實作分年支援與 ② 入口，測試綠。
3. 跑 ②（5 seeds × 2×2，含分年）。
4. 判定四道 gate，寫結果紀錄與 `task.md`／`docs/` 同步。
5. 重凍審計 → 跑測試 → commit。

**Rollback**：② 是純新增路徑，既有紀錄與 `GATES` 不動;若分年實作有疑慮，可只保留 R1/R2
（多 seed）先行，R3 另批——但**判準不因此調整**，未執行的 gate 記為未判定而非 pass。

## Open Questions

1. **D3 的尾端緩衝長度**取 `max(exit_offset)` 還是固定 horizon？前者精確、後者好解釋。
   影響 2022 段最後幾筆的計入與否，量級小但會動到勝率分母。
2. **2022 段是 11 個月**（2022-02-01 起）而 2023 是 12 個月。CAGR 已年化故可比，勝率不受影響;
   但若日後要比較兩年的絕對水準需記得這件事。
3. **R3 的主效果是否也要按 2×2 算**（即每年各跑四格），還是只跑 `s40`？spec 目前寫的是主效果，
   蘊含每年 2×2 = 每 seed 每年 4 次 simulate。因 simulate 便宜，傾向照 spec 全跑;
   若執行時間超出預期再議。
4. **草案中被排除的選配 gate**（「較弱年至少是較強年的 1/3」）本次不納入。若 R3 出現
   「一年 +15pp、一年 +0.5pp」這種名義通過，屆時只能記為觀察，不得追加 gate 判 fail。
