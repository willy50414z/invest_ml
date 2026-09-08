# trial 27 結果 — `NO-GO`；聚合改善是真的，但幾乎全來自「救回一個災難格」

> 預註冊：[`preregistration-trial27-rank-target.md`](./preregistration-trial27-rank-target.md)（先於執行 commit，`1327de4`）
> driver：`invest_ml/train/trial27_rank_target.py`（`25a984b`）
> 原始輸出：[`20260908Z-trial27-rank-target.json`](./20260908Z-trial27-rank-target.json)
>
> `schema = invest_ml.rank_target/v1`。試模計數已花：**26 → 27**。

## 判定

```
go = false
challenger 通過全部三道 GATES 的格點：無
baseline   通過全部三道 GATES 的格點：無
```

primary 是原封不動的三道 `GATES`，判定乾淨明確：**新目標沒有讓任何一格過關。**

## 唯一具名的 improvement estimand

```
DELTA_CAGR          median = +0.0373   五 seed 全正（+0.0364 ~ +0.0635）
DELTA_STRESS_CAGR   median = +0.0641   五 seed 全正
DELTA_MAX_DRAWDOWN  median = +0.1210   五 seed 全正（回撤改善 12.1pp）
```

依預註冊，**`DELTA_CAGR` 無論多大都不能把 NO-GO 改成 GO**；它只區分
「沒有改善」與「改善但仍不夠」。本次落在**後者**。

## 但逐格分解推翻了聚合值給人的印象

各格五 seed 中位數：

| cell | base CAGR | chal CAGR | Δ | base DD | chal DD | base 交易 | chal 交易 |
|---|---|---|---|---|---|---|---|
| q95_s10 | **−17.73%** | +0.37% | **+18.09pp** | −47.05% | −22.86% | 536 | 265 |
| q95_s40 | +2.06% | +2.12% | +0.06pp | −19.25% | −12.77% | 1,051 | 753 |
| **q99_s10** | **+5.60%** | +4.14% | **−1.45pp** | −15.54% | −3.86% | 193 | 93 |
| q99_s40 | +0.99% | +1.60% | +0.61pp | −5.49% | −1.20% | 241 | 112 |

**`+3.73pp` 幾乎完全來自 `q95_s10` 一格**，而那一格的 baseline 是 −17.73%
——challenger 只是把它拉回**打平**（+0.37%）。其餘三格接近持平，
而 **baseline 表現最好的那一格（q99_s10，+5.60%）反而變差了 1.45pp**。

所以正確的說法是「**救回了一個災難格**」，不是「把天花板抬高了」。

### 我 estimand 的一個性質（事前未察覺）

`DELTA_CAGR` 是「四格等權**平均**、再對五 seed 取中位數」。
平均是為了防止事後挑格點——這個目的達到了。
但平均對**單一離群格**很敏感，而 seed 中位數擋不住它（該格效應在每個 seed 都在）。
換成「四格中位數」會穩健得多。

**這是事前固定的定義，不因看到結果而更改**；記在這裡供日後設計參考。

## 交易數幾乎減半——而我沒有 non-silence gate

challenger 在**每一格**的交易數都約為 baseline 的一半（265/536、753/1051、
93/193、112/241），回撤則全面大幅改善。

**這正是「靠少交易改善」的特徵**——price_chip 探針當初就是這樣，
trial 25 的 non-silence gate 就是為了擋這個而設。

**但 trial 27 的預註冊沒有 non-silence gate，是我漏掉的。**
顧問的 J4／K2 也沒有要求，我沒有補上。因此本次**無法**用機械判準分辨
「排名目標讓模型選得更好」與「排名目標讓模型少開口」。

可以說的是：CAGR 是本線的綁定關卡（沒有任何一格接近 10%），
而**減少交易在結構上無法把 CAGR 推上去**——所以「少交易」這件事本身
不能解釋為什麼它仍然 NO-GO，但它確實讓 `DELTA_STRESS_CAGR` 與
`DELTA_MAX_DRAWDOWN` 的改善變得不足以歸因給排序能力。

## 兩臂共用列的代價（必須揭露）

```
shared training rows = 410,758
dropped from train   = 811,292   （約 66%）
positive rate: baseline 0.2478 / challenger 0.5008
```

掉了三分之二，主因是 **rank 分母要求「當年在 tier 內」**：panel 的 union members
有 931 檔，而每年的 tier 只有約 300 檔。

**因此 trial 27 的 baseline 與正式管線的 baseline 有兩處不同**，都必須記著：

1. **H-10 的 purge**（預註冊已明載）；
2. **只在 in-tier 列上訓練**（本次才浮現）——正式管線是在全部 union members 上訓練的。

配對比較本身仍然成立（兩臂完全相同），但**baseline 的絕對數字不是正式管線的數字**。
sanity check 通過：baseline 同樣 0 格過關，與既有 24 份紀錄一致。

challenger 的 positive rate 0.5008——依建構應為 0.5，符合 J4 要求的類別平衡。

## 依預註冊，不得推論什麼

預註冊事前寫死：

> `rank_pct > 0.5` **仍忽略上半部內的幅度與尾端**：第 51 與第 99 分位在新標籤中同為 1，
> 但經濟價值可差數十倍。**因此即使分類指標改善而 `GATES` 仍失敗，
> 也不能推論「方向正確、只差調參」。**

本次正是這個情況，**該限制生效**。

同樣依預註冊，challenger 失敗**不能**分辨是「目標假說錯」「特徵不可學」
還是「訊號太少」——J5 第 3 項（模型容量／特徵可能根本不足）本 trial 不回答。

## 曝光與計數

評估窗 2022-2023 **已燒第四次**。正式試模計數 **26 → 27**。
正式 hold-out 一根 bar 未碰，其可用性仍受 H-1 阻擋。

效力上限（事前寫死）：**在一個已燒掉的窗上，這個新目標值不值得繼續。**
本次答案是——**改善一致但不足以過關，且改善的來源可疑**。
