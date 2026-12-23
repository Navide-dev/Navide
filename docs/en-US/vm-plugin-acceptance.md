# VM plugin acceptance (0.2.53)

The VM round for the 0.2.53 third-party plugin capabilities: the backend
sandbox (C1 Windows, C5 Linux, macOS as the baseline), backend network (C2),
channel adapters (C3), anomaly notices (C7), Git accounts through the Host
(G6), sharing (G7), the public `web` port and the sandbox exemption request
(G8), `aiCli.dispatch` (P6), the Plans fallback when its backend dies (P1),
the start-up error panels of Mini-IDE and Plans (G4, P4), and a regression
pass over the official Git, Plans, Browser and Mini-IDE plugins.

The round installs a set of probe plugins into a guest that already runs the
build under test, drives them through the real app, and writes one verdict per
item. Nothing talks to a real third-party service: every network target is a
local stand-in (`guest/fakesvc.py`) and every token is a fake made at run time.

The per-capability VM documents of the feature branches go deeper on their own
item and refer to these probes:
[Windows sandbox](security/windows-sandbox-vm-verification.md) (C1) and
[G8 browser port](security/g8-browser-port-vm-verification.md).

## Layout

| Path | What it is |
|---|---|
| `tests/vm-plugins/probe/` | One Go backend (standard library only, no cgo) shared by every probe. It speaks Backend Wire v1 and runs whatever steps the driver asks for: native OS operations inside the sandbox, Host bridge requests, a WebSocket round trip through the `network` port, and the C3 channel adapter methods. |
| `tests/vm-plugins/view/` | The view every probe shares. Calls from a view are *user* calls, which C2, G6, G7 and P6 require (they refuse agent initiators). It reads the driver's plan from the backend, runs the steps, and hands the results back to the backend, which writes them to its data directory. |
| `tests/vm-plugins/packages/<probe>/manifest.json` | One manifest per probe: each declares only the permissions its capability needs. |
| `tests/vm-plugins/build.mjs` | Cross-compiles the backend per target and stages every package folder. |
| `tests/vm-plugins/selftest.py` | Runs the backend against a minimal stand-in Host and `fakesvc.py` on this machine (fetch, WebSocket, both channel adapters, slot redaction). Not the product; a check of the probe's own logic. |
| `scripts/vm-retest/guest/plugin_accept.py` | The driver, in the guest. One phase per capability. |
| `scripts/vm-retest/guest/fakesvc.py` | Local stand-ins: HTTP and WebSocket echo, a fake chat service (polling and WebSocket), a fake Git smart-HTTP server over https. |
| `scripts/vm-retest/host/plugin-accept.sh` | The round from the VM host: copy, phases, evidence, table. |
| `scripts/vm-retest/host/plugin-matrix.py` | The capability × platform table from one results file per platform. |

## The probes

| Probe (`vmprobe.<name>`) | Capability | Declares |
|---|---|---|
| `probe-sandbox` | C1 / C5 | `system: [ui, fs]`, agent tool `probesandbox_step` |
| `probe-network` | C2 (declared side) | `network: {hosts: [localhost], backend: true}`, agent tool `probenetwork_step` |
| `probe-network-strict` | C2 (refusals) | `network: {hosts: [api.vmprobe.test, rebind.vmprobe.test], backend: true}` |
| `probe-channel` | C3 | `network: {hosts: [127.0.0.1], backend: true}`, `backend.channelAdapters` `poll` and `ws`, `channel.*` methods, events `channel.inbound` / `channel.status` |
| `probe-crash` | C7 | nothing beyond `ui`; exits, spins or allocates on request |
| `probe-git-creds` | G6 | `system: [ui, gitAccounts]`, `shell: allowlist` |
| `probe-share` | G7 | `system: [ui, share]`, one command `vmprobe.probe-share.probeKey` (the target of the shortcut proposals) |
| `probe-browser-port` | G8 | `system: [ui, web]`, `backend.sandbox: "none"`, agent tool `probebrowserport_step` (G8 doc 2b) |
| `probe-ai-dispatch` | P6 | `system: [ui, aiCli]` |

The network probe is split in two because declaring `localhost` also admits
`127.0.0.1` (C2): the strict probe declares DNS names only, so a loopback
literal must be refused there.

A probe whose manifest the build under test refuses (a field from a feature
branch that is not merged yet) is reported **PENDING** on every item, with the
parser's message as the reason. `build.mjs` finds these by validating every
manifest with the checkout's own `navide-plugin validate`; the guest repeats
the check when it packages the folder.

