# Privacy and Data Flows

English | [繁體中文](../zh-TW/privacy.md) | [日本語](../ja-JP/privacy.md) | [Documentation](README.md)

Correction, [2026-12-30]: This page used to say that settings export redacts API keys and tokens. Only common forms are redacted, and not every kind is recognized. If you have shared an exported file, please check it for keys or tokens.

Navide is **local-first**, not universally offline. Its Electron application, Python backend, terminal sessions, private project intelligence, workspace state, and orchestration logic run on your machine. Data can leave the machine when you enable or use an external service.

## Data kept locally by Navide

Depending on enabled features, Navide stores:

- Private per-user project intelligence and run artifacts under `<workspace>/.agent-team/`
- Roles, pipelines, recent workspaces, UI settings, and analyzer settings in the application data directory
- Host-managed plugin storage partitions in the application data directory;
  these are keyed by authenticated plugin/package and, for workspace scope, by
  authenticated workspace, and are not sent to Navide or plugin registries
- Token-attribution and deduplication metadata derived from local CLI logs
- An activity log of what third-party Navide plugins asked the Host for, in the
  local `navide.db` (`plugin_activity`): the plugin, the `namespace.method`, the
  time, the workspace, whether it was allowed, refused or failed, a
  workspace-relative file path (a path outside the workspace is only
  `<outside-workspace>`; file contents are not stored) and, for shell calls,
  the executable and subcommand only. Detail rows are kept 7 days, then only
  per-day counts for 90 days. The bundled Plans, Git and Mini-IDE are not
  logged. It is not sent off this machine
- Previews of chat messages kept for an offline pane, in the local `navide.db`
  (`channels.wake_kept`, then `channels.wake_lost` across a restart): the first
  40 characters of each message a bound chat sent while its pane was not
  online, so the chat can be told which ones were not sent. They are stored as
  typed, without masking, so a secret at the start of a message is stored too.
  They are deleted once the message is sent in or the chat has been told, when
  the chat is unbound, or when its bot is removed; while that bot stays
  disabled they wait for it. When the chat is told, the previews are sent back
  to that chat
