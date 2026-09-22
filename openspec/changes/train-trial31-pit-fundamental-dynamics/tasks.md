## 1. 財務動態特徵與 outcome-blind audit

- [x] 1.1 建立 Trial 31 專屬財務 enrich raw-column contract，加入固定八個 ratio 水準欄，保持既有 `enrich.py` bytes 與 Trial 29 `financial_level_feature_spec()` 順序／行為不變。
- [x] 1.2 實作四個相鄰季度 delta producer，強制 period end 遞增、60～120 日間隔、前期公告日不晚於本期公告日，並以本期 `announce_date` 作 PIT clock。
- [x] 1.3 新增固定 28 欄 `financial_dynamics_feature_spec()`，鎖定欄位順序、`shift=1`、native-NaN 與 nonfinite-to-NaN policy。
- [x] 1.4 實作唯讀 outcome-blind audit 與 canonical artifact，檢查 DB／Feather schema、自然鍵、公告日、季度連續性、有限值、缺值統計、投影與 source hashes；audit 禁止 import／讀取 label、score、return、trade 或績效結果。
- [x] 1.5 新增特徵與 audit 測試，覆蓋合法差分、缺季、公告逆序、重複鍵、缺欄、DB／Feather 漂移、native NaN、feature order 與既有 Trial 29 spec 不變。

## 2. Trial 31 預註冊與 exactly-once 控制

- [x] 2.1 建立 `financial-dynamics-trial31` machine-readable preregistration，固定 `30 -> 31`、日期、28 欄、eligibility、模型參數、seeds、target、q99、交易政策、成本、missing policy 與四個成功條件。
- [x] 2.2 實作獨立 append-only hash-chain ledger 與狀態機，只允許 `preregistered -> outcome_access_started -> completed_pass|completed_fail|execution_failed`。
- [x] 2.3 實作 committed preregistration／code cleanliness／source manifest／eligibility SHA／feature order／Trial 29 frozen comparison artifact 的 preflight；任何不一致都在 outcome access 前拒絕。
- [x] 2.4 加入 T3-v2 隔離 guard，禁止 Trial 31 driver 讀寫 prospective state、remote verdict、registry family，並禁止引用 Trial 30 的 2024-04-01～2026-07-27 作確認或選模。
- [x] 2.5 新增狀態轉移、hash chain、no-retry、dirty tree、identity drift、burned-window 與 T3-v2 before/after byte identity 測試。

## 3. 封閉訓練、模擬與結果 package

- [x] 3.1 建立 Trial 31 context builder，沿用 Trial 29 frozen eligibility 與 mid-small PIT membership，固定 train/select/screen，且只以 price completeness 決定 row population。
- [x] 3.2 實作單一五-seed LightGBM ensemble；參數與 Trial 29 相同，只在 train fit、只在 select 取 q99 numeric threshold，不提供調參或替代模型入口。
- [x] 3.3 實作固定 10-slot、next-bar、20-session TP 10%／SL 5%、0.5% 來回成本模擬，輸出 trade ledger 與 daily equity。
- [x] 3.4 實作四個且僅四個 strict gates 與 `screen_pass_not_verdict`／`screen_fail_not_verdict`；其它年度、CAGR、fill、stress、alignment 與 Trial 29 delta 全標 `diagnostic_only`。
- [x] 3.5 實作原子 exact-set package 與逐檔 SHA 驗證，包含 preregistration、code/source/data/eligibility/feature hashes、五個 model bytes、threshold、trades、equity、metrics、decision 與 incident evidence。
- [x] 3.6 新增零交易、門檻等號、NaN metric、ensemble 算術平均、select-only threshold、portfolio、atomic publish、terminal failure 與禁止重跑 regression tests。

## 4. 驗證與唯一正式執行

- [x] 4.1 執行 Trial 31 targeted tests 與完整研究 `pytest`，修正失敗並確認既有 Trial 29／Trial 30／T3-v2 測試不回歸。
- [x] 4.2 在未讀 outcome 的狀態執行正式 audit；若為 `no_go`，發布唯一 blocker、更新文件並停止，不增加 trial count。
- [x] 4.3 若 audit 為 `go`，commit 所有 producer、測試、preregistration 與 audit bytes，確認工作樹乾淨後不中斷地執行唯一 Trial 31 run。
- [x] 4.4 驗證 terminal package、ledger hash chain、Trial 29 frozen artifact 與 T3-v2 before/after identity；不得為改善績效重跑或修改設定。

## 5. 文件與交付

- [x] 5.1 建立繁體中文模型狀態摘要，說明約 2028 的 boundary、Trial 29/30 證據等級、已測過的新來源與 Trial 31 欄位計畫。
- [x] 5.2 同步 `docs/02-資料源與資料現況.md` 與 `docs/04-特徵.md` 的 12 欄來源、PIT/delta 與 missing policy。
- [x] 5.3 同步 `docs/05-模型.md`、`docs/06-測試與裁決摘要.md` 與 `notes/mvp-runs/` 的 Trial 31 終態、四條件數值、限制、artifact 路徑與下一個合法動作。
- [x] 5.4 若形成新的未解資料／執行 blocker，更新唯一權威 `docs/07-缺料與阻塞問題.md` 與 `docs/README.md` TODO；若沒有 blocker，不新增待辦。
