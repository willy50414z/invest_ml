# B3 營收動能 kill criteria

本檔把 B3（月營收 surprise / accel）的收束與升級條件寫成可判定規則。已完成的 negative / no-book
結論只做 `retroactive` 回填；若日後重啟 B3，預註冊方向只限 exit-managed / 更長 horizon accel，且不是目前官方建議路徑。

## 共用 gate 語彙

| gate | 量測來源 | 門檻 | 判讀 |
|---|---|---|---|
| 技巧關 | `run_pooled` / `adjudicate_masks_pooled` 回傳的 SELECT `p_value`，`mode="dry"` | `p < 0.05` | select-only pooled matched-N 顯著；holdout 只在 select 全過、artifact 凍結後看一次 |
| 正交關 | SELECT fired `(date, symbol)` entry-mask 的 Jaccard，公式沿用 `b2_xgb_pc_v0.py` / `b2_sector_redo_v0.py` 的 `intersection / union` | `Jaccard < 0.70` | 對照 booked `lgbm_pc_modreg_v3` 與同時存活的其他支線；基本面資料源仍需量測，不可只憑直覺宣稱正交 |
| 經濟關 | SELECT `result["observed_mean"]` | `net@0.5% = observed_mean - 0.005 > 0`；重啟 B3 時用更嚴格 `>= +0.30%` | canonical flat 50bps 經濟 gate，不進 matched-N p 值 |
| 換手/成本敏感度關 | SELECT `observed_mean`、`n`、segment 交易日數、宇宙大小 | 見本支線門檻 | `breakeven_bps = observed_mean * 10000`；成本敏感度只用 flat-fee `{10,30,50,75,100}bps` 網格算術重算 |

SELECT 比較錨點：`lgbm_pc_baseline` n=2490、observed +1.18%、net@0.5% +0.68%、breakeven 118bps，出處為 `b2-supervised-breadth/results.md` 2026-08-01 基準列。B3 accel 5bar 的 holdout breakeven 53.3bps 只作 `retroactive` 事後判讀，不作為未來 SELECT gate 的替代門檻。

## 已死線回填（retroactive）

| 變體 | 出處 | no-go gate | retroactive 收束判準 |
|---|---|---|---|
| `rev_yoy_v0`（全 K） | `results.md` v0 表與 v0 結論：最佳 K=5 p=0.267，其餘 K p=0.799~0.999 | 技巧關 | `retroactive`：所有 K 的 SELECT `p >= 0.05`，未過技巧關即 NO-GO；不花 holdout look、不 book。 |
| `sector_rel`（全 K，M3） | `results.md` M3 表：sector_rel 全 K p=0.31~0.92 | 技巧關 | `retroactive`：去產業 beta 後仍全不顯著，SELECT `p >= 0.05` 即收束；不再把 sector-relative 當 B3 standalone 路線追。 |
| `rev_accel_K100` | `results.md` M3 holdout 確認：holdout n=36,300、observed +0.533%、net@0.5% +0.033%、p=0.0001；成本 caveat 標為樂觀上界 | 換手/成本敏感度關 | `retroactive`：OOS 顯著與基本面正交成立，但 breakeven 53.3bps 只比 flat 50bps 高 3.3bps，且每日 top-100 / 5bar 高換手，安全邊際不足；判定「edge 廣而極薄，不宜 standalone 交易」。 |
| `M4 hybrid`（accel ∩ finalist） | `results.md` M4 表與結論：hybrid K=50 select net@0.5% +0.745%、n=538，但 `hybrid = finalist ∩ accel top-K`，只比 finalist 高 +0.06pp | 正交關 | `retroactive`：hybrid 是已 book finalist 的子集與 operating point 精修，不是新正交 alpha；+0.06pp 改善在雜訊內，不 book。 |

B3 目前官方建議：`results.md` M4 結論已寫「建議轉 B2 (a) short-side」。本檔照錄為建議，不視為已裁決的 book / kill family 決策。

## 重啟 B3 的預註冊（pre-registered，非目前建議路徑）

適用範圍：exit-managed / 更長 horizon 的 `accel` 變體，例如把原 5bar 改為 21D 或 TP/SL exit-managed，K 取中間值以平衡 per-trade 厚度與 n。這是新 target / horizon，日後若執行必須重新跑 select，再依條件決定是否花一次 holdout look。

| gate | pre-registered 門檻 | 量測來源 |
|---|---|---|
| 技巧關 | SELECT `p < 0.05` | `run_pooled` / `adjudicate_masks_pooled` 的 SELECT dry `p_value` |
| 正交關 | entry-mask vs booked finalist `Jaccard < 0.70` | SELECT fired `(date, symbol)` mask；不可只因資料源是 revenue 就省略 |
| 經濟關 | SELECT `net@0.5% >= +0.30%` | `observed_mean - 0.005`；+0.30% 沿用 `next-steps-2026-08.md` §C 的 go 條件，避免貼著損益兩平 |
| 換手/成本敏感度關 | 同一 observed_mean 用 flat-fee 網格重算後，`net_at_75bps > 0`；若 75bps 轉負，判定對成本假設敏感而收束 | `net_at_bps = observed_mean - bps/10000`，bps in `{10,30,50,75,100}`；不使用非 flat 成本模型作本輪 kill/continue 依據 |

非 flat 的成本模型（例如流動性、衝擊或換手調整成本）不得在本檔直接作為 continue / upgrade 條件。若未來要採用，必須先走 amendment 流程，並對所有支線一致套用；canonical 經濟 gate 仍是 flat 50bps `net@0.5%`。

## 判定條件

- **繼續**：exit-managed / 更長 horizon accel 在 SELECT 同時通過四道 gate；下一步是凍結 signal recipe、entry/exit masks、K/horizon/TP/SL 參數、revenue alignment metadata 與 trial snapshot。
- **收束 kill**：SELECT `net@0.5% < +0.30%`，或 `net_at_75bps <= 0`，或 Jaccard 顯示巢狀於 finalist，即判定 accel 結構性不可交易，B3 歸檔，不再花任何 look/alpha。此條照錄 `next-steps-2026-08.md` §C 對 exit-managed accel 的 no-go 精神，但把成本敏感度限定為 flat-fee bps 網格。
- **升級**：只有 SELECT 四道 gate 全過才可升級。升級前必須兩 repo git clean、artifact 凍結在先、單次 `mode="verdict"` holdout 在後；若是 long revenue signal，family 語義為 `ext::tw_long_tb::2022-2023`，與 price/chip finalist 共花 alpha，book 前需記錄與 finalist 的 overlap / diversification 證據。

## FDR family 與記帳

B3 是 long revenue signal；若日後升級並 book，語義上進 `ext::tw_long_tb::2022-2023`。每個改 horizon、exit、K、或 revenue 公式的變體都是新 trial；不得用已看過的 `rev_accel_K100` holdout 數字回頭選參。

## 改計畫 = 新 trial

任何看過 select/holdout 結果後才改門檻、換 revenue 公式、改 K/horizon/exit 搜尋範圍、或引入非 flat 成本模型，都要新增
`notes/research-branches/b3-revenue-surprise/kill-criteria.amendments/<UTC timestamp>-<slug>.md`，記錄改前/改後摘要、已看過哪些結果、改動理由、作者與時間。未來執行時還要在 `runs/trials.jsonl` 記一筆 `cell_id="kill_criteria_revision"`、`revision_reason`、對應段別的 `inner_metric.kind` 與 completed 狀態；本輪 P8 只寫規則，不新增 ledger。
