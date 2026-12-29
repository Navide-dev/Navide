# Architecture

This document describes the product model and stable ownership boundaries in the current Navide application. For the underlying beliefs, see the [Manifesto](manifesto.md). For historical implementation milestones, see [spec.md](spec.md). For future direction, see [roadmap.md](roadmap.md).

## Product architecture

Navide is an AI-native engineering environment for one engineer directing multiple coding agents. The orchestration control plane is a core subsystem, not the complete product identity.

The product is organized around three engineering loops:

```text
Genesis
Idea → requirements → plan → design → implementation → review → tests → prototype

Evolution
Goal → coordinated sessions → changes → tests → correction → verified result → next goal

Intervention
Observe → inspect evidence → edit / command / redirect → resume coordinated execution
```

Genesis creates the first working form. Evolution is the everyday center of development. Intervention preserves precise human control throughout both.

### Management by exception

The engineer owns intent, constraints, lasting decisions, external or irreversible actions, and final acceptance. Agents own execution inside approved boundaries. Navide owns session lifecycle, synchronization, visibility, recovery, and returning meaningful exceptions to the engineer.

The intended behavior is highly autonomous but not opaque: continuous execution, continuous visibility, immediate interruption, and evidence-backed accountability.

## System context

Navide is a desktop engineering environment built around external coding-agent CLIs and local engineering tools. It does not host the foundation models used by those CLIs and does not replace their authentication, billing, sandbox, or data policy.

```text
User and workspace
        │
        ▼
┌──────────────────────────────────────────────────────────┐
│ Navide desktop application                               │
│                                                          │
│ Electron main ── IPC ── Vue renderer ── WS/HTTP ── Python│
│                                                          │
└──────────────────────────────────────────────────────────┘
        │ PTY, files, Git, local logs, MCP, model requests
        ▼
External agent CLIs, local models, cloud providers, and Git hosts
```

## Process boundaries

### Electron main process

The Electron main process owns operating-system integration:

- Application and window lifecycle
- Preload bridge and renderer IPC
- Python backend process startup and health supervision
- Native file dialogs, menus, permissions, and dock behavior
- Separate editor and management windows
- In-app update state and release checks

The renderer must not receive unrestricted Node.js access. Native operations should cross the preload boundary through narrow, typed APIs.

### Vue renderer

The renderer owns interactive application state and workflow presentation:

- Workspace entry and recent-workspace UI
- Pane layouts, terminal rendering, and user input
- Pipeline state machine and stage activation
- Manager/worker protocol parsing and routing
- Settings, roles, pipelines, MCP, and analyzer controls
- Explorer, Monaco editor, Git, issues, review, AI terminal, history, and token views

Renderer composables communicate with the backend through correlated WebSocket requests and broadcast events. Terminal display state is distinct from the underlying PTY state.

### Python FastAPI backend

The backend owns long-running local services and persistence:

- PTY creation, input buffering, resize, output batching, and session registry
- Workspace project state and recent workspaces
- File, Git, issue, review, and editor services
- Agent CLI log readers, session attribution, activity events, and token usage
- Local analyzer and optional model-provider calls
- MCP lifecycle and Context7 document injection
- Claude Code hooks and backend event ingestion
- Run history, UI settings, roles, and pipeline definitions

The backend listens on loopback and is supervised by Electron. It is not intended to be exposed as a network service.

### Windows and workspaces

A window holds one or more workspaces and displays one of them at a time. The
distinction matters because the three processes answer different questions
about them:

- **Electron main** knows which window holds which workspaces, and is the
  authority on "is this folder already open?". A folder open in two windows
  would run two sets of PTY and Git operations against one checkout, so a
  second request to open one is redirected to the window that already has it.
- **The renderer** owns the order they are listed in and which one is on
  screen. Switching changes only the latter: the panes of the others keep
  running, keep their entries in the sidebar, and are simply not drawn.
- **The backend** is per workspace throughout — project state, run groups,
  history and pane records are all keyed by workspace path, and a pane records
  the workspace it was started in. Nothing there changed to support several per
  window.

