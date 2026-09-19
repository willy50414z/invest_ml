# Trial 29：Trial 28 財務候選精確重現

狀態：已授權、已凍結、尚未 fit。試模計數固定為 `28 -> 29`。

本次只重現 Trial 28 的同一個 16-feature、五-seed ensemble 候選；資料範圍、eligibility、模型參數、target、q99、s10、成本與四個成功條件均不得變更。未新增任何資料表、feature 或模型變體。

Trial 28 已在發布 bundle 前因路徑 bug 終止，且控制流已暴露 `pass_only_branch_reached`。因此 Trial 29 明確標記為事故後 reproduction，**不是獨立確認、clean hold-out、正式裁決或 T3-v2 啟動授權**。

原始 Trial 28 machine config SHA-256：`1fa49bf3ddc460f6e5804be0fda7aa12ae13827a1544aa6ee102189048110cca`。
事故證據 SHA-256：`e3952e743f005029d20e3c8df8a9925055953107f67dafd46ddec09467f1f8d5`。
Outcome-blind audit：`evidence/trial28_financial_eligibility_user_ruling/readiness.json`，SHA-256 `d59f10349c64b8d87a6af20a23ad52b291f2f98054c720181a01c2c02e3acae0`。
