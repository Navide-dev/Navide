# Security threat model

This is the model every security review of Navide is checked against. A
finding that does not map to one of the four attacker positions below is a
quality issue, not a security one, and is filed as such. Change this file
whenever a trust boundary moves (a new socket, a new token, a new place
untrusted content is rendered); the pull request that moves the boundary
carries the update.

Framework: the Threat Modeling Manifesto's four questions (what are we
building, what can go wrong, what do we do about it, did we do enough) with
STRIDE as the checklist for "what can go wrong".

## What we are building (data flow, in words)

```
 ┌──────────────────────────── one machine, one OS user ──────────────────────────────┐
 │  Electron main ──IPC──▶ renderer windows (main, Editor, Plan, Git)                  │
 │      │                    │ plugin <webview> guests (untrusted plugin UI)           │
 │      │                    │ preview iframes (untrusted HTML, sandbox="")            │
 │      ▼ spawn + ws token   ▼ ws (127.0.0.1, token in 0600 file)                      │
 │  Python backend ◀──ws──── MCP server (per-pane URL: ?pane=&t=, one token per pane)  │
 │      │  PTYs for CLI agents      ▲ plugin broker (same socket)                      │
 │      │  hooks: CLI → HTTP /hooks (0600 header file)                                 │
 │      ▼                                                                             │
 │  server_link ──wss──▶ Navide Cloud relay ──▶ peer devices (signed, sealed, SAS-pinned)
 └────────────────────────────────────────────────────────────────────────────────────┘
```

Secrets and where they live: trust store, server token and workspace salt in
the Keychain; the confirm-token key and the host token handed to the backend
over stdin (never the spawn environment, which `ps -E` shows); the ws
token and the hook secret in 0600 files under the app data dir; each pane's
MCP token, minted for that pane at spawn and revoked when it closes, in the
pane's spawn environment, a 0600 file under `plan-mcp-panes/` in the app data
dir, or its per-pane home, never in its command line (any process running as
the same user can read those; see position 3 below).

Portable CLI credentials (a pasted value Navide injected into a pane's
environment) were removed in 0.2.32. A one-time cleanup
(`portable_credentials_cleanup.py`) erases what a device that used them still
held — the `navide-portable-credential-key` app secret, the
`portable_credentials` kv document and the imported `sync_credential_items`
rows — and makes no vault call on a device that never did. `credentials`
stays in the sync protocol's scope list only so a switch an older build left
on reads as off; there is no adapter for it.

## Attacker positions (who can go wrong)

| # | Position | What they can reach | What must hold |
|---|---|---|---|
| 1 | **A controlled relay or a remote peer** — the Navide Cloud server, or a device on the same account, is hostile. | Every frame that crosses `server_link`; the directory of devices and keys; pairing frames; every synced record. | The relay is a dumb pipe: it never gains trust. Pins are made by two people comparing a SAS that covers both the signing and the X25519 encryption key; messages are signed by the sender's pinned key and sealed to the recipient; policy documents are signed and sequence-numbered; a paired device gets `RING_SELF`, an unpaired one gets the policy, an unknown one gets nothing. Synced records are ciphertext under the account key the relay never holds. |
| 2 | **Another local OS account** on the same machine. | `127.0.0.1` ports; world-readable files (`~/.claude/settings.json` is 0644); `ps` output. | Nothing that authenticates may sit in a world-readable place or in argv. HTTP routes on the backend require the ws token or a per-workspace capability; hook endpoints require the 0600 header file. |
| 3 | **A same-user process holding a token** — the MCP server driving a CLI agent (which may be taking instructions from position 1 or from repository content), or the plugin broker. Has the ws socket or a pane credential. | Every ws handler; every MCP tool; every `ui.*` renderer command. | Trust-changing actions need a confirmation only a window can mint (`confirm_token`, bound to action, device and subject). Pane-private data (an inbox) is served only to the pane it belongs to. Argument shapes that reach a command line are refused, not sanitised. Nothing reachable from here changes what a remote party may do. |
| 4 | **Untrusted content inside a window** — a preview iframe, a plugin webview, a rendered message. | The renderer's DOM and whatever the preload exposes; IPC if the frame can reach `ipcRenderer`. | `contextIsolation` on, `nodeIntegration` off; sensitive IPC handlers accept only the top frame of a real BrowserWindow (`isAppWindowSender`); previews load through capability URLs the frame cannot forge; webview preferences are pinned in `will-attach-webview`. |

