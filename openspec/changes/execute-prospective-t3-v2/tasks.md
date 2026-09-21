## 1. Sealed execution contract

- [x] 1.1 新增future execution常數與closed-schema loader，逐一驗證candidate、cutover、handoff、reservation、preparation ledger、pinned judge/producer commit及已知SHA-256。
- [x] 1.2 新增MinIO candidate/cutover exact-set read-back與registry reservation對帳；只輸出非敏感狀態、object keys及hash。
- [x] 1.3 完成`invest_ml`端judge v2 raw result與booking response validators，驗證request binding、runtime identity、B/seed/statistic、evidence hashes及四個raw metrics。
- [x] 1.4 為identity drift、第二個serial、prior denominator drift與legacy namespace混用加入fail-closed單元測試。

## 2. Official calendar與outcome-blind readiness

- [x] 2.1 實作`TWSE_official_sessions/v1` date-only adapter與snapshot schema，拒絕OHLCV/outcome欄位、逆序、重複、來源不明及個股日期union。
- [x] 2.2 實作sealed boundary/N/tail的window materializer，保存raw/normalized calendar hashes、涵蓋範圍與rule identity，完整前只回等待狀態。
- [x] 2.3 實作唯一`window-materialization.json`與future execution append-only ledger；只有467個sessions完整且所有identity通過才可append`ready`。
- [x] 2.4 新增`status`與`preflight` CLI，確保重複執行在未ready時不修改seal、ledger、reservation或任何正式evidence。
- [x] 2.5 測試boundary當日開／休市、少1個decision session、少1個tail session、完整467 sessions、calendar漂移與相同bytes冪等情境。

## 3. Sealed offered-score producer

- [x] 3.1 將既有Trial 29 frozen bundle loader接到prospective producer，強制五個model bytes、16-feature順序、threshold、missing policy、universe、direction與entry/exit policy完全相同。
- [x] 3.2 對具體化447-session window產生causal offered scores與逐session coverage，限制feature/announce cutoff不得晚於decision timestamp。
- [x] 3.3 產生closed-schema offered payload、source/PIT/universe fingerprints與judge v2 request，禁止任何realised return、label或事後symbol selection欄位。
- [x] 3.4 對zero signal、source gap、PIT gap、session coverage缺口與producer identity mismatch產生terminal incident，不得fallback、refit或換窗。
- [x] 3.5 使用synthetic與burned parity fixtures測試payload determinism、stable tie-break、PIT cutoff、closed exact-set及零訊號終止。

## 4. Exactly-once execution coordinator

- [x] 4.1 實作跨程序single-writer lock與future state chain驗證，從既有`waiting_for_future_holdout`只接續唯一`ready` lineage。
- [x] 4.2 實作one-shot guard：先durable append`outcome_access_started`及call receipt，再允許建立forward market payload與呼叫judge。
- [x] 4.3 實作sealed market frame materializer，固定精確window/tail、source/universe fingerprints與closed v2 schema，不允許incomplete tail開倉。
- [x] 4.4 接上pinned`adjudicate_external_portfolio_v2`，正式路徑硬鎖B=10,000、seed=29、greater、`net_total_return`與sealed portfolio policy。
- [x] 4.5 對未ready、第二process、重複execute、既有call receipt、outcome access後例外及任何正式diagnostic iteration override加入拒絕測試。

## 5. Immutable verdict package

- [x] 5.1 定義verdict manifest與closed exact-set，包含request、offered scores、market fingerprints、raw result、trade ledger、daily equity、null evidence、metrics、source identities及cutover反向引用。
- [x] 5.2 實作temp staging、逐檔hash、fsync與atomic rename；只有package完整發布後才能append`adjudicated_unbooked`。
- [x] 5.3 實作四個strict raw-value basic gates並與online-FDR、booking status、promotion分開驗證與輸出。
- [x] 5.4 對缺檔、undeclared member、hash mismatch、非有限metrics、四捨五入越界與publish中斷加入fail-closed測試。

## 6. Remote durability與booking reconciliation

- [x] 6.1 依sealed expected namespace加manifest SHA上傳verdict exact-set，逐檔list/stat/download驗證size與SHA-256，拒絕任何undeclared object。
- [x] 6.2 只從immutable local package呼叫既有reservation的`book_external_portfolio`，固定window hash、target、timeframe、provenance、spec/run identity。
- [x] 6.3 實作`reconcile` CLI，只允許hash-identical upload或booking續作；若registry已以相同bytes終結則讀回既有response。
- [x] 6.4 實作append-only terminal incident，保存最後合法state、原因、hash、serial與`automatic_retry_permitted=false`，不建立替代family。
- [x] 6.5 測試upload前／後中斷、booking前／後中斷、remote extra/missing/different bytes、registry相同／不同bytes及judge永不被reconcile重呼。

## 7. 整合驗證與outcome隔離

- [x] 7.1 以synthetic future data完成`ready -> outcome_access_started -> adjudicated_unbooked -> booked_pass|booked_fail`端到端測試，pass/fail分支皆消費同一fixture reservation。
- [x] 7.2 建立outcome-access sentinel測試，證明status/preflight、未完整calendar、identity blocker與offered production失敗路徑不會開啟market outcome source。
- [x] 7.3 在隔離registry/MinIO fixture驗證exactly-once與crash recovery；正式evidence路徑、serial 1與prospective資料不得被測試寫入。
- [x] 7.4 執行T3-v2相關測試、全套可行pytest、OpenSpec strict validation與UTF-8無BOM檢查，保存測試命令及結果。

## 8. 文件與pre-holdout交付

- [x] 8.1 更新`docs/01`、`docs/02`、`docs/03`、`docs/04`、`docs/05`、`docs/06`說明future execution架構、資料邊界、metrics與操作方式。
- [x] 8.2 更新`notes/t3-v2/results.md`並新增implementation readiness紀錄；明確寫成「執行器已備妥、尚無正式verdict」。
- [x] 8.3 在`docs/07-缺料與阻塞問題.md`與`docs/README.md` TODO保留唯一`T3-V2-WAIT`，加入status命令與解除條件；不把自然等待誤寫成缺資料。
- [x] 8.4 驗證正式`execute`在當前calendar仍fail closed、沒有讀prospective outcome、沒有新增judge call／p-value／booking，並將程式與pre-holdout文件commit。

## 9. Future window完整後的唯一正式執行

- [ ] 9.1 在第467個正式session形成後執行outcome-blind preflight，提交唯一calendar snapshot、window materialization與`ready` evidence。
- [ ] 9.2 從clean committed repo執行一次正式coordinator；若產生terminal incident則保留serial並停止，不得重跑。
- [ ] 9.3 若本機immutable package已形成，完成remote exact-set read-back與既有serial booking；中斷時只執行hash-identical reconcile。
- [ ] 9.4 保存`booked_pass|booked_fail`response或terminal incident，更新`notes/t3-v2/`、`docs/06`、`docs/07`與`docs/README.md`，不得混淆basic success、FDR及promotion。
- [ ] 9.5 重跑strict validation、artifact/hash/registry對帳與UTF-8檢查，確認無第二個family、window、seed、model或judge call後再封存change。
