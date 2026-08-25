# Short-tradability 資料可用性與 caveat（B2 (a)）

放空台股不是做多的鏡像——有額外摩擦會 gate 它。本筆記盤點**哪些放空限制能從既有日資料推得、
哪些推不得**，並說明對 short 裁決 `net@0.5%` 解讀的影響。

實作：`invest_ml/feature/tradability.py` 的 `short_tradability_mask()`（同 long `tradability_mask`
的 (date,symbol) 介面，回傳 long flags + `no_short_credit` +
`short_suspension_verified` / `is_short_suspended` + `short_tradable`）。禁空區間由
`attach_short_suspension()` 接上 `load_short_suspension()` + `short_suspension_mask()` 後展開成
nullable boolean sidecar；缺檔時保留 `pd.NA`，短單 gate fail-closed。

## 一、資料**能** gate 的 short 限制

| 限制 | 資料來源 | gate 方式 |
|------|---------|-----------|
| 漲跌停鎖死、處置股、全額交割、流動性不足 | price/chip（`limit_status`/`disposition_stock`/`full_delivery`/`value`） | 沿用 long `tradability_mask` 下限（做空同樣受阻） |
| **無融券券源（非融券資格股）** | chip `short_balance` / `short_balance_amt` / `short_usage_ratio` | `no_short_credit = short_balance 為 NaN`（不在融券系統 → 無法以融券放空）。餘額為 0 仍算可空（有資格、當下無空單）。 |
| **停券期**（除權息、股東會過戶） | `short_suspension/<symbol>.feather`（`date`～`end_date` 區間列） | `attach_short_suspension()` 展開成 `short_suspended`；`short_tradable` 要求禁空資料已驗證且不在區間內。區間兩端皆含，且不 shift。 |

**禁空資料覆蓋率（2026-08-25，凍結宇宙 `tw_long_tb_v1` 300 檔）**：有
`short_suspension/<symbol>.feather` 的檔數為 **272 / 300（90.7%）**，全部非空，合計 5604 段；
缺檔 **28 / 300（9.3%）**。缺檔 symbol 的禁空軸是「未驗證」，不是「已驗證未禁空」。

**融券資格舊測（select 2021、300 檔宇宙）**：`no_short_credit` 僅 **3.3%** 的 bar；僅 **9/297**
檔從不可融券。這是 S1 前對 `short_pc_v0` 的診斷，不代表接上禁空後的新 short finalist 結果。

## 二、資料**不能** gate 的 short 限制（caveat，非 silent 假設可空）

| 限制 | 為何無法從日資料推得 | 影響 |
|------|---------------------|------|
| **平盤下不得放空（uptick rule）** | 是**逐檔、盤中**的法規狀態；日 K 無此旗標。歷史上多數標的在低於前收時不得放空。 | 真實但**未建模**的 short 限制；實盤會擋掉相當比例的進場，裁決 net 高估。 |
| **借券成本 / 券源稀缺** | 借券費率、hard-to-borrow 稀缺度不在資料，且**不在 flat 0.5% 成本**內。 | short 的 `net@0.5%` 是**樂觀下界**；實盤扣借券成本後更差。 |

## 三、對 short 裁決解讀的結論

- `short_tradability_mask` 已把**資料可 gate 的**限制（融券資格、停券期）納入；缺禁空資料時不放行，
  避免把未驗證軸靜默當成可空。
- **關鍵 caveat**：平盤下限制與借券成本**無法從資料 gate**，兩者都會讓實盤 short net **比裁決數字更差**。
  因此任何 short 的 `net@0.5%`（包含未來 holdout）都應視為**樂觀下界**，book / 交易決策要據此打折。
- 方法論歸屬：short 預測不同 target（下行），book 進**新 family `ext::tw_short_tb::2022-2023`**，不與 long 同池 BH。
