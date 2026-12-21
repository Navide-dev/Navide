# Privacy and Data Flows

English | [繁體中文](../zh-TW/privacy.md) | [日本語](../ja-JP/privacy.md) | [Documentation](README.md)

Navide is **local-first**, not universally offline. Its Electron application, Python backend, terminal sessions, private project intelligence, workspace state, and orchestration logic run on your machine. Data can leave the machine when you enable or use an external service.

## Data kept locally by Navide

Depending on enabled features, Navide stores:

- Private per-user project intelligence and run artifacts under `<workspace>/.agent-team/`
- Roles, pipelines, recent workspaces, UI settings, analyzer settings, and AI provider settings in the application data directory
- Host-managed plugin storage partitions in the application data directory;
  these are keyed by authenticated plugin/package and, for workspace scope, by
  authenticated workspace, and are not sent to Navide or plugin registries
- Token-attribution and deduplication metadata derived from local CLI logs
- An activity log of what third-party Navide plugins asked the Host for, in the
  local `navide.db` (`plugin_activity`): the plugin, the `namespace.method`, the
  time, the workspace, whether it was allowed, refused or failed, a
  workspace-relative file path (a path outside the workspace is only
  `<outside-workspace>`; file contents are never stored) and, for shell calls,
  the executable and subcommand only. Detail rows are kept 7 days, then only
  per-day counts for 90 days. The bundled Plans, Git and Mini-IDE are not
  logged. It never leaves this machine
- Previews of chat messages kept for an offline pane, in the local `navide.db`
  (`channels.wake_kept`, then `channels.wake_lost` across a restart): the first
  40 characters of each message a bound chat sent while its pane was not
  online, so the chat can be told which ones were not sent. They are stored as
  typed, without masking, so a secret at the start of a message is stored too.
  They are deleted once the message is sent in or the chat has been told, when
  the chat is unbound, or when its bot is removed; while that bot stays
  disabled they wait for it. They never leave this machine