Two consequences worth stating, because both have been implemented the wrong
way at least once:

- Anything acting on *one pane* must use that pane's workspace, not the one on
  screen. Anything acting on *the workspace* — rebuild-all, close-all, pane
  order — is scoped to the one on screen, since its control sits on that
  workspace's row.
- Leaving a workspace and switching away from it are different operations.
  Leaving returns it to a clean slate; switching must not disturb it at all.

A detached window is one run group's view of a single workspace and does
neither of these.

Agents see windows through the MCP `window_*` tools. A window is named by its
page-load id (the `window_id` it sends with `ui.invoke.ready`), which a reload
replaces on purpose, so a stale id answers `unknown-window` instead of reaching
the new page. `window_list` asks each main window to describe itself
(`ui.window.describe`, addressed to that window alone; a window that does not
answer in time is listed as `answered: false`). Each answered window also
carries `window_name`, the name the user gave it by double-clicking the
titlebar (`""` when unnamed). Names live in `ui_settings` under
`agentTeam.windowNames`, keyed by what survives a reload and a restart — the
workspace a main window shows, or a detached window's group id — never by
`window_id`. `window_focus` asks one window
to switch to a project it already holds (through `ui.workspace.switch`) and to
bring itself to the front; Electron main focuses the window that sent the IPC
and takes no window argument. Each window action is recorded with the calling
pane in `<app data>/logs/agent-window-actions.jsonl`, and the affected window
says which pane did it. `cli_list_targets` and `cli_whoami` carry each pane's
`window_id`.

