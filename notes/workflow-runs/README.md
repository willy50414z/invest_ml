# workflow run 摘要

每一次 [`tools/orchestrator/`](../../tools/orchestrator/README.md) 的 run 走到 `DONE` 或
`HUMAN_REQUIRED` 時，`runlog.py` 會在這裡留下一份 `<run-id>.md`。

**工作區（prompts、控制檔、`claims.jsonl`／`facts.jsonl`、checkpoint）在
`~/.aws/cli-agent-orchestrator/workflow-runs/<run-id>/`，不進版控**——那裡的東西會被清掉，
而且清掉是常態（A-1 就是這樣弄丟凍結 artifact 的）。進版控的是這裡的摘要。

摘要裡最重要的一段是**被否決過的方案與理由**。只記最終方案的話，下一次被重建的 planner
會很開心地重新提出 reviewer 剛剛拒絕的東西。
