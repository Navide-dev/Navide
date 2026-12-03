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
3. The third-party acceptance plugin `probe-sandbox` from the 0.2.53 VM
   plugin-acceptance kit (pane "開發-VM外掛驗收套件-0253"), installed from a
   local package (Settings → Plugins → install from file). It declares a
   native backend, `fs`, an agent tool and no shell.

## 1. Helper self-test (no Navide running)

In PowerShell, as the VM's normal user (not elevated):

```powershell
$h = "$env:LOCALAPPDATA\Programs\Navide\resources\bin\navide-sandbox.exe"
$root = "$env:TEMP\navide-sbx-vm"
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
| `probe exit` | `0` |

Also record `startup_ms` (first launch, includes the ACL grant) and run the
selftest a second time to record the warm `startup_ms`.

## 2. Plugin backend works in the sandbox

1. Start Navide. In `%APPDATA%\Navide\logs\main.log` (or the dev console)
   there **must not** be a line `[plugin-backend] Windows sandbox
   unavailable`.
2. Open the probe plugin's view. Its backend starts (Settings → Plugins →
   native backends shows it running, not "Cannot run safely on this system").
3. Run every probe action the kit provides and record each result. Expected:
   - own data directory (`%APPDATA%\Navide\plugin-native-backends\data\<pluginId>`,
     which is also the backend's `HOME`/`USERPROFILE`; `TEMP`/`TMP` are its
     `tmp` subfolder): read, write, create, delete **allowed**;
   - `%USERPROFILE%` files, `%USERPROFILE%\.ssh`, `.aws`, `Documents`,
     another plugin's data directory, `%APPDATA%\Navide` (plugin store, trust
     store, `navide.db`): **denied**;
   - direct network to `127.0.0.1:<Navide backend port>` and to the internet:
     **denied**;
   - starting a child process: **allowed**, and the child is just as confined
     (repeat one denied read from the child);
   - `fs` through the Host bridge on the open workspace: **allowed** (the
     bridge is how declared file access reaches the backend).
4. From a CLI pane, call the plugin's agent tool: it **must** answer like it
   does on macOS (same result shape).

## 3. Process lifetime

While the probe backend runs, in PowerShell:

```powershell
Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'navide-sandbox.exe' -or $_.ExecutablePath -like '*plugin-native-backends*' -or $_.ExecutablePath -like '*\plugins\*' } | Select ProcessId, ParentProcessId, Name, ExecutablePath
```

Record the list (helper + backend + any children). Then, separately:

1. Disable the plugin's native backend in Settings: every listed process
   **must** be gone within 5 s.
2. Re-enable, let it start, then quit Navide from the tray/menu: same.
3. Re-enable, let it start, then end `Navide.exe` with Task Manager → End
   task: the helper's job **must** still take the backend down (no listed
   process left after 10 s).

## 4. Watchdog

With the probe's "allocate memory" (or CPU) action above the default limit,
Settings must raise the resource notice for the plugin within ~20 s, and
**Stop** must end every process of step 3's list. Record the time to notice.

## 5. Performance

Record, for the probe plugin, the time from opening its view to its first
backend answer: first start after install (includes the AppContainer profile,
the ACL grant over the package, Defender's first scan) and a second start.
Also record idle CPU of `navide-sandbox.exe` over one minute (it only waits,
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