- If you entered cloud AI API keys in Navide 0.1.70 or earlier, those keys may still be on this computer. The app no longer uses them, and it has no button to delete them. Revoke keys you no longer need in the provider's console
- API key accounts: the keys, and a local record of each account's name, the key's last four characters, the monthly budget note and the automatic-switch choice. See [Credentials](#credentials) for where each key is kept
- Action buttons in `workbench.json` in the app's data folder, and which version of a repository's `.navide/workbench.json` you accepted. Neither is written to the repository

By default Navide collects nothing about how you use it, and it does not require a Navide account. Anonymous usage statistics and crash reports are sent only once they are turned on; see [Anonymous usage statistics and crash reports](#anonymous-usage-statistics-and-crash-reports).

Removing a Navide plugin deletes the data it stored on this computer. You can choose to keep
the data and keys of its backend and use them again after a reinstall. Bundled plugins can only
be disabled, and their data is kept. An upgrade keeps the previous version's data for rollback.

## Private project intelligence

`.agent-team/` belongs to the individual user of that local workspace. It is excluded from Git and is not intended to synchronize state between human team members. It can contain private prompts, task context, session identifiers, agent output, run events, handoffs, token summaries, and future coordination metadata.

Do not remove `.agent-team/` from `.gitignore` or publish it as a substitute for intentionally authored project documentation. If an artifact must be shared, review and export only the specific specification, decision, report, patch, or evidence required.

A future portability feature should use explicit local export/import with redaction and selection controls. Navide must not silently turn private project intelligence into cloud or repository state.

## Where the app connects and how to turn it off

| Connection | Destination | When | How to turn it off |
|---|---|---|---|
| Update checks | dl.navide.dev, then GitHub when it cannot be reached | On by default | **Check for updates automatically**, in Settings › System › Updates or Settings › System › Privacy & network |
| Navide Marketplace trust refresh | server.navide.dev/registry, or the self-hosted Registry you approved | At start-up and every 15 minutes, even when no marketplace plugin is installed; on by default | **Navide Marketplace trust refresh** in Settings › System › Privacy & network. When it is off, installing or updating a Navide plugin still checks its trust once, live, and opening Settings still connects |
| Navide Cloud connection | The Navide Cloud server you sign in to | Only when you register or sign in, and while you are signed in. Registration and sign-in send your email address and password, and registration also sends your display name. Connecting sends the app version, device name and device ID, and the names, states and other details of your open panes; the server can also see your IP address. See [Cross-device messaging](#cross-device-messaging) | Sign out; the connection stops |
| Marketplace developer account sync | server.navide.dev/registry, or the self-hosted Registry you approved | Only while you are signed in to Navide Cloud. Navide checks after the app opens and every 5 minutes, connects only when its token is missing or about to expire, and sends data that proves which account it is | Sign out of Navide Cloud. The **Navide Marketplace trust refresh** switch does not affect this |
| The `context7` MCP server | The npm package registry, and the services Context7 uses | On by default. At start-up, and again when MCP settings change, Navide runs `npx -y @upstash/context7-mcp`; when the package is not on this computer, it is downloaded and then run. It does not start on a computer without Node.js | Settings › Agent Assets › MCP: open `context7` and switch off **Enabled** |
| Actions you start yourself | Navide Marketplace search, share links, Skills install | Only when you press them | Not needed |
| Anonymous usage statistics and crash reports | server.navide.dev/telemetry/v1 | Off by default; only once turned on | **Anonymous usage statistics** and **Crash reports** in Settings › System › Privacy & network |

## Anonymous usage statistics and crash reports

Usage statistics and crash reports are off by default. Our servers have not started receiving them yet. From 0.2.60, the app does not send them until our servers start receiving them, and what was recorded before then is not sent later. 0.2.59 tries to send them once you turn the switch on, but the server does not receive them or keep their content. What has not been sent stays on your computer, and 0.2.59 will try to send it again later.

First launch does not ask: both switches, under **Share with Navide (off by default)** in Settings › System › Privacy & network, are off by default. When Guard is off, agents and outside programs you have allowed to connect can also turn them on directly, and Navide notifies you afterwards.

- **Anonymous usage statistics**, once a week: bucketed counts of feature use, how many calls each kind of CLI made, how many panes you used, and error counts in four groups; plus the app version, update channel, operating system and architecture.
- **Crash reports**, on the next launch after a crash: the crash kind, reason, exit code, a fixed error code, the app version, operating system, architecture and a count.

Not sent: any content, prompts or replies, file contents, paths, repository, workspace or pane names, Navide plugin names, accounts, email, host name, device identifiers, keys or tokens, error message text, stacks or minidumps.

An install ID is sent with the data and is used to tell which data to delete.

Before you turn on usage statistics in Settings, Navide shows the exact content it will send, byte for byte; before you turn on crash reports, it shows an example. In Settings, either is turned on only when you choose **Agree and Turn On**. When an agent or an outside program turns it on, the content is not shown first. **Preview Content** shows it again at any time, or an example when no crash report is waiting. Our servers are not receiving this data yet, so they do not have it. If you choose **Delete Too** when you turn off usage statistics or crash reports in the app, the statistics and crash reports on this computer that have not been sent yet are deleted too. If usage statistics are still on, new ones will be generated later.

Reports go only to `https://server.navide.dev/telemetry/v1`, over HTTPS, without passing through a CDN. The server's load balancer keeps no access logs.
<!-- TODO(q27): IP retention pending infra/log review -->

The Navide mobile app sends no statistics.

## Features that may communicate externally

| Feature | Possible recipient | Data involved |
|---|---|---|
| Coding-agent CLI | The CLI vendor or configured model provider | Prompts, selected context, tool results, and provider-defined telemetry |
| API key accounts | The service the CLI is configured to use, by default the vendor that issued the key | The key, sent by the CLI with its calls. For Claude Code and Codex, **Test key** also sends it to Anthropic or OpenAI. See [Credentials](#credentials) |
| AI rewrite in the editor, and AI Review | The service Claude Code is configured to use, by default Anthropic; sent by Claude Code on this computer | The selected code and your instruction; for AI Review, the code diff |
| Context7 injection | Context7 and its MCP distribution/runtime dependencies | Detected library names and documentation queries |
| Web search | Search provider | Search query text |
| Git operations and Issue detection | Configured Git host, through local `git`, `gh`, or `glab` CLIs | Repository and Issue data, plus credentials handled by the CLI or Host account flow |
| Update checks | dl.navide.dev, then GitHub Releases when the mirror cannot be reached | Application version and normal network metadata. On by default; see [Where the app connects](#where-the-app-connects-and-how-to-turn-it-off) |
| Navide Cloud sign-in | The Navide Cloud server you sign in to | Your email address, password, display name and IP address, this machine's host name (used as its device name), and the names, states and other details of your open panes; see [Cross-device messaging](#cross-device-messaging) |
| Plugin Registry trust refresh | The selected Official Registry or an explicitly approved self-hosted Registry | The namespace/name of an installed marketplace plugin; no plugin source or archive is sent by the refresh. On by default; can be turned off in Settings › System › Privacy & network |
| Anonymous usage statistics and crash reports | server.navide.dev/telemetry/v1 | Off by default; see [Anonymous usage statistics and crash reports](#anonymous-usage-statistics-and-crash-reports) |
| Skills package retrieval | GitHub API and codeload | Requested repository/ref and normal network metadata; downloads a public archive without uploading local skill contents |
| CLI risk DNS lookups | Operating system resolver and its configured upstream service | Declared expected hostnames and configured allowed hostnames |
| MCP servers | The configured MCP server and any service it uses | Depends entirely on that server's tools and configuration |
| Chat channels | The chat platform a pane is bound to (Telegram, Slack, Discord, ...) and everyone in that chat | Replies to messages sent from the chat; above the "Chat replies only" mirror level also local prompts, turn results, delegation text and child panes. While the Guard master switch and **Mask keys and passwords** are both on, the keys of common services and the user name and password inside a web address are masked; not every kind of key or password is recognized, so do not rely on this alone. While either is off, this content is sent as is. The credentials of chat bots in use are still masked. The contents of files a pane sends to a chat are not masked |
| Navide mobile app | The Navide Cloud server and the phone you paired | The content of confirmation cards, permission prompts and replies, and the computer's settings; the keys and passwords Navide recognizes are masked first only while the Guard master switch and **Mask keys and passwords** are both on, and not every kind is recognized. What is sent to the phone passes through our server. Permission prompts, questions, pane replies, confirmation cards and settings are not sent when they cannot be encrypted, and the computer does not accept messages or answers from the phone that are not encrypted. Pane names, status and similar data are not encrypted, and the server can read them. This applies from 0.2.60; while the computer is still on 0.2.59, confirmation cards and settings are not encrypted and the server can read them, and in some cases it can also read permission prompts, questions and pane replies |

AI completion in the editor (sent only when you trigger it), generating commit messages (when you press ✦, or automatically while Auto Commit is on), and the pipeline Analyzer connect to Ollama on this computer by default. If you change the address to another machine, the contents of the open file, the code diff, and the pane's output are sent to that machine.

Read each provider's policy before sending private code or regulated data.

### Cross-device messaging

When you are signed in and send a message to a pane on another computer, the
content of the message is encrypted before it leaves your machine. When your
computer does not yet have the other computer's encryption key (for example,
when the other computer runs an older version), it is not encrypted and the
server can read it. When your computer is not yet
paired with the other computer, Navide encrypts with the key the server
provides; once you pair and check the six-digit number, it uses the key
you checked. Until you pair, the other computer refuses the message, but the
message still stays on the server for a period of time. For
important content, pair first and then send. If the computers were paired with
version 0.2.3 or earlier, this applies only after you update both computers to
the latest version, unpair them while both are connected, and pair them again.
Navide does not upload your device's private key. Messages between computers
that are stored on the server are kept for a period of time, and are deleted
sooner if you delete your account. The same applies to messages the
other computer refuses. When the other computer is offline or no longer exists,
the message is not stored on the server. The message records on the two
computers are not deleted with them. Automatic backups are kept only for a
period of time. Backups made separately before an update are kept longer and are
gone only once they are deleted. These backups may still contain data that you
have deleted.

- Once you sign in, the server can see, for open panes, the project folder name,
  the pane name and id, the CLI in use and the pane's state.
- When you send a message, it can also see your account, the computers on both
  ends, the project folder names, the names and ids of the panes, the message's
  size, id, signature and times, and its delivery state and the reason for a
  failure.

The data two computers exchange when they pair is encrypted on its way to the
server, but our server can read it, including the pairing steps, the public keys
of both computers, the account and computer ids, the times, whether it was
delivered and the reason for a failure, and the ids, random values and signatures
used to confirm identity. It contains none of the messages you write. Once
pairing is complete, the key used to sync your data is encrypted separately
before it is passed to the other computer on your own account.

The absolute filesystem path of a workspace is **not** published. It used to be:
the server's list of panes carried `workspacePath` verbatim, which in practice meant
the whole local path including your account name. Devices now publish a salted
digest instead. The salt is generated per install, kept in the local credential
vault, and is not sent to the server or to other devices — so the digest is stable enough to group
panes from one workspace and cannot be turned back into a path by the server or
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
response. The entered secret is held only for that exchange and is not
persisted in plugin storage. A credential response from another view or for a
different workspace is rejected.

While an installed marketplace plugin is present, Navide sends that plugin's
namespace/name to its selected Registry when the app starts and every 15
minutes. The request retrieves signed trust metadata so Navide can detect
revoked publishers or packages and quarantine an installed plugin. The
destination is the App-pinned Official Registry when the Official URL is used,
or the exact self-hosted URL and root that the user explicitly approved. This
refresh does not upload plugin source, package archives, or workspace files.

The same refresh round does a few more things. For a test-channel plugin, it asks whether the plugin has been withdrawn, and that request carries your account's sign-in token. Navide downloads the takedown list and compares it on your computer with plugins you installed from a file, without sending what you have installed. Navide also checks for new versions of the official plugins built into the app, sending their names; a new version that asks for no additional permissions is downloaded right away and applied the next time the app opens. Navide downloads the takedown list and checks the built-in official plugins even when no marketplace plugin is installed.

Navide retains the latest signed trust snapshot locally with the plugin
installation so restart checks can continue; the Registry controls retention
of its own request logs. Turning off **Navide Marketplace trust refresh** in
Settings › System › Privacy & network stops these periodic connections and the background plugin
update notices; Navide still connects to the Registry when you install or update a plugin (including
from a file) and when you open Settings. Other external-service flows are governed by their own
settings and configuration.

## CLI risk observation data

For vendors with declarations, the backend samples numeric endpoints of established TCP sockets attributed to active pane process trees and inventories declared local data roots. Format checks read at most 64 KiB from each candidate file locally. This feature does not intercept packets, decrypt TLS or upload file contents. Read buffers are used for format recognition; file contents and tokens are not stored in the risk records.

The local `navide.db` retains baseline and file-membership metadata, paths, sizes/classes, presence and absence observation times, network endpoint findings and counts, availability, and Ignore/Allow decisions. An allowed exact IP is also retained in that vendor's UI settings. Metadata can reveal local paths and contacted IPs even though it contains no copied file contents.

Building the expected-address snapshot performs forward DNS lookups for declared expected hostnames and any configured allowed hostnames through the operating system resolver. That resolver, and its configured upstream service, can receive those names. Numeric IP allowances need no hostname lookup. The feature does not infer destination names with reverse DNS; an address match or mismatch cannot establish traffic contents or intent.

## Credentials

Agent CLI credentials remain in each CLI's own configuration, with two exceptions: when you add or switch CLI accounts in Navide, each account's sign-in credentials are stored on this computer; API key accounts are described below. In a settings export, common forms of API keys and tokens are redacted, but not every kind is recognized. Check the file before you share it.

**API key accounts** (Claude Code, Codex and other supported CLIs). A key is stored on this computer:

| Key | Where it is stored |
|---|---|
| Supported CLIs on macOS | An item in your login Keychain |
| Claude Code and other CLIs except Codex, on Linux | An owner-only file in Navide's data folder, not encrypted and not in a keychain |
| Supported CLIs on Windows | A file in Navide's data folder, encrypted with DPAPI for your Windows account |
| Codex on Linux | The system's Secret Service (keyring); if there is none or it cannot be used, an owner-only file in Navide's data folder, not encrypted |
| Codex, while the account is active | Also in Codex's own `auth.json`, owner-only and not encrypted, which is where Codex reads it |
| When a pane uses the key of some CLIs, such as Codex, Pi or MiniMax Code | It may also be written to that pane's own folder, owner-only and not encrypted |

Navide's local account record holds the name, the key's last four characters, the monthly budget note and the automatic-switch choice, not the key.

The CLI sends a key to the service it is configured to use, by default the vendor that issued the key:

- The CLI sends it with each call it makes, to the address the CLI is configured to use. By default that is Anthropic for Claude Code, OpenAI for Codex, and the CLI's own service or the provider you choose for other CLIs. The folder of a Claude API key account gets a copy of your Claude `settings.json`, so if you set a different endpoint there, the key is sent to it too.
- **Test key** sends one request to `api.anthropic.com` or `api.openai.com`, which lists models, to see whether the vendor accepts the key. It runs only when you press the button. Keys for other CLIs are not sent anywhere by the test.

The current version does not put the stored key in Cloud sync, a settings export, a share bundle or a Navide message, and does not send it through Navide Cloud: no MCP tool returns it, and `cli_accounts_list` says only which accounts are API key accounts.

**Programs in a pane can obtain the key.** A Claude pane reaches its key through a small helper, `navide-api-key-helper`, in the account's folder. The helper holds no key, but when run it prints the key, so a program or agent running in that pane can run it too. Codex's `auth.json` can be read by anything running as you. Keys for most other CLIs are placed in the pane's environment variables, where other programs running as you can read them. Do not count on a key being hidden from what runs in a pane. Deleting an account removes its key from this computer; the key stays valid until you revoke it in the vendor's console.

**Portable CLI credentials** (a pasted value such as the token `claude setup-token` prints) were removed in Navide 0.2.32. On a device that used them, the first start of 0.2.32 erased the encrypted values, the key that encrypted them and any copies older versions pulled from Cloud sync; a device that never used them is not touched.

The current version does not upload the stored sign-in credentials and keys of your CLI accounts to our server. A key written into a conversation, skill, prompt, or an MCP argument or URL goes wherever that content goes. Settings → Sync has no Credentials & Keys section, a Credentials & Keys switch an older build left on is treated as off, and Navide Cloud refuses credential records from any version. MCP settings, if you turn their sync on, sync only which servers are installed (name, transport, command, arguments, URL, on/off and the names of their environment variables and headers); the values of environment variables and headers are not synced. `user:password@` and `?api_key=` in a URL, and `ghp_…` and the value after `--token` in the arguments, are emptied before syncing. Nothing is emptied in the command or the URL path. MCP servers and prompts that may still hold a key sync only after you confirm. Not every kind is recognized, and what is not is encrypted and synced, so put keys in environment variables or headers. Each machine fills in its own. What does sync is encrypted on your machine before it is uploaded. However, an item's name, type, times and source computer are not encrypted, and the server can read them.

Local file permissions reduce accidental access by other users on the same machine but do not protect against malware, a compromised user account, unrestricted agents, backups, or processes with equivalent permissions.

## Agent permissions

Agents run with the current user's operating-system permissions unless the external CLI provides and enables its own sandbox. Navide does not currently provide a complete workspace sandbox.

YOLO mode may bypass CLI confirmation or sandbox protections. Use it only in trusted, version-controlled workspaces and review commands and diffs afterward.

## Local ports and files opened for agent CLIs

Some CLIs accept an inter-CLI message through a channel other than their terminal input. Navide gives those panes what that channel needs at launch, all of it on this machine: a loopback-only HTTP port the CLI itself serves (`opencode`, `kilo`), or a per-pane file in the Navide application data directory that the CLI watches. Once a CLI receives a message, it sends it to its vendor or the model provider you configured, just like anything you type.

An `opencode` pane's port carries no password, because that CLI's own interface cannot authenticate against its own server. Any process running as you can therefore drive that pane. A `kilo` pane's port is protected by a per-pane secret passed in its environment.

A `qwen` pane's file holds the text of each message sent to it in the clear. It is removed when the pane closes, and any file an interrupted backend left behind is removed the next time Navide starts.

A `claude` pane's channel is a hook in that CLI's own settings file instead. It carries a secret Navide keeps in one owner-only file in its application data directory, which marks the hook as one this machine installed; it is not readable by other users, and Navide does not upload it to a server.

Every one of these is per CLI and can be switched off in Settings → CLI Agents → Push channels, after which messages to those panes are typed into the terminal as before. See [Inter-CLI messaging](inter-cli-messaging.md) for the full trade-off.

## Context handoffs

Cross-agent handoffs can include task context and prior-stage output. Automatic secret scrubbing is not yet a complete security boundary. Do not place credentials in prompts, generated plans, logs, or files that may be handed to another agent.

## Removing local data

Private project intelligence can be removed from the workspace's `.agent-team/` directory after active sessions are stopped. Deleting it can remove resumability, run history, attribution, and accumulated context without deleting the source repository. Application-wide settings and histories live in the Navide application data directory. Back up any configuration you intend to preserve before deletion.

## Asking about, correcting or deleting your data

To ask about, correct or delete your data, email navide.dev@gmail.com.

For vulnerability reporting, see the [Security Policy](../../SECURITY.md).

## Token Monitor local records

Token Monitor reads local Claude transcripts to summarize turn timestamps, session identifiers, models, and token counts. Its in-memory cache contains these summaries rather than prompt or response text. Local transcript records are not assigned to the current account because their account ownership cannot be verified.

Successful observations from the existing Claude quota polling service are saved in the application data directory as `claude-quota-history.sqlite3`. Records contain an account-slot identifier, observation time, plan type, quota percentages, and reset-window metadata; they contain no credentials or conversation text. Recording prunes observations older than 180 days and limits the database to 50,000 samples. This history is local to this installation and is not uploaded by Token Monitor. Opening or refreshing the monitor adds no external API or CLI requests; the existing usage service retains its own polling behavior.

### Skills installation through MCP

Preparing a public GitHub skill sends its repository and ref, plus normal connection metadata, to `api.github.com`, then downloads the resolved commit archive from `codeload.github.com`. Sources accept `owner/repo` or an HTTPS `github.com/owner/repo` URL; private repositories, arbitrary download URLs and redirects are rejected. Navide adds no GitHub authorization credentials and uploads no local skill contents during retrieval. System proxy settings may still apply. Preparing a local package only reads the selected local skill directory and makes no GitHub request.

Prepared bytes stay in backend memory and become unusable after 15 minutes or backend restart. At most eight packages may be active, with up to eight lightweight completed retry receipts held separately in memory. Installation uses the reviewed snapshot without rereading its source, writes to the existing shared Skills root, and does not execute scripts or plugin hooks. A retained receipt lets a retry return the original result without another write; it expires at the original preview deadline or may be evicted earlier. Retry after expiry or eviction returns missing/expired without reinstalling. Inspection and preparation return skill text, file information and source paths to the requesting coding agent; its configured model provider may receive those results under the CLI's own data policy. Avoid secrets in skill packages.

Skills sync, when enabled, can carry eligible installed content and delivery settings to paired devices through the existing flow. The selected package uses the same limits as Skills content export: 64 files, 256 KiB per file and 512 KiB total. These limits do not guarantee that synchronization completed. Backend-generated source, digest and timestamp records are stored in a local Navide marker, survive local edits and restart, and are excluded from export and Skills sync.

### Navide Marketplace queries through MCP

`marketplace_search` and `marketplace_detail` make the Navide app send the same request the Navide Marketplace page sends to the configured Registry: the search text, category and page, or the package name. `plugins_list_installed` sends nothing out; it reads the local inventory. All three return their answer (public listing data, and the ids, versions and states of the installed Navide plugins) to the requesting coding agent, and its configured model provider may receive it under the CLI's own data policy.

### Navide Marketplace requests through MCP

`marketplace_request_install`, `_update` and `_rollback` make the Navide app look the package up the same way `marketplace_detail` does, and all request tools read the local inventory. The request, with the requesting pane's name and workspace and the agent's reason, stays in backend memory until it is decided or expires, and is shown to the user in a Navide window. `plugins_disable` and `plugins_enable` send nothing out. Every request, decision, disable and enable is recorded locally in navide.db (`plugin_agent_actions`: the plugin, the action, the caller's kind, pane id, pane name and workspace, the outcome) and kept 30 days, then the newest 10,000 rows.
