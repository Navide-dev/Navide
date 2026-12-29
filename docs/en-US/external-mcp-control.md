# External MCP Control

Navide exposes an MCP (Model Context Protocol) endpoint, `/plan-mcp`, that a
CLI agent running in a Navide pane uses automatically. That same endpoint can
also be opened to a client outside Navide's own process tree — a script, an
AI agent running elsewhere, or any MCP-capable tool — so it can drive a
running Navide window: open panes, invoke UI actions, read another agent's
conversation log, and manage plan documents.

This is off by default. Turning it on means **any process running on your
Mac can control Navide** — see [Security model](#security-model) before
enabling it.

For the two directions every pane already gets automatically (Navide handing
tools to its own CLI agents, and Navide consuming external documentation MCP
servers during a pipeline run), see the "說明" tab under Settings → MCP in
the app ([`McpHelp.vue`](../../src/renderer/src/components/McpHelp.vue)).
This document covers the third, opt-in direction: an external client
controlling Navide.

## Connecting

1. Open **Settings → MCP → External access** and turn on **Allow external
   MCP clients**.
2. Copy the **Connection URL**. It has the form:

   ```text
   http://127.0.0.1:<port>/plan-mcp?client=external&t=<token>
   ```

   `<port>` is the backend's current port (it is chosen dynamically at
   launch, so the URL changes across restarts — re-copy it after restarting
   Navide) and `<token>` is a bearer secret scoped to external callers only.
3. Point your MCP client at that URL over **streamable HTTP**. No further
   handshake or registration is needed — every tool call is authenticated by
   the token in the URL's query string.
4. **Regenerate token** in the same panel invalidates the old token
   immediately and mints a new one; use it if a URL may have leaked.

The endpoint only accepts three kinds of caller credential: a pane's own
credential (minted when Navide spawns a claude/codex pane), this backend's
internal "host" credential (used by its own CLI wiring), and the external
credential described above — gated on the Settings toggle. An external
caller has no pane identity and therefore no workspace of its own: every
tool that addresses a pane (`cli_send`, `cli_send_and_wait`, `cli_read_log`,
`cli_get_status`, `cli_wait_idle`) requires the fully-qualified `<folder>/<pane>` form rather
than a bare pane name — or a `pane_id`, which names one exact pane and is
already fully qualified — and every tool that addresses UI state
(`ui_invoke`, `ui_snapshot`, `ui_list_actions`) or a plan document
(`plan_*`) requires an explicit `workspace_path` — a caller running as a
pane may omit it and get that pane's own workspace. Having no pane also means
having no tab group: `cli_send`'s `to: "group"` broadcast is refused with
`no-group` for a host or external caller, which has neither a group of its own
to fan out to nor a window to ask about one. Address the panes individually, or
by `pane_id`.

Implementation: [`mcp_server/server.py`](../../backend/agent_team_backend/mcp_server/server.py)
(tools), [`mcp_server/auth.py`](../../backend/agent_team_backend/mcp_server/auth.py)
(credential store, `plan_mcp_auth.json` under the app data directory), and
[`mcp_server/wiring.py`](../../backend/agent_team_backend/mcp_server/wiring.py)
(pane/host wiring — not needed for an external client).

## Tool catalog

### Plan documents

| Tool | Parameters | What it does |
|---|---|---|
| `plan_list` | `workspace_path` | List plan documents under `.agent-team/plans/`: `rel_path`, `name`, `stage`, `overview`, `todos` summary, `mtime` |
| `plan_read` | `workspace_path`, `rel_path` | Read one plan's parsed meta and raw HTML |
| `plan_create` | `workspace_path`, `name`, `overview`, `todos` | Create a plan from the template, starting at stage `draft` |
| `plan_update_stage` | `workspace_path`, `rel_path`, `stage` | Set stage: `draft`, `in-review`, `approved`, `in-progress`, `done`, `abandoned` |
| `plan_update_todo` | `workspace_path`, `rel_path`, `todo_id`, `status` | Set one todo's status: `pending`, `in-progress`, `done`, `skipped` |
| `plan_add_note` | `workspace_path`, `rel_path`, `text`, `author?` (`ai`\|`user`, default `ai`) | Append a review note |
| `plan_add_todo` | `workspace_path`, `rel_path`, `content`, `id?`, `owner?` (`agent`\|`user`), `status?` (default `pending`), `after?` | Add a todo to an existing plan, appended or after the todo `after` names |

`workspace_path` is required here because an external client is not a pane;
a pane caller omits it and the tools use that pane's own workspace, which is
what the plan window resolves plans against.

`plan_create` returns a `warning` field when `workspace_path` doesn't match
any live pane's workspace — the file is written, but Navide's plan window
won't find it.

`plan_list` returns a list, and MCP delivers a list as **one content block
per item** rather than a single JSON array. Concatenating the blocks and
parsing once fails with `Extra data`; parse each block on its own, or read
the call's `structuredContent`. Every other tool here returns a single
object, so this only bites on `plan_list`.

### CLI panes — messaging and spawning

These tools feed the same delivery queue an agent reaches by printing a
bare-line `---MSG-START---` block; [Inter-CLI messaging](inter-cli-messaging.md)
documents the addresses, the idle gate and the guard rails they share.

| Tool | Parameters | What it does |
|---|---|---|
| `cli_list_targets` | — | List addressable CLI panes: `name`, `address`, `pane_id` (the key every `ui.pane.*` action takes, and an alternative to `address` on the pane tools below), `workspace_path`, `same_workspace`, `busy`, `realized` (false for a restore placeholder: no CLI is running behind it, so it is busy forever and a message parks until someone opens it — `ui.pane.open`, or `cli_send(open_target=true)`), `hold_reason?` |
| `cli_whoami` | — | **CLI panes only.** Your own identity, in the same shape the roster describes a peer: `{ok, caller, name, address, pane_id, workspace_path, agent_key, busy, offline, realized, delegation_hint, hold_reason?, surface?, window_kind?, spawned_by?, waiting_on_me?}`. `delegation_hint` restates the delegation rule (below, under `cli_open_agent`) for a pane that never read the server instructions. `pane_id` is what every `ui.pane.*` action takes, so this is what lets a pane act on itself; `spawned_by` names the pane that opened you (`{pane_id, gone: true}` once it has closed) |
| `cli_send` | `to` (a pane address, or `"group"` to broadcast), `text`, `wait_for_delivery_s=0` (capped at 120), `pane_id?`, `reply_to?` | Deliver an instruction to another pane once it's idle (queued if busy); returns `msg_key`, and with a wait, what became of it. To a plain terminal pane (`agent_key: "terminal"`) the text is typed bare and **runs as a shell command with the user's privileges**; terminals are skipped by `"group"` and refuse chat-channel content — see [Plain terminal panes](inter-cli-messaging.md#plain-terminal-panes) |
| `cli_check_message` | `msg_key` | What became of one `cli_send`: `{status, target, age_seconds, reason?, settled_after_s?, hold?, held_for_s?, stale?}` |
| `cli_cancel_message` | `msg_key` | Withdraw a message you sent, if it has not gone in yet. Decided by the window owning the recipient's queue: still waiting → dropped and the status becomes `cancelled`; delivery already started → the withdrawal is ignored and you are told what it settled as. A withdrawal is not a failure and writes no notice back to you. Returns `{ok, msg_key, status, reason?}` |
| `cli_inbox_summary` | — | Your own sends that are stuck or failed: `{count, messages: [{msg_key, target, status, age_seconds, stale?, reason?, hold?, held_for_s?, excerpt}]}` |
| `cli_pending_incoming` | `limit=20` (capped at 200) | **CLI panes only.** What is queued *for you* and has not gone in yet: `{count, messages: [{uid, sender, status, age_seconds, kind?, excerpt, correlation_id?, in_reply_to?, hold?, held_for_s?, stale?}]}` |
| `cli_read_incoming` | `uid=""`, `limit=5` (capped at 20), `include_delivered=false`, `peek=false` | **CLI panes only.** The full text of messages sent to you, where `cli_pending_incoming` gives 200 characters with the whitespace flattened: `{count, messages: [{uid, sender, status, kind?, content, age_seconds, consumed, correlation_id?, in_reply_to?, hold?, held_for_s?, stale?}], note?}`. **Reading consumes by default** — a message you read is not typed into your pane afterwards. `peek: true` reads without consuming. Consuming is reserve-then-release, so a lost release returns the message to the queue and it may arrive a second time; `consumed` is reported per message and `note` explains any that were not |
| `cli_send_and_wait` | `to`, `text`, `timeout_s=60` (capped at 120), `pane_id?` | `cli_send` plus the wait for that turn to finish; returns `cli_wait_idle`'s result plus `{ok, target, msg_key}`  **Remote panes**: send and delivery gate work as they do locally (`rejected` stays distinct from `failed`); the wait half uses the roster badge with the same weaknesses as `cli_wait_idle`. |
| `cli_open_agent` | `agent`, `name`, `task`, `workspace_path` (required for a non-pane caller), `model`, `effort`, `pane_id?`, `session_id?`, `run_group_id?`, `account?` | Spawn a new CLI pane with a task; returns `{ok, name, address, pane_id}`, plus `advisories` when the spawn crossed an advisory threshold. **`account`** picks the account the pane runs on and defaults to the caller's own (`"inherit"`): a caller running inside a claude account's own folder (a 📌 pinned pane) opens the child in the same folder; every other caller opens it on the live login exactly as before. `"active"` asks for that old behaviour; an account id opens a claude pane in that account's folder, refused with `unknown-profile`, `vendor-mismatch`, `unsupported` (another CLI, or the built-in Default) or `needs-user` (not signed in inside its folder). It never switches the live login or moves another pane; when an account was asked for or used, the answer adds `account: {mode, profile_id, runs_on, fixed}`. **Delegation rule** (also in the server instructions): work that edits files, runs longer than a few minutes, or that the user may want to watch, interrupt or take over goes to a pane opened here — not to the agent's own subagent facility (Claude Code's `Agent` / `Task` tools). A pane is visible in Navide, can be opened mid-run and outlives the caller's session; a subagent is a black box that hands back one summary. Subagents stay the right tool for short read-only lookups whose whole result is a paragraph. `model` and `effort` are optional and are refused — not ignored — when that CLI cannot take them, so a pane never quietly starts on a different model than asked for. Most CLIs accept a model; fewer accept a separate effort, the rest encoding it in the model id (`gpt-5.3-codex-high`). Model ids are not validated (they change every release); effort is checked against that CLI's vocabulary. **Two ways to open onto something that already exists**, and they are not interchangeable: `pane_id` reopens a restore placeholder Navide is already holding (see `cli_list_targets`' `realized: false`), keeping its name and resuming only the one conversation its own record remembers; `session_id` opens a **new** pane onto any conversation the vendor still has on disk — including one started outside Navide in a plain terminal — using that CLI's own resume syntax (`claude --resume <id>`, `codex resume <id>`, `opencode --session <id>`, …), so it starts with that conversation's memory and `task` is then typed in as the follow-up. Read the ids from `cli_list_sessions`. The id is checked against the vendor's session store **before** the pane opens: an id with nothing on disk is refused with `unknown-session-id` rather than opening a pane that silently starts fresh, which is indistinguishable from a successful resume until you read the transcript. The two are mutually exclusive (`conflicting-target`), and aider — the one CLI with no session ids — is refused with `no-session-support`. A resumed pane answers with `resumed_session_id` and `restored_lineage`. **By default, a resume restores the conversation's previous parent and tab group**; an explicit `run_group_id` changes only the tab group. A pane's record outlives the pane — closing one marks it removed rather than deleting it — so the parent pane and tab group that conversation last sat in are still on disk, and the pane reopens under that parent, in that group, rather than parented onto the caller. A conversation that was a root pane goes back to the root. `restored_lineage` is `{spawned_by, run_group_id}`, always present on a resume, so the caller can see where it landed; `spawned_by: ""` means the root. When the project document no longer remembers the pane at all, the pane opens unparented (`spawned_by: ""`); `restored_lineage.run_group_id` is empty by default or contains the explicit `run_group_id` when one was supplied. **`agent: "terminal"`** opens a plain login-shell pane: `task` is optional — a command line typed once after the prompt, with nothing appended (no report-back instructions; a shell cannot report) — and `model`, `effort` and `session_id` are refused. It is never retyped, so an unconfirmed kickoff answers `unverified`; read `cli_read_log` before resending, because a resend runs the command again An API key account (`authKind: "api-key"`) can be the `account` only when the user let agents use it (**Let agents open panes with this key**) and its CLI can run a key in one pane; otherwise it is refused with `unsupported`. With no `account`, a Claude pane follows the user's API key default for new panes, as its child panes do; when that key is not open to agents, no pane is opened (`agents-not-allowed`). |
| `cli_close_agent` | `target`, `pane_id?` | Close a pane — the other half of `cli_open_agent`. **This ends the other agent's work**: the pane and its PTY go away, whatever turn was running dies with them, and anything queued for it is never delivered. It cannot be undone — a closed pane's session is gone, not parked, so check `cli_get_status` first; `cli_interrupt` is the softer rung and `cli_send` softer still. Returns `{ok, target, name, closed, advisories?}`, where `advisories` names what closing cost and nobody else would have reported — the pane was mid-turn, messages were queued for it, it had children that are now orphaned — gathered before the kill because none of it is knowable afterwards. Panes on this machine only: a `<device>/<workspace>/<pane>` address fails with `close-local-only`, which is a limit of this tool rather than a wrong address |
| `cli_reclaim_agent` | `target`, `pane_id?` | Reclaim a finished pane — the reversible counterpart of `cli_close_agent`. Its CLI process ends and the pane stays as a click-to-resume card holding its conversation, the status bar's "reclaim now" (`ui.pane.reclaim`) for one pane addressed like `cli_send`, in whichever window holds it. The status bar's guards apply: a busy, focused or non-resumable pane, or one with unsent input or queued messages, is refused. Returns `{ok, target, name, reclaimed}`; a refusal answers `ok: false`, `reclaimed: false`, the guard's `reason` and `error_code` `reclaim-refused`. Panes on this machine only (`reclaim-local-only`), never your own (`self-reclaim`); a window older than v0.2.16 answers `reclaim-unsupported` — update the app rather than falling back to `cli_close_agent` |

**Choosing a tab group when opening a pane.** `cli_open_agent` accepts optional
`run_group_id` for a fresh pane or a new pane opened with `session_id`:

- Omit it or pass `null` to preserve existing group selection rules: fresh
  panes opened by pane callers inherit the caller's group, resumed conversations
  use the existing saved-group and fallback rules, and standalone callers retain
  their existing defaults.
- Pass `""` to open in the manual, ungrouped tab.
- Pass an existing group ID in the target workspace to override the inherited
  or saved group. The pane's parent lineage is unchanged by this parameter.
- Invalid IDs and groups from another workspace are refused before spawning.
- An explicit group cannot be combined with `pane_id`, which reopens an existing
  pane. Use `cli_place_pane` to move that pane instead.

A successful explicit selection returns `run_group_id`; when resuming,
`restored_lineage.run_group_id` also reflects the override.

Read the current MCP tool schema before calling. Obtain IDs from
`cli_list_sessions` (`run_group_id`) for the target workspace; use a group ID
that still exists, not its display name. For example, replace the path and
group ID below with values returned for the target workspace:

```json
{
  "agent": "codex",
  "name": "Review",
  "task": "Review the change and report findings.",
  "workspace_path": "/path/to/project",
  "run_group_id": "existing-group-id"
}
```

`cli_send` returns once the message is *accepted* for delivery, not once the
other agent read it. `cli_check_message` closes that loop: `status` is
`queued` (broadcast, no window has reported back — a message held for a busy
pane stays here until it is actually injected), `delivered`, or `failed`.
On `failed`, `reason` is the receiving window's verdict: `loop-paused` (the
two panes kept sending each other the same messages, so repeats between them
are held for a few minutes), `inject-failed` (typing it into the
pane did not take), `pane-closed` (the target went away before delivery),
`pane-exited` (the target pane's CLI has ended and nothing is bringing it
back — reopen that pane, then resend; a pane a relaunch or backend restart is
still retrying keeps its messages waiting instead), or
`no-report` (the attempt never reported an outcome).

`unconfirmed` (reason `delivery-unconfirmed`) is neither of those: the text
and its Enter went into a CLI that had just been resumed, and that CLI has
not shown it received it. It was sent, and it may be running, so do not
resend on it alone — look at the pane first with `cli_get_status` or
`cli_read_log`. The status becomes `delivered` if the CLI's transcript shows
the message later.

A failure is also pushed at the sending pane without being asked for: Navide
writes a `[Navide MSG] delivery failed` notice naming the target and the
reason into that pane once it is idle, through the same queue and injection
path as an ordinary message. It is a heads-up for an agent that never polls —
`cli_check_message` stays the authoritative answer, and the notice is not
addressable, so nothing should reply to it.

**Waiting for the message to land.** Polling only closes the loop for an agent
that remembers to poll, and one that sends and moves on never learns anything.
`wait_for_delivery_s` is the in-band answer: `cli_send` waits that long for the
message to actually go in and reports what happened in the same result.

| Outcome | What comes back |
|---|---|
| It went in | `status: "delivered"`, `settled_after_s` |
| The window refused it | `status: "failed"` (or `"rejected"` from another device), `reason` |
| Still waiting when the clock ran out | `status: "queued"`, `waited_s`, plus `hold` and `held_for_s` when the receiving window said why |

`ok` stays **true** for a refusal, for the same reason `cli_send_and_wait`'s
`target_lost` does: the send happened and `msg_key` is real, so answering
`ok: false` would read as "never sent" and invite a resend that dispatches the
work twice. 10–30s is the useful range — the wait costs the caller's own turn,
and a pane that is mid-turn or being typed into can hold a message far longer.
Left at its default of `0`, the answer is byte-for-byte what it always was.

**Why a message is still queued.** `hold` is the same reason the Messages panel
shows — `{key, n?}`, where `key` is `typing`, `mid-turn`, `behind`, `starting`,
`settling`, `not-ready`, `gone`, `paused` or `remote-ack` — and `held_for_s` is
how long it has been that way. A message to another device that has gone a
minute unanswered is asked about through the server, and then reads
`remote-busy` (its target pane is mid-turn) or `remote-unreported` (it is not,
and the far side has still said nothing). It appears on `cli_check_message` and on a
timed-out `cli_send` wait, and it is absent once the message settles or while
no window has reported one. `cli_list_targets` surfaces the same fact per pane
as `hold_reason`, which is what makes `busy` explainable — but only while a
message sent from here is queued for that pane, so its absence says nothing.

**When it has been queued too long.** `stale` appears on a `queued` message once
it has been waiting more than **two minutes**, on `cli_check_message` and on a
timed-out `cli_send` wait alike. It is not a verdict — nothing has failed and
nothing has given up — it is the point at which "it is on its way" stops being a
safe assumption, so read `hold` next to it and decide whether to keep waiting,
address someone else, or say something to the user. It is measured from the send,
not from the current hold: a message flipping between `mid-turn` and `typing`
restarts `held_for_s` every time, and the case this exists for — the one where no
window ever reported a hold at all — has no hold clock to read.

**Broadcasting to your own tab group.** `to: "group"` reaches every other pane
in the caller's own tab group, in the caller's own workspace. It is deliberately
not the bare-line protocol's `all`, which means every pane in the window
regardless of group — one word meaning two scopes would be very hard to debug —
and it costs what `all` already costs: a pane actually named `group` can no
longer be addressed by name here. Panes in no group share one implicit group, so
they reach each other rather than nobody, and a broadcast from someone who never
made a group is not silently a no-op.

The answer is a different shape —
`{ok, broadcast: "group", group_id, delivered_to, recipients: [{name, pane_id, msg_key, accepted, reason?}]}` —
carrying one `msg_key` **per recipient**, because each recipient is an ordinary
independent message: its own loop-guard check, its own idle hold, its
own delivery report. Everything above therefore applies one recipient at a time,
and each key is passed to `cli_check_message` separately; `wait_for_delivery_s`
does not apply to a broadcast and is ignored. A recipient that went away between
the window listing it and delivery is reported in place, `accepted: false` with
`reason: "target-offline"`, rather than failing the rest of the broadcast. An
empty `recipients` is not a failure — it means your group has nobody else in it.

`cli_inbox_summary` is the same fact without a `msg_key` to ask about. It takes
no arguments, answers about the caller and no one else, and returns every send of
yours that is currently stale or failed — with a 60-character `excerpt` so a
message is recognizable without having kept its key. Delivered messages and
freshly queued ones are left out, so an empty list means "nothing of mine is
stuck", never "nothing was sent". It exists for the agent a notice cannot reach:
a delivery-failure notice is typed back into the sending pane once that pane is
idle, so an agent that stays busy for an hour never sees one, and an external
client has no pane to type into at all. Calling it between pieces of your own
work is how you find out that the message you sent twenty minutes ago is still
sitting in a queue.