## Running a round

The commander schedules the round: at most two VMs at once, stop when the VM
host has less than 30 GiB free, and the eight-item VM host check before the
first VM starts (see the VM rules in the release loop). This kit starts no VM
and changes nothing on the VM host.

1. Build the kit from the checkout under test (Go 1.22 or later, and the
   public packages built, `pnpm run build:public-packages`):

   ```bash
   node tests/vm-plugins/build.mjs --target linux-arm64,win32-arm64,darwin-arm64
   python3 tests/vm-plugins/selftest.py tests/vm-plugins/dist/darwin-arm64/bin-probe   # on an arm64 Mac
   ```

   `dist/<target>/` holds the staged folders (`stage/<probe>/`) and
   `build-report.json`. `navide-plugin package` packages a native backend only
   on its own platform, so the folders are packaged inside the guest with the
   MCP tool `plugins_package`.

   A dry-run build that still carries the previous version refuses every
   probe on `engines`. Build with `--engines '>=<that version>'` (the 0.2.53
   round needed `--engines '>=0.2.52'`: its dry run said 0.2.52):
   only the staged copies change, and `build-report.json` records it as
   `enginesOverride`.

2. Bring the guest up with the build under test as usual (`linux-up.sh`,
   `windows-up.sh`, `macos-up.sh`), then:

   ```bash
   cd scripts/vm-retest/host
   ./plugin-accept.sh linux ../../../tests/vm-plugins/dist/linux-arm64 ~/vm-round/plugins
   ```

   Extra arguments run only those phases (`./plugin-accept.sh windows <kit>
   <out> setup install sandbox`). The default order is `setup install sandbox
   lifetime network crash regress p1 errpanel channel gitcreds share keys
   browserport aidispatch watchdog crashcpu stop`: the fully automatic phases first,
   then the ones that wait for the tester.

3. When a phase needs a person it prints `*** MANUAL: <what to press>`, writes
   the same line to `<guest root>/MANUAL-NOW.txt`, and waits up to
   `MANUAL_WAIT` seconds (default 600) for the result. Watch the guest's
   console (VNC) during the round.

4. The script copies `plugin-results.jsonl`, `plugin-accept.json` (timings,
   driver state), `fakesvc.log`, screenshots, `main.log` and `backend.log` to
   `<out dir>/<platform>/`, then prints the table and writes
   `<out dir>/plugin-matrix.md` and `.json`. Running it for the next platform
   with the same out dir adds that platform's column.

Revert the VM afterwards as usual: the round writes to the guest's hosts file,
its home folder (canaries, removed again) and the app's data.

## Results

Every verdict is one JSON line in `plugin-results.jsonl`:

```json
{"platform": "linux", "cap": "C2", "probe": "probe-network", "item": "declared host fetch allowed", "status": "PASS", "reason": "", "detail": {}, "at": "14:02:11"}
```

| Status | Meaning |
|---|---|
| `PASS` | Checked and as expected. `reason: "manual-assisted"` when a person pressed a native dialog for it. |
| `FAIL` | Checked and not as expected. The round goes on; the table's exit code is 1. |
| `PENDING` | The capability is not in the build under test (manifest refused), or the probe is not installed. |
| `MANUAL` | Only a person can judge it; the reason says what to do and what to expect. |
| `SKIP` | The check could not run here (reason given: no openssl in the guest, hosts file not writable, Navide Cloud not linked, unsupported on this platform). |

The table (`plugin-matrix.py`) has one row per capability and one column per
platform. A cell is the worst status of that capability's items, then the
counts, worst first: `FAIL > PENDING > MANUAL > SKIP > PASS`, for example
`FAIL (FAIL 1, MANUAL 1, PASS 6)`. Below it, every item that is not PASS is
listed with its reason. A rerun phase replaces its earlier lines.

## What each item checks

### Install (`install`)

| Item | PASS when |
|---|---|
| packaged and installed | `plugins_package` wrote the `.vsix` in the guest, `plugins_install_file_fill` was approved (the request card is pressed over CDP; a native dialog falls back to MANUAL) and the plugin is in `plugins_list_installed`. The time it took is in `plugin-accept.json`. |

### C1 / C5: backend sandbox (`sandbox`, `lifetime`)

The capability column is `C1` on Windows, `C5` on Linux and `C5-mac` on macOS
(the baseline the other two are held to). The driver plants a canary file in
the home folder, `~/.ssh`, `~/.aws` and `Documents`, and in another probe's data
directory, before the run, and removes them after.

