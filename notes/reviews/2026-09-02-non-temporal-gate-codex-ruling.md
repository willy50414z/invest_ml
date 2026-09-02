# `non_temporal_value_type` 的守門：黑名單 vs 封閉正向 schema——裁決紀錄

- 日期：2026-09-02
- 顧問：常駐 codex（`cao-invest-ml-director-20260902`，9m24s，`gpt-5.6-sol high`）
- 觸發：R1a-3a-2 iter-5 code review 的 P1（`CHANGES_REQUESTED`）
- **director 已逐條回檔案獨立驗證**（見〈驗證〉）

## 缺口（director 獨立複驗，非採信 reviewer 回報）

`holdout_audit.py:904-912` 的 `_is_date_like_element()` 字串分支只認
`\d{4}-\d{1,2}-\d{1,2}` 與 `\d{8}` 兩種格式。iter-4 新加的 gate（`:2510-2515`）
以 `not _contains_date_like_element(value)` 當作 `non_temporal_value_type` 的准簽條件，
因此格式一換就整個穿過。端到端探針（`scan_repository` 全流程）：

| 值 | classifications_valid | artifacts face |
|---|---|---|
| `2026/07/18` | True | **clean** |
| `07/18/2026` | True | **clean** |
| `2026.07.18` | True | **clean** |
| `18 Jul 2026` | True | **clean** |
| `20260718` | False | unverifiable（唯一被擋） |

`:502-506` 把 `non_temporal_value_type` 映到 `clean`，所以這是**貨真價實的 false clean**，
不只是契約敘述不實。

## 裁決：採方案 B 為唯一主 gate，A 降為 defense in depth

### 為什麼不是 A（擴充日期格式集合）

A 試圖用**有限 denylist 證明一個開放世界的否定命題**——與本 run 在
`selection_use_basis.narrative` 上連續被繞過三次的失敗**結構完全相同**
（全句重複 → 插字混語 → 兩字噪音）。narrative 最後是改成 exact keys ＋ 布林 ＋
封閉 surface 集合才收掉的（`:240`、`:2356`），這裡沿用同一個模式。

A 保留為第二層仍有價值（常見誤簽的實用攔截），但**不得承擔「可簽 clean」的證明責任**。
A 的 mutation test 要補 slash／dot／year-last／英文月份，但定位是「第二層能攔多少」，
**不是格式集合已完整的證據**。

### 顧問抓到 director 原案的漏洞（採納）

director 原本打算的正向型別是「list of str，每項 fullmatch `[A-Za-z0-9_]+`」。
**顧問指出這仍會接受 `20260718`**；即使收緊成 `[A-Za-z_][A-Za-z0-9_]*` 也會接受 `Jul2026`。

> **也就是說：正向 schema 若只約束「形狀」而不綁定機器擁有的 namespace，
> 就只是把「日期黑名單」換成「寬鬆形狀白名單」，一樣 fail-open。**

因此型別規則與 namespace **必須由程式端封閉定義**，具結者只能**選型別**，
不得自行提供 `allowed_values` 或 regex。

### B 的封閉型別詞彙（discriminated union，exact keys，不接受額外欄位）

驗證順序：`kind=="unresolved"` → 型別適用該 typed path/namespace → 值通過型別規則
→ 日期 detector 第二層攔截。**任一步不成立即不得簽 `non_temporal_value_type`。**

| 型別 | 機械判準 | 涵蓋 |
|---|---|---|
| `namespaced_identifier_list` | 非空、無重複 `list[str]`，每項 fullmatch `[A-Za-z_][A-Za-z0-9_]*`；**必填封閉 `namespace ∈ {code_scope, registry_table, data_source}`，值須屬該 namespace 的機器端 enum** | `["invest_ml","tests"]`／`["test_batches","test_results"]`／`["price","chip"]` |
| `relative_asset_path_list` | 非空、無重複 `list[str]`，canonical POSIX 相對路徑；禁絕對路徑／反斜線／空 segment／`.`／`..`；副檔名限機器端 enum（目前僅 `.feather`） | `["industry/categories.feather","industry/membership.feather"]` |
| `duration_token_list` | 非空、無重複 `list[str]`，每項 fullmatch `[1-9][0-9]{0,3}(m\|h\|d\|w)`，解析後落在 1 分鐘～366 天；拒絕 `M`／`mo`／`y` 與任何日期分隔符 | `["24h","72h"]` ×3、`["24h","168h"]`、`["168h","336h"]` |
| `bounded_integer_grid_list` | 非空、無重複 `list[int]`（排除 bool），每項 1..1000，且 typed path 屬機器端封閉 search-grid schema | `[7, 30]` |