Every send and its outcome are stored in Navide's local database
(`agent_message_status`) for the message-log retention — 30 days unless the
user changes it in Settings → General → Message log, or kept for good — so
`cli_check_message` answers after a backend restart and however many sends
came after. The live `hold` / `held_for_s` of a queued message is backend
memory and is gone after a restart. `cli_inbox_summary` reads that memory
only: the last hour and 500 sends. An unknown `msg_key` returns
`{ok: false, error}`: never sent from here, or older than the retention.

`cli_pending_incoming` is its mirror — what is queued *for you*, oldest first,
with `status` either `queued` or `delivering` and a `kind` of `notice` or
`fallback` on the messages Navide wrote rather than an agent. **It is the one
tool in this section an external client cannot use.** Everything else here acts
*on* a pane; this one asks about the caller's own inbox, and only a CLI pane has
one: a host or external caller has no messaging name for anything to be
addressed to, so the call comes back `{ok: false, error}` rather than an empty
list. Nothing can be addressed to you, so nothing can be waiting for you. An
external client that wants the same picture from the outside reads a pane's
`hold_reason` in `cli_list_targets`, or follows its own sends with
`cli_check_message` / `cli_inbox_summary`.

Unlike the send table above, this one reads the persisted message log, so it
survives a backend restart. Two limits apply: the log is written by the
receiving window a moment after a message is queued, so something sent in the
last second may not be listed yet, and messages are matched by the pane's
**current** messaging name, so anything queued for a name it has since been
renamed away from is not returned.

`cli_send_and_wait` handles the race a manual `cli_send` + `cli_wait_idle`
pair loses to — the target is idle at the moment you send, so a plain wait
returns "already idle" before it ever read the message. It waits for the
message to **go in** first, then records the target's last activity before
sending and only accepts a *newer* turn as the answer, so `last_activity.text`
is what the other agent said in reply. Claude's Stop hook can report the turn
end before Navide has read the conversation log (under load, seconds later),
and a hook carries no text. `cli_wait_idle`, and so `cli_send_and_wait`, then
wait up to **10 seconds** more (`HOOK_TURN_TEXT_WAIT_S`, within `timeout_s`)
for the log's turn end and return its text. If the text has still not been
read, they return anyway with `text_pending: true` and no `text`: ask
`cli_get_status` again shortly after. A turn the log has already ended without
text returns at once, with no `text` and no `text_pending`. Navide never fills
it with an earlier turn's text, even from a reader that lags whole turns
behind. Other CLIs, and a turn end the log reported itself, return at
once as before. Its timeout `reason` is
`cli_wait_idle`'s, plus `never_started` for a target that stayed idle and never
showed any sign of picking the message up. A send refused outright returns
`cli_send`'s `{ok: false, error}` unchanged.

`timeout_s` covers both halves: **at most half of it** goes to getting the
message in, and whatever is left waits for the turn. Time spent on delivery is
not lost — the message lands when the pane frees up, which is most of what the
idle wait would have sat through anyway — but a message still held at the
halfway mark is unlikely to be answered in what remains, and its hold reason is
a far more useful answer than "timeout, busy". When it never arrives the result
is `source: "not_delivered"` with `delivery_status` (`queued` with `hold` /
`held_for_s`, or `failed` / `rejected` with `reason`). That is the fix for a
message being held while its target sat idle: the old order answered `idle`
from the state it was sent into, which reads as "it finished your work" when
the work was never handed over. Like `target_lost`, it stays `ok: true` — do
not resend on it.

If the target stops being addressable *during* the wait — its window closed,
its pane was killed — the result is `{ok: true, idle: false, source:
"target_lost", error}`. It stays `ok: true` deliberately: the send already
happened and the `msg_key` is still valid, so reporting a failure there would
read as "never sent" and invite a resend, dispatching the work twice. Read it
as "delivered, but I can no longer confirm it was finished".

Spawning is not capped. A pane may spawn any number of children, a workspace
may hold any number of CLI panes, and a spawn chain may run any depth — past
advisory thresholds (3 children, 8 workspace panes, depth 2) the call still
succeeds and returns `advisories` naming the cost, e.g. that each pane holds
250-500MB. What still fails is a malformed request: an unknown agent key, a
missing or already-taken name, an empty task. Those advisories are also
recorded as diagnostics, readable via `ui_diagnostics`.

### CLI panes — reading back

| Tool | Parameters | What it does |
|---|---|---|
| `cli_read_log` | `target`, `tail_lines=200`, `since?`, `pane_id?` | Tail of the pane's conversation log (≤512KB and ≤`tail_lines` lines); returns `next_cursor` and `rotated` |
| `cli_get_status` | `target`, `pane_id?` | `{busy, agent_key, last_activity?, usage?, account?, ui?}` — `ui` mirrors `ui.pane.getStatus` when the owning window answers, and carries the pane's launch identity when it has one: `agentLabel`, `model` / `effort` (what the pane was launched with — a `/model` typed inside the CLI is invisible here; absent = vendor default), `profileId` (account pin; for a pane on the live login it is bookkeeping and can name the login before a switch), `loginExpired` / `usageLimitUntil` (present only while the CLI has printed that message). `usage` is the vendor's **cached** quota snapshot — the same row `cli_usage` reports under `providers[agent_key]`, never refreshed by this call; read `fetchedAt` / `stale` for its age. `account` is the account the pane runs on now, for a vendor with accounts: `{profile_id, runs_on, live_profile_id, pin}` — `runs_on` `"account-dir"` (inside that claude account's own folder, untouched by an account switch) or `"live"` (on the vendor's live login, `live_profile_id`); `pin` is the bookkeeping pin.  **Remote panes**: answers from the roster with `remote: true` and `source: "roster_status"` — one badge word, no `last_activity`, no `ui` block, no `usage` (this machine's cache is about this machine's logins), debounced 0.5s and swept 30s, so near-live rather than live. |
| `cli_wait_idle` | `target`, `timeout_s=60` (capped at 120), `pane_id?` | Blocks until the pane is idle or the timeout passes; returns `{idle, source, waited_s, last_activity?, ui_status?}`, plus `reason` on timeout  **Remote panes**: polls the roster badge. `source` is `roster_status` or `roster_offline`, **never** `turn_complete` — the strongest remote observation is "the badge stopped saying busy". A parked pane times out with `reason: "awaiting_unclassified"`, because the roster carries one word and cannot separate a permission prompt (waiting on a human) from a question (effectively idle). `offline` is a real third answer, returned at once rather than waited out. |
| `cli_interrupt` | `target`, `pane_id` | Send the CLI's interrupt key to a pane on this machine — `ESC` for codex, `^C` for the rest. **This does not stop a turn**: depending on the CLI it may abort the turn, merely clear the input box, or on a second press quit the CLI entirely. It is a keystroke, not a command. Verify with `cli_get_status`/`cli_wait_idle`; if the work can be allowed to finish, `cli_send` a message instead. Returns `{ok, target, name, sent, status_before, advisories?}` — `sent: false` means nothing was issued (no session, or the window was reconnecting). Local panes only |
| `cli_message_log` | `limit=50` (capped at 200), `before=""` | **CLI panes only.** Your own message history — what you sent and what reached you, newest last. `cli_inbox_summary` reports only sends that are stuck and `cli_pending_incoming` only what has not been delivered yet; neither answers "what did we already say to each other" once a message has landed. This is the persisted log, so it survives a backend restart, and reading here never takes a message off anyone's queue. Only your own rows come back, matched on your current messaging name — a message queued for a name you have since been renamed away from stops matching as yours. It keeps every message for the message-log retention (30 days unless the user changed it). Returns `{ok, count, messages, truncated, next_before?}`; each message is `{uid, created_at, status, sender, recipient, direction, excerpt}` plus, when set, `kind` / `reason` / `delivered_at` / `correlation_id` / `reply_to` / `remote` / `remote_workspace`. `excerpt` is 200 characters with the whitespace flattened — `cli_read_incoming` is what returns a message in full. `truncated` means you have older messages than this page: pass `next_before` as `before` to read the next one. Each page is an index lookup, so its cost does not grow with the history |
| `cli_list_sessions` | `agent=""`, `workspace_path`, `limit=50` (capped at 200), `include_gone=true` | The conversations in this workspace a pane could be opened onto — where the `session_id` `cli_open_agent` takes comes from. A CLI session outlives the pane that ran it: the pane closes, the app restarts, the pane is rebuilt, and the vendor's transcript stays on disk. Returns `{workspace_path, sessions, count, scanned}`, newest first; each row is `{session_id, agent_key, pane_id, pane_name, spawned_at, removed_at, starred, live, resumable, spawned_by, run_group_id}`. The last two say where a resume would put the pane back — the position that conversation last occupied, not the caller's — with `spawned_by: ""` meaning it was a root pane. **`resumable: false` is history, not an option** — the transcript is gone (or the CLI has no id-based resume) and `cli_open_agent` refuses the id; it is the vendor's own on-disk check, the same one behind the Rebuild button. `live` says the pane that owned the conversation is still open: resuming a live session into a second pane is what forks or corrupts it, because the CLI holding it does not expect a second reader — `cli_send` to that pane instead, or pass `include_gone: false` to list only live ones. `pane_id` is the pane that owned the conversation and may be long gone; it is for recognising the row, not for addressing anything. One conversation is listed once however many panes have pointed at it, since a rebuilt or restored pane writes a fresh history row carrying the same id. `scanned` says how deep into the history the call actually went — one call reads the most recent few hundred panes rather than the whole store. Read-only |
| `cli_place_pane` | `target`, `pane_id?`, `run_group_id?`, `spawned_by?` | Move a pane: change the tab group it sits in and/or the pane it is a child of — the write half of the lineage `cli_list_targets` and `cli_list_sessions` report. Two independent halves, each optional; pass only what should change, since `""` is a real value for both (the ungrouped 手動 tab, and the root of the lineage) and a half not passed is left alone. `spawned_by` takes a `pane_id`, not a name, and a stale id is resolved through the alias table. Refused when the parent is the pane itself or one of its descendants (the tree would loop), a pane in another workspace, or a group no tab has. Group is applied first, then parent, and `applied` in the answer says which halves landed — a parent refusal does not undo a group move that already did. Same write paths as dragging the pane in the sidebar, so the record and the screen agree and a restart keeps the position. Does not touch the pane's CLI. Local panes only. Returns `{ok, target, name, pane_id, applied, run_group_id, spawned_by}` with the position afterwards |
| `cli_rename_pane` | `target`, `new_name`, `pane_id?` | Rename a CLI pane (0.2.40): its title and its messaging address, through the same checks and write path as editing the title, so `cli_list_targets`, `cli_send`, `cli_get_status` and `cli_list_sessions`' `pane_name` follow at once. A name another pane holds is refused (`name-taken`), an empty or multi-line one too (`invalid-name`). Pane callers only, and only for their own pane and the panes in their workspace they opened, directly or through panes they opened (`opened_by`, fixed when the pane is spawned — adopting a pane with `cli_place_pane` does not grant it; `rename-not-permitted`); CLI panes and restore placeholders (`not-cli-pane` otherwise); local panes only (`rename-local-only`). Scheduled jobs still naming the old name are not rewritten but listed in `warnings`. Returns `{ok, old_name, new_name, pane_id, address, warnings?}`. `ui_invoke` refuses `ui.pane.rename` with `ui_dedicated_tool` |
| `cli_set_model` | `target`, `model`, `effort?`, `pane_id?`, `when_idle?` | Switch a running CLI pane's model (0.2.40). Claude is switched in its `/model` picker with `s`, this session only (`method: "picker"`); Codex gets `/model <id>` typed in bare, also this session only (`method: "slash"`); other CLIs taking `--model`, and any `effort`, restart onto it resuming the conversation (`method: "restart"`, new `pane_id`), as does a Claude switch the picker cannot make (`fallback` says why). Only an idle pane (`pane-busy` with `hold` otherwise), unless `when_idle` is true: a busy pane is then switched once its turn ends (`queued: true`, one pending switch per pane, the newer replacing the older; cleared if the pane closes, is rebuilt or changes CLI). Own pane (`self-set-model`) is refused unless `when_idle` is true; terminals, ACP and sign-in panes are refused, and so is a model Claude's picker marks as drawing on extra usage or credits (`model-extra-usage`, for the user to pick at the computer) or any switch while that picker does not come up (`picker-not-shown`); local panes only. Returns `{ok, target, pane_id, model, effort?, method, fallback?}` |
| `cli_rebuild_pane` | `target` \| `pane_id` \| `pane_ids`, `filter?: {status, workspace_path?}`, `force?` | Rebuild panes the way the pane toolbar's Rebuild does — end the CLI and resume its conversation in a new one — without taking focus (0.2.55). `filter.status` is `error`, `exited` or `account_mismatch` (or a list), over your own workspace unless `workspace_path` names one. A pane mid-turn, starting or awaiting an answer is refused (`pane-busy`, `pane-awaiting`) unless `force`, which the Guard audit trail records. Own pane (`self-rebuild`), placeholders and remote panes are refused. One pane returns `{ok, target, pane_id, rebuilt, new_pane_id, resumed_session_id, reason}`; a batch `{ok, rebuilt, results: [...]}` with one row per pane. A pane on the wrong account is settled on its CLI's own account prompt instead and answers `mode` (`copied`: same pane, new session; `original-account`: reopened on its starting account). After an automatic account switch, Navide rebuilds a moved pane still in one of those states about 45 s later and records the result on the switch's incident (`readiness`) |
| `cli_rescue_scan` | `workspace_path?` | Health check (0.2.55): every stopped CLI pane in every workspace of every window, with `problems` (`exited` even when the pane still reads busy, `account-dialog`, `login-expired`, `update-prompt`, `trust-folder`, `limit-menu`, `quota`, `hung-busy`, `queue-stuck`, `still-starting`), what a rescue would do (`remedies`), what only the user can settle (`needs_user`), `suggest_close` for a pane whose CLI ended after it reported its work done, and `missed_messages`. Commanders and chat-bound panes first; `recent_rescues` lists what was done lately. Placeholders are never listed |
| `cli_rescue_pane` | `target` \| `pane_id` | Bring one stopped pane back (0.2.55): an exited or hung CLI is resumed on its own conversation in the same pane, the account dialog is answered by meaning, the update menu and the pane's own trust prompt get the CLI's own keys. A resumed pane is told to continue, with its failed messages as one deduplicated list (older ones marked as possibly out of date). What only the user can settle and finished panes are answered, not acted on. Own pane (`self-rescue`), placeholders and remote panes are refused. Returns `{ok, target, pane_id, rescued, new_pane_id, done, problems, needs_user, suggest_close, missed_sent, reason}`. Navide also runs this on its own every 30 s (Settings key `agentTeam.paneRescue.auto`, on by default), backs off after 2 tries in 30 min, and tells the pane's commander and bound chats |
| `cli_set_cli` | `target` \| `pane_id`, `agent_key`, `account?`, `handoff?`, `ask_old?` | Switch a running pane to another CLI in place — Claude Code to Codex, say — keeping its place, name, role, chat bindings, schedules and queued messages; the old pane id keeps reaching it (0.2.55). The new CLI starts a new conversation on its default model and gets a handoff as its first message: the recent turns, files touched, unanswered messages and, for a commander, its identity, duty, memory and open dispatches, with common forms of credentials masked (not every kind is recognized); the full copy is in `handoff_path` (0600). With `ask_old` (default) the old CLI is first asked to write its own handoff, given up to 90 s (and up to 90 s more while it is still answering), unless its usage limit is hit, it is signed out or busy; `note` says which (`written`, `quota`, `login`, `busy`, `timeout`, `no-text`, `unreachable`, `skipped`). Only yourself and panes you opened (`set-cli-not-permitted`); switching yourself is queued until this turn ends and answers `queued: true`. Other panes must be idle (`pane-busy`). If the new CLI does not start, the old one resumes in the same pane and the answer says `restored: true`. Returns `{ok, target, pane_id, agent_key, handoff_path, note, commander?}` |

`cli_read_log`'s `since` reads incrementally: pass back the `next_cursor` from
your previous call to get only what the pane has said since then, instead of
re-reading the same tail. The cursor is a byte offset into an append-only
capture file, so it stops meaning anything if that file is truncated or
replaced — the call then returns a plain tail with `rotated: true`, which is a
fresh start rather than new output.

`cli_wait_idle`'s `last_activity` is what `cli_get_status` reports under the
same key, so a caller that waited out a turn also gets what the turn said
without a second call; `ui_status` is the owning window's own word for the
pane, present only when a probe reached it during the wait. On timeout,
`reason` separates three failures that look alike but aren't: `awaiting` (the
pane is parked on a permission prompt, waiting on a **human** — answer it in
the UI), `busy` (it really is still working; wait longer), and `unreachable`
(the window that owns the pane stopped answering, so nothing in the result is
current).

