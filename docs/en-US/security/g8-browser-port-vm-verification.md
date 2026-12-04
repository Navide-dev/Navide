# Public `web` Bridge port and the sandbox exemption — VM verification (0.2.53, G8)

The VM round for G8: the backend Bridge port `web` is public (any package
backend that declares `permissions.system: ["web"]`), the sandbox exemption is
decided by source (a `navide.*` package from the Official Registry or the App
bundle), and a third-party `backend.sandbox: "none"` is disclosed and refused.
Unit tests cover the launch specs, the bridge routing, the disclosure twins
and the card; a real host proves the end-to-end path and that the official
Browser is unchanged.

Run it on macOS, Linux and Windows, one VM at a time, as the release loop
schedules. On Windows it runs after the C1 AppContainer round
(`windows-sandbox-vm-verification.md`) and extends its section 2 (a backend in
the sandbox) and section 7 (unchanged surfaces). Anything marked **must** that
does not hold stops the round and is reported.

## 0. Build under test

1. An installer built from `feat/browser-port-0253` (or the integration branch
   once merged). On Windows, built with C1 (`NAVIDE_SANDBOX_REQUIRED=1`).
   Record the commit.
2. A clean user profile (or the VM's clean-base snapshot).
3. The acceptance plugin `probe-browser-port` (id
   `vmprobe.probe-browser-port`) from the 0.2.53 VM plugin-acceptance kit
   (branch `feat/vm-plugin-acceptance-0253`), installed from a local package.
   It declares a native backend, `permissions.system: ["ui", "web"]` (no
   `fs`), `backend.sandbox: "none"`, and the backend methods `probe.plan`,
   `probe.step` and `probe.save`. Its view (a user initiator) drives steps
   that send `web` port requests through `probe.step`: `create` →
   `list` → `cdp` → `setState` → `close` → `list`, against the kit's local
   fake service `http://127.0.0.1:48780/ok` (no outside site).
4. Marks: **AUTO** items are checked by the kit; **MANUAL** items by a person.

## 1. Install-time disclosure

1. MANUAL. Open the install card of `probe-browser-port`. **Must**: a highlighted
   block (`role="alert"`) titled "This Navide plugin asks to run without the
   sandbox" saying Navide runs it in the sandbox, and a highlighted line that
   its native backend can operate web pages with the user's sign-ins.
2. MANUAL. Switch the UI language to 繁體中文 and reopen. **Must**: 「此 Navide 外掛要求免沙盒」
   and the sign-in sentence in Chinese.
3. MANUAL. Install it. **Must**: the install is not refused; the dialog before the
   backend starts opens with "Warning: this Navide plugin asks to run without
   the sandbox." and lists the high-risk web line. Allow it.

## 2. The backend runs sandboxed and reaches `web`

1. AUTO. From the probe's view, run the `create` step with
   `{space: "vmprobe", url: "http://127.0.0.1:48780/ok"}`. **Must**: a view is
   created and the `list` step returns it.
2. AUTO. Run the `cdp` step with `Runtime.evaluate`
   `document.body.innerText`. **Must**: the fake service's text comes back.
3. AUTO. Run `setState` `done`, then `close`. **Must**: `{ok: true}` and the
   last `list` is empty.
4. **Must**: the backend is in the platform sandbox. AUTO: the same backend
   tries to read a file in the home folder and is denied. MANUAL: macOS
   `ps -o command= -p <pid>` shows it under `sandbox-exec`; Linux it runs
   under `bwrap`; Windows C1 section 2's AppContainer check holds for this
   process.
5. AUTO. **Must**: `main.log` has `[plugin-backend] <id> <version> asks for
   backend.sandbox "none"; third-party backends always run in the sandbox`
   for this start.
6. AUTO where the kit can, else MANUAL. In Settings → Navide Plugins, the
   probe's row shows "Can operate web pages you are signed in to"; press
   Revoke. **Must**: every `web` step answers `CAPABILITY_DENIED`, the backend
   is still running (same PID) and `probe.plan` / `probe.save` still work.
   Press Allow again. **Must**: the `create` step works again. No build
   without `web` is needed.
7. AUTO. Run a `cdp` step with `DOM.setFileInputFiles` naming any file.
   **Must**: `CAPABILITY_DENIED` (the probe declares no `fs`, so it uploads
   nothing; G8 review M1).

## 2a. Upgrade from a consent given before 0.2.53

1. MANUAL. On a profile where the probe (or any third-party package that
   declares a backend and `web`) was allowed on 0.2.52, upgrade to the build
   under test and start it. **Must**: no native-code consent dialog; the
   backend starts as before.
2. Run a `web` step. **Must**: one dialog titled "Web pages" saying "Since
   Navide 0.2.53, the native code of … can also operate web pages you are
   signed in to"; it never says the native code or permissions changed.
3. Answer "Don't allow". **Must**: the step answers `CAPABILITY_DENIED`, the
   backend keeps running (same PID), its other methods work, and no dialog
   comes back on the next `web` step. Settings shows "Not allowed to operate
   web pages"; Allow there makes the next `web` step work.

## 2b. Tabs a third-party backend opens for an agent

1. AUTO, then MANUAL. The probe's agent tool `probebrowserport_step` sends a
   `web` `create` (space `vmprobe-agent`); the kit's `browserport` phase calls
   it through the external MCP bus and records the `viewId`, and it can also
   be called from an agent pane. **Must**: the user can see the view it opened (in the
   package's view, marked as agent-controlled like Browser agent tabs) and can
   take control or close it; report exactly where it appears and what the
   user can do with it.

## 3. Official Browser unchanged

1. AUTO: `browser_open`, `browser_snapshot` and `browser_close` on a local
   page from a pane. MANUAL: open the built-in Navide Browser, create a
   Space, navigate, take control and hand it back, and upload a file from the
   pane's workspace with `browser_upload`. **Must**: all behave as on 0.2.52.
2. MANUAL. **Must**: the Browser backend runs outside the sandbox and without the
   native-backend consent dialog, as before (on Windows it runs, with no
   `sandbox-unavailable`).
3. **Must**: the Browser's install card shows no sandbox warning.
4. Disable and re-enable Browser in Settings → Navide Plugins. **Must**: its
   backend and agent tools stop and come back.

## 4. Unchanged surfaces

1. Plans, Git and Mini-IDE open and work as before.
2. An existing third-party backend plugin without `web` (for example
   `probe-sandbox`) starts and runs as before.

## Report

Per platform: the commit, each item pass or fail, the Browser and probe PIDs
with their sandbox evidence, the `main.log` line, and screenshots of the card
warning (ego, profile "Default"). A failure stops the round and goes to Navide指揮.