Explicitly **not** in the model: a process running as this user that reads
the app's memory or attaches a debugger. No secret the app holds is out of
its reach, and the audits say so wherever a control stops there.

## STRIDE, per boundary

| Boundary | Spoofing | Tampering | Repudiation | Info disclosure | Denial of service | Elevation |
|---|---|---|---|---|---|---|
| Relay ↔ device | pinned sign key, SAS at pairing | signature over frame incl. from/to device | message log with sender identity | sealed box to recipient key | policy caps, replay window (`seenMessages`) | ring from pin, never from a member id the relay states |
| Backend ws | ws token (0600) | confirm token for trust writes | backend.log | fs routes need token / capability | idle reclaim, terminal caps | `_confirmed` on the nine trust actions |
| MCP / pane | pane credential (one token per pane; readable by any process of the same user) | argument-shape refusal | message log `origin` | inbox bound to caller's pane | wait caps (120 s), list caps | no trust-changing ws type reachable (test-pinned) |
| Renderer IPC | `isAppWindowSender` on sensitive handlers | preload exposes narrow functions | — | previews via capability URL | — | webview prefs pinned |
| Hooks HTTP | 0600 header file read at fire time | vendor allowlist | — | empty 403 body | — | — |

### Pipeline command nodes

A pipeline `command` node runs one command line as this OS user, with no pane
and no agent CLI (`pipeline_command.py`), so neither the CLI's own permission
mode nor Guard's tool hooks see it. Anyone holding the ws socket or a pane
credential (position 3) can write such a node through MCP `pipeline_graph`, an
n8n import or the editor, and a schedule or webhook can start the run. Two
controls stand in for the ones a pane would have:

- **Approval, window-only.** `pipeline.command.run` runs a line only when
  the SHA-256 of its canonical `{command, cwd}` is in the approved set, and
  only `pipeline.command.approve` adds to it — which needs a `confirm_token`
  for that exact `{command, cwd}`, minted by the main process for an app
  window (`TRUST_CONFIRM_ACTIONS`). The `cwd` in both is the folder the line
  runs in, absolute and with every link resolved (`run_folder`; an empty one
  is the run's workspace, a relative one is refused, and so is a network
  folder on Windows, where `cmd.exe` would run the line in the Windows
  folder instead), and it is the folder the Inspector shows. So `sh qc.sh`
  approved in one project does not run in another, and a link pointed
  elsewhere needs a new approval; the folder is resolved again right before
  the line starts. A position-3 caller can write and start a command node,
  never approve one; an edited line or folder is a new digest. Approving
  several at once goes through a list the user reads first (whole line,
  folder, locked files or why there are none, scripts changed since): each is
  then confirmed for the folder and hashes the list shows, so one whose graph
  node, folder or script changed meanwhile is refused and marked, and a line
  whose folder and files were never read is not approved but shown. `{{...}}`
  templates are not expanded in the line, so upstream output cannot change
  what was approved. The line holds no line break, control character,
  format character (Unicode category Cf: bidirectional marks, zero-width
  characters, tags), variation selector but U+FE0F, or blank letter (`command_hidden_char`, both graph twins
  and the approve and run requests), and the Inspector shows it
  wrapped with its length, so no tail hides behind what the user reads.
- **Only what the run's graph holds.** `pipeline.command.run` also needs the
  pipeline the workspace's run is of (a sub-pipeline's while one runs) to
  hold a command node of exactly that `{command, cwd}`
  (`NOT_IN_PIPELINE`): an approval made for one graph is no way to run the
  line from a request that no graph asks for.
- **Terminal command protection.** Every run passes
  `guard.terminal_policy.enforce` as a line typed into a terminal pane does,
  judged in the folder it runs in rather than the run's workspace, whatever
  the approval says (`GUARD_REFUSED`).
- **Ending the run ends its commands.** `pipeline.abort` and
  `pipeline.reset` cancel every command the workspace's run has in flight,
  whichever way its path is spelled (`pipeline_command.abort_running`), from
  the moment it was asked for: a running one is killed with everything it
  started, as on a timeout, one waiting for a slot never starts, and one
  asked for after the run ended is refused. A window sends
  `pipeline.command.cancel` ahead of the abort, so the node states it stores
  in between cannot give a waiting command the time to start; that message
  only ever ends commands. A window's connection dropping does not end a
  command it asked for as a node: the backend holds it by (workspace, run,
  node) and the window takes the result back with `claim` once reconnected;
  a claim never starts a command, and is answered only for the line and folder
  that node's command was started with, never after an abort. A run that
  starts in the workspace ends what an earlier one still held
  (`end_held_before`), a parent run waiting for it excepted, and the backend
  ends every command when it stops (`shutdown`). On macOS and Linux the whole process group is
  killed, also when the line ends by itself, so a child it left in the
  background does not outlive it. Windows has no such group and no job
  object here: the process tree is read and killed while the shell still
  runs, and what a shell that already exited left behind stays. The group is
  killed as soon as the shell exits, before its output is drained, while the
  group's id (the shell's pid) cannot yet be another process's; it is killed
  again at the end only if that id is not another process's by then.