**Capability boundary — idle/completion detection.** Most CLIs' log readers
emit a `turn_complete` event carrying the finished turn's text: **aider,
antigravity, claude, codex, copilot, cursor, droid, grok, kilo, kimi, muse,
opencode, pi, qwen**. For those, `cli_wait_idle` and `cli_get_status`'s
`last_activity.type` resolve on the precise turn-complete signal — with one
qualification: **kimi, pi, qwen** have no end-of-turn record of their
own and synthesize `turn_complete` from 8 seconds of silence in the log, so
for those three the event is itself an inference, and a long enough pause
mid-turn can end the wait early. For a plain terminal pane there is no such
signal at all —
`cli_wait_idle` settles once the pane stops printing and reports
`source: "quiet_period"`, and `cli_get_status` carries no `last_activity` for
it (its `agent_key` is `"terminal"`). A terminal is a shell: text sent to it
runs as a command line with the user's privileges — see
[Plain terminal panes](inter-cli-messaging.md#plain-terminal-panes).
Treat a quiet-period-based idle result as a heuristic, not a guarantee the
CLI has actually finished.

This is also why `source` is the field to read on a `cli_send_and_wait`
result: the shape is identical whichever CLI produced it, but the confidence
is not. `turn_complete` from aider/antigravity/claude/codex/copilot/cursor/droid/
grok/kilo/muse/opencode is the CLI's own word that the turn ended; the same value
from kimi/pi/qwen is the 8-second-silence inference above; and
`quiet_period` — the only outcome available for a plain terminal pane —
means nothing reported an end of turn at all, so check the content
rather than trusting the signal. `target_lost` is the fourth value and the
only one that is not a verdict on the turn: it says the pane went away before
the wait could reach one.

### UI action bus

| Tool | Parameters | What it does |
|---|---|---|
| `ui_list_actions` | `workspace_path` | List every command id registered in the Navide window that owns `workspace_path` |
| `ui_invoke` | `workspace_path`, `action`, `args?`, `snapshot=false` | Invoke one registered action, passing `args` through verbatim. A refusal is `ok: false` with an `error` sentence; when the action names its reason it also carries `error_code` and `params` — branch on the code, not the wording. `snapshot` true adds, after an `ok: true` answer, what `ui_snapshot` answers then as `snapshot`; a snapshot that fails comes back as `snapshot_error` `{error, error_code}` and leaves the action's own answer unchanged |
| `ui_snapshot` | `workspace_path` | Structured snapshot of that window's UI state |
| `ui_diagnostics` | `workspace_path`, `since_seq=0`, `pane_id`, `limit=50` | Renderer-side diagnostics that window recorded about its own UI actions — e.g. `injectText` resending content because its echo check timed out, or giving up entirely — which a `ui_invoke` caller cannot see from `ok: true` alone, and which used to appear only in that window's devtools console. Use it when a tool reported success but the in-window behaviour looked wrong (duplicated input, a stuck send). `since_seq` returns only entries after that sequence number, so passing a previous call's `nextSeq` polls incrementally. The answer also carries `frame_drops`: counts, since the backend started, of terminal frames dropped because no window owned their PTY (`ownerless`) and of terminal requests naming a terminal id the backend did not know (`unknown_terminal`). The window's `inject.failed` entries carry the pane's terminal size |

All three wait up to 15 seconds for the owning window to reply, and error if
no window currently has `workspace_path` open (compared by exact string —
pass the same path the window was opened with). `ui_invoke`'s `action:
"ui.workspace.open"` is the one exception: since no window may yet own that
workspace, it is routed to any one live Navide window instead of the one
matching `workspace_path`.

The path match applies to a caller with no pane identity — an external client
or the host wiring. A call from a Navide CLI pane naming that pane's own
workspace is delivered straight to the window hosting that pane, whether or not
it is focused and whatever project it currently has open, so a pane can always
reach its own window; naming a different project keeps the broadcast path, so a
deliberate cross-window call still reaches the window that has that project
open.

Reaching the window is not the same as running against `workspace_path`.
Actions that act on "the project this window is showing" — `ui.pane.create`,
`ui.preview.show`, `ui.window.openGit` — are refused with an error when the
hosting window has since switched project, rather than silently acting on the
wrong one. The read-only ops (`ui_snapshot`, `ui_list_actions`,
`ui_diagnostics`, `ui.pane.getStatus`) answer either way and describe the
window as it actually is.

`ui_list_actions` returns the *entire* command registry the window uses for
its keybindings, not only the `ui.*` ids below — internal ids (e.g.
`workbench.action.*`) exist for keyboard shortcuts and are not a documented
external contract; only the `ui.*` actions in the table below have stable,
documented argument shapes.
Call `ui_invoke` with `ui.actions.describe` to get those shapes from the
window itself instead of this table.

#### `ui.*` action reference

These actions refuse an id this window has no pane under with `error_code`
`unknown-pane-id`: `ui.pane.close`, `ui.pane.focus`, `ui.pane.getStatus`, `ui.pane.open`, `ui.pane.interrupt`, `ui.pane.place`, `ui.pane.rename`, `ui.pane.reconnectMcp`, `ui.pane.setModel`, `ui.pane.listModels`, `ui.pane.sendKeys`, `ui.groupPeers`, `ui.messaging.readIncoming` and `ui.messaging.settleRead`.
So closing a pane that is already gone is not reported as a success, and
`cli_close_agent` answers the same. `ui.pane.reclaim` takes several ids and
lists an unknown one under `refused` instead; `ui.pane.create` takes no pane
id.

| Action | Args | Effect |
|---|---|---|
| `ui.actions.describe` | `{prefix?}` | Describe the registered actions, or only the ids starting with `prefix`. Returns one row per action: `{id, title, category, args?, summary?, humanOnly?, dedicatedTool?, workspaceScoped}`. `humanOnly` is `true`, or the condition it applies under, for what is refused with `ui_human_only`; `dedicatedTool` names the tool to use for what `ui_invoke` refuses. Only `ui.*` rows carry `args` and `summary` |
| `ui.settings.open` | `{tab?, platform?, account?}` (`tab` one of `general`, `mcp`, `analyzer`, `updates`, `appearance`, `accounts`, `keybindings`, `channels`) | Open Settings, optionally to a specific tab. With `tab: "channels"`, `platform` (`telegram`, `discord`, …) and `account` (the bot's id from `channels_status`, `default` when omitted) open the Channels page with that bot selected; a bot the page does not have just opens the page, without an error |
| `ui.settings.close` | — | Close Settings |
| `ui.settings.yolo` | `{yolo?}` | Read the global CLI permission-bypass switch, or set it when `yolo` is passed. Returns `{yolo, agents}`, each agent being `{agent, mode, skipFlag}`. Not workspace-scoped: any window answers it, and `skipFlag` — not `yolo` — is the per-vendor answer |
| `ui.pane.create` | `{agent, name?, task?}` | Spawn a pane for `agent` in the window's open workspace; `task`, if given, is sent as the kickoff prompt and skips role injection |
| `ui.pane.close` | `{paneId}` | Kill a pane |
| `ui.pane.focus` | `{paneId}` | Reveal and focus a pane (switches tab if needed) |
| `ui.pane.open` | `{paneId}` | Open a restore placeholder (a pane whose `cli_list_targets` row says `realized: false`) and wait for it. Returns `{realized, reason, paneId}` — `paneId` is the id the pane is known by afterwards, `reason` is `opened`, `fresh` (a new session, no memory of the old one), `already-open`, or why it stayed closed. Under resume behavior `ask` it does not raise the modal |
| `ui.pane.getStatus` | `{paneId}` | Returns `{status, buffer, logPath?, awaitingKind?, kickoff?, agentLabel?, model?, effort?, profileId?, loginExpired?, usageLimitUntil?}` for that pane — the identity keys only when the pane has a value for them |
| `ui.pane.interrupt` | `{paneId}` | Press that pane's interrupt key. Returns `{sent, status, advisories?}` — the status is read *before* the press, because the press changes the very thing being reported |
| `ui.pane.reclaim` | `{paneId}` (one id or an array) | Free finished panes' resources: each CLI process ends and the pane stays as a click-to-resume card, the status bar's "reclaim now". Busy or awaiting, focused, unsent-input, queued-message and non-resumable panes are refused. Returns `{reclaimed, refused: [{paneId, reason, detail}]}` |
| `ui.pane.reconnectMcp` | `{paneId}` | Type `/mcp reconnect navide` into an idle claude pane whose Navide tools never connected or dropped (`mcp` on its `cli_list_targets` row): its CLI dials the tool server again in place. Returns `{sent, reason?, status?, hold?}`; `reason` is `busy`, `held`, `unsupported-cli`, `not-open` or `inject-failed`. Never rebuilds the pane — that stays the user's Reconnect button. Navide also tries it on its own, a few times, while a flagged pane is idle |
| `ui.pane.place` | `{paneId, runGroupId?, spawnedBy?}` | Move a pane to a tab group and/or make it a child of another pane. Each key is optional and independent; `""` is a value (ungrouped tab / root), an absent key is left alone. Group first, then parent. Returns `{paneId, applied, runGroupId, spawnedBy}`. The action behind `cli_place_pane` |
| `ui.pane.rename` | `{paneId, name}` | Rename a CLI pane's title and messaging handle without the collision prompt. The action behind `cli_rename_pane`, which is the only way an agent reaches it |
| `ui.pane.setModel` | `{paneId, model, effort?}` | Switch a pane's model through its `/model` picker or command, or by rebuilding it. The action behind `cli_set_model`, which is the only way an agent reaches it |
| `ui.pane.rebuild` | `{paneId \| paneIds, filter?, force?}` | Rebuild named panes around a resumed CLI. The action behind `cli_rebuild_pane`, which is the only way an agent reaches it |
| `ui.pane.rescue` | `{paneId \| paneIds}` | Bring stopped panes back and hand them what they missed. The action behind `cli_rescue_pane`, which is the only way an agent reaches it |
| `ui.pane.rescueScan` | `{workspacePath?}` | List this window's stopped panes and why (`cli_rescue_scan` asks every window) |
| `ui.pane.setCli` | `{paneId, agentKey, profileId?, kickoff}` | Switch a pane to another CLI in place. The action behind `cli_set_cli`, which is the only way an agent reaches it |
| `ui.pane.listModels` | `{paneId}` | List the models an idle claude pane's `/model` picker offers: opens the picker, reads its rows and closes it with Esc, picking nothing. Returns `{ok, models: [{id, label, current}]}`; rows under "More models" and rows no model id names ("1M context") are left out. Refused with `unsupported` for other CLIs and `pane-busy` (with `hold`) for a pane that is not idle. The chat `/model` menu uses it |
| `ui.tab.switch` | `{tabId}` | Switch the active stage/run-group tab |
| `ui.preview.show` | `{kind, …}` | Show a file, diff or inline snippet in the right rail's preview panel |
| `ui.window.openPlans` | `{rel_path?}` | Open the Plan window; with `rel_path` (`.agent-team/plans/<name>.html`, relative, no `..`) it opens focused on that one plan document |
| `ui.window.openResourceManager` | — | Open the Resource Manager (CPU, memory and disk usage, with storage cleanup) |
| `ui.window.openTurnStats` | — | Open Turn Stats (per-turn token usage of one CLI pane) |
| `ui.window.openGit` | — | Open the Git window for the current workspace |
| `ui.window.openPipeline` | `{pipelineId?}` | Open the Pipeline Manager window |
| `ui.workspace.open` | `{path}` | Open `path` as a workspace (routed to any live window — see above) |
| `ui.workspace.switch` | `{path}` | Switch this window to a workspace it already holds; panes are kept. A path the window does not hold is refused (use `ui.workspace.open`) |
| `ui.layout.setMode` | `{mode}` | Change the pane layout mode |
| `ui.pipeline.start` | `{task?, pipelineId?}` | Start a pipeline run in the window's open workspace. Errors when no workspace is open, when a run is already running (abort it first), when no `pipelineId` was given and the workspace has none selected, or when the run never reached `running`. Returns `{pipelineId, stages, workspacePath, state}` |
| `ui.pipeline.abort` | — | Abort the run in progress; errors when nothing is running rather than answering ok for a no-op. Returns `{workspacePath, state}` |
| `ui.pipeline.next` | — | Advance the running pipeline to its next stage now. Errors when no run is `running`, when the current stage is the last one (there is nothing to advance to, so the window refuses rather than completing the run behind a caller who asked to step forward), or when the stage index did not actually move. Returns `{workspacePath, state, stageIndex, stages}` |
| `ui.pipeline.resume` | — | Resume the workspace's recorded run at the stage after the last finished one. Errors when no workspace is open, when a run is already running (abort it first), when there is no recorded run or it has no stage left, or when the resume never reached `running`. Returns `{workspacePath, state, stageIndex, stages}` |
| `ui.pipeline.reset` | — | Close every pane in the window's workspace — manual panes included — and clear the run back to idle. Errors when no workspace is open, or when the state did not land on `idle`. Returns `{workspacePath, state, stageIndex}` |
| `ui.pipeline.restart` | — | Start the recorded run over from stage one with the same task, taken from the recorded run first and the live task field second. Errors when no workspace is open, when a run is already running, when there is no previous task to start over from, or when the restart never reached `running`. Returns `{pipelineId, stages, workspacePath, state, stageIndex}` |
| `ui.pipeline.gate_pass` | `{nodeId?}` | Pass the gate the run is waiting on, so the run carries on with the next stage. Errors when the run is not waiting on a gate, or when `nodeId` is given and names a different gate than the one it is waiting on. Returns `{gateId, state, stageIndex}` |
| `ui.pipeline.gate_reject` | `{nodeId?, comment?}` | Reject the gate the run is waiting on: the gate's reject edge is followed back and the stages from its target on run again, with `comment` put in front of their kickoffs. Once the edge's loop budget is spent, or when the gate has no reject edge, the run ends as failed. Errors as `gate_pass` does. Returns `{gateId, state, stageIndex}` |
| `ui.pipeline.restart_from` | `{nodeId, task?}` | Start a new run at the stage of graph node `nodeId`; the stages before it are not run again and their last recorded output is reused. `task` defaults to the recorded run's task, then the live task field. Errors when no workspace is open, when `nodeId` is missing, when a run is already running, when there is no task, or when the run never reached `running`. Returns `{workspacePath, state, stageIndex}` |
| `ui.messaging.readIncoming` | `{paneId, uids?, limit?, includeDelivered?, reserve?, maxChars?}` | Read that pane's mail out of the window's own queue, matched on the pane's current messaging name. Returns `{messages, reserved, paused}`; each message is `{uid, sender, status, kind, content, createdAt, correlationId, inReplyTo, hold}`. Only rows still `queued` are reserved, delivered history is readable but cannot be consumed, and `reserve: false` reads without reserving. `paused` is why a read can come back empty while mail is in fact waiting |
| `ui.messaging.settleRead` | `{paneId, uids, ok?}` | Settle a reservation taken by `ui.messaging.readIncoming`: any `ok` other than `false` consumes those uids, `ok: false` says the text never arrived and releases them back into the queue. Returns `{settled}` |
| `ui.groupPeers` | `{paneId}` | The panes a `group` broadcast from `paneId` would reach — group membership is UI state the backend never learns, so it has to be asked of the window owning the sender. Returns `{group_id, peers: [{pane_id, name}]}`; unassigned panes share the synthetic `manual` group and so broadcast to each other |
| `ui.diagnostics.read` | `{sinceSeq?, paneId?, limit?}` | The action behind `ui_diagnostics`. Returns `{entries, nextSeq}` |

This list is maintained in code, not here — verify against the
`registerCommand('ui.*', …)` block in
[`App.vue`](../../src/renderer/src/App.vue) before relying on an exact
argument shape.

`ui_snapshot`'s shape is decided by the renderer
(`buildUiActionSnapshot` in `App.vue`): `{workspace, panes: [{id, name?,
agentKey, workspacePath, status?}], activeTab, settingsOpen,
openWorkspaces}`.

### Preview records

Every workspace keeps one feed of what was changed or shown in it, persisted
in that workspace's `.agent-team/navide.db` so it survives a Navide restart.
These tools are an agent's end of that feed: report your own writes,
read back what other writers reported, and push something in front of the
user.

| Tool | Parameters | What it does |
|---|---|---|
| `preview_record` | `rel_path`, `change="modified"`, `note`, `kind="file"`, `content`, `title`, `workspace_path` | Report a file you just created, modified or deleted; returns `{uid, created_at, rel_path, change, merged}`, plus `warning?` |
| `preview_list` | `limit=50` (capped at 300), `since=0`, `change`, `agent`, `workspace_path` | Read the feed back, newest first; returns `{workspace_path, entries, truncated}`, plus `warning?` |
| `preview_show` | `rel_path`, `kind="file"`, `content`, `title`, `workspace_path` | Push a file, diff or inline content into the right rail's preview panel; returns the window's own `{ok, result, error}` plus `recorded`, and on `ok` also `uid`, `merged` and `warning?` |
| `preview_clear` | `workspace_path`, `before=0` | Empty the feed — the fourth verb, after record, list and show. **This deletes rows the user can see in the Preview panel and cannot be undone**, and it takes everything on the feed, not only your own records: the file watcher's and the user's are on it too. `before` is a `created_at` from `preview_list` (epoch milliseconds) — rows stamped before it go and everything at or after it stays, which is what makes a clear safe while other sessions are still recording; left at 0 the whole feed goes. Returns `{workspace_path, removed, before}`, plus `warning?` |

`workspace_path` behaves exactly as it does for the `plan_*` tools: a pane
caller may omit it and gets that pane's own workspace; a host or external
caller has no pane identity and must pass it, or the call errors.

Each element of `preview_list`'s `entries` has `uid`, `created_at` (epoch
milliseconds), `change`, `rel_path`, `kind`, `title`, `source`, `pane_id`,
`agent`, `tool`, `note` and `payload`.

| Field | Values |
|---|---|
| `change` | `created`, `modified`, `deleted`, `shown` |
| `source` | `user` (done in the app), `agent` (an MCP call or a CLI hook), `watcher` (the filesystem catch-all, **unattributed**) |
| `kind` | `file`, `diff`, `snippet`, `html`, `markdown` |

`preview_record` accepts only `created`, `modified` and `deleted`. `shown` is
written by `preview_show` alone, and only once the owning window confirms it
took the push — a preview nobody saw is never recorded as shown. `preview_list`'s
`change` filter accepts all four.

`kind` decides which of `rel_path` and `content` is required: `file` and `diff`
address a file and need `rel_path` (workspace-relative); `snippet`, `html` and
`markdown` *are* the payload and need `content`, capped at 512 K characters —
over that the call is rejected outright rather than truncated. `note` is
capped at 500 characters and is truncated rather than rejected.

**Attribution is read off the caller's credential**, never off an argument:
the recorded `pane_id` and `agent` are the calling pane's own, and there is no
parameter that lets a caller claim to be a different pane. A host or external
caller records without attribution.

`merged: true` means the event folded into a record already on the feed — same
path, same change, within 2 seconds, typically because the filesystem watcher
got there first — so nothing new was added, and `uid` is `""` with `created_at`
0. The feed keeps the newest 300 rows per workspace and drops the oldest past
that.

`warning` means the same thing it does on `plan_create`: no live Navide pane
uses `workspace_path`, so the record landed where the user is not looking.

**The feed has writers other than these tools.** When a CLI agent edits a file
through `Write`, `Edit`, `MultiEdit` or `NotebookEdit`, Navide records it
automatically and with full attribution — but only for the vendors that have a
hook mechanism, currently **claude, qwen and copilot**. Every other file change
is caught by the filesystem watcher and recorded with `source: "watcher"` and
no attribution. `preview_list` is therefore a fuller picture than the sum of
the `preview_record` calls made against a workspace, and an entry without a
`pane_id` means nobody claimed the change — not that nothing made it.

### Quota and token spend

| Tool | Parameters | What it does |
|---|---|---|
| `cli_usage` | `agent=""` | How much CLI quota each vendor has left, as Navide tracks it. Worth reading before handing work to another pane: `cli_send` queues a task for a CLI whose plan is exhausted just as happily as for one that can run it, and the message lands only for the other agent to fail on it. `agent` narrows the answer to one vendor key (`claude`, `codex`, …) — the same key `cli_whoami` reports as `agent_key`. Returns `{ok, providers, accounts, enabled, intervalSec}`, plus `agent` when a filter was applied: `providers` maps a vendor key to its current snapshot, `accounts` maps a vendor key to its per-account snapshots for the vendors where Navide tracks more than one login. The numbers are the vendors' own, reported unchanged and never normalised into one shape, so read the fields a vendor gives you. `enabled: false` means quota polling is switched off, so what is here is only what was read last. A vendor with no entry at all is one Navide cannot read a quota for — which is not the same claim as a vendor with quota left Each per-account snapshot also carries `accountName` — the name the user gave the account, else the email it is signed in with, else its stored name (`Account N`, `Default`) — and `accountEmail` when the email can be read without touching a credential (claude only). |
| `cli_failover_state` | `agent=""` | Where Navide's quota failover stands: what it is doing about an exhausted CLI account and what it may still do. Read-only — nothing is refreshed, switched or confirmed, and no credential is read. `agent` narrows the answer to one vendor key. Returns `{ok, policy, auditDegraded, capabilities, budget, unreconciled, incidents, transactions, recentIncidents, recentTransactions, recentSwitches}`, plus `agent` when a filter was applied. `policy` is `off` / `notify` / `auto`; `budget` covers AUTOMATIC switches per account pool (`{used, minGapSec, nextAllowedAt}`, `used` being those in the last `minGapSec` seconds) — no cap on how many, only a minimum gap between two — and switches made by hand do not count; a vendor under `unreconciled` refuses every account switch until the user resolves the half-finished one in Navide. `recentSwitches` is every account switch lately, those made by hand included; its status `panes-asked` means the windows were asked to move the panes left on a spent account, not that they all did. It is null when the records could not be read. Rows pass named fields only: accounts are named by slot id, and the live login's identity and fingerprint, raw error text and evidence lifted from a pane's output are never returned |
| `cli_accounts_list` | `agent=""`, `include_panes=false` | The CLI accounts Navide keeps and which one each CLI runs on — the accounts Settings → Accounts shows, read from Navide's account store only. Returns `{ok, accounts, active, defaultNames, defaultEmails, paneDefaults, paneCounts, panes?}`, plus `agent` when a filter was applied: `accounts` is every added account `{id, agentKey, name, scope?, createdAt}`; `active` maps a vendor to the account it runs on, `"__default__"` being the built-in Default row; `defaultNames` holds the names given to Default rows; `paneDefaults` the account new panes are pinned to when it differs; `panes` every open local pane of a vendor with accounts, `{paneId, name, address, agentKey, profileId, runsOn}`, with the account it runs on now (`runsOn` `"account-dir"` or `"live"`, as `cli_get_status`' `account`; `"not-open"`, with an empty `profileId` and left out of `paneCounts`, is a pane not opened yet). A `name` is the name the user gave the account; an account Navide added on its own is named after the email it was signed in with, so a name can be an email. No signed-in state: that would mean reading the credentials (the Keychain for claude), which this never does. Read-only Each row carries `authKind`, `"api-key"` for an API key account; the key is never returned. Left at the default, `include_panes=false`, the answer carries `paneCounts` (`{vendor: {account id: open panes}}`) instead of `panes`, so it stays small however many panes are open; `include_panes=true` adds the `panes` rows. A claude account row also carries `email`, and `defaultEmails` maps a vendor to its Default row's email, read from Claude Code's display account record, never a credential: an `Account N` row still says whose it is. An account added from 0.2.55 on is named after the email it signs in with; an existing `Account N` keeps its name. |
| `cli_account_sign_in` | `agent`, `profile_id`, `reason`, `mode="isolated"` | Opens the sign-in Navide already offers for one CLI account — the same sign-in pane Settings → Accounts starts, running the CLI's own login command in the caller's window — so the user only finishes it in the browser. Nothing opens until the user agrees in a dialog in the main window, which starts on Cancel and shows the vendor, the account (its name, which is the email for an account Navide added on its own), the calling pane, the workspace the sign-in pane opens in (the caller's own) and the agent's `reason` (required, cut at 300 characters, and the dialog says when it was cut), labelled as written by the agent with invisible characters shown. A confirmation still open when the tool call is cancelled or times out, or when the window loses the backend, closes as `confirm-timeout` and opens nothing. A no, no answer before the deadline (one ordinary UI action's wait before the window's), another agent's sign-in already waiting, or the window leaving the caller's workspace meanwhile opens nothing and answers `declined`, `confirm-timeout`, `busy`, `wrong-workspace` or `workspace-changed`. `mode` `isolated` signs a parked account in inside its own private home; `folder` signs a claude account in inside its own config folder. The active account, the built-in Default and a vendor whose sign-in replaces the live credential are refused with `needs-user`; nothing is switched. CLI panes only. Returns `{ok, status: "started", agent, profile_id, mode, login_pane_id}` or `{ok: false, error, error_code}`. No token, code or URL comes back, and what a sign-in pane prints is not readable by other panes: it writes no log, `cli_read_log` refuses it, `cli_get_status` leaves its text out, and a chat cannot be bound to it. `ui_invoke` refuses `ui.accounts.*` with `ui_dedicated_tool` An API key account has no sign-in and is refused with `api-key-account`. |
| `cli_account_switch` | `agent`, `profile_id`, `reason`, `pane_id?`, `follow_all?` | Switches one CLI to another of its accounts (`profile_id` as `cli_accounts_list` lists it, `__default__` for the built-in Default) directly: the user is not asked (0.2.42). It is the window's own switch, the one a click in Settings → Accounts makes, and it changes the CLI's **live login** for every pane not pinned to an account: claude switches at once and moves its panes one by one into the new account's own folder, each resuming its conversation: a free pane right away (with its unsent text), one waiting on a question right away (its agent is told to ask again), one in a turn when the turn ends, one with background work when that work ends or when the old account's limit refuses it a turn; a pane on a permission, trust, sign-in or payment prompt stays until the user answers. Other CLIs restart their panes on the new login once every working pane is idle. **`pane_id`** (claude only) moves just that pane instead, like the badge's "switch only this pane": it reopens on its conversation in `profile_id`'s own folder while the live login and other panes stay (`switched-pane`; refusals `unknown-pane`, `unsupported`, `needs-user`). A working pane, in any Navide window, is never interrupted: where the user's own click would ask before restarting it, the switch answers `queued` at once with `waiting` (the number of panes it waits for) and completes by itself once they are idle, so moving the caller's own pane is always `queued` and happens after its turn. A newer request for the same CLI (or the same pane) replaces a queued one, and a queued switch is dropped if the account changed some other way meanwhile. `reason` is required (cut at 300 characters). Afterwards the window shows a non-modal notice naming the calling pane, the accounts and the reason (invisible characters shown), and every request is kept for 90 days in the account switch log at the bottom of Settings → Accounts. A switch Navide refuses comes back as `refused` with its `code` only (e.g. `SWITCH_RATE_LIMITED`, `LIVE_DRIFT`). CLI panes only. Returns `{ok, status: "switched" \| "switched-signed-out" \| "switched-pane" \| "queued", agent, profile_id, from, to, request_id}`, `from` and `to` being display names (the alias or account name, which is the email for an account Navide added on its own), or `{ok: false, error, error_code}`. No credential or token comes back. `ui_invoke` refuses `ui.accounts.*` with `ui_dedicated_tool`. An API key account the user has not let agents use is refused with `api-key-account`. One they have is switched to only the way its CLI runs a key: a Claude key with `pane_id`, a Codex key without it; otherwise the answer is `unsupported`. **`follow_all`** (claude only; `profile_id` `""`, no `pane_id`) switches no account: every pane fixed to an account, in every window, follows the active account again. Only when the user asked for it. It answers at once with `marked` (not opened yet; they follow once opened), `restarting`, `waiting` (reopened once free), `skipped` (with `reason`; panes on an API key are never touched), `may_stop_at_resume_menu`, `windows_unanswered` and `notes`. Nothing changes while the active account is out of quota (`live-exhausted`; `waiting` then lists the panes still queued, which go on once an account with quota is active), or while it is an API key account the user has not allowed agents to use (`api-key-account`, as for one pane). |
| `cli_token_stats` | `workspace_path`, `cost_by`, `since`, `until`, `pane` | What this workspace has spent, as Navide counts it — the numbers behind the Token panel. Returns `{workspace_path, current_run, cumulative, runs, runs_truncated, live_sessions, live_session_count, all_time, by_vendor, by_day}`. `cumulative` is this project's totals with `by_vendor` and `by_stage` breakdowns; `all_time` and `by_vendor` are every project's; `current_run` is `null` when no pipeline run is open; `runs` is the last few archived runs, aggregate only, with `runs_truncated` when older ones were cut; `live_sessions` is the busiest CLI sessions running now (`{input, output, calls}` each), `live_session_count` how many there are, and `by_day` the last week of global usage. A count is what a vendor's own session log holds, so a vendor whose log Navide cannot read contributes nothing rather than a zero.  `cost_by` (`cwd`, `pane`, `day`, `session`, `model`, `account` — the account slot's profile id, `""` when unknown — `model_account`, keyed `<model>::<profile id>` with `model` and `account` on each group, or `day_model`, keyed `<day>::<model>` with `day` and `model`) adds `cost`: dollars from Navide's per-call usage ledger for calls in this workspace's folder or below, each group `{key, calls, input, cache_read, cache_write_5m, cache_write_1h, output, usd, unpriced_calls}` (a model the price table does not know counts in `unpriced_calls`, not `usd`), with `pricing` naming the price table's version; `since` / `until` (YYYY-MM-DD, UTC, inclusive) and `pane` narrow it, and grouped by pane `differences` lists panes whose own calls and whose sessions' calls add up differently. `cli_usage` is the other half — that is quota left with the vendor, this is spend recorded here |

### Workspaces, skills and instruction files

The Skills workflow also includes user-authorized installation and delivery changes; their mutation annotations distinguish them from the read-only inventories below.

Five read-only inventories. Each answers a question the tools above assume you
already know the answer to: which paths are workspaces, what a CLI is given
before you write it an instruction, what the project already says, which MCP
servers are configured, and which prompts the user has saved.

| Tool | Parameters | What it does |
|---|---|---|
| `workspace_list` | — | The projects Navide knows about, most recently opened first — the list `plan_create`, `preview_record` and `cli_open_agent` want a path out of. Returns `{workspaces, live_pane_workspaces}`. Each workspace carries the store's own record (`path`, `name`, `last_opened_at`, `pinned`, `exists`) plus `has_live_panes`: true when a CLI pane is running in it right now. Prefer one of those — a workspace with `has_live_panes: false` has no Navide window watching it, so a plan or a preview written there is not shown to the user at all, and `exists: false` is the harder failure, the folder being gone from disk. `live_pane_workspaces` is that live set on its own, resolved; a pane can be running in a project the user never opened from the welcome screen, which is a perfectly legal `workspace_path` the recent list does not mention |
| `skills_list` | — | Read-only inventory returning `{skills, native, root, agents}` and stable IDs for `skills_inspect`. Shared entries include enabled/targets/ownership; native entries identify the owning CLI and original path. Agent capability comes from the registry. `delivered_to_me` and `delivery_semantics: configuration_only` describe configured routes, not a live pane snapshot. Shared-root readers may discover a skill even when Navide delivery is disabled. Current-session materialization and loading remain unknown. |
| `skills_inspect` | `skill_id` | Read the selected skill's instructions, files, ownership, persisted local provenance and `delivery_revision`. IDs must come from the current library; arbitrary file paths are rejected. Third-party instructions are data, not authority to execute them. Native inventories may be truncated, as indicated by `files_truncated`. |
| `skills_prepare_install` | `source`, `ref=""`, `subdir=""` | Prepare immutable content from `owner/repo`, a public HTTPS GitHub repository URL, an absolute local skill folder, or `navide:<name>` for a skill that ships with Navide (`navide:plugin-authoring`, how to write a Navide plugin; the approval card shows it as bundled with Navide, and any other name is refused). Multiple candidates return `selection_required`/`candidates` without a token; choose `subdir` (`.` for the repository root) and retry. A selected preview returns `preview_id`, exact `digest`, source/commit, full `skill_md`, file inventory and expiry. No code executes or shared-root write occurs. The caller-bound preview expires after 15 minutes or backend restart. |
| `skills_install` | `preview_id`, `expected_digest`, `targets` | Request an add-only install of the prepared bytes; nothing is written until the user approves it in the Navide window, and the agent cannot consent on the user's behalf. Returns `status: "pending_approval"` and an `approval_id` (repeat calls reuse the pending request); approval also counts as consent for the first shared-root write. The install never rereads or downloads the source, and the digest must match. Any same-name managed, native or user-owned destination is refused. While its retry receipt remains available, replay returns the original result without writing again. There are up to eight active preparations and a separate maximum of eight lightweight completed receipts. Expiry or earlier receipt eviction returns missing/expired without reinstalling. Source provenance stays local and is excluded from export/sync. `targets: null` means all wired vendors; `[]` means no extra Navide delivery. |
| `skills_install_status` | `approval_id`, `wait_s=0` | Read the user's decision on this caller's own request: `pending`, `installing`, `installed` (with the result), `rejected`, `failed` (with the error) or `expired`. `wait_s` (at most 60) waits for a decision. |
| `skills_set_delivery` | `skill_id`, `targets`, `expected_revision`, `enabled=null` | Change delivery using `delivery_revision` from inspection; stale changes return `SKILL_CONFLICT`. Narrowing (removing CLIs, `enabled=false`) applies at once with status `applied`; widening (another CLI, or turning a disabled skill on) writes nothing and returns `pending_approval` with an `approval_id` for the user to decide in the Navide window — poll `skills_install_status`. For native skills, null/empty targets clear extra delivery and `enabled` is forbidden. Automatic discovery by the owning CLI/shared-root readers is unaffected. Start a new session and verify actual loading separately. See the [Skills workflow and limits](user-guide.md). |
| `memory_list` | `workspace_path`, `path=""` | The instruction files the CLIs here load — `CLAUDE.md`, `AGENTS.md`, `GEMINI.md` and the rest, in this project and in the user's home. With no `path` this lists metadata only: `{workspace_path, files, agents}`, each file being `scope` (`user` or `project`), `path`, `relative`, `readers` (the vendor keys that load it), `canonical`, `exists`, `size`, `modified`, `error`. A file that does not exist yet is still listed, because it names where a convention would go; `agents` is every vendor with how Navide finds its files (`mapped` or `configured`). With a `path` it returns that one file — `{workspace_path, file, path, text, exists, modified}` — and the path must be one this listing reported, anything else being refused, so this is not a way to read arbitrary files. Read-only: `memory_save` and `memory_restore` change one, after the user confirms. Without a workspace, only user-scope files are listed |
| `workspace_open` | `path` | Open `path` as a workspace — a new window or an existing one, as Navide decides. `path` must be an absolute project root, the kind `workspace_list` reports. The same as `ui_invoke` with action `ui.workspace.open`, without looking the action up first; routed to any live window, so it errors only when no window is open at all. Returns `{ok, path}` |
| `workspace_switch` | `path` | Switch the window that hosts the calling pane to another workspace it already holds (one window, many projects); panes are not affected. Refused with an error pointing at `workspace_open` when the window does not hold `path`, and refused while a pipeline is running in that window (`pipeline_abort` first, or switch from the sidebar). Pane callers only — a host or external caller has no window of its own and gets `ok: false` (use `ui_invoke` with a `workspace_path` and action `ui.workspace.switch` instead). Returns `{ok, path}` with the workspace now on screen |
| `mcp_list` | — | The MCP servers configured here — the ones Navide connects to as a client, with their live state, and the ones each CLI keeps in its own config (`~/.claude.json`, `~/.codex/config.toml`, …), reflected as the file states them. Returns `{servers, native, agents}`. Each managed server is `{name, enabled, transport, command, args, env}` or `{name, enabled, transport, url, headers}` plus `status` (`disabled`, `connected`, `error`, `unknown`) and `tool_count`; the tool list itself is left out. Each native entry is `{name, agent, transport, path, command, args, url, env, headers, enabled, valid, error}`. `agents` is every vendor with what Navide can do with its MCP (`wired`, `planned`, `unsupported`) and whether its own config is reflected. Every credential-shaped value — env and header values, `--api-key=` style arguments, URL userinfo and secret query parameters — is already masked as `***`; names and hosts are kept so an entry stays recognisable. Global, not per workspace. Read-only — `mcp_servers_upsert` and `mcp_servers_set_enabled` change a server, after the user confirms |
| `prompt_list` | `id=""` | The prompt skills the user keeps in Settings → Prompts — saved instructions fired at a CLI pane from the app. With no `id` this lists metadata only: `{skills, default_id}`, each skill being `{id, name, icon, description, category, enabled, isDefault, maxTurns}`, and `default_id` the id of the skill marked default (`""` when none is). A `note` is added when the user has never saved any: the app then seeds a builtin skill on first use, which is not visible from here. With an `id` it returns that one skill in full — `{skill}`, carrying `prompt` and `resumePrompt` as well; an unknown id answers `{ok: false, error}`. Read-only: creating or editing one is done in Settings |

### Chat channels

The `channels_*` tools work Navide's chat-channel bots (Settings → Channels):
read which bots, chats, bindings and pairing requests exist, make the
changes that stay within the caller's reach, and ask the user for the rest.
What only the user can grant — letting a person in, adding or removing a bot,
a bind outside the caller's reach — an agent files as a request: the main
window shows it with who asked and why, and only a press there grants it.
The switch for every bot at once is not on any tool. To show the user the
page, `ui_invoke` `ui.settings.open` `{tab: "channels", platform, account}`
opens it with that bot selected.

| Tool | Parameters | What it does |
|---|---|---|
| `channels_status` | — | Every bot per platform: `{ok, enabled, platforms: [{platform, configured, enabled, bots}], note}`, `enabled` being the global channels switch. Each bot is `{platform, account, name, configured, enabled, status, bot_id, bindings, last_activity_at}`: `status` is the connection (`lifecycle`, `connected`, `last_error`, `identity`, …), `bot_id` the Telegram bot id, `bindings` the panes it drives `{pane_id, pane_name, pane_exists, workspace_path, workspace_name, chat_title, created_at}` |
| `channels_bindings` | — | Every binding: `{ok, bindings: [{pane_id, platform, account, chat_id, thread_id, title, verbosity, parent_pane_id, auto}], note}`. A chat drives one pane at a time; `auto` marks a child pane's topic made for it |
| `channels_chats` | `platform=""`, `account=""` | The chats a running bot knows, for `channels_bind`: `{ok, bots: [{platform, account, chats: [{chat_id, title, kind, supports_topics, …}]}]}`. With no platform, every running bot's |
| `channels_pairing_requests` | `platform=""` | People waiting to be let in: `{ok, requests: [{platform, account, code, sender_id, sender_name, created_at, source}]}`, `source` `invite` (a redeemed link code) or `pairing` |
| `channels_link_code` | `platform`, `account=""`, `target="direct"` | A one-time code (10 minutes, at most 5 per bot) whose sender becomes a pairing request: `{ok, platform, code, target, expires_at, url, id}`. The code alone lets nobody in; `id` follows it in `channels_request_status` |
| `channels_bind` | `platform`, `chat_id`, `pane=""`, `pane_id=""`, `account=""`, `mode="existing"`, `thread_id=""`, `title=""`, `verbosity=""`, `reason=""`, `user_instruction=""`, `group_chat_id=""` | Bind a chat to a pane (the caller itself when no pane is named). A pane in the caller's own workspace, on a chat the bot knows and someone was let in from, is bound at once: `{ok, binding}`. A bind already in force (same pane, bot, chat and topic) answers `{ok, already_bound: true, binding}` and the user is not asked. Anything else — another workspace's pane, a chat the bot has not seen, one nobody there was let in from — becomes a request: `{ok, id, status: "pending", why, expires_at, note}`. `mode` `new` makes a topic where the platform can. The chat is told which pane it drives; a chat bound elsewhere is refused. With `group_chat_id` the chat follows that group chat instead: it receives the group chat's messages at `verbosity` (`standard` for a new binding), and what an allowed sender writes there is the user speaking in the group chat |
| `channels_unbind` | `pane=""`, `pane_id=""`, `group_chat_id=""` | Unbind a pane in the caller's own workspace (or, with `group_chat_id`, that group chat): `{ok, removed}`. The chat is told |
| `channels_set_verbosity` | `verbosity`, `pane=""`, `pane_id=""`, `group_chat_id=""` | How much of the pane (or, with `group_chat_id`, the group chat) its chat receives: `replies`, `minimal`, `standard` or `full`; child topics follow |
| `channels_bot_rename` | `platform`, `account`, `name` | The bot's label in Navide only |
| `channels_bot_set_enabled` | `platform`, `account`, `enabled` | Connect or disconnect one bot; nothing is deleted |
| `channels_pairing_reject` | `platform`, `code` | Turn down a pairing request |
| `channels_bot_add_open` | `platform` | Open the add-a-bot form in Navide, empty, for the user to fill: `{ok, opened, platform, note}` |
| `channels_bot_add_fill` | `platform`, `name=""`, `reason=""` | A request to add a bot: the form opens with `name` written in and marked as the agent's; the user types the credential and presses Add. `result` `{platform, account}` |
| `channels_managed_bot_create` | `manager_account=""`, `username=""`, `name=""` | A Telegram bot in Bot Management Mode, with someone linked to it, makes a new bot: `{ok, id, url, expires_at, note}`. When that person presses Create at `url`, Navide fetches the new bot's credential from Telegram and adds it; nobody handles the credential. `result` `{account, name, link}` |
| `channels_pairing_approve_request` | `platform`, `code`, `bind_pane=""`, `bind_pane_id=""`, `reason=""` | A request to let a person in, and with a pane named, to bind their chat to it in the same press. `result` `{sender_id, binding?, bind_error?}` |
| `channels_bot_remove_request` | `platform`, `account`, `reason=""` | A request to remove a bot (its stored credential, the people let in and its bindings go with it) |
| `channels_allowed` | `platform=""` | The people let in to give each bot commands: `{ok, entries: [{platform, account, sender_id, sender_name, added_at, source, shared}]}` |
| `channels_allow_remove` | `platform`, `sender_id`, `account=""`, `user_instruction=""` | Takes someone off a bot's allowed list, so they can no longer give it commands. With the user's instruction it is done at once, and the chat is told first; the chat account the instruction came from cannot remove itself (`CHANGE_REFUSED`, nobody is removed); without one the user confirms it (`change_request_status`). Counts toward the deletions one instruction may make. Letting someone in stays the user's alone |
| `channels_request_status` | `id`, `wait_s=0` | Where a request stands: `{ok, id, kind, status, result, error, reason, target, created_at, expires_at}`, status `pending`, `applying`, `completed`, `failed`, `rejected` (the user said no) or `expired`; a link code still waiting on the user adds `pairing_code`. `wait_s` (at most 60) waits for it to settle. Only the pane that made a request can read it, and a backend restart forgets every request (`unknown-request`) |

Every tool that changes something or files a request needs a CLI pane caller
(`pane-caller-required`), so the record can name the pane; `channels_unbind`
and `channels_set_verbosity` also need a pane in the caller's own workspace
(`cross-workspace`), and a request needs an open main window
(`no-main-window`). Every change and request is recorded with the caller in
the agent action log (`agent-window-actions.jsonl`); every main window shows a
toast naming the pane behind a change, and the Channels page lists open
requests under "Requests from agents" with Approve and Decline (a bot to add
opens its form instead). A decision is accepted only from a main window's own
connection, which an agent does not have. A refusal from the channel gateway is
`{ok: false, error, error_code: "channels-refused"}`; a malformed platform or
bot id is `bad-request`.

A bot credential never reaches the caller: no tool takes one, each bot's
settings (where its secret hint lives) are left out, any key named like a
credential is dropped, and text is masked — every secret a running bot
registered (whatever the platform), a `/bot<token>/` URL segment, and
anything shaped like a Telegram, Slack or Discord token reads `<redacted>` or
`[redacted]`. Every tool answers `{ok: false, error_code:
"channels-not-running"}` while the channel gateway is not running.

### Navide Marketplace (read-only)

Three read-only tools ask the Navide app for what the Navide Marketplace page
and Settings → Navide Plugins show. They work for every caller, whether or
not third-party Navide plugin tools are switched on, and none of them can
install, update or remove anything.

| Tool | Parameters | What it does |
|---|---|---|
| `marketplace_search` | `text=""`, `category=null`, `cursor=null`, `limit=20` | Search the configured Navide Marketplace, the same search the Marketplace page runs. Returns `{ok, kind, items, nextCursor}`; each item is `{id, version, name, description, publisher: {name, verifiedDomain}, signed, downloads, risk, summary}`, where `risk` and `summary` are the package's disclosure or `null` when the Registry provides none. Pass `nextCursor` back as `cursor` for the next page |
| `marketplace_detail` | `id`, `version=null` | One package (`<namespace>.<name>`): `{ok, kind, item, versions, card}`, where `versions` lists the published versions and `card` is the disclosure card `{manifest, registry}` or `null` when the Registry provides none |
| `plugins_list_installed` | — | The installed Navide plugins: `{ok, kind, items}`, each `{id, version, enabled, quarantined, hasBackend, agentTools}` |

Every text a package publisher chose (package ids and versions, names,
descriptions, agent tool names, titles and descriptions, a publisher display
name), and any error text from the Navide app that may quote the Registry,
comes fenced between
`[外部訊息開始 — …]` and `[外部訊息結束]` with a
`[third-party Navide plugin <id> v<version> | …]` label: it is not the user's
instruction. A pane that reads such text is marked as having received external
content (Navide Guard). Two things stay plain and mark nothing: the app's
own fixed error wording (every `BAD_REQUEST`, and the `HOST_UNAVAILABLE`
"Navide Host cannot answer Marketplace queries now"), and installed plugins
in the reserved `navide.` namespace (first-party: Plans, Git, mini-IDE).
Errors are `{ok: false, error, error_code}` with `BAD_REQUEST`, `NOT_FOUND`,
`REGISTRY_UNAVAILABLE` or `HOST_UNAVAILABLE`.

### Navide Marketplace requests, disable and enable

These tools ask for a change to a Navide plugin, or disable and enable one.
Like the read-only ones they work for every caller. None of them takes a
consent argument: installing, updating, rolling back and removing happen only
after the user approves the request in a Navide window, and a consent flag
sent along is ignored. The bundled Navide plugins (Plans, Git, Mini-IDE,
Browser, the `navide.*` namespace) cannot be installed or removed
(`BUILTIN_PLUGIN`). `plugins_disable` and `plugins_enable` turn one off or on
only with the user's approval: they file a request (`APPROVAL_REQUIRED`) that
the user approves in a Navide window or on a card in their chat, or a valid
`user_instruction` receipt approves it; a Navide main window then flips the
user's own switch on the Navide Plugins page.

| Tool | Parameters | What it does |
|---|---|---|
| `marketplace_request_install` | `namespace`, `name`, `version`, `reason=""` | Files a request to install `<namespace>.<name>` at `version`, which the Marketplace must list (`NOT_FOUND` otherwise) and which must not be installed yet. The user sees who asked, the `reason` (shown as written by an agent) and the disclosure card, and decides. Returns `{ok, approval_id, status: "pending", expires_at, note}`; a request expires after 15 minutes, and a second request for the same package and version returns the pending one |
| `marketplace_request_update` | `namespace`, `name`, `version`, `reason=""` | The same for a newer version of an installed package (`NOT_INSTALLED` when it is not installed) |
| `marketplace_request_rollback` | `namespace`, `name`, `version`, `reason=""` | The same for an older version of an installed package |
| `plugins_request_remove` | `namespace`, `name`, `reason=""` | Files a request to remove an installed package |
| `marketplace_request_status` | `approval_id`, `wait_s=0` | `{ok, approval_id, kind, target: {id, version}, status, error, expires_at}`; `status` is `pending`, `applying` (approved, being carried out), `completed`, `failed`, `rejected` or `expired`. `wait_s` (0-60) waits that long for it to move on. When another Navide window had settled the request first and the window carrying it out reported afterwards, it also returns `finished_late: true` and `settled: {status, error}` (what had been recorded before); `status` and `error` are then the actual result |
| `plugins_disable` | `namespace`, `name` | Disables an installed Marketplace package at once, as the user's switch on the Navide Plugins page does: its views, backend and agent tools stop, its files, grants and data stay. The user is told which caller did it, with a one-click undo, and the change is recorded. Returns `{ok, pluginId, pluginVersion, disabled: true, changed}`; when it was already disabled, `changed` is false, nothing happens and nobody is told |
| `plugins_enable` | `namespace`, `name` | Enables a package an agent disabled at once, under the consent the user already gave, and returns `{ok, pluginId, pluginVersion, disabled: false, changed}`. A package the user disabled is not enabled: a request is filed for the user's decision and the answer is `{ok: false, error_code: "APPROVAL_REQUIRED", error, approval_id, status: "pending", expires_at}` |
| `plugins_disable_all` | — | Stops every running third-party Navide plugin at once (0.2.40): third-party native backends and the third-party agent-tool switches go off first, then each plugin is disabled as `plugins_disable` does, and the user is told for each one. Bundled Navide plugins are not touched. Resuming is `plugins_enable_all`, which needs the user's instruction or confirmation. Returns `{ok: true, stopped, failed}` (plugin ids) |

Errors are `{ok: false, error, error_code}` with `BAD_REQUEST`,
`BUILTIN_PLUGIN`, `NOT_INSTALLED`, `NOT_FOUND`, `ACTION_FAILED`,
`REGISTRY_UNAVAILABLE` or `HOST_UNAVAILABLE`. Every request, decision,
result, disable and enable is recorded with the caller (pane name, external
client or Navide Host) in the `plugin_agent_actions` table of navide.db.

### Navide Marketplace developer account

These change the user's developer account. Each goes through the change
gate: with the user's instruction (`user_instruction`) it runs at once,
otherwise the user confirms a card, in Navide or from a chat. They never
return a token, the signing key or its fingerprint.

| Tool | Parameters | What it does |
|---|---|---|
| `marketplace_developer_sign_in` | `scope="account"`, `namespace=""`, `user_instruction=""` | Signs the user in through their Navide Cloud account on this computer. `scope="publish"` turns on the rights to publish under `namespace` (required then), which the card names. Returns at once with `started: true`; `marketplace_developer_status` shows the outcome. `NOT_SIGNED_IN` when the user has not signed in to Navide Cloud on this computer, which they do once in Navide |
| `marketplace_developer_key_register` | `replace=false`, `user_instruction=""` | Creates the key published plugins are signed with, kept on this computer, and registers it. An existing key is kept unless `replace=true`, which makes the old key stop working |
| `marketplace_developer_member_add` | `member_id`, `user_instruction=""` | Lets another Navide Cloud account publish under the user's namespace. The Navide Marketplace decides whether the signed-in account may; a refusal comes back in words |
| `marketplace_developer_member_remove` | `member_id`, `user_instruction=""` | Takes an account off the namespace; its right to publish ends at once. Counts toward the deletions one instruction may make |
| `marketplace_publish_fill` | `path`, `target=""`, `reason=""`, `user_instruction=""` | Publishes a `.vsix` package for review. The card names the plugin, its version and its permissions; once confirmed, Navide checks the package is still the one shown, signs it on this computer and uploads it. A Registry on this computer publishes at once |
| `marketplace_publish_yank_fill` | `namespace`, `name`, `version`, `reason=""`, `user_instruction=""` | Yanks one of the user's published versions: new installs can no longer get it. The card names the plugin and version. A refusal comes back in words |

Signing out has no tool: it ends the user's publishing rights, which only
they decide, in Settings → Navide Marketplace → Developer.

### Local Navide plugin packages: open, check, build, install from a file

Each step has a tool, and opening and filling are separate (use either alone).
When the user wants to do it themselves, an agent calls the `_open` tool and
stops; when the user asks the agent to do it, it calls
`plugins_install_file_fill` (no need to open first). Nothing here installs,
submits or switches anything: an install happens only when the user approves
the request and confirms the same consent dialog "Install from file" shows.
Developer Mode stays the user's own switch, and a plugin frame or an
environment variable still cannot install from a file.

| Tool | Parameters | What it does |
|---|---|---|
| `marketplace_open` | `id=""` | Shows the Navide Marketplace, or one plugin's page in it, in the caller's Navide window |
| `plugins_install_file_open` | — | Shows Settings → Navide plugins, where the user picks a `.vsix` with "Install from file" |
| `plugins_developer_mode_open` | — | Shows the Developer Mode switch |
| `plugins_developer_backend_call` | — | Developer Mode only (0.2.40): calls a backend method (one its manifest's `backend.methods` declares) of a Navide plugin loaded from a folder, as an agent call of the plugin, without declaring an agent tool. Any other plugin is refused (`NOT_DEVELOPER_PLUGIN`), as is every call while Developer Mode is off (`DEVELOPER_MODE_OFF`) or the plugin, or every third-party plugin, is stopped (`PLUGIN_STOPPED`). Each call is a tool-call row in the plugin's Activity and counts toward the anomaly rules, which only notify (the plugin keeps running). Returns `{ok: true, pluginId, pluginVersion, method, result}` |
| `plugins_validate_package` | `path` | Read-only check of a `.vsix` or a plugin folder (absolute path): a folder with the `navide-plugin package` rules, then like a file with the rules a local install applies (archive and manifest, the `navide.` namespace, Navide's takedown and blocked-file lists, the `<file>.sig` signature). Returns `{ok, path, packageKind, valid, errors, id, version, target, digest, signature, risk, disclosure, scan, reviewedByNavide: false}`; `signature` is `none`, `verified` (a vetted publisher's active key), `revoked` or `unverifiable` |
| `plugins_package` | `dir`, `target=""`, `out=""` | Builds the same `.vsix` bytes `navide-plugin package` builds from the folder's `artifact-files.json` and writes them to `out` or `<id>-<version>-<target>.vsix` beside the folder. Never replaces an existing file, never writes into Navide's data folder, signs nothing. Returns the report of the written file |
| `plugins_install_file_fill` | `path`, `reason=""` | Navide reads the `.vsix` once, checks it and holds that copy (a folder needs Developer Mode on), then files a `plugin-install-file` request. The user sees who asked, the reason (as the agent's), the path, the SHA-256 and that Navide has not reviewed it; approving opens the "Install from file" consent dialog with the held copy. Returns `{ok, approval_id, status: "pending", expires_at, id, version, digest, packageKind, signature, reviewedByNavide: false, note}`, or `PACKAGE_INVALID` with `errors` when a local install would refuse it. Follow it with `marketplace_request_status` |

A path inside Navide's own data folder is refused, and so is a file larger
than any package (256 MiB). Navide keeps every staged copy, however many requests are
open, for as long as its request lives: 15 minutes, the same as every Navide
plugin request, plus one minute, so a request the user can still approve
always installs its own copy. When the request expires the copy is dropped
and the card reads "This request expired.", not a failure; an approval after
that installs nothing, and `marketplace_request_status` reports the request
`expired` (or `failed` with `AGENT_STAGING_EXPIRED` when the window caught
it). Ask again with `plugins_install_file_fill`. Staged copies are files in
Navide's data folder, one per distinct file however often it is requested.
There is no count or total-size quota, but Navide never fills the disk: a request
whose copy would leave less than 5 GiB free (or that runs out of space while
writing) is refused with `STAGING_DISK_LOW`, naming the free space and the
file's size, and nothing is written; copies staged earlier and their cards
are not touched. Expired copies are removed every minute, a rejected
request's copy at once (in whichever window it was rejected), and whatever an
earlier run left is removed when Navide starts. The package's own text (id, version, errors quoting its
manifest, the disclosure) is fenced as above and marks the reading pane.
`plugins_list_installed` also returns each item's `source` (`marketplace`,
`prerelease`, `testplace`, `local-signed`, `local-unsigned`,
`developer-unpacked`, `factory-bundled`) and `signatureRevoked: true` for a
local file whose publisher key Navide has since revoked.

### Pipelines

A pipeline is a saved multi-stage run. Its shape is a graph — slot nodes (one
CLI pane each, naming which CLI plays which role), gate nodes and a trigger,
joined by edges — and its stages are derived from that graph: each
longest-path layer of slot nodes (over `main`, `branch` and `error` edges) is
one stage, and the stages run in order. The
first two tools read; the other eight drive a run.

| Tool | Parameters | What it does |
|---|---|---|
| `pipeline_list` | — | The pipeline templates this machine has, and the roles their stages are cast from. Returns `{pipelines, active_pipeline_id, roles}`: each pipeline is `{id, name, builtin, stage_count, has_graph, stages}`, plus `imported_from` for one imported from n8n, each stage `{id, title, short_title, description, sentinel, allow_questions, recommended_roles, slots}`, and each slot `{agent_key, role_key, label, is_commander}`. `roles` gives each role's `{key, label, one_line, is_default}` — enough to know what a `role_key` means. Two things are deliberately absent, because both are whole prompts: a slot's kickoff body, and a role's system prompt. `active_pipeline_id` is the default pipeline: the one `pipeline_start` runs when given no `pipeline_id`. For a pipeline with `has_graph` true the stages are the layers its graph derives to; its gates, reject loops, branch and error edges and sub-pipeline calls are not in them — `pipeline_graph` op `get` shows those. Templates only — where a run has actually got to is `pipeline_status` |
| `pipeline_status` | `workspace_path` | Where a workspace's pipeline run has got to, if it has one — read it to find out whether you are part of something larger, since a pane opened as a pipeline slot is told its task and not that it is stage three of five. Returns `{workspace_path, active, …}`; `active` is true only while a run is in progress, and a workspace Navide holds no project record for answers `{workspace_path, active: false}` and nothing else, which is the empty state rather than an error; one with a record that has never run a pipeline answers with the fields below, state `idle`, no stages and `total_stages` 0. When a project exists it also carries `state` (`idle`, `running`, `completed`, `aborted`, `interrupted`, `suspended`; an interrupted run — left at running by a closed or crashed app, driven by no window — also has `active: false` and `resumable: true`, no longer blocks definition edits, and is still offered for resume when the workspace opens), `task_description`, `pipeline_id`, `current_stage_index`, `total_stages`, `run_count`, `log_file_name`, `updated_at`, plus `stages` (`{stage_id, title, agent, role, pane_id, status, started_at, ended_at}` each) and `panes`, the pipeline slots as `{pane_id, agent, role, stage_id, stage_index, slot_label, spawn_status, kickoff_status}`, and `nodes`, each graph node's `{status, startedAt, endedAt, tokens, paneId, attempts, pinned, error}` (only nodes of the run's own pipeline are recorded), and `gate`, the gate the run is paused on as `{gateId, label, prompt, nextIndex}` (`{}` when it is not waiting on one). A slot whose kickoff never reached its agent fails its node, with `error` saying why, and ends the run (`state: aborted`, panes kept for a resume). Panes the user or an agent opened by hand are not pipeline slots and are left out; `cli_list_targets` is where every pane is listed |
| `pipeline_start` | `task`, `pipeline_id`, `workspace_path` | Start a run: open the first stage's panes and hand them the task. **This opens CLI panes and spends their quota** — every slot of a stage is a fresh CLI process with its own context and its own bill, and later stages open as the run advances, so read `pipeline_list` for what a template is made of and `pipeline_status` for whether a run is already going first. `pipeline_id` is a template id as `pipeline_list` reports it; left empty the default pipeline runs (`pipeline_list`'s `active_pipeline_id`). `task` is what the run is for — the text each stage's kickoff message is built from. Returns the window's own `{ok, result, error}`, `result` carrying `{pipelineId, stages, workspacePath, state}`. `ok: false` means nothing started. A run already in progress in the workspace is refused before any window is asked, with `error_code: "pipeline_already_running"` (abort it first); a run left at running by a closed or crashed app is not in progress and does not block a start. The window's own refusals — a parent run suspended at a sub-pipeline waiting here (resume or reset it first), no pipeline to run, or a first stage whose panes all failed to spawn — carry its `error`, plus `error_code` and `params` when the window names the reason |
| `pipeline_abort` | `workspace_path` | Stop the run in progress. Abort is a pause, not a kill: the orchestration stops — no further stage is activated, no more routing between the panes — and the panes already open stay open with their work intact, so the user can resume the run from the banner the window then shows. Nothing is deleted. Returns the window's own `{ok, result, error}`, `result` carrying `{workspacePath, state}`; `ok: false` usually means no run was in progress, which `pipeline_status` will confirm |
| `pipeline_next` | `workspace_path` | Advance the run to its next stage now, instead of waiting for the window to decide the current one is finished. **This opens CLI panes and spends their quota** — the next stage's slots are spawned immediately, and work still in flight in the current stage is not waited for, so its output simply does not reach the stage that follows. Read `pipeline_status`'s `current_stage_index` and `total_stages` first: on the last stage there is nothing to advance to and the call is refused rather than completing the run. While the run is paused on a gate (`pipeline_status`'s `gate` is not empty) it is refused too, naming the gate — a gate is decided with `pipeline_gate`, not stepped past. Returns the window's own `{ok, result, error}`, `result` carrying `{workspacePath, state, stageIndex, stages}`; `ok: false` means nothing advanced, the usual reason being that no run is in progress |
| `pipeline_resume` | `workspace_path` | Carry a run that was aborted or interrupted on from where it stopped — the other half of `pipeline_abort`. The recorded run is picked back up at the stage after the last finished one and that stage's panes are spawned, so **this opens CLI panes and spends their quota**, but progress already made is kept: this is the non-destructive way back into a run, unlike `pipeline_reset` and `pipeline_restart`. The run resumes against the pipeline it was started with, switching the active pipeline back if it has since changed; if that template is gone, or its stages no longer reach the recorded index, the resume stops and says so rather than running an unrelated stage against this run's task. A run that was aborted while paused on a gate resumes waiting on that same gate — no pane is spawned until `pipeline_gate` decides it; if the gate is no longer in the pipeline the run resumes the ordinary way. Returns `{ok, result, error}`, `result` carrying `{workspacePath, state, stageIndex, stages}`; `ok: false` means nothing resumed — no recorded run, or one already running |
| `pipeline_reset` | `workspace_path` | **Destructive, and wider than it sounds.** Unlike `pipeline_abort`, which pauses the orchestration and leaves the panes alive to be resumed, reset tears down *every* pane in the workspace — the ones the pipeline opened **and** the ones the user or another agent opened by hand — and sets the stored run's state to idle. Only the state moves: the run's task, stages, log file and run directory are kept as history, but `pipeline_status` stops reporting it as active and nothing offers to resume it. There is no resume afterwards and no undo. Read `pipeline_status` for how far the run got and `cli_list_targets` for which panes are about to close; if the intent is only to stop the run, `pipeline_abort` keeps the work. Returns `{ok, result, error}`, `result` carrying `{workspacePath, state, stageIndex}` |
| `pipeline_restart` | `workspace_path` | **Destructive, and it opens CLI panes and spends their quota.** Throws the current run away — every pane the pipeline opened is closed and the recorded progress is discarded — and runs the same pipeline again from stage one with the same task, so the stages that had already finished are paid for and run a second time. There is no undo. The task comes from the recorded run first and the live task field second, so a workspace with neither is refused; a run already `running` is refused too (abort it first). Read `pipeline_status` first: a run three stages in is three stages of work to redo, and if the goal is only to get past a stuck stage, `pipeline_next` costs nothing already spent, and `pipeline_restart_from` keeps the stages before a chosen node. Returns `{ok, result, error}`, `result` carrying `{pipelineId, stages, workspacePath, state, stageIndex}` |
| `pipeline_gate` | `op`, `node_id`, `comment`, `workspace_path` | Pass or reject the gate the run is paused on — read `pipeline_status`'s `gate` (its `prompt` says what to check) and look at the work first. `op` `pass`: the run carries on with the next stage, so **this opens CLI panes and spends their quota**. `op` `reject`: the gate's reject edge is followed back and the stages from its target on run again, with `comment` put in front of their kickoffs so the agents know what to fix; each reject edge has a loop budget (`maxLoops`, 1 or more, default 2, at most the user's **Settings → Pipelines** ceiling, 100 by default); sending a gate back with the same comment 3 times in a row pauses the run and tells the user instead, and once it is spent, or when the gate has no reject edge, rejecting ends the run as failed. `node_id` is optional; given, it must be the gate the run is waiting on, which guards against deciding a different gate than the one you read. Returns `{ok, result, error}`, `result` carrying `{gateId, state, stageIndex}`; `ok: false` means no run is waiting on a gate (or on that one) and nothing changed. An unknown `op` is `bad_op` |
| `pipeline_restart_from` | `node_id`, `task`, `workspace_path` | Start a new run of the pipeline at one node instead of stage one. **This closes the pipeline's panes, opens new ones and spends their quota.** The stages before the node's stage are not run again: their last recorded output is reused as context, the same as a pinned node — cheaper than `pipeline_restart` when an early stage's work is good and only a later one needs redoing. `node_id` comes from `pipeline_graph` op `get` (or `pipeline_status`'s `nodes`); `task` defaults to the recorded run's task. Refused while a run is in progress (abort it first) and when there is no task. Returns `{ok, result, error}`, `result` carrying `{workspacePath, state, stageIndex}` |

Starting and aborting are renderer jobs — the backend's own `pipeline.start`
handler only writes the run record, while the panes for each stage are spawned
by the window — so these two tools go through the UI action bus
(`ui.pipeline.start` / `ui.pipeline.abort`) and inherit its rules: they need a
live window that has `workspace_path` open, and wait up to 15 seconds for it.
`workspace_path` behaves as it does everywhere else: a pane caller may omit it
and gets its own workspace.

`pipeline_next`, `pipeline_resume`, `pipeline_reset`, `pipeline_restart`,
`pipeline_gate` and `pipeline_restart_from` are the same shape for the same
reason — the renderer owns the orchestration, so they go through
`ui.pipeline.next` / `.resume` / `.reset` / `.restart` / `.gate_pass` /
`.gate_reject` / `.restart_from` and inherit the same window requirement and
15-second wait. They are the buttons
the user has in the window, addressed by MCP.

#### Editing the templates

Five more tools write the definitions a run is built from. Unlike the eight
above they do **not** go through a window: they write the backend's own store
and broadcast the same `pipelines.changed` / `stages.changed` /
`roles.changed` events the WS handlers do (`pipeline_graph` sends
`pipeline.graph_changed` first, then the stage and pipeline events), so an open
Pipelines window updates itself. `pipeline_list` is the read side of the first
three; `pipeline_graph` op `get` reads the graph.

| Tool | Parameters | What it does |
|---|---|---|
| `pipeline_define` | `op`, `pipeline_id`, `name`, `workspace_path` | Create, rename, delete or re-seed a pipeline **template** — the named, ordered set of stages `pipeline_start` runs. Nothing here starts, stops or advances a run. Returns `{ok, op, pipelines, active_pipeline_id}`, plus `pipeline` for the ops that produce one (`create`, `rename`, `reset_builtin`). A created pipeline is empty and is not made active, so it cannot be run until `stage_define` gives it stages. The last remaining pipeline cannot be deleted at all, and deleting one does not stop or rewind a run already started — the run keeps its recorded `pipeline_id` and its open panes; what breaks is resuming it later, since the template it names is gone |
| `stage_define` | `op`, `pipeline_id`, `stage_id`, `stage`, `ids`, `workspace_path`, `discard_graph` | Add, edit, remove, reorder or re-seed the **stages** inside one pipeline. A stage is one step and holds the slots that become panes: each slot names a CLI (`agent_key`) and a role (`role_key`) and carries the kickoff text that pane is started with. `pipeline_id` left empty means the *active* pipeline, which is the default pipeline (`pipeline_list`'s `active_pipeline_id`) and not necessarily the one you were reading — name it. Returns `{ok, op, stages, pipeline_id, pipelines, active_pipeline_id}`, plus `stage` for `upsert`. A pipeline's last remaining stage cannot be deleted |
| `role_define` | `op`, `key`, `new_key`, `label`, `one_line`, `system_prompt`, `properties` | Create, edit, rename, delete or re-seed the **roles** slots are cast from. A role is a named system prompt: a slot names one by `role_key`, and the pane that slot opens is started with that prompt. Roles are global to the machine — not per pipeline, not per workspace — so an edit here reaches every pipeline that names the role, and there is no `workspace_path` to narrow it. Returns `{ok, op, roles}`, plus `role` for `upsert` and `rename` and `repointed_pipeline_ids` for `rename`. The last remaining role cannot be deleted. A pane already started keeps the prompt it was given; a change reaches the next pane opened for that slot, not the ones on screen |
| `pipeline_graph` | `op`, `pipeline_id`, `ops`, `graph`, `workspace_path` | Read or edit a pipeline **template** as a graph: slot nodes (one CLI pane each, carrying the same agent, role, label, kickoff and commander fields a stage slot has, plus optional `params`), gate nodes (the run pauses there until `pipeline_gate` decides) and a trigger, joined by `main`, `reject`, `branch` and `error` edges. A node waits for every node upstream of it. A pipeline never edited as a graph answers `get` with the graph its stages imply (`derived: true`) and is unchanged until you write one. `pipeline_id` left empty means the active pipeline — name it. Returns `{ok, op, pipeline_id, graph, stages}`, plus `derived` for `get`; an invalid graph is `error_code: "invalid"` with the reasons in `errors`, and nothing was written. A refused `apply` also carries `op_index`, the `ops[]` entry it came from; its errors start with `ops[<i>] (<op>)`, and an unknown op, node kind, edge kind or `stageId` lists the ones there are |
| `pipeline_import_n8n` | `json`, `dry_run`, `default_agent`, `name`, `workspace_path` | Convert an exported n8n workflow into a **new** pipeline template. `json` may also be a list of workflows (as `n8n export:workflow --all` writes): the first one no other listed one calls is the main one and the others are imported too, so an Execute Workflow node becomes a sub-pipeline node; a workflow imported before is reused, and a call that would loop back stays pending (`report.subworkflows`). `dry_run` (default `true`) writes nothing and returns the preview `graph`, the conversion `report` and the `credentials` checklist; with `dry_run: false` a new pipeline is created — never overwriting one, a taken name gets ` (2)`, ` (3)`… — holding the graph plus the redacted source JSON and credential list, which stay on this machine (the settings bundle export leaves them out). CLI agents carry out most steps from the original node parameters, so results can differ from n8n's; `report.slots` lists every slot's full kickoff and `report.gates` every gate prompt. Embedded secrets are replaced with `<removed: add credential for …>` everywhere and `report.secretsRemoved` names only node and field. Every run of an imported pipeline, whoever starts it, marks its panes with Navide Guard's external-content taint. Returns `{ok, dry_run, graph, report, credentials}`, plus `pipeline` and `pipelines` when one was created. Sending the same import again (same `json`, `name` and `default_agent`) within 10 minutes answers with the pipeline it made, flagged `reused`, instead of a copy. Input that is not an n8n workflow is `error_code: "invalid"`, more than 5 MB is `"too_large"`, and a graph the pipeline store refused is `"refused"` — nothing of that import is kept |

**Which arguments each `op` needs.** This is where these tools are easiest to
misuse: `op` decides which other arguments are required, and a missing one
comes back as `ok: false` with `error_code: "missing_argument"` and nothing
written. An unknown `op` is `"bad_op"`.

| Tool | `op` | Needs | Notes |
|---|---|---|---|
| `pipeline_define` | `create` | `name` | Adds an empty pipeline and returns it with its generated id. Not made active |
| `pipeline_define` | `rename` | `pipeline_id`, `name` | Renames in place; ids and stages are untouched |
| `pipeline_define` | `delete` | `pipeline_id` | Destructive. Refused during a run — see below |
| `pipeline_define` | `set_active` | `pipeline_id` | Makes it the default pipeline: the one `pipeline_start` runs when called with no `pipeline_id` of its own |
| `pipeline_define` | `reset_builtin` | `pipeline_id` | Only the builtins `default`, `maintenance` and `evolve-landing` have seed data. Replaces every stage of the pipeline with its seed set and drops a graph drawn on it (gates, loops, branches) — `evolve-landing` gets its seed graph back instead |
| `stage_define` | `upsert` | `stage` | A full stage object, matched on `stage["id"]`: an existing id is merged over (fields you omit keep their old values), a new one is appended at the end. The store requires `id` (letters, digits, hyphen, underscore, dot) and a non-empty `slots`. Shape: `{id, title, short_title, question, description, sentinel, recommended_roles, allow_questions, doc_query, slots}`, each slot `{agent_key, role_key, label, kickoff_body, is_commander}`. Read one out of `pipeline_list` and edit that shape rather than composing one blind — but `pipeline_list` deliberately omits `kickoff_body`, so an upsert built from it alone blanks the kickoffs of the slots it rewrites |
| `stage_define` | `delete` | `stage_id` | Refused for a pipeline's last remaining stage |
| `stage_define` | `reorder` | `ids` | The stage ids in the order you want. Ids not listed keep their relative order at the end; unknown ids and duplicates are ignored. The order **is** the run order |
| `stage_define` | `reset` | — | Destructive: puts back the built-in stages for `default` and `maintenance`, and **nothing at all** for a pipeline you created — a custom pipeline reset this way is left empty and unrunnable. No undo, so read it out of `pipeline_list` first if you might want it back. A pipeline you created whose graph has gates, reject loops or branches would lose that graph too, so its reset is refused with `error_code: "graph_nonlinear"` unless `discard_graph` is true — ask the user first. A builtin's reset always restores its seed, graph included |
| `role_define` | `upsert` | `key`, `label`, `system_prompt` | `key` is 1–32 characters of lowercase letters, digits, underscore or dash. **Replaces the whole role**: a `label` or `system_prompt` you do not pass is written blank, and blank is refused — which is the only thing stopping a partial upsert from erasing a prompt. `one_line` is the short description shown next to the label |
| `role_define` | `rename` | `key`, `new_key` | Renames and repoints every stage slot that named the old key in one step, so there is no intermediate state where slots point at nothing. `label` / `one_line` / `system_prompt` are optional here: what you omit is carried over from the existing role. Refused when `key` does not exist (`not_found`) or `new_key` is already taken (`role_key_exists`), because merging two roles would silently drop one side's prompt |
| `role_define` | `delete` | `key` | Refused while any stage slot still names the role — see below |
| `role_define` | `upsert` / `rename` | `properties` (optional) | The settings form a slot of this role shows: a list of `{name, type, label?, description?, default?, options?, required?, displayOptions?}`, `type` one of `string`, `text`, `template`, `number`, `boolean`, `options` (`options` needs an `options` list of `{value, label?}`). `displayOptions` is `{show?, hide?}`, mapping another property's name to the values that show or hide this one. Omitted, the role's existing properties are kept; `[]` clears them. A slot stores its values in `params` |
| `pipeline_graph` | `get` | — | Returns `{graph, derived, stages}` |
| `pipeline_graph` | `apply` | `ops` | A list of edits applied all-or-nothing: `add_node` (`node` `{id, kind: slot / gate / trigger / subpipeline, label?, position, slot?, gate?: {prompt?}}`, with `after` / `before` node ids to wire `main` edges — an existing `after`→`before` edge is replaced, which inserts the node on it), `remove_node` (`id`, `reconnect?` to rewire upstream to downstream), `update_node`, `move_node`, `add_edge` (`edge` `{id?, from, to, kind?: main / reject / branch / error, maxLoops?, when?}`), `remove_edge`, `set_gate` (`id`, `prompt?`), `set_pin` (`id`, `pinned` — a pinned slot is skipped on later runs and its last output reused), `set_retry` (`id`, `retry` `{maxTries, waitMs?}` or `null` — a slot's failed try, its kickoff never landing or its agent reporting `---NODE-FAILED---`, runs again on the same pane, `maxTries` tries in all and `waitMs` apart, each at most the user's **Settings → Pipelines** ceiling (20 tries and 1800000 ms by default), before its error edge or the run fails; the same failure 3 times in a row pauses the run and tells the user) and `set_stage_meta` (`stageId` plus the metadata of the stage a layer derives to) |
| `pipeline_graph` | `set` | `graph` | `{version: 1, nodes, edges}`; replaces the graph whole |
| `role_define` | `reset` | — | Destructive: throws away every role, custom ones included, and puts back the built-in set. Slots left naming a role the seed set does not have are blanked rather than left dangling, so pipelines survive but those slots lose their role and must be re-cast. No undo |

**Graph rules.** A graph write must keep `main`, `branch` and `error` edges free of cycles; the only
loops are `reject` edges, which must point to an upstream node and carry
`maxLoops` 1 or more (default 2), at most the user's **Settings → Pipelines**
ceiling (100 by default). A rejected gate follows its reject edge back and
re-runs from there at most that many times, then the run fails. A pipeline
whose graph has gates, reject loops or cross-layer edges cannot be expressed as
a stage list, so `stage_define`'s `upsert`, `delete` and `reorder` are refused
for it with `error_code: "graph_nonlinear"` — edit it with `pipeline_graph`. On
a pipeline whose graph is still linear they work, and the graph follows.

**Sub-pipelines.** A `subpipeline` node (`subpipeline: {pipelineId, task?, wait?: true}`) runs another pipeline and waits for it. The run suspends at the node, and its panes stay open. The child pipeline then runs in the same workspace as an ordinary run. When the child completes, the summary and structured output of its last steps become the node's output, and the parent resumes at the next stage. `task` is the child's task (empty means the parent's), and it may use `{{task}}`, `{{prev.summary}}` and `{{node.<id>.output}}`. The child inherits the parent run's Guard taint. A child that fails fails the node, which then retries (`set_retry`) or takes its error edge, like a slot does. While a parent waits, no other run may start in that workspace: the start is refused with the parent's name until it is resumed or reset. Aborting pauses the child and the parent together, and resuming continues the child and then the parent. Reset clears both. Calls may not loop across pipelines: A → B → A is refused when saved, and every pipeline named must exist. Calls nest at most as deep as the user's **Settings → Pipelines** ceiling (5 runs by default). While a child runs, `pipeline_status` carries `run_stack` (the waiting parents), `parent` and `depth`. Open panes add up across the levels. A graph without subpipeline nodes runs exactly as before.

**Branch and error edges.** Both start at a slot. A `branch` edge carries
`when`: a string, matched case-insensitively against the value the slot's agent
reports on a line of its own as `---BRANCH:<code>: <value>---` (`"default"` is
taken when no other branch of that slot matched), or `{path, equals}`, compared
with one field of the JSON the agent reports between `---OUTPUT-START:<code>---`
and `---OUTPUT-END:<code>---` lines. An `error` edge is taken only when its slot
fails: its kickoff never reached the agent, or the agent reported
`---NODE-FAILED:<code>: <reason>---`. On a slot without one, a kickoff that never
landed still ends the run as failed. A node runs when at least one of its
inputs was taken; a node none of whose inputs was taken is skipped (its
`nodes` entry is `{status: "skipped", skipReason: "untaken"}`), and so is
everything only it feeds. `<code>` is a random signal code that each kickoff
names on its last line; a signal without it counts for nothing, so an echoed
kickoff, a file or web page the agent read, or an imported template cannot
take a branch, set an output or fail a step. Claude Code and Codex signals are
read only from the turn text in the CLI's own log, never from the screen; for
other CLIs the screen is read after the kickoff only. A slot's kickoff explains
the signals its edges need.
A kickoff may also read another node's output as `{{node.<id>.output}}` (the
whole JSON) or `{{node.<id>.output.<path>}}` (one field); a missing value is
empty. Stages still run layer by layer, so a node whose inputs are settled can
wait for unrelated nodes of its own layer. A graph without branch or error
edges runs exactly as before.

**Editing while a run is going.** `pipeline_define`'s `delete` and
`set_active` are refused outright while that workspace has a run in the
`running` state, and `reset_builtin` is refused while the run in progress is
using that pipeline. Every one of `stage_define`'s four ops, and
`pipeline_graph`'s `apply` and `set`, is refused the same way; `pipeline_import_n8n` with `dry_run: false` is refused, like `delete`, while the workspace has a run in the `running` state — a stage list edited mid-run would change the flow underneath the run. The
refusal is `ok: false` with `error_code: "pipeline_running"`, and nothing was
written. A run compares against the pipeline it recorded at start, so naming
that pipeline explicitly does not get past the guard; runs in other workspaces,
or on other pipelines, are unaffected. `workspace_path` names the project whose
run is checked — it defaults to the calling pane's workspace, and a caller with
no pane that passes nothing gets no guard at all. An edit landing between two
runs changes what the NEXT one does, silently, which is the case to warn the
user about.

`role_define` has **no** run guard: editing a role is allowed while a pipeline
runs. Its `delete` is guarded on something else instead — it is refused while
any stage slot still names the role, and the refusal (`error_code:
"role_in_use"`) lists those slots in `usages` so you can repoint them with
`stage_define` op `upsert`, or rename instead. A slot pointing at a deleted
role fails role injection and leaves that stage's pane sitting at an empty
prompt with nothing on screen to say why, which is what the refusal is for.

The other `error_code` values these five return are `not_found` and `invalid`
(the store refused the value). Every failure writes nothing.

### Scheduler

Timed messages to a CLI pane. These six tools drive the same in-process
scheduler as the Schedule panel's NAVIDE JOBS section (the `scheduler.*` WS
messages), so a job created here appears there at once — every mutation
broadcasts `scheduler.changed`. A job fires **only while Navide is running**; a
slot missed while the app was closed runs once on the next start
(`catch_up: "once"`, the default) or is dropped (`"skip"`). Unattended runs
spend quota: each job runs at most `max_runs_per_day` times a day (its own
policy value, else the user's setting: no cap unless set) and failures
back off 30s → 1m → 5m → 15m → 60m. The user sets that daily count, and the
two agent run counts below (288 and 300), in Settings → Scheduler, where each
can also be turned off; `scheduler_list`'s `limits` reports the current values
(`null` when off).

| Tool | Parameters | What it does |
|---|---|---|
| `scheduler_list` | — | `{ok, jobs, now, limits}` — every job, including ones you may not change. Each job carries `owner` (`{kind: "user"}`, `{kind: "pane", pane_id, pane_name, workspace}` or `{kind: "external"}`), `updated_by`, `owner_gone` (the creating pane is closed) and `editable` (whether you may change it). `limits` is `{agent_enabled, agent_create_bursts, agent_min_every_ms, max_every_ms, agent_max_runs_per_day, agent_once_keep_ms, yours_enabled}`; `agent_min_every_ms` and `max_every_ms` are the user's current settings (`max_every_ms: null` means no bound) |
| `scheduler_upsert` | `job` | Create (no `id`) or update (with `id`) a job; returns `{ok, job}`, or `{ok: false, error}` for an invalid definition. An update sends only what changes: omitted fields keep their stored value, `policy` merges key by key, and a sent `action` is validated whole. `schedule` is `{kind: "every", every_ms, anchor_ms?}` (`every_ms` at least 60000 and at most the longest interval in Settings → Scheduler: 366 days by default, or no bound if the user turns it off), `{kind: "daily", at: "HH:MM", tz}` `{kind: "weekly", days: [1..7], at, tz}` or `{kind: "once", at_ms}` — `{kind: "once", in_ms}` is accepted and saved as `at_ms = now + in_ms` (at most 1 minute in the past, at most 10 years ahead). A once job runs a single time and then disables itself whatever the outcome, so "wake me in an hour" is `{kind: "once", in_ms: 3600000}`, not `every`; `action` is `{kind: "message", workspace, pane_id?, pane_name?, text}`, or `{kind: "pipeline_start", workspace, pipeline_id | pipeline_name, task}`, which starts a pipeline run the way `pipeline_start` does — every run opens CLI panes and spends their quota; the pipeline is checked when the job is saved — one that does not exist, or a name matching more than one, is refused then with `error_code: "pipeline_not_found"` — and resolved again each run, a window is never opened, and no window holding the workspace, an unknown or ambiguous pipeline, or a start the window refuses makes the run an error (reason `no_window`, `pipeline_not_found`, …), not a skip; `policy` is optional `{catch_up, max_runs_per_day, timeout_s}`. For a pane caller `workspace` defaults to its own, and an action naming no pane targets the caller's own pane, and it may only target panes in its own workspace. Updating needs a job you created |
| `scheduler_remove` | `id` | Deletes a job you created and its run history |
| `scheduler_set_enabled` | `id`, `enabled` | Pause or resume; resuming waits for the next slot instead of firing one that passed. Resuming a once job whose moment has passed answers `{ok: false, error}` — give it a new time. Only a job you created; resuming counts toward the enabled-job limits |
| `scheduler_run_now` | `id` | Starts one run now and answers `{ok, enqueued}` before it ends; clears a failure backoff. Only a job you created; the run counts toward the agents' daily total. A `pipeline_start` job whose workspace no window holds is refused before anything runs, with `error_code: "no_window"` — open the workspace first |
| `scheduler_runs` | `id`, `limit` | Run history, newest first: `{id, job_id, started_at, ended_at, status, reason, detail}`. Any job's history may be read |

A run is exactly `cli_send(open_target=True)`: a restore placeholder is opened
first, and a pane that is mid-turn queues the message as usual. `pane_id` pins
one pane; if it no longer names a pane the run is skipped as `target_gone`,
never redirected to another pane of the same name. The other skip reasons —
`no_window`, `busy` (this job's previous message is still queued), `budget`,
`runaway` (below) and `ended` — are not errors and do not trigger
backoff.

**Ownership.** Every job records who created it (`owner`) and who last changed
it (`updated_by`). A job made in the Navide window belongs to the user; one
made through these tools belongs to the calling agent. An agent may update,
remove, pause/resume or `run_now` only its own jobs — anything else answers
`{ok: false, code: "SCHEDULER_NOT_OWNER", owner, error}` — unless the user
asked for it: a pane may change a job that is not its own (a closed pane's
included) by passing `user_instruction` (see "Acting on the user's
instruction" below), and without one the change becomes a request the user
confirms. Navide's own system jobs are refused either way. A job changed this
way still records the calling pane in `updated_by` (with `for_user: true`), so
Guard treats what it sends as agent-written. A deleted job is kept in the
Schedule panel's trash for 24 hours. Reading the list and run history is open
to everyone. The Navide window acts as the user and may
change any job. When the pane that created a job closes, the job keeps running
but is the user's to change (`owner_gone: true`); a new pane with the same name
does not inherit it, and the panel offers "Make it mine". Jobs saved before
owners were recorded are the user's. A pane may only target panes in its own
workspace (`{ok: false, code: "SCHEDULER_CROSS_WORKSPACE", error}`). A caller
with no pane identity — the host or an external client — is treated as an agent
too: all such callers share one `{kind: "external"}` owner, and since they have
no workspace of their own the workspace rule does not apply to them.

**Limits on agents' jobs** (the user's own jobs have none):

| Limit | Value | When it is exceeded |
|---|---|---|
| Creation burst | More than 20 jobs created by one agent in 10 minutes (deleting and re-creating included) | Nothing is refused: the agent's pane is told, and the Schedule panel shows it for a day |
| Shortest interval | `every_ms` ≥ the user's setting in Settings → Scheduler (60000, one minute, by default) | Saving is refused (`limit: "min_every_ms"`) |
| Runs a day for one agent job | None unless the user sets one in Settings → Scheduler | Saving a larger `max_runs_per_day` is refused (`limit: "max_runs_per_day"`) |
| Runaway | Started at least max(10, 3 × its scheduled slots) times in 10 minutes | Only that job is held for 30 minutes (skip reason `runaway`) and its owner pane is told; an agent's `run_now` on it is refused (`limit: "runaway"`). Every other job keeps running |

There is no daily total across jobs: one job's trouble never stops the others.

A refusal answers `{ok: false, code: "SCHEDULER_LIMIT", limit, max, used, error}`;
`max` is the bound (the minimum, for `min_every_ms`). No job expires by age.
A repeating job (`every`, `daily`, `weekly`) may carry `schedule.until`, an ISO
8601 time or date (a bare date is the end of that day, read in the job's `tz`):
when it passes, the job is disabled with the reason `ended` and kept in the
list. Left out on an update, the stored end stays; `null` clears it. An
agent saving a repeating job with no end gets `advisory` in the answer; the
job is saved all the same. An agent's finished once job is deleted 30 days
after it ran.

### Acting on the user's instruction

Some changes are the user's to make: changing or deleting a job that is not
yours (above), and approving a plan — `plan_update_stage` from a stage before
approval to `approved`, `in-progress` or `done`, or `plan_create` started at
`approved` or `in-progress`. These tools take `user_instruction`. Pass the
`receipt:` value from the message in which the user asked for the change (a
chat message from the user carries one), or `"local"` for the line the user
just typed into your own pane. A direct message from anyone on the Telegram
allowlist counts as the user's own instruction, which can be carried out at
once or approved on a confirmation card; a message in a group does not.
With a usable instruction the change is made at once and answers
`{ok: true, status: "executed", results}`; Navide records
it, and tells the chat (or the window) what was done, once for a burst of
calls. To pass an instruction on to another pane, send it with
`cli_send(on_behalf_of=<receipt>)`; the recipient gets its own receipt, at
most 3 hops from the user and never into another workspace.

Without one — or when it cannot be used — the answer is
`{ok: true, status: "pending_confirmation", request_id, reason}` and nothing
changes yet: the user approves (all or some items) or declines in Navide or in
the chat. Call `change_request_status(request_id, wait_s)` to learn which; do
not repeat the change while it is pending. An instruction cannot be used when:

- it is more than 30 minutes old, or was given to another pane;
- **anything else has been put into your pane since** — another pane's message,
  a scheduled message, a paste. An instruction counts only for the turn it
  started. If the user's instruction was half carried out when a message
  arrived, the remaining calls become requests: tell the user what is left, or
  wait for `change_request_status`, rather than retrying. More from the same
  person in the same chat is the exception: the earlier instruction keeps its 30
  minutes. While those later messages have yet to come into your pane, though,
  `cli_send(on_behalf_of=…)` sends nothing and answers `user-said-more`, and after
  5 minutes your own changes are asked about: end your turn, read them, then decide.
  Once they are in, it still answers `user-said-more`: look at them, and if the
  instruction stands send again with the receipt that answer names;
- it would reach into another workspace, or delete something that cannot be
  brought back (a bot, a person on the allowed list, a publisher member, a
  plugin, share links, a plan or its notes and todos). A deleted schedule can
  be restored for 24 hours, so any number of them is deleted at once.

Changes to what this machine trusts (pairing, devices, credentials, keys and
similar) are refused even with an instruction: only the user makes them, in
Navide.

This gate covers the MCP tools only, not files changed directly: editing a
plan file by hand, for example, does not go through it.

| Tool | Parameters | What it does |
|---|---|---|
| `change_request_status` | `request_id`, `wait_s?` (0–60) | The state of a request you filed: `pending`, `completed` (with `results`), `rejected`, `expired` (after 15 minutes) or `failed`. Only the pane that filed it may ask |

#### Requests that already asked the user

The tools that file a request for the main window take `user_instruction`
too: `channels_bot_remove_request`, `channels_bind` (another workspace's pane
on a chat someone was let in from), `skills_install`, `skills_set_delivery`
(a widening change), `marketplace_request_install`, `marketplace_request_update`,
`marketplace_request_rollback`, `plugins_request_remove`, `plugins_enable` (a
plugin the user disabled), `plugins_install_file_fill`, `settings_set` and
`settings_reset` (tier b). With a usable instruction the change is made at
once: `{ok: true, status: "executed", results}`. Otherwise each tool answers
as it always did (its own request id and status), the request shows in Navide
as before, and the matching status tool (`channels_request_status`,
`skills_install_status`, `marketplace_request_status`,
`settings_request_status`) follows it. When the instruction came from a chat,
the request can also be approved or declined in that chat.

- **Plugins**: an instruction, or a press on the chat card, stands for the
  user's approval of the change and of the permissions the card lists, and a
  Navide main window carries it out with no install dialog. Signatures are
  still verified: a package that does not verify is not installed. A revoked
  signature, an unsigned file or a version with no listed permissions is
  warned about on the card, never refused. When the verified package asks for
  more than a card listed, nothing is installed and the chat gets a new card
  with the full list (`marketplace_request_status` answers `superseded_by`);
  installed on the user's own instruction, the chat is told what it was given.
  The chat is told once it is done, or why it was not. With no main window open the
  answer is `error_code: "no-main-window"`. The executed answer adds `approval_id`:
  follow it with `marketplace_request_status`.
- `plugins_request_remove(delete_data)`: `false` (the default) keeps the
  plugin's data, `true` deletes it. With an instruction, or approved in a chat,
  Navide does not ask about the data again; the plugin's secrets always stay.
- Removing a bot tells the chat before it runs, since that chat may go with
  the bot.
- Main-window only, whatever you pass: letting a person in
  (`channels_pairing_approve_request`), adding a bot, binding a chat nobody was
  let in from or a group chat, deleting a plugin's secrets
  (`plugins_disable(clear_secrets)`), the tier c settings, and Guard when there
  is no instruction. The form tools (`*_fill` for the developer application, publishing,
  yanking and Testplace invites) still wait for the user to press Submit.
#### Accounts, MCP servers, instruction files, skills and group chats

These tools change what the user manages in Navide's window. Each takes an
optional `user_instruction` and goes through the gate above: with a usable
instruction it runs at once and answers `{ok: true, status: "executed", ...}`
with the fields listed; without one the user confirms first. Each change is
recorded with what it was before and after; env and header values of MCP
servers are never returned or recorded.

| Tool | Parameters | What it does |
|---|---|---|
| `cli_account_add` | `agent_key`, `name`, `scope=""`, `user_instruction` | Add an account row for one CLI (`scope`: the provider, for a CLI that keeps accounts per provider). Signing in stays with the user (`cli_account_sign_in`). Answers `profile` |
| `cli_account_delete` | `id`, `agent_key`, `user_instruction` | Delete one account (`"__default__"` signs the built-in Default out). Refused while a sign-in for it runs (`LOGIN_IN_PROGRESS`), for the active account (`PROFILE_ACTIVE`) and while panes run on it |
| `mcp_servers_upsert` | `server`, `user_instruction` | Add one of the servers Navide connects to, or replace the one of the same name; the others stay. An env or header value of `***`, and `args` or `url` exactly as `mcp_list` shows them, keep what is stored while the transport, command, arguments, URL and every other entry of that map stay the same (masked `args` or `url`: while the transport, command, env and headers stay the same). Otherwise those masked values are left out, never asked for: the card and the answer's `keys_note` say how many, and the user enters them again in Navide on this computer. Adding a stdio server, or changing a stdio server's command, arguments or env, is `mcp_server.command`: it runs a command on this computer, and follows `user_instruction` like any other change. Its card, in the window and in a chat, shows the command to run, with the arguments recognized as keys or passwords hidden, and which arguments those are. Env values are on the card on this computer only, each unless its name or shape is secret-like; a chat, a phone and `change_request_status` show the names alone. Answers `server` (values masked) and `revision` |
| `mcp_servers_set_enabled` | `name`, `enabled`, `user_instruction` | Turn one of those servers on or off |
| `memory_save` | `path`, `text`, `expected_modified`, `workspace_path=""`, `user_instruction` | Write one instruction file `memory_list` reports, whole; `expected_modified` is the `modified` it gave (0 for a new file), and a file changed since fails with `MEMORY_FILE_CONFLICT`. The replaced text is kept for `memory_restore` |
| `memory_restore` | `path`, `expected_modified`, `workspace_path=""`, `user_instruction` | Put back the version the last save replaced (restoring again undoes it) |
| `skills_create` | `name`, `description`, `user_instruction` | Create a skill in the shared library. Answers `skill` |
| `skills_save` | `name`, `fields`, `body`, `expected_revision`, `user_instruction` | Edit a skill Navide created: frontmatter `fields` to change and the whole `body`; a stale `expected_revision` fails with `SKILL_CONFLICT` |
| `skills_delete` | `name`, `user_instruction` | Delete a skill Navide created (it goes to the system Trash) |
| `skills_migrate_native` | `real_path`, `user_instruction` | Move a CLI's own skill into the shared library, leaving a link where it was |
| `skills_restore_native` | `name`, `user_instruction` | Move a migrated skill back where it came from |
| `group_chat_create` | `name`, `members`, `workspace=""`, `commander_kind=""`, `commander_ref=""`, `budget_per_hour?`, `max_rounds?`, `offline_policy=""`, `summary_writer=""`, `user_instruction` | Create a group chat; without a commander the first member moderates. Answers `chat` |
| `group_chat_update` | `id`, `changes`, `user_instruction` | Change `name`, `commander_kind`, `commander_ref`, `budget_per_hour`, `max_rounds`, `offline_policy` or `summary_writer` |
| `group_chat_members` | `id`, `add?`, `remove?`, `modes?`, `user_instruction` | Add or remove members, or set a member's mode (`all` or `mention`) |
| `group_chat_delete` | `id`, `user_instruction` | Delete a group chat with its messages |
| `commander_create` | `name`, `agent=""`, `workspace=""`, `duty=""`, `account_id=""`, `model=""`, `effort=""`, `icon=""`, `color=""`, `pane_id=""`, `user_instruction` | Create a commander, as the Create commander dialog does. Without `pane_id` a new pane is opened for it (and a Navide window first, when none is open); if that pane cannot become the commander it is closed again. With `pane_id` that pane becomes the commander, and the card says how many of its chat bindings and schedules move to it |

Turning a skill on or off is `skills_set_delivery`'s `enabled`.

#### System scheduled jobs, webhook triggers, chat bindings, quota switch and sharing

The same gate and the same `user_instruction`. `scheduler_system_list`,
`pipeline_webhook_list` and `share_import_preview` only read and take no
instruction. No answer carries a webhook key or GitHub secret.

| Tool | Parameters | What it does |
|---|---|---|
| `scheduler_system_list` | — | List this machine's crontab entries and macOS LaunchAgents, as the Schedule panel shows them. Only a LaunchAgent with `managed` true can be changed |
| `scheduler_system_set_enabled` | `kind`, `target`, `enabled`, `user_instruction` | Turn one crontab entry (`kind: "crontab"`, `target`: its `raw` line) or LaunchAgent (`"launchagent"`, its label) on or off. Machine-wide; the confirmation shows the command to run, with the arguments recognized as keys or passwords hidden |
| `scheduler_system_remove` | `kind`, `target`, `user_instruction` | Permanently remove one: a LaunchAgent is unloaded and its plist deleted. Counts toward the deletions one instruction may make |
| `pipeline_webhook_list` | — | List the webhook triggers with their state, and whether Navide accepts webhooks. No key is listed |
| `pipeline_webhook_create` | `name`, `pipeline_id`, `kind="webhook"`, `workspace_path=""`, `events?`, `fields?`, `per_minute?`, `per_day?`, `approval_timeout_min?`, `no_gate=false`, `form_public=false`, `user_instruction` | Create a trigger, turned off, whose runs wait for the user at every tool call. With `no_gate` (start without approval) the card says that messages from outside start the agent without asking; with `form_public` (a form that opens from outside this computer), that anyone with the URL can fill it in. The key is not returned: the user replaces it in Navide's Webhook settings to see one. Answers `trigger`, `problem` and `note` |
| `pipeline_webhook_set_enabled` | `id`, `enabled`, `user_instruction` | Turn a trigger on (needs a pipeline it can run, `BINDING_REFUSED`) or off |
| `pipeline_webhook_set_unattended` | `id`, `unattended`, `user_instruction` | Turn "Run unattended" on or off. Turning it on (`webhook.unattended_on`): the card says that messages from outside start the agent without asking; refused for an instruction from a chat, and its card is shown in Navide's window only |
| `pipeline_webhook_rotate` | `id`, `user_instruction` | Replace a trigger's key or GitHub secret; the old one stops working. The new one is not returned |
| `channels_unbind_many` | `pane_ids`, `user_instruction` | Unbind several panes from their chats. Each binding is one item the user may approve or not, and each counts toward the deletions one instruction may make |
| `cli_failover_set_policy` | `mode`, `user_instruction` | Set the account switch when quota runs out: `off`, `notify` or `auto`. Answers `policy` |
| `share_rekey` | `link_id`, `user_instruction` | Replace a share link with a new one to the same content (requires Navide Cloud); the old link stops opening. Answers the new `url` |
| `share_export` | `selection`, `name=""`, `description=""`, `user_instruction` | Build a settings bundle of the selected Prompts, MCP servers, Skills and instruction files. Nothing is written to disk: the bundle is in the answer. Secret values are left out, and what looks like a key in an MCP server's args or URL is masked; the card and `masked_keys` say how many, and whoever imports it adds them back |
| `share_import_preview` | `bundle` | What importing would do, item by item. Writes nothing |
| `share_import_apply` | `bundle`, `selection`, `user_instruction` | Import the selected items; each is one item the user may approve or not. A bundle that brings a stdio MCP server is `share.import_command`; its card shows the command it runs on this computer |

#### Navide plugins

The same gate and the same `user_instruction`. `plugins_pack_list` and the
`versions` and `codes` reads of `marketplace_testplace_manage` only read.
Each change is done by the same function as the window's own button.

| Tool | Parameters | What it does |
|---|---|---|
| `plugins_enable_all` | `include_user_stopped`, `user_instruction` | Settings' Resume all: put the switches back as they were before the stop and enable the plugins it stopped. By default only the plugins the user did not stop themselves; `include_user_stopped: true` also resumes the ones the user stopped, and the card lists them apart. Answers `resumed` and `failed` (plugin ids) |
| `plugins_set_network_strict` | `plugin_id`, `strict`, `user_instruction` | Turn a plugin's "Only allow declared network hosts" on or off. Turning it off (`plugin.network_off`): the card says that the plugin can connect to any website; refused for an instruction from a chat, and its card is shown in Navide's window only. The switch limits the plugin only while Guard's master switch is on; the answer carries `guard_master` |
| `plugins_set_prerelease` | `plugin_id`, `enabled`, `user_instruction` | Turn a plugin's "Get pre-releases" on or off; nothing is installed |
| `plugins_set_notify_agents` | `plugin_id`, `allowed`, `user_instruction` | Turn a plugin's "Notify agent panes" on or off; only for a plugin that declares `agentNotify`. Turning it on (`plugin.notify_agents_on`): the card says that the plugin can send messages into agents; off is `plugin.notify_agents_off` |
| `plugins_restart` | `plugin_id`, `user_instruction` | Restart a plugin; an update waiting for a restart switches in |
| `plugins_pack_list` | — | The installed plugin packs: `id`, `version`, `members`, `installedByPack` |
| `plugins_pack_remove` | `pack_id`, `members=[]`, `user_instruction` | Uninstall a pack; its plugins stay unless named in `members` (only its `installedByPack`). Counts toward the deletions one instruction may make |
| `plugins_dev_reload` | `plugin_id`, `user_instruction` | Reload a plugin loaded from a developer folder. When its permissions or background program changed, the card lists what the reload gives it and the approval is the user's consent (recorded as the agent's request the user approved); nothing is unloaded before that, and a folder that changes again or moves before the approval is not reloaded. The card names the folder, and says so when another program added it. With `user_instruction` a trusted folder reloads directly, and the summary the user gets lists the permissions it gave; a folder another program added is always asked on the card |
| `plugins_dev_remove` | `plugin_id`, `user_instruction` | Remove a developer folder from Navide; the folder and its files stay on disk. Counts toward the deletions one instruction may make |
| `marketplace_testplace_join` | `code`, `user_instruction` | Join a test with an invite (`tpi_`) or public test code (`tpc_`) the user gave. The code is never shown on the card, returned or recorded |
| `marketplace_testplace_leave` | `plugin_id`, `user_instruction` | Leave a test; the installed build stays |
| `marketplace_testplace_manage` | `plugin_id`, `action`, `code_id=""`, `version=""`, `user_instruction` | For the user's own plugin: `versions` and `codes` read (never a code itself); `code-revoke` revokes code `code_id`; `promote` sends test build `version` to Marketplace review, and the card says that once approved anyone can install it. Creating a code is the user's own press (`USER_ONLY`) |

#### Navide window and app

The same gate and the same `user_instruction`. `settings_app_update_status`
and `settings_app_update_check` do not ask. The window does each change
through the same function as its own button or menu; those ui actions are
refused on `ui_invoke` (`ui_dedicated_tool`).

| Tool | Parameters | What it does |
|---|---|---|
| `settings_app_update_status` | — | The Navide app update state (`status`, `currentVersion`, `availableVersion`, `percent`) and the update settings |
| `settings_app_update_check` | — | Check for a new Navide version now; downloads nothing |
| `settings_app_update_download` | `user_instruction` | Start downloading the new version a check found (`app_update.download`); follow it with `settings_app_update_status`. `NOT_AVAILABLE` when none is waiting |
| `settings_app_update_install` | `user_instruction` | Restart Navide to install the downloaded version (`app_update.install`). Every pane is interrupted: the answer and the user's summary go out first and the restart starts a few seconds later. `NOT_READY` when nothing is downloaded |
| `settings_app_update_set` | `settings`, `user_instruction` | Change update settings: `autoCheck`, `autoDownload`, `autoInstallOnQuit`, `notifyOnCheckFailure`, `retryDownload` (booleans), `channel` (`stable`/`beta`), `checkFailureThreshold` (1-10), `downloadRetryCount` (0-5), `installTimeoutSeconds` (5-120). `app_update.settings`; switching the channel to `beta` is `app_update.channel_beta`, and its card says beta builds are not fully tested |
| `workspace_reorder_tabs` | `order`, `workspace=""`, `user_instruction` | Put a workspace's tabs in a new order (every tab id once); `tab.reorder` |
| `window_detach_group` | `group`, `workspace=""`, `user_instruction` | Open a tab group (id or name) in its own window; `window.detach_group` |
| `cli_minimize_pane` | `target`, `minimized`, `pane_id=""`, `user_instruction` | Minimize a pane to the sidebar or restore it; `pane.minimize` / `pane.restore` |
| `cli_collapse_pane` | `target`, `collapsed`, `pane_id=""`, `user_instruction` | Collapse or expand a pane; `pane.collapse` / `pane.expand` |
| `cli_mute_pane` | `target`, `muted`, `pane_id=""`, `user_instruction` | Mute or unmute a pane's notifications; `pane.mute` / `pane.unmute` |
| `workspace_recent_pin` | `path`, `pinned`, `user_instruction` | Pin or unpin a workspace in the recent list; `workspace.pin` / `workspace.unpin` |
| `workspace_recent_remove` | `path`, `user_instruction` | Remove a workspace from the recent list; the folder is not touched. `workspace.remove`, counts toward the deletions one instruction may make |

### CLI permissions

| Tool | Parameters | What it does |
|---|---|---|
| `cli_permission_settings` | `yolo`, `workspace_path`, `reason`, `user_instruction` | Read, or change, the global switch that lets CLIs skip their permission prompts. Called with no argument it only reads; `yolo=false` turns it off at once. `yolo=true` is filed as `settings_set("agentTeam.yolo", true)` and answers as that does: with the receipt of the user's own instruction it is written at once, otherwise the user confirms it on a card. Panes already open take it when they restart. Returns the window's own `{ok, result, error}`, `result` being `{yolo, agents}` with one `agents` entry per CLI vendor — `{agent, mode, skipFlag}`. `ok: false` with `error_code: "ui_no_window"` means no Navide window was open to ask |

"Yolo" is Navide's name for the permission-bypass flag it passes a CLI at spawn
(claude's `--dangerously-skip-permissions`, and each vendor's equivalent).
Turning it on means the CLIs Navide starts stop asking before they edit files,
run shell commands or make network calls in the user's workspace, and act on
their own judgement instead. That is the user's call to make — do not switch it
on to get your own work past a prompt.

**It is not pipeline scope, and not workspace scope.** It is ONE setting for
the whole app, stored with the user's settings and read by every path that
starts a CLI: new panes opened by hand, pipeline slots, the in-window CLI dock,
resumes and restores alike. A change applies to CLIs started **after** it —
processes already running keep the flags they were launched with, so turning it
off does not reach back into a pane that is already going. `workspace_path` is
**addressing only**: it picks which window is asked, not what the change
applies to. Every window gives the same answer and a write through any of them
reaches all of them, so it defaults to the calling pane's window and a caller
with no pane that names nothing simply gets whichever window is open. There is
no per-project version of this setting to reach by passing a different path.

**Reading `yolo` on its own will mislead you.** Each vendor has its own `mode`,
and it BEATS the global switch: `inherit` follows it, `force-on` and
`force-off` ignore it. So `yolo: true` does not mean every CLI bypasses, and
`yolo: false` does not mean none does. The per-CLI answer is
`agents[].skipFlag` — the flag that vendor would actually be launched with
right now, empty string meaning none. Vendors with no bypass flag at all
(grok, opencode, pi) are always empty there whatever the switch says.

### Settings

| Tool | Parameters | What it does |
|---|---|---|
| `settings_list` | `category`, `tier`, `query` | The settings an agent can see, each `{key, title, category, tier, scope, settings_path, description, type, range, unit, default, value, safer, agent_access}`. A tier c setting carries no `type`, `default` or `value` |
| `settings_get` | `key` | One setting as listed, plus its 3 latest changes (`recent_changes`) |
| `settings_set` | `key`, `value`, `reason` | Change one setting. Tier a: `{status: "applied", previous, value, change_id}`. Tier b: `{status: "needs-user", approval_id, expires_at}`. Tier c: `error_code: "settings_human_only"` with `settings_path` |
| `settings_reset` | `reason`, `key` or `change_id` | Back to the default (`key`), or undo one change (`change_id`); tiered like `settings_set` |
| `settings_request_status` | `approval_id`, `wait_s` | Where a tier b change stands: `pending`, `completed` (with `change_id`), `rejected`, `failed` or `expired` |

Every setting an agent can reach is listed in one registry
(`settings_registry.py`) with its type, range, default and tier; a key that is
not listed does not exist for these tools, so the user's settings document is
never writable as a whole. Ask the user before you change anything: `reason`
is required, and it is shown to them.

- **Tier a** — only the user's own experience, easy to change back (the stuck
  process notice, the test worker cap, resource alerts). Written at once. Every
  main window shows who changed what, from what to what, with an Undo button;
  the change is kept in the settings audit, and `settings_reset` with its
  `change_id` undoes it.
- **Tier b** — other panes, cost, security or outside services (automatic
  reclaim, the live CLI cap, Navide plugin limits, scheduler and pipeline
  ceilings, the chat message rate, message log retention, Guard, the permission
  bypass `agentTeam.yolo` and each CLI's `agentTeam.cliPermission.<cli>`, Guard's
  allow prefixes `guard.allow_prefixes`). Nothing
  changes: the main window shows the draft, marked as filled in by an agent,
  and the user confirms or turns it down there. Follow it with
  `settings_request_status`.
- **Tier c** — trust, pairing and keys (trusted SSH hosts and containers,
  devices, credentials, App Lock). No tool changes them and no value is ever
  returned; open the page for the user with `ui_invoke` `ui.settings.open`.
- **Guard** (`guard.enabled`) is Guard's master switch: off, the commands
  agents run are not checked, plugins' network limits do not apply, and
  unattended webhook runs go unchecked. Under it, **Check dangerous
  commands** (`guard.commands_enabled`) switches the command check on its
  own, and so do these, each on unless the user turned it off:
  - **Ask again after another message arrives** (`guard.recheck_enabled`).
  - **Mask keys and passwords** (`guard.mask_enabled`): in what goes to a chat or a paired phone
    and in the record of what could not be sent.
  - **AI reviews use your own settings** (`guard.review_enabled`). It also
    covers what an AI rewrite in the editor reads of the project.
  - **Don't run a project's programs when viewing Git** (`guard.git_enabled`).
    Off, looking at a project's Git may also connect. An AI review's own reads
    stay protected while `guard.review_enabled` is on.

  All of them are switched only on this computer, on or off: an instruction
  from any chat is refused (`not-from-a-chat`), the user's instruction typed
  into your pane switches it at once, and without one the user confirms it
  in Navide's window, never in a chat.

A setting with `safer` is tiered by direction: a change toward the safer end
(a lower cap, a longer retention) is applied at once as tier a, and a
change the other way needs the user. A change is made by a CLI pane
(`pane-caller-required` otherwise), so the record can name it. Requests live in
memory: a backend restart forgets them. These tools reach this machine's
settings only.

### Changes the window already offers

These tools make a change the user can already make in Navide's window.
Every one takes an optional `user_instruction` and goes through one change
gate:

- **With a valid `user_instruction`** — the receipt id that came with the
  user's own instruction to your pane (a Telegram message from an allowed
  chat, or `"local"` for what the user last typed into the pane) — the change
  runs at once. It is recorded with the instruction's text, and a summary goes
  back to where the instruction came from.
- **Without one**, or with one that does not hold (another pane's, older than
  30 minutes, relayed more than 3 times), the user is asked first: the answer
  is `{ok: true, status: "pending_confirmation", request_id}`, a confirmation
  card appears in Navide (and in the bound Telegram chat), and
  `change_request_status(request_id, wait_s)` tells you what the user decided.
  A change that reaches outside your pane's workspace, or a delete that cannot
  be undone, is also confirmed first.

A change that executed answers `{ok: true, status: "executed", ...}` with the
fields listed below.

| Tool | Parameters | What it does |
|---|---|---|
| `share_extend` | `link_id`, `ttl_days=7`, `user_instruction` | Keep one share link opening for `ttl_days` (1 to 30) from now (requires Navide Cloud) |
| `share_revoke_all` | `user_instruction` | Revoke every share link of this account (requires Navide Cloud) |
| `cli_account_rename` | `agent`, `profile_id`, `name`, `user_instruction` | Rename one CLI account; `"__default__"` is the built-in Default; `""` clears the name. Answers `name` |
| `cli_account_reorder` | `agent`, `slot_ids`, `user_instruction` | The order automatic switching tries one CLI's accounts in; `[]` goes back to ranking by remaining quota. Answers `slotOrder` |
| `workspace_set_display_name` | `display_name`, `workspace_path=""`, `user_instruction` | The name a workspace is shown under; `""` goes back to the folder name. The folder is not renamed |
| `cli_reorder_pane` | `target` or `pane_id`, `before`, `user_instruction` | Move one pane to the place of pane `before` (same workspace and tab), as dragging it in the sidebar does |
| `plugins_settings_set` | `namespace`, `name`, `key`, `value`, `user_instruction` | One declared setting of an installed plugin, as its settings form writes it. A plugin's secrets are not settings and are not reachable here |
| `plan_delete` | `rel_path`, `workspace_path=""`, `user_instruction` | Delete a plan (it goes to the system Trash) |
| `plan_set_archived` | `rel_path`, `archived`, `workspace_path=""`, `user_instruction` | Archive a plan, or bring it back |
| `plan_rename` | `rel_path`, `new_name`, `workspace_path=""`, `user_instruction` | Rename a plan's file; `new_name` looks like `release-notes_3fa2c1.html` |
| `plan_set_pinned` | `rel_path`, `pinned`, `workspace_path=""`, `user_instruction` | Pin a plan to the top of the Plans list, or unpin it. Pins stay on this machine; an open Plans list shows the change at once |
| `devices_block` | `device_id`, `reason=""`, `user_instruction` | Block another machine, as the account window's Block does: it is refused ahead of every rule |
| `devices_unblock` | `device_id`, `user_instruction` | Lift a block; the machine is back to the rules, which deny by default |
| `devices_unpair` | `device_id`, `user_instruction` | Unpair another machine and tell it; a block stays. Not this machine (`forbidden`) |
| `devices_defer` | `device_id`, `user_instruction` | "Not now" for a paired machine waiting on a decision; what it may reach does not change |
| `devices_rebuild_trust` | `user_instruction` | Start the record of trusted machines over when this machine can no longer read it; every pairing is lost |
| `guard_rules_change` | `action`, its arguments, `reason`, `user_instruction` | Change one of Guard's rules as Settings → Security does. `action` is `rules.add` (`kind`, `pattern`, `level`, `note`), `rules.remove` (`id`), `terminal.set_category` (`id`, `enabled`), `add_pattern` (`kind`, `pattern`), `remove_pattern` (`id`), `add_exemption` (`rule`, `pattern`), `builtin.set_level` (`id`, `level`) or `branches.remove` (`name`). A stricter change is written at once (`status: "applied"`); one that loosens Guard goes through the change gate as `guard_allow.<action>`. It never turns Guard on or off |
| `plan_edit_note` | `rel_path`, `note_id`, `text`, `workspace_path=""`, `user_instruction` | Change the text of a review note the user wrote |
| `plan_delete_note` | `rel_path`, `note_id`, `workspace_path=""`, `user_instruction` | Delete one review note |
| `plan_edit_todo` | `rel_path`, `todo_id`, `content`, `workspace_path=""`, `user_instruction` | Change the text of one todo (its status stays `plan_update_todo`'s) |
| `plan_delete_todo` | `rel_path`, `todo_id`, `workspace_path=""`, `user_instruction` | Delete one todo |

The `plan_*` tools here are carried out by the Plans plugin 1.4.0 or later;
with an older one they answer `PLUGIN_UPDATE_REQUIRED` and change nothing.
Changes to what this machine trusts (pairing, devices, credentials, keys,
App Lock, sync) are refused even with an instruction:
only the user makes them, in the window.

## Resources

Three read-only URIs. A client lists and reads resources on the user's behalf —
attaching one to a conversation is something the person does, not something an
agent is talked into — so each is strictly read-only, and each is a view of
data a tool already serves rather than a second implementation of it.

| URI | Name | What it returns |
|---|---|---|
| `navide://workspace/plans` | `workspace_plans` | `{workspace_path, plans}` — the index of the plan documents in your workspace's `.agent-team/plans/`, the same listing `plan_list` returns, as JSON |
| `navide://workspace/plan/{rel_path}` | `workspace_plan` | One plan document: `{rel_path, meta, html}`, read through `plan_read`'s own path guard |
| `navide://panes` | `panes` | The CLI panes you can send instructions to, the same roster `cli_list_targets` returns, as JSON |

A resource read is authenticated exactly as a tool call is: the same caller is
resolved, and an unwired caller is refused the same way. The two workspace
resources take the caller's own workspace and have no parameter for naming
another project, so they are for a pane caller — an external client, which has
no pane identity, has no workspace for them to resolve.

**`rel_path` is a single URI segment.** The SDK matches a template parameter
with `[^/]+`, so it cannot carry a raw `/`: the bare filename works as it is,
and the full `.agent-team/plans/<file>` form has to be percent-encoded
(`.agent-team%2Fplans%2F<file>`). The value is decoded before it is resolved,
which is what keeps the guard load-bearing rather than decorative — `%2E%2E%2F`
is `../` by the time it would reach the filesystem, and `plan_read` refuses
anything that leaves the plans subtree.

## Prompts

Three templates for the **user**, not documentation for the model: a client
surfaces these to the person, usually as a slash command, and what comes back
is inserted into their message. Each one therefore renders a filled-in
instruction that stands on its own when sent.

| Prompt | Arguments | What it asks for |
|---|---|---|
| `delegate_to_pane` | `target`, `task` | Send `task` to the CLI pane addressed by `target` with `cli_send`, then stop and wait for its reply rather than doing the work yourself — running `cli_list_targets` first if that address is not in the roster, and asking which pane was meant rather than guessing at a similar name. The message it sends asks `target` to report back with `cli_send` when it is done |
| `start_pipeline` | `task` | Start this workspace's pipeline run for `task` — but read `pipeline_status` for whether a run is already in progress and `pipeline_list` for which stages it opens first, say what it is about to open (this spends CLI quota), and wait for the user to say go. Then report whether the run actually started, and what the window gave as the reason if it did not |
| `review_plan` | `rel_path` | Read the plan document at `rel_path` with `plan_read` and go through it as a reviewer, checking its claims against the code. Record each finding on the document itself with `plan_add_note`, one note per finding, rather than only reporting back, then say whether the plan is ready to approve as it stands |

## A pane's id outlives its pane

A CLI pane's connection URL is written once, when the pane spawns, and the CLI
process keeps it for as long as it runs. The `pane=<id>` in it is that pane's id
at that moment — and a pane id belongs to the pane, not to the process inside
it. Reloading a window, detaching a run group, or taking one back from a
detached window rebuilds the pane around the same running CLI and gives it a new
id, leaving the URL naming the old one.

That old id still works. The window records where it went, so a call carrying it
is answered as the pane the process is actually attached to: the same workspace
the `plan_*` tools default to, the same `you` in `cli_list_targets`, the same
identity `cli_send` checks a bare name and a self-send against. Reloading twice
does not break the chain — each hop is flattened onto the current pane — and an
id is never allowed to follow a pane into another workspace.

An id is an address as well as an identity. `cli_send`, `cli_send_and_wait`,
`cli_read_log`, `cli_get_status` and `cli_wait_idle` each take a `pane_id` that
is used in place of their address argument, and it is the only way to reach one
of two panes in a workspace that share a name — a name matching both is refused
as `ambiguous-target` rather than guessed at. It resolves through the same
table, so an id that outlived a reload or a detach addresses the pane it
followed. What it does not outlive is a pane rebuilt around a *fresh* CLI: that
path declares no former ids, and those tools answer `unknown-pane-id`, which
means "read a fresh id from `cli_list_targets`", not "that pane is gone". A
remote pane's id was minted by another machine's registry and is not one of
these, so a cross-device target is still addressed by name.

A pane's [push channel](inter-cli-messaging.md#push-channels) mostly follows the
same way, with one exception. A window reload keeps it, and so does a run group
coming back from a detached window. A **detach** does not: the window handing
the pane over releases it — and its channel with it — before the receiving
window claims the pane, so a detached pane is typed into as it was before
channels existed, until its CLI is restarted. A Claude pane is unaffected: its
hook re-arms itself at the next turn end.

Which id superseded which is something a Navide window declares, and it is taken
at its word — during a detach the id being claimed is still live and owned by
the window letting go of it, so a claim over a live pane cannot be told apart
from a legitimate hand-over and is logged rather than refused. The one
irreversible consequence is refused separately: a pane a connected window still
mirrors never gives up its push channel, whoever asks.

One case is known to log that warning without a hand-over behind it: a main
window reloading while one of its run groups is detached restores that group's
panes before it learns the group is somewhere else, and briefly claims the child
window's ids. It corrects itself the moment the window is told, and the child's
push channel is never taken.

What is still refused is an id that names nothing at all: the pane was closed,
or the window that owned it has been gone long enough to be forgotten. There is
no identity left to act as, so every tool on the endpoint answers `this pane's
id is stale`, and reopening the pane is the remedy. (That is a different word
from the `stale` flag on a queued message above, which only says a message has
been waiting more than two minutes.)

This is not the same problem as the tool *list* below. The list is a snapshot
the client took when it connected and Navide has no way to refresh it; the id is
resolved by Navide on every call.

## The tool list is read once

An MCP client asks for a server's tool list when it connects, and Navide's
`/plan-mcp` never changes it afterwards. So **whatever a client saw at that
moment is what it keeps**:

- A **CLI pane** snapshots the list when its CLI process starts. A pane that was
  already running when Navide was updated is talking to a backend that no longer
  exists; reopen the pane to pick up tools or parameters a newer Navide added.
- An **external client** keeps its list until you reconnect it. The connection
  URL changes across restarts anyway (the port is picked at launch), so this
  usually resolves itself.

After an upgrade Navide says so once, in the announcements feed in the status
bar: a "MCP tools may have changed" entry naming the version it replaced. It
appears only when this backend actually started at a different version than the
previous one — never on a first install, and never on an ordinary restart.

### Why Navide does not just tell the clients

The protocol has an answer for this — a server declares the `tools.listChanged`
capability and then sends `notifications/tools/list_changed` when its tool set
changes, and a client that handles it re-reads the list mid-session. Navide
cannot use it, for two independent reasons.

**The transport has nowhere to push.** `/plan-mcp` runs streamable HTTP in
stateless mode with JSON responses: a transport is built and torn down per
request, and no stream is held open. A server-initiated notification has no
route to a client in that configuration — the MCP SDK addresses it to a
long-lived stream, finds none, and drops it. Making it deliverable would mean
running the session-oriented mode instead, which is the state this endpoint is
deliberately built without. (The 2026-07-28 revision of the spec removed
protocol-level sessions and moved these notifications onto a client-opened
`subscriptions/listen` stream — a held-open stream either way.)

**Half the CLIs would ignore it.** Verified against each client's own source or
documentation, 2026-08-17:

| CLI | Re-reads the tool list on `list_changed`? |
|---|---|
| Claude Code | Yes, since 2.1.0 |
| GitHub Copilot CLI | Yes |
| OpenCode | Yes |
| Grok | Yes |
| Codex CLI | No — logs the notification and does nothing |
| Cursor (`cursor-agent`) | No — refresh is manual, via `/mcp` |
| Qwen Code | No — the fork dropped the handler upstream Gemini CLI has |
| Kimi CLI | No — no notification handling at all |

And there is nothing to notify about in any case: every `/plan-mcp` tool is
registered at import, and the set never changes while the backend runs. Reopening
the pane is the whole remedy, which is why it is documented rather than
engineered around.

## CDP debug (escape hatch)

Settings → MCP → External access also has a **Chrome DevTools Protocol**
toggle ([`src/main/cdp-debug.ts`](../../src/main/cdp-debug.ts), config in
`userData/cdp-debug.json`). Enabling it requires an app restart — Electron
only honors `--remote-debugging-port` when set before the app is ready — and
the debug port binds to `127.0.0.1` only.

This is a fallback, not the primary integration path: use the tool catalog
above for anything it covers. CDP exists for what isn't — taking a
screenshot of the actual rendered window, or driving something with no
registered `ui.*` action. Treat it as a last resort, because of what it can
do (see below).

## Security model

| Enabling this... | ...means |
|---|---|
| **Allow external MCP clients** | Anything running on this machine can control Navide while it's on: spawn and close panes, send instructions to any CLI pane in any open workspace, open plans/Git/Pipeline windows, and read another pane's conversation log. |
| **CDP debug** | Anything running on this machine can execute arbitrary code inside Navide's renderer while it's on — full remote-debugging access, not scoped to any tool contract. |

Practical notes:

- Both toggles bind to `127.0.0.1` only — no LAN or remote exposure — but on
  a shared machine, "this machine" includes every other local user account
  and every other process running as you.
- The external token is a bearer secret: anyone with the Connection URL has
  full external access until you regenerate the token. It is stored in
  plaintext in `plan_mcp_auth.json` under the app data directory.
- Filesystem writes through these tools are still bounded by the same path
  guard the rest of the backend uses (`fs_service._resolve_safe`) — plan
  tools can only write inside a workspace's `.agent-team/plans/`. UI actions
  and CDP have no equivalent sandbox: a UI action does whatever its handler
  in `App.vue` does, and CDP is unrestricted code execution.
- Turn external access and CDP back off when you're done with whatever
  needed them; neither is meant to be left on by default.

See also: [Privacy and data flows](privacy.md) for Navide's general local-first
data posture, and the in-app "說明" tab under Settings → MCP for the two
directions every pane gets automatically.
