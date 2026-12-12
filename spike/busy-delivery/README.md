# Spike: deliver queued messages to a busy Claude Code turn

Question: can Navide hand an already-arrived pane report to a Claude Code agent
mid-turn, at the moment each tool call finishes, without interrupting it,
without typing into its input box, and without duplicates or losses?

Mechanism under test: a synchronous `PostToolUse` hook that returns
`hookSpecificOutput.additionalContext`, plus a `Stop` hook that returns
`{"decision":"block","reason":...}` for anything that arrived after the last
tool call. Messages are claimed with an atomic `mv`, so concurrent hooks
(parallel tool calls) cannot deliver the same message twice.

Isolation: headless `claude -p` (2.1.339) with `--setting-sources project`,
`--strict-mcp-config`, `--no-session-persistence`, Navide pane env vars
removed. No Navide pane was touched.

Run: `./run.sh <name> <prompt> <delay:message> ...` (writes `out/<name>.hook.log`).

## Results (2026-12-12)

| Scenario | Setup | Result |
|---|---|---|
| s1 mid-turn | 5 sequential `sleep 8` steps; "frontend test failed, stop and run echo FIXING-FRONTEND" dropped at 14s | Delivered at the end of step 1 (2.7s after drop, i.e. when the running tool ended). Agent stopped steps 2-5 and ran `echo FIXING-FRONTEND`. |
| s2 after last tool | 1 tool, message dropped while the agent was writing its final text | No PostToolUse left; Stop hook claimed it, turn continued, agent ran `echo BACKEND-OK`. |
| s3 parallel tools | 4 parallel `sleep 6` + 1 more; 3 messages dropped at 4-5s | 3 of 3 delivered exactly once, split across two concurrent hook processes (pids 24630, 24631). Agent listed BRAVO, ALPHA, CHARLIE. |

Limits observed: delivery waits for the tool that is running to end (a
10-minute test run delays it 10 minutes); a turn with no tool calls only gets
it at Stop. The agent cannot tell which pane sent a message unless the text
says so, so the envelope must carry the sender.
