# VM re-test scripts

The packaged-build acceptance run for webhook triggers, pipelines, inter-CLI messaging and channels. Every
release runs the same list on a Linux arm64 and a Windows arm64 VM, plus the items that release fixed.
A macOS arm64 VM adds a shorter fresh-install smoke (install the dmg, first-launch wizard, first pane; see
[macOS](#macos)).

Nothing here talks to a real model, chat service or account:

- Claude Code in the guest is pointed at `guest/stub.py`, a local stand-in for the Messages API on
  `127.0.0.1:8951`. Its API key is a fake string built by concatenation.
- The Matrix channel tests use `guest/fakematrix.py`. It is a minimal homeserver on `127.0.0.1:48771` with a fake
  token.
- The guests hold no credentials. They only have test accounts that exist for this purpose.

## Layout

| Path | Runs on | What it is |
|---|---|---|
| `host/env.sh` | VM host | Settings: VM paths, snapshots, guest addresses, test accounts, ssh key, optional remote VM host |
| `host/vm.sh` | VM host | `start`, `stop` (clean guest shutdown), `revert` to the snapshot, `pause`, `unpause`, `ip`, `state` |
| `host/gsh.sh`, `host/gcp.sh` | VM host | Run a command in a guest; copy files in or out |
| `host/linux-up.sh`, `host/windows-up.sh` | VM host | Install the build under test and start the stub and the app |
| `host/run-full.sh` | VM host | Start one half (`pre` or `post`) of the full list, detached in the guest |
| `host/restart-app.sh` | VM host | Quit the app the way a person does, check nothing is left, start it again |
| `host/load-sampler.sh`, `host/load-supervisor.sh` | VM host | Record the host load; pause and resume the VM around load spikes |
| `host/collect.sh` | VM host | Copy the evidence out before the revert |
| `host/plugin-accept.sh`, `host/plugin-matrix.py` | VM host | The third-party plugin acceptance round and its capability × platform table ([vm-plugin-acceptance.md](../../docs/en-US/vm-plugin-acceptance.md)) |
| `host/macos-base.sh`, `host/macos-up.sh`, `host/macos-smoke.sh` | VM host | macOS: build the clean tart base once; install the dmg and start the app; one timed smoke round |
| `host/realcli.sh` | VM host | The real-CLI round on a fake API key: deliver it over ssh stdin, open real-CLI panes on it, check which key wins, search for leaks, delete it ([Real CLI round](#real-cli-round-realclipy-realclish)) |
| `host/replay-verdicts.py` | anywhere | Re-judge an earlier round's `results.jsonl` with the current rules, no VM |
| `guest/` | guest (`~/wh`) | The test scripts. Python 3.12 standard library only, plus PowerShell on Windows |
| `replay/`, `tests/` | anywhere | Hints for replaying a round; unit tests of `guest/verdicts.py`, `guest/realcli_scan.py` and `host/plugin-matrix.py` |

The guest working folder is always `~/wh` (`%USERPROFILE%\wh` on Windows).

## Configuration

Every value in `host/env.sh` can be overridden from the environment, or from a file named by `VM_RETEST_ENV`:

```bash
VM_DIR="$HOME/Virtual Machines.localized"       # the .vmwarevm bundles
LINUX_VMX=... WINDOWS_VMX=...                     # default: the two bundles under VM_DIR
LINUX_SNAPSHOT=pre-navide-0.2.13                  # every round starts from, and is reverted to, these
WINDOWS_SNAPSHOT=clean-base-0246
LINUX_GUEST= WINDOWS_GUEST=                       # empty: ask `vmrun getGuestIPAddress` (needs VMware Tools in the guest)
LINUX_USER=navide WINDOWS_USER=navide             # test accounts
SSH_KEY="$HOME/.ssh/navide_vm_ed25519"            # the key those accounts accept
VM_HOST=                                          # empty: VMware Fusion runs here
VM_HOST_KEY=                                      # key for VM_HOST (empty: ssh's defaults)
```

To run against VMs on another machine (for example a Mac mini), set `VM_HOST=user@host` (and `VM_HOST_KEY`).
`vmrun` then runs there over ssh, and the guests are reached through it with `ssh -W`. The script that samples the
host load also samples that machine. The VMs' VNC servers listen on that machine's 127.0.0.1 only, so `vnc.sh`
opens an ssh tunnel for each `vncdo` call (it needs `vncdo` on this machine only).

### Setting up another Mac as the VM host

Install VMware Fusion there from the official installer (Broadcom's Fusion dmg; drag it to Applications, open it
once, enter the administrator password and accept the license, quit it). That is all the host needs: copy the
`.vmwarevm` bundles into `VM_DIR` (rsync -a; the disks are not sparse) and `vmrun ... nogui` runs them over ssh.
Do not copy `VMware Fusion.app` itself to the other Mac. A copy made by a non-root user loses its set-UID root
helpers, Fusion then cannot locate itself or start its network services, and `vmnet-dhcpd` / `vmnet-natd` crash at
launch, so guests get no address or no Internet. Only the official installer sets this up correctly.

A copied VM also gets a new `uuid.bios` on its first start (Fusion treats it as copied), so its MAC address
changes: set `LINUX_GUEST` / `WINDOWS_GUEST` (the guests have no VMware Tools answering `getGuestIPAddress`).
`vm.sh start` over ssh returns only when the VM stops: run it in the background, as on a local host.

The scripts never create or change credentials, with one exception: the Windows auto-logon password. Windows
needs a password for the test account to log on to the desktop by itself, so `windows-up.sh` makes a new random one
for each round. It is generated on the host and sent only inside the encoded PowerShell command. It is not printed
and not written to any file, and the snapshot revert at the end throws it away.

## A round, step by step

One VM at a time. Start the load sampler first and keep it running for the whole round:

```bash
cd scripts/vm-retest/host
./load-sampler.sh ~/vm-round/host-load.txt        # prints its PID; end it by that PID at the end
```

### Linux

```bash
./vm.sh linux start &                              # leave it running in the background; do not kill this job
./linux-up.sh <dir with the .deb and the .AppImage>
./run-full.sh linux pre
./load-supervisor.sh linux ~/vm-round/host-load.txt ~/vm-round/pauses-linux.txt   # returns when the half ends
#   ... the items under "Run by hand", then a real restart:
./restart-app.sh linux
./run-full.sh linux post
./load-supervisor.sh linux ~/vm-round/host-load.txt ~/vm-round/pauses-linux.txt
./collect.sh linux ~/vm-round/linux
./vm.sh linux stop && ./vm.sh linux revert
```

When the Linux base is a tart VM (`base-linux`), set `LINUX_BACKEND=tart`: `vm.sh linux revert` clones `LINUX_BASE`
into `LINUX_VM` and `start`/`stop`/`ip` use tart. A tart VM cannot be paused, so `load-supervisor.sh` only logs
`HIGH LOAD` with the section in progress (re-run that item) and `load back`; revert first, since `start` needs the clone.

### Windows

Windows uses the same steps, with `windows-up.sh <dir with the .exe>` in place of `linux-up.sh`.

On Windows, anything that has to outlive the ssh session runs as a scheduled task in the desktop session, at Normal
priority. A process started over ssh dies when the session closes. A plain `schtasks /Create` task runs at
BelowNormal, and then any Normal-priority load starves the app.

### macOS

VMware Fusion runs no macOS guest on Apple silicon (its arm64 guest types are Linux, Windows and ESXi only), so the
macOS VM is a [tart](https://tart.run) VM on Apple's Virtualization.framework. Install it on the VM host with
`brew install cirruslabs/cli/tart` (Fair Source license: free for small internal use). Its images come only from
`ghcr.io/cirruslabs`. There are no snapshots: `MACOS_BASE` (`base-macos`, shared with other projects on the VM host) is never booted by a round, and
`vm.sh macos revert` deletes the round's VM (`MACOS_VM`, `navide-macos-run`) and clones the base again. The clone is an
APFS copy-on-write clone, so it takes seconds and no extra disk until the guest writes.

```bash
./macos-base.sh            # once: clone the cirruslabs vanilla image into base-macos, write SSH_KEY into the
                           # powered-off disk (no password), install Python (python.org) and Claude Code,
                           # shut it down from inside
./macos-smoke.sh <dir with the .dmg> <evidence dir>
#   revert -> start -> macos-up.sh -> guest/macsmoke.py (wizard, first pane) -> collect -> stop -> revert, timed
```

A cold-start check (quit the app, start it again) runs `guest/restorecheck.py <root> before` while the first pane is
up and `guest/restorecheck.py <root> cold-1` (`cold-2`, ...) after each start, with the app up. It writes
`restore-<label>.json`: the workspace's project row from `wm/.agent-team/navide.db` (pane names, origin, spawn status
only), the `restore.*` warnings from the app's `logs/errors.jsonl`, and the window's `ui_diagnostics`. Collect those
files with the rest; without them a pane missing after a restart cannot be told apart from one never recorded.

The test account is the image's own `admin`, which logs on to the desktop by itself, so `open -a` over ssh starts
the app in that session. `tart run --no-graphics` runs detached on the VM host (`~/vm-retest-tart/<vm>.pid` there),
so no Fusion or tart window opens.

The cirruslabs vanilla image ships with Gatekeeper assessments disabled (`spctl --status` says "assessments
disabled", and `spctl -a` adds "override=security disabled"). `macos-up.sh` runs `sudo -n spctl --global-enable` in
the guest before it installs the app and stops the round if that fails, so the spctl verdict it records is the one
an enforcing Gatekeeper gives. The first-launch "downloaded from the Internet" prompt of a quarantined app cannot be
clicked over ssh (Accessibility and Screen Recording need TCC grants that SIP keeps read-only), so pressing Open on it
is checked by hand on a real Mac.

## Load rules

The host is shared, so a busy host can make results meaningless. The rules:

- `load-supervisor.sh` pauses the whole VM when the host's 1-minute load stays at 40 or above for 30 seconds.
- It resumes the VM once the load has stayed below 20 for 2 minutes.
- Each pause and resume is logged with the time, the load and the section in progress. Re-run the item that was in
  progress.
- If the total pause time passes one hour, the script exits so the run owner can report it.
- `HI` and `LO` override the two thresholds.

## What the full list checks (`guest/wfull.py`)

### `pre` half

| Section | What it verifies |
|---|---|
| DRIVER (`drv.py` phases) | Webhooks are off by default. The configured port is not bound while off, and the guard is on. Setup creates the triggers. Bearer, GitHub (signature) and form (CSRF, origin) triggers accept good requests and reject bad ones with the right status. Codex is reachable. A reset clears state. The trigger secret never appears in clear in the data folder. The command line never carries it. |
| 0s | With a stub that answers instantly, one-stage and two-stage runs still end `completed`. |
| CTRLU | ConPTY Ctrl-U on a multi-line paste, a 900-character typed line and a 120-line paste. Each is recorded and the screens are replayed on the host. The box must be empty after the first Ctrl-U. |
| m, ask, inj, dup, rep | Manager loops (`winloops.py`): the kickoff goes out, is never left unsubmitted, and gets exactly one REPORT. ASK leads to exactly one DISPATCH. Injected routing markers inside webhook data do not route. A REPORT that is already routed is not sent again. A REPORT survives repeated resizes (no repaint duplicates). |
| E1 | A test-only user-level Stop hook sleeps 20 s while `stub.log.slowstop` exists (`slowhook.py`). Its install and removal are logged, and the settings file is restored byte for byte. The kickoff must wait for `turn_complete`, and it must never be counted as never submitted. |
| C | The Manager is parked on a permission prompt. Nothing runs before the answer, and the REPORT is delivered once after it. |
| INJVAR | Router markers with invisible characters between the dashes (10 variants) are never routed, and plain data passes through intact. |
| SIB ×15 | The worker's role turn parks on a permission prompt, so the run fails. After that, nothing is typed into any pane (no kickoff, no Enter), and the other slot is interrupted at once (`⏹ interrupted … — the run failed`). Runs 6–10 make the worker fast, and 11–15 also make the stub instant, so the failure and the kickoff land in the same second. |
| A dup, D dup, restart-from | In a duplicate window: a Reload followed by Resume never types into a pane that is waiting on a prompt, abort followed by the next run uses a fresh conversation, and restart-from-node starts a new run on a new pane. |
| DIAG | Counts the kickoff and role diagnostic lines across all runs. |
| hold | Leaves one run running for the real restart. |

### `post` half (after the real restart)

| Section | What it verifies |
|---|---|
| restart | The held run comes back `interrupted`, its cards resume, and Resume continues it. |
| A normal ×6 | Reload, then Resume: the run must not type into a waiting prompt, and it completes once answered. |
| E card, E MCP | Abort from the card and from MCP. Each leaves Resume / Start Over, and the next run completes. |
| D normal | Abort, then the next run gets a new pane and a new conversation. |

## Run by hand (between the halves)

These need a window, a recording or a decision, so they are not part of `wfull.py`. Run them with
`gsh.sh <platform> 'python3 <script> ~/wh ...'` on Linux, or `gsh.sh windows 'py:python <script> %USERPROFILE%\wh ...'`
on Windows:

| Script | What it verifies |
|---|---|
| `newtests.py setup`, then `intr2` and `ustop2` | Claude panes take messages mid-turn by design, so these stop the pane first, then send. After `cli_interrupt`, a queued message goes in within seconds. After a person's STOP (the pane's Interrupt menu item), the message stays queued (`hold not-ready`) and is never typed; cancel works. `untype.py` clears the STOP afterwards. |
| `newtests.py msgdelay 110` | Pads the sender's transcript past 100 MB, then sends an MSG block. The receiver gets it exactly once. The script also reports the `turn end for … log X s later` gap, if `backend.log` has one. |
| `newtests.py load 12` | 12 busy processes, each PID recorded and ended by that PID. Three webhook runs: none falsely "never submitted", and no run/agent mismatch. |
| `lineage.py <root> wl setup`, then `newtests.py late 110` | Channels, using `fakematrix.py`. A late reply after a 100 MB+ transcript reaches the room with no "will resend" notice. On Windows, start `lineage.py … setup` from a scheduled task so the fake homeserver outlives ssh. |
| `lineage.py … reopen`, `heldkids`, `wake A` | A channel wake reattaches the commander to its session, its children follow, and the tree nests them without a reload. Wait out the 15 s offline grace before `/wake`. |
| `lineage.py … closewake B1`; after the restart `wake B2` | Waking with the window closed, and after a real restart. |
| `rec.py`, `sibrep.py`, `sibinput.py` | Records one sibling failure, with an idle bystander pane (`byopen.py`). Every keystroke after the failure must be accounted for. |
| `n238.py stopagent`, `stopuser` | The STOP badge. After `cli_interrupt`, a turn started by a `cli_send` shows `running` and the menu's Interrupt is enabled. After a person's STOP, a turn Claude starts on its own (a background Bash job ends) clears the badge, but a `cli_send` stays queued until a person types. |
| `n238.py kick 12` | 12 busy processes and the window minimized, three external `cli_open_agent` calls with a task: the kickoff answer, the attempts in `backend.log`, and what is left in each input box. |
| `n238.py reclaim` | A child opened by a pane reports to it with `cli_send` while its turn runs, and once the child is idle the parent's `cli_reclaim_agent` succeeds. |
| `n238.py browser` | Navide Browser: `browser_snapshot` filter and root, `browser_act` diff, and a Space shared by two panes: one hands off, the other takes over and finishes, and the Space still shows the hand-off. |
| `fakecodex.py`, `WK_AGENT=codex y.py <root> setupm <ws>`, `winloops.py <root> m\|dup …` | A vendor with no turn text. `fakecodex.py`, installed as `codex` on the app's PATH, is a stand-in, not the real CLI: it echoes what is typed and prints a fixed REPORT. The worker slot runs it, and the router must keep its text-only dedupe. |
| `freeze.py <root> <ws>` | Run right after a start. Opens Explorer, right-clicks folder `sub` and opens "Open with" (the editor probe). The renderer heartbeat gap and the IPC round trip show any freeze. |
| `winhold.py hold <port>` / `release` (Windows), `holdport.py <port>` (Linux) | Hold the webhook port across an app start. The listener retries, and binds once the port is released; the next webhook completes. |
| `slowhook.py`, `quitapp.py`, `quitdlg.ps1`, `extcheck.ps1`, `obwalk.py`, `shot.py`, `evjs.py`, `rlog.py`, `stubq.py`, `ck.py`, `bystat.py` | Helpers used by the items above (see each file's header). |

`totals.py` (run by `collect.sh`) prints the round totals: PASS / FAIL / SKIP counts, CLI launches and how many used
bypass, watchdog stalls, kickoffs injected and never submitted, webhook runs by final state, and the failed and
skipped items.

## Release checks since 0.2.51 (`acct.py`, `ui3.py`, `post.py`, `c0251.py`)

Same calling convention (`<script> <root> <phase>`, after `macsmoke.py` left workspace `wm` with pane `m1`); each
file's header lists its phases and environment variables. `acct.py` covers the Claude account items with fake
logins built at run time, `ui3.py` the new-pane menu, role chip and commander rebuild, `post.py` the post-release
smoke of the published build (set `INSTALL=fresh` or `INSTALL=update`), `c0251.py` the 0.2.51 feature items.

## Real CLI round (`realcli.py`, `realcli.sh`)

The rest of this folder runs the real Claude Code against the local stub and a fake Codex. This round opens panes on
an API-key account with the real CLI, to check how the key gets to it: delivery, the account picker, agent access,
where the key ends up on disk, and which key wins when the user's own settings name another one.

**Only a fake key goes into a VM.** The VMs run on another machine, and a real key never leaves this one. Each round
uses a canary: a fake key in the right format, made at run time (`realcli_scan.make_canary`), kept in a 0600 file
under `$CANARY_DIR` for the round, and dropped at the end.

| What | Where |
|---|---|
| Delivery, picker, agent access, leak search, delete, settings precedence, the 401 from the real endpoint | This round, in the VMs, on a canary |
| A turn on a real key, the first start without a sign-in screen, Codex on a key, spend in the Console | F7, on this Mac's own app, with the key the user adds there themselves; agents never read or print it |

- Delivery: `realcli.sh` pipes the canary into ssh's standard input; `realcli.py` in the guest reads stdin and hands
  it to the app's own "add API key account" handler. It is never in an argument, a copied file, a log or the output
  (every printed line is redacted).
- Store: the app keeps it where it keeps every key (Linux: an owner-only file under
  `~/.navide/cli-profiles/__secrets__*`; macOS: the login keychain; Windows: a DPAPI file in the same folder).
- End of every round: close the panes, `delete` the account, `restub`, `canary-drop`, then revert the snapshot or
  delete the clone. Do not keep the clone.

**How the script talks to the app.** API-key calls are refused unless they come from a main window
(`app.is_main_window`). `realcli.py` connects to the backend like the window does: it takes the `ws.welcome`
challenge, has the main window sign it through `window.agentTeam.proveWindow` (CDP port 9223), sends
`window.prove`, then `ui.invoke.ready` with no workspaces and no focus so the real window keeps getting UI actions.
Panes are opened with `cli_open_agent account=<id>` through external MCP access, as `lineage.py` does.

**Steps** (all on the VM host; `<p>` is `linux`, `macos` or `windows`):

```bash
H=scripts/vm-retest/host
$H/realcli.sh <p> push
$H/realcli.sh <p> unstub                       # take the local fake model out of ~/.claude/settings.json
$H/realcli.sh <p> canary-new claude
$H/realcli.sh <p> add claude vm-canary         # prints the account id
$H/realcli.sh <p> gate <id> wr                 # agent access off: refused; on: opens
$H/realcli.sh <p> open <id> wr r1
$H/realcli.sh <p> reach wr r1                  # the fake key reaches the real endpoint and gets 401
$H/realcli.sh <p> scan claude                  # pane open: key only in the store and r1's key folder
$H/realcli.sh <p> close wr r1
$H/realcli.sh <p> precedence <id> wr key       # settings.json env ANTHROPIC_API_KEY against the account's key
$H/realcli.sh <p> precedence <id> wr token     # the same with ANTHROPIC_AUTH_TOKEN
$H/realcli.sh <p> precedence <id> wr url       # ANTHROPIC_BASE_URL alone
$H/realcli.sh <p> delete <id>
$H/realcli.sh <p> scan claude after            # after delete: no hit anywhere, the store included
$H/realcli.sh <p> collect <out dir> claude
$H/realcli.sh <p> canary-drop
$H/realcli.sh <p> restub
```

`realcli.jsonl` in the guest root holds one row per step (`PASS`, `FAIL`, `INFO`, `STOP`), the same shape as
`results.jsonl`.

| Step | Passes when |
|---|---|
| `add` | The account is created with `authKind: api-key` and agent access is on |
| `gate` | With agent access off `cli_open_agent account=<id>` is refused; with it on the pane opens |
| `open` | `account.runs_on` is `api-key` and `account.profile_id` is the id; the pane answers `cli_get_status` |
| `reach` | See "Reading `reach`" below |
| `close` | The pane closes and its folder under `~/.navide-panes/api-key/` is gone |
| `scan` | No file outside the secure store and the open panes' key folders, and no process command line, holds the key. Environment hits are reported (a Claude pane must have none: it uses `apiKeyHelper`) |
| `precedence key`, `precedence token` | See "Reading `precedence`" below |
| `delete` | The account is gone from `cli_profiles.list`; its secret file (or keychain item on macOS) and helper are gone |
| `scan … after` | After `delete`: the key is nowhere, the secure store included |
| `collect` | gitleaks finds nothing and the key is in none of the copied files |

**Reading `reach`.** The pane gets one prompt. The key is fake, so the expected answer is a refusal from the real
endpoint, not a reply:

- `PASS`: the pane log shows the API's refusal (`invalid x-api-key`, `Invalid API key`, `authentication_error`,
  `401`), and no sign-in screen. The CLI took the account's key, sent it to the API, and the API read it.
- `FAIL`: a sign-in screen (`Select login method`, …): the CLI never got the key. Or Claude Code asks whether to use
  a key it found (`Detected a custom API key`, `Do you want to use this API key`): another key is competing with the
  account's. Or none of these in 2 minutes.
- Run `unstub` first; otherwise the stub answers and the request never leaves the guest.

**Reading `precedence`.** A key account's `settings.json` is the user's `~/.claude/settings.json` plus `apiKeyHelper`
(`api_key_accounts.py:850-853`), so anything in that file's `env` comes along. The step puts a second fake key in that
`env` (`ANTHROPIC_API_KEY` for `key`, `ANTHROPIC_AUTH_TOKEN` for `token`), with `ANTHROPIC_BASE_URL` pointing at
`guest/realcli_capture.py` on 127.0.0.1:8961. It opens a pane on the account and sends one prompt. The stand-in writes
only a sha256 of each credential it receives and answers 401. The user's settings are put back afterwards.

- `PASS helper-wins`: only the account's key reached the API.
- `FAIL env-wins`: the settings key reached the API. That is a product bug: the account the user picked is not the one
  used.
- `FAIL env-key-prompt`: Claude Code asked whether to use the settings key. A key account must never ask this.
- `INFO no-request` / `unknown-credential`: nothing came in, or another credential did; read the pane log and rerun.
- `url` is `INFO`: the account's key going to the user's own `ANTHROPIC_BASE_URL` is that user's proxy at work.

**Items that need a model answering a real key** (the 0.2.55 report lists where each was left). A fake key cannot run
these in a VM; they go with F7 on this Mac, or stay on the stub:

1. A message sent while the pane is busy waits, and arrives at turn end.
2. The "received" report for a message.
3. Windows: a pane that is mid-turn and quiet for a long time is not reclaimed.
4. Automatic account switch when a quota runs out (only the screen and the notice were checked so far).
5. Resume shows the earlier conversation.
6. Reclaim, and `cli_send` to a real agent.
7. An agent calling Navide MCP tools; a real Telegram reply.
8. Codex replies update live in the pane.

**Kiro sign-in isolation** (no key involved; on hold until someone can sign in in the guest's browser). Install
`kiro-cli` in the guest following kiro.dev/docs/cli (never on the host), sign in once in the guest's browser with
`kiro-cli login`, then:

- `realcli.sh <p> kiro-whoami` runs `kiro-cli whoami` with the default home and with a fresh empty `KIRO_HOME`.
  The verdict is `ISOLATED` (the fresh home does not see the login: a per-pane `KIRO_HOME` keeps a key pane apart from
  the browser login), `SHARED` (the login is stored outside `KIRO_HOME`: a key pane would be overridden by it), or
  `NO-LOGIN` (sign in first). Only the verdict, the login kind and the exit code are written, never the identity.
- `realcli.sh <p> kiro-files` lists the names and sizes (never the contents) of kiro-cli's files, to see where the
  login is stored.

Windows: the stdin hand-off goes through PowerShell (`[Console]::In` piped to Python); `reach` and `precedence` need
Claude key accounts on Windows (F8) in the build under test.

## Continuity drill (`drill.py`, `macos-drill.sh`)

Checks that every pane is working again within 5 minutes after something interrupts it. One round runs in a
throwaway macOS clone (`navide-drill-macos`, cloned from `MACOS_BASE` and deleted at the end):

```bash
./macos-drill.sh <dir with the .dmg> <local out dir>   # DRILL_VERSION=0.2.59 labels the report card
```

| Scenario | What the drill does |
|---|---|
| S1 quota | `/usage` reports Default as full and VM-B with room, failover policy `auto`; every pane's CLI prints the session-limit line |
| S2 switch | `cli_profiles.set_default` VM-C (force, unattended) while two panes are mid-turn |
| S3a / S3b restart | quit over CDP (`Browser.close`) the moment d1's turn reaches the stub (S3a: the message was just taken in) or 7 s into it (S3b: mid-turn), start again with `open -a` |
| S4 network | the guest's default-route interface goes down and the stub is stopped (SIGSTOP on `stub.pid`) for 90 s; timed from the moment the network is back |
| S5 crash | `kill -9` each pane's CLI, by the pid `drillclaude.sh` recorded for it |
| S6 default | `cli_profiles.set_default` back to Default |
| S8 waiting pane | d1 parks on an `AskUserQuestion` menu (stub rule `ask`) while d2..d4 hit the limit. They must move and come back within the limit. Once d1 is answered (`cli_answer_prompt`), it must move to the same account and come back, timed from the answer. Runs last, because automatic switches are 10 minutes apart |
| S9 hung pane | five panes of its own, about 30 min. h1's CLI is frozen mid-turn (SIGSTOP on its recorded pid): it must be marked as stuck, reopened once on the same conversation and account, and answer within 30 min. h2 finished its turn (with Claude Code's grey suggestion on), h3 runs a command that prints nothing, h4 waits on a menu: none may be reopened or marked as stuck. h5's CLI is frozen like h1's while a command it started still runs: it must not be reopened, and must finish its turn once the command ends |
| S7 first run | dmg copy, mount, copy to Applications, Gatekeeper, first launch, every wizard step, first pane until its first turn ends. Steps a person has to do and ssh cannot (the Gatekeeper prompt, installing and signing in to the CLI) are listed, not timed |

- **No real account and no real quota.** `guest/drillclaude.sh` replaces `~/.local/bin/claude` in the clone (the real
  one stays beside it as `claude-real`). It answers `claude -p /usage` from `usage-<slot>.txt` and execs the real CLI with
  `ANTHROPIC_BASE_URL` pinned to the stub. The logins are fake strings that `drill.py` builds at run time, written
  only into the guest's keychain and never printed.
- **"Back".** The stub received a request carrying the pane's `DRILL-<name>` token after the disruption, or a turn of
  the pane ended after it (a turn the disruption held up got its answer: a switch waits for a running turn to end, a
  stalled API answers late). The stub runs on 127.0.0.1, so S4 really tests an API that stops answering. A pane that
  has not come back by itself after `DRILL_AUTO_WAIT` seconds (default 90; 180 for S5, giving the rescue watch its 60 to 90 s) gets one
  probe through `cli_send`. The report card counts the panes that came back by themselves.
- **Order matters.** S9 runs first, so a round cut short still has it. S1 runs before the manual switches, because an automatic switch blocks the next one for 10 minutes. Manual switches
  are kept at least 60 s apart, because `set_default` allows one switch a minute.
- **Output:** `drill.jsonl` and `drill-logs/` (redacted backend log per scenario, and the log tail of each failed pane).
  Then `host/drill-scorecard.py <out dir>` writes `scorecard.html` (a fragment for the release report's Validation
  section), `scorecard.md` and `scorecard.json` (with `kpi`/`bars` blocks for `plan_set_block`). It also re-judges
  an old round with the current rules (`guest/drill_verdicts.py`, tests in `tests/test_drill_verdicts.py`).

- **Passing.** Every scenario must pass. One that was skipped or left no result counts as not passed, and both
  `drill-scorecard.py` and `macos-drill.sh` then exit 1. The result of each scenario is printed at the end.
- **Clean-up.** Once the clone exists, `macos-drill.sh` collects the evidence, shuts the guest down and deletes
  `navide-drill-macos` however the round ends. `DRILL_DEADLINE=09:45` stops the drill at that time and cleans up.
- **h3 and h5.** Claude Code keeps its elapsed time moving while h3's command runs, so h3 shows what a user sees. h5's
  screen is dead still and nothing uses CPU, so only the process-tree guard holds it back; the drill reads
  `pane.reclaim_probe` to prove that. h5 does get the stuck mark, which is about silence alone.
- **Not an install check.** The dmg is copied in without a quarantine attribute, so opening it proves nothing about how
  a downloaded build installs.

## Results: PASS, FAIL, SKIP

Every row in `results.jsonl` has a `status`:

- `PASS` / `FAIL`: the check ran and the feature did / did not do its job.
- `SKIP`: the check could not exercise the feature, and `reason` says why: a fresh install never shows What's New;
  the welcome tour covers the window so Settings cannot open; the pane was already on the account it was asked to
  switch to; nothing was running to interrupt; an account still in use cannot be deleted (that is its own check).
  A SKIP never stands in for a product failure. When a precondition the product owns is missing (the add menu does
  not open), that is one FAIL and only the items that need it are SKIP.

Two checks need to be told about the round:

- **Event-loop stalls** (`acct.py smoke`, `c0251.py watchdog`): `backend.log` keeps growing across installs, so the
  old build's stalls sit in the same file. Only lines from the build under test count: set `WANT=<version>` (its
  `starting backend` line) or, for a dry-run build that still reports the old version, `WATCHDOG_SINCE="YYYY-MM-DD
  HH:MM:SS"` (the upgrade time). Each stall in the reason carries its stack summary (the deepest Navide frame and
  where the loop thread waited), so different root causes stay apart.
- **Failover's last step** (`acct.py failover`): `stub.py` logs which credential each request carried, as a
  fingerprint (`bearer:<fp>` or `api-key:<fp>`, never the value), and `acct.py seed` records the fingerprints of the
  fake logins it builds at run time. Run `acct.py oauthstub` (`STUB_AUTH=oauth`) before `failover`: it drops
  `ANTHROPIC_API_KEY` from `~/.claude/settings.json` so each pane's CLI sends its own account's login, and keeps
  `ANTHROPIC_BASE_URL`, which routes to the stub. `STUB_AUTH=api-key` restores the key. Navide only sees a pane's
  launch environment, not `settings.json`, so this mode changes what the CLI sends, not how Navide classifies the
  pane. A pane fixed to its account (`runs_on=account-dir`) is left alone by failover by design; the check says so.

The rules live in `guest/verdicts.py` as functions of what a driver observed; `tests/test_verdicts.py` holds the
0.2.51 cases (`python3 -m unittest discover -s scripts/vm-retest/tests`). To re-judge an old round without a VM:

```bash
python3 scripts/vm-retest/host/replay-verdicts.py <evidence folder> scripts/vm-retest/replay/0.2.51-hints.json
```

It reads every `collect-*/results.jsonl`, rebuilds what each verdict needs (the pane's account before each switch,
the request ids), and prints old -> new for every row that failed or changes. Facts a row does not carry come from
the hints file, each with its source. Rows written before 0.2.52 have no `status`; `pass` decides them.

## House rules for whoever runs it

- Only end processes whose PID you recorded. No `pkill` or `killall`, and no matching by name.
- Never touch the host's other jobs. One VM at a time. Revert the snapshot after every round.
- Do not change system or security settings inside the guest beyond what the scripts do. Ask the release owner first.
- Never pipe the output of `vmrun start`, and never stop its background job.
- Results go into the release plan's Delivery section. Include every pause and resume, and every test-only hook
  with its content and the times it was added and removed.