**不得新增泛用的 `json_list`／`object_list`／「遞迴 JSON 無日期」型別。**

### C. 那 2 筆掉回 unverifiable：可接受，且是必要代價

`rows.4.spec_json.indicators` 與 `required_indicators` 是自由結構
（後者含中文散文 `note`），**無法以正向型別證明非時間性**。

新增封閉 category **`free_structure_non_temporality_unverifiable`**，固定映射 `unverifiable`：
只允許 `artifact_unresolved_range` ＋ `kind=="unresolved"` ＋ 值為巢狀 list/dict 且未通過任何正向 schema；
保留 `value_semantics`，並由**機器**產生固定 `reason_code="no_closed_non_temporal_schema"`。
這樣日後可按 category／reason code 直接重檢，不會混進泛用 unverifiable。

**exact-set identity 不受影響**：`_classification_key()`（`:2166`）不含 `category`，
兩筆只是從 `non_temporal_value_type/clean` 改成新 category/`unverifiable`。

> 若日後要讓 `indicators` 通過，只能用 producer-owned recursive schema
> （物件 exact keys、`name`／`role` 封閉 namespace、grid key 封閉、grid value 用 bounded-int）；
> `required_indicators` 的自由文字 `note` 則只能**拆成不同候選**——
> `name`／`role` 走正向 schema，`note` 維持 unverifiable。
> **不得新增「non-empty prose」型別讓整筆通過。**

## D. 第三條路（採納方向，但**本輪不做**）

顧問指出更根本的問題在**候選產生的粒度**：`holdout_audit.py:823-824` 讓
**任何長度為 2 的 list** 都成為 `unresolved` 候選。

**director 查證後認為這一條比顧問講的更值得記下**：那兩筆 `indicators`／`required_indicators`
之所以成為候選，純粹因為該策略**恰好有兩個 indicator**。
如果它有三個，這兩筆從頭到尾不會出現在 exact set 裡。
**也就是說它們現在的 `clean` 是任意的，改判 `unverifiable` 同樣是任意的**——
真正的問題是候選粒度把「值的時間語義」和「list 剛好幾個元素」混為一談。

長期解是三路分流：通過 machine-owned 正向 schema → hash-bound `mechanical_non_temporal`
clean observation；明確 interval／date-bearing → 現有 temporal candidate；
其餘自由結構 → 只能判 `free_structure_non_temporality_unverifiable`。
**未知日期表示法不符合正向 schema 時只會落第三路，根本不需要先被 detector 認出。**

**紅線**：不可把自由結構「排除、不產生任何 observation」——
那會藉由縮小 candidate producer 讓 exact set 真空變 clean。
即使父層是自由結構，仍須**遞迴保留子欄位的 interval／date candidate**
（`tests/test_holdout_audit.py:2301` 已釘住「父容器不能藏住子 interval」）。

**落地順序（director 採納顧問建議）**：先做 B（保持既有 candidate identity）＋ A 第二層，
封住 false clean；候選粒度整理另開項目，因為它會重產分類表與 hash。

## 驗證（director 獨立執行）

| 顧問主張 | 結果 |
|---|---|
| `_is_date_like_element()` 只認 dash 與 compact 兩式 | ✅ 屬實（`:904-912`） |
| `[A-Za-z0-9_]+` 會接受 `20260718` | ✅ 屬實（director 原案的實際漏洞） |
| `non_temporal_value_type` 映射 `clean` | ✅ 屬實（`:502-506`） |
| `_classification_key()` 不含 `category` | ✅ 屬實（`:2166-2175`） |
| 任何 2 元素 list 都成 `unresolved` 候選 | ✅ 屬實（`:823-824`） |
| `indicators`／`required_indicators` 皆為 2 元素 list of dict | ✅ 屬實（實際載入 `t3_registry_export.json` 確認，後者含中文散文 note） |
| 四種正向型別可涵蓋現存 10 筆 | ✅ 逐筆對照屬實 |