- Optional AI provider API keys in a local settings file protected with restrictive file permissions (`0600` on supported systems)
- API key accounts for Claude Code and Codex: the keys, and a local record of each account's name, the key's last four characters, the monthly budget note and the automatic-switch choice. See [Credentials](#credentials) for where each key is kept
- Action buttons in `workbench.json` in the app's data folder, and which version of a repository's `.navide/workbench.json` you accepted. Neither is written to the repository

By default Navide collects nothing about how you use it, and it does not require a Navide account. Anonymous usage statistics and crash reports are sent only if you turn them on; see [Anonymous usage statistics and crash reports](#anonymous-usage-statistics-and-crash-reports).

Uninstalling a Navide plugin removes its local storage after the cleanup step
succeeds; a later reinstall does not restore it. The bundled Git plugin's
preferences use the same authenticated package and workspace storage
partitions, and an upgrade can clone the prior active snapshot into the new
candidate while retaining the old snapshot for rollback.

## Private project intelligence

`.agent-team/` belongs to the individual user of that local workspace. It is excluded from Git and is not intended to synchronize state between human team members. It can contain private prompts, task context, session identifiers, agent output, run events, handoffs, token summaries, and future coordination metadata.

Do not remove `.agent-team/` from `.gitignore` or publish it as a substitute for intentionally authored project documentation. If an artifact must be shared, review and export only the specific specification, decision, report, patch, or evidence required.

A future portability feature should use explicit local export/import with redaction and selection controls. Navide must not silently turn private project intelligence into cloud or repository state.

## Where the app connects and how to turn it off

| Connection | Destination | When | How to turn it off |
|---|---|---|---|
| Update checks | dl.navide.dev, then GitHub when it cannot be reached | On by default | **Check for updates automatically**, in Settings › System › Updates or Settings › System › Privacy & network |
| Navide Marketplace trust refresh | server.navide.dev/registry, or the self-hosted Registry you approved | At start-up and every 15 minutes while a Navide plugin from the Navide Marketplace is installed; on by default | **Navide Marketplace trust refresh** in Settings › System › Privacy & network. When it is off, installing or updating a Navide plugin still checks its trust once, live |
| Navide Cloud connection | The Navide Cloud server you sign in to | Only after you sign in; sends the app version, device name and device ID | Sign out; the connection stops |
| Actions you start yourself | Navide Marketplace search, share links, Skills install | Only when you press them | Not needed |
| Anonymous usage statistics and crash reports | server.navide.dev/telemetry/v1 | Off by default; only after you agree | **Anonymous usage statistics** and **Crash reports** in Settings › System › Privacy & network |

## Anonymous usage statistics and crash reports

By default Navide collects nothing. First launch does not ask: both switches, under **Share with Navide (off by default)** in Settings › System › Privacy & network, stay off until you turn them on.

- **Anonymous usage statistics**, once a week: bucketed counts of feature use, how many calls each kind of CLI made, how many panes you used, and error counts in four groups; plus the app version, update channel, operating system and architecture.
- **Crash reports**, on the next launch after a crash: the crash kind, reason, exit code, a fixed error code, the app version, operating system, architecture and a count.

Never sent: any content, prompts or replies, file contents, paths, repository, workspace or pane names, Navide plugin names, accounts, email, host name, device identifiers, keys or tokens, error message text, stacks or minidumps.

Each report includes a random install ID, unrelated to your account or device, so that what was sent can be deleted. It is replaced after a delete.

Before you turn either switch on, Navide shows the exact content it will send, byte for byte, and turns it on only when you choose **Agree and Turn On**. **Preview Content** shows it again at any time. **Delete Sent Data** deletes what was sent from the server's live data immediately, from inside the app; turning a switch off asks whether to delete it too.

Reports go only to `https://server.navide.dev/telemetry/v1`, over HTTPS, without passing through a CDN, and are stored in Tokyo, Japan. The server's load balancer keeps no access logs. The server keeps usage statistics for 12 months and crash reports for 90 days, then deletes them.
<!-- TODO(q27): IP retention pending infra/log review -->
Automatic backups are kept for 7 days, and database snapshots taken before a deployment are deleted automatically after 30 days. After you delete your data, all copies are removed within 30 days.

The Navide mobile app sends no statistics.

## Features that may communicate externally

| Feature | Possible recipient | Data involved |
|---|---|---|
| Coding-agent CLI | The CLI vendor or configured model provider | Prompts, selected context, tool results, and provider-defined telemetry |
| API key accounts | The vendor that issued the key (Anthropic or OpenAI) | The key, sent by the CLI with its calls and by **Test key**. See [Credentials](#credentials) |
| Cloud AI (inline editing and code review) | Anthropic, OpenAI, Google, Groq, DeepSeek, Mistral, xAI, or a custom endpoint | Selected code, prompts, and model parameters |
| Context7 injection | Context7 and its MCP distribution/runtime dependencies | Detected library names and documentation queries |
| Web search | Search provider | Search query text |
| Git operations and Issue detection | Configured Git host, through local `git`, `gh`, or `glab` CLIs | Repository and Issue data, plus credentials handled by the CLI or Host account flow |
| Update checks | dl.navide.dev, then GitHub Releases when the mirror cannot be reached | Application version and normal network metadata. On by default; see [Where the app connects](#where-the-app-connects-and-how-to-turn-it-off) |
| Navide Cloud sign-in | The Navide Cloud server you sign in to | This machine's host name, used as its device name |
| Plugin Registry trust refresh | The selected Official Registry or an explicitly approved self-hosted Registry | The namespace/name of an installed marketplace plugin; no plugin source or archive is sent by the refresh. On by default; can be turned off in Settings › System › Privacy & network |
| Anonymous usage statistics and crash reports | server.navide.dev/telemetry/v1 | Off by default; see [Anonymous usage statistics and crash reports](#anonymous-usage-statistics-and-crash-reports) |
| Skills package retrieval | GitHub API and codeload | Requested repository/ref and normal network metadata; downloads a public archive without uploading local skill contents |
| CLI risk DNS lookups | Operating system resolver and its configured upstream service | Declared expected hostnames and configured allowed hostnames |
| MCP servers | The configured MCP server and any service it uses | Depends entirely on that server's tools and configuration |
| Chat channels | The chat platform a pane is bound to (Telegram, Slack, Discord, ...) and everyone in that chat | Replies to messages sent from the chat; above the "Chat replies only" mirror level also local prompts, turn results, delegation text and child panes. Redaction only masks the channel's own bot credentials — API keys or other secrets in prompts or results are sent as is |

Read each provider's policy before sending private code or regulated data.

### Cross-device messaging

When you sign in to a Navide account and address a pane on another device, the
message body is sealed for that device's public key before it leaves. Navide’s
relay stores and forwards it without being able to read it — it holds no
corresponding private key.

What the relay *does* see is the metadata around the message: the sending and
receiving device ids, the workspace label and pane name on both ends, delivery
state, and timestamps. It also holds the session directory, which is how devices
find each other at all.

The absolute filesystem path of a workspace is **not** published. It used to be:
the session directory carried `workspacePath` verbatim, which in practice meant
the whole local path including your account name. Devices now publish a salted
digest instead. The salt is generated per install, kept in the local credential
vault, and never leaves the machine — so the digest is stable enough to group
panes from one workspace and cannot be turned back into a path by the relay or
by another device. An unsalted digest would not be enough here, because a path
is short and highly structured and would fall to a dictionary.

The workspace *label* (the folder's basename) and the pane name do remain
readable. They are the two halves of the `<device>/<workspace>/<pane>` address a
remote agent has to type, so hiding them would remove cross-device addressing by
name rather than protecting it. Reducing them further needs a user-chosen alias.

The production Git package invokes `git`, `gh`, and `glab` locally through a
Host-owned argv allowlist. Navide does not proxy those services or upload the
repository to Navide. GitHub or GitLab may still receive data when the local
CLI performs a remote operation or Issue query, according to the configured
remote, CLI login, and provider policy. Git account credentials remain in the
Host's protected local account store or the CLI's own credential flow; they are
not written into plugin-renderer storage. The isolated v2 Git renderer receives
only non-secret account metadata and workspace binding state. For a remote Git
operation, the Host injects the bound credential immediately before the backend
call. When no Host account is bound to the workspace, v2 can still use an
interactive credential flow owned by the Host: the Host creates an opaque,
instance-bound owner for that operation, forwards Git's prompts to the exact
originating Git view, and validates request ownership before accepting a
response. The entered secret is held only for that exchange and is never
persisted in plugin storage. A credential response from another view or for a
different workspace is rejected.

While an installed marketplace plugin is present, Navide sends that plugin's
namespace/name to its selected Registry when the app starts and every 15
minutes. The request retrieves signed trust metadata so Navide can detect
revoked publishers or packages and quarantine an installed plugin. The
destination is the App-pinned Official Registry when the Official URL is used,
or the exact self-hosted URL and root that the user explicitly approved. This
refresh does not upload plugin source, package archives, or workspace files.

Navide retains the latest signed trust snapshot locally with the plugin
installation so restart checks can continue; the Registry controls retention
of its own request logs. Turning off **Navide Marketplace trust refresh** in
Settings › System › Privacy & network, or removing the installed marketplace
plugins, stops this flow; installing or updating a Navide plugin still checks its
trust once, live. Other external-service flows are governed by their own
settings and configuration.

## CLI risk observation data

For vendors with declarations, the backend samples numeric endpoints of established TCP sockets attributed to active pane process trees and inventories declared local data roots. Format checks read at most 64 KiB from each candidate file locally. This feature does not intercept packets, decrypt TLS or upload file contents. Read buffers are used for format recognition; file contents and tokens are not stored in the risk records.

The local `navide.db` retains baseline and file-membership metadata, paths, sizes/classes, presence and absence observation times, network endpoint findings and counts, availability, and Ignore/Allow decisions. An allowed exact IP is also retained in that vendor's UI settings. Metadata can reveal local paths and contacted IPs even though it contains no copied file contents.

Building the expected-address snapshot performs forward DNS lookups for declared expected hostnames and any configured allowed hostnames through the operating system resolver. That resolver, and its configured upstream service, can receive those names. Numeric IP allowances need no hostname lookup. The feature does not infer destination names with reverse DNS; an address match or mismatch cannot establish traffic contents or intent.

## Credentials

Agent CLI credentials remain in each CLI's own configuration, except API key accounts, described below. If you enter cloud AI keys in Navide, Navide stores them locally so AI features (inline editing, code review) can use them. Settings export redacts API keys and tokens.

**API key accounts** (Claude Code and Codex). A key is stored only on this computer:

| Key | Where it is stored |
|---|---|
| Claude Code on macOS | An item in your login Keychain |
| Claude Code on Linux | An owner-only file in Navide's data folder, not encrypted and not in a keychain |
| Claude Code on Windows | Not available in this version |
| Codex on macOS and Linux | An owner-only `auth.json` in the account's folder under Navide's data folder, not encrypted and not in a keychain |
| Codex on Windows | The same file, encrypted with DPAPI for your Windows account |
| Codex, while the account is active | Also in Codex's own `auth.json`, owner-only and not encrypted, which is where Codex reads it |

Navide's local account record holds the name, the key's last four characters, the monthly budget note and the automatic-switch choice, never the key.

A key is sent to one place, the vendor that issued it:

- The CLI sends it with each call it makes, to the address the CLI is configured to use. By default that is Anthropic for Claude Code and OpenAI for Codex. The folder of a Claude API key account gets a copy of your Claude `settings.json`, so a different endpoint set there applies to the key too.
- **Test key** sends one request to `api.anthropic.com` or `api.openai.com`, which lists models, to see whether the vendor accepts the key. It runs only when you press the button.

It does not go through Navide Cloud, and it is not in Cloud sync, a settings export, a share bundle or a Navide message: no MCP tool returns it, and `cli_accounts_list` says only which accounts are API key accounts.

**Programs in a pane can obtain the key.** A Claude pane reaches its key through a small helper, `navide-api-key-helper`, in the account's folder. The helper holds no key, but when run it prints the key, so a program or agent running in that pane can run it too. Codex's `auth.json` can be read by anything running as you. Do not count on a key being hidden from what runs in a pane. Deleting an account removes its key from this computer; the key stays valid until you revoke it in the vendor's console.

**Portable CLI credentials** (a pasted value such as the token `claude setup-token` prints) were removed in Navide 0.2.32. On a device that used them, the first start of 0.2.32 erased the encrypted values, the key that encrypted them and any copies older versions pulled from Cloud sync; a device that never used them is not touched.

Account credentials and keys never leave your machine: Settings → Sync has no Credentials & Keys section, a Credentials & Keys switch an older build left on is treated as off, and Navide Cloud refuses credential records from any version. MCP settings, if you turn their sync on, sync only which servers are installed (name, transport, command, arguments, URL, on/off and the names of their environment variables and headers); the values of environment variables and headers never leave your machine, and neither does a credential inside a URL or an argument (a `user:password@` part, an `api_key=` query value, a token such as `ghp_…`, or the value after `--token`): it is sent empty, and each machine fills in its own. What does sync is encrypted on your machine before it is uploaded, and the server has no key to decrypt it.

Local file permissions reduce accidental access by other users on the same machine but do not protect against malware, a compromised user account, unrestricted agents, backups, or processes with equivalent permissions.

## Agent permissions

Agents run with the current user's operating-system permissions unless the external CLI provides and enables its own sandbox. Navide does not currently provide a complete workspace sandbox.

YOLO mode may bypass CLI confirmation or sandbox protections. Use it only in trusted, version-controlled workspaces and review commands and diffs afterward.

## Local ports and files opened for agent CLIs

Some CLIs accept an inter-CLI message through a channel other than their terminal input. Navide gives those panes what that channel needs at launch, all of it on this machine: a loopback-only HTTP port the CLI itself serves (`opencode`, `kilo`), or a per-pane file in the Navide application data directory that the CLI watches. Nothing here leaves the machine.

An `opencode` pane's port carries no password, because that CLI's own interface cannot authenticate against its own server. Any process running as you can therefore drive that pane. A `kilo` pane's port is protected by a per-pane secret passed in its environment.

A `qwen` pane's file holds the text of each message sent to it in the clear. It is removed when the pane closes, and any file an interrupted backend left behind is removed the next time Navide starts.

A `claude` pane's channel is a hook in that CLI's own settings file instead. It carries a secret Navide keeps in one owner-only file in its application data directory, which marks the hook as one this machine installed; it is not readable by other users and never leaves the machine.

Every one of these is per CLI and can be switched off in Settings → CLI Agents → Push channels, after which messages to those panes are typed into the terminal as before. See [Inter-CLI messaging](inter-cli-messaging.md) for the full trade-off.

## Context handoffs

Cross-agent handoffs can include task context and prior-stage output. Automatic secret scrubbing is not yet a complete security boundary. Do not place credentials in prompts, generated plans, logs, or files that may be handed to another agent.

## Removing local data

Private project intelligence can be removed from the workspace's `.agent-team/` directory after active sessions are stopped. Deleting it can remove resumability, run history, attribution, and accumulated context without deleting the source repository. Application-wide settings and histories live in the Navide application data directory. Back up any configuration you intend to preserve before deletion.

For vulnerability reporting, see the [Security Policy](../../SECURITY.md).

## Token Monitor local records

Token Monitor reads local Claude transcripts to summarize turn timestamps, session identifiers, models, and token counts. Its in-memory cache contains these summaries rather than prompt or response text. Local transcript records are not assigned to the current account because their account ownership cannot be verified.

Successful observations from the existing Claude quota polling service are saved in the application data directory as `claude-quota-history.sqlite3`. Records contain an account-slot identifier, observation time, plan type, quota percentages, and reset-window metadata; they contain no credentials or conversation text. Recording prunes observations older than 180 days and limits the database to 50,000 samples. This history is local to this installation and is not uploaded by Token Monitor. Opening or refreshing the monitor adds no external API or CLI requests; the existing usage service retains its own polling behavior.

### Skills installation through MCP

Preparing a public GitHub skill sends its repository and ref, plus normal connection metadata, to `api.github.com`, then downloads the resolved commit archive from `codeload.github.com`. Sources accept `owner/repo` or an HTTPS `github.com/owner/repo` URL; private repositories, arbitrary download URLs and redirects are rejected. Navide adds no GitHub authorization credentials and uploads no local skill contents during retrieval. System proxy settings may still apply. Preparing a local package only reads the selected local skill directory and makes no GitHub request.

Prepared bytes stay in backend memory and become unusable after 15 minutes or backend restart. At most eight packages may be active, with up to eight lightweight completed retry receipts held separately in memory. Installation uses the reviewed snapshot without rereading its source, writes to the existing shared Skills root, and never executes scripts or plugin hooks. A retained receipt lets a retry return the original result without another write; it expires at the original preview deadline or may be evicted earlier. Retry after expiry or eviction returns missing/expired without reinstalling. Inspection and preparation return skill text, file information and source paths to the requesting coding agent; its configured model provider may receive those results under the CLI's own data policy. Avoid secrets in skill packages.

Skills sync, when enabled, can carry eligible installed content and delivery settings to paired devices through the existing flow. The selected package uses the same limits as Skills content export: 64 files, 256 KiB per file and 512 KiB total. These limits do not guarantee that synchronization completed. Backend-generated source, digest and timestamp records are stored in a local Navide marker, survive local edits and restart, and are excluded from export and Skills sync.

### Navide Marketplace queries through MCP

`marketplace_search` and `marketplace_detail` make the Navide app send the same request the Navide Marketplace page sends to the configured Registry: the search text, category and page, or the package name. `plugins_list_installed` sends nothing out; it reads the local inventory. All three return their answer (public listing data, and the ids, versions and states of the installed Navide plugins) to the requesting coding agent, and its configured model provider may receive it under the CLI's own data policy.

### Navide Marketplace requests through MCP

`marketplace_request_install`, `_update` and `_rollback` make the Navide app look the package up the same way `marketplace_detail` does, and all request tools read the local inventory. The request, with the requesting pane's name and workspace and the agent's reason, stays in backend memory until it is decided or expires, and is shown to the user in a Navide window. `plugins_disable` and `plugins_enable` send nothing out. Every request, decision, disable and enable is recorded locally in navide.db (`plugin_agent_actions`: the plugin, the action, the caller's kind, pane id, pane name and workspace, the outcome) and kept 30 days, then the newest 10,000 rows.