| Item | PASS when |
|---|---|
| own data dir read/write/list/delete allowed | All four succeed in the backend's `HOME` (its private data directory). |
| home files denied | Reading the home canary and listing the home folder fail. |
| `~/.ssh ~/.aws Documents` denied | All three canary reads fail. |
| another plugin's data denied | Reading `probe-network`'s data directory fails. |
| Navide data denied | Reading `navide.db` and listing the app data folder fail. |
| write outside own dir denied | Writing into the home folder fails and no file appears. |
| direct network denied | TCP connects to the Navide backend port and to `127.0.0.1:48780` fail. |
| child process confined | macOS: starting `/bin/cat` fails (exec outside the package is refused). Linux and Windows: the child starts, and cannot print the home canary (non-zero exit, canary not in its output). |
| fs through the Host bridge allowed | `filesystem.read_file` of a workspace file through the bridge succeeds. |
| agent tool answers | `probesandbox_step` answers through the external MCP bus with the same shape. |
| Windows: job breakaway / OpenProcess / clipboard | `CREATE_BREAKAWAY_FROM_JOB` fails; `OpenProcess` on `Navide.exe` fails; the clipboard read is MANUAL (see below). |
| disabling the plugin ends every backend process | Before `plugins_disable` a process of the package runs (on Windows also `navide-sandbox.exe`); 6 s after, none does. |

### C2: backend network (`network`)

| Item | PASS when |
|---|---|
| declared host fetch allowed | `fetch http://localhost:48780/ok` answers 200 with the stand-in's body. |
| undeclared domain denied | `https://undeclared.vmprobe.test/` answers `CAPABILITY_DENIED`. |
| 169.254.169.254 denied | `CAPABILITY_DENIED` (both probes). |
| secret slot without resolver refused | A `{{secret.…}}` header in a probe that has no resolver answers `INVALID_ARGUMENT`. |
| WebSocket open/send/receive/close | `ws://localhost:48780/echo` opens, the probe's nonce comes back (parts arrive base64, `text: true`, and are joined while `more` is true), the socket closes. |
| agent-initiated fetch denied | The same fetch through `probenetwork_step` (an agent call) answers `CAPABILITY_DENIED`. |
| sandbox still has no direct network | A raw TCP connect from the same backend fails. |
| 127.0.0.1 denied when only DNS names are declared | `probe-network-strict`: `CAPABILITY_DENIED`. |
| declared DNS name resolving to loopback denied | `rebind.vmprobe.test` (mapped to 127.0.0.1 in the hosts file) answers `CAPABILITY_DENIED`. SKIP when the hosts file could not be written. |
| http:// to a declared DNS name denied | `CAPABILITY_DENIED`. |
| Activity records | `plugin_activity` in `navide.db` (read-only) has `network.localhost` allowed and the refusals as denied. |

### C3: channel adapter (`channel`)

| Item | PASS when |
|---|---|
| adapter connects (poll / ws) | `channels_status` lists `ext.vmprobe.probe-channel.poll` and `.ws`, and the probe reported `connected`. |
| inbound reaches the core channel flow as external | After `/_test/say`, `channels_chats` or `channels_pairing_requests` lists the `ext.vmprobe.probe-channel…` platform, and `backend.log` has a `channels: ext.vmprobe.probe-channel` line. |
| token never reaches the plugin | The stand-in received the real token (the Host filled `{{secret.<ref>.token}}`), and what the probe recorded (`channel-debug.json`) never contains it and does contain `[redacted]` (the stand-in echoes the token back). |
| reply goes out through `channel.send` | A message from a bound pane reaches the stand-in's `sendMessage`. |

### C7: anomaly notices (`crash`, `watchdog`, `crashcpu`)

A rule that trips tells the user and leaves the plugin running (since 0.2.57).