- **The line stays out of the logs.** The run's log names the step and a
  shortened reason, the backend's log a digest: an argument can be a secret.
  The exception is a line terminal command protection refuses, or lets
  through only by a user's exemption: at most 200 characters of it are in
  that decision's audit row, and in the reason of a refusal.
  The line itself is stored in the pipeline, and what it prints in the run's
  recorded outputs.
  The last 3 lines it prints to standard error are in the step's error
  message and the run's log: the user guide says not to print secrets there.

Not covered: a command whose window went away and never comes back runs until it
ends, its timeout (10 minutes unless the step sets another, 24 hours at most),
an abort or reset, a new run in that workspace or the end of the app; no timer
ends it earlier. Once approved, the line runs as the user wherever its program
reaches (other paths, the network, `ssh`) — that is the feature. A process that
moves itself to a session of its own (`setsid`, a daemon) leaves the group and
can outlive the run. A command's group outlives a backend that is killed or
crashes; on macOS and Linux the groups of running commands are recorded in
the app data folder (`pipeline-command-groups.json`, pid, start time and
the machine's boot time) and the next backend ends them at startup
(`end_orphans`), skipping a group whose leader is a different process now and
every one recorded before the machine restarted. On Windows nothing ends them. The approval
binds the text of the line and the content (SHA-256) of each file the line
names (`command_scripts.script_lock`: split at the shell's operators, `~`
expanded, relative from the folder its `cd`s lead to, regular files under
4 MB, not a compiled program a command starts with, nor the target of a `>`
redirect, which the line writes and does not run); a changed file is
`NOT_APPROVED` until approved again. What a line runs without naming it as a
file is not bound. Where the line itself shows it — a variable or wildcard,
`-c`/`-e`/`-m` code for an interpreter or shell, one fed by a pipe, `<<<` or
`<(…)` (`… | sh`), a `trap` or an `eval`, a larger file, a line, a `cd` or a
prefix such as `env -C` that cannot be followed, no file at all — the
approval says so with the reason (`unlocked`), rather once too often than not
at all. Files those scripts import or source, a folder's contents, a program
found through `PATH` and what a program runs by itself (`npm run build` after
a locked script) are not covered and are only documented. Nor is code a tool
takes in a way of its own (`npm exec -c`, `make --eval`, `git -c` settings
without a `!` such as `core.pager`, the `e` command of `sed`, a line for
`ssh`), a function or alias defined in another file, or a pattern that only a
shell option turns on (zsh's `extendedglob`, bash's `extglob` outside
parentheses). And the files
are hashed again just before the line starts, so whoever can write them can
still swap one in that short window. Between the last look at the folder
and the start of the line, whoever can write there can still swap the folder or
a link on the way to it; they could already edit the scripts the line runs, so
this gives them nothing more.

## What we do about it (where the controls are)

- `backend/agent_team_backend/pipeline_command.py` (approval digest, Guard
  check, ending a run's commands) and `command_scripts.py` (the files a line
  names), tested in `backend/tests/test_pipeline_command_nodes.py`,
  `test_pipeline_command_scripts.py` and `test_pipeline_command_backend_exit.py`
- `backend/agent_team_backend/confirm_token.py`, `ws_auth.py`, `hook_auth.py`,
  `trust_store.py`, `device_pairing.py`, `device_signing.py`,
  `device_crypto.py`, `pane_policy.py`, `model_args.py`
- `src/main/ipcSender.ts`, `src/main/plugins/pluginGuestAttach.ts`
- `src/renderer/src/composables/useUiActionBus.ts` (`PANE_PRIVATE_ACTIONS`)
- Navide-Server: `preauth.ts` (two lanes), `throttle.ts` (no IP keys),
  `tokens.ts`, `mailer.ts`

## Did we do enough (how it is checked)

Every control above has a test that goes red when the control is removed;
each audit runs that mutation, records the count and lists what was **not**
verified.
