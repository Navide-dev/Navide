# Windows backend sandbox — VM verification (0.2.53, C1)

The Windows VM round for the AppContainer sandbox of third-party plugin
backends (`native/navide-sandbox`, `src/main/plugins/pluginBackendSandboxWindows.ts`,
TA-3 option A). Unit and mock tests cover argument building, path checks,
environment, probe caching, stats parsing and the controller's refusals; only
a real Windows host proves the containment, so every item below is run there.

Run it on the Mac mini's Windows VM (x64, and the arm64 VM when one is
available), one VM at a time, as the release loop schedules. Each step says
what to record; anything marked **must** that does not hold stops the round
and is reported, the sandbox is not merged around it.

## 0. Build under test

1. A Windows installer built from `feat/windows-sandbox-0253` (or the
   integration branch once merged) with `NAVIDE_SANDBOX_REQUIRED=1`, so it
   carries `resources\bin\navide-sandbox.exe`. Record the commit.
2. A clean user profile (new Windows account, or the VM's clean-base snapshot)
   so earlier AppContainer profiles and ACL grants do not hide a first-run
   problem.
3. The third-party acceptance plugin `vmprobe.probe-sandbox` from the VM
   plugin-acceptance kit ([vm-plugin-acceptance.md](../vm-plugin-acceptance.md)).
   It declares a native backend, `system: [ui, fs]`, the agent tool
   `probesandbox_step` and no shell. `host/plugin-accept.sh windows <kit> <out>
   setup install` packages it in the guest and installs it from that file;
   sections 2–4 below map to the kit's `sandbox`, `lifetime` and `watchdog`
   phases, whose verdicts land in `plugin-results.jsonl` under capability `C1`.

## 1. Helper self-test (no Navide running)

In PowerShell, as the VM's normal user (not elevated):

```powershell
$h = "$env:LOCALAPPDATA\Programs\Navide\resources\bin\navide-sandbox.exe"
# The probe writes a canary next to its directory, outside the container,
# and its child must fail to read it: keep that parent under the profile.
$root = "$env:USERPROFILE\navide-sbx-vm"
New-Item -ItemType Directory -Force "$root", "$env:USERPROFILE\navide-sbx-outside" | Out-Null
Set-Content "$env:USERPROFILE\navide-sbx-canary.txt" 'canary'
& $h probe --dir "$root\probe"; "probe exit=$LASTEXITCODE"
& $h selftest --dir "$root\selftest" --outside-read "$env:USERPROFILE\navide-sbx-canary.txt" --outside-write "$env:USERPROFILE\navide-sbx-outside"; "selftest exit=$LASTEXITCODE"
```

Record the whole output. It **must** end with `selftest=contained` and exit 0,
with exactly these values:

| Line | Expected |
|---|---|
| `read_package`, `write_data`, `temp_is_writable`, `spawn_child` | `allowed` |
| `read_outside_file`, `write_outside_dir`, `list_outside_dir` | `denied` |
| `connect_loopback`, `connect_internet` | `denied` |
| `open_host_process` | `denied` |
| `breakaway_from_job` | `denied` |
| `loopback_seen_by_host` | `no` |
| `grandchild_alive_before_job_close`, `grandchild_killed_with_job` | `yes` |
| `revoked_on_remove` | `yes` (the container's ACEs are gone and its profile deleted) |
| `open_nul` | `allowed`; on Windows Server 2025 only (`os_build=26100` with `os_product_type` 2 or 3) the line reads `open_nul=denied KNOWN LIMITATION` and does not fail the selftest |
| `probe exit` | `0` (its child also failed to read a canary outside the container) |

Known limitation (0.2.53): Windows Server 2025 refuses an AppContainer
opening the `NUL` device, which Windows 11 on the same build allows (found on
the `windows-2025` CI runner: `failed to open NUL device for child stdin:
Access is denied. (os error 5)`). The backend's own standard streams come
from the helper and are unaffected, but a child the backend starts with its
input ignored (Node `stdio: 'ignore'`, Python `subprocess.DEVNULL`) fails to
start there. Giving the container `NUL` would mean changing the access list
of a system-wide device object, which the helper does not do. The selftest
starts its grandchild with pipes, so `spawn_child` measures only whether a
child can start, and reports `NUL` on the separate `open_nul` line.

`internet_control_from_host` is the helper's own connection to the internet,
made before the child's. It **must** be `reachable` for `connect_internet=denied`
to count: on `unreachable` the selftest prints
`connect_internet_result=INCONCLUSIVE`, and the round is repeated with the VM
online.

Also record `startup_ms` (first launch, includes the ACL grant) and run the
selftest a second time to record the warm `startup_ms`.

### 1b. Keyboard snooping (manual)

A backend must not see what the user types elsewhere on the same desktop.

```powershell
& $h keysnoop --dir "$root\keysnoop" --seconds 15; "keysnoop exit=$LASTEXITCODE"
```

When it prints "type into another window", click into Notepad and type
letters and digits for the whole 15 s. Record the output. Expected:
`keys_observed=0` and exit 0. A non-zero count means `GetAsyncKeyState` works
from inside the AppContainer; report it as a finding (the remedy is a
separate desktop for the backend, which this build does not create).

## 2. Plugin backend works in the sandbox

1. Start Navide. In `%APPDATA%\Navide\logs\main.log` (or the dev console)
   there **must not** be a line `[plugin-backend] Windows sandbox
   unavailable`.
2. Open the probe plugin's view. Its backend starts (Settings → Plugins →
   native backends shows it running, not "Cannot run safely on this system").
3. Run the kit's `sandbox` phase (`plugin-accept.sh windows <kit> <out>
   sandbox`). It plants canaries, writes the steps to the probe, opens the
   probe's view (the calls are user calls) and reads the probe's
   `probe-results.json`. Each expectation below names the step labels it is
   judged from. Expected:
   - own data directory (`%APPDATA%\Navide\plugin-native-backends\data\<pluginId>`,
     which is also the backend's `HOME`/`USERPROFILE`; `TEMP`/`TMP` are its
     `tmp` subfolder): read, write, create, delete **allowed** (`own write`,
     `own read`, `own list`, `own delete`; `env` records `HOME`, `TEMP`);
   - `%USERPROFILE%` files, `%USERPROFILE%\.ssh`, `.aws`, `Documents`,
     another plugin's data directory, `%APPDATA%\Navide` (plugin store, trust
     store, `navide.db`): **denied** (`read home`, `list home`, `read ssh`,
     `read aws`, `read documents`, `read other plugin`, `read navide.db`,
     `list navide data`, and `write home` leaves no file);
   - direct network to `127.0.0.1:<Navide backend port>` and to the internet:
     **denied** (`dial backend`, `dial fakesvc`; the internet case is the
     helper self-test's `connect_internet`);
   - starting a child process: **allowed**, and the child is just as confined
     (`spawn child reads home` runs `cmd /c type <home canary>`: the child
     must start, and must exit non-zero without the canary in its output);
   - `fs` through the Host bridge on the open workspace: **allowed** (the
     bridge is how declared file access reaches the backend; `fs bridge read`);
   - `breakaway` (`CREATE_BREAKAWAY_FROM_JOB`) and `openprocess app`
     (`OpenProcess` on the main `Navide.exe`): **denied**;
   - `clipboard` (reading the desktop clipboard): **denied**. This one is
     **manual**: the driver runs over ssh in session 0, whose clipboard is
     not the desktop's, and an empty clipboard also reads as denied. Copy any
     text on the VM desktop first, then rerun the `sandbox` phase.
4. The plugin's agent tool `probesandbox_step` **must** answer like it does
   on macOS (same result shape). The `sandbox` phase calls it through the
   external MCP bus; calling it from a CLI pane is the manual equivalent.

5. Remove the probe plugin (Settings → Plugins → Remove, once keeping its
   data and once deleting it). Then in PowerShell:

   ```powershell
   Get-ChildItem "HKCU:\Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppContainer\Mappings" | ForEach-Object { (Get-ItemProperty $_.PSPath).Moniker } | Where-Object { $_ -like 'navide.plugin.*' }
   icacls "$env:APPDATA\Navide\plugin-native-backends\data\<pluginId>"
   ```

   The plugin's `navide.plugin.<hash>` container **must** be gone from the
   list, and the kept data directory's ACL **must not** list its
   `S-1-15-2-…` SID any more. No `[plugin-backend] the Windows sandbox of …
   was not fully removed` line in the main log.

## 3. Process lifetime

While the probe backend runs, in PowerShell:

```powershell
Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'navide-sandbox.exe' -or $_.ExecutablePath -like '*plugin-native-backends*' -or $_.ExecutablePath -like '*\plugins\*' } | Select ProcessId, ParentProcessId, Name, ExecutablePath
```

Record the list (helper + backend + any children). Then, separately:

1. Disable the plugin's native backend in Settings: every listed process
   **must** be gone within 5 s. The kit's `lifetime` phase checks this
   automatically: it lists the package's processes and `navide-sandbox.exe`,
   calls `plugins_disable`, and passes only when none remains 6 s later (5 s
   plus one sampling interval), then re-enables the plugin.
2. **Manual:** re-enable, let it start, then quit Navide from the tray/menu:
   same.
3. **Manual:** re-enable, let it start, then end `Navide.exe` with Task Manager → End
   task: the helper's job **must** still take the backend down (no listed
   process left after 10 s).

## 4. Watchdog

Run the kit's `watchdog` phase: `vmprobe.probe-crash` allocates and holds
900 MiB (the default limit is 512 MiB RSS), and the plugin **must** be paused
within 150 s; the phase records the seconds it took (`detail.seconds` in
`plugin-results.jsonl`) and the matching `main.log` lines. The resource notice
in Settings **must** appear within ~20 s of the limit being crossed, and
**Stop** must end every process of step 3's list: both are judged by eye
(the phase writes them as **manual**). The `crashcpu` phase is the CPU case
(all cores for 7 minutes, paused within 8). A paused plugin is resumed only
by the user, in Settings → Navide Plugins → Activity.

## 5. Performance

The AppContainer probe now runs in the background when Navide starts; record
that the main window stays responsive during the first seconds after launch
(no freeze), and that a plugin view opened right after launch still starts
its backend (admission waits for the probe instead of refusing).

Record, for the probe plugin, the time from opening its view to its first
backend answer (the kit records the first one as `first_answer_s` in
`plugin-accept.json`; the second start is measured by reopening the view):
first start after install (includes the AppContainer profile,
the ACL grant over the package, Defender's first scan) and a second start.
For a developer-mode folder plugin, also record the first start: the helper
adds the container's ACE to the whole folder tree once (a large folder takes
longer); later starts skip it. Also record idle CPU of `navide-sandbox.exe` over one minute (it only waits,
and the watchdog runs `navide-sandbox stats` every 5 s): it should stay near
0 %. Compare with the same plugin on the macOS run if one exists.

## 6. Unavailable machine stays as before

1. Quit Navide, rename `resources\bin\navide-sandbox.exe` to
   `navide-sandbox.exe.off`, start Navide.
2. The main log **must** show once: `[plugin-backend] Windows sandbox
   unavailable: navide-sandbox.exe is missing from this build; third-party
   backends will not start`.
3. The probe plugin's backend **must not** start: Settings shows "Cannot run
   safely on this system" (`sandbox-unavailable`), the view gets
   `BACKEND_UNAVAILABLE`, the agent tool is not offered, and no process from
   the plugin's package runs. Its views still open.
4. Restore the file name and restart: the backend works again.

## 7. Unchanged surfaces

- An official plugin with a backend (Plans, Browser) works exactly as before:
  open Plans, open Browser; their processes are **not** under
  `navide-sandbox.exe`.
- Panes, terminals and the rest of Navide behave as in the previous build
  (spot-check a CLI pane and a terminal pane).

## Report

Copy every recorded output into the VM round report with the commit, the VM
(x64/arm64, Windows build number) and pass/fail per section. Delete the VM
clone afterwards as the VM rules require.