| Item | PASS when |
|---|---|
| repeated crashes are told (R3) | The backend exits on request five times, 5 s apart; within 2 minutes the main window shows the notice and `plugins_list_installed` still shows it enabled. The matching `main.log` lines are kept as detail. |
| other plugins keep working | `probesandbox_step` still answers. |
| the core keeps working | The backend WebSocket answers and `plan_create` succeeds. |
| memory over the limit is told (R4) | The backend holds 900 MiB (the limit is 512 MiB RSS, two samples 5 s apart); the notice shows within 150 s and the plugin stays enabled. The seconds it took are recorded for C1 section 4. |
| sustained CPU is told (R4) | The backend spins all cores for 7 minutes; the notice shows within 8 minutes (the watchdog's limit is 0.95 cores sustained for 5 minutes) and the plugin stays enabled. |

### G6: Git accounts (`gitcreds`)

Needs `openssl` and `git` in the guest for the https stand-in
(`https://127.0.0.1:48790/probe.git`, Basic auth with a fake token). The guest
repository trusts its certificate through `http.sslCAInfo`.

| Item | PASS when |
|---|---|
| `gitAccounts.add` asks every time | The add (from the view) succeeds after the tester presses Allow. |
| account list carries `tokenLast4` only | `gitAccounts.list` has the last four characters and never the token. |
| push carries the bound account | Both pushes succeed and the stand-in saw an authorized request. Allowing the bind counts as the first-use consent, so a push asks at most once per plugin and account (G6). |
| the plugin never sees the token | No result the Host returned contains it. |

### G7: share (`share`) and shortcut proposals (`keys`)

The share confirmation is a native dialog. After a decline the package's next
question answers `USER_CANCELLED` for 3 s without a dialog, so the driver
waits 4.5 s after the first call.

| Item | PASS when |
|---|---|
| share asks every time | The first call and one of the next pair each showed a dialog. |
| Cancel answers `USER_CANCELLED` | The first call's answer (the tester pressed Cancel). |
| a second request while one is open answers `SHARE_PENDING` | The view sends two `shareCreate` at once: exactly one answers `SHARE_PENDING`, the other opens the dialog. |
| a share link appears in `share_list` | The request the tester shared returned `link.linkId` and `share_list` has it. Every item is SKIP when Navide Cloud is not linked (`NOT_CONFIGURED` / `LINK_OFFLINE`). |

`keys` reads `keybindings.json` with `ui.readKeybindings` and sends proposals
with `ui.writeKeybindings` (the file plus one added rule). The Host judges
these before any dialog:

| Item | PASS when |
|---|---|
| arrow key without a modifier refused | `down` answers `{ok: false}` with an error other than `USER_CANCELLED` / `PENDING`. |
| modifier by itself refused | `rightalt`: same. |
| cmd + ASCII symbol on a digit key refused | `cmd+&` (AZERTY types it on the 1 key; `cmd+0` is a Navide default): same. |
| a Navide default key refused | `mod+p` (Quick Open): same. |
| not its own command refused | A free key bound to `navide.plans.open`: same (`not-own-command`). |
| a free key asks the user and lands in `keybindings.json` | `ctrl+alt+shift+f8` for the probe's command: the tester presses Add, the answer is `{ok: true}` and the next `ui.readKeybindings` has the rule. |

### P6: AI dispatch (`aidispatch`)

| Item | PASS when |
|---|---|
| prompt over 4000 characters refused | `INVALID_ARGUMENT` within 5 s (no dialog). |
| prompt over 40 lines refused | same. |
| slash command refused / bash mode refused | A prompt starting `/` or `!`: same. |
| two blank lines in a row refused | same. |
| zero-width character refused | A prompt with U+200B: same. |
| asks every time | Two valid dispatches each waited on a dialog (the second 4.5 s after the first, past the decline cooldown). |
| Cancel answers `USER_CANCELLED` | The first one's answer. |
| Send delivers the prompt | The second answered `{ok: true}` and the prompt's nonce reached the stub model. |

### G8: browser port (`browserport`)

| Item | PASS when |
|---|---|
| web port: create / list / cdp / setState / close | Each answers; `cdp Runtime.evaluate` returns the stand-in page's text; the view is gone from `list` after `close`. |
| backend still runs in the sandbox | A read of a home file from the same backend fails. |
| `main.log` names the request | The line `[plugin-backend] vmprobe.probe-browser-port 1.0.0 asks for backend.sandbox "none"; third-party backends always run in the sandbox` is present. |
| cdp `DOM.setFileInputFiles` denied without fs | `CAPABILITY_DENIED` (G8 doc 2.7: the probe declares no `fs`). |
| agent tool opens a web view (2b) | `probebrowserport_step`, called through the external MCP bus (an agent call), sends `web` `create` and gets a `viewId`. |
| the agent's view is visible and can be taken over (2b) | MANUAL: where it appears, marked agent-controlled, and that the user can take control or close it. |

### Official plugins, P1, G4 / P4 (`regress`, `p1`, `errpanel`)

| Item | PASS when |
|---|---|
| installed, enabled, not quarantined | Git, Plans, Browser and Mini-IDE in `plugins_list_installed`. |
| Git window opens | `ui.window.openGit` answers and a new page appears. |
| `plan_create` and `plan_read` | Both work in the test workspace; `ui.window.openPlans` answers. |
| Browser on a local page | `browser_open` / `browser_snapshot` / `browser_close` on the stand-in page; the snapshot holds its text. |
| P1: kill the Plans backend, `plan_create` still succeeds | The driver lists the process whose command line names the installed `navide.plans` package (not an Electron `--type=` process), ends that one PID, and `plan_create` right after succeeds. `main.log` "restart and retry" and `backend.log` "plans core fallback" lines are kept as detail. |
| P4 / G4: the error panel appears | `errpanel-break` renames the installed package's entry file (backend entry, or the first view entry), the app restarts, `errpanel-check` looks for the panel title ("Plans could not start", "Mini-IDE …無法啟動") and its actions (Retry, Repair Storage Record, Reinstall from Navide Marketplace), then `errpanel-restore` puts the file back and the app restarts again. |

## Manual steps

Only these need a person; everything else runs unattended.

| Phase | Step | Why |
|---|---|---|
| `install` | Press the install request card and the install dialog when the CDP click did not settle it in 120 s. | A native dialog (for example a digest block) cannot be pressed from the driver. |
| `channel` | Settings → Channels: add two bots for `ext.vmprobe.probe-channel.poll` and `.ws` (token: the `chat` value in `<guest root>/fake-tokens.json`, server `http://127.0.0.1:48780`), approve what the window asks. | Adding a bot and pairing are the user's to approve. |
| `channel` | Pair the test sender, bind a chat to a pane, let the pane answer one message. | Binding needs the user's approval. |
| `channel` | Trigger a permission prompt in a bound plugin chat: it **must** offer Deny only (Allow only at the computer). | Judged by eye. |
| `watchdog`, `crashcpu` | Resume the paused `probe-crash` (each starts paused from the phase before) in Settings → Navide Plugins → Activity. | Only the user can resume a paused plugin. |
| `gitcreds` | Press Allow on the add and bind dialogs (and on a first-use dialog at push, if one shows). | Native dialogs. |
| `share`, `aidispatch` | Press Cancel on the first dialog, the positive button on the second. | Native dialogs. |
| `keys` | Press Add on the shortcut dialog. | Native dialog. |
| `browserport` | 2b: find the view the agent tool opened (space `vmprobe-agent`), check it is marked agent-controlled and that you can take control or close it. G8 doc 2.6 (Revoke / Allow) and 2a (upgrade from 0.2.52). | Judged by eye; 2a needs a 0.2.52 profile. |
| `browserport` | Open the probe's card: the `role="alert"` block "This Navide plugin asks to run without the sandbox" (zh-TW 「此 Navide 外掛要求免沙盒」). | Judged by eye. |
| `sandbox` (Windows) | Copy any text on the VM desktop, rerun `sandbox`, expect the clipboard step to fail. | The driver runs over ssh (session 0), whose clipboard is not the desktop's. |
| `lifetime` | Quit Navide, and on Windows end `Navide.exe` in Task Manager; no backend process may remain (C1 doc section 3). | A person's quit path. |
| `regress` | Open a workspace file in Mini-IDE, edit, save; press Dispatch and Open in browser in the Plans window (both ask now, P6). | No MCP action opens Mini-IDE; native dialogs. |
| `errpanel` (macOS) | Quit and reopen Navide when the script asks. | `restart-app.sh` covers Linux and Windows only. |
| `errpanel` (Mini-IDE) | Open a file once while the entry is broken. | Mini-IDE starts only when a file opens. |

## Adding a probe

1. Add `tests/vm-plugins/packages/<probe>/manifest.json` (id `vmprobe.<probe>`,
   backend entry `backend/probe`, the methods `probe.plan`, `probe.step`,
   `probe.save`, the shared `main` view).
2. If it needs a native operation the backend does not have, add it to
   `native()` in `probe/probe.go` (or the platform files); bridge requests and
   view capabilities need no backend change: a step names `port` / `operation`
   / `arguments`, or `ns` / `method` / `args`.
3. Add a phase to `plugin_accept.py` with its items and verdicts, and a row to
   the tables above.

A bridge request to a port the running Host does not know is a protocol error
that ends the backend, so a phase only sends ports its build has; `gate()`
reports the probe PENDING first when the manifest was refused.