`window_close` and `workspace_close` are for CLI panes only and never act on
the caller's own window or workspace (`_self_scope_refusal` in the backend and
`selfCloseRefusal` in the window, both from the credential). Neither ends a CLI
unless the user agrees: `window_close` lets go of each project the way the
sidebar's plain "Close workspace" does and then closes the window
(`window:closeSelf`, the sender's own window); `workspace_close` keeps the
panes by default, and with `keep_panes: false` the window asks the user every
time, naming the pane. A PTY outlives its window: the backend only drops the
window's ownership on disconnect, so the CLI keeps running and re-attaches when
the project is opened again. Until then its output is not read (a bare-line
report written meanwhile reaches nobody) and it is out of the messaging roster.

`window_move_pane` keeps the rule that a pane lives only in a window holding
its project. A single pane moves only into a detached window of its own (its
tab group, split off first when it shares one) or, from one, back into the main
window holding its project (the detached group merges back); any other target
is `pane-needs-workspace-move`. Mode `workspace` moves the project with every
pane of it: the source window lets go of it the way the plain "Close
workspace" does, then the destination adopts it (`ui.workspace.adopt`), or it
goes back to the source. The two window commands behind it
(`ui.pane.moveToWindow`, `ui.workspace.moveToWindow`) are refused on
`ui_invoke`, since half of a move alone is a close.

## Runtime workflow

### Evolution session

```text
User defines an engineering outcome and selects or accepts an agent and role
  → renderer builds spawn request
  → backend starts PTY with CLI command
  → renderer waits for CLI readiness
  → role and task are injected
  → log reader binds the provider session when available
  → output, activity, history, and token events update the UI
  → additional sessions can be coordinated in parallel
  → tests, corrections, and evidence converge on a result
```

The current manual-spawn and maintenance flows are early implementations of this Evolution loop.

### Genesis pipeline

```text
Task description
  → load the pipeline graph and derive its stages (one per longest-path layer over main, branch and error edges)
  → pre-spawn the first stage's panes; activating a stage warms the next one
  → hold at a gate until it is passed or rejected (a reject loops back)
  → skip the stage's slots none of whose inputs was taken (an unchosen branch, the error edge of a slot that did not fail)
  → activate current stage with prior-stage context
  → retry a slot whose try failed, on the same pane, as its retry policy allows
  → at a subpipeline node, suspend the run (run_stack), run the child pipeline in the same workspace, then resume with its output
  → run slots in parallel
  → collect questions, analyzer signals, and completion sentinels
  → manager routes work when configured
  → persist handoff and advance
  → produce a first working form and enter continuous Evolution
```

Completion is a workflow signal, not proof that generated code is correct. Git review and explicit verification remain quality gates.

## Persistence boundaries

### Private Project Intelligence Layer

`.agent-team/` is the local, per-user intelligence layer for a workspace. Today it contains project state such as pipeline progress, run history, and token summaries. Its future model may include structured tasks, decisions, handoffs, evidence, and session-coordination metadata.

It has a strict boundary:

- Private to the individual Navide user
- Stored inside the local workspace
- Excluded from Git
- Not a human-team synchronization mechanism
- Separate from repository-owned source and shared documentation
- Portable only through a future explicit export/import operation
- Subject to deletion, retention, and redaction controls

Files under this directory can include task descriptions and agent output; treat them as private project data.

### Repository-shared project truth

Source code, tests, configuration, and explicitly authored project documents remain the team-visible truth shared through Git. Information from private project intelligence becomes shared only through an intentional artifact such as a specification, decision record, test report, commit, issue, or pull request.

### Application-scoped

The application data directory contains registries and preferences such as roles, pipeline definitions, recent workspaces, analyzer settings, token attribution metadata, and optional AI provider credentials.

### Provider-owned

Supported coding CLIs, Git clients, model runtimes, and MCP servers retain their own configuration, sessions, credentials, logs, and caches. Navide reads selected provider-owned logs or databases for session attribution and usage reporting.

## Agent integration boundary

An agent integration is declared per vendor rather than threaded through the application. One spec file on each side — `backend/agent_team_backend/cli_vendors/<key>.py` and `src/renderer/src/platform/plugin-shell/agents/<key>.ts` — declares that CLI's credentials, usage interface, resume syntax, session paths, spawn environment, log reader and install entry, and one registration line on each side publishes it. Shared modules read the registry instead of branching on the agent key, and a vendor module may not import another vendor or any application module.

A capability the spec leaves undeclared is treated as unsupported for that vendor and degrades gracefully; it never falls back to another vendor's behavior. This keeps a partial integration honest — a CLI can ship with spawning and install detection while resume, log reading and credential switching stay visibly unavailable until they are verified against a real installation.

See [Adding a CLI vendor](../adding-a-cli-vendor.md) for the procedure, and the [CLI Integration Records](cli-extension-guide.md) for per-vendor integration records. Credential-vault behavior is the remaining surface that vendor files cannot fully declare.

## Session synchronization direction

Multi-session work must evolve beyond copying terminal output between panes. The shared local coordination model should let a session discover:

- Its assigned goal, scope, dependencies, and acceptance criteria
- Which other sessions exist and what they own
- Current progress, blockers, questions, and handoffs
- Files, modules, or repositories at risk of conflicting changes
- Project decisions and verified facts relevant to the task
- Tests and evidence required before completion

Sessions should publish structured progress back to the Project Intelligence Layer while preserving raw provider output for diagnosis. A manager may coordinate complex work, but it should not be the only place where shared state exists.

## Trust boundaries

- External agents can execute commands with the current user's permissions.
- YOLO mode can remove external CLI approval or sandbox gates.
- Cloud providers and MCP servers receive data according to the selected feature and configuration.
- Cross-agent handoffs can propagate sensitive text.
- A Navide plugin can read agent data of its own workspace through the
  read-only `agents` namespace (panes, lineage, message delivery records,
  session list) and, separately disclosed, message text through
  `agentMessages`. Neither reads session transcripts, account or quota data,
  other workspaces or other devices; the Host binds the workspace and the
  backend (`agents_host_api.py`) returns fixed field lists only.
- Webhook triggers take requests from outside. The listener is separate from
  the backend's own port, binds loopback only and is off by default; reaching
  it from elsewhere is a tunnel the user runs. A run it starts is Guard-tainted
  and its panes lose the permission bypass unless the trigger is explicitly
  unattended, including when a pane reopens one of the run's sessions under a
  new pane id. Claude Code is the only CLI a webhook run can use. See [Pipeline webhooks](pipeline-webhooks.md).
- An agent works the chat channels through the `channels_*` MCP tools
  ([External MCP Control](external-mcp-control.md#chat-channels)). It binds a
  chat directly only to a pane of its own workspace, and only the Telegram DM
  of a sender already let in; letting a person in, adding or removing a bot and
  every other bind are requests a main window decides
  (`channels/agent_requests.py`), accepted only from a main window's own WS
  session, which an agent does not have. No tool takes or returns a bot
  credential. Because pane identity is not a process boundary (below), "its
  own workspace" is the workspace of the pane the caller presents itself as.
- **The keys Navide keeps for accounts, chat bots and plugins are not synced
  or uploaded.** They are stored on this device: encrypted with Electron
  `safeStorage`, in the OS keychain, or in a 0600 file. The `mcp` sync scope
  sends server definitions with the environment variable and header values
  emptied. Credentials recognized in a URL or in arguments are emptied too. A
  server or prompt in which something that may be a key is left waits until the
  user confirms it in Settings (`sync_confirm.py`); not every kind is
  recognized, and what is not is encrypted on this device and then sent. Text sent to
  phones, names on the phone's settings pages and text sent to chat apps have
  the keys and passwords Navide recognizes masked only while both the Guard
  master switch and "Mask keys and passwords" are on; not every kind is
  recognized, and it recognizes fewer forms for chat apps than for phones.
  While either is off this text is sent as it is, apart from the credentials of
  the chat bots in use and the secrets in a setting's old and new values on the card for an
  agent's request to change it. In
  development, do not put a secret into a plan, report, chat message, commit,
  branch, PR, issue, CHANGELOG, test fixture, log or screenshot; tests build
  fake values at run time. A Navide plugin keeps its own keys through the
  `secrets` namespace: safeStorage ciphertext in
  `<userData>/plugin-secrets/<pluginId>.json` (0600), keyed by plugin id,
  never in plain text (without secure storage the call answers
  `SECRETS_UNAVAILABLE`). Checked against the code: the Navide Cloud sync
  scopes are `prompts`, `mcp`, `skills` and `memory` (`credentials` is
  local-only, `sync_engine.LOCAL_ONLY_SCOPES`); the settings export
  (`app._settings_bundle`) holds roles, pipelines, MCP servers, and
  analyzer and AI chat settings, with common forms of secrets redacted (not
  every kind is recognized); a share
  bundle (`settings_bundle.py`) holds prompts, MCP servers, skills and memory.
  None of the three reads `plugin-secrets/` or a plugin's Host-managed storage,
  both of which live in the Electron main process's data directory. Activity
  records a `secrets.*` call by its address only, and every agent tool answer
  is redacted against the package's own values.
- A remote container pane (experimental, off by default;
  `remote_devcontainer.py`, `remote_devcontainer_ws.py`) runs its CLI on
  another machine through the user's own `ssh` and `docker exec`. What leaves
  this machine is the pane's Navide MCP token and nothing else: it is written
  as the pane's first input line only after the remote side has turned tty
  echo off and asked for it, so it never appears on a local or remote command
  line; the spawn environment is reduced to what `ssh` needs, so no `SendEnv`
  rule can carry a local credential; agent and X11 forwarding are off. The
  remote pane skips every local-credential step at spawn (CODEX_HOME, account
  dir, credential launch, launch provenance). The pane is registered under
  its own agent key, `remote`, which is deliberately not a vendor in
  `cli_vendors/registry.py`: with no `account_switch` it belongs to no auth
  pool, so no account-switch or quota-failover scope can include it; the CLI
  run in the container is `metadata.remote.cli`. The manual failover report
  and the MCP account switch also refuse a pane whose term metadata carries
  `remote`.
  The `ssh -R` tunnel binds the remote host's loopback (or, for a bridge
  network, its Docker gateway, reachable by other accounts on that host and by other
  containers on that bridge, guarded only by the per-pane token). Each pane
  has its own ssh connection, so closing it unbinds the forward at once (a
  shared master would keep it for ControlPersist), and the remote shell stays
  the parent of `docker exec` so a hangup also ends the CLI inside the
  container, which a killed `docker exec` alone does not. A pane connects only to a host and
  container the user opened from the setup dialog, kept app-wide in
  `ui_settings` (`remoteDevcontainerTrusted`): the pane record lives in the
  workspace's `.agent-team/` database, which a cloned repository can carry, so
  a target read from it is a claim the backend refuses (`REMOTE_UNTRUSTED`)
  until the user opens that target themselves. Navide never runs `ssh-add`
  and never reads or writes `~/.ssh`.
- An SSH Remote pane (experimental, same switch; `remote_ssh.py`) is a
  terminal pane whose login shell runs on another host: `ssh -tt` to a
  target of host, user, port and a private key *path*. `remote_ssh.connect`
  runs one BatchMode `ssh` to the target and answers either the pane spec or
  `REMOTE_SSH_FAILED` with a plain-language reason (`unreachable`, `auth`,
  `host-key`, `other`); a success, or `force` after an `auth` / `host-key`
  refusal, adds the target to the app-level trusted list (`sshRemoteTrusted`).
  `terminal.create` with `remote = {kind: "ssh", ...}` opens a pane only on a
  trusted target, so a target named by a pane record alone runs no `ssh`. The
  spec also names a remote folder (`dir`, `~` by default) and what runs there
  (`cli`): `terminal` (agent key `terminal`, a login shell) or a CLI from
  `remote_ssh.CLI_COMMANDS` (agent key `remote`, the CLI's default command run
  under the user's own interactive login shell). Claude and Codex also get the
  Navide MCP endpoint through `ssh -R` and the pane's own MCP token, written to
  the PTY with echo off as for container panes; the other CLIs get no tunnel
  and no token. Nothing about local accounts goes to the host. The pane carries
  `ssh_remote` metadata, not the container panes' `remote`; either one marks a
  pane that account switching and quota failover leave alone. A CLI pane
  resumes only its own remote session: Claude is launched with a
  `--session-id` chosen by the renderer and resumed with `--resume <id>` when
  its transcript exists on the host; Codex's id is read on the host from the
  rollout file its process holds open (`/proc` or `lsof`) and reported back as
  an OSC sequence carrying a per-launch nonce, then resumed with
  `codex resume <id>`. A resume that cannot happen starts fresh and reports
  that (`remote_ssh.resume_missed`); never `--continue` or `resume --last`.
  With tmux on the host, a pane whose spec names a `tmuxSession` (chosen by
  the renderer when the pane opens with the dialog's tmux box ticked, off by
  default; kept on its record) runs in that session
  of Navide's own tmux server (`tmux -L navide`, started with `-f /dev/null`):
  a launch that finds the session attaches to it, so a reconnect, rebuild or
  restore returns to what kept running; otherwise the token is read as above
  into an unexported variable and handed, with the connection's terminal
  and the login PATH, to the new session through a fifo, never a command
  line, a file or the tmux server's environment (every tmux command runs
  under `env -u`). The tunnel port is new on every launch and a taken one
  fails the connection (`ExitOnForwardFailure=yes`); the pane's token is
  revoked when its ssh exits (`remote_ssh.revoke_exited`), even with the pane
  on screen, since a CLI left in tmux keeps calling that port while the
  connection is down. So a reattached CLI has no Navide tools. Without tmux the
  pane starts as before. Closing the pane sends `remote_ssh.end_session`, one
  BatchMode ssh call that kills the session.
  SSH panes are recorded (`manual_pane.spawn` with the spec, the id through
  `remote_ssh.set_session`) and restored like other panes, still only to a
  trusted target. The renderer reconnects on ssh's exit 255 with backoff,
  re-running the check each try. The key is passed to `ssh -i` by path and never opened by Navide;
  the argv always carries `ForwardAgent=no` and never `-A`; the spawn
  environment is the same reduced set as above. Recent and trusted targets
  live in `ui_settings` (`sshRemoteRecent`, `sshRemoteTrusted`), which no sync
  scope, settings bundle or workspace backup reads.
- Local API-key file permissions are defense in depth, not a secret vault.
- Git history and run artifacts can preserve data after a working file is deleted.
- A pane's identity on the Navide MCP endpoint (`/plan-mcp?pane=<id>`) is
  checked against a token minted for that one pane at spawn and revoked when
  the pane closes; panes no longer share a token. This is not a boundary
  between processes of the same user: the token sits in the pane's spawn
  environment, its 0600 file under `plan-mcp-panes/` in the app data
  directory, or its per-pane home, and any process running as the user —
  another pane's agent included — can read those and present itself as that
  pane. Binding a caller to the pane's own process is a planned follow-up.

See [Privacy and Data Flows](privacy.md) and [SECURITY.md](../../SECURITY.md).

## Git v2 process boundary and recovery

The production Git v2 package runs in an isolated plugin renderer. Its Git and
Issue requests cross a narrow Host-owned bridge to Electron main and then the
local backend; the package never receives a generic backend route, a terminal
surface, or a Git credential.

Git account credentials are bound by the Host to one canonical HTTPS hostname.
The Host sends a credential only for that destination, and the backend asks
again which HTTPS host Git is prompting for before it answers. Picker-selected
paths use short-lived, per-instance, one-time Host grants. A clone grant permits
only one safe direct child of the chosen directory; a successful clone creates
the separate grant required to open its exact result as a workspace.

Git events are routed by Host-owned workspace and instance identity, so one
view cannot refresh another workspace. Plugin Storage owns Git preferences and
the selected repository value; older project/local values are read-only runtime
seeds and never replace a newer storage value.

Git uses the same installed Manifest, catalog, exact-version grant, instance,
and capability runtime as third-party packages. Until Marketplace acquisition
is available, the App ships a factory `navide.git` package and activates it on a
fresh profile. A verified Marketplace version takes precedence. Removing the
factory package records a durable opt-out; restart does not reinstall it, and
the Navide Plugins view is the only place that restores it.

The Host has no Git interface of its own. When the selected v2 package fails to
load, mount, or report ready, Electron main records the reason and sends
`plugins:activationFailed`; the main window's Git tab then shows that reason
with Reinstall built-in Git (the same factory restore as Settings → Navide
Plugins), and opening the tab again retries the package a bounded number of
times. Trust, signature, revocation, grant, and capability denials fail closed
without that notice. An installed `navide.git` directory that fails validation
also remains a visible hard failure instead of being hidden by the factory
copy. The failure path does not mutate Plugin Storage snapshots or legacy
seeds.

## Plugin backends and core sources

A first-party Python backend does not import `agent_team_backend`. It imports
`navide_plugin_sdk` (`backend/navide_plugin_sdk/`), whose names are versioned
with the plugin API; `backend/tests/test_plugin_sdk_surface.py` pins them. The
sources behind those names are bundled into the backend at build time, so a
Host update does not reach a published package, and a rename inside core needs
only the SDK module updated. The SDK is not published for third-party authors
yet, because it still needs the core sources at build time.

## Architectural direction

Long-term architecture work must turn the current control plane and engineering surfaces into a complete AI-native engineering environment. It should not copy traditional IDE interfaces uncritically, but it must eventually cover the full professional workflow. The primary seams are:

1. A declarative agent-adapter contract
2. A durable orchestration event and artifact model
3. Policy-controlled tool execution and workspace isolation
4. Dependency-graph scheduling beyond layer-synchronized stages (pipelines already run as a graph with gates, reject loops, pinned nodes, restart-from, and branch and error edges whose untaken paths are skipped; the remaining gap is starting a node as soon as its inputs settle instead of with its whole layer)
5. Connectors that turn external work items into reviewable delivery runs
6. Integrated navigation, editing, execution, debugging, testing, review, versioning, and delivery
