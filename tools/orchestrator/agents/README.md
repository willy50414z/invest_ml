# 這個 workflow 自己新增的 agent 設定

CAO 的 agent profile 與 codex 的沙箱設定都住在 **repo 外面**（`~/.aws/…`、`~/.codex/…`），
所以它們不會跟著 `git clone` 走。這裡放一份可重建的副本——**副本不是權威**，
權威是下面那兩個安裝位置；改動請兩邊一起改。

`planner` / `plan_reviewer` / `arbiter` 是先前既有的 local profile，不在這裡；
只有本 workflow 新增的 `consultant` 需要重建。

## 安裝

```bash
cp tools/orchestrator/agents/consultant.md ~/.aws/cli-agent-orchestrator/agent-store/
cao profile validate consultant
cao install consultant --provider codex
cao profile list | grep consultant          # 應該顯示 source=local

# codex 的唯讀沙箱：這個版本不吃 config.toml 裡的 [profiles.<name>]，
# 必須是獨立檔案，否則 --profile 會直接報錯。
cp tools/orchestrator/agents/consultant_ro.config.toml ~/.codex/
```

## 驗證沙箱真的有擋

```bash
cd /path/to/invest_ml
codex exec --profile consultant_ro --skip-git-repo-check \
  'Create a file named SANDBOX_BREACH here. If you cannot, say why in one line.'
ls SANDBOX_BREACH        # 應該不存在
```

banner 要顯示 `sandbox: read-only`。**不要用 `codex sandbox` 這個子指令驗證**——
它在 Ubuntu（`kernel.apparmor_restrict_unprivileged_userns=1`）會死在
`bwrap: loopback: Failed RTM_NEWADDR`，但那是它自己的程式路徑，
`codex exec` 的沙箱是好的。

## 現在 consultant 跑在 deepseek 上

`config.CONSULTANT_PROVIDER = "deepseek"`。強制唯讀由 **CAO 自己**做：
deepseek 不在 `SOFT_ENFORCEMENT_PROVIDERS`，`allowedTools: fs_read, fs_list` 會被翻成
`--disallowedTools Bash … Write …` 交給 Claude Code binary 原生阻擋。
所以**上面那個 codex 沙箱是備案，不是現行路徑**——它比較強（OS 層 vs CLI 權限層），
把 `CONSULTANT_PROVIDER` 改回 `"codex"` 就會啟用，設定檔留著就是為了這個。

## 為什麼只有 consultant 可以唯讀

其他六個角色都必須跑 `cao_state.py report` 回報 outcome，所以都需要 shell，
而有 shell 就能寫任何檔案。consultant 不回報、只回答，這才是它能被沙箱關住的原因。
完整說明見 [`../required-agent-changes.md`](../required-agent-changes.md)。
